"""
AUTH HELPER
--------------
Password hashing with bcrypt and JWT token creation/verification.
"""

import os
import secrets
import warnings
from datetime import datetime, timedelta, timezone
from passlib.context import CryptContext
from jose import jwt, JWTError

# Production tokens must use a secret supplied by the deployment environment.
# A development-only fallback keeps local setup simple but can never be used in
# a production deployment without an explicit startup failure.
ENVIRONMENT = os.getenv("ENVIRONMENT", "development").strip().lower()
SECRET_KEY = os.getenv("JWT_SECRET_KEY", "").strip()
if not SECRET_KEY:
    if ENVIRONMENT == "production":
        raise RuntimeError("JWT_SECRET_KEY must be configured in production")
    SECRET_KEY = secrets.token_urlsafe(48)
    warnings.warn(
        "JWT_SECRET_KEY is not configured; local sessions expire on restart.",
        RuntimeWarning,
        stacklevel=2,
    )
ALGORITHM = "HS256"
TOKEN_EXPIRE_HOURS = 24
BROWSER_SESSION_HOURS = 7 * 24

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password, hashed_password)


def create_access_token(
    user_id: str,
    username: str,
    *,
    admin_google_email: str | None = None,
    expires_in_hours: int = TOKEN_EXPIRE_HOURS,
) -> str:
    # Use an explicit UTC timezone so token expiry remains correct across
    # machines and avoids the deprecated naive-UTC datetime API.
    expire = datetime.now(timezone.utc) + timedelta(hours=expires_in_hours)
    payload = {"sub": user_id, "username": username, "exp": expire}
    if admin_google_email:
        payload["admin_google_email"] = admin_google_email
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


def decode_access_token(token: str):
    """Verify a token and return user information, or None if invalid or expired."""
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        user = {"user_id": payload["sub"], "username": payload["username"]}
        if payload.get("admin_google_email"):
            user["admin_google_email"] = payload["admin_google_email"]
        return user
    except (JWTError, KeyError):
        return None
