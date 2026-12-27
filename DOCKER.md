# Docker development

The project can run locally in a reproducible container. Docker does not copy
`.env`, OAuth credentials, runtime reports, or the local SQLite database into
the image.

## Prerequisites

Install Docker Desktop, then confirm:

```powershell
docker --version
docker compose version
```

## Start the service

Ensure `.env` contains the required local credentials, then run:

```powershell
docker compose up --build
```

The image uses a CPU-only PyTorch wheel because the current deployment target
does not provide an NVIDIA GPU. Test-only packages are kept out of the image,
which reduces dependency downloads and runtime image size.

Open the website at:

```text
http://127.0.0.1:8000/ui/login.html
```

The API health check is available at:

```text
http://127.0.0.1:8000/
```

Container readiness, including a real persistence check, is available at:

```text
http://127.0.0.1:8000/health/ready
```

The container healthcheck uses `/health/ready`; `/health/live` is a
process-only liveness probe.

New username/password accounts require an email verification code before
creation. Set `EMAIL_ADDRESS` and `EMAIL_APP_PASSWORD` in the server's `.env`
for the Gmail sender, then recreate the container to apply the settings.
Sign up with an inbox you can access, check that login fails before
verification, and enter the delivered code to confirm sign-in. Existing
accounts can still sign in with their previous credentials.

## Private admin dashboard

Set `ADMIN_GOOGLE_EMAIL` to the administrator's Google email in the server
environment and recreate the app container. Leave it blank to disable access.
Google sign-in with that verified email adds an **Admin** link to the dashboard.
Existing sessions need a fresh Google sign-in after enabling admin access.
Rotate any exposed signing secret before enabling admin access. Rotation
invalidates existing sessions and can invalidate outstanding email codes.

The dashboard reports aggregate counts, recent analysis failure types, and the
state of the API's embedded worker. Active users are distinct authenticated
accounts that made a request in the last 15 minutes.

## CloudWatch logs on EC2 staging

Create the `/faultquorum/staging/app` log group in Mumbai with seven-day
retention. Attach an EC2 role that grants `logs:CreateLogStream` and
`logs:PutLogEvents` for streams in that group. Docker uses the instance profile.

On the staging clone, enable the Compose override and recreate the API:

```bash
ln -s docker-compose.cloudwatch.yml docker-compose.override.yml
docker compose up -d --force-recreate --no-build incident-api
```

Check `/health/ready`, then look for startup and health-request messages in the
`incident-api` stream. Docker uses a bounded, non-blocking buffer so a logging
failure does not block application output. Buffered messages can be dropped
if the buffer fills. To revert this setup, unlink the override symlink and
recreate the API.

## Publishing a release image

The release workflow publishes a versioned image to GitHub Container Registry
only when a version tag is pushed. Ordinary commits do not publish or deploy
anything.

```powershell
git tag v0.1.0
git push origin v0.1.0
```

The image is published as:

```text
ghcr.io/snipy19/faultquorum:v0.1.0
```

AWS deployment is intentionally not claimed here. ECS/EKS service details,
region, networking, database, and secrets must be configured before a deploy
workflow can safely roll out this image.

## Stop the service

```powershell
docker compose down
```

The current Compose file mounts `./db` for local SQLite persistence. During
AWS deployment, remove that mount and set `DATABASE_URL` to the RDS
PostgreSQL connection string instead. Leaving `DATABASE_URL` empty keeps the
local SQLite path for development.

When `ENVIRONMENT=production`, startup requires the real JWT, PostgreSQL,
Groq, Google OAuth, email, and CORS settings. Localhost origins, wildcard CORS,
SQLite, or missing credentials fail fast instead of allowing a partially fake
production deployment to start.

For a split deployment, set `ANALYSIS_WORKER_ENABLED=false` on the API service
and run the same image with:

```text
python -m services.worker_runner
```

The worker consumes the durable analysis queue from the shared database. The
default remains enabled for the local one-container workflow.

## Safe analysis retries

`POST /analyze/jobs` accepts an optional `Idempotency-Key` header. Reuse the
same key and request body when retrying an uncertain submission: the API
returns the existing job ID rather than scheduling another analysis. A key
reused with different input returns HTTP 409. Keys are scoped to each account
and stored as hashes. The browser generates a fresh key for each new analysis.

## AWS staging handoff

1. Begin with one API task using the embedded worker and a fresh staging
   PostgreSQL database. Keep the SQLite database as the local development data
   source. Configure the service health check to use `/health/ready` and set
   `ENVIRONMENT=production`. Keep task access restricted to the load balancer
   and configure `FORWARDED_ALLOW_IPS` for only the trusted proxy addresses.
2. Supply the generated JWT secret, database URL, Groq key and model, Google
   client ID, SMTP credentials, and HTTPS CORS origin through deployment
   configuration and a secret manager. Register the staging origin with Google.
   Allow outbound access to Groq, Google, the embedding model repository, and
   the configured SMTP endpoint. The embedding model initializes on the first
   retrieval and can make a cold analysis slower.
3. Verify the API and UI over HTTPS, a real analysis through Groq and FAISS,
   browser sign-in and OTP delivery, report export, cancellation, and retrying
   the same submission. Compare queue wait, provider errors, and memory before
   increasing concurrency. CI exercises the built image with a disposable
   SQLite database and checks PostgreSQL compatibility separately.
4. Keep the previous image available for rollback. Production traffic, local
   data migration, and multiple worker replicas each require a separate rollout
   decision. Run benchmarks against a controlled non-production environment.
