"""Real PostgreSQL integration coverage for the production persistence path."""

import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest

import db.database as database


pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="TEST_DATABASE_URL is not configured",
)


def test_postgres_schema_and_security_round_trip(monkeypatch):
    """Exercise the real PostgreSQL adapter, not a mocked connection."""
    monkeypatch.setattr(database, "DATABASE_URL", os.environ["TEST_DATABASE_URL"])
    suffix = uuid.uuid4().hex
    user_id = f"postgres-test-{suffix}"
    username = f"postgres_{suffix}"
    renamed = f"renamed_{suffix}"
    rate_key = f"postgres-test:{suffix}"
    job_id = f"postgres-job-{suffix}"
    retry_job_id = f"postgres-retry-{suffix}"
    key_hash = f"test-key-hash-{suffix}"

    try:
        database.init_db()
        database.create_user(user_id, username, f"{username}@example.com", "hash")
        assert database.get_user_by_username(username)["id"] == user_id
        now = datetime.now(timezone.utc)
        recent = (now - timedelta(minutes=1)).isoformat()
        database.record_user_activity(user_id, now.isoformat(), recent)
        assert database.get_admin_summary(recent)["active_users"] >= 1

        expires_at = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
        database.save_otp(username, "123456", expires_at)
        stored = database.get_otp(username)["otp"]
        assert stored != "123456"
        assert database.verify_otp(stored, "123456")
        assert not database.verify_otp(stored, "000000")
        assert database.change_account_username(user_id, renamed) == "saved"
        assert database.get_account(user_id)["username"] == renamed
        assert database.get_otp(username) is None
        assert database.save_otp(renamed, "123456", expires_at, user_id=user_id)
        assert database.consume_otp(renamed, "123456", password_update=(user_id, "new-hash"))
        assert database.get_user_by_username(renamed)["password_hash"] == "new-hash"
        message = f"Integration feedback {suffix}"
        database.save_account_feedback(suffix, "suggestion", message)
        entry = next(row for row in database.recent_account_feedback() if row["message"] == message)
        assert set(entry) == {"category", "message", "created_at"}

        assert database.consume_rate_limit(rate_key, 1, 60)
        assert not database.consume_rate_limit(rate_key, 1, 60)
        quota_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
        for _ in range(5):
            database.reserve_daily_analysis(user_id, quota_day)
        with pytest.raises(database.DailyAnalysisLimitReached):
            database.create_analysis_job("blocked-" + job_id, user_id, {}, quota_day=quota_day)
        assert database.get_analysis_job("blocked-" + job_id, user_id) is None
        next_day = quota_day + timedelta(days=1)
        database.reserve_daily_analysis(user_id, next_day)
        assert database.daily_analysis_usage(user_id, next_day) == 1

        created = database.create_analysis_job(
            job_id, user_id, {"raw_log": "ERROR database timeout"}, key_hash, "same-payload"
        )
        replayed = database.create_analysis_job(
            retry_job_id, user_id, {"raw_log": "ERROR database timeout"}, key_hash, "same-payload"
        )
        assert created["id"] == replayed["id"] == job_id
        assert replayed["replayed"] is True
        with pytest.raises(ValueError):
            database.create_analysis_job(
                retry_job_id, user_id, {"raw_log": "ERROR cache timeout"}, key_hash, "other-payload"
            )
    finally:
        with database.get_connection() as conn:
            conn.execute("DELETE FROM anonymous_feedback WHERE id = ?", (suffix,))
            conn.execute("DELETE FROM user_activity WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM analysis_jobs WHERE id = ?", (job_id,))
            conn.execute("DELETE FROM password_reset_otps WHERE username IN (?, ?)", (username, renamed))
            conn.execute("DELETE FROM rate_limits WHERE rate_key = ?", (rate_key,))
            conn.execute("DELETE FROM rate_limits WHERE rate_key = ?", (f"analysis-daily:{user_id}",))
            conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
