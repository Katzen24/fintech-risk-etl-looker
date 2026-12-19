from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None

if load_dotenv is not None:
    load_dotenv(override=False)

ROOT_DIR = Path(__file__).resolve().parent.parent
SQL_DIR = ROOT_DIR / "sql"
SAMPLE_DIR = ROOT_DIR / "data" / "sample"

SourceMode = Literal["fixture", "zip", "directory", "kagglehub"]
VALID_MODES: tuple[str, ...] = ("fixture", "zip", "directory", "kagglehub")


class ConfigError(ValueError):
    pass


def _env(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    if value is None or value.strip() == "":
        return default
    return value.strip()


def _resolve_path(value: str) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else (ROOT_DIR / path).resolve()


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got '{raw}'") from exc


def _env_float(name: str, default: float) -> float:
    raw = _env(name)
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be numeric, got '{raw}'") from exc


def _env_bool(name: str, default: bool) -> bool:
    raw = _env(name)
    if raw is None:
        return default
    return raw.lower() in {"1", "true", "yes", "si", "sí", "on"}


@dataclass(frozen=True)
class DatabaseSettings:
    path: Path


@dataclass(frozen=True)
class SourceSettings:
    mode: SourceMode
    input_dir: Path
    zip_file: str | None
    kaggle_dataset: str
    sample_dir: Path = SAMPLE_DIR

    @property
    def zip_path(self) -> Path | None:
        if self.zip_file is None:
            return None
        candidate = Path(self.zip_file)
        return candidate if candidate.is_absolute() else self.input_dir / candidate


@dataclass(frozen=True)
class RuleSettings:
    chunk_size: int
    max_rows: int
    iqr_k: float
    z_threshold: float
    max_abs_amount: float
    min_date: str
    max_date: str
    max_reject_rate: float
    max_duplicate_rate: float
    min_label_coverage: float
    fail_on_quality_error: bool


@dataclass(frozen=True)
class ExportSettings:
    export_dir: Path
    targets: tuple[str, ...]
    bq_project: str | None
    bq_dataset: str | None
    bq_location: str


@dataclass(frozen=True)
class Settings:
    db: DatabaseSettings
    source: SourceSettings
    rules: RuleSettings
    export: ExportSettings
    log_level: str = "INFO"
    marts: tuple[str, ...] = field(
        default=(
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
    )


def load_db_settings() -> DatabaseSettings:
    return DatabaseSettings(path=_resolve_path(_env("DUCKDB_PATH") or "data/warehouse/fintech_risk.duckdb"))


def load_settings() -> Settings:
    mode = (_env("DATA_SOURCE", "fixture") or "fixture").lower()
    if mode not in VALID_MODES:
        raise ConfigError(f"DATA_SOURCE='{mode}' is not valid. Options: {', '.join(VALID_MODES)}")

    targets = tuple(t.strip().lower() for t in (_env("EXPORT_TARGETS", "csv") or "csv").split(",") if t.strip())

    return Settings(
        db=load_db_settings(),
        source=SourceSettings(
            mode=mode,
            input_dir=_resolve_path(_env("DATA_INPUT_DIR") or _env("DATA_HOST_DIR") or "data/raw"),
            zip_file=_env("DATA_ZIP_FILE"),
            kaggle_dataset=_env("KAGGLE_DATASET", "computingvictor/transactions-fraud-datasets")
            or "computingvictor/transactions-fraud-datasets",
        ),
        rules=RuleSettings(
            chunk_size=_env_int("CHUNK_SIZE", 250_000),
            max_rows=_env_int("MAX_ROWS", 0),
            iqr_k=_env_float("OUTLIER_IQR_K", 1.5),
            z_threshold=_env_float("OUTLIER_Z_THRESHOLD", 3.0),
            max_abs_amount=_env_float("MAX_ABS_AMOUNT", 100_000.0),
            min_date=_env("MIN_TXN_DATE", "2000-01-01") or "2000-01-01",
            max_date=_env("MAX_TXN_DATE", "2030-12-31") or "2030-12-31",
            max_reject_rate=_env_float("QUALITY_MAX_REJECT_RATE", 0.02),
            max_duplicate_rate=_env_float("QUALITY_MAX_DUPLICATE_RATE", 0.01),
            min_label_coverage=_env_float("QUALITY_MIN_LABEL_COVERAGE", 0.5),
            fail_on_quality_error=_env_bool("QUALITY_FAIL_ON_ERROR", True),
        ),
        export=ExportSettings(
            export_dir=_resolve_path(_env("EXPORT_DIR") or "exports"),
            targets=targets,
            bq_project=_env("BQ_PROJECT_ID"),
            bq_dataset=_env("BQ_DATASET"),
            bq_location=_env("BQ_LOCATION", "US") or "US",
        ),
        log_level=(_env("LOG_LEVEL", "INFO") or "INFO").upper(),
    )
