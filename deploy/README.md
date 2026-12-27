# EC2 staging continuous deployment

The Ubuntu host polls the public repository every two minutes. GitHub Actions
tests the exact main push, including a PostgreSQL job and a Docker smoke test.
Only a successful push run of ci.yml for the current main SHA permits a build.
The host builds from a Git archive. It does not use the tagged GHCR release.
Keep main and workflow changes restricted to trusted maintainers. Merging
code authorizes running it on the staging host with application credentials.

## Install or update

Use the ubuntu account in the staging checkout named in the service unit.
Review the script and units before installing. The checkout must be clean on
main, with the existing staging .env and Compose overrides in place. The
account needs Git, Python 3, Docker Compose and access to Docker. Both the
origin and the GitHub API must be reachable over HTTPS.

```sh
sudo install -D -m 0755 scripts/staging_cd.py /usr/local/lib/faultquorum/staging_cd.py
sudo install -m 0644 deploy/faultquorum-cd.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now faultquorum-cd.timer
sudo systemctl start faultquorum-cd.service
systemctl list-timers faultquorum-cd.timer
journalctl -u faultquorum-cd.service -n 40 --no-pager
```

Use systemctl to trigger a check. Do not run a second copy manually. Stop the
timer and wait for the service to finish before doing manual maintenance.
The installed script and units stay pinned until an operator updates them.

## Failure handling

The worker must be idle before the build and again before replacement.
This is a single-container rollout with a short interruption. New requests
can still arrive between the last check and replacement. Use a maintenance
window for migrations and keep schema changes backward compatible.

Main stays on the prior revision while the candidate is checked. Failed
activation restores the checkout (including the bind-mounted db directory)
and the saved image. It does not revert database writes or external settings.
A pending transaction is retried on the next invocation after interruption.
If recovery fails, stop the timer, inspect the journal, pending.json and
container health before making any further changes.

The rejected SHA is recorded in ~/.local/state/faultquorum/failed. Push a
corrected commit to resume deployment. To revert a healthy but unwanted
release, use a reviewed Git revert on main. For emergency pauses run
`sudo systemctl disable --now faultquorum-cd.timer`. Monitor Docker disk
usage and keep the rollback image available. These units target staging only.
