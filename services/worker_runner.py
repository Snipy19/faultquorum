"""Standalone entrypoint for a deployment-separated analysis worker."""

import signal
import threading

from db import database
from services.analysis_worker import start_analysis_worker, stop_analysis_worker
from utils.runtime_config import environment, groq_settings


def main() -> None:
    if environment() == "production":
        if not database.DATABASE_URL.startswith(("postgres://", "postgresql://")):
            raise RuntimeError("DATABASE_URL must point to PostgreSQL in production")
        groq_settings()
    database.init_db()
    stop_requested = threading.Event()

    def request_stop(_signum, _frame):
        stop_requested.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    start_analysis_worker()
    try:
        while not stop_requested.wait(1):
            pass
    finally:
        stop_analysis_worker()


if __name__ == "__main__":
    main()
