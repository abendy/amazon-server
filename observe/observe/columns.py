"""Stacked daily columns: one column per day, one segment per class, with hover data."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from html import escape

from .charts import BOTTOM, LEFT, RIGHT, TOP, WIDTH, compact, marks_svg, nice_max
from .collect import day_start

BAR_MAX = 24
GAP = 2
RADIUS = 4


@dataclass(frozen=True)
class Segment:
    """One stacked class: its key in the data, its name and its color token."""

    key: str
    name: str
    color: str


@dataclass
class StackChart:
    """A stacked column chart's inputs: per day, a count per segment key."""

    title: str
    segments: list[Segment]
    days: Sequence[tuple[date, dict[str, float]]]
    first: date
    last: date
    height: int = 200
    marks: list[tuple[datetime, str]] = field(default_factory=list)
    partial: date | None = None
    value_format: Callable[[float], str] = "{:,.0f}".format
    tick_format: Callable[[float], str] = compact


def _top_rounded(x: float, y: float, w: float, h: float) -> str:
    r = min(RADIUS, h, w / 2)
    return (
        f"M{x:.1f},{y + h:.1f}V{y + r:.1f}Q{x:.1f},{y:.1f} {x + r:.1f},{y:.1f}"
        f"H{x + w - r:.1f}Q{x + w:.1f},{y:.1f} {x + w:.1f},{y + r:.1f}V{y + h:.1f}Z"
    )


def render_stack(chart: StackChart) -> str:
    """Draws stacked daily columns, bottom segment first, with legend and hover data.

    Args:
        chart: The chart's inputs.

    Returns:
        HTML for the chart card's body.
    """
    count = (chart.last - chart.first).days + 1
    plot_w = WIDTH - LEFT - RIGHT
    band = plot_w / count
    bar = min(BAR_MAX, band * 0.6)
    totals = [sum(mix.get(s.key, 0) for s in chart.segments) for _, mix in chart.days]
    top = nice_max(max(totals, default=1))
    bottom = chart.height - BOTTOM
    plot_h = bottom - TOP

    def sy(value: float) -> float:
        return TOP + plot_h * (1 - value / top)

    x_start = day_start(chart.first)
    x_end = day_start(chart.last) + timedelta(days=1)

    def sx(moment: datetime) -> float:
        return LEFT + plot_w * (moment - x_start) / (x_end - x_start)

    out = [
        f'<svg class="chart" viewBox="0 0 {WIDTH} {chart.height}" role="img" '
        f'aria-label="{escape(chart.title)}">'
    ]
    for i in range(5):
        value = top * i / 4
        y = sy(value)
        cls = "base" if i == 0 else "gridline"
        out.append(
            f'<line class="{cls}" x1="{LEFT}" x2="{WIDTH - RIGHT}" y1="{y:.1f}" y2="{y:.1f}"/>'
        )
        out.append(
            f'<text class="tick" x="{LEFT - 8}" y="{y + 4:.1f}" text-anchor="end">'
            f"{escape(chart.tick_format(value))}</text>"
        )
    out.append(marks_svg(chart.marks, x_start, x_end, sx, chart.height))
    label_every = max(1, round(count / 10))
    rows = []
    for day, mix in chart.days:
        index = (day - chart.first).days
        if not 0 <= index < count:
            continue
        center = LEFT + band * (index + 0.5)
        x = center - bar / 2
        drawn = [(s, mix.get(s.key, 0)) for s in chart.segments if mix.get(s.key, 0) > 0]
        running = 0.0
        for position, (segment, value) in enumerate(drawn):
            y_low, y_high = sy(running), sy(running + value)
            height = y_low - y_high - (GAP if position < len(drawn) - 1 else 0)
            running += value
            if height <= 0:
                continue
            style = f'style="fill:var({segment.color})"'
            if position == len(drawn) - 1:
                out.append(f'<path d="{_top_rounded(x, y_high, bar, height)}" {style}/>')
            else:
                out.append(
                    f'<rect x="{x:.1f}" y="{y_high + GAP:.1f}" width="{bar:.1f}" '
                    f'height="{height:.1f}" {style}/>'
                )
        label = f"{day:%b} {day.day}" + (" (so far)" if day == chart.partial else "")
        fmt = chart.value_format
        values = [[s.name, s.color, fmt(mix.get(s.key, 0))] for s in reversed(chart.segments)]
        values.append(["Total", "", fmt(sum(mix.get(s.key, 0) for s in chart.segments))])
        rows.append([round(center, 1), label, values])
    for index in range(0, count, label_every):
        day = chart.first + timedelta(days=index)
        center = LEFT + band * (index + 0.5)
        out.append(
            f'<text class="tick" x="{center:.1f}" y="{bottom + 18}" text-anchor="middle">'
            f"{day:%b} {day.day}</text>"
        )
    out.append(
        f'<line class="crosshair" x1="0" x2="0" y1="{TOP}" y2="{bottom}" visibility="hidden"/>'
    )
    out.append("</svg>")
    legend = "".join(
        f'<span class="legend-item"><span class="swatch" style="--key:var({s.color})"></span>'
        f"{escape(s.name)}</span>"
        for s in chart.segments
    )
    body = json.dumps({"width": WIDTH, "group": None, "rows": rows}).replace("</", "<\\/")
    return (
        f'<div class="legend">{legend}</div>{"".join(out)}'
        f'<script type="application/json" class="hover-data">{body}</script>'
    )
