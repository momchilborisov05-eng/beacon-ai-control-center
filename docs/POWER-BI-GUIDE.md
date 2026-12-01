# Power BI guide

Beacon exports its warehouse as five CSV files in a star schema. This guide
takes you from those files to a working report.

## 1. Export

```bash
python -m beacon export powerbi --dataset demo --out export
```

| File | Grain | Columns |
| --- | --- | --- |
| `fact_run.csv` | one row per AI call | `date, service, source_id, model, started_at, status, duration_ms, llm_calls, tool_calls, input_tokens, output_tokens, cached_tokens, cost_usd, is_error` |
| `fact_quality.csv` | one row per evaluation run | `date, service, suite, agent_version, scenarios, passed, pass_rate, run_at` |
| `dim_service.csv` | one row per service | `service, kind, title` |
| `dim_model.csv` | one row per model | `model` |
| `dim_date.csv` | one row per day, no gaps | `date, year, month, month_name, day, weekday, week, is_weekend` |

## 2. Load

Power BI Desktop: **Get data → Text/CSV**, once per file, then **Load**.
Check in the Data view that `date` is typed as Date in every table and that
`cost_usd` is a Decimal number.

## 3. Relationships

Model view. Every relationship is many-to-one from the fact table to the
dimension, single direction.

| From | To |
| --- | --- |
| `fact_run[date]` | `dim_date[date]` |
| `fact_run[service]` | `dim_service[service]` |
| `fact_run[model]` | `dim_model[model]` |
| `fact_quality[date]` | `dim_date[date]` |
| `fact_quality[service]` | `dim_service[service]` |

Then select `dim_date` and choose **Mark as date table**, with `date` as the
date column. The time-intelligence measures below need that.

## 4. Measures

Create a table for measures (**Enter data**, name it `Measures`) and add:

```DAX
Calls = COUNTROWS ( fact_run )

Total Cost = SUM ( fact_run[cost_usd] )

Cost per Call = DIVIDE ( [Total Cost], [Calls] )

Error Rate = DIVIDE ( SUM ( fact_run[is_error] ), [Calls] )

P95 Latency (s) =
    PERCENTILEX.INC ( fact_run, fact_run[duration_ms], 0.95 ) / 1000

Cache Share =
    DIVIDE (
        SUM ( fact_run[cached_tokens] ),
        SUM ( fact_run[cached_tokens] ) + SUM ( fact_run[input_tokens] )
    )

Cost MTD = TOTALMTD ( [Total Cost], dim_date[date] )

Cost Previous Day =
    CALCULATE ( [Total Cost], DATEADD ( dim_date[date], -1, DAY ) )

Cost 7-Day Average =
    AVERAGEX (
        DATESINPERIOD ( dim_date[date], MAX ( dim_date[date] ), -7, DAY ),
        [Total Cost]
    )

Pass Rate =
    DIVIDE ( SUM ( fact_quality[passed] ), SUM ( fact_quality[scenarios] ) )
```

Format `Error Rate`, `Cache Share` and `Pass Rate` as percentages and the cost
measures as currency with four decimals.

## 5. A first report page

| Visual | Fields |
| --- | --- |
| Cards | `Total Cost`, `Calls`, `Error Rate`, `P95 Latency (s)` |
| Stacked column chart | Axis `dim_date[date]`, legend `dim_service[title]`, values `Total Cost` |
| Line chart | Axis `dim_date[date]`, values `Cost per Call` and `Cost 7-Day Average` |
| Matrix | Rows `dim_service[title]`, columns `dim_model[model]`, values `Total Cost` |
| Line chart | Axis `fact_quality[agent_version]`, legend `fact_quality[suite]`, values `Pass Rate` |
| Slicers | `dim_service[title]`, `dim_date[month_name]`, `dim_date[is_weekend]` |

On the demo month, the stacked column chart should show one day at the end of
November where one service is several times taller than usual. That is the
injected cost spike the detector also reports.

## 6. Refreshing

Run the export again into the same folder and press **Refresh** in Power BI.
The file names and columns are stable. A test checks them.
