from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import BinaryIO, Protocol

import ijson
import pandas as pd

from src.config import SourceSettings
from src.logging_setup import get_logger

log = get_logger(__name__)

TRANSACTIONS_FILE = "transactions_data.csv"
CARDS_FILE = "cards_data.csv"
USERS_FILE = "users_data.csv"
MCC_FILE = "mcc_codes.json"
LABELS_FILE = "train_fraud_labels.json"
REQUIRED_FILES = (TRANSACTIONS_FILE, CARDS_FILE, USERS_FILE, MCC_FILE)

TRANSACTION_COLUMNS = (
    "id",
    "date",
    "client_id",
    "card_id",
    "amount",
    "use_chip",
    "merchant_id",
    "merchant_city",
    "merchant_state",
    "zip",
    "mcc",
    "errors",
)


class SourceError(RuntimeError):
    pass


class DataSource(Protocol):
    description: str

    def has(self, name: str) -> bool: ...

    def open(self, name: str) -> AbstractContextManager[BinaryIO]: ...


class DirectorySource:
    def __init__(self, root: Path) -> None:
        if not root.is_dir():
            raise SourceError(f"The data folder does not exist: {root}")
        self.root = root
        self.description = f"directory:{root}"
        self._index = {p.name.lower(): p for p in root.rglob("*") if p.is_file()}

    def has(self, name: str) -> bool:
        return name.lower() in self._index

    @contextmanager
    def open(self, name: str) -> Iterator[BinaryIO]:
        path = self._index.get(name.lower())
        if path is None:
            raise SourceError(f"{name} was not found in {self.root}")
        with path.open("rb") as handle:
            yield handle


class ZipSource:
    def __init__(self, path: Path) -> None:
        if not path.is_file():
            raise SourceError(f"Zip file not found at {path}. Check DATA_HOST_DIR and DATA_ZIP_FILE in your .env")
        if not zipfile.is_zipfile(path):
            raise SourceError(f"{path} is not a valid zip file")
        self.path = path
        self.description = f"zip:{path.name}"
        with zipfile.ZipFile(path) as archive:
            self._index = {
                Path(info.filename).name.lower(): info.filename for info in archive.infolist() if not info.is_dir()
            }

    def has(self, name: str) -> bool:
        return name.lower() in self._index

    @contextmanager
    def open(self, name: str) -> Iterator[BinaryIO]:
        member = self._index.get(name.lower())
        if member is None:
            raise SourceError(f"The zip {self.path.name} does not contain {name}")
        with zipfile.ZipFile(self.path) as archive, archive.open(member) as handle:
            yield handle


def resolve_source(settings: SourceSettings) -> DataSource:
    if settings.mode == "fixture":
        source: DataSource = DirectorySource(settings.sample_dir)
    elif settings.mode == "directory":
        source = DirectorySource(settings.input_dir)
    elif settings.mode == "zip":
        zip_path = settings.zip_path
        if zip_path is None:
            zips = sorted(settings.input_dir.glob("*.zip")) if settings.input_dir.is_dir() else []
            if len(zips) != 1:
                raise SourceError("DATA_SOURCE=zip requires DATA_ZIP_FILE or exactly one .zip in the data folder")
            zip_path = zips[0]
        source = ZipSource(zip_path)
    elif settings.mode == "kagglehub":
        try:
            import kagglehub
        except ImportError as exc:
            raise SourceError("kagglehub is not installed") from exc
        path = Path(kagglehub.dataset_download(settings.kaggle_dataset))
        source = DirectorySource(path)
    else:
        raise SourceError(f"Unsupported source mode: {settings.mode}")

    missing = [name for name in REQUIRED_FILES if not source.has(name)]
    if missing:
        raise SourceError(f"Missing files in {source.description}: {', '.join(missing)}")
    log.info("source_resolved", extra={"source": source.description, "has_labels": source.has(LABELS_FILE)})
    return source


def iter_transactions(source: DataSource, chunk_size: int, max_rows: int = 0) -> Iterator[pd.DataFrame]:
    remaining = max_rows if max_rows > 0 else None
    with source.open(TRANSACTIONS_FILE) as handle:
        reader = pd.read_csv(
            handle,
            dtype=str,
            keep_default_na=False,
            na_values=[""],
            chunksize=chunk_size,
        )
        for chunk in reader:
            missing = set(TRANSACTION_COLUMNS) - set(chunk.columns)
            if missing:
                raise SourceError(f"{TRANSACTIONS_FILE} is missing columns: {sorted(missing)}")
            if remaining is not None:
                if remaining <= 0:
                    break
                chunk = chunk.iloc[:remaining]
                remaining -= len(chunk)
            yield chunk


def read_csv_member(source: DataSource, name: str) -> pd.DataFrame:
    with source.open(name) as handle:
        return pd.read_csv(handle, dtype=str, keep_default_na=False, na_values=[""])


def read_mcc_codes(source: DataSource) -> dict[str, str]:
    with source.open(MCC_FILE) as handle:
        data = json.load(io.TextIOWrapper(handle, encoding="utf-8"))
    if not isinstance(data, dict):
        raise SourceError(f"{MCC_FILE} must be a JSON object mapping code -> description")
    return {str(k): str(v) for k, v in data.items()}


def iter_fraud_labels(source: DataSource, chunk_size: int) -> Iterator[pd.DataFrame]:
    if not source.has(LABELS_FILE):
        log.warning("labels_missing", extra={"file": LABELS_FILE})
        return
    buffer: list[tuple[str, str]] = []
    with source.open(LABELS_FILE) as handle:
        for key, value in ijson.kvitems(handle, "target"):
            buffer.append((key, value))
            if len(buffer) >= chunk_size:
                yield pd.DataFrame(buffer, columns=["transaction_id", "target"])
                buffer = []
    if buffer:
        yield pd.DataFrame(buffer, columns=["transaction_id", "target"])
