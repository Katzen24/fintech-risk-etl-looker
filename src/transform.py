from __future__ import annotations

import json
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

CHANNEL_MAP: dict[str, str] = {
    "chip transaction": "chip",
    "swipe transaction": "swipe",
    "online transaction": "online",
}

TRANSACTION_OUTPUT_COLUMNS: list[str] = [
    "transaction_id",
    "txn_ts",
    "client_id",
    "card_id",
    "amount",
    "channel",
    "merchant_id",
    "merchant_city",
    "merchant_state",
    "merchant_zip",
    "mcc",
    "errors",
    "error_count",
    "is_refund",
]

CARD_OUTPUT_COLUMNS: list[str] = [
    "card_id",
    "client_id",
    "card_brand",
    "card_type",
    "has_chip",
    "num_cards_issued",
    "credit_limit",
    "acct_open_date",
    "expires_on",
    "year_pin_last_changed",
    "card_on_dark_web",
]

USER_OUTPUT_COLUMNS: list[str] = [
    "client_id",
    "current_age",
    "retirement_age",
    "birth_year",
    "birth_month",
    "gender",
    "latitude",
    "longitude",
    "per_capita_income",
    "yearly_income",
    "total_debt",
    "credit_score",
    "num_credit_cards",
]


@dataclass(frozen=True)
class TransactionRules:
    max_abs_amount: float = 100_000.0
    min_date: str = "2000-01-01"
    max_date: str = "2030-12-31"


@dataclass
class TransactionBatch:
    clean: pd.DataFrame
    rejected: pd.DataFrame
    duplicates: int

    @property
    def total(self) -> int:
        return len(self.clean) + len(self.rejected) + self.duplicates


@dataclass(frozen=True)
class OutlierBounds:
    q1: float
    q3: float
    lower: float
    upper: float


def parse_money(values: pd.Series) -> pd.Series:
    cleaned = values.astype("string").str.strip().str.replace(r"[\$,\s]", "", regex=True).replace({"": pd.NA})
    return pd.to_numeric(cleaned, errors="coerce").astype("float64")


def to_int(values: pd.Series) -> pd.Series:
    numeric = pd.to_numeric(values, errors="coerce")
    whole = numeric.where(numeric.isna() | (numeric == np.floor(numeric)))
    return whole.astype("Int64")


def to_bool(values: pd.Series) -> pd.Series:
    normalized = values.astype("string").str.strip().str.lower()
    mapped = normalized.map({"yes": True, "no": False, "true": True, "false": False, "1": True, "0": False})
    return mapped.astype("boolean")


def parse_month_year(values: pd.Series) -> pd.Series:
    return pd.to_datetime(values.astype("string").str.strip(), format="%m/%Y", errors="coerce").dt.date


def normalize_zip(values: pd.Series) -> pd.Series:
    text = values.astype("string").str.strip().str.replace(r"\.0+$", "", regex=True)
    padded = text.where(~text.str.fullmatch(r"\d{1,4}", na=False), text.str.zfill(5))
    return padded.replace({"": pd.NA})


def map_channel(values: pd.Series) -> pd.Series:
    return values.astype("string").str.strip().str.lower().map(CHANNEL_MAP).astype("string")


def count_errors(values: pd.Series) -> pd.Series:
    text = values.astype("string").str.strip().replace({"": pd.NA})
    counts = text.str.count(",") + 1
    return counts.fillna(0).astype("int16")


def _strip(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for column in out.columns:
        if out[column].dtype == object or pd.api.types.is_string_dtype(out[column]):
            out[column] = out[column].astype("string").str.strip().replace({"": pd.NA})
    return out


def _rejection_reasons(work: pd.DataFrame, raw: pd.DataFrame, rules: TransactionRules) -> pd.Series:
    min_ts = pd.Timestamp(rules.min_date)
    max_ts = pd.Timestamp(rules.max_date) + pd.Timedelta(days=1)
    checks: dict[str, pd.Series] = {
        "missing_transaction_id": work["transaction_id"].isna(),
        "invalid_date": work["txn_ts"].isna(),
        "date_out_of_range": work["txn_ts"].notna() & ((work["txn_ts"] < min_ts) | (work["txn_ts"] >= max_ts)),
        "missing_client_id": work["client_id"].isna(),
        "missing_card_id": work["card_id"].isna(),
        "missing_amount": raw["amount"].isna(),
        "invalid_amount": raw["amount"].notna() & work["amount"].isna(),
        "amount_out_of_range": work["amount"].abs() > rules.max_abs_amount,
        "missing_mcc": work["mcc"].isna(),
        "unknown_channel": work["channel"].isna(),
    }
    reasons = pd.Series("", index=work.index, dtype="object")
    for name, mask in checks.items():
        reasons = reasons + np.where(mask.fillna(False).to_numpy(dtype=bool), name + ";", "")
    return reasons.str.rstrip(";")


def clean_transactions(raw: pd.DataFrame, rules: TransactionRules | None = None) -> TransactionBatch:
    rules = rules or TransactionRules()
    source = _strip(raw)
    work = pd.DataFrame(index=source.index)
    work["transaction_id"] = to_int(source["id"])
    work["txn_ts"] = pd.to_datetime(source["date"], errors="coerce", format="ISO8601")
    work["client_id"] = to_int(source["client_id"])
    work["card_id"] = to_int(source["card_id"])
    work["amount"] = parse_money(source["amount"]).round(2)
    work["channel"] = map_channel(source["use_chip"])
    work["merchant_id"] = to_int(source["merchant_id"])
    work["merchant_city"] = source["merchant_city"].astype("string")
    work["merchant_state"] = source["merchant_state"].astype("string").str.upper()
    work.loc[work["channel"] == "online", "merchant_state"] = pd.NA
    work["merchant_zip"] = normalize_zip(source["zip"])
    work["mcc"] = to_int(source["mcc"])
    work["errors"] = source["errors"].astype("string")
    work["error_count"] = count_errors(source["errors"])
    work["is_refund"] = work["amount"] < 0

    reasons = _rejection_reasons(work, source, rules)
    rejected_mask = reasons != ""

    rejected = pd.DataFrame(
        {
            "source_row": raw.loc[rejected_mask].apply(
                lambda row: json.dumps({k: (None if pd.isna(v) else v) for k, v in row.items()}),
                axis=1,
            )
            if rejected_mask.any()
            else pd.Series(dtype="object"),
            "reasons": reasons[rejected_mask],
        }
    )

    valid = work.loc[~rejected_mask]
    duplicated = valid["transaction_id"].duplicated(keep="first")
    clean = valid.loc[~duplicated, TRANSACTION_OUTPUT_COLUMNS].reset_index(drop=True)
    return TransactionBatch(clean=clean, rejected=rejected.reset_index(drop=True), duplicates=int(duplicated.sum()))


def clean_cards(raw: pd.DataFrame) -> pd.DataFrame:
    source = _strip(raw)
    out = pd.DataFrame(
        {
            "card_id": to_int(source["id"]),
            "client_id": to_int(source["client_id"]),
            "card_brand": source["card_brand"].astype("string"),
            "card_type": source["card_type"].astype("string"),
            "has_chip": to_bool(source["has_chip"]),
            "num_cards_issued": to_int(source["num_cards_issued"]),
            "credit_limit": parse_money(source["credit_limit"]),
            "acct_open_date": parse_month_year(source["acct_open_date"]),
            "expires_on": parse_month_year(source["expires"]),
            "year_pin_last_changed": to_int(source["year_pin_last_changed"]),
            "card_on_dark_web": to_bool(source["card_on_dark_web"]),
        }
    )
    out = out.dropna(subset=["card_id"]).drop_duplicates(subset=["card_id"], keep="first")
    return out[CARD_OUTPUT_COLUMNS].reset_index(drop=True)


def clean_users(raw: pd.DataFrame) -> pd.DataFrame:
    source = _strip(raw)
    out = pd.DataFrame(
        {
            "client_id": to_int(source["id"]),
            "current_age": to_int(source["current_age"]),
            "retirement_age": to_int(source["retirement_age"]),
            "birth_year": to_int(source["birth_year"]),
            "birth_month": to_int(source["birth_month"]),
            "gender": source["gender"].astype("string"),
            "latitude": pd.to_numeric(source["latitude"], errors="coerce"),
            "longitude": pd.to_numeric(source["longitude"], errors="coerce"),
            "per_capita_income": parse_money(source["per_capita_income"]),
            "yearly_income": parse_money(source["yearly_income"]),
            "total_debt": parse_money(source["total_debt"]),
            "credit_score": to_int(source["credit_score"]),
            "num_credit_cards": to_int(source["num_credit_cards"]),
        }
    )
    out = out.dropna(subset=["client_id"]).drop_duplicates(subset=["client_id"], keep="first")
    return out[USER_OUTPUT_COLUMNS].reset_index(drop=True)


def clean_mcc_codes(codes: dict[str, str]) -> pd.DataFrame:
    frame = pd.DataFrame(list(codes.items()), columns=["mcc", "description"])
    frame["mcc"] = to_int(frame["mcc"])
    frame["description"] = frame["description"].astype("string").str.strip()
    return frame.dropna(subset=["mcc"]).drop_duplicates(subset=["mcc"]).reset_index(drop=True)


def clean_fraud_labels(raw: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame(
        {
            "transaction_id": to_int(raw["transaction_id"]),
            "is_fraud": to_bool(raw["target"]),
        }
    )
    out = out.dropna().drop_duplicates(subset=["transaction_id"], keep="first")
    return out.reset_index(drop=True)


def iqr_bounds(values: pd.Series, k: float = 1.5) -> OutlierBounds:
    series = pd.to_numeric(values, errors="coerce").dropna()
    if series.empty:
        return OutlierBounds(np.nan, np.nan, np.nan, np.nan)
    q1 = float(series.quantile(0.25))
    q3 = float(series.quantile(0.75))
    spread = q3 - q1
    return OutlierBounds(q1=q1, q3=q3, lower=q1 - k * spread, upper=q3 + k * spread)


def zscores(values: pd.Series) -> pd.Series:
    series = pd.to_numeric(values, errors="coerce").astype("float64")
    std = series.std(ddof=0)
    if not np.isfinite(std) or std == 0:
        return pd.Series(0.0, index=series.index)
    return (series - series.mean()) / std


def build_amount_profile(frame: pd.DataFrame, k: float = 1.5) -> pd.DataFrame:
    purchases = frame.loc[frame["amount"] > 0, ["mcc", "amount"]].astype({"amount": "float64"})
    columns = ["mcc", "n", "mean_amount", "std_amount", "q1", "q3", "iqr", "lower_bound", "upper_bound"]
    if purchases.empty:
        return pd.DataFrame(columns=columns)
    grouped = purchases.groupby("mcc")["amount"]
    profile = pd.DataFrame(
        {
            "n": grouped.size(),
            "mean_amount": grouped.mean(),
            "std_amount": grouped.std(ddof=0).fillna(0.0),
            "q1": grouped.quantile(0.25),
            "q3": grouped.quantile(0.75),
        }
    ).reset_index()
    profile["iqr"] = profile["q3"] - profile["q1"]
    profile["lower_bound"] = profile["q1"] - k * profile["iqr"]
    profile["upper_bound"] = profile["q3"] + k * profile["iqr"]
    return profile[columns]


def flag_outliers(frame: pd.DataFrame, profile: pd.DataFrame, z_threshold: float = 3.0) -> pd.DataFrame:
    stats = profile[["mcc", "mean_amount", "std_amount", "lower_bound", "upper_bound"]]
    merged = frame.merge(stats, on="mcc", how="left")
    is_purchase = merged["amount"] > 0
    safe_std = merged["std_amount"].where(merged["std_amount"] > 0)
    merged["z_score"] = ((merged["amount"] - merged["mean_amount"]) / safe_std).where(is_purchase)
    merged["is_outlier_iqr"] = (
        is_purchase & ((merged["amount"] > merged["upper_bound"]) | (merged["amount"] < merged["lower_bound"]))
    ).fillna(False)
    merged["is_outlier_z"] = (is_purchase & (merged["z_score"].abs() > z_threshold)).fillna(False)
    return merged.drop(columns=["mean_amount", "std_amount", "lower_bound", "upper_bound"])


@dataclass
class AmountAccumulator:
    _mcc: list[np.ndarray] = field(default_factory=list)
    _amount: list[np.ndarray] = field(default_factory=list)

    def add(self, clean: pd.DataFrame) -> None:
        if clean.empty:
            return
        self._mcc.append(clean["mcc"].to_numpy(dtype="int32"))
        self._amount.append(clean["amount"].to_numpy(dtype="float64"))

    def to_frame(self) -> pd.DataFrame:
        if not self._mcc:
            return pd.DataFrame({"mcc": pd.Series(dtype="int32"), "amount": pd.Series(dtype="float64")})
        return pd.DataFrame({"mcc": np.concatenate(self._mcc), "amount": np.concatenate(self._amount)})
