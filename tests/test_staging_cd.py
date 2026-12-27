"""Offline staging CD checks. No AWS or Docker access needed."""
import io
import json
from unittest.mock import Mock, call

import pytest

from scripts import staging_cd as cd


@pytest.mark.parametrize("change,expected", [
    ({}, True), ({"head_sha": "older"}, False), ({"event": "pull_request"}, False),
    ({"conclusion": "failure"}, False), ({"status": "in_progress"}, False),
    ({"head_branch": "feature"}, False),
])
def test_ci_gate(monkeypatch, change, expected):
    run = dict(head_sha="new", head_branch="main", event="push",
               status="completed", conclusion="success")
    run.update(change)
    payload = json.dumps({"workflow_runs": [run]}).encode()
    monkeypatch.setattr(cd.urllib.request, "urlopen", lambda *a, **kw: io.BytesIO(payload))
    assert cd.approved("new") is expected


@pytest.fixture
def staging(tmp_path, monkeypatch):
    monkeypatch.setattr(cd, "STATE", tmp_path)
    monkeypatch.setattr(cd, "PENDING", tmp_path / "pending.json")
    monkeypatch.setattr(cd, "FAILED", tmp_path / "failed")
    values = {"origin": cd.REMOTE, "--untracked-files=no": "", "--show-current": "main",
              "HEAD": "old", "refs/heads/main": "new", "FETCH_HEAD": "new"}
    monkeypatch.setattr(cd, "read", lambda *args: values[args[-1]])
    for name in ("run", "build", "deploy", "approved", "idle"):
        monkeypatch.setattr(cd, name, Mock(return_value=True))
    return values


def test_worker_becoming_busy_delays_cutover(staging):
    cd.idle.side_effect = [True, False]
    cd.main()
    cd.build.assert_called_once_with("new")
    cd.deploy.assert_not_called()


def test_successful_ci_deploys_exact_revision(staging):
    cd.main()
    cd.approved.assert_called_once_with("new")
    cd.deploy.assert_called_once_with("old", "new")


def test_unapproved_commit_never_builds(staging):
    cd.approved.return_value = False
    cd.main()
    cd.build.assert_not_called()
    cd.deploy.assert_not_called()


def test_failed_readiness_restores_checkout_and_image(tmp_path, monkeypatch):
    monkeypatch.setattr(cd, "PENDING", tmp_path / "pending.json")
    monkeypatch.setattr(cd, "FAILED", tmp_path / "failed")
    monkeypatch.setattr(cd, "run", Mock())
    monkeypatch.setattr(cd, "read", Mock(side_effect=["app", "image-id", "old"]))
    monkeypatch.setattr(cd, "activate", Mock(side_effect=[RuntimeError("unhealthy"), None]))
    with pytest.raises(RuntimeError, match="unhealthy"):
        cd.deploy("old", "new")
    cd.run.assert_any_call("git", "switch", "main")
    assert cd.activate.call_args_list == [call(cd.CANDIDATE, "app"), call(cd.BACKUP, "app")]
    assert cd.FAILED.read_text() == "new"
    assert not cd.PENDING.exists()
