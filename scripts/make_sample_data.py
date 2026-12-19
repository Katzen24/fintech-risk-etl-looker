from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

MCC_CODES: dict[str, tuple[str, float, float]] = {
    "5411": ("Grocery Stores, Supermarkets", 3.6, 0.7),
    "5812": ("Eating Places and Restaurants", 3.3, 0.6),
    "5814": ("Fast Food Restaurants", 2.4, 0.5),
    "5541": ("Service Stations", 3.5, 0.5),
    "5499": ("Miscellaneous Food Stores", 2.9, 0.7),
    "5311": ("Department Stores", 4.0, 0.8),
    "5300": ("Wholesale Clubs", 4.3, 0.6),
    "5912": ("Drug Stores and Pharmacies", 3.2, 0.7),
    "4829": ("Money Transfer", 4.6, 0.9),
    "4121": ("Taxicabs and Limousines", 3.0, 0.5),
    "4784": ("Tolls and Bridge Fees", 2.0, 0.4),
    "4814": ("Telecommunication Services", 4.0, 0.3),
    "4900": ("Utilities - Electric, Gas, Water, Sanitary", 4.5, 0.4),
    "5732": ("Electronics Stores", 4.8, 0.9),
    "5815": ("Digital Goods - Media, Books, Apps", 2.5, 0.6),
    "5942": ("Book Stores", 3.1, 0.5),
    "7538": ("Automotive Service Shops", 5.0, 0.7),
    "7832": ("Motion Picture Theaters", 3.0, 0.3),
    "7011": ("Lodging - Hotels, Motels, Resorts", 5.3, 0.6),
    "3000": ("Steel Products Manufacturing", 4.4, 0.8),
}

STATES = ["CA", "TX", "NY", "FL", "IL", "OH", "GA", "NC", "MI", "WA", "AZ", "PA"]
CITIES = {
    "CA": "Los Angeles",
    "TX": "Houston",
    "NY": "New York",
    "FL": "Miami",
    "IL": "Chicago",
    "OH": "Columbus",
    "GA": "Atlanta",
    "NC": "Charlotte",
    "MI": "Detroit",
    "WA": "Seattle",
    "AZ": "Phoenix",
    "PA": "Philadelphia",
}
ERRORS = [
    "Insufficient Balance",
    "Bad PIN",
    "Technical Glitch",
    "Bad Card Number",
    "Bad Expiration",
    "Bad CVV",
    "Bad Zipcode",
]
STREETS = ["Oak Street", "Maple Avenue", "Cedar Lane", "Pine Road", "Elm Drive", "Lake View", "Hill Court"]


def money(value: float) -> str:
    return f"${value:.2f}" if value >= 0 else f"$-{abs(value):.2f}"


def make_users(rng: np.random.Generator, n: int) -> pd.DataFrame:
    ages = rng.integers(19, 85, n)
    income = rng.lognormal(10.8, 0.45, n).round()
    return pd.DataFrame(
        {
            "id": np.arange(n),
            "current_age": ages,
            "retirement_age": rng.integers(60, 72, n),
            "birth_year": 2019 - ages,
            "birth_month": rng.integers(1, 13, n),
            "gender": rng.choice(["Female", "Male"], n),
            "address": [f"{rng.integers(100, 9999)} {rng.choice(STREETS)}" for _ in range(n)],
            "latitude": rng.uniform(26, 47, n).round(2),
            "longitude": rng.uniform(-122, -71, n).round(2),
            "per_capita_income": [f"${int(v * 0.5)}" for v in income],
            "yearly_income": [f"${int(v)}" for v in income],
            "total_debt": [f"${int(v)}" for v in (income * rng.uniform(0, 2.2, n)).round()],
            "credit_score": rng.integers(480, 850, n),
            "num_credit_cards": rng.integers(1, 6, n),
        }
    )


def make_cards(rng: np.random.Generator, users: pd.DataFrame, per_user: int = 2) -> pd.DataFrame:
    client_ids = np.repeat(users["id"].to_numpy(), per_user)
    n = len(client_ids)
    brands = rng.choice(["Visa", "Mastercard", "Amex", "Discover"], n, p=[0.45, 0.4, 0.1, 0.05])
    types = rng.choice(["Debit", "Credit", "Debit (Prepaid)"], n, p=[0.55, 0.35, 0.1])
    limits = rng.lognormal(9.4, 0.6, n).round()
    return pd.DataFrame(
        {
            "id": np.arange(n),
            "client_id": client_ids,
            "card_brand": brands,
            "card_type": types,
            "card_number": [f"40000000{rng.integers(10_000_000, 99_999_999)}" for _ in range(n)],
            "expires": [f"{rng.integers(1, 13):02d}/{rng.integers(2020, 2026)}" for _ in range(n)],
            "cvv": rng.integers(100, 999, n),
            "has_chip": rng.choice(["YES", "NO"], n, p=[0.9, 0.1]),
            "num_cards_issued": rng.integers(1, 3, n),
            "credit_limit": [f"${int(v)}" for v in limits],
            "acct_open_date": [f"{rng.integers(1, 13):02d}/{rng.integers(2000, 2018)}" for _ in range(n)],
            "year_pin_last_changed": rng.integers(2008, 2019, n),
            "card_on_dark_web": "No",
        }
    )


def make_transactions(rng: np.random.Generator, cards: pd.DataFrame, n: int) -> tuple[pd.DataFrame, dict[str, str]]:
    start = pd.Timestamp("2018-01-01")
    seconds = np.sort(rng.integers(0, 730 * 86_400, n))
    dates = start + pd.to_timedelta(seconds, unit="s")
    card_idx = rng.integers(0, len(cards), n)
    mcc_keys = list(MCC_CODES)
    weights = np.array([12, 11, 10, 9, 7, 6, 5, 5, 4, 4, 3, 3, 3, 3, 3, 2, 2, 2, 2, 1], dtype=float)
    mccs = rng.choice(mcc_keys, n, p=weights / weights.sum())
    mu = np.array([MCC_CODES[m][1] for m in mccs])
    sigma = np.array([MCC_CODES[m][2] for m in mccs])
    amounts = rng.lognormal(mu, sigma).round(2)
    spikes = rng.random(n) < 0.006
    amounts[spikes] = (amounts[spikes] * rng.uniform(8, 20, spikes.sum())).round(2)
    refunds = rng.random(n) < 0.02
    amounts[refunds] = -amounts[refunds]
    channels = rng.choice(["Swipe Transaction", "Chip Transaction", "Online Transaction"], n, p=[0.5, 0.38, 0.12])
    states = rng.choice(STATES, n)
    is_online = channels == "Online Transaction"
    errors = np.where(rng.random(n) < 0.03, rng.choice(ERRORS, n), "")
    double_error = (errors != "") & (rng.random(n) < 0.15)
    errors = np.where(double_error, np.char.add(np.char.add(errors.astype(str), ","), "Bad PIN"), errors)

    frame = pd.DataFrame(
        {
            "id": np.arange(7_475_327, 7_475_327 + n),
            "date": dates.strftime("%Y-%m-%d %H:%M:%S"),
            "client_id": cards["client_id"].to_numpy()[card_idx],
            "card_id": cards["id"].to_numpy()[card_idx],
            "amount": [money(v) for v in amounts],
            "use_chip": channels,
            "merchant_id": rng.integers(10_000, 99_999, n),
            "merchant_city": np.where(is_online, "ONLINE", [CITIES[s] for s in states]),
            "merchant_state": np.where(is_online, "", states),
            "zip": np.where(is_online, "", [f"{v}.0" for v in rng.integers(10_000, 99_999, n)]),
            "mcc": mccs,
            "errors": errors,
        }
    )

    risk = 0.004 + 0.05 * is_online + 0.08 * spikes + 0.02 * (errors != "")
    fraud = rng.random(n) < risk
    labeled = rng.random(n) < 0.68
    labels = {str(i): ("Yes" if f else "No") for i, f, lab in zip(frame["id"], fraud, labeled, strict=False) if lab}
    return frame, labels


def inject_dirty_rows(rng: np.random.Generator, frame: pd.DataFrame) -> pd.DataFrame:
    duplicates = frame.sample(15, random_state=7)
    dirty = frame.sample(12, random_state=11).astype(object)
    dirty["id"] = np.arange(9_900_000, 9_900_000 + len(dirty))
    dirty.iloc[0:3, dirty.columns.get_loc("amount")] = ""
    dirty.iloc[3:5, dirty.columns.get_loc("amount")] = "$abc"
    dirty.iloc[5:7, dirty.columns.get_loc("date")] = ""
    dirty.iloc[7:8, dirty.columns.get_loc("date")] = "1985-03-04 10:00:00"
    dirty.iloc[8:10, dirty.columns.get_loc("card_id")] = ""
    dirty.iloc[10:11, dirty.columns.get_loc("use_chip")] = "Contactless Magic"
    dirty.iloc[11:12, dirty.columns.get_loc("amount")] = "$250000.00"
    out = pd.concat([frame, duplicates, dirty], ignore_index=True)
    return out.sample(frac=1.0, random_state=3).sort_values("date", kind="stable").reset_index(drop=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a synthetic sample in the Kaggle dataset format")
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parent.parent / "data" / "sample")
    parser.add_argument("--transactions", type=int, default=6000)
    parser.add_argument("--users", type=int, default=150)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    rng = np.random.default_rng(args.seed)
    users = make_users(rng, args.users)
    cards = make_cards(rng, users)
    transactions, labels = make_transactions(rng, cards, args.transactions)
    transactions = inject_dirty_rows(rng, transactions)

    args.out.mkdir(parents=True, exist_ok=True)
    users.to_csv(args.out / "users_data.csv", index=False)
    cards.to_csv(args.out / "cards_data.csv", index=False)
    transactions.to_csv(args.out / "transactions_data.csv", index=False)
    (args.out / "mcc_codes.json").write_text(
        json.dumps({k: v[0] for k, v in MCC_CODES.items()}, indent=2), encoding="utf-8"
    )
    (args.out / "train_fraud_labels.json").write_text(json.dumps({"target": labels}), encoding="utf-8")
    print(f"Sample written to {args.out} ({len(transactions)} transactions)")


if __name__ == "__main__":
    main()
