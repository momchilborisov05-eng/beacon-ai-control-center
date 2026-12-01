# Beacon: one control center for many AI apps (design)

Date: 2026-12-01. Owner: Momchil Borisov. Status: waiting for approval.

## Intent and why

Momchil has 18 portfolio projects. Six of them are AI services that each keep their own record of
runs, tokens, cost and quality in their own SQLite database, each with a different schema and its
own dashboard. Nothing looks across them. Beacon is the layer above: it collects those records
from every service, puts them into one warehouse, watches cost, speed, errors and answer quality,
raises alerts, and can block a release when quality drops.

The second reason is the CV. The job ads Momchil applies to (AI engineer intern, data intern,
automation, monitoring) ask for things his projects do not show yet: data work with pandas,
machine learning with scikit-learn, PostgreSQL, a multi-service Docker Compose setup, and
dashboards in Power BI. Beacon must use each of these for a real purpose, so that listing them on
the CV is true.

## Goals

1. Collect run records from six existing projects without changing their code.
2. Store them in one warehouse with one schema (PostgreSQL in Docker, SQLite for tests and the
   offline demo).
3. Show one dashboard: cost, calls, latency, error rate and quality per service and over time.
4. Detect unusual days and runs with a scikit-learn model, and forecast when a budget runs out.
5. Evaluate rules (budgets, error rate, quality drop) and open alerts.
6. Provide a release gate: a CLI command that exits non-zero when quality fell or an alert is
   open, for use in CI.
7. Export a Power BI-ready dataset (star schema as CSV, plus a written guide with the measures).
8. Run fully offline with generated demo data, like every other project in the portfolio.

## Non-goals

- No changes inside the six existing repositories.
- No user accounts, roles or multi-tenant features.
- No Kubernetes, no cloud deployment, no OpenTelemetry collector.
- No `.pbix` file: Power BI Desktop is needed to make one, so Momchil builds the report himself
  from the guide. Only then does "Power BI" go on the CV.
- No calls to the Claude API in the core path. An optional incident summary may use it, with a
  rule-based fallback, as Log Sentinel does.

## Anti-goals

- A dashboard over fake numbers that never touches the real projects. The adapters must read the
  real schemas of the real projects.
- Buzzwords on the CV that the code does not back up.
- A project Momchil cannot explain in an interview. The repo includes `docs/HOW-IT-WORKS.md`,
  a plain-language walkthrough.

## Constraints

- Python 3.11+, FastAPI, pytest, ruff, MIT licence, Dockerfile, docker-compose, GitHub Actions
  CI, `.env.example`, README in the same structure as the other projects.
- Frontend follows the portfolio convention: server-rendered page, vanilla JS, Chart.js.
- Folder: `portfolio/19-ai-control-center`, package name `beacon`.
- Nothing is pushed to GitHub or published without Momchil's explicit yes.
- Every number that later goes on the CV (tests, adapters, detection scores) must come from a
  command in the repo that reproduces it.

## Approaches considered

| | Approach | Trade-off |
|---|---|---|
| A | **Pull adapters** read each project's existing SQLite file (read-only) or its existing JSON API, and map the rows to one schema. | No change to the six repos; shows real ETL over six different schemas. Data arrives in batches, not live. |
| B | Push SDK: each project is edited to send events to Beacon on every call. | Live data, but touches six repos and their 750 tests, and the result depends on all of them running. |
| C | Proxy: all Claude calls go through Beacon. | Sees every call, but sees no quality data or approvals, and is a single point of failure. |

Chosen: **A**, plus a small ingest endpoint (`POST /api/ingest/events`) so a new project can
push events without an adapter. Momchil picked the control-center idea; the choice of A over B
and C is the builder's call, for the reason in the table.

## What the sources contain today (read from the repos)

| Source | Where | Useful columns |
|---|---|---|
| Ask Your Database | `questions` | status, error, model, input/output/cached tokens, cost_usd, elapsed_ms, created_at |
| E-commerce Ops Agent | `runs` | workflow, status, duration_ms, llm_calls, tool_calls, tokens, cost_usd, started_at |
| PR Copilot | `reviews` | status, risk, model, tokens, model_calls, cost_usd, duration_ms, created_at |
| Agentic AI Hub | `runs`, `approvals`, `eval_runs` | status, model, usage_json, created_at; approval status; eval summary |
| Agent Eval Lab | `runs`, `scenario_results` | agent_version, model, usage_json, passed per scenario |
| Log Sentinel | HTTP API | `POST /api/ingest/metrics` accepts metric points (Beacon sends its own metrics there, optional) |

Checked against the real database files on 2026-12-01 (builder check, done by the author
because the reviewer subagent could not start):

- Timestamps come in three formats: `2026-10-29T17:23:32Z`, `2026-11-25 08:03:48` (no zone,
  treated as UTC) and `2026-10-29T17:29:37+00:00`. Adapters normalise all to UTC.
- Agentic AI Hub `usage_json` holds `input_tokens, output_tokens, cache_read_tokens, cost_usd,
  model_calls, tool_calls, active_seconds`. Agent Eval Lab `usage_json` in demo mode holds only
  `requests` and a note, so Eval Lab is a source of quality rows, not cost rows.
- Eval Lab has 2 runs of 22 scenarios (9 and 18 passed). Hub `eval_runs.summary_json` has
  per-category passed/scenarios counts.
- The real files are small (2 to 44 rows each). They prove the adapters work on real data, but
  they are too few for trends. The dashboard therefore has two data sets, clearly labelled:
  "Demo (generated)" and "Real projects". Numbers quoted on the CV say which one they are from.

Builder's calls (not decided by Momchil): source locations live in `config/sources.yaml`,
defaulting to the sibling project folders; each source can be given as a SQLite path.

## Design

**Warehouse (star schema).** `dim_service`, `dim_model`, `dim_date`; `fact_run` (one row per
run: service, model, started_at, status, duration_ms, llm_calls, tokens in/out/cached, cost_usd,
source_id); `fact_quality` (one row per evaluation: service, suite, agent_version, scenarios,
passed, pass_rate, run_at); `fact_approval`; `alert`; `sync_state` (last row read per source, so
syncing is incremental and safe to repeat). SQLAlchemy Core, so the same code runs on PostgreSQL
and SQLite.

**Adapters.** One class per source behind a shared interface: `fetch(since) -> DataFrame`.
Each reads the source read-only, maps columns with pandas, and returns the common shape. Rows
are upserted on `(service, source_id)`, so a repeated sync never duplicates. A source that is
missing or has an unexpected schema is reported as "unavailable" and does not stop the others.

**Analytics (pandas).** Daily marts per service: calls, cost, cost per call, p50/p95 latency,
error rate, cache hit share, quality pass rate.

**Anomaly detection (scikit-learn).** An IsolationForest over daily feature vectors per service
flags unusual days; a robust z-score names which metric moved. A linear trend over the current
month forecasts the day a monthly budget is exhausted. A benchmark script injects known
incidents into generated data and reports precision and recall, so the claim is measured.

**Rules and alerts.** Rules live in a YAML file: monthly budget per service, maximum error
rate, maximum p95 latency, minimum pass rate, maximum drop in pass rate between two versions
(two-proportion z-test, so small suites do not trigger false alarms). Breaches open alerts;
alerts close when the condition clears.

**Release gate.** `python -m beacon gate --service X` prints a short verdict and exits 1 when
the latest evaluation is significantly worse than the previous one or a critical alert is open.
A sample GitHub Actions job shows it blocking a deploy.

**Outputs.** FastAPI JSON API; one dashboard page (overview, per-service detail, alerts,
quality over versions); `/metrics` in Prometheus text format; `python -m beacon export powerbi`
writes the star schema as CSV with a guide listing relationships and DAX measures; optional
push of Beacon's metrics to Log Sentinel.

**Demo mode.** `python -m beacon demo` generates 30 days of data **in each source's native
schema** into temporary SQLite files, with injected incidents (a cost spike, a latency
regression, a quality drop), then runs the normal sync. The adapters are therefore the same code
in demo and in real use. If the real project databases exist next to the repo, `beacon sync`
reads those instead.

**Docker Compose.** Services: `beacon` (API and dashboard), `postgres`, `worker` (runs sync,
analytics and rules on a schedule).

**Tests.** pytest for every adapter against a fixture in the native schema, for idempotent
sync, marts, detector benchmark thresholds, each rule, the gate exit codes and the API. CI runs
ruff and the tests on SQLite and on a PostgreSQL service container.

## Left to the builder

Module layout, exact column types, chart choices, wording of the dashboard, the demo data
generator's details, and the IsolationForest parameters (as long as the benchmark reports them).

## After the build

1. Momchil reads `docs/HOW-IT-WORKS.md` and runs the demo himself.
2. Momchil builds the Power BI report from the guide (optional, needed for the Power BI claim).
3. With his yes: publish to GitHub, then add Beacon to the CV template with measured numbers.
