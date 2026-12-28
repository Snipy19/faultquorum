# FaultQuorum

**From service logs to an incident report an engineer can verify.**

FaultQuorum is an incident investigation workspace for developers and on-call engineers. It queues submitted log excerpts for asynchronous analysis, uses LangGraph to evaluate plausible causes in parallel, and stores a report with supporting evidence, missing validation, and remediation checks.

[Open FaultQuorum on Vercel](https://faultquorum-app.vercel.app/) · [Open AWS staging](https://faultquorum.tail8e3087.ts.net/) · [View CI runs](https://github.com/Snipy19/faultquorum/actions/workflows/ci.yml)

![FaultQuorum public landing page](docs/screenshots/overview.png)

## Contents

- [What FaultQuorum solves](#what-faultquorum-solves)
- [Walk through an investigation](#walk-through-an-investigation)
- [Architecture](#architecture)
- [Job lifecycle and failure handling](#job-lifecycle-and-failure-handling)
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

### Staging topology

[![Staging architecture showing both public entry points, EC2, private RDS and external integrations](docs/architecture/deployment.png)](docs/architecture/deployment.png)

Click the diagram to open the full-size image.

| Boundary | Responsibilities |
| --- | --- |
| Browser and public entry | Serve the workspace over the AWS HTTPS origin or through Vercel. Submit logs and poll job status independently of the report currently open. |
| EC2 application runtime | FastAPI handles validation, authentication, account usage, job submission, and report export. The embedded worker imports the model and retrieval stack when it starts executing a job. |
| PostgreSQL on RDS | Store accounts, quota counters, jobs, progress events, and reports. The worker claims jobs and writes results through the same persistence layer as the API. |
| Model and retrieval | LangGraph runs the investigation. Investigators use a local FAISS index for historical context and send scoped inputs to the configured Groq model. |
| External integrations | Google Identity supports sign-in, SMTP delivers account codes, and CloudWatch and SNS handle operational logs and alerts. |

Local Compose uses the same application and embedded worker with a mounted SQLite database. A standalone worker process is available for a split deployment with a shared database. Both public URLs rely on the single staging stack, so the EC2 runtime and RDS database must be reachable for signed-in workflows.

## Job lifecycle and failure handling

| State or event | What the application does |
| --- | --- |
| Submit | Validate the log and session. Reserve quota and insert the job together. A replay of the same idempotency key and payload returns the existing job. Reusing the key with a different payload returns a conflict. |
| Queued to running | The worker claims a queued row with a conditional update. The browser can keep polling while the user reads an earlier incident. |
| Progress and recovery | The worker records stage events and heartbeats. Recovery logic can requeue stale work or finalize an outstanding cancellation. |
| Cancel or fail | A queued job can be cancelled immediately. A running job observes cancellation at execution checkpoints. The API retains the job outcome for status polling. |
| Complete | The completion update and incident insert run in one database transaction. The report becomes available in account history, with export formats generated from the saved result. |

The browser makes its own sidebar entry as soon as submission starts. The persistent record begins when the API accepts the job. [Database implementation](db/database.py) · [Worker implementation](services/analysis_worker.py)

## How the investigation works

[![Investigation workflow showing triage, the no-anomaly branch, parallel investigators and final report](docs/architecture/investigation.png)](docs/architecture/investigation.png)

| Stage | Work performed | Why it exists |
| --- | --- | --- |
| Triage and planning | Detect an anomaly and select investigation angles from the available evidence. | Avoid launching a full investigation for routine events. |
| Dynamic routing | Use LangGraph `Send` to give each investigator its own angle and focused log context. | The work scales with the incident and lets relevant angles run in parallel. |
| Investigation and retrieval | Examine the selected log slice and retrieve similar historical patterns through FAISS. | Historical examples can guide checks while the submitted incident remains the source of direct evidence. |
| Aggregation | Reconcile findings, keep track of alternatives and identify missing evidence. | Parallel agents can surface overlapping or conflicting hypotheses. |
| Remediation | Propose checks and corrective actions with evidence and review cues. | The operator needs enough context to decide how to validate a proposed change. |
| Report writing | Create a structured incident result and render shareable formats from stored data. | Readers can inspect the same findings across the workspace and exports. |

Confidence indicators are evidence-based model judgments. Treat them as review cues. If evidence is missing, use the report to decide what to measure or inspect next.

### What a report helps establish

| Report output | Checkout example |
| --- | --- |
| Observation | The database pool reached its configured limit before acquisition timeouts and a rise in HTTP 503s. |
| Working hypothesis | Slow queries or long-lived transactions could be holding connections. |
| Missing evidence | Query latency, pool wait duration over time, and transaction or lock data are needed to distinguish the possibilities. |
| Verification step | Align query and transaction telemetry with the timeout window, then check whether pool wait and HTTP errors fall after a validated corrective change. |

These rows illustrate the sample investigation. Each real report depends on the submitted logs, retrieval context, and model output.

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

### Engineering trade-offs

| Decision | Benefit | Operating cost |
| --- | --- | --- |
| Database-backed queue | Jobs, quotas and report writes can share transactional boundaries. Local development needs only SQLite. | Job claiming and browser polling put additional load on the database. Monitor queue wait and execution time separately. |
| Evidence-driven fan-out | Each investigator works on a focused angle. Independent checks can finish in parallel. | Broader plans increase model calls and token usage. Compare workload sizes with the load runner. |
| Embedded staging worker | Compose manages a single application service on EC2 and the worker can share the runtime image. | Application rollouts briefly affect availability. A standalone worker is available for deployments that need separate scaling. |
| Stored report results | Reopening and exporting a report uses the stored result. Users can revisit an investigation without running the model again. | Reports describe the submitted evidence at analysis time. Fresh telemetry requires a fresh investigation. |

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
- **Deployment evidence.** The linked run covers the revision that shipped the daily quota lock. The repository also includes deploy and rollback tests. [Application CI run](https://github.com/Snipy19/faultquorum/actions/runs/52391450172) · [Staging CD tests](tests/test_staging_cd.py)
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
