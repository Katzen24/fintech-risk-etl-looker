from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd

from src.config import DatabaseSettings
from src.logging_setup import get_logger
from src.transform import CARD_OUTPUT_COLUMNS, TRANSACTION_OUTPUT_COLUMNS, USER_OUTPUT_COLUMNS

log = get_logger(__name__)

Connection = duckdb.DuckDBPyConnection

RAW_TABLES = (
    "raw.transactions",
    "raw.fraud_labels",
    "raw.cards",
    "raw.users",
    "raw.mcc_codes",
    "core.amount_profile",
)


def connect(settings: DatabaseSettings, read_only: bool = False) -> Connection:
    if not read_only:
        settings.path.parent.mkdir(parents=True, exist_ok=True)
    conn = duckdb.connect(str(settings.path), read_only=read_only)
    conn.execute("SET TimeZone = 'UTC'")
    return conn


def apply_sql_file(conn: Connection, path: Path) -> None:
    conn.execute(path.read_text(encoding="utf-8"))
    log.info("sql_applied", extra={"file": path.name})


def fetch_frame(conn: Connection, query: str, params: Sequence[Any] | None = None) -> pd.DataFrame:
    return conn.execute(query, params).df()


def scalar(conn: Connection, query: str, params: Sequence[Any] | None = None) -> Any:
    row = conn.execute(query, params).fetchone()
    return row[0] if row else None


def _insert_frame(conn: Connection, df: pd.DataFrame, table: str, columns: Sequence[str], verb: str) -> int:
    if df.empty:
        return 0
    column_sql = ", ".join(columns)
    conn.register("_frame", df.loc[:, list(columns)])
    try:
        row = conn.execute(f"{verb} INTO {table} ({column_sql}) SELECT {column_sql} FROM _frame").fetchone()
    finally:
        conn.unregister("_frame")
    return int(row[0]) if row else 0


def copy_frame(conn: Connection, df: pd.DataFrame, table: str, columns: Sequence[str]) -> int:
    return _insert_frame(conn, df, table, columns, "INSERT")


def truncate_raw(conn: Connection) -> None:
    for table in RAW_TABLES:
        conn.execute(f"DELETE FROM {table}")
    log.info("raw_truncated", extra={"tables": list(RAW_TABLES)})


def load_mcc_codes(conn: Connection, df: pd.DataFrame) -> int:
    return copy_frame(conn, df, "raw.mcc_codes", ["mcc", "description"])


def load_cards(conn: Connection, df: pd.DataFrame) -> int:
    return copy_frame(conn, df, "raw.cards", CARD_OUTPUT_COLUMNS)


def load_users(conn: Connection, df: pd.DataFrame) -> int:
    return copy_frame(conn, df, "raw.users", USER_OUTPUT_COLUMNS)


def _insert_ignoring_duplicates(conn: Connection, df: pd.DataFrame, table: str, columns: Sequence[str]) -> int:
    return _insert_frame(conn, df, table, columns, "INSERT OR IGNORE")


def load_fraud_labels(conn: Connection, df: pd.DataFrame) -> int:
    return _insert_ignoring_duplicates(conn, df, "raw.fraud_labels", ["transaction_id", "is_fraud"])


def load_transactions(conn: Connection, df: pd.DataFrame) -> int:
    return _insert_ignoring_duplicates(conn, df, "raw.transactions", TRANSACTION_OUTPUT_COLUMNS)


def load_rejected(conn: Connection, df: pd.DataFrame, run_id: str) -> int:
    if df.empty:
        return 0
    frame = df.assign(run_id=run_id)
    return copy_frame(conn, frame, "raw.transactions_rejected", ["run_id", "reasons", "source_row"])


def load_amount_profile(conn: Connection, profile: pd.DataFrame, run_id: str, iqr_k: float, z_threshold: float) -> int:
    frame = profile.assign(iqr_k=iqr_k, z_threshold=z_threshold, run_id=run_id)
    columns = [
        "mcc",
        "n",
        "mean_amount",
        "std_amount",
        "q1",
        "q3",
        "iqr",
        "lower_bound",
        "upper_bound",
        "iqr_k",
        "z_threshold",
        "run_id",
    ]
    return copy_frame(conn, frame, "core.amount_profile", columns)


def start_run(conn: Connection, source: str, parameters: dict[str, Any]) -> str:
    run_id = scalar(
        conn,
        "INSERT INTO audit.pipeline_runs (source, parameters) VALUES (?, ?) RETURNING run_id",
        (source, json.dumps(parameters, default=str)),
    )
    return str(run_id)


def finish_run(
    conn: Connection,
    run_id: str,
    status: str,
    counters: dict[str, int],
    step_seconds: dict[str, float],
    error_message: str | None = None,
) -> None:
    conn.execute(
        """
        UPDATE audit.pipeline_runs
           SET finished_at = now(),
               status = ?,
               rows_read = ?,
               rows_loaded = ?,
               rows_rejected = ?,
               rows_duplicated = ?,
               labels_loaded = ?,
               step_seconds = ?,
               error_message = ?
         WHERE run_id = ?
        """,
        (
            status,
            counters.get("rows_read", 0),
            counters.get("rows_loaded", 0),
            counters.get("rows_rejected", 0),
            counters.get("rows_duplicated", 0),
            counters.get("labels_loaded", 0),
            json.dumps({k: round(v, 2) for k, v in step_seconds.items()}),
            error_message,
            run_id,
        ),
    )


def record_quality_results(conn: Connection, run_id: str, results: Sequence[Any]) -> None:
    conn.executemany(
        """
        INSERT INTO audit.quality_checks (run_id, check_name, severity, passed, observed, threshold, details)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        [(run_id, r.name, r.severity, r.passed, r.observed, r.threshold, r.details) for r in results],
    )
