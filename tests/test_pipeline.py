from __future__ import annotations

import json

import pytest

from dashboard.data import load_data
from src import pipeline
from src.config import load_settings
from src.load import connect, scalar


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_SOURCE", "fixture")
    monkeypatch.setenv("DUCKDB_PATH", str(tmp_path / "warehouse.duckdb"))
    monkeypatch.setenv("EXPORT_DIR", str(tmp_path / "exports"))
    monkeypatch.setenv("EXPORT_TARGETS", "csv")
    return load_settings()


def test_pipeline_runs_on_sample_and_is_rerunnable(settings):
    assert pipeline.run(settings) == 0
    assert pipeline.run(settings) == 0

    with connect(settings.db, read_only=True) as conn:
        loaded = scalar(conn, "SELECT count(*) FROM raw.transactions")
        assert loaded > 0
        assert scalar(conn, "SELECT txn_count FROM marts.kpi_overview") == loaded
        assert scalar(conn, "SELECT count(*) FROM audit.pipeline_runs WHERE status = 'success'") == 2
        assert scalar(conn, "SELECT count(*) FROM marts.quality_latest WHERE NOT passed AND severity = 'error'") == 0

    manifest = json.loads((settings.export.export_dir / "manifest.json").read_text(encoding="utf-8"))
    assert set(manifest["files"]) == {f"{name}.csv" for name in settings.marts}


def test_dashboard_reads_duckdb_then_falls_back_to_csv(settings):
    assert pipeline.run(settings) == 0
    assert load_data().origin.startswith("DuckDB")

    settings.db.path.unlink()
    data = load_data()
    assert data.origin.startswith("CSV")
    assert not data.is_empty
