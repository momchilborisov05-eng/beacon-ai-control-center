"""Command line:  python -m beacon <command>"""

from __future__ import annotations

import argparse
import logging
from datetime import date

from beacon import __version__, db, pipeline
from beacon.config import DATASETS, get_settings
from beacon.rules import METRIC_LABELS, format_metric, load_rules


def _print_sync(reports: list[dict]) -> None:
    for r in reports:
        print(f"  {r['service']:<22} {r['status']:<16} {r['detail']}")


def _print_analysis(result: dict) -> None:
    print(f"Data set: {result['dataset']}   as of {result['as_of'] or 'no data yet'}")
    print(f"\nUnusual days: {len(result['anomalies'])}")
    for a in result["anomalies"]:
        print(
            f"  {a['day']}  {a['service']:<22} {METRIC_LABELS[a['metric']]} "
            f"{a['direction']}: {format_metric(a['metric'], a['value'])} "
            f"(usual {format_metric(a['metric'], a['usual'])}, z = {a['zscore']})"
        )
    for n in result["notes"]:
        print(f"  {n['service']}: {n['reason']}")
    print(f"\nOpen alerts: {len(result['alerts'])}")
    for b in result["alerts"]:
        print(f"  [{b['severity']}] {b['service']} / {b['rule']}: {b['message']}")


def cmd_demo(args, settings, engine) -> int:
    end = date.fromisoformat(args.end) if args.end else None
    result, reports = pipeline.sync_demo(engine, settings, args.days, args.seed, end)
    print(f"Generated {args.days} days of demo data ({result.start} to {result.end}):")
    _print_sync(reports)
    print(f"\nInjected {len(result.incidents)} incident(s) for the detector to find:")
    for i in result.incidents:
        print(f"  incident  {i['day']}  {i['service']:<22} {i['kind']}")
    print()
    _print_analysis(pipeline.analyze(engine, "demo", load_rules(settings.rules_file)))
    return 0


def cmd_sync(args, settings, engine) -> int:
    print(f"Sources from {settings.sources_file}:")
    _print_sync(pipeline.sync_real(engine, settings))
    return 0


def cmd_analyze(args, settings, engine) -> int:
    _print_analysis(pipeline.analyze(engine, args.dataset, load_rules(settings.rules_file)))
    return 0


def cmd_gate(args, settings, engine) -> int:
    from beacon.gate import check_gate

    if args.service not in pipeline.known_services(engine, args.dataset):
        print(f"ERROR: no service named {args.service!r} in the {args.dataset} data set")
        return 2
    result = check_gate(engine, args.dataset, args.service, args.alpha)
    print(f"{'PASS' if result.ok else 'FAIL'}  {args.service} ({args.dataset})")
    for reason in result.reasons:
        print(f"  - {reason}")
    return 0 if result.ok else 1


def cmd_export(args, settings, engine) -> int:
    from beacon.export import export_powerbi

    counts = export_powerbi(engine, args.out, args.dataset)
    for name, n in counts.items():
        print(f"  {name:<18} {n} rows")
    print(f"Written to {args.out}")
    return 0


def cmd_serve(args, settings, engine) -> int:  # pragma: no cover - starts a server
    import uvicorn

    from beacon.api import create_app

    uvicorn.run(create_app(engine, settings), host=args.host, port=args.port)
    return 0


def cmd_worker(args, settings, engine) -> int:  # pragma: no cover - a loop
    from beacon.worker import run_forever, run_once

    if args.once:
        out = run_once(engine, settings)
        _print_sync(out["sources"])
        print(f"{out['alerts']} open alert(s), {out['anomalies']} unusual day(s)")
        return 0
    run_forever(settings)
    return 0


def cmd_benchmark(args, settings, engine) -> int:
    from beacon.benchmark import format_report, run_benchmark

    print(format_report(run_benchmark(range(1, args.seeds + 1), args.days)))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="beacon", description=__doc__)
    parser.add_argument("--version", action="version", version=f"beacon {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def dataset(p, default):
        p.add_argument("--dataset", choices=DATASETS, default=default)

    p = sub.add_parser("demo", help="generate demo data, load it and analyse it")
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--end", help="last day of the generated period, YYYY-MM-DD (default: today)")
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser("sync", help="read the real projects listed in sources.yaml")
    p.set_defaults(func=cmd_sync)

    p = sub.add_parser("analyze", help="detect unusual days and update the alerts")
    dataset(p, "real")
    p.set_defaults(func=cmd_analyze)

    p = sub.add_parser("gate", help="quality gate for CI: exit 0 pass, 1 fail, 2 unknown service")
    p.add_argument("--service", required=True)
    p.add_argument("--alpha", type=float, default=0.05)
    dataset(p, "real")
    p.set_defaults(func=cmd_gate)

    p = sub.add_parser("export", help="export data for a BI tool")
    p.add_argument("target", choices=["powerbi"])
    p.add_argument("--out", default="powerbi_export")
    dataset(p, "real")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("serve", help="start the dashboard and the API")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("worker", help="sync and analyse on a timer")
    p.add_argument("--once", action="store_true", help="run one cycle and stop")
    p.set_defaults(func=cmd_worker)

    p = sub.add_parser("benchmark", help="measure the detector on generated incidents")
    p.add_argument("--seeds", type=int, default=20)
    p.add_argument("--days", type=int, default=30)
    p.set_defaults(func=cmd_benchmark)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = get_settings()
    engine = db.get_engine(settings.database_url)
    db.init_db(engine)
    try:
        return args.func(args, settings, engine)
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
