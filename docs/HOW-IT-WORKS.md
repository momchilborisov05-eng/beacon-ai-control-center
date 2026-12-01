# How Beacon works

## 1. From five schemas to one

Every source project stores its runs differently. One has a `query_log` table,
another a `runs` table with JSON inside, a third only stores evaluation results.
Each adapter in `beacon/adapters/` knows one project and returns the same three
lists: runs, quality evaluations and approvals.

```
source SQLite files ──> adapters ──> sync (upsert) ──> warehouse ──> marts ──> detector, rules, gate
pushed events (HTTP) ──────────────────┘                               └──> API, dashboard, export
```

`sync` writes with upserts keyed on `(dataset, service, source_id)`, so running
it twice changes nothing. Each source is read inside its own try block. If a
file is missing, that source is marked `unavailable` with the reason and the
others continue. The `source_health` rule turns that into an alert.

The warehouse is defined once with SQLAlchemy Core and runs on SQLite and
PostgreSQL. The upsert uses each database's own `ON CONFLICT` form.

## 2. Daily metrics

`beacon/marts.py` loads the runs into pandas and groups them by service and
day: calls, cost, cost per call, p50 and p95 latency, error rate, and the share
of input tokens that came from the prompt cache.

## 3. Finding unusual days

This is two steps on purpose.

**Step one, propose.** For each service, an IsolationForest looks at three
numbers per day (log cost per call, log p95 latency, error rate) and marks the
days that are easiest to isolate. It needs no labels and no thresholds. It also
always finds something, because "the 10% strangest days" exist in every month,
including a perfectly normal one. On its own it is right about one flag in
three.

**Step two, confirm.** Each proposed day has to pass a statistical check on at
least one metric, and only upward moves count (cheaper, faster, fewer errors is
not an incident).

- *Cost per call and p95 latency.* Robust z-score on the log scale: distance
  from the median, divided by the median absolute deviation (MAD). Median and
  MAD are used instead of mean and standard deviation because one huge spike
  would otherwise inflate the standard deviation and hide itself. On a day with
  fewer calls than usual the required distance is widened by
  `sqrt(usual calls / calls that day)`, because an average of three calls is
  noisier than an average of thirty.
- *Error rate.* Exact binomial test. Given the service's error rate on all the
  other days, how likely is it to see this many failures in this many calls?
  That probability is converted to a z value so it can share one threshold with
  the other metrics. Three failures out of six is a 50% error rate and still
  not strong evidence. Ten out of twenty is.

A day is reported when the largest of its z values is at least 3.5, and the
alert names the metric that produced it.

## 4. Did quality really drop?

An evaluation suite has few scenarios, often around twenty. Going from 19/22 to
17/22 looks like a regression and usually is not one. The gate uses a one-sided
two-proportion z-test: if both versions were equally good, how often would the
new one score this much lower by luck? Below `alpha` (0.05 by default) the drop
is called real.

| Before | After | p-value | Verdict |
| --- | --- | --- | --- |
| 19/22 | 12/22 | 0.0104 | significant drop, gate fails |
| 19/22 | 17/22 | 0.2172 | not enough evidence, gate passes |
| 3/3 | 2/3 | 0.1367 | not enough evidence, gate passes |
| 9/22 | 18/22 | 0.9973 | an improvement |

Suites are only compared with themselves.

## 5. Budget forecast

A straight line is fitted to the cumulative spend of the month so far, and its
slope is the daily rate. (In the first two days of a month there is nothing to
fit, so the average of the last seven days is used.) Spend so far plus the rate
times the days left is the projection, and the remaining budget divided by the
rate gives the day the money runs out. The budget rule warns while that is only
a projection and turns critical once the money is actually spent.

## 6. Alerts

Rules are data, in `config/rules.yaml`. For every rule and service at most one
alert is open. Evaluating again updates the message in place. When the
condition is gone the alert is closed with a timestamp, and if it comes back
later a new one opens. That keeps a history without duplicates.

## 7. Proving it

`beacon/demo.py` writes source databases in each project's real schema, with
incidents on days it remembers. `beacon/benchmark.py` runs the whole pipeline
on twenty such months and counts hits, misses and false alarms. The numbers in
the README are that command's output, and a test fails if recall or precision
fall below a floor.

## Where things are

| File | Role |
| --- | --- |
| `beacon/adapters/` | one reader per source project |
| `beacon/db.py` | tables and the portable upsert |
| `beacon/sync.py` | load, with per-source error isolation |
| `beacon/marts.py` | daily metrics and overview |
| `beacon/detect.py` | IsolationForest, confirmation, budget forecast |
| `beacon/rules.py` | alert rules and the z-test |
| `beacon/gate.py` | release gate |
| `beacon/api.py` | FastAPI app, ingest endpoint, dashboard |
| `beacon/prom.py` | Prometheus text |
| `beacon/export.py` | star-schema CSV export |
| `beacon/benchmark.py` | detector benchmark |
| `beacon/worker.py`, `beacon/sentinel.py` | timer loop and Log Sentinel forwarding |
