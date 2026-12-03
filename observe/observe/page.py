"""Builds the dashboard page: plan burn-down, who sends the traffic, then edge and origin load."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from html import escape
from pathlib import Path
from typing import Any

from . import charts, cost, traffic, watch
from .charts import Chart, Line, Rule, compact, percent
from .config import Config
from .model import (
    BurnDown,
    burn_down,
    hourly_series,
    last_day,
    load_costs,
    load_days,
    load_marks,
    month_bounds,
    observed_until,
)

SERIES = ("--series-1", "--series-2", "--series-3")
LOAD_DAYS = 14
STALE_AFTER = timedelta(hours=3)
ASSETS = Path(__file__).with_name("assets")


def _day_label(moment: datetime) -> str:
    return f"{moment:%b} {moment.day}"


def _hour_label(moment: datetime) -> str:
    return f"{moment:%b} {moment.day}, {moment:%H}:00 UTC"


def _burn_label(moment: datetime) -> str:
    if moment.hour == 0 and moment.minute == 0:
        return f"End of {_day_label(moment - timedelta(seconds=1))}"
    return f"{_day_label(moment)}, {moment:%H:%M} UTC"


def _when(moment: datetime) -> str:
    return f"{moment:%b} {moment.day}"


def _tile(label: str, value: str, note: str = "") -> str:
    note_html = f'<div class="tile-note">{escape(note)}</div>' if note else ""
    return (
        f'<div class="tile"><div class="tile-label">{escape(label)}</div>'
        f'<div class="tile-value">{escape(value)}</div>{note_html}</div>'
    )


def _crossing_note(burn: BurnDown) -> str:
    notes = []
    for mark, found in burn.crossings.items():
        name = f"{mark:.0%}"
        if found is None:
            notes.append(f"{name}: not this month")
        elif found[1]:
            notes.append(f"{name}: passed {_when(found[0])}")
        else:
            notes.append(f"{name}: about {_when(found[0])}")
    return " · ".join(notes)


def _ticks(span: timedelta) -> timedelta:
    return timedelta(days=1) if span <= timedelta(days=10) else timedelta(days=5)


def _burn_section(label: str, color: str, burn: BurnDown, chart_id: str, now: datetime) -> str:
    start, end = month_bounds(last_day(now))
    if burn.actual:
        first = burn.actual[0][0]
        start = max(start, first.replace(hour=0, minute=0, second=0, microsecond=0))
    allowance_note = "estimated: plan began this month" if burn.estimated else "this month"
    tiles = "".join(
        [
            _tile("Counted so far", compact(burn.used), f"{burn.share_used:.0%} of the allowance"),
            _tile("Allowance", compact(burn.allowance), allowance_note),
            _tile(
                "Month-end forecast",
                compact(burn.forecast),
                f"{burn.share_forecast:.0%} of the allowance",
            ),
            _tile("Daily average", compact(burn.daily_average), "last 7 whole days"),
        ]
    )
    chart = Chart(
        chart_id=chart_id,
        title=f"{label}: counted requests this month against the plan allowance",
        lines=[
            Line("Counted", color, burn.actual),
            Line("Forecast", color, burn.projected, dashed=True, in_hover=False),
        ],
        x_start=start,
        x_end=end,
        y_format=compact,
        x_label=_day_label,
        hover_label=_burn_label,
        rules=[
            Rule(burn.allowance, f"100% {compact(burn.allowance)}", strong=True),
            Rule(burn.allowance * 0.8, "80%"),
            Rule(burn.allowance * 0.5, "50%"),
        ],
        height=220,
        tick_every=_ticks(end - start),
    )
    return (
        f'<section class="card"><h3>{escape(label)}</h3>'
        f'<div class="tiles">{tiles}</div>'
        f"{charts.render(chart)}"
        f'<p class="note">{escape(_crossing_note(burn))}</p></section>'
    )


def _load_charts(
    cfg: Config,
    days: dict[date, dict[str, Any]],
    now: datetime,
    marks: list[tuple[datetime, str]],
) -> str:
    end = now.replace(minute=0, second=0, microsecond=0)
    start = end - timedelta(days=LOAD_DAYS)
    first_stored = min(days, default=start.date())
    start = max(start, datetime.combine(first_stored, datetime.min.time(), tzinfo=UTC))

    def series(path: tuple[str, ...]) -> list[tuple[datetime, float | None]]:
        return hourly_series(days, path, start, end)

    def site_lines(metric: str) -> list[Line]:
        return [
            Line(site.label, SERIES[i % 3], series(("sites", site.key, metric)))
            for i, site in enumerate(cfg.sites)
        ]

    def db_lines(metric: str) -> list[Line]:
        return [
            Line(db.label, SERIES[i % 3], series(("databases", db.name, metric)))
            for i, db in enumerate(cfg.databases)
        ]

    specs = [
        ("edge", "Requests at the edge, per hour", site_lines("requests"), compact, None),
        (
            "origin",
            "Requests sent to the origin, per hour",
            site_lines("origin_fetches"),
            compact,
            None,
        ),
        (
            "cpu",
            f"{cfg.instance_label} CPU, hourly peak",
            [Line("CPU", "--series-1", series(("instance", "cpu_max")))],
            percent,
            100.0,
        ),
        (
            "burst",
            f"{cfg.instance_label} burst capacity, hourly low",
            [Line("Burst capacity", "--series-1", series(("instance", "burst_min")))],
            percent,
            100.0,
        ),
        ("dbcpu", "Database CPU, hourly peak", db_lines("cpu_max"), percent, 100.0),
        ("dbconn", "Database connections, hourly peak", db_lines("connections_max"), compact, None),
    ]  # fmt: skip
    cards = []
    for chart_id, title, lines, fmt, top in specs:
        chart = Chart(
            chart_id=chart_id,
            title=title,
            lines=lines,
            x_start=start,
            x_end=end,
            y_format=fmt,
            x_label=_day_label,
            hover_label=_hour_label,
            y_max=top,
            height=170,
            group="load",
            marks=marks,
            tick_every=_ticks(end - start),
        )
        cards.append(
            f'<section class="card"><h3>{escape(title)}</h3>{charts.render(chart)}</section>'
        )
    return "".join(cards)


def _table(cfg: Config, burns: dict[str, BurnDown]) -> str:
    head = "".join(f"<th>{escape(site.label)}</th>" for site in cfg.sites)
    all_days = sorted({d for burn in burns.values() for d, _, _ in burn.daily})
    rows = []
    for day in all_days:
        cells = []
        for site in cfg.sites:
            match = [(c, done) for d, c, done in burns[site.key].daily if d == day]
            if match:
                counted, done = match[0]
                cells.append(f"<td>{counted:,.0f}{'' if done else ' (so far)'}</td>")
            else:
                cells.append("<td>–</td>")
        rows.append(f"<tr><th>{day:%b} {day.day}</th>{''.join(cells)}</tr>")
    return (
        '<details class="card"><summary>Counted requests per day (table)</summary>'
        f"<table><thead><tr><th>Day (UTC)</th>{head}</tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table></details>"
    )


def build(cfg: Config, now: datetime, until: date | None = None, before: str = "") -> str:
    """Builds the whole page.

    Args:
        cfg: The config.
        now: The current time (UTC).
        until: The last day to show; later stored days are left out. A weekly report passes
            its Sunday, so its page shows the week as it ended.
        before: HTML to place above the page's own sections (a weekly report's summary).

    Returns:
        The page's HTML.
    """
    days = load_days(cfg.data_dir)
    if until is not None:
        days = {day: record for day, record in days.items() if day <= until}
    marks = load_marks(cfg.data_dir)
    plans = {p["distribution_id"]: p for p in json.loads((cfg.data_dir / "plans.json").read_text())}
    # Every number runs up to what the files cover, not to the build time, so rebuilding the
    # same files later shows the same page.
    observed = observed_until(days) or now
    # A weekly report stops at its Sunday on purpose, so only the daily page can be stale.
    stale = until is None and now - observed > STALE_AFTER
    burns: dict[str, BurnDown] = {}
    sections = []
    for i, site in enumerate(cfg.sites):
        plan = plans.get(site.distribution_id)
        if plan is None:
            sections.append(
                f'<section class="card"><h3>{escape(site.label)}</h3>'
                "<p>No plan found.</p></section>"
            )
            continue
        created = datetime.fromisoformat(plan["created_at"]).astimezone(UTC)
        burn = burn_down(days, site.key, plan["tier"], created, observed)
        burns[site.key] = burn
        sections.append(
            _burn_section(
                f"{site.label} · {plan['tier'].title()} plan",
                SERIES[i % 3],
                burn,
                f"burn-{site.key}",
                observed,
            )
        )
    banner = ""
    if stale:
        hours = (now - observed) / timedelta(hours=1)
        banner = (
            f'<p class="stale">These numbers run up to {observed:%b} {observed.day}, '
            f"{observed:%H:%M} UTC, {hours:.0f} hours before this page was built. "
            "Run a collect for newer data.</p>"
        )
    style = (ASSETS / "page.css").read_text()
    script = (ASSETS / "hover.js").read_text()
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>FYC traffic</title>
<style>{style}</style>
</head>
<body>
<main class="viz-root">
<header>
<h1>FYC traffic</h1>
<p class="sub">Built {now:%b} {now.day}, {now:%H:%M} UTC from data that runs up to
{observed:%b} {observed.day}, {observed:%H:%M} UTC. All times UTC.</p>
{banner}
</header>
{before}
<h2>CloudFront plan this month</h2>
<p class="lede">Counted requests are the ones the WAF lets through; blocked requests don't count
against the plan. The dashed line assumes the last 7 whole days' average holds.</p>
<div class="grid">{"".join(sections)}</div>
{_table(cfg, burns) if burns else ""}
{traffic.sections(cfg, days, observed, marks)}
{watch.sections(cfg, days, observed)}
{cost.section(load_costs(cfg.data_dir), observed)}
<h2>Edge and origin, last {LOAD_DAYS} days</h2>
<p class="lede">Requests at the edge come from CloudWatch, requests sent to the origin from the
CloudFront access logs, and instance and database load from Lightsail's metrics. One time axis
for every chart: hover any chart to read the same hour in all of them.</p>
<div class="grid">{_load_charts(cfg, days, observed, marks)}</div>
<div id="tooltip" class="tooltip" hidden></div>
</main>
<script>{script}</script>
</body>
</html>
"""
