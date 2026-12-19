from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import streamlit as st

from dashboard import components as ui
from dashboard.data import DashboardData, load_data

ASSETS = Path(__file__).resolve().parent / "assets"
MIN_LABELED_FOR_RATE = 30

st.set_page_config(page_title="Transaction risk · ETL to Looker Studio", layout="wide")
st.markdown(ui.css(str(ASSETS / "style.css")), unsafe_allow_html=True)


@st.cache_data(ttl=300, show_spinner="Loading marts…")
def get_data() -> DashboardData:
    return load_data()


def hhi_reading(hhi: float) -> tuple[str, str]:
    if hhi < 1500:
        return "Unconcentrated market", "good"
    if hhi < 2500:
        return "Moderate concentration", "warning"
    return "High concentration", "critical"


def render_header(data: DashboardData) -> None:
    runs = data.get("run_audit")
    chips: list[tuple[str, str]] = [(data.origin, "")]
    if not runs.empty:
        last = runs.sort_values("started_at").iloc[-1]
        status_text = {"success": "Last run OK", "failed_quality": "Quality failed", "failed": "Run failed"}
        chips.append((status_text.get(last["status"], str(last["status"])), f"status-{last['status']}"))
        if pd.notna(last["finished_at"]):
            chips.append((f"Updated {last['finished_at']:%Y-%m-%d %H:%M} UTC", ""))
    st.markdown(
        ui.header_html(
            "Transaction risk",
            "Volume, average ticket, labeled fraud, anomalies and MCC concentration",
            chips,
        ),
        unsafe_allow_html=True,
    )


def render_overview(data: DashboardData) -> None:
    kpi = data.get("kpi_overview").iloc[0]
    hhi_text, hhi_tone = hhi_reading(float(kpi["hhi_mcc"] or 0))
    fraud_tone = "critical" if float(kpi["fraud_rate"] or 0) > 0.01 else "good"
    kpis = [
        ui.Kpi(
            "Transactions",
            ui.fmt_int(kpi["txn_count"]),
            f"{kpi['first_date']:%Y-%m-%d} to {kpi['last_date']:%Y-%m-%d}",
        ),
        ui.Kpi("Gross volume", ui.fmt_money(kpi["gross_amount"]), f"Net {ui.fmt_money(kpi['net_amount'])}"),
        ui.Kpi(
            "Average ticket",
            ui.fmt_money(kpi["avg_ticket"], compact=False),
            f"Median {ui.fmt_money(kpi['median_ticket'], compact=False)}",
        ),
        ui.Kpi(
            "Fraud rate",
            ui.fmt_pct(kpi["fraud_rate"]),
            f"Over {ui.fmt_pct(kpi['label_coverage'], 0)} labeled",
            fraud_tone,
        ),
        ui.Kpi(
            "Outliers (IQR)",
            ui.fmt_pct(kpi["outlier_iqr_rate"]),
            f"Z-score: {ui.fmt_pct(kpi['outlier_z_rate'])}",
        ),
        ui.Kpi("HHI by MCC", f"{float(kpi['hhi_mcc'] or 0):,.0f}", hhi_text, hhi_tone),
    ]
    st.markdown(ui.kpi_grid_html(kpis), unsafe_allow_html=True)

    monthly = data.get("monthly_volume")
    if monthly.empty:
        return
    left, right = st.columns(2)
    with left:
        st.plotly_chart(
            ui.channel_lines(monthly, "month_start", "gross_amount", "Monthly gross volume by channel", "$,.3s", ""),
            use_container_width=True,
        )
    with right:
        totals = (
            monthly.groupby("month_start", as_index=False)[["fraud_count", "labeled_count"]]
            .sum()
            .assign(fraud_rate=lambda d: d["fraud_count"] / d["labeled_count"].where(d["labeled_count"] > 0))
        )
        st.plotly_chart(
            ui.single_line(totals, "month_start", "fraud_rate", "Monthly fraud rate (labeled)", ".2%", ""),
            use_container_width=True,
        )

    share_online = monthly.loc[monthly["channel"] == "online", "txn_count"].sum() / max(monthly["txn_count"].sum(), 1)
    st.markdown(
        ui.insight_html(
            f"Online transactions make up <strong>{ui.fmt_pct(share_online, 1)}</strong> of the total. "
            f"The top 10 MCCs account for <strong>{ui.fmt_pct(kpi['top10_mcc_share'], 1)}</strong> of gross volume, "
            f"and fraud represents <strong>{ui.fmt_pct(kpi['fraud_amount_share'])}</strong> of the purchased amount."
        ),
        unsafe_allow_html=True,
    )


def render_volume(data: DashboardData) -> None:
    daily = data.get("daily_volume")
    if daily.empty:
        st.info("No daily data.")
        return
    min_date, max_date = daily["txn_date"].min().date(), daily["txn_date"].max().date()
    c1, c2, c3 = st.columns([2, 2, 1])
    with c1:
        date_range = st.date_input("Date range", (min_date, max_date), min_value=min_date, max_value=max_date)
    with c2:
        channels = st.multiselect(
            "Channel",
            options=list(ui.CHANNEL_LABELS),
            default=list(ui.CHANNEL_LABELS),
            format_func=lambda c: ui.CHANNEL_LABELS[c],
        )
    with c3:
        grain = st.selectbox("Group by", ["Week", "Month", "Day"], index=0)

    start, end = date_range if isinstance(date_range, tuple) and len(date_range) == 2 else (min_date, max_date)
    view = daily[
        (daily["txn_date"].dt.date >= start) & (daily["txn_date"].dt.date <= end) & (daily["channel"].isin(channels))
    ]
    if view.empty:
        st.warning("No transactions match these filters.")
        return

    freq = {"Week": "W-MON", "Month": "MS", "Day": "D"}[grain]
    grouped = (
        view.groupby([pd.Grouper(key="txn_date", freq=freq), "channel"])
        .agg(gross_amount=("gross_amount", "sum"), purchase_count=("purchase_count", "sum"), txn=("txn_count", "sum"))
        .reset_index()
    )
    grouped["avg_ticket"] = grouped["gross_amount"] / grouped["purchase_count"].where(grouped["purchase_count"] > 0)

    totals = view[["txn_count", "gross_amount", "refund_amount", "purchase_count"]].sum()
    kpis = [
        ui.Kpi("Transactions in range", ui.fmt_int(totals["txn_count"])),
        ui.Kpi("Gross volume", ui.fmt_money(totals["gross_amount"])),
        ui.Kpi("Refunds", ui.fmt_money(totals["refund_amount"])),
        ui.Kpi(
            "Average ticket",
            ui.fmt_money(totals["gross_amount"] / max(totals["purchase_count"], 1), compact=False),
        ),
    ]
    st.markdown(ui.kpi_grid_html(kpis), unsafe_allow_html=True)

    st.plotly_chart(
        ui.channel_lines(grouped, "txn_date", "gross_amount", f"Gross volume by {grain.lower()}", "$,.3s", ""),
        use_container_width=True,
    )
    st.plotly_chart(
        ui.channel_lines(grouped, "txn_date", "avg_ticket", f"Average ticket by {grain.lower()}", "$,.2f", ""),
        use_container_width=True,
    )


def render_risk(data: DashboardData) -> None:
    segments = data.get("fraud_by_segment")
    if segments.empty:
        st.info("No risk segments.")
        return
    st.markdown(
        ui.section_html(
            "Fraud by segment",
            "The rate only uses transactions labeled in train_fraud_labels.json. "
            f"Segments with fewer than {MIN_LABELED_FOR_RATE} labeled transactions are hidden.",
        ),
        unsafe_allow_html=True,
    )

    def rate_by(columns: list[str]) -> pd.DataFrame:
        agg = segments.groupby(columns, as_index=False)[["txn_count", "labeled_count", "fraud_count"]].sum()
        agg["fraud_rate"] = agg["fraud_count"] / agg["labeled_count"].where(agg["labeled_count"] > 0)
        return agg[agg["labeled_count"] >= MIN_LABELED_FOR_RATE]

    by_brand_channel = rate_by(["card_brand", "channel"])
    st.plotly_chart(
        ui.grouped_bars(by_brand_channel, "card_brand", "fraud_rate", "Fraud rate by card brand and channel", ".2%"),
        use_container_width=True,
    )

    left, right = st.columns(2)
    hover = "<br>Labeled: %{customdata[1]:,}<br>Fraud cases: %{customdata[2]:,}"
    with left:
        by_type = rate_by(["card_type"])[["card_type", "fraud_rate", "txn_count", "labeled_count", "fraud_count"]]
        st.plotly_chart(
            ui.hbar(by_type, "card_type", "fraud_rate", "By card type", ".2%", hover),
            use_container_width=True,
        )
    with right:
        by_score = rate_by(["credit_score_band"])[
            ["credit_score_band", "fraud_rate", "txn_count", "labeled_count", "fraud_count"]
        ]
        st.plotly_chart(
            ui.hbar(by_score, "credit_score_band", "fraud_rate", "By credit score band", ".2%", hover),
            use_container_width=True,
        )

    left, right = st.columns(2)
    with left:
        errors = data.get("error_breakdown")
        if not errors.empty:
            errors = errors[errors["labeled_count"] >= max(5, MIN_LABELED_FOR_RATE // 3)]
            st.plotly_chart(
                ui.hbar(
                    errors[["error_type", "fraud_rate", "txn_count", "labeled_count", "fraud_count"]],
                    "error_type",
                    "fraud_rate",
                    "Fraud in transactions with authorization errors",
                    ".2%",
                    hover,
                ),
                use_container_width=True,
            )
    with right:
        states = data.get("state_risk")
        if not states.empty:
            top_states = states[states["labeled_count"] >= MIN_LABELED_FOR_RATE].nlargest(12, "fraud_rate")[
                ["merchant_state", "fraud_rate", "txn_count", "labeled_count", "fraud_count"]
            ]
            st.plotly_chart(
                ui.hbar(top_states, "merchant_state", "fraud_rate", "States with the highest fraud rate", ".2%", hover),
                use_container_width=True,
            )


def render_mcc(data: DashboardData) -> None:
    mcc = data.get("mcc_concentration")
    if mcc.empty:
        st.info("No MCC data.")
        return
    kpi = data.get("kpi_overview").iloc[0]
    hhi_text, _ = hhi_reading(float(kpi["hhi_mcc"] or 0))
    st.markdown(
        ui.insight_html(
            f"HHI of <strong>{float(kpi['hhi_mcc']):,.0f}</strong> across {int(kpi['distinct_mcc'])} MCCs "
            f"({hhi_text.lower()}). The top 10 explain <strong>{ui.fmt_pct(kpi['top10_mcc_share'], 1)}</strong> "
            "of gross volume. Reference: below 1,500 is unconcentrated and above 2,500 is highly concentrated."
        ),
        unsafe_allow_html=True,
    )
    top_n = st.slider("Number of MCCs", min_value=5, max_value=min(30, len(mcc)), value=min(15, len(mcc)))
    top = mcc.nsmallest(top_n, "amount_rank").copy()
    top["label"] = top["mcc"].astype(str) + " · " + top["mcc_description"].str.slice(0, 34)
    hover = "<br>Cumulative: %{customdata[0]:.1%}<br>Ticket: $%{customdata[1]:,.2f}"
    st.plotly_chart(
        ui.hbar(
            top[["label", "amount_share", "cumulative_amount_share", "avg_ticket"]],
            "label",
            "amount_share",
            f"Share of gross volume · top {top_n}",
            ".1%",
            hover,
        ),
        use_container_width=True,
    )
    st.dataframe(
        top[
            [
                "amount_rank",
                "mcc",
                "mcc_description",
                "mcc_group",
                "txn_count",
                "gross_amount",
                "amount_share",
                "cumulative_amount_share",
                "avg_ticket",
                "fraud_rate",
                "outlier_rate",
            ]
        ],
        hide_index=True,
        use_container_width=True,
        column_config={
            "amount_rank": st.column_config.NumberColumn("#", width="small"),
            "mcc": st.column_config.NumberColumn("MCC", format="%d"),
            "mcc_description": "Description",
            "mcc_group": "Group",
            "txn_count": st.column_config.NumberColumn("Transactions", format="%d"),
            "gross_amount": st.column_config.NumberColumn("Volume", format="$%.0f"),
            "amount_share": st.column_config.ProgressColumn("Share", format="%.3f", min_value=0, max_value=1),
            "cumulative_amount_share": st.column_config.NumberColumn("Cumulative", format="%.3f"),
            "avg_ticket": st.column_config.NumberColumn("Ticket", format="$%.2f"),
            "fraud_rate": st.column_config.NumberColumn("Fraud", format="%.4f"),
            "outlier_rate": st.column_config.NumberColumn("Outliers", format="%.4f"),
        },
    )


def render_anomalies(data: DashboardData) -> None:
    mcc = data.get("mcc_concentration")
    outliers = data.get("top_outliers")
    st.markdown(
        ui.section_html(
            "Unusual amount detection",
            "Bounds are computed per MCC over positive purchases: IQR (Q3 + k·IQR) and a Z-score against the "
            "mean and standard deviation of the same MCC. Refunds are never flagged.",
        ),
        unsafe_allow_html=True,
    )
    if not mcc.empty:
        rates = mcc[mcc["txn_count"] >= 50].nlargest(12, "outlier_rate").copy()
        rates["label"] = rates["mcc"].astype(str) + " · " + rates["mcc_description"].str.slice(0, 30)
        st.plotly_chart(
            ui.hbar(
                rates[["label", "outlier_rate", "txn_count"]],
                "label",
                "outlier_rate",
                "MCCs with the highest outlier share (IQR)",
                ".1%",
                "<br>Transactions: %{customdata[0]:,}",
            ),
            use_container_width=True,
        )
    if outliers.empty:
        st.info("No outliers detected.")
        return
    only_fraud = st.toggle("Show only outliers labeled as fraud", value=False)
    table = outliers[outliers["is_fraud"].fillna(False).astype(bool)] if only_fraud else outliers
    st.dataframe(
        table.head(300),
        hide_index=True,
        use_container_width=True,
        column_config={
            "transaction_id": st.column_config.NumberColumn("ID", format="%d"),
            "txn_ts": st.column_config.DatetimeColumn("Date", format="YYYY-MM-DD HH:mm"),
            "client_id": st.column_config.NumberColumn("Client", format="%d"),
            "card_id": st.column_config.NumberColumn("Card", format="%d"),
            "amount": st.column_config.NumberColumn("Amount", format="$%.2f"),
            "channel": "Channel",
            "merchant_state": "State",
            "mcc": st.column_config.NumberColumn("MCC", format="%d"),
            "mcc_description": "Description",
            "z_score": st.column_config.NumberColumn("Z", format="%.2f"),
            "is_outlier_iqr": "IQR",
            "is_outlier_z": "Z>threshold",
            "is_fraud": "Fraud",
            "has_error": "Error",
        },
    )


def render_quality(data: DashboardData) -> None:
    checks = data.get("quality_latest")
    runs = data.get("run_audit")
    st.markdown(
        ui.section_html("Quality checks for the last run", "Errors block the run."),
        unsafe_allow_html=True,
    )
    if not checks.empty:
        st.markdown(ui.quality_html(checks), unsafe_allow_html=True)
    if not runs.empty:
        st.markdown(ui.section_html("Run history"), unsafe_allow_html=True)
        st.dataframe(
            runs.sort_values("started_at", ascending=False)[
                [
                    "started_at",
                    "status",
                    "source",
                    "duration_seconds",
                    "rows_read",
                    "rows_loaded",
                    "rows_rejected",
                    "rows_duplicated",
                    "labels_loaded",
                    "checks_failed",
                ]
            ],
            hide_index=True,
            use_container_width=True,
            column_config={
                "started_at": st.column_config.DatetimeColumn("Started", format="YYYY-MM-DD HH:mm"),
                "status": "Status",
                "source": "Source",
                "duration_seconds": st.column_config.NumberColumn("Seconds", format="%.1f"),
                "rows_read": st.column_config.NumberColumn("Read", format="%d"),
                "rows_loaded": st.column_config.NumberColumn("Loaded", format="%d"),
                "rows_rejected": st.column_config.NumberColumn("Rejected", format="%d"),
                "rows_duplicated": st.column_config.NumberColumn("Duplicates", format="%d"),
                "labels_loaded": st.column_config.NumberColumn("Labels", format="%d"),
                "checks_failed": st.column_config.NumberColumn("Failed checks", format="%d"),
            },
        )


def main() -> None:
    data = get_data()
    render_header(data)
    if data.is_empty:
        st.markdown(ui.empty_state_html(), unsafe_allow_html=True)
        return
    tabs = st.tabs(["Overview", "Volume", "Risk and fraud", "MCC concentration", "Anomalies", "Data quality"])
    renderers = [render_overview, render_volume, render_risk, render_mcc, render_anomalies, render_quality]
    for tab, renderer in zip(tabs, renderers, strict=True):
        with tab:
            renderer(data)
    st.markdown(
        '<div class="app-footer">The same <code>marts</code> tables are exported to CSV/BigQuery '
        "for the Looker Studio dashboard.</div>",
        unsafe_allow_html=True,
    )


main()
