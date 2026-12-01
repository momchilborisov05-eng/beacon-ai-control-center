# Beacon

One control center for many AI apps: what they cost, how fast they answer, how
often they fail, and whether the newest version is worse than the last one.

I had five separate AI projects, each with its own SQLite file and its own idea
of a "run". Beacon reads all five, puts them into one warehouse with one schema,
and answers the questions I could not answer before:

- Which app spent the money this month, and when does its budget run out?
- Was yesterday unusual, or just a busy day?
- Did the new agent version really get worse, or was that one unlucky test run?
- Can a CI pipeline refuse a release on that evidence?

## What is inside

| Part | What it does |
| --- | --- |
| **Adapters** | One small reader per source project. Each maps that project's own tables to the shared schema. A missing or broken source is reported, it never stops the others. |
| **Warehouse** | SQLAlchemy Core tables: `fact_run`, `fact_quality`, `fact_approval`, `dim_service`, alerts and sync state. Runs on SQLite (default) or PostgreSQL with the same code. Loads are idempotent upserts. |
| **Marts** | pandas turns raw runs into per-day cost, calls, p50/p95 latency, error rate and cache share. |
| **Detector** | IsolationForest proposes unusual days. A second, statistical check has to confirm each one before anybody is alerted (see below). |
| **Budget forecast** | Month-to-date spend, projected month-end spend (linear fit), and the day the budget runs out. |
| **Rules** | Seven kinds of alert rules in `config/rules.yaml`. Alerts open once, update in place and close themselves when the condition clears. |
| **Release gate** | `python -m beacon gate --service X` exits 1 when quality fell by more than chance explains (two-proportion z-test) or a critical alert is open. Made for CI. |
| **API and dashboard** | FastAPI, a dashboard in plain JavaScript with Chart.js, Prometheus text on `/metrics`, and `POST /api/ingest/events` for apps that prefer to push. |
| **Power BI export** | Five CSV files in a star schema, with a guide for the relationships and DAX measures. |
| **Worker** | Syncs and re-analyses on a timer. Can forward metric points to Log Sentinel. |

## Measured, not claimed

The detector is tested against data where the right answer is known.
`python -m beacon benchmark` generates 20 different months, injects incidents on
known days, loads everything through the real adapters, and compares what was
flagged with what was injected. This is its output:

```
Detector benchmark: 20 generated months of 30 days, 2400 service-days
  injected incidents      80
  found                   71  (recall 88.8%)
  missed, by kind         error_burst 9
  false alarms           3  (precision 96.0%)
  right metric named      100.0% of the found ones
  IsolationForest alone   precision 32.9%, recall 98.8%
  quality drops caught    20 of 20 (release gate)
```

How to read it:

- **IsolationForest alone is not usable for alerting.** It finds almost every
  incident, but two out of three of its flags are ordinary days. The
  confirmation step raises precision from 32.9% to 96.0% and costs ten points
  of recall.
- **All nine misses are error bursts on days with few calls.** Three failures in
  six calls is a 50% error rate, and it is also something that happens by
  chance. The detector uses an exact binomial test, so it does not call that
  proof. The windowed `error_rate` rule looks at several days together and
  catches those cases instead. In the default demo month that is exactly what
  happens.
- The data is generated. These numbers say how the method behaves on incidents
  of the size I inject, not how it would do on your production traffic.

The test suite has 93 tests. CI runs them on SQLite and again on PostgreSQL.

## Quick start

```bash
python -m venv .venv
.venv/Scripts/activate            # Linux and macOS: source .venv/bin/activate
pip install -r requirements-dev.txt

python -m beacon demo             # a generated month with five injected incidents
python -m beacon serve            # http://127.0.0.1:8000
```

With Docker and PostgreSQL:

```bash
docker compose up --build         # http://localhost:8000
```

## Commands

| Command | Purpose |
| --- | --- |
| `python -m beacon demo` | Generate a month of data for five services, load it and analyse it. `--seed`, `--days`, `--end`. |
| `python -m beacon sync` | Read the real projects listed in `config/sources.yaml`. |
| `python -m beacon analyze` | Detect unusual days and update the alerts. `--dataset demo` or `real`. |
| `python -m beacon gate --service NAME` | Release gate. Exit 0 pass, 1 fail, 2 unknown service. |
| `python -m beacon export powerbi --out export` | Write the star schema as CSV. |
| `python -m beacon serve` | Dashboard and API. |
| `python -m beacon worker` | Sync and analyse on a timer. `--once` for a single cycle. |
| `python -m beacon benchmark` | Measure the detector. |

Demo data and real data live in the same warehouse under a `dataset` column and
never mix. The dashboard has a switch between the two.

## Using the gate in another project's CI

```yaml
- run: python -m beacon sync
- run: python -m beacon analyze
- run: python -m beacon gate --service my-agent     # a failed gate fails the job
```

Example output on the demo month:

```
FAIL  agent-eval-lab (demo)
  - quality dropped, brightway-support (demo): 19/22 (v1.9) -> 12/22 (v1.10), p = 0.0104 is below alpha 0.05
  - open critical alert quality-drop: brightway-support (demo): pass rate fell from 19/22 (v1.9) to 12/22 (v1.10); p = 0.0104
```

A drop from 3/3 to 2/3 does not fail the gate. One miss in a suite of three
proves nothing, and a gate that cries wolf gets switched off.

## Sending events from any app

Apps that do not have a database Beacon can read may push their runs:

```bash
curl -X POST http://127.0.0.1:8000/api/ingest/events \
  -H "Content-Type: application/json" \
  -d '{"events": [{"service": "my-bot", "id": "run-1",
       "started_at": "2026-11-30T10:00:00Z", "duration_ms": 1200,
       "model": "claude-haiku-4-5", "input_tokens": 900,
       "output_tokens": 100, "cost_usd": 0.002}]}'
```

Sending the same event twice does not count it twice. Set
`BEACON_INGEST_TOKEN` to require a bearer token.

## API

| Route | Returns |
| --- | --- |
| `GET /api/overview` | Totals, per-service rows and the daily timeline |
| `GET /api/services/{service}` | Daily metrics, budget forecast, models, quality history, gate result |
| `GET /api/anomalies` | Confirmed unusual days, and why a service was skipped |
| `GET /api/alerts` | Open alerts |
| `GET /api/quality` | Evaluation history and version-to-version comparisons |
| `GET /api/sources` | State of every source at the last sync |
| `GET /metrics` | Prometheus text format |
| `GET /healthz` | Liveness |

Every `/api` route takes `?dataset=demo` or `?dataset=real`.

## Documentation

- [How it works](docs/HOW-IT-WORKS.md): the pipeline, the detector and the statistics, step by step
- [Power BI guide](docs/POWER-BI-GUIDE.md): loading the export, relationships and DAX measures

## Limits

- The detector needs at least 14 days of data per service. Below that it says
  so and flags nothing.
- It looks at one day at a time. A slow drift over weeks is the budget
  forecast's and the threshold rules' job, not the detector's.
- Costs are whatever the source projects recorded. Beacon does not re-price
  tokens.
- No login on the dashboard. It is built for a private network. Only the
  ingest endpoint has a token.

## Stack

Python 3.12, FastAPI, SQLAlchemy 2, PostgreSQL or SQLite, pandas, scikit-learn,
SciPy, Chart.js, pytest, ruff, Docker Compose, GitHub Actions.

## License

MIT
