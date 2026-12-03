"""Page sections for who sends the traffic and which title pages draw it."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from html import escape
from typing import Any

from . import charts
from .charts import Chart, Line
from .collect import day_start
from .columns import Segment, StackChart, render_stack
from .config import Config
from .model import (
    TitleViews,
    daily_mix,
    last_day,
    requests_per_view,
    top_titles,
    unattributed_share,
)
from .watch import size

Marks = list[tuple[datetime, str]]

# Bottom to top. The order follows the palette's fixed slots, which are validated for
# neighbors in a stack.
SEGMENTS = [
    Segment("meta", "Meta in-app browsers", "--series-1"),
    Segment("browsers", "Other browsers", "--series-2"),
    Segment("search", "Search engines", "--series-3"),
    Segment("bots", "Other bots", "--series-4"),
    Segment("scanners", "Scanners not blocked", "--series-5"),
    Segment("blocked", "Refused with 403 (mostly the WAF)", "--series-6"),
]
SERIES = ("--series-1", "--series-2", "--series-3")
TITLE_DAYS = 7


def _day_label(moment: datetime) -> str:
    return f"{moment:%b} {moment.day}"


def _one_decimal(value: float) -> str:
    return f"{value:.1f}"


def _partial(now: datetime) -> date | None:
    """The last covered day when the data stops partway through it."""
    last = last_day(now)
    return last if now < day_start(last) + timedelta(days=1) else None


def _mix_card(
    label: str, mix: list[tuple[date, dict[str, int]]], now: datetime, marks: Marks
) -> str:
    title = f"{label}: requests per day, by who sent them"
    if not mix:
        return f'<section class="card"><h3>{escape(title)}</h3><p>No data yet.</p></section>'
    partial = _partial(now)
    chart = StackChart(
        title=title,
        segments=SEGMENTS,
        days=mix,
        first=mix[0][0],
        last=last_day(now),
        marks=marks,
        partial=partial,
    )
    day, latest = mix[-1]
    total = sum(latest.values()) or 1
    share = latest.get("meta", 0) / total
    when = f"{day:%b} {day.day}" + (f" up to {now:%H:%M} UTC" if day == partial else "")
    note = f"{when}: {share:.0%} from Meta in-app browsers."
    return (
        f'<section class="card"><h3>{escape(title)}</h3>{render_stack(chart)}'
        f'<p class="note">{escape(note)}</p></section>'
    )


def _per_view_card(
    cfg: Config, days: dict[date, dict[str, Any]], now: datetime, marks: Marks
) -> str:
    lines = [
        Line(site.label, SERIES[i % 3], requests_per_view(days, site.key))
        for i, site in enumerate(cfg.sites)
    ]
    points = [m for line in lines for m, v in line.points if v is not None]
    if not points:
        return ""
    title = "Counted requests per page view, per day"
    chart = Chart(
        chart_id="per-view",
        title=title,
        lines=lines,
        x_start=min(points),
        x_end=day_start(last_day(now)),
        y_format=_one_decimal,
        x_label=_day_label,
        marks=marks,
        height=180,
    )
    return (
        f'<section class="card"><h3>{escape(title)}</h3>{charts.render(chart)}'
        '<p class="note">Every request a visit makes, pages and files alike, divided by the '
        "pages served. Fixes such as lazy-loading images should push it down.</p></section>"
    )


def _day_bars(entry: TitleViews, color: str) -> str:
    """Seven small columns of daily views, each with its own tooltip."""
    most = max(entry.per_day) or 1
    width, height, gap = 10, 22, 3
    bars = []
    for index, (day, views) in enumerate(zip(entry.days, entry.per_day, strict=True)):
        h = max(1.0, height * views / most) if views else 0
        x = index * (width + gap)
        bars.append(
            f'<rect x="{x}" y="{height - h:.1f}" width="{width}" height="{h:.1f}" rx="2" '
            f'style="fill:var({color})"><title>{day:%b} {day.day}: {views:,} views</title></rect>'
        )
    total_w = len(entry.per_day) * (width + gap) - gap
    return (
        f'<svg class="spark" viewBox="0 0 {total_w} {height}" width="{total_w}" '
        f'height="{height}" role="img" aria-label="Daily views">{"".join(bars)}</svg>'
    )


def _gaps_note(gaps: tuple[str, ...]) -> str:
    if not gaps:
        return ""
    return " Totals may be low; these days are missing or incomplete: " + "; ".join(gaps) + "."


def _assets_table(entry: TitleViews) -> str:
    if not entry.assets:
        return (
            f"<p class='note'>{escape('No files tied to this page.' + _gaps_note(entry.gaps))}</p>"
        )
    shown = len(entry.assets)
    note = (
        f"The {shown} biggest of {entry.files:,} files, by bytes sent."
        if entry.files > shown
        else f"All {entry.files:,} files."
    )
    note += _gaps_note(entry.gaps)
    rows = "".join(
        f'<tr><td class="l">{escape(a["kind"])}</td><td class="path">{escape(a["path"])}</td>'
        f"<td>{a['n']:,}</td><td>{size(a['bytes'])}</td>"
        f"<td>{size(a['bytes'] / a['n'] if a['n'] else 0)}</td></tr>"
        for a in entry.assets
    )
    return (
        '<table class="titles"><thead><tr><th class="l">Kind</th><th>File</th><th>Requests</th>'
        f"<th>Sent</th><th>Per request</th></tr></thead><tbody>{rows}</tbody></table>"
        f"<p class='note'>{escape(note)}</p>"
    )


def _titles_card(
    label: str, color: str, days: dict[date, dict[str, Any]], key: str, now: datetime
) -> str:
    titles = top_titles(days, key, last_day(now), span=TITLE_DAYS)
    title = f"{label}: most-viewed title pages, last {TITLE_DAYS} days"
    if not titles:
        return f'<section class="card"><h3>{escape(title)}</h3><p>No data yet.</p></section>'
    rows = []
    for entry in titles:
        per_view = entry.requests_per_view
        rows.append(
            f"<tr><td>{escape(entry.slug)}</td><td>{entry.views:,}</td>"
            f"<td>{entry.meta_share:.0%}</td>"
            f"<td>{'–' if per_view is None else f'{per_view:.1f}'}</td>"
            f"<td>{size(entry.bytes / entry.views) if entry.views else '–'}</td>"
            f'<td class="l">{_day_bars(entry, color)}</td></tr>'
            f'<tr class="detail"><td colspan="6"><details><summary>Files this page drew '
            f"({entry.requests:,} requests, {size(entry.bytes)})</summary>"
            f"{_assets_table(entry)}</details></td></tr>"
        )
    unattributed = unattributed_share(days, key, last_day(now), TITLE_DAYS)
    share_note = (
        f" {unattributed:.0%} of counted requests weren't tied to a title page: other pages, "
        "files loaded through stylesheets, and requests with no referrer."
        if unattributed is not None
        else ""
    )
    return (
        f'<section class="card"><h3>{escape(title)}</h3>'
        '<table class="titles"><thead><tr><th>Title page</th><th>Views</th>'
        "<th>From Meta</th><th>Requests per view</th><th>Bytes per view</th>"
        '<th class="l">Daily views</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table>"
        '<p class="note">Views are whole HTML pages served. "From Meta" means the link carried '
        "Meta's ad click ID or opened in Meta's in-app browser. A file counts toward a title "
        "when its request names that title's page as the referrer; requests per view is the "
        f"page plus those files.{escape(share_note)} The last day counts up to the data's end."
        f"{escape(_gaps_note(titles[0].gaps))}"
        "</p></section>"
    )


def sections(
    cfg: Config, days: dict[date, dict[str, Any]], now: datetime, marks: list[tuple[datetime, str]]
) -> str:
    """The traffic part of the page: mix per site, requests per view, and top titles.

    Args:
        cfg: The config.
        days: Stored day records.
        now: The current time (UTC).
        marks: Change marks to draw on the daily charts.

    Returns:
        The sections' HTML.
    """
    cards = [_mix_card(site.label, daily_mix(days, site.key), now, marks) for site in cfg.sites]
    cards.append(_per_view_card(cfg, days, now, marks))
    cards += [
        _titles_card(site.label, SERIES[i % 3], days, site.key, now)
        for i, site in enumerate(cfg.sites)
    ]
    return (
        "<h2>Who sends the traffic</h2>"
        '<p class="lede">From the CloudFront access logs, per UTC day. Today is partial.'
        f"{' Vertical lines mark changes listed in marks.json.' if marks else ''}</p>"
        f'<div class="grid">{"".join(cards)}</div>'
    )
