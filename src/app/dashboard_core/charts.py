"""Plotly figures."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

import plotly.graph_objects as go
import polars as pl
from plotly.subplots import make_subplots


def load_chart(series: pl.DataFrame) -> go.Figure:
    """Daily TRIMP as bars, with the acute (7-day) and chronic (28-day) load as lines."""
    dates = series["date"].to_list()
    figure = go.Figure()
    figure.add_bar(x=dates, y=series["daily_trimp"].to_list(), name="Daily TRIMP", opacity=0.35)
    figure.add_scatter(x=dates, y=series["acute"].to_list(), name="Acute (7 d)", mode="lines")
    figure.add_scatter(x=dates, y=series["chronic"].to_list(), name="Chronic (28 d)", mode="lines")
    figure.update_layout(
        height=360,
        margin={"l": 0, "r": 0, "t": 10, "b": 0},
        legend={"orientation": "h", "y": 1.1},
        yaxis_title="TRIMP",
        hovermode="x unified",
    )
    return figure


# ── Activity detail ──────────────────────────────────────────────────────────


def stream_figure(
    x_minutes: Sequence[float], panels: Sequence[dict[str, Any]]
) -> go.Figure:
    """Stacked charts sharing one time axis. A panel is {name, y, color, pace?}.

    A pace panel shows minutes per km with faster at the top, and labels like 5:30.
    """
    figure = make_subplots(
        rows=len(panels), cols=1, shared_xaxes=True, vertical_spacing=0.04,
        subplot_titles=[panel["name"] for panel in panels],
    )
    for row, panel in enumerate(panels, start=1):
        # A panel can carry several lines: {"traces": [{"name", "y", "color"}, ...]}.
        traces = panel.get("traces") or [{"name": panel["name"], "y": panel["y"],
                                          "color": panel.get("color")}]
        for trace in traces:
            figure.add_scatter(
                x=list(x_minutes), y=list(trace["y"]), mode="lines", name=trace["name"],
                showlegend=len(traces) > 1,
                line={"color": trace.get("color"), "width": 1.5}, connectgaps=False,
                row=row, col=1,
            )
        if panel.get("pace"):
            values = [v for v in panel["y"] if v is not None]
            if values:
                low, high = math.floor(min(values)), math.ceil(max(values))
                ticks = list(range(low, high + 1))
                figure.update_yaxes(
                    autorange="reversed", tickvals=ticks,
                    ticktext=[f"{t}:00" for t in ticks], row=row, col=1,
                )
    figure.update_xaxes(title_text="Minutes since start", row=len(panels), col=1)
    figure.update_layout(
        height=180 * len(panels) + 60, margin={"l": 0, "r": 0, "t": 30, "b": 0}, hovermode="x unified"
    )
    return figure


def zones_figure(rows: Sequence[dict[str, Any]]) -> go.Figure:
    figure = go.Figure(
        go.Bar(
            x=[row["seconds"] / 60 for row in rows], y=[row["zone"] for row in rows],
            orientation="h",
            text=[f"{row['share']:.0%}" for row in rows], textposition="auto",
        )
    )
    figure.update_layout(
        height=260, margin={"l": 0, "r": 0, "t": 10, "b": 0}, xaxis_title="Minutes",
        yaxis={"autorange": "reversed"},
    )
    return figure


def splits_figure(labels: Sequence[str], speeds_kmh: Sequence[float | None],
                  texts: Sequence[str]) -> go.Figure:
    figure = go.Figure(go.Bar(x=list(labels), y=list(speeds_kmh), text=list(texts),
                              textposition="auto"))
    figure.update_layout(height=300, margin={"l": 0, "r": 0, "t": 10, "b": 0},
                         xaxis_title="Kilometre", yaxis_title="Speed (km/h)")
    return figure


def route_figure(lats: Sequence[float], lons: Sequence[float], street_map: bool) -> go.Figure:
    """The route as a line. With `street_map`, over OpenStreetMap tiles (the tiles are fetched
    by the browser from a third party, so it is off by default)."""
    middle_lat = (min(lats) + max(lats)) / 2
    middle_lon = (min(lons) + max(lons)) / 2
    line = {"color": "#d62728", "width": 3}
    if not street_map:
        figure = go.Figure(go.Scatter(x=list(lons), y=list(lats), mode="lines", line=line))
        figure.update_layout(
            height=450, margin={"l": 0, "r": 0, "t": 10, "b": 0}, showlegend=False,
            xaxis={"visible": False},
            # One degree of longitude is shorter than one of latitude away from the equator.
            yaxis={"visible": False, "scaleanchor": "x",
                   "scaleratio": 1 / max(math.cos(math.radians(middle_lat)), 0.01)},
        )
        return figure
    span = max(max(lons) - min(lons), (max(lats) - min(lats)) * 1.6, 1e-4)
    zoom = min(max(math.log2(490 / span) - 0.3, 1), 16)
    scatter = getattr(go, "Scattermap", None)
    if scatter is not None:
        figure = go.Figure(scatter(lat=list(lats), lon=list(lons), mode="lines", line=line))
        figure.update_layout(map={"style": "open-street-map", "zoom": zoom,
                                  "center": {"lat": middle_lat, "lon": middle_lon}})
    else:
        figure = go.Figure(go.Scattermapbox(lat=list(lats), lon=list(lons), mode="lines", line=line))
        figure.update_layout(mapbox={"style": "open-street-map", "zoom": zoom,
                                     "center": {"lat": middle_lat, "lon": middle_lon}})
    figure.update_layout(height=450, margin={"l": 0, "r": 0, "t": 10, "b": 0}, showlegend=False)
    return figure


# ── Trends ───────────────────────────────────────────────────────────────────


def _finish(figure: go.Figure, y_title: str, height: int) -> go.Figure:
    figure.update_layout(
        height=height, margin={"l": 0, "r": 0, "t": 10, "b": 0}, yaxis_title=y_title,
        legend={"orientation": "h", "y": 1.12}, hovermode="x unified",
    )
    return figure


def pace_axis(figure: go.Figure, values: Sequence[float | None]) -> None:
    """Minutes per km with faster at the top and labels like 5:00."""
    present = [v for v in values if v is not None]
    if not present:
        return
    ticks = list(range(math.floor(min(present)), math.ceil(max(present)) + 1))
    figure.update_yaxes(autorange="reversed", tickvals=ticks, ticktext=[f"{t}:00" for t in ticks])


def bar_chart(frame: pl.DataFrame, x: str, y: str, series: str | None = None,
              labels: dict[str, str] | None = None, y_title: str = "", barmode: str = "stack",
              percent: bool = False, order: Sequence[str] | None = None,
              height: int = 340) -> go.Figure:
    """Bars of `y` against `x`, one trace per value of `series` (stacked by default)."""
    figure = go.Figure()
    if series is None:
        figure.add_bar(x=frame[x].to_list(), y=frame[y].to_list(), showlegend=False)
    else:
        present = set(frame[series].to_list())
        names = [n for n in (order or []) if n in present] + sorted(present - set(order or []))
        for name in names:
            part = frame.filter(pl.col(series) == name)
            figure.add_bar(x=part[x].to_list(), y=part[y].to_list(),
                           name=(labels or {}).get(name, name))
    figure.update_layout(barmode=barmode)
    if percent:
        figure.update_yaxes(tickformat=".0%")
    return _finish(figure, y_title, height)


def line_chart(x: Sequence[Any], traces: Sequence[dict[str, Any]], y_title: str = "",
               pace: bool = False, band: tuple[float, float] | None = None,
               height: int = 340) -> go.Figure:
    """One line per trace: {name, y, x?, mode?, dash?, color?}. `band` shades a reference range."""
    figure = go.Figure()
    for trace in traces:
        figure.add_scatter(
            x=list(trace.get("x", x)), y=list(trace["y"]), name=trace["name"],
            mode=trace.get("mode", "lines"), connectgaps=trace.get("connectgaps", False),
            line={"dash": trace.get("dash"), "color": trace.get("color")},
        )
    if band is not None:
        figure.add_hrect(y0=band[0], y1=band[1], fillcolor="green", opacity=0.08, line_width=0)
    if pace:
        pace_axis(figure, [v for t in traces for v in t["y"]])
    return _finish(figure, y_title, height)
