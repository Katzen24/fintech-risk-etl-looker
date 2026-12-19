from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import pandas as pd

from src.load import Connection, scalar

Severity = Literal["error", "warning"]


@dataclass(frozen=True)
class CheckResult:
    name: str
    passed: bool
    severity: Severity
    observed: float | None
    threshold: float | None
    details: str = ""


def _rate(part: int, total: int) -> float:
    return 0.0 if total <= 0 else part / total


def check_reject_rate(rows_read: int, rows_rejected: int, max_rate: float) -> CheckResult:
    rate = _rate(rows_rejected, rows_read)
    return CheckResult(
        name="reject_rate",
        passed=rate <= max_rate,
        severity="error",
        observed=round(rate, 6),
        threshold=max_rate,
        details=f"{rows_rejected} of {rows_read} rows rejected by validation rules",
    )


def check_duplicate_rate(rows_read: int, duplicates: int, max_rate: float) -> CheckResult:
    rate = _rate(duplicates, rows_read)
    return CheckResult(
        name="duplicate_rate",
        passed=rate <= max_rate,
        severity="warning",
        observed=round(rate, 6),
        threshold=max_rate,
        details=f"{duplicates} transactions with a repeated id discarded",
    )


def summarize_nulls(df: pd.DataFrame, columns: Sequence[str]) -> dict[str, int]:
    return {c: int(df[c].isna().sum()) if c in df.columns else len(df) for c in columns}


def check_null_counts(
    null_counts: dict[str, int], total: int, max_rate: float, severity: Severity = "warning"
) -> list[CheckResult]:
    results: list[CheckResult] = []
    for column, nulls in null_counts.items():
        rate = _rate(nulls, total)
        results.append(
            CheckResult(
                name=f"null_rate:{column}",
                passed=rate <= max_rate,
                severity=severity,
                observed=round(rate, 6),
                threshold=max_rate,
                details=f"{nulls} nulls in {column} out of {total} rows read",
            )
        )
    return results


def check_null_rate(
    df: pd.DataFrame, columns: Sequence[str], max_rate: float = 0.0, severity: Severity = "warning"
) -> list[CheckResult]:
    return check_null_counts(summarize_nulls(df, columns), len(df), max_rate, severity)


def check_amount_bounds(df: pd.DataFrame, max_abs_amount: float) -> CheckResult:
    amounts = pd.to_numeric(df["amount"], errors="coerce")
    violations = int((amounts.abs() > max_abs_amount).sum() + amounts.isna().sum())
    return CheckResult(
        name="amount_bounds",
        passed=violations == 0,
        severity="error",
        observed=float(violations),
        threshold=0.0,
        details=f"amounts that are null or larger than {max_abs_amount:,.0f} in absolute value",
    )


def check_label_coverage(labeled: int, total: int, min_rate: float) -> CheckResult:
    rate = _rate(labeled, total)
    return CheckResult(
        name="fraud_label_coverage",
        passed=rate >= min_rate,
        severity="warning",
        observed=round(rate, 6),
        threshold=min_rate,
        details=f"{labeled} of {total} transactions have a fraud label",
    )


def check_min_rows(rows_loaded: int, minimum: int = 1) -> CheckResult:
    return CheckResult(
        name="rows_loaded",
        passed=rows_loaded >= minimum,
        severity="error",
        observed=float(rows_loaded),
        threshold=float(minimum),
        details="the run must load at least one valid transaction",
    )


def check_outlier_reconciliation(expected: int, observed: int) -> CheckResult:
    return CheckResult(
        name="outlier_reconciliation",
        passed=expected == observed,
        severity="error",
        observed=float(observed),
        threshold=float(expected),
        details="IQR outliers computed in Python vs. the core.fact_transactions view",
    )


def run_database_checks(conn: Connection, rows_loaded: int) -> list[CheckResult]:
    orphan_cards = int(
        scalar(
            conn,
            "SELECT count(*) FROM raw.transactions t LEFT JOIN raw.cards c ON c.card_id = t.card_id "
            "WHERE c.card_id IS NULL",
        )
        or 0
    )
    orphan_clients = int(
        scalar(
            conn,
            "SELECT count(*) FROM raw.transactions t LEFT JOIN raw.users u ON u.client_id = t.client_id "
            "WHERE u.client_id IS NULL",
        )
        or 0
    )
    unknown_mcc = int(
        scalar(
            conn,
            "SELECT count(*) FROM raw.transactions t LEFT JOIN raw.mcc_codes m ON m.mcc = t.mcc " "WHERE m.mcc IS NULL",
        )
        or 0
    )
    mart_rows = int(scalar(conn, "SELECT coalesce(sum(txn_count), 0) FROM marts.daily_volume") or 0)
    kpi_rows = int(scalar(conn, "SELECT coalesce(max(txn_count), 0) FROM marts.kpi_overview") or 0)
    return [
        CheckResult(
            "orphan_card_ids",
            orphan_cards == 0,
            "warning",
            float(orphan_cards),
            0.0,
            "transactions whose card_id does not exist in cards_data",
        ),
        CheckResult(
            "orphan_client_ids",
            orphan_clients == 0,
            "warning",
            float(orphan_clients),
            0.0,
            "transactions whose client_id does not exist in users_data",
        ),
        CheckResult(
            "unknown_mcc",
            unknown_mcc == 0,
            "warning",
            float(unknown_mcc),
            0.0,
            "transactions whose MCC has no description in mcc_codes.json",
        ),
        CheckResult(
            "mart_reconciliation",
            mart_rows == rows_loaded == kpi_rows,
            "error",
            float(mart_rows),
            float(rows_loaded),
            "marts.daily_volume and marts.kpi_overview totals vs. rows loaded",
        ),
    ]


def has_blocking_failure(results: Sequence[CheckResult]) -> bool:
    return any(not r.passed and r.severity == "error" for r in results)
