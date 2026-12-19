from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from src.config import SAMPLE_DIR, SourceSettings
from src.extract import (
    DirectorySource,
    SourceError,
    ZipSource,
    iter_fraud_labels,
    iter_transactions,
    read_mcc_codes,
    resolve_source,
)


def _settings(mode: str, input_dir: Path, zip_file: str | None = None) -> SourceSettings:
    return SourceSettings(
        mode=mode, input_dir=input_dir, zip_file=zip_file, kaggle_dataset="computingvictor/transactions-fraud-datasets"
    )


@pytest.fixture
def sample_zip(tmp_path: Path) -> Path:
    path = tmp_path / "archive.zip"
    with zipfile.ZipFile(path, "w") as archive:
        for file in SAMPLE_DIR.iterdir():
            archive.write(file, arcname=f"nested/{file.name}")
    return path


def test_fixture_mode_resolves_sample_directory(tmp_path: Path) -> None:
    source = resolve_source(_settings("fixture", tmp_path))
    assert isinstance(source, DirectorySource)


def test_zip_mode_finds_members_inside_subfolders(sample_zip: Path) -> None:
    source = resolve_source(_settings("zip", sample_zip.parent, sample_zip.name))
    assert isinstance(source, ZipSource)
    assert source.has("transactions_data.csv")
    assert "5411" in read_mcc_codes(source)


def test_zip_mode_autodetects_single_zip(sample_zip: Path) -> None:
    source = resolve_source(_settings("zip", sample_zip.parent))
    assert source.description.endswith("archive.zip")


def test_zip_mode_missing_file_has_clear_error(tmp_path: Path) -> None:
    with pytest.raises(SourceError, match="DATA_ZIP_FILE"):
        resolve_source(_settings("zip", tmp_path, "no_existe.zip"))


def test_directory_mode_reports_missing_files(tmp_path: Path) -> None:
    (tmp_path / "transactions_data.csv").write_text("id\n1\n")
    with pytest.raises(SourceError, match="Missing files"):
        resolve_source(_settings("directory", tmp_path))


def test_iter_transactions_respects_chunks_and_max_rows() -> None:
    source = DirectorySource(SAMPLE_DIR)
    chunks = list(iter_transactions(source, chunk_size=400, max_rows=1000))
    assert [len(c) for c in chunks] == [400, 400, 200]
    assert set(chunks[0].dtypes.astype(str)) <= {"object", "string"}


def test_iter_fraud_labels_streams_in_chunks(tmp_path: Path) -> None:
    labels = {"target": {str(i): ("Yes" if i % 10 == 0 else "No") for i in range(25)}}
    (tmp_path / "train_fraud_labels.json").write_text(json.dumps(labels))
    source = DirectorySource(tmp_path)
    chunks = list(iter_fraud_labels(source, chunk_size=10))
    assert [len(c) for c in chunks] == [10, 10, 5]
    assert list(chunks[0].columns) == ["transaction_id", "target"]


def test_missing_labels_file_yields_nothing(tmp_path: Path) -> None:
    (tmp_path / "other.txt").write_text("x")
    assert list(iter_fraud_labels(DirectorySource(tmp_path), chunk_size=10)) == []
