from __future__ import annotations

import pandas as pd

from src.quality_checks import (
    CheckResult,
    check_amount_bounds,
    check_duplicate_rate,
    check_label_coverage,
    check_min_rows,
    check_null_counts,
    check_null_rate,
    check_outlier_reconciliation,
    check_reject_rate,
    has_blocking_failure,
    summarize_nulls,
)


def test_reject_rate_passes_under_threshold() -> None:
    result = check_reject_rate(rows_read=1000, rows_rejected=10, max_rate=0.02)
    assert result.passed
    assert result.observed == 0.01
    assert result.severity == "error"


def test_reject_rate_fails_over_threshold() -> None:
    assert not check_reject_rate(rows_read=100, rows_rejected=5, max_rate=0.02).passed


def test_reject_rate_with_zero_rows_does_not_divide_by_zero() -> None:
    assert check_reject_rate(rows_read=0, rows_rejected=0, max_rate=0.02).observed == 0.0


def test_duplicate_rate_is_a_warning() -> None:
    result = check_duplicate_rate(rows_read=100, duplicates=50, max_rate=0.01)
    assert not result.passed
    assert result.severity == "warning"


def test_null_rate_per_column() -> None:
    df = pd.DataFrame({"a": [1, None, 3, 4], "b": [1, 2, 3, 4]})
    results = {r.name: r for r in check_null_rate(df, ["a", "b"], max_rate=0.1)}
    assert not results["null_rate:a"].passed
    assert results["null_rate:a"].observed == 0.25
    assert results["null_rate:b"].passed


def test_null_rate_missing_column_counts_as_all_null() -> None:
    df = pd.DataFrame({"a": [1, 2]})
    assert summarize_nulls(df, ["missing"]) == {"missing": 2}


def test_null_counts_aggregate_across_chunks() -> None:
    first = summarize_nulls(pd.DataFrame({"a": [None, 1]}), ["a"])
    second = summarize_nulls(pd.DataFrame({"a": [None, None, 1]}), ["a"])
    totals = {"a": first["a"] + second["a"]}
    result = check_null_counts(totals, total=5, max_rate=0.5)[0]
    assert result.observed == 0.6
    assert not result.passed


def test_amount_bounds_flags_nulls_and_extremes() -> None:
    df = pd.DataFrame({"amount": [10.0, None, 1_000_000.0, -5.0]})
    result = check_amount_bounds(df, max_abs_amount=100_000)
    assert result.observed == 2
    assert not result.passed


def test_label_coverage_uses_minimum() -> None:
    assert check_label_coverage(labeled=70, total=100, min_rate=0.5).passed
    assert not check_label_coverage(labeled=10, total=100, min_rate=0.5).passed


def test_min_rows_fails_on_empty_load() -> None:
    assert not check_min_rows(0).passed


def test_outlier_reconciliation_requires_exact_match() -> None:
    assert check_outlier_reconciliation(10, 10).passed
    assert not check_outlier_reconciliation(10, 9).passed


def test_blocking_failure_ignores_warnings() -> None:
    warning = CheckResult("w", False, "warning", 1.0, 0.0)
    ok_error = CheckResult("e", True, "error", 0.0, 0.0)
    assert not has_blocking_failure([warning, ok_error])
    assert has_blocking_failure([warning, CheckResult("e2", False, "error", 1.0, 0.0)])
