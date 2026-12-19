from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import duckdb
import pandas as pd

from src.config import ROOT_DIR, load_db_settings
from src.load import connect, fetch_frame

MARTS: tuple[str, ...] = (
    "kpi_overview",
    "daily_volume",
    "monthly_volume",
    "mcc_concentration",
    "fraud_by_segment",
    "state_risk",
    "error_breakdown",
    "top_outliers",
    "run_audit",
    "quality_latest",
)

DATE_COLUMNS: dict[str, tuple[str, ...]] = {
    "daily_volume": ("txn_date",),
    "monthly_volume": ("month_start",),
    "kpi_overview": ("first_date", "last_date", "refreshed_at"),
    "top_outliers": ("txn_ts",),
    "run_audit": ("started_at", "finished_at"),
    "quality_latest": ("checked_at",),
}


@dataclass
class DashboardData:
    frames: dict[str, pd.DataFrame]
    origin: str

    def get(self, name: str) -> pd.DataFrame:
        return self.frames.get(name, pd.DataFrame())

    @property
    def is_empty(self) -> bool:
        kpi = self.get("kpi_overview")
        return kpi.empty or int(kpi["txn_count"].iloc[0] or 0) == 0


def _normalize(name: str, frame: pd.DataFrame) -> pd.DataFrame:
    for column in DATE_COLUMNS.get(name, ()):
        if column in frame.columns:
            frame[column] = pd.to_datetime(frame[column], errors="coerce", utc=column.endswith("_at"))
    return frame


def load_from_database() -> DashboardData:
    settings = load_db_settings()
    if not settings.path.exists():
        raise FileNotFoundError(settings.path)
    with connect(settings, read_only=True) as conn:
        frames = {name: _normalize(name, fetch_frame(conn, f"SELECT * FROM marts.{name}")) for name in MARTS}
    return DashboardData(frames=frames, origin=f"DuckDB · {settings.path.name}")


def load_from_csv(export_dir: Path) -> DashboardData:
    frames: dict[str, pd.DataFrame] = {}
    for name in MARTS:
        path = export_dir / f"{name}.csv"
        if path.exists():
            frames[name] = _normalize(name, pd.read_csv(path))
    return DashboardData(frames=frames, origin=f"CSV · {export_dir}")


def load_data() -> DashboardData:
    try:
        return load_from_database()
    except (FileNotFoundError, duckdb.Error):
        export_dir = Path(os.getenv("EXPORT_DIR") or ROOT_DIR / "exports")
        return load_from_csv(export_dir)
