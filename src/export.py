from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from src.config import ExportSettings
from src.load import Connection, fetch_frame
from src.logging_setup import get_logger

log = get_logger(__name__)


def read_marts(conn: Connection, marts: Sequence[str]) -> dict[str, pd.DataFrame]:
    return {name: fetch_frame(conn, f"SELECT * FROM marts.{name}") for name in marts}


def export_csv(frames: dict[str, pd.DataFrame], export_dir: Path, run_id: str) -> list[Path]:
    export_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name, frame in frames.items():
        path = export_dir / f"{name}.csv"
        tmp = path.with_suffix(".csv.tmp")
        frame.to_csv(tmp, index=False, encoding="utf-8")
        tmp.replace(path)
        written.append(path)
    manifest = {
        "run_id": run_id,
        "exported_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "files": {p.name: int(len(frames[p.stem])) for p in written},
    }
    (export_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    log.info("csv_exported", extra={"dir": str(export_dir), "files": len(written)})
    return written


def export_bigquery(frames: dict[str, pd.DataFrame], settings: ExportSettings) -> int:
    if not settings.bq_project or not settings.bq_dataset:
        raise ValueError("EXPORT_TARGETS includes bigquery but BQ_PROJECT_ID or BQ_DATASET is missing")
    try:
        from google.cloud import bigquery
    except ImportError as exc:
        raise RuntimeError(
            "google-cloud-bigquery is not installed. Run pip install -r requirements-bigquery.txt "
            "(or rebuild the Docker image with INSTALL_BIGQUERY=true)"
        ) from exc
    client = bigquery.Client(project=settings.bq_project, location=settings.bq_location)
    dataset_ref = bigquery.Dataset(f"{settings.bq_project}.{settings.bq_dataset}")
    dataset_ref.location = settings.bq_location
    client.create_dataset(dataset_ref, exists_ok=True)
    job_config = bigquery.LoadJobConfig(write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE)
    for name, frame in frames.items():
        table_id = f"{settings.bq_project}.{settings.bq_dataset}.{name}"
        client.load_table_from_dataframe(frame, table_id, job_config=job_config).result()
        log.info("bigquery_table_loaded", extra={"table": table_id, "rows": len(frame)})
    return len(frames)


def export_marts(conn: Connection, settings: ExportSettings, marts: Sequence[str], run_id: str) -> dict[str, int]:
    frames = read_marts(conn, marts)
    summary: dict[str, int] = {}
    if "csv" in settings.targets:
        summary["csv"] = len(export_csv(frames, settings.export_dir, run_id))
    if "bigquery" in settings.targets:
        summary["bigquery"] = export_bigquery(frames, settings)
    return summary
