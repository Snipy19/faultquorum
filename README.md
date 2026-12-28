# FaultQuorum

**An evidence-grounded incident investigation workspace for developers and on-call engineers.**

When a service starts timing out, the first error in the logs rarely tells the whole story. FaultQuorum takes a log excerpt, investigates plausible causes in parallel, and produces a report that shows what the logs support, what still needs validation, and what an engineer can check next.

[Open FaultQuorum on Vercel](https://faultquorum-app.vercel.app/) · [Open AWS staging](https://faultquorum.tail8e3087.ts.net/) · [View CI runs](https://github.com/Snipy19/faultquorum/actions/workflows/ci.yml)

![FaultQuorum public landing page](docs/screenshots/overview.png)

## Contents

- [What FaultQuorum solves](#what-faultquorum-solves)
- [Walk through an investigation](#walk-through-an-investigation)
- [Architecture](#architecture)
- [How the investigation works](#how-the-investigation-works)
- [Technology and design decisions](#technology-and-design-decisions)
- [Security and reliability](#security-and-reliability)
- [Run locally](#run-locally)
- [API reference](#api-reference)
- [Deployment and operations](#deployment-and-operations)
- [Testing and performance evidence](#testing-and-performance-evidence)
- [Project layout](#project-layout)
- [Credits](#credits)

## What FaultQuorum solves

A developer investigating a burst of checkout failures may need to compare connection pool metrics, upstream timeouts, recent deploys, and resource saturation. That work involves more than summarizing error lines. It requires distinguishing symptoms from causes and deciding what evidence to collect next.

FaultQuorum was built to turn that initial triage into a repeatable workflow. It uses agents to examine different angles, reconciles conflicting findings, and gives the operator a report they can revisit or share. The operator decides whether to act on any recommendation.

## Walk through an investigation

1. **Sign in.** Use an account with email verification or sign in with Google where configured. Password reset uses an email code.
2. **Submit a log.** Paste a redacted excerpt or upload a supported plain-text file. The workspace accepts up to 250,000 characters. Choose Adaptive production mode for a normal investigation.
3. **Follow the run.** The new entry appears immediately in the sidebar. The worker publishes progress as stages finish. You can read an older incident while the new investigation runs and return to it from the sidebar.
4. **Review the evidence.** Open the report to see the detected anomaly, investigation findings, likely cause, recommended checks, and any human-review flag. Export it as PDF, Markdown, or plain text.
5. **Manage your history.** Return to reports after signing in again or delete reports you own. Account settings include username changes, pricing, and anonymous feedback.

The Free plan allows **five analyses per account per UTC day**. After the fourth submission the workspace displays the remaining analysis and a pricing link. After the fifth it locks new log entry, uploads, and submissions until the quota resets. Existing reports stay available. Paid plans are listed as coming soon.

| Sign-in | Investigation workspace |
| --- | --- |
| ![Public FaultQuorum sign-in screen](docs/screenshots/sign-in.png) | ![FaultQuorum log editor and incident history using demo data](docs/screenshots/workspace.png) |

The sign-in and landing images were captured from the public app. The workspace screenshot uses a local fixture with synthetic history.

### Try this sample

```log
2026-06-08T14:02:07Z WARN checkout-api db_pool active=30 max=30 wait_ms=2800
2026-06-08T14:02:11Z ERROR checkout-api db_pool acquire timeout after 3000ms
2026-06-08T14:02:15Z WARN ingress checkout-api HTTP 503 rate rose from 0.3% to 8.1%
2026-06-08T14:02:19Z INFO checkout-api cpu_pct=39 memory_pct=62 restarts=0
```

Pool saturation is a useful lead in this example. The excerpt gives no direct evidence of why the connections stayed busy, so slow queries, lock waits, connection leaks, and increased demand still need to be checked.

## Architecture

```mermaid
flowchart LR
    User["Browser"] --> V["Vercel public entry"]
    User --> H["AWS staging HTTPS"]
    V --> H
    H --> API

    subgraph EC2["AWS EC2 · Docker Compose"]
        API["FastAPI · UI, auth, jobs, reports"]
        W["Analysis worker"]
        G["LangGraph workflow"]
        W --> G
        G --> F["FAISS index and embeddings"]
    end

    API --> DB[("PostgreSQL · Amazon RDS")]
    W --> DB
    G --> L["Groq model API"]
    API --> O["Google Identity"]
    API --> M["SMTP email"]
    EC2 --> C["CloudWatch Logs"]
    C --> S["CloudWatch alarms and SNS email"]
```

**Request path.** The browser submits to FastAPI. The API validates the session and the log, reserves an allowance and persists the job. The worker claims jobs from the database, streams stage events into job state, and saves completed incident data. The browser polls the job status independently of the history view.

**Deployment path.** AWS hosts the API, worker and database. Vercel exposes another public entry for the app and forwards traffic to AWS. Both public URLs rely on staging being online. In local development, Compose runs the API and worker together and mounts the SQLite database directory. A separate worker process is supported when sharing an appropriate database.

## How the investigation works

```mermaid
flowchart TD
    A["Validated log"] --> B["Triage and investigation planning"]
    B --> D{"Anomaly detected?"}
    D -->|No| N["Finish with triage result"]
    D -->|Yes| R["Dynamic investigation routing"]
    R --> I1["Investigator · angle 1"]
    R --> I2["Investigator · angle 2"]
    R --> I3["Investigator · additional angles"]
    I1 --> J["Aggregate findings"]
    I2 --> J
    I3 --> J
    J --> K["Suggest remediation and checks"]
    K --> P["Write report"]
```

| Stage | Work performed | Why it exists |
| --- | --- | --- |
| Triage and planning | Detect an anomaly and select investigation angles from the available evidence. | Avoid launching a full investigation for routine events. |
| Dynamic routing | Use LangGraph `Send` to give each investigator its own angle and focused log context. | The work scales with the incident and lets relevant angles run in parallel. |
| Investigation and retrieval | Examine the selected log slice and retrieve similar historical patterns through FAISS. | Historical examples can guide checks while the submitted incident remains the source of direct evidence. |
| Aggregation | Reconcile findings, keep track of alternatives and identify missing evidence. | Parallel agents can surface overlapping or conflicting hypotheses. |
| Remediation | Propose checks and corrective actions with evidence and review cues. | The operator needs enough context to decide how to validate a proposed change. |
| Report writing | Create a structured incident result and render shareable formats from stored data. | Readers can inspect the same findings across the workspace and exports. |

Confidence indicators are evidence-based model judgments. Treat them as review cues. If evidence is missing, use the report to decide what to measure or inspect next.

## Technology and design decisions

| Technology | Role in FaultQuorum |
| --- | --- |
| Python, FastAPI, Pydantic and Uvicorn | Serve the application, validate typed requests, expose job and report endpoints, and run the HTTP service. |
| HTML, CSS and JavaScript | Responsive workspace with submission progress, incident history, account management, and accessibility-aware motion. |
| LangGraph | Conditional routing, parallel investigation, aggregation and report generation over typed incident state. |
| Groq | Hosted model inference for investigation stages. The model and timeout are configurable. |
| FAISS and Sentence Transformers | Vector similarity search over historical log patterns, with MiniLM embeddings. |
| SQLite and PostgreSQL | SQLite keeps local development simple. PostgreSQL on RDS persists staging users, job state and reports. |
| ReportLab | PDF report output alongside Markdown and plain-text rendering. |
| Google Identity and SMTP | Google sign-in and email codes for verification or account recovery. |
| Docker and Docker Compose | Reproducible runtime, local persistence and EC2 service management. |
| Tailscale HTTPS, Vercel, AWS EC2 and RDS | Public access and staging compute and storage. |
| CloudWatch and SNS | Centralized application logs and staging infrastructure alerts. |
| GitHub Actions, GHCR and systemd | CI verification, version-tag image publishing and a CI-gated staging rollout. |

## Security and reliability

- **Credential hygiene.** Submit synthetic or redacted logs. The UI and API check inputs for sensitive patterns. Configuration and credentials belong in the environment. Keep logs, screenshots and fixtures free of secrets.
- **Access boundaries.** Browser authentication uses an HttpOnly cookie. Incident operations are scoped to the signed-in user. Admin access is restricted to the configured, verified Google account.
- **Jobs and retries.** Database-backed jobs outlive the browser tab. Idempotency keys let clients retry a submission without intentionally consuming another slot for the same request. Active sidebar state belongs to the open dashboard tab. After reload, saved reports are available as they complete.
- **Usage controls.** The server enforces the daily analysis limit. Email and login flows use rate limiting. The UI reloads the current account allowance to keep the submission controls in sync.
- **Feedback.** The admin console receives anonymous feedback. Avoid placing credentials or private log excerpts in feedback.
- **Operator control.** FaultQuorum produces advisory recommendations and report exports. An engineer validates findings and decides whether to make changes.

## Run locally

Install Git and Docker Desktop with Docker Compose. A Groq API key is needed for real model-backed runs. Configure email and Google only for the auth flows you want to exercise.

```powershell
git clone https://github.com/Snipy19/faultquorum.git
Set-Location faultquorum
Copy-Item .env.example .env
# Edit .env with your local credentials before starting.
docker compose up --build
```

Open [the local app](http://127.0.0.1:8000/). Check [liveness](http://127.0.0.1:8000/health/live) and [readiness](http://127.0.0.1:8000/health/ready). Run `docker compose down` to stop the local stack. SQLite persists under the mounted `db/` path.

| Variable | Purpose |
| --- | --- |
| `ENVIRONMENT`, `JWT_SECRET_KEY`, `CORS_ORIGINS` | Local or production configuration, session signing and approved browser origins. |
| `DATABASE_URL` | Set for PostgreSQL. Leave blank for the normal local SQLite setup. |
| `GROQ_API_KEY`, `GROQ_MODEL`, `GROQ_TIMEOUT_SECONDS` | Model access and runtime selection. |
| `GOOGLE_CLIENT_ID`, `ADMIN_GOOGLE_EMAIL` | Google sign-in and optional admin access. |
| `EMAIL_ADDRESS`, `EMAIL_APP_PASSWORD` | SMTP delivery for account codes. |
| `ANALYSIS_WORKER_ENABLED` | Enable the embedded worker. A separate worker can run with `python -m services.worker_runner`. |

See [the environment template](.env.example) and [Docker notes](DOCKER.md).

## API reference

| Endpoint | Purpose |
| --- | --- |
| `POST /analyze/jobs` | Queue an investigation and get a job ID. The browser sends an idempotency key. |
| `GET /analyze/jobs/{job_id}` | Read state, progress events and the completed incident ID. |
| `DELETE /analyze/jobs/{job_id}` | Request cancellation. |
| `GET /incidents` and `GET /incidents/{incident_id}` | Browse or open your stored reports. |
| `GET /incidents/{incident_id}/report?format=pdf` | Export a report. Also supports `md` and `txt`. |
| `DELETE /incidents/{incident_id}` | Delete an incident you own. |
| `GET /account/analysis-usage` | Read used, remaining and reset time for your account. |
| `GET /health/live` and `GET /health/ready` | Check process liveness and service readiness. |

## Deployment and operations

1. A push to `main` triggers source compilation, dependency checks, automated tests, PostgreSQL integration and a Docker smoke test.
2. An EC2 systemd timer checks that the exact revision passed CI. The host builds a candidate from a Git archive and checks that the worker is idle before replacing the container.
3. The deploy script checks readiness before promoting the revision. If activation fails, it restores the previous image and checkout. Database restoration is a separate operation.
4. The staging API and worker use private RDS PostgreSQL. Backups provide a recovery path for stored data.
5. CloudWatch receives app logs. Staging alarms cover EC2 status checks and low RDS free storage, with SNS email notifications.
6. A version tag publishes a GHCR image through a separate release workflow.

This is a single-host staging deployment. A container rollout can briefly interrupt requests. Vercel traffic depends on the same staging API, so stopping EC2 or RDS affects interactive use on both public URLs. See the [staging deployment runbook](deploy/README.md) and [CloudWatch Compose override](docker-compose.cloudwatch.yml).

## Testing and performance evidence

```powershell
python -m pip install -r requirements.txt
python -m pytest -q
python -m pip check
git diff --check
```

- **API and persistence.** The test suite covers authentication, guardrails, the analysis worker, database behavior, PostgreSQL integration and report export.
- **Workflow behavior.** Routing, scaling, model retries, retrieval caching and telemetry each have automated coverage. Live model tests are opt-in with `RUN_LIVE_LLM_TESTS=1` and a real model key.
- **Deployment evidence.** The public [CI run history](https://github.com/Snipy19/faultquorum/actions/workflows/ci.yml) shows checks for individual revisions. The tests also exercise staging release and rollback logic.
- **Reproducible benchmarks.** The local load runner targets 1, 10, 25, 50 and 100 investigators by default. It records queue and execution timing, provider token usage when available, and sampled memory. These are test targets. Run the benchmark on a specified host and commit before drawing capacity conclusions. See the [benchmark workflow](benchmarks/README.md).

## Project layout

| Path | Responsibility |
| --- | --- |
| [main.py](main.py), [auth.py](auth.py) | API routes, account flows, session handling and access checks. |
| [graph.py](graph.py), [state.py](state.py), [agents/](agents/) | Graph definitions, incident state and investigation agents. |
| [db/](db/), [services/](services/) | Persistence, job execution and service integrations. |
| [vectorstore/](vectorstore/) | Index building and retrieval. |
| [frontend/](frontend/), [showcase/](showcase/) | Application UI, visual assets and public landing page. |
| [tests/](tests/), [benchmarks/](benchmarks/) | Automated verification and load measurement. |
| [deploy/](deploy/), [.github/workflows/](.github/workflows/) | Staging deploy automation and CI/release workflows. |

## Credits

Designed and built by **Dhruv Raj Ghai (Dhruvvv)**.

[LinkedIn](https://www.linkedin.com/in/dhruv-raj-ghai-0403591bb/) · [GitHub](https://github.com/Snipy19) · [dhruvvv19.work@gmail.com](mailto:dhruvvv19.work@gmail.com)
