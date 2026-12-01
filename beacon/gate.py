"""Quality gate: one yes/no answer a CI pipeline can act on.

A service passes unless (a) its newest evaluation is worse than the one before
by more than chance explains, or (b) it has an open critical alert.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import Engine, select

from beacon import db, marts
from beacon.config import check_dataset
from beacon.rules import quality_regressions


@dataclass
class GateResult:
    ok: bool
    reasons: list[str] = field(default_factory=list)


def check_gate(engine: Engine, dataset: str, service: str, alpha: float = 0.05) -> GateResult:
    check_dataset(dataset)
    failures: list[str] = []
    notes: list[str] = []

    quality = marts.quality_history(engine, dataset)
    quality = quality[quality["service"] == service]
    compared = quality_regressions(quality, alpha)
    if not compared:
        notes.append(
            f"{len(quality)} evaluation(s) recorded for {service}: nothing to compare yet"
        )
    for r in compared:
        line = (
            f"{r['suite']}: {r['before']} ({r['before_version']}) -> "
            f"{r['after']} ({r['after_version']}), p = {r['p_value']:.4f}"
        )
        if r["significant"]:
            failures.append(f"quality dropped, {line} is below alpha {alpha}")
        else:
            notes.append(f"no significant drop, {line}")

    a = db.alert
    with engine.connect() as conn:
        critical = conn.execute(
            select(a.c.rule, a.c.message).where(
                a.c.dataset == dataset,
                a.c.service == service,
                a.c.severity == "critical",
                a.c.closed_at.is_(None),
            )
        ).all()
    failures += [f"open critical alert {row.rule}: {row.message}" for row in critical]

    return GateResult(ok=not failures, reasons=failures or notes)
