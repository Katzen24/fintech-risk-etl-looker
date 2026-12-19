from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.transform import (
    AmountAccumulator,
    TransactionRules,
    build_amount_profile,
    clean_cards,
    clean_fraud_labels,
    clean_mcc_codes,
    clean_transactions,
    clean_users,
    count_errors,
    flag_outliers,
    iqr_bounds,
    map_channel,
    normalize_zip,
    parse_money,
    zscores,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("$14.57", 14.57),
        ("$-77.00", -77.0),
        ("-$5.10", -5.10),
        ("$1,234.50", 1234.5),
        (" 80 ", 80.0),
    ],
)
def test_parse_money_handles_dataset_formats(raw: str, expected: float) -> None:
    assert parse_money(pd.Series([raw])).iloc[0] == pytest.approx(expected)


def test_parse_money_returns_nan_for_garbage() -> None:
    result = parse_money(pd.Series(["$abc", "", None]))
    assert result.isna().all()


def test_map_channel_normalizes_labels() -> None:
    result = map_channel(pd.Series(["Swipe Transaction", "chip transaction ", "Online Transaction", "Other"]))
    assert result.tolist()[:3] == ["swipe", "chip", "online"]
    assert pd.isna(result.iloc[3])


def test_normalize_zip_strips_float_suffix_and_pads() -> None:
    result = normalize_zip(pd.Series(["58523.0", "2116.0", None]))
    assert result.iloc[0] == "58523"
    assert result.iloc[1] == "02116"
    assert pd.isna(result.iloc[2])


def test_count_errors_counts_comma_separated_values() -> None:
    result = count_errors(pd.Series(["Bad PIN", "Bad PIN,Technical Glitch", None, ""]))
    assert result.tolist() == [1, 2, 0, 0]


def test_clean_transactions_splits_clean_rejected_and_duplicates(raw_transactions: pd.DataFrame) -> None:
    batch = clean_transactions(raw_transactions)
    assert len(batch.clean) == 4
    assert batch.duplicates == 1
    assert len(batch.rejected) == 7
    assert batch.total == len(raw_transactions)
    assert batch.clean["transaction_id"].is_unique


def test_clean_transactions_assigns_rejection_reasons(raw_transactions: pd.DataFrame) -> None:
    reasons = set(clean_transactions(raw_transactions).rejected["reasons"])
    assert {
        "missing_amount",
        "invalid_amount",
        "invalid_date",
        "missing_card_id",
        "date_out_of_range",
        "amount_out_of_range",
        "unknown_channel",
    } == reasons


def test_rejected_rows_keep_original_payload(raw_transactions: pd.DataFrame) -> None:
    rejected = clean_transactions(raw_transactions).rejected
    row = rejected.loc[rejected["reasons"] == "invalid_amount", "source_row"].iloc[0]
    assert '"amount": "$abc"' in row


def test_clean_transactions_derives_flags(raw_transactions: pd.DataFrame) -> None:
    clean = clean_transactions(raw_transactions).clean.set_index("transaction_id")
    assert bool(clean.loc[7475328, "is_refund"]) is True
    assert bool(clean.loc[7475327, "is_refund"]) is False
    assert clean.loc[7475330, "error_count"] == 2
    assert pd.isna(clean.loc[7475329, "merchant_state"])
    assert clean.loc[7475327, "merchant_zip"] == "58523"
    assert clean.loc[7475327, "amount"] == pytest.approx(14.57)


def test_online_transactions_drop_state_even_if_present(make_row) -> None:
    raw = pd.DataFrame([make_row(use_chip="Online Transaction", merchant_state="CA")], dtype="string")
    clean = clean_transactions(raw).clean
    assert pd.isna(clean.loc[0, "merchant_state"])


def test_custom_rules_change_amount_limit(make_row) -> None:
    raw = pd.DataFrame([make_row(amount="$600.00")], dtype="string")
    batch = clean_transactions(raw, TransactionRules(max_abs_amount=500))
    assert batch.clean.empty
    assert batch.rejected.loc[0, "reasons"] == "amount_out_of_range"


def test_duplicate_keeps_first_occurrence(make_row) -> None:
    raw = pd.DataFrame([make_row(amount="$10.00"), make_row(amount="$99.00")], dtype="string")
    batch = clean_transactions(raw)
    assert batch.duplicates == 1
    assert batch.clean.loc[0, "amount"] == pytest.approx(10.0)


def test_iqr_bounds_match_manual_calculation() -> None:
    values = pd.Series([1, 2, 3, 4, 5, 6, 7, 8, 9, 100])
    bounds = iqr_bounds(values, k=1.5)
    q1, q3 = np.percentile(values, [25, 75])
    assert bounds.q1 == pytest.approx(q1)
    assert bounds.q3 == pytest.approx(q3)
    assert bounds.upper == pytest.approx(q3 + 1.5 * (q3 - q1))
    assert bounds.upper < 100


def test_iqr_bounds_empty_series() -> None:
    assert np.isnan(iqr_bounds(pd.Series([], dtype=float)).upper)


def test_zscores_zero_variance_is_zero() -> None:
    assert zscores(pd.Series([5.0, 5.0, 5.0])).eq(0).all()


def test_zscores_are_standardized() -> None:
    result = zscores(pd.Series([1.0, 2.0, 3.0, 4.0, 5.0]))
    assert result.mean() == pytest.approx(0.0)
    assert result.std(ddof=0) == pytest.approx(1.0)


def test_amount_profile_ignores_refunds_and_groups_by_mcc() -> None:
    frame = pd.DataFrame({"mcc": [1, 1, 1, 2, 2], "amount": [10.0, 20.0, -500.0, 5.0, 7.0]})
    profile = build_amount_profile(frame).set_index("mcc")
    assert profile.loc[1, "n"] == 2
    assert profile.loc[1, "mean_amount"] == pytest.approx(15.0)
    assert profile.loc[2, "q1"] <= profile.loc[2, "q3"]


def test_flag_outliers_marks_extreme_purchase_only() -> None:
    normal = list(np.linspace(20, 40, 50))
    frame = pd.DataFrame({"mcc": [5411] * 52, "amount": [*normal, 2_000.0, -2_000.0]})
    profile = build_amount_profile(frame, k=1.5)
    flagged = flag_outliers(frame, profile, z_threshold=3.0)
    assert bool(flagged.loc[50, "is_outlier_iqr"]) is True
    assert bool(flagged.loc[50, "is_outlier_z"]) is True
    assert bool(flagged.loc[51, "is_outlier_iqr"]) is False
    assert pd.isna(flagged.loc[51, "z_score"])
    assert int(flagged["is_outlier_iqr"].sum()) == 1


def test_flag_outliers_unknown_mcc_is_not_flagged() -> None:
    profile = build_amount_profile(pd.DataFrame({"mcc": [1, 1], "amount": [1.0, 2.0]}))
    flagged = flag_outliers(pd.DataFrame({"mcc": [999], "amount": [10_000.0]}), profile)
    assert not flagged["is_outlier_iqr"].any()
    assert not flagged["is_outlier_z"].any()


def test_accumulator_concatenates_chunks() -> None:
    acc = AmountAccumulator()
    acc.add(pd.DataFrame({"mcc": pd.array([1, 2], dtype="Int64"), "amount": [1.0, 2.0]}))
    acc.add(pd.DataFrame({"mcc": pd.array([3], dtype="Int64"), "amount": [3.0]}))
    acc.add(pd.DataFrame({"mcc": pd.array([], dtype="Int64"), "amount": []}))
    frame = acc.to_frame()
    assert frame["mcc"].tolist() == [1, 2, 3]
    assert frame["amount"].sum() == pytest.approx(6.0)


def test_clean_cards_drops_sensitive_fields_and_parses_types() -> None:
    raw = pd.DataFrame(
        [
            {
                "id": "4524",
                "client_id": "825",
                "card_brand": "Visa",
                "card_type": "Debit",
                "card_number": "4344676511950444",
                "expires": "12/2022",
                "cvv": "623",
                "has_chip": "YES",
                "num_cards_issued": "2",
                "credit_limit": "$24295",
                "acct_open_date": "09/2002",
                "year_pin_last_changed": "2008",
                "card_on_dark_web": "No",
            }
        ],
        dtype="string",
    )
    cards = clean_cards(raw)
    assert "card_number" not in cards.columns
    assert "cvv" not in cards.columns
    assert cards.loc[0, "credit_limit"] == pytest.approx(24295.0)
    assert bool(cards.loc[0, "has_chip"]) is True
    assert bool(cards.loc[0, "card_on_dark_web"]) is False
    assert str(cards.loc[0, "acct_open_date"]) == "2002-09-01"


def test_clean_users_drops_address() -> None:
    raw = pd.DataFrame(
        [
            {
                "id": "825",
                "current_age": "53",
                "retirement_age": "66",
                "birth_year": "1966",
                "birth_month": "11",
                "gender": "Female",
                "address": "462 Rose Lane",
                "latitude": "34.15",
                "longitude": "-117.76",
                "per_capita_income": "$29278",
                "yearly_income": "$59696",
                "total_debt": "$127613",
                "credit_score": "787",
                "num_credit_cards": "5",
            }
        ],
        dtype="string",
    )
    users = clean_users(raw)
    assert "address" not in users.columns
    assert users.loc[0, "yearly_income"] == pytest.approx(59696.0)
    assert users.loc[0, "credit_score"] == 787


def test_clean_mcc_codes() -> None:
    frame = clean_mcc_codes({"5812": "Eating Places and Restaurants", "bad": "x"})
    assert frame["mcc"].tolist() == [5812]


def test_clean_fraud_labels_maps_yes_no_and_dedupes() -> None:
    raw = pd.DataFrame({"transaction_id": ["1", "2", "2", "3"], "target": ["Yes", "No", "Yes", "maybe"]})
    labels = clean_fraud_labels(raw)
    assert labels["transaction_id"].tolist() == [1, 2]
    assert labels["is_fraud"].tolist() == [True, False]
