"""Inline SVG line charts with hover data, drawn on the server so the page needs no library."""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from html import escape

WIDTH = 960
LEFT, RIGHT, TOP, BOTTOM = 56, 112, 12, 28
LABEL_GAP = 13


@dataclass(frozen=True)
class Line:
    """One series: its name, color token, and (time, value) points. None breaks the line."""

    name: str
    color: str
    points: Sequence[tuple[datetime, float | None]]
    dashed: bool = False
    in_hover: bool = True


@dataclass(frozen=True)
class Rule:
    """A labeled horizontal reference line, such as an allowance."""

    value: float
    label: str
    strong: bool = False


@dataclass
class Chart:
    """A line chart's inputs."""

    chart_id: str
    title: str
    lines: list[Line]
    x_start: datetime
    x_end: datetime
    y_format: Callable[[float], str]
    x_label: Callable[[datetime], str]
    rules: list[Rule] = field(default_factory=list)
    y_max: float | None = None
    height: int = 200
    group: str | None = None
    tick_every: timedelta = timedelta(days=1)
    hover_label: Callable[[datetime], str] | None = None
    marks: list[tuple[datetime, str]] = field(default_factory=list)


def compact(value: float) -> str:
    """1,234 -> 1.2K; 1,234,567 -> 1.2M. Under 10,000 stays in full."""
    if abs(value) >= 1_000_000:
        return f"{value / 1_000_000:.3g}M"
    if abs(value) >= 10_000:
        return f"{value / 1_000:.3g}K"
    return f"{value:,.0f}"


def percent(value: float) -> str:
    """12.3 -> 12%."""
    return f"{value:.0f}%"


def nice_max(value: float) -> float:
    """Rounds a top value up to 1, 2, 2.5 or 5 times a power of ten."""
    if value <= 0:
        return 1.0
    power = 10 ** math.floor(math.log10(value))
    for step in (1, 2, 2.5, 5, 10):
        if value <= step * power:
            return step * power
    return 10 * power


def _scale(chart: Chart) -> tuple[Callable[[datetime], float], Callable[[float], float], float]:
    top = chart.y_max
    if top is None:
        values = [v for line in chart.lines for _, v in line.points if v is not None]
        values += [rule.value for rule in chart.rules]
        top = nice_max(max(values, default=1.0))
    span = (chart.x_end - chart.x_start).total_seconds() or 1.0
    plot_w = WIDTH - LEFT - RIGHT
    plot_h = chart.height - TOP - BOTTOM

    def sx(moment: datetime) -> float:
        return LEFT + plot_w * (moment - chart.x_start).total_seconds() / span

    def sy(value: float) -> float:
        return TOP + plot_h * (1 - value / top)

    return sx, sy, top


def _path(line: Line, sx: Callable[[datetime], float], sy: Callable[[float], float]) -> str:
    parts, pen_down = [], False
    for moment, value in line.points:
        if value is None:
            pen_down = False
            continue
        parts.append(f"{'L' if pen_down else 'M'}{sx(moment):.1f},{sy(value):.1f}")
        pen_down = True
    return "".join(parts)


def _last(line: Line) -> tuple[datetime, float] | None:
    for moment, value in reversed(line.points):
        if value is not None:
            return moment, value
    return None


def render(chart: Chart) -> str:
    """Draws one chart as an SVG string, with its legend and hover data.

    Args:
        chart: The chart's inputs.

    Returns:
        HTML for the chart card's body.
    """
    sx, sy, top = _scale(chart)
    bottom = chart.height - BOTTOM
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
            f"{escape(chart.y_format(value))}</text>"
        )
    tick = chart.x_start
    while tick <= chart.x_end:
        x = sx(tick)
        out.append(
            f'<line class="xtick" x1="{x:.1f}" x2="{x:.1f}" y1="{bottom}" y2="{bottom + 4}"/>'
        )
        out.append(
            f'<text class="tick" x="{x:.1f}" y="{bottom + 18}" text-anchor="middle">'
            f"{escape(chart.x_label(tick))}</text>"
        )
        tick += chart.tick_every
    for rule in chart.rules:
        y = sy(rule.value)
        cls = "rule strong" if rule.strong else "rule"
        out.append(
            f'<line class="{cls}" x1="{LEFT}" x2="{WIDTH - RIGHT}" y1="{y:.1f}" y2="{y:.1f}"/>'
        )
        out.append(
            f'<text class="rule-label" x="{WIDTH - RIGHT + 6}" y="{y + 4:.1f}">'
            f"{escape(rule.label)}</text>"
        )
    out.append(marks_svg(chart.marks, chart.x_start, chart.x_end, sx, chart.height))
    used_label_y: list[float] = [sy(rule.value) for rule in chart.rules]
    for line in chart.lines:
        dash = ' stroke-dasharray="6 5"' if line.dashed else ""
        out.append(
            f'<path class="series" d="{_path(line, sx, sy)}" '
            f'style="stroke:var({line.color})"{dash}/>'
        )
        end = _last(line)
        if end is None or line.dashed:
            continue
        x, y = sx(end[0]), sy(end[1])
        out.append(
            f'<circle class="dot" cx="{x:.1f}" cy="{y:.1f}" r="4" style="fill:var({line.color})"/>'
        )
        if len(chart.lines) <= 4 and all(abs(y - other) >= LABEL_GAP for other in used_label_y):
            used_label_y.append(y)
            name = line.name if len(chart.lines) > 1 else ""
            label = f"{name} {chart.y_format(end[1])}".strip()
            out.append(
                f'<text class="end-label" x="{WIDTH - RIGHT + 6}" y="{y + 4:.1f}">'
                f"{escape(label)}</text>"
            )
    out.append(
        f'<line class="crosshair" x1="0" x2="0" y1="{TOP}" y2="{bottom}" visibility="hidden"/>'
    )
    out.append("</svg>")
    return _legend(chart) + "".join(out) + _hover_data(chart, sx)


def marks_svg(
    marks: Sequence[tuple[datetime, str]],
    x_start: datetime,
    x_end: datetime,
    sx: Callable[[datetime], float],
    height: int,
) -> str:
    """Vertical hairlines for changes (deploys, fixes), labeled at the top."""
    out = []
    for moment, label in marks:
        if not x_start <= moment <= x_end:
            continue
        x = sx(moment)
        out.append(
            f'<line class="mark" x1="{x:.1f}" x2="{x:.1f}" y1="{TOP}" y2="{height - BOTTOM}"/>'
            f'<text class="mark-label" x="{x + 4:.1f}" y="{TOP + 10}">{escape(label)}</text>'
        )
    return "".join(out)


def _legend(chart: Chart) -> str:
    named = [line for line in chart.lines if line.in_hover]
    if len(named) < 2 and not any(line.dashed for line in chart.lines):
        return ""
    items = []
    for line in chart.lines:
        cls = "key dashed" if line.dashed else "key"
        items.append(
            f'<span class="legend-item"><span class="{cls}" style="--key:var({line.color})">'
            f"</span>{escape(line.name)}</span>"
        )
    return f'<div class="legend">{"".join(items)}</div>'


def _hover_data(chart: Chart, sx: Callable[[datetime], float]) -> str:
    lines = [line for line in chart.lines if line.in_hover]
    moments = sorted({moment for line in lines for moment, _ in line.points})
    lookup = [dict(line.points) for line in lines]
    rows = []
    for moment in moments:
        values = []
        for line, points in zip(lines, lookup, strict=True):
            value = points.get(moment)
            values.append([line.name, line.color, None if value is None else chart.y_format(value)])
        label = (chart.hover_label or chart.x_label)(moment)
        rows.append([round(sx(moment), 1), label, values])
    payload = {"width": WIDTH, "group": chart.group, "rows": rows}
    # JSON inside <script> is raw text: only "</" could end the element early.
    body = json.dumps(payload).replace("</", "<\\/")
    return f'<script type="application/json" class="hover-data">{body}</script>'
