"""Cancellation behavior at the worker boundary with a real SQLite job."""

import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import db.database as database
from services import analysis_worker
from services.analysis_worker import AnalysisWorker


def test_running_worker_stops_without_saving_incident_after_cancel(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "worker-cancel.db"))
    database.init_db()
    database.create_analysis_job("worker-cancel", "owner", {"raw_log": "ERROR service timeout"})
    claimed = database.claim_next_analysis_job()

    class CancelAfterFirstStage:
        def stream(self, _state, stream_mode):
            assert stream_mode == "updates"
            yield {"triage_planner": {"is_anomaly": True}}
            assert database.request_analysis_job_cancel("worker-cancel", "owner") == "cancellation_requested"
            yield {"aggregator": {"root_cause": "Pending investigation"}}

    monkeypatch.setitem(sys.modules, "graph", SimpleNamespace(app=CancelAfterFirstStage()))

    AnalysisWorker._execute(claimed)

    job = database.get_analysis_job("worker-cancel", "owner")
    assert job["status"] == "cancelled"
    assert job["result"] is None
    assert job["events"][-1]["type"] == "cancelled"
    assert job["metrics"]["execution_duration_ms"] >= 0
    assert database.get_all_incidents("owner") == []


def test_worker_resumes_polling_after_postgres_disconnect(monkeypatch):
    psycopg = pytest.importorskip("psycopg")
    worker = AnalysisWorker(poll_seconds=0)
    monkeypatch.setattr(analysis_worker, "requeue_stale_analysis_jobs", Mock())
    job = {"id": "pending-job"}
    claim = Mock(side_effect=[psycopg.OperationalError("test disconnect"), job])
    monkeypatch.setattr(analysis_worker, "claim_next_analysis_job", claim)
    handled = []

    def execute(claimed):
        handled.append(claimed)
        worker.stop()

    monkeypatch.setattr(worker, "_execute", execute)
    worker._run()
    assert handled == [job]
