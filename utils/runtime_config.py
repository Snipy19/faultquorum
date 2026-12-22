"""Settings shared by the API and analysis worker."""

import os


def environment() -> str:
    value = os.getenv("ENVIRONMENT", "development").strip().lower()
    if value not in {"development", "test", "production"}:
        raise RuntimeError("ENVIRONMENT must be development, test, or production")
    return value


def integer_setting(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError:
        value = None
    if value is None or not minimum <= value <= maximum:
        raise RuntimeError(f"{name} must be an integer between {minimum} and {maximum}")
    return value


def groq_settings() -> dict:
    production = environment() == "production"
    model = os.getenv("GROQ_MODEL", "" if production else "openai/gpt-oss-20b").strip()
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not model:
        raise RuntimeError("GROQ_MODEL must identify an available Groq model")
    if not api_key:
        raise RuntimeError("GROQ_API_KEY must be configured to run analysis")
    return {
        "model": model,
        "api_key": api_key,
        "timeout": integer_setting("GROQ_TIMEOUT_SECONDS", 30, 1, 120),
        "max_retries": 0,
    }
