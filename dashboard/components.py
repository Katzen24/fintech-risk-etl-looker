from __future__ import annotations

import html
import math
from dataclasses import dataclass

import pandas as pd
import plotly.graph_objects as go

CHANNEL_COLORS: dict[str, str] = {"chip": "#257de0", "swipe": "#f47230", "online": "#00b894"}
CHANNEL_LABELS: dict[str, str] = {"chip": "Chip", "swipe": "Swipe", "online": "Online"}
PRIMARY = "#257de0"
GRID = "#eceef1"
TEXT = "#191919"
TEXT_SECONDARY = "#5f6670"


@dataclass(frozen=True)
class Kpi:
    label: str
    value: str
    foot: str = ""
    tone: str = ""


def fmt_int(value: float | int | None) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "–"
    return f"{int(value):,}"


def fmt_money(value: float | None, compact: bool = True) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "–"
    if compact:
        for limit, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
            if abs(value) >= limit:
                return f"${value / limit:,.1f}{suffix}"
    return f"${value:,.2f}"


def fmt_pct(value: float | None, digits: int = 2) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "–"
    return f"{value * 100:.{digits}f}%"


def fmt_check_value(value: float | None) -> str:
    if value is None or pd.isna(value):
        return "–"
    number = float(value)
    if abs(number) >= 1000 or number.is_integer():
        return f"{number:,.0f}"
    return f"{number:.4g}"


def css(path: str) -> str:
    with open(path, encoding="utf-8") as handle:
        return f"<style>{handle.read()}</style>"


def header_html(title: str, subtitle: str, chips: list[tuple[str, str]]) -> str:
    chip_html = "".join(
        f'<span class="chip {html.escape(cls)}"><span class="dot"></span>{html.escape(text)}</span>'
        if cls.startswith("status")
        else f'<span class="chip">{html.escape(text)}</span>'
        for text, cls in chips
    )
    return (
        '<div class="app-header"><div>'
        f"<h1>{html.escape(title)}</h1><p>{html.escape(subtitle)}</p>"
        f'</div><div class="header-meta">{chip_html}</div></div>'
    )


def kpi_grid_html(kpis: list[Kpi]) -> str:
    cards = "".join(
        '<div class="kpi-card">'
        f'<div class="kpi-label">{html.escape(k.label)}</div>'
        f'<div class="kpi-value">{html.escape(k.value)}</div>'
        f'<div class="kpi-foot tone-{html.escape(k.tone)}">{html.escape(k.foot)}</div>'
        "</div>"
        for k in kpis
    )
    return f'<div class="kpi-grid">{cards}</div>'


def section_html(title: str, note: str = "") -> str:
    note_html = f'<p class="section-note">{html.escape(note)}</p>' if note else ""
    return f'<div class="section-title">{html.escape(title)}</div>{note_html}'


def insight_html(text: str) -> str:
    return f'<div class="insight">{text}</div>'


def quality_html(checks: pd.DataFrame) -> str:
    rows = []
    for _, check in checks.sort_values(["passed", "severity", "check_name"]).iterrows():
        if bool(check["passed"]):
            badge = '<span class="badge pass">OK</span>'
        elif check["severity"] == "error":
            badge = '<span class="badge fail">Error</span>'
        else:
            badge = '<span class="badge warn">Warning</span>'
        observed = fmt_check_value(check["observed"])
        threshold = fmt_check_value(check["threshold"])
        rows.append(
            '<div class="check-row">'
            f"<div>{badge}</div>"
            f'<div class="check-name">{html.escape(str(check["check_name"]))}'
            f'<span class="check-detail">{html.escape(str(check["details"] or ""))}</span></div>'
            f'<div class="num">obs. {observed}</div>'
            f'<div class="num">threshold {threshold}</div>'
            "</div>"
        )
    return f'<div class="panel">{"".join(rows)}</div>'


def empty_state_html() -> str:
    return (
        '<div class="empty-state"><h3>No data to show yet</h3>'
        "<p>Run the pipeline with <code>python -m src.pipeline</code> "
        "and reload this page.</p></div>"
    )


def base_layout(fig: go.Figure, title: str, height: int = 360, y_title: str = "", x_title: str = "") -> go.Figure:
    fig.update_layout(
        title={"text": title, "x": 0.01, "font": {"size": 15, "color": TEXT}},
        height=height,
        margin={"l": 10, "r": 16, "t": 52, "b": 10},
        paper_bgcolor="#ffffff",
        plot_bgcolor="#ffffff",
        font={"family": "Inter, Segoe UI, sans-serif", "size": 12, "color": TEXT_SECONDARY},
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.0, "xanchor": "right", "x": 1, "title": None},
        hoverlabel={"bgcolor": "#ffffff", "bordercolor": GRID, "font": {"color": TEXT}},
        bargap=0.25,
    )
    fig.update_xaxes(showgrid=False, linecolor=GRID, title=x_title or None, ticks="")
    fig.update_yaxes(gridcolor=GRID, zeroline=False, title=y_title or None)
    return fig


def channel_lines(frame: pd.DataFrame, x: str, y: str, title: str, y_format: str, y_title: str) -> go.Figure:
    fig = go.Figure()
    for channel in ("chip", "swipe", "online"):
        part = frame[frame["channel"] == channel].sort_values(x)
        if part.empty:
            continue
        fig.add_trace(
            go.Scatter(
                x=part[x],
                y=part[y],
                name=CHANNEL_LABELS[channel],
                mode="lines",
                line={"color": CHANNEL_COLORS[channel], "width": 2},
                hovertemplate=f"%{{x|%b %Y}}<br>{CHANNEL_LABELS[channel]}: %{{y:{y_format}}}<extra></extra>",
            )
        )
    base_layout(fig, title, y_title=y_title)
    fig.update_layout(hovermode="x unified")
    fig.update_yaxes(tickformat=y_format)
    return fig


def single_line(frame: pd.DataFrame, x: str, y: str, title: str, y_format: str, y_title: str) -> go.Figure:
    fig = go.Figure(
        go.Scatter(
            x=frame[x],
            y=frame[y],
            mode="lines",
            line={"color": PRIMARY, "width": 2},
            hovertemplate=f"%{{x|%b %Y}}: %{{y:{y_format}}}<extra></extra>",
        )
    )
    base_layout(fig, title, y_title=y_title)
    fig.update_layout(hovermode="x unified", showlegend=False)
    fig.update_yaxes(tickformat=y_format)
    return fig


def hbar(
    frame: pd.DataFrame,
    label: str,
    value: str,
    title: str,
    value_format: str,
    hover_extra: str = "",
    color: str = PRIMARY,
    height: int | None = None,
) -> go.Figure:
    data = frame.sort_values(value, ascending=True)
    fig = go.Figure(
        go.Bar(
            x=data[value],
            y=data[label].astype(str),
            orientation="h",
            marker={"color": color, "cornerradius": 4},
            texttemplate=f"%{{x:{value_format}}}",
            textposition="outside",
            cliponaxis=False,
            customdata=data[[c for c in data.columns if c not in (label, value)]].to_numpy() if hover_extra else None,
            hovertemplate=f"<b>%{{y}}</b><br>%{{x:{value_format}}}{hover_extra}<extra></extra>",
        )
    )
    base_layout(fig, title, height=height or max(260, 34 * len(data) + 80))
    fig.update_xaxes(tickformat=value_format, showgrid=True, gridcolor=GRID)
    fig.update_yaxes(showgrid=False)
    fig.update_layout(showlegend=False)
    return fig


def grouped_bars(frame: pd.DataFrame, category: str, value: str, title: str, value_format: str) -> go.Figure:
    fig = go.Figure()
    for channel in ("chip", "swipe", "online"):
        part = frame[frame["channel"] == channel]
        if part.empty:
            continue
        fig.add_trace(
            go.Bar(
                x=part[category],
                y=part[value],
                name=CHANNEL_LABELS[channel],
                marker={"color": CHANNEL_COLORS[channel], "cornerradius": 4},
                hovertemplate=f"%{{x}}<br>{CHANNEL_LABELS[channel]}: %{{y:{value_format}}}<extra></extra>",
            )
        )
    base_layout(fig, title)
    fig.update_layout(barmode="group", bargroupgap=0.08)
    fig.update_yaxes(tickformat=value_format)
    return fig
