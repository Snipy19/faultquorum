"""
FASTAPI BACKEND (username/password + Google + Forgot Password/OTP + report downloads)
-----------------------------------------------------------------------------------------
The API owns authentication, incident persistence, report downloads, and the
entry point for the LangGraph analysis workflow. The frontend is served at /ui
so local OAuth uses the same origin as the API.
"""

import os
import uuid
import secrets
import json
import re
import logging
import hashlib
import math
import time
import shutil
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from ipaddress import ip_address
from fastapi import FastAPI, Depends, HTTPException, Request, Header
from fastapi.middleware.cors import CORSMiddleware
from pathlib import Path

from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.security import OAuth2PasswordBearer
from pydantic import BaseModel, Field
from typing import Literal, Optional
from google.oauth2 import id_token as google_id_token
from google.auth.transport import requests as google_requests

from db.database import (
    init_db, save_incident, get_all_incidents, get_incident_by_id, delete_incident,
    get_user_by_username, get_user_by_email, get_account, change_account_username,
    save_account_feedback, recent_account_feedback,
    save_signup_verification, get_signup_verification, renew_signup_verification,
    complete_signup_verification,
    get_user_by_google_id, create_google_user,
    save_otp, get_otp, delete_otp, verify_otp, consume_otp,
    create_analysis_job, get_analysis_job,
    get_analysis_metrics_summary, get_admin_summary, record_user_activity,
    request_analysis_job_cancel,
    consume_rate_limit, reserve_daily_analysis, daily_analysis_usage,
    FREE_DAILY_ANALYSIS_LIMIT, DailyAnalysisLimitReached,
)
from db.database import get_connection
from auth import (
    hash_password,
    verify_password,
    create_access_token,
    decode_access_token,
    TOKEN_EXPIRE_HOURS,
    BROWSER_SESSION_HOURS,
)
from utils.email_helper import send_otp_email
from utils.report_export import build_markdown, build_text, build_pdf
from utils.evidence import compact_repeated_events
from utils.guardrails import generated_report_input_reason, redact_sensitive_data
from services.analysis_worker import embedded_worker_is_running, start_analysis_worker
from utils.runtime_config import environment, integer_setting, groq_settings


logger = logging.getLogger("incident_response")


def get_graph_app():
    """Load the expensive LangGraph/RAG pipeline only for a real analysis."""
    # Lazy loading keeps authentication, health checks, report downloads, and
    # CI tests fast without changing the real analysis path.
    from graph import app as graph_app
    return graph_app


def analysis_worker_enabled() -> bool:
    """Keep the local single-container default while supporting split services."""
    return os.getenv("ANALYSIS_WORKER_ENABLED", "true").strip().lower() not in {
        "0", "false", "no", "off",
    }


def validate_runtime_config() -> None:
    """Fail fast on unsafe production configuration, without restricting local runs."""
    mode = environment()
    integer_setting("LOGIN_RATE_LIMIT_PER_15_MIN", 10, 1, 10000)
    integer_setting("LOGIN_IP_RATE_LIMIT_PER_15_MIN", 60, 1, 10000)
    integer_setting("GOOGLE_CLOCK_SKEW_SECONDS", 5, 0, 60)
    if mode != "production":
        return

    required = {
        "JWT_SECRET_KEY": os.getenv("JWT_SECRET_KEY", "").strip(),
        "DATABASE_URL": os.getenv("DATABASE_URL", "").strip(),
        "GROQ_API_KEY": os.getenv("GROQ_API_KEY", "").strip(),
        "GOOGLE_CLIENT_ID": os.getenv("GOOGLE_CLIENT_ID", "").strip(),
        "EMAIL_ADDRESS": os.getenv("EMAIL_ADDRESS", "").strip(),
        "EMAIL_APP_PASSWORD": os.getenv("EMAIL_APP_PASSWORD", "").strip(),
        "CORS_ORIGINS": os.getenv("CORS_ORIGINS", "").strip(),
    }
    missing = [name for name, value in required.items() if not value]
    if missing:
        raise RuntimeError(
            "Missing required production configuration: " + ", ".join(missing)
        )

    database_url = required["DATABASE_URL"].lower()
    if not database_url.startswith(("postgres://", "postgresql://")):
        raise RuntimeError("DATABASE_URL must point to PostgreSQL in production")

    secret = required["JWT_SECRET_KEY"]
    if len(secret) < 32 or secret == "replace-with-a-long-random-secret":
        raise RuntimeError("JWT_SECRET_KEY must be a generated secret of at least 32 characters in production")
    for value in required["CORS_ORIGINS"].split(","):
        try:
            origin = urlsplit(value.strip())
            host = origin.hostname or ""
            try:
                address = ip_address(host)
                local = address.is_loopback or address.is_unspecified
            except ValueError:
                local = host.rstrip(".").endswith(".localhost") or host.rstrip(".") == "localhost"
            valid = (origin.scheme == "https" and bool(host) and not local
                     and "*" not in host and not any(c.isspace() for c in host)
                     and origin.username is None and not origin.path and not origin.query
                     and not origin.fragment and (origin.port is None or origin.port > 0))
        except ValueError:
            valid = False
        if not valid:
            raise RuntimeError("CORS_ORIGINS must contain HTTPS origins without paths in production")
    groq_settings()


validate_runtime_config()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Optionally run the durable worker alongside, or apart from, the API."""
    worker_enabled = analysis_worker_enabled()
    if worker_enabled:
        start_analysis_worker()
    try:
        yield
    finally:
        if worker_enabled:
            from services.analysis_worker import stop_analysis_worker
            stop_analysis_worker()


app = FastAPI(title="FaultQuorum API", lifespan=lifespan)

init_db()


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    """Apply browser defaults and correlate each request in service logs."""
    request_id = request.headers.get("X-Request-ID", "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", request_id):
        request_id = uuid.uuid4().hex
    started_at = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        logger.exception(
            "request_failed request_id=%s method=%s path=%s",
            request_id,
            request.method,
            request.url.path,
        )
        raise
    duration_ms = (time.perf_counter() - started_at) * 1000
    logger.info(
        "request_completed request_id=%s method=%s path=%s status=%s duration_ms=%.1f",
        request_id,
        request.method,
        request.url.path,
        response.status_code,
        duration_ms,
    )
    response.headers["X-Request-ID"] = request_id
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault(
        "Permissions-Policy",
        "camera=(), microphone=(), geolocation=()",
    )
    return response

app.add_middleware(
    CORSMiddleware,
    # Explicit origins prevent arbitrary websites from calling the API from a
    # browser. Set CORS_ORIGINS as a comma-separated list in deployment.
    allow_origins=[
        origin.strip()
        for origin in os.getenv(
            "CORS_ORIGINS",
            "http://127.0.0.1:8000,http://localhost:8000",
        ).split(",")
        if origin.strip()
    ],
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Request-ID"],
    allow_credentials=True,
)

# Serve the frontend from the same origin as the API in local and container
# deployments. This keeps Google OAuth on the configured localhost origin and
# avoids frontend/API port mismatches during development.
def has_browser_session(request: Request) -> bool:
    token = request.cookies.get("access_token")
    return bool(token and decode_access_token(token))


@app.get("/ui/login.html", include_in_schema=False)
def login_page(request: Request):
    headers = {"Cache-Control": "private, no-store", "Vary": "Cookie"}
    if has_browser_session(request):
        return RedirectResponse("/ui/index.html", status_code=303, headers=headers)
    return FileResponse("frontend/login.html", headers=headers)


app.mount("/ui", StaticFiles(directory="frontend", html=True), name="frontend")
app.mount("/assets", StaticFiles(directory="showcase/public/assets"), name="showcase-assets")

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="login", auto_error=False)


def _set_auth_cookie(
    response: Response, user_id: str, username: str, *, admin_google_email: str | None = None
) -> None:
    hours = TOKEN_EXPIRE_HOURS if admin_google_email else BROWSER_SESSION_HOURS
    response.set_cookie(
        key="access_token",
        value=create_access_token(
            user_id, username, admin_google_email=admin_google_email, expires_in_hours=hours
        ),
        max_age=hours * 60 * 60,
        httponly=True,
        secure=environment() == "production",
        samesite="lax",
        path="/",
    )


def _clear_auth_cookie(response: Response) -> None:
    response.delete_cookie("access_token", path="/")


def get_current_user(
    request: Request,
    token: str | None = Depends(oauth2_scheme),
):
    # Bearer headers remain supported for CLI/API clients. Browser sessions use
    # the HttpOnly cookie so JavaScript cannot read the JWT directly.
    token = token or request.cookies.get("access_token")
    if token is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    payload = decode_access_token(token)
    if payload is None:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    if configured_admin_email():
        now = datetime.now(timezone.utc)
        try:
            record_user_activity(
                payload["user_id"], now.isoformat(), (now - timedelta(minutes=1)).isoformat()
            )
        except Exception:
            logger.warning("Could not record account activity")
    return payload


def configured_admin_email() -> str:
    return os.getenv("ADMIN_GOOGLE_EMAIL", "").strip().casefold()


def is_admin_session(user: dict) -> bool:
    configured = configured_admin_email()
    return bool(configured and user.get("admin_google_email") == configured)


def require_admin(user: dict = Depends(get_current_user)) -> None:
    if not is_admin_session(user):
        raise HTTPException(status_code=403, detail="Administrator access required")


@app.get("/auth/session")
def session_capabilities(response: Response, user: dict = Depends(get_current_user)):
    response.headers["Cache-Control"] = "no-store"
    return {"is_admin": is_admin_session(user)}


class UsernameUpdate(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_-]+$")


class FeedbackRequest(BaseModel):
    category: Literal["bug", "suggestion", "other"]
    message: str = Field(min_length=1, max_length=2000)


@app.get("/account")
def account_details(response: Response, user: dict = Depends(get_current_user)):
    response.headers["Cache-Control"] = "no-store"
    return require_account(user)


def require_account(user: dict):
    profile = get_account(user["user_id"])
    if profile is None:
        raise HTTPException(401, "Account unavailable")
    return profile


@app.post("/account/username")
def update_username(request: UsernameUpdate, user: dict = Depends(get_current_user)):
    result = change_account_username(user["user_id"], request.username)
    if result == "missing":
        raise HTTPException(401, "Account unavailable")
    if result == "taken":
        raise HTTPException(409, "Username already taken")
    return {"username": request.username}


@app.post("/account/feedback", status_code=201)
def submit_account_feedback(request: FeedbackRequest, user: dict = Depends(get_current_user)):
    message = request.message.strip()
    if not message:
        raise HTTPException(422, "Enter a feedback message")
    user_id = user["user_id"]
    if not consume_rate_limit(f"feedback:{user_id}", 5, 3600):
        raise HTTPException(429, "Feedback limit reached. Try again later.", headers={"Retry-After": "3600"})
    feedback_id = str(uuid.uuid4())
    save_account_feedback(feedback_id, request.category, redact_sensitive_data(message))
    return {"id": feedback_id}


@app.get("/pricing")
def pricing_details():
    return {"free_analyses_per_day": FREE_DAILY_ANALYSIS_LIMIT, "reset_timezone": "UTC"}


@app.get("/account/analysis-usage")
def account_analysis_usage(response: Response, user: dict = Depends(get_current_user)):
    response.headers["Cache-Control"] = "no-store"
    day = analysis_quota_day()
    used = daily_analysis_usage(user["user_id"], day)
    return {
        "limit": FREE_DAILY_ANALYSIS_LIMIT,
        "used": used,
        "remaining": max(0, FREE_DAILY_ANALYSIS_LIMIT - used),
        "resets_at": (day + timedelta(days=1)).isoformat(),
    }


@app.get("/admin/feedback", dependencies=[Depends(require_admin)])
def admin_feedback(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"feedback": recent_account_feedback()}


@app.get("/admin", dependencies=[Depends(require_admin)], include_in_schema=False)
def admin_page():
    return FileResponse("admin_console.html", headers={"Cache-Control": "no-store"})


@app.get("/admin/summary", dependencies=[Depends(require_admin)])
def admin_summary(response: Response):
    response.headers["Cache-Control"] = "no-store"
    now = datetime.now(timezone.utc)
    try:
        summary = get_admin_summary((now - timedelta(minutes=15)).isoformat())
    except Exception:
        logger.exception("Could not read the admin summary")
        raise HTTPException(status_code=503, detail="Database temporarily unavailable")
    disk = shutil.disk_usage(".")
    return {
        **summary,
        "service": "ready",
        "embedded_worker": (
            "running" if embedded_worker_is_running()
            else "stopped" if analysis_worker_enabled()
            else "disabled"
        ),
        "disk": {"used_bytes": disk.used, "total_bytes": disk.total},
        "refreshed_at": now.isoformat(),
    }


# ---------- REQUEST SCHEMAS ----------
# Pydantic validates request bodies before endpoint logic runs.

class LogRequest(BaseModel):
    # Limit payload size so a single request cannot consume excessive memory
    # or trigger an unexpectedly expensive LLM investigation.
    raw_log: str = Field(..., min_length=1, max_length=250_000)
    agent_mode: Literal["adaptive", "load_test"] = "adaptive"
    target_agent_count: Optional[int] = Field(default=None, ge=1, le=100)


class SignupRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=32)
    email: str = Field(..., min_length=5, max_length=254)
    password: str = Field(..., min_length=8, max_length=128)


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=32)
    password: str = Field(..., min_length=1, max_length=128)


class SignupChallengeRequest(BaseModel):
    challenge_id: uuid.UUID


class SignupVerifyRequest(SignupChallengeRequest):
    otp: str = Field(..., pattern=r"^[0-9]{6}$")


class GoogleLoginRequest(BaseModel):
    id_token: str = Field(..., min_length=1, max_length=8192)


class ForgotPasswordRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=32)


class EmailCodeRequest(BaseModel):
    otp: str = Field(..., min_length=6, max_length=6, pattern=r"^\d{6}$")


class NewPasswordRequest(EmailCodeRequest):
    new_password: str = Field(..., min_length=8, max_length=128)


class ResetPasswordRequest(NewPasswordRequest):
    username: str = Field(..., min_length=3, max_length=32)


class VerifyOtpRequest(EmailCodeRequest):
    username: str = Field(..., min_length=3, max_length=32)


def password_policy_error(password: str) -> str | None:
    """Return a user-safe explanation when a password is too weak."""
    if len(password) < 8:
        return "Password must be at least 8 characters."
    if not re.search(r"[A-Z]", password):
        return "Password must contain at least one uppercase letter."
    if not re.search(r"[a-z]", password):
        return "Password must contain at least one lowercase letter."
    if not re.search(r"\d", password):
        return "Password must contain at least one number."
    if not re.search(r"[^A-Za-z0-9\s]", password):
        return "Password must contain at least one special symbol."
    return None


def _request_client_key(request: Request) -> str:
    """Use the directly connected peer without trusting spoofable headers."""
    return request.client.host if request.client else "unknown"


def enforce_login_rate_limit(username: str, request: Request) -> None:
    """Limit both account-targeted and single-client credential guessing."""
    per_user = integer_setting("LOGIN_RATE_LIMIT_PER_15_MIN", 10, 1, 10000)
    per_client = integer_setting("LOGIN_IP_RATE_LIMIT_PER_15_MIN", 60, 1, 10000)
    client_key = _request_client_key(request)
    allowed_user = consume_rate_limit(f"login-user:{username}", per_user, 900)
    allowed_client = consume_rate_limit(f"login-ip:{client_key}", per_client, 900)
    if not allowed_user or not allowed_client:
        raise HTTPException(
            status_code=429,
            detail="Too many login attempts. Please try again later.",
            headers={"Retry-After": "900"},
        )


# ---------- AUTH ENDPOINTS (username/password) ----------

def enforce_signup_delivery_limits(email: str, request: Request):
    if not consume_rate_limit(f"signup-send-ip:{_request_client_key(request)}", 20, 3600):
        raise HTTPException(429, "Too many signup requests. Try again later.", headers={"Retry-After": "3600"})
    if not consume_rate_limit(f"signup-send-email:{email.casefold()}", 1, 60):
        raise HTTPException(429, "Wait at least one minute before requesting another code.", headers={"Retry-After": "60"})


def send_signup_code(email: str, otp: str):
    try:
        send_otp_email(email, otp, signup=True)
    except Exception as exc:
        logger.warning("Signup email delivery failed (%s)", type(exc).__name__)
        raise HTTPException(503, "Could not send the verification email. Try again later.") from exc


@app.post("/signup", status_code=202)
def signup(request: SignupRequest, http_request: Request):
    email = request.email.strip()
    if not re.fullmatch(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+", email):
        raise HTTPException(400, "Enter a valid email address.")
    if get_user_by_username(request.username):
        raise HTTPException(status_code=400, detail="Username already taken")
    if get_user_by_email(email):
        raise HTTPException(status_code=400, detail="Email already registered")
    password_error = password_policy_error(request.password)
    if password_error:
        raise HTTPException(status_code=400, detail=password_error)

    enforce_signup_delivery_limits(email, http_request)
    challenge_id = str(uuid.uuid4())
    otp = f"{secrets.randbelow(1_000_000):06d}"
    password_hash = hash_password(request.password)
    send_signup_code(email, otp)
    now = datetime.now(timezone.utc)
    save_signup_verification(
        challenge_id, request.username, email, password_hash, f"{challenge_id}:{otp}",
        (now + timedelta(minutes=10)).isoformat(), (now - timedelta(days=1)).isoformat(),
    )
    return {"challenge_id": challenge_id}


@app.post("/signup/resend", status_code=202)
def resend_signup_code(request: SignupChallengeRequest, http_request: Request):
    challenge_id = str(request.challenge_id)
    record = get_signup_verification(challenge_id)
    now = datetime.now(timezone.utc)
    if not record or datetime.fromisoformat(record["expires_at"]) < now - timedelta(days=1):
        raise HTTPException(400, "Start signup again to get a new verification code.")
    enforce_signup_delivery_limits(record["email"], http_request)
    otp = f"{secrets.randbelow(1_000_000):06d}"
    send_signup_code(record["email"], otp)
    expires_at = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
    if not renew_signup_verification(challenge_id, record, f"{challenge_id}:{otp}", expires_at):
        raise HTTPException(409, "Signup changed. Try signing in or start signup again.")
    return {"message": "Verification code sent."}


@app.post("/signup/verify")
def verify_signup_code(request: SignupVerifyRequest, response: Response, http_request: Request):
    challenge_id = str(request.challenge_id)
    if not consume_rate_limit(f"signup-verify-ip:{_request_client_key(http_request)}", 60, 900):
        raise HTTPException(429, "Too many verification attempts. Try again later.", headers={"Retry-After": "900"})
    record = get_signup_verification(challenge_id)
    now = datetime.now(timezone.utc).isoformat()
    if not record or record["expires_at"] <= now:
        raise HTTPException(400, "Code expired or already used. Request a new code if needed.")
    if not consume_rate_limit(f"signup-verify:{challenge_id}", 5, 600):
        raise HTTPException(429, "Too many verification attempts. Try again in 10 minutes.", headers={"Retry-After": "600"})
    if not verify_otp(record["otp"], f"{challenge_id}:{request.otp}"):
        raise HTTPException(400, "Incorrect verification code.")

    user_id = str(uuid.uuid4())
    result = complete_signup_verification(challenge_id, record, user_id, now)
    if result == "invalid":
        raise HTTPException(400, "Code expired or already used. Request a new code if needed.")
    if result == "conflict":
        raise HTTPException(409, "Username or email already registered.")
    token = create_access_token(user_id, record["username"])
    _set_auth_cookie(response, user_id, record["username"])
    return {"access_token": token, "token_type": "bearer", "username": record["username"]}


@app.post("/login")
def login(request: LoginRequest, response: Response, http_request: Request):
    enforce_login_rate_limit(request.username, http_request)
    user = get_user_by_username(request.username)
    if not user or not user["password_hash"] or not verify_password(request.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Incorrect username or password")

    token = create_access_token(user["id"], user["username"])
    _set_auth_cookie(response, user["id"], user["username"])
    return {"access_token": token, "token_type": "bearer", "username": user["username"]}


# ---------- AUTH ENDPOINT (Google) ----------

@app.get("/auth/google/config")
def google_config():
    """Expose only the public Google client ID needed by GIS in the browser."""
    client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    return {"enabled": bool(client_id), "client_id": client_id or None}

@app.post("/auth/google")
def google_login(request: GoogleLoginRequest, response: Response, http_request: Request):
    enforce_login_rate_limit("google", http_request)
    client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    if not client_id:
        print("[AUTH] Google sign-in rejected: GOOGLE_CLIENT_ID is not configured")
        raise HTTPException(status_code=503, detail="Google sign-in is not configured")

    try:
        idinfo = google_id_token.verify_oauth2_token(
            request.id_token,
            google_requests.Request(),
            client_id,
            # Small tolerance for normal host/container clock drift. Issuer,
            # audience, signature, and expiry validation remain enabled.
            clock_skew_in_seconds=min(
                integer_setting("GOOGLE_CLOCK_SKEW_SECONDS", 5, 0, 60),
                30,
            ),
        )
    except ValueError as exc:
        # Keep token contents out of logs, but record the verifier reason for
        # diagnosing audience, issuer, expiry, or malformed-token problems.
        print(f"[AUTH] Google token verification failed: {type(exc).__name__}")
        raise HTTPException(status_code=401, detail="Invalid Google token")

    google_id = idinfo["sub"]
    email = idinfo.get("email", "")
    if not email or idinfo.get("email_verified") is not True:
        raise HTTPException(status_code=403, detail="A verified Google email is required")
    name = idinfo.get("name", email.split("@")[0])

    user = get_user_by_google_id(google_id)

    if user is None:
        existing_email_user = get_user_by_email(email)
        if existing_email_user:
            raise HTTPException(
                status_code=409,
                detail="An account already exists for this email. Sign in with that account first.",
            )

        # Display names are not unique and may contain spaces. Use the email
        # local-part as a stable username base, then add a short Google-sub
        # suffix only when another account already uses that name.
        username_base = re.sub(r"[^a-z0-9_]", "", email.split("@", 1)[0].lower())[:24] or "googleuser"
        username = username_base
        if get_user_by_username(username):
            username = f"{username_base[:17]}-{google_id[-6:]}"
        user_id = str(uuid.uuid4())
        create_google_user(user_id, username, email, google_id)
    else:
        user_id = user["id"]
        username = user["username"]

    configured = configured_admin_email()
    admin_email = configured if email.casefold() == configured else None
    token = create_access_token(user_id, username, admin_google_email=admin_email)
    _set_auth_cookie(response, user_id, username, admin_google_email=admin_email)
    return {"access_token": token, "token_type": "bearer", "username": username}


@app.post("/logout")
def logout(response: Response):
    """End the browser session; bearer tokens remain client-managed."""
    _clear_auth_cookie(response)
    return {"message": "Signed out"}


# ---------- FORGOT PASSWORD / OTP ----------

@app.post("/forgot-password")
def forgot_password(request: ForgotPasswordRequest):
    user = get_user_by_username(request.username)
    # This product explicitly confirms the account before moving the user to
    # the OTP step, so the browser never asks for a code that cannot arrive.
    if not user:
        raise HTTPException(status_code=404, detail="No account exists for this username.")
    return request_password_code(user["username"], user["id"], user["email"])


def request_password_code(username: str, user_id: str, email: str | None):
    if not email:
        raise HTTPException(status_code=400, detail="This account has no recovery email configured.")
    if not consume_rate_limit(f"password-reset-request:{user_id}", 5, 3600):
        raise HTTPException(
            status_code=429,
            detail="Too many password reset requests. Please try again later.",
            headers={"Retry-After": "3600"},
        )

    otp = f"{secrets.randbelow(1_000_000):06d}"
    expires_at = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
    if not save_otp(username, otp, expires_at, user_id=user_id):
        raise HTTPException(409, "Username changed. Please try again with your current username.")

    try:
        send_otp_email(email, otp)
    except Exception as e:
        delete_otp(username, candidate_otp=otp, user_id=user_id)
        print(f"[FORGOT PASSWORD] Failed to send email: {type(e).__name__}")
        raise HTTPException(status_code=503, detail="Could not send OTP email. Check the configured recovery mailbox and try again.")

    return {"message": "OTP sent to the registered recovery email."}


def recovery_owner(username: str) -> str:
    user = get_user_by_username(username)
    if not user:
        raise HTTPException(400, "No OTP request found. Please request a new one.")
    return user["id"]


def _validate_otp(username: str, user_id: str, otp: str):
    if not consume_rate_limit(f"password-reset-attempt:{user_id}", 10, 3600):
        raise HTTPException(
            status_code=429,
            detail="Too many OTP attempts. Please request a new code later.",
            headers={"Retry-After": "3600"},
        )
    record = get_otp(username)
    if record is None or record["user_id"] not in (None, user_id):
        raise HTTPException(status_code=400, detail="No OTP request found. Please request a new one.")
    expires_at = datetime.fromisoformat(record["expires_at"])
    if expires_at.tzinfo is None:
        # Preserve compatibility with OTP rows created before UTC timestamps.
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if datetime.now(timezone.utc) > expires_at:
        raise HTTPException(status_code=400, detail="OTP has expired. Please request a new one.")
    if not verify_otp(record["otp"], otp):
        raise HTTPException(status_code=400, detail="Incorrect OTP.")


@app.post("/verify-reset-otp")
def verify_reset_otp(request: VerifyOtpRequest):
    _validate_otp(request.username, recovery_owner(request.username), request.otp)
    return {"message": "OTP verified. You may now choose a new password."}


@app.post("/reset-password")
def reset_password(request: ResetPasswordRequest):
    change_password_with_otp(request.username, recovery_owner(request.username), request)
    return {"message": "Password reset successful. You can now sign in."}


def change_password_with_otp(username: str, user_id: str, request: NewPasswordRequest):
    _validate_otp(username, user_id, request.otp)
    password_error = password_policy_error(request.new_password)
    if password_error:
        raise HTTPException(status_code=400, detail=password_error)

    new_hash = hash_password(request.new_password)
    if not consume_otp(username, request.otp, password_update=(user_id, new_hash)):
        raise HTTPException(status_code=400, detail="OTP has already been used. Please request a new one.")


@app.post("/account/password/code")
def send_account_password_code(user: dict = Depends(get_current_user)):
    profile = require_account(user)
    return request_password_code(profile["username"], user["user_id"], profile["email"])


@app.post("/account/password/verify")
def verify_account_password_code(request: EmailCodeRequest, user: dict = Depends(get_current_user)):
    profile = require_account(user)
    _validate_otp(profile["username"], user["user_id"], request.otp)
    return {"message": "Code verified. Choose your new password."}


@app.post("/account/password")
def change_account_password(request: NewPasswordRequest, user: dict = Depends(get_current_user)):
    profile = require_account(user)
    change_password_with_otp(profile["username"], user["user_id"], request)
    return {"message": "Password updated."}


# ---------- HEALTH CHECK ----------

@app.get("/")
def home_page(request: Request, response: Response):
    if "text/html" in request.headers.get("accept", "").lower():
        return landing_page(request)
    response.headers["Vary"] = "Accept"
    return {"status": "ok", "message": "FaultQuorum API is running"}


@app.get("/landing", include_in_schema=False)
def landing_page(request: Request):
    page = Path("showcase/public/index.html").read_text(encoding="utf-8")
    page = page.replace(
        "</head>",
        '<link rel="stylesheet" href="/ui/brand/intro.css">\n'
        '<script defer src="/ui/brand/intro.js" data-launch></script>\n</head>',
        1,
    ).replace('href="https://faultquorum-app.vercel.app/ui/login.html"', 'href="/ui/login.html"', 1)
    if has_browser_session(request):
        page = page.replace('data-fq-launch href="/ui/login.html"', 'href="/ui/index.html"', 1)
    return HTMLResponse(page, headers={"Cache-Control": "private, no-store", "Vary": "Accept, Cookie"})


@app.get("/health/live")
def liveness_check():
    """Process-level liveness probe; it does not depend on the database."""
    return {"status": "alive"}


@app.get("/health/ready")
def readiness_check():
    """Readiness probe that verifies the persistence layer is reachable."""
    try:
        with get_connection() as conn:
            conn.execute("SELECT 1").fetchone()
    except Exception as exc:
        print(f"[HEALTH] Readiness check failed: {type(exc).__name__}")
        raise HTTPException(status_code=503, detail="Persistence layer is unavailable")
    return {"status": "ready"}


# ---------- PROTECTED ENDPOINTS ----------
# These endpoints require a valid bearer token and scope data by user ID.

@app.post("/analyze")
def analyze_incident(request: LogRequest, current_user: dict = Depends(get_current_user)):
    # Validate the request before importing the expensive graph/RAG stack.
    # This keeps invalid API requests fast and prevents CI validation tests
    # from loading the embedding model unnecessarily.
    initial_state = build_initial_state(request)
    enforce_analysis_rate_limit(current_user)
    result = get_graph_app().invoke(initial_state)

    incident_id = str(uuid.uuid4())
    save_incident(incident_id, current_user["user_id"], result)

    return {
        "id": incident_id,
        "is_anomaly": result["is_anomaly"],
        "anomaly_reason": result["anomaly_reason"],
        "investigation_angles": result["investigation_angles"],
        "investigation_findings": result["investigation_findings"],
        "root_cause": result["root_cause"],
        "root_cause_confidence": result["root_cause_confidence"],
        "root_cause_certainty": result.get("root_cause_certainty"),
        "root_cause_confidence_reason": result.get("root_cause_confidence_reason"),
        "root_cause_evidence": result.get("root_cause_evidence", []),
        "root_cause_missing_evidence": result.get("root_cause_missing_evidence", []),
        "root_cause_alternatives": result.get("root_cause_alternatives", []),
        "suggested_fix": result["suggested_fix"],
        "fix_confidence": result["fix_confidence"],
        "fix_certainty": result.get("fix_certainty"),
        "fix_confidence_reason": result.get("fix_confidence_reason"),
        "fix_evidence": result.get("fix_evidence", []),
        "fix_missing_evidence": result.get("fix_missing_evidence", []),
        "needs_human_review": result["needs_human_review"],
        "final_report": result["final_report"]
    }


@app.post("/analyze/jobs", status_code=202)
def submit_analysis_job(
    request: LogRequest,
    current_user: dict = Depends(get_current_user),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    """Queue an analysis and return immediately with a durable job id."""
    job_id = str(uuid.uuid4())
    initial_state = build_initial_state(request, telemetry_id=job_id)
    key_hash = None
    fingerprint = None
    if idempotency_key is not None:
        if not re.fullmatch(r"[A-Za-z0-9._-]{8,128}", idempotency_key):
            raise HTTPException(status_code=400, detail="Idempotency-Key must be 8-128 letters, digits, dots, hyphens, or underscores")
        key_hash = hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()
        fingerprint_input = {
            "raw_log": initial_state["raw_log"],
            "agent_mode": initial_state["agent_mode"],
            "requested_agent_count": initial_state["requested_agent_count"],
        }
        fingerprint = hashlib.sha256(
            json.dumps(fingerprint_input, sort_keys=True).encode("utf-8")
        ).hexdigest()
    day = analysis_quota_day()
    try:
        created = create_analysis_job(
            job_id, current_user["user_id"], initial_state, key_hash, fingerprint, quota_day=day
        )
    except DailyAnalysisLimitReached:
        raise analysis_quota_error(day) from None
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    # In a split deployment the API only queues work; the standalone worker
    # owns execution. Preserve the local one-container default when enabled.
    if created["status"] == "queued" and analysis_worker_enabled():
        start_analysis_worker()
    return {
        "job_id": created["id"],
        "status": created["status"],
        "replayed": created["replayed"],
        "message": "Existing analysis job returned. Poll the job endpoint for its status."
        if created["replayed"] else "Analysis queued. Poll the job endpoint for completion.",
    }


@app.get("/analyze/jobs/{job_id}")
def analysis_job_status(job_id: str, current_user: dict = Depends(get_current_user)):
    """Return only the authenticated user's job state and final incident id."""
    job = get_analysis_job(job_id, current_user["user_id"])
    if job is None:
        raise HTTPException(status_code=404, detail="Analysis job not found")
    error = None
    if job["status"] == "failed":
        if job["error"] == "RateLimitError":
            error = "The analysis provider is temporarily rate-limited. Wait a moment, then run the analysis again."
        else:
            error = "Analysis could not finish. Your log is still in the editor. Try again."
    return {
        "job_id": job["id"],
        "status": job["status"],
        "created_at": job["created_at"],
        "started_at": job["started_at"],
        "completed_at": job["completed_at"],
        "events": job["events"],
        "result": job["result"],
        "metrics": job["metrics"],
        "cancel_requested": bool(job["cancel_requested"]),
        "error": error,
    }


@app.delete("/analyze/jobs/{job_id}")
def cancel_analysis_job(job_id: str, current_user: dict = Depends(get_current_user)):
    """Cancel a queued job or request cooperative cancellation of a running job."""
    status = request_analysis_job_cancel(job_id, current_user["user_id"])
    if status is None:
        raise HTTPException(status_code=404, detail="Analysis job not found")
    return {"job_id": job_id, "status": status}


@app.get("/analyze/metrics")
def analysis_metrics(current_user: dict = Depends(get_current_user)):
    """Return durable analysis counts and only provider-reported cost data."""
    return get_analysis_metrics_summary(current_user["user_id"])


def build_initial_state(request: LogRequest, telemetry_id: str | None = None) -> dict:
    """Validate mode-specific input and create a sanitized graph state."""
    if request.agent_mode == "load_test" and environment() == "production":
        raise HTTPException(status_code=403, detail="Load test mode is disabled in production")
    if request.agent_mode == "load_test" and request.target_agent_count is None:
        raise HTTPException(
            status_code=422,
            detail="target_agent_count is required when agent_mode is load_test",
        )

    if not request.raw_log.strip() or "\x00" in request.raw_log:
        raise HTTPException(status_code=422, detail="Provide a non-empty text log. Binary files are not supported.")
    report_reason = generated_report_input_reason(request.raw_log)
    if report_reason:
        raise HTTPException(status_code=422, detail=report_reason)

    # Sanitize before the log reaches LangGraph, Groq, RAG, or persistence.
    # The original unredacted payload is deliberately not stored.
    safe_log = redact_sensitive_data(request.raw_log)
    return {
        "raw_log": safe_log,
        "analysis_log": compact_repeated_events(safe_log),
        "telemetry_id": telemetry_id,
        "agent_mode": request.agent_mode,
        "requested_agent_count": request.target_agent_count,
        "is_anomaly": None, "anomaly_reason": None,
        "investigation_angles": None, "investigation_findings": [],
        "root_cause": None, "root_cause_confidence": None,
        "root_cause_certainty": None, "root_cause_evidence": [],
        "root_cause_missing_evidence": [], "root_cause_alternatives": [],
        "root_cause_confidence_reason": None,
        "suggested_fix": None, "fix_confidence": None,
        "fix_certainty": None, "fix_evidence": [], "fix_missing_evidence": [],
        "fix_confidence_reason": None,
        "needs_human_review": None, "final_report": None
    }


def analysis_quota_day() -> datetime:
    return datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)


def analysis_quota_error(day: datetime) -> HTTPException:
    resets_at = day + timedelta(days=1)
    retry_after = max(1, math.ceil((resets_at - datetime.now(timezone.utc)).total_seconds()))
    return HTTPException(
        429,
        f"You've used all {FREE_DAILY_ANALYSIS_LIMIT} free analyses today. Your allowance resets at 00:00 UTC.",
        headers={"Retry-After": str(retry_after)},
    )


def enforce_analysis_rate_limit(current_user: dict) -> None:
    day = analysis_quota_day()
    try:
        reserve_daily_analysis(current_user["user_id"], day)
    except DailyAnalysisLimitReached:
        raise analysis_quota_error(day) from None


def _sse_event(payload: dict) -> str:
    """Encode one browser-friendly Server-Sent Event."""
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _stage_event(node: str, update: dict) -> dict | None:
    """Translate a LangGraph node update into safe progress text."""
    if node == "investigation_router":
        return None
    messages = {
        "triage_planner": "Triage planner is detecting anomalies and selecting evidence-grounded investigation angles.",
        "aggregator": "Aggregator is comparing investigator evidence and forming a root-cause hypothesis.",
        "fix_suggester": "Remediation agent is evaluating a safe, reviewable recommendation.",
        "report_writer": "Documentation agent is preparing the incident report.",
    }
    if node == "investigator":
        findings = update.get("investigation_findings") or []
        angle = findings[0].get("angle", "unknown angle") if findings else "unknown angle"
        return {
            "type": "investigator",
            "stage": "investigator",
            "message": f"Investigator completed: {angle}.",
            "angle": angle,
        }
    return {
        "type": "stage",
        "stage": node,
        "message": messages.get(node, f"{node.replace('_', ' ').title()} is running."),
    }


@app.post("/analyze/stream")
def stream_analysis(request: LogRequest, current_user: dict = Depends(get_current_user)):
    """Run the real graph while streaming stage updates to the browser."""
    initial_state = build_initial_state(request)
    enforce_analysis_rate_limit(current_user)

    def event_generator():
        current_state = dict(initial_state)
        current_state["investigation_findings"] = []
        yield _sse_event({
            "type": "start",
            "stage": "started",
            "message": "Analysis started. Preparing the autonomous investigation pipeline.",
        })

        try:
            # LangGraph emits one update as each node completes, including each
            # parallel investigator. No fake progress is generated here.
            for update in get_graph_app().stream(initial_state, stream_mode="updates"):
                for node, node_update in update.items():
                    if not isinstance(node_update, dict):
                        continue
                    if node == "investigator":
                        current_state["investigation_findings"].extend(
                            node_update.get("investigation_findings") or []
                        )
                    current_state.update({
                        key: value
                        for key, value in node_update.items()
                        if key != "investigation_findings"
                    })
                    stage_event = _stage_event(node, node_update)
                    if stage_event:
                        yield _sse_event(stage_event)

            incident_id = str(uuid.uuid4())
            save_incident(incident_id, current_user["user_id"], current_state)
            yield _sse_event({
                "type": "complete",
                "stage": "complete",
                "message": "Analysis complete.",
                "result": {
                    "id": incident_id,
                    "is_anomaly": current_state["is_anomaly"],
                    "anomaly_reason": current_state["anomaly_reason"],
                    "investigation_angles": current_state["investigation_angles"],
                    "investigation_findings": current_state["investigation_findings"],
                    "root_cause": current_state["root_cause"],
                    "root_cause_confidence": current_state["root_cause_confidence"],
                    "root_cause_certainty": current_state.get("root_cause_certainty"),
                    "root_cause_confidence_reason": current_state.get("root_cause_confidence_reason"),
                    "root_cause_evidence": current_state.get("root_cause_evidence", []),
                    "root_cause_missing_evidence": current_state.get("root_cause_missing_evidence", []),
                    "root_cause_alternatives": current_state.get("root_cause_alternatives", []),
                    "suggested_fix": current_state["suggested_fix"],
                    "fix_confidence": current_state["fix_confidence"],
                    "fix_certainty": current_state.get("fix_certainty"),
                    "fix_confidence_reason": current_state.get("fix_confidence_reason"),
                    "fix_evidence": current_state.get("fix_evidence", []),
                    "fix_missing_evidence": current_state.get("fix_missing_evidence", []),
                    "needs_human_review": current_state["needs_human_review"],
                    "final_report": current_state["final_report"],
                },
            })
        except Exception as exc:
            print(f"[STREAM] Analysis failed: {type(exc).__name__}")
            yield _sse_event({
                "type": "error",
                "stage": "error",
                "message": "Analysis failed. Check the service logs for details.",
            })

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/incidents")
def list_incidents(current_user: dict = Depends(get_current_user)):
    return get_all_incidents(current_user["user_id"])


@app.get("/incidents/{incident_id}")
def get_incident(incident_id: str, current_user: dict = Depends(get_current_user)):
    incident = get_incident_by_id(incident_id, current_user["user_id"])
    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    return incident


@app.delete("/incidents/{incident_id}")
def remove_incident(incident_id: str, current_user: dict = Depends(get_current_user)):
    """Delete an owned incident; ownership is enforced in the SQL predicate."""
    deleted = delete_incident(incident_id, current_user["user_id"])
    if not deleted:
        raise HTTPException(status_code=404, detail="Incident not found")
    return {"message": "Incident deleted"}


@app.get("/incidents/{incident_id}/report")
def download_report(incident_id: str, format: str = "md", current_user: dict = Depends(get_current_user)):
    """
    Return a downloadable report in md, txt, or pdf format.
    The report is generated on demand from database data and is not written to disk.
    """
    incident = get_incident_by_id(incident_id, current_user["user_id"])
    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found")

    short_id = incident_id[:8]

    if format == "md":
        content = build_markdown(incident).encode("utf-8")
        media_type, ext = "text/markdown; charset=utf-8", "md"
    elif format == "txt":
        content = build_text(incident).encode("utf-8")
        media_type, ext = "text/plain; charset=utf-8", "txt"
    elif format == "pdf":
        content = build_pdf(incident)
        media_type, ext = "application/pdf", "pdf"
    else:
        raise HTTPException(status_code=400, detail="Unsupported format. Use md, txt or pdf.")

    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="incident-report-{short_id}.{ext}"'}
    )
