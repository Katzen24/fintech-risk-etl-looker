from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _row(**overrides: str | None) -> dict[str, str | None]:
    base: dict[str, str | None] = {
        "id": "7475327",
        "date": "2010-01-01 00:01:00",
        "client_id": "1556",
        "card_id": "2972",
        "amount": "$14.57",
        "use_chip": "Swipe Transaction",
        "merchant_id": "59935",
        "merchant_city": "Beulah",
        "merchant_state": "ND",
        "zip": "58523.0",
        "mcc": "5499",
        "errors": None,
    }
    base.update(overrides)
    return base


@pytest.fixture
def make_row():
    return _row


@pytest.fixture
def raw_transactions() -> pd.DataFrame:
    rows = [
        _row(),
        _row(id="7475328", amount="$-77.00", use_chip="Chip Transaction"),
        _row(id="7475329", use_chip="Online Transaction", merchant_city="ONLINE", merchant_state=None, zip=None),
        _row(id="7475330", errors="Bad PIN,Insufficient Balance"),
        _row(id="7475327"),
        _row(id="7475331", amount=None),
        _row(id="7475332", amount="$abc"),
        _row(id="7475333", date="not a date"),
        _row(id="7475334", card_id=None),
        _row(id="7475335", date="1999-12-31 23:59:59"),
        _row(id="7475336", amount="$250,000.00"),
        _row(id="7475337", use_chip="Tap to Pay"),
    ]
    return pd.DataFrame(rows, dtype="string")
