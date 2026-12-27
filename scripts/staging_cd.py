"""EC2 staging pull deployment. Run from the staging checkout via systemd."""
import json
from pathlib import Path
import subprocess
import tempfile
import urllib.request

REPO = "Snipy19/faultquorum"
REMOTE = f"https://github.com/{REPO}.git"
SERVICE = "incident-api"
CONTAINER = "incident-response-api"
CANDIDATE = "faultquorum-staging:candidate"
BACKUP = "faultquorum-staging:rollback"
STATE = Path.home() / ".local/state/faultquorum"
PENDING = STATE / "pending.json"
FAILED = STATE / "failed"
COMPOSE = ("docker", "compose")


def run(*args, **kwargs):
    subprocess.run(args, check=True, **kwargs)


def read(*args):
    return subprocess.check_output(args, text=True, timeout=45).strip()


def approved(sha):
    url = (f"https://api.github.com/repos/{REPO}/actions/workflows/ci.yml/runs"
           f"?branch=main&event=push&head_sha={sha}&per_page=1")
    with urllib.request.urlopen(url, timeout=15) as response:
        runs = json.load(response)["workflow_runs"]
    if not runs:
        return False
    latest = runs[0]
    return (latest["head_sha"] == sha and latest["head_branch"] == "main"
            and latest["event"] == "push" and latest["status"] == "completed"
            and latest["conclusion"] == "success")


def idle():
    code = """from db.database import get_connection
with get_connection() as conn:
    row = conn.execute("SELECT COUNT(*) AS active FROM analysis_jobs WHERE status IN ('queued','running')").fetchone()
    print(row['active'])
"""
    return read("docker", "exec", CONTAINER, "python", "-c", code).splitlines()[-1] == "0"


def build(sha):
    # Never send the live .env, certificates or local database to the builder.
    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory) / "source"
        source.mkdir()
        with tempfile.TemporaryFile() as archive:
            run("git", "archive", "--format=tar", sha, stdout=archive)
            archive.seek(0)
            run("tar", "-xf", "-", "-C", str(source), stdin=archive)
        # Compose provides BuildKit on the staging host even without buildx.
        config = Path(directory) / "build.json"
        config.write_text(json.dumps({"services": {SERVICE: {
            "image": CANDIDATE,
            "build": {"context": str(source), "labels": {"org.opencontainers.image.revision": sha}},
        }}}))
        run(*COMPOSE, "-p", "faultquorum-build", "-f", str(config), "build", SERVICE,
            timeout=1200)


def activate(tag, image):
    run("docker", "tag", tag, image)
    run(*COMPOSE, "up", "-d", "--no-build", "--wait", "--wait-timeout", "90",
        SERVICE, timeout=135)
    if read("docker", "inspect", "-f", "{{.Image}}", CONTAINER) != read(
            "docker", "image", "inspect", "-f", "{{.Id}}", tag):
        raise RuntimeError("Unexpected image running")
    with urllib.request.urlopen("http://127.0.0.1:8000/health/ready", timeout=5) as response:
        if response.status != 200 or json.load(response).get("status") != "ready":
            raise RuntimeError("Readiness failed")


def recover():
    transaction = json.loads(PENDING.read_text())
    sha = transaction["sha"]
    main = read("git", "rev-parse", "refs/heads/main")
    if main == sha:
        # The healthy revision was promoted before an interruption.
        run("git", "switch", "main")
    elif main == transaction["previous"]:
        print("Restoring previous staging checkout and container", flush=True)
        run("git", "switch", "main")
        activate(BACKUP, transaction["image"])
        FAILED.write_text(sha)
    else:
        raise RuntimeError("Staging branch changed during deployment")
    PENDING.unlink()


def deploy(previous, sha):
    image = read(*COMPOSE, "config", "--images", SERVICE)
    if not image or "\n" in image:
        raise RuntimeError("Expected one Compose image")
    run("docker", "tag", read("docker", "inspect", "-f", "{{.Image}}", CONTAINER), BACKUP)
    tmp = PENDING.with_suffix(".tmp")
    tmp.write_text(json.dumps(dict(sha=sha, previous=previous, image=image)))
    tmp.replace(PENDING)
    try:
        # main stays at the rollback revision until health checks pass.
        run("git", "switch", "--detach", sha)
        activate(CANDIDATE, image)
        run("git", "update-ref", "refs/heads/main", sha, previous)
        run("git", "switch", "main")
        PENDING.unlink()
        print(f"Deployed {sha}", flush=True)
    except Exception:
        recover()
        raise


def main():
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    if read("git", "remote", "get-url", "origin") != REMOTE:
        raise RuntimeError("Unexpected staging origin")
    if read("git", "status", "--porcelain", "--untracked-files=no"):
        raise RuntimeError("Tracked staging changes require review")
    if PENDING.exists():
        recover()
        return
    if read("git", "branch", "--show-current") != "main":
        raise RuntimeError("Expected main checkout")
    previous = read("git", "rev-parse", "HEAD")
    sha = read("git", "ls-remote", "--exit-code", "origin", "refs/heads/main").split()[0]
    if previous == sha or (FAILED.exists() and FAILED.read_text() == sha):
        return
    if not approved(sha) or not idle():
        print("Waiting for successful CI and an idle worker", flush=True)
        return
    run("git", "fetch", "--no-tags", "origin", "main")
    if read("git", "rev-parse", "FETCH_HEAD") != sha:
        return
    run("git", "merge-base", "--is-ancestor", previous, sha)
    build(sha)
    if (read("git", "ls-remote", "origin", "refs/heads/main").split()[0] == sha
            and read("git", "rev-parse", "HEAD") == previous and idle()):
        deploy(previous, sha)


if __name__ == "__main__":
    main()
