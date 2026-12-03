"""Page section for what FYC costs: this month so far, the forecast, and the daily trend."""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from html import escape
from typing import Any

from .columns import Segment, StackChart, render_stack
from .model import COST_CATEGORIES, daily_costs, month_costs, tagged_daily, tagged_month

RATE_DAYS = 3
COLORS = tuple(f"--series-{n}" for n in range(1, 9))


def dollars(value: float) -> str:
    """$1,234 above $100, $12.34 below."""
    return f"${value:,.0f}" if abs(value) >= 100 else f"${value:,.2f}"


def daily_rate(recent: list[dict[str, float]]) -> float | None:
    """Average daily cost over recent settled days, per category.

    A category with no cost on the latest day counts as stopped, so a charge that ended (such
    as CDN overage after a move) doesn't carry into the projection.

    Args:
        recent: Each settled day's cost per category, oldest first.

    Returns:
        The daily rate, or None without settled days.
    """
    if not recent:
        return None
    latest = recent[-1]
    keys = {k for day in recent for k in day}
    return sum(
        sum(day.get(k, 0.0) for day in recent) / len(recent) for k in keys if latest.get(k, 0.0) > 0
    )


def _tile(label: str, value: str, note: str) -> str:
    return (
        f'<div class="tile"><div class="tile-label">{escape(label)}</div>'
        f'<div class="tile-value">{escape(value)}</div>'
        f'<div class="tile-note">{escape(note)}</div></div>'
    )


def tag_status(costs: dict[str, Any]) -> tuple[bool, str]:
    """Whether FYC totals include the tagged shared services, and a sentence saying so."""
    services = " and ".join(costs.get("tagged_services") or ["the shared services"])
    tag = costs.get("cost_tag")
    if not tag:
        return False, (
            f"No cost tag is set, so FYC totals leave out FYC's part of {services}. "
            "They show only as whole shared services."
        )
    tagged = costs.get("tagged_daily") or {}
    if "error" in tagged or costs.get("tagged_error"):
        return False, f"Reading the tagged costs failed, so FYC totals leave out {services}."
    total = sum(line[2] for lines in (tagged_daily(costs) or {}).values() for line in lines)
    if not total:
        return False, (
            f"No cost carries the tag {tag[0]}={tag[1]} yet, so FYC totals leave out FYC's part "
            f"of {services}. AWS applies a tag from the day it's activated, about a day late."
        )
    return True, f"FYC totals include {services} costs tagged {tag[0]}={tag[1]}."


def _service_table(costs: dict[str, Any], months: list[str]) -> str:
    names = sorted(
        {name for month in months for name in costs.get("monthly", {}).get(month, {})},
        key=lambda n: -costs["monthly"].get(months[-1], {}).get(n, 0.0),
    )
    fyc = set(costs.get("fyc_services", []))
    head = "".join(f"<th>{datetime.strptime(m, '%Y-%m'):%b %Y}</th>" for m in months)
    rows = []
    for name in names:
        cells = "".join(
            f"<td>{dollars(costs['monthly'].get(m, {}).get(name, 0.0))}</td>" for m in months
        )
        if all(costs["monthly"].get(m, {}).get(name, 0.0) < 0.5 for m in months):
            continue
        tag = "FYC" if name in fyc else "Shared (whole service)"
        rows.append(f"<tr><td>{escape(name)}</td><td class='l'>{tag}</td>{cells}</tr>")
        if name in costs.get("tagged_services", []) and tagged_daily(costs) is not None:
            amounts = [tagged_month(costs, m, name) for m in months]
            share = "".join(f"<td>{'–' if a is None else dollars(a)}</td>" for a in amounts)
            rows.append(
                f"<tr><td>{escape(name)}, FYC's tagged part</td><td class='l'>FYC</td>{share}</tr>"
            )
    fyc_cells = "".join(
        f"<td><strong>{dollars(month_costs(costs, m)[0])}</strong></td>" for m in months
    )
    all_cells = "".join(f"<td>{dollars(month_costs(costs, m)[1])}</td>" for m in months)
    return (
        '<table class="titles"><thead><tr><th>Service</th><th class="l">Whose</th>'
        f"{head}</tr></thead><tbody>{''.join(rows)}"
        f"<tr><th>FYC</th><td></td>{fyc_cells}</tr>"
        f"<tr><th>Whole account</th><td></td>{all_cells}</tr></tbody></table>"
    )


@dataclass(frozen=True)
class Outlook:
    """This month's FYC cost as of the last read: so far, the daily rate, and month-end."""

    read_at: datetime
    month: str
    previous: str
    so_far: float
    last: float
    days: list[tuple[date, dict[str, float]]]
    rate: float | None
    left: int
    projected: float | None


def outlook(costs: dict[str, Any]) -> Outlook:
    """Works out this month's cost outlook from the stored costs.

    Costs settle relative to when they were read, not when the page is built, so the read time
    sets "now". AWS posts a day's cost about a day late, so yesterday and today are partial.

    Args:
        costs: The stored costs.json.

    Returns:
        The outlook. `days` holds this month and last, per category.
    """
    now = datetime.fromisoformat(costs["collected_at"])
    month = now.strftime("%Y-%m")
    previous = (now.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    so_far, _, _ = month_costs(costs, month)
    last, _, _ = month_costs(costs, previous)
    # costs.json keeps every day it has read; the outlook uses this month and last.
    days = [(d, t) for d, t in daily_costs(costs) if d.strftime("%Y-%m") >= previous]
    settled = [t for d, t in days if d < now.date() - timedelta(days=1)]
    rate = daily_rate(settled[-RATE_DAYS:])
    month_days = calendar.monthrange(now.year, now.month)[1]
    this_month = [
        sum(t.values())
        for d, t in days
        if d.strftime("%Y-%m") == month and d < now.date() - timedelta(days=1)
    ]
    left = month_days - len(this_month)
    projected = sum(this_month) + rate * left if rate is not None else None
    return Outlook(now, month, previous, so_far, last, days, rate, left, projected)


def section(costs: dict[str, Any] | None, now: datetime) -> str:
    """The cost section, or a note when no costs are collected yet.

    Args:
        costs: The stored costs.json, or None.
        now: The current time (UTC).

    Returns:
        The section's HTML.
    """
    if not costs:
        return "<h2>Cost</h2><p class='lede'>No cost data yet: run a collect.</p>"
    look = outlook(costs)
    month, previous, now = look.month, look.previous, look.read_at
    months = sorted(costs.get("monthly", {}))[-3:]
    so_far, last, days, rate, left, projected = (
        look.so_far,
        look.last,
        look.days,
        look.rate,
        look.left,
        look.projected,
    )
    included, tag_note = tag_status(costs)
    overage = sum(t.get("cdn_overage", 0.0) for d, t in days if d.strftime("%Y-%m") == month)
    tiles = "".join(
        [
            _tile(
                "FYC so far this month",
                dollars(so_far),
                "with tagged WAF and Route 53"
                if included
                else "Lightsail and CloudFront plans only",
            ),
            _tile(
                "Month-end at this rate",
                dollars(projected) if projected is not None else "–",
                f"settled days plus {left} day(s) at the daily rate",
            ),
            _tile("Last month", dollars(last), f"FYC services, {previous}"),
            _tile(
                "Daily rate",
                dollars(rate) if rate is not None else "–",
                f"last {RATE_DAYS} settled days; charges that stopped are left out",
            ),
            _tile("Lightsail CDN overage", dollars(overage), "this month"),
        ]
    )
    segments = [
        Segment(key, name, COLORS[i % len(COLORS)])
        for i, (key, name) in enumerate(COST_CATEGORIES[:-1])
    ]
    other = sum(t.get("other", 0.0) for _, t in days)
    chart = ""
    if days:
        chart = render_stack(
            StackChart(
                title="FYC cost per day, by what it pays for",
                segments=segments,
                days=days,
                first=days[0][0],
                last=days[-1][0],
                partial=now.date(),
                value_format=dollars,
                tick_format=dollars,
            )
        )
    other_note = f" Other FYC lines, not drawn: {dollars(other)}." if other >= 0.5 else ""
    collected = datetime.fromisoformat(costs["collected_at"])
    return (
        "<h2>Cost</h2>"
        '<p class="lede">From Cost Explorer, read once a day. AWS posts costs about a day late, '
        "and amounts stay estimates until the month closes. The account also holds other "
        "clients' work, so only services listed as FYC count toward FYC totals.</p>"
        f'<section class="card"><div class="tiles">{tiles}</div>'
        f"<h3>FYC cost per day, by what it pays for</h3>{chart}"
        f'<p class="note">Read {collected:%b} {collected.day}, {collected:%H:%M} UTC. '
        f"{escape(tag_note)}{escape(other_note)}</p></section>"
        f'<section class="card"><h3>Cost by service, last three months</h3>'
        f"{_service_table(costs, months)}"
        '<p class="note">"Shared" services also carry other clients\' resources. Monthly '
        "charges such as plan fees post on the day they bill.</p></section>"
    )
