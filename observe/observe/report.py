"""Weekly reports: a frozen snapshot of each ISO week, and what moved since the last one."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from html import escape
from pathlib import Path
from typing import Any

from . import cost
from .collect import VERSION, day_start
from .config import Config
from .model import (
    burn_down,
    daily_costs,
    last_day,
    month_bounds,
    observed_until,
    path_totals,
    rate_watch,
    top_titles,
)
from .traffic import SEGMENTS
from .watch import NEAR

SHOWN = 5
TITLES = 10
# A change or drift counts when it moves this share and at least the floor.
CHANGE = 0.05
REQUEST_FLOOR = 1_000
DOLLAR_FLOOR = 1.0
# A restated number counts when it moved this share (and, for cost, at least the floor).
RESTATED = 0.005
RESTATED_DOLLARS = 0.5
STATUS_SIZE = 1_000.0  # status changes rank above any measured move


def week_of(day: date) -> str:
    """The ISO week a day falls in, as 2026-W49."""
    year, week, _ = day.isocalendar()
    return f"{year}-W{week:02d}"


def week_days(week: str) -> list[date]:
    """The seven days of an ISO week, Monday first."""
    year, number = week.split("-W")
    monday = date.fromisocalendar(int(year), int(number), 1)
    return [monday + timedelta(days=offset) for offset in range(7)]


def week_title(week: str) -> str:
    """Week 49: Nov 30 to Dec 6."""
    days = week_days(week)
    first, last = days[0], days[-1]
    return f"Week {int(week.split('-W')[1])}: {first:%b} {first.day} to {last:%b} {last.day}"


def last_whole_week(observed: datetime) -> str | None:
    """The latest ISO week the data covers to its end (Sunday midnight), or None."""
    monday = observed.date() - timedelta(days=observed.date().weekday())
    if day_start(monday) > observed:
        monday -= timedelta(days=7)
    sunday = monday - timedelta(days=1)
    return week_of(sunday) if day_start(sunday) + timedelta(days=1) <= observed else None


def _counted(record: dict[str, Any], site: str) -> float | None:
    allowed = record.get("sites", {}).get(site, {}).get("allowed")
    if not allowed:
        return None
    return float(sum(v for v in allowed if v is not None))


def _crossings(found: dict[float, tuple[datetime, bool] | None]) -> dict[str, Any]:
    return {
        f"{mark:.0%}": None if hit is None else {"at": hit[0].isoformat(), "passed": hit[1]}
        for mark, hit in found.items()
    }


def _rule_status(rule: Any) -> str:
    if rule.over():
        return "over"
    if rule.could_reach():
        return "could reach"
    if rule.could_reach(NEAR):
        return "near"
    return "clear"


def _site(
    days: dict[date, dict[str, Any]],
    key: str,
    week: list[date],
    plan: dict[str, Any] | None,
    observed: datetime,
) -> dict[str, Any]:
    sunday = week[-1]
    counted = {d.isoformat(): _counted(days.get(d, {}), key) for d in week}
    measured = [v for v in counted.values() if v is not None]
    mix: dict[str, int] = {}
    views = 0
    for d in week:
        record = days.get(d, {}).get("sites", {}).get(key, {})
        for name, value in (record.get("mix") or {}).items():
            mix[name] = mix.get(name, 0) + value
        views += record.get("pages", {}).get("total", 0)
    total = sum(measured)
    mixed = sum(mix.values())
    # Every title with views, not just the top ones: a title that leaves the top list still
    # has its real count, so a rank change never reads as traffic gone.
    ranked = top_titles(days, key, sunday, 7, limit=10**6, files=0)
    titles = {
        t.slug: {
            "views": t.views,
            "per_view": t.requests_per_view,
            "meta_share": t.meta_share,
        }
        for t in ranked
    }
    rules = {}
    for rule in rate_watch(days, key, sunday, 7):
        uppers = [p.upper for p in rule.peaks]
        rules[rule.name] = {
            "limit": rule.limit,
            "peak": max((p.peak for p in rule.peaks), default=0),
            "upper": None if None in uppers else max(uppers, default=0),
            "status": _rule_status(rule),
            "gaps": list(rule.gaps),
        }
    burn = None
    if plan is not None:
        created = datetime.fromisoformat(plan["created_at"]).astimezone(UTC)
        found = burn_down(days, key, plan["tier"], created, observed)
        start, end = month_bounds(last_day(observed))
        counting = max(start, created.replace(minute=0, second=0, microsecond=0))
        burn = {
            "month": last_day(observed).strftime("%Y-%m"),
            "used": found.used,
            "share_used": found.share_used,
            # How far through its counting window the month is at the week's end.
            "pace": min(max((observed - counting) / (end - counting), 0.0), 1.0),
            "allowance": found.allowance,
            "estimated": found.estimated,
            "forecast": found.forecast,
            "crossings": _crossings(found.crossings),
        }
    return {
        "counted": counted,
        "requests": total,
        "per_day": total / len(measured) if measured else None,
        "days_measured": len(measured),
        "complete_days": sum(
            1
            for d in week
            if days.get(d, {}).get("complete") and counted[d.isoformat()] is not None
        ),
        "mix": mix,
        "meta_share": mix.get("meta", 0) / mixed if mixed else None,
        "views": views,
        "per_view": total / views if views else None,
        "titles": titles,
        "top": [t.slug for t in ranked[:TITLES]],
        "rules": rules,
        "not_found": sum(p["n"] for p in path_totals(days, key, "errors", sunday, 7, limit=10**6)),
        "burn": burn,
    }


def _cost(costs: dict[str, Any] | None, week: list[date]) -> dict[str, Any] | None:
    if not costs:
        return None
    wanted = {d.isoformat() for d in week}
    per_day = {
        d.isoformat(): sum(t.values()) for d, t in daily_costs(costs) if d.isoformat() in wanted
    }
    # The week's month comes from its Sunday. A report built on the Monday after a month ends
    # reads costs in the new month; that outlook is kept apart, never as the old month's.
    sunday = week[-1]
    month = sunday.strftime("%Y-%m")
    so_far = sum(
        sum(t.values())
        for d, t in daily_costs(costs)
        if d.strftime("%Y-%m") == month and d <= sunday
    )
    look = cost.outlook(costs)
    same = look.month == month
    return {
        "read_at": look.read_at.isoformat(),
        "per_day": per_day,
        "week": sum(per_day.values()),
        "month": month,
        "so_far": so_far,
        "projected": look.projected if same else None,
        "next": None if same else {"month": look.month, "projected": look.projected},
    }


def snapshot(
    cfg: Config,
    days: dict[date, dict[str, Any]],
    costs: dict[str, Any] | None,
    plans: dict[str, dict[str, Any]],
    week: str,
    built_at: datetime,
    code: str,
) -> dict[str, Any]:
    """Every number a weekly report compares, as the stored data stood at the week's end.

    Args:
        cfg: The config.
        days: Stored day records (all of them; days after the week are left out here).
        costs: The stored costs.json, or None.
        plans: Plan records by distribution ID.
        week: The ISO week, such as 2026-W49.
        built_at: When the report is built (UTC).
        code: The code version that built it (a Git SHA, or "unknown").

    Returns:
        The snapshot. It holds no addresses: rate rules keep only counts and status.
    """
    span = week_days(week)
    upto = {d: r for d, r in days.items() if d <= span[-1]}
    observed = observed_until(upto) or day_start(span[-1]) + timedelta(days=1)
    observed = min(observed, day_start(span[-1]) + timedelta(days=1))
    sites = {
        site.key: {
            "label": site.label,
            **_site(upto, site.key, span, plans.get(site.distribution_id), observed),
        }
        for site in cfg.sites
    }
    return {
        "week": week,
        "title": week_title(week),
        "built_at": built_at.isoformat(),
        "observed_until": observed.isoformat(),
        "code": code,
        "format": VERSION,
        "sites": sites,
        "cost": _cost(costs, span),
    }


@dataclass(frozen=True)
class Move:
    """One thing that moved between two reports."""

    kind: str  # change, drift, restated or status
    text: str
    size: float

    def as_dict(self) -> dict[str, str]:
        """The shape latest.json and the widget use."""
        return {"kind": self.kind, "text": self.text}


def _share(old: float, new: float) -> float:
    return abs(new - old) / abs(old) if old else (1.0 if new else 0.0)


def _requests(value: float) -> str:
    if abs(value) >= 1_000_000:
        return f"{value / 1_000_000:.2f}M"
    if abs(value) >= 10_000:
        return f"{value / 1_000:.0f}K"
    return f"{value:,.0f}"


def _arrow(old: str, new: str, moved: float) -> str:
    return f"{old} → {new} ({moved:+.0%})"


def _measured(
    found: list[Move],
    kind: str,
    label: str,
    old: float | None,
    new: float | None,
    floor: float,
    fmt: Any,
) -> None:
    if old is None or new is None or abs(new - old) < floor:
        return
    moved = _share(old, new)
    if moved < CHANGE:
        return
    if not old:
        found.append(Move(kind, f"{label}: {fmt(old)} → {fmt(new)} (new)", STATUS_SIZE - 1))
        return
    text = f"{label}: {_arrow(fmt(old), fmt(new), (new - old) / old)}"
    found.append(Move(kind, text, min(moved, STATUS_SIZE - 1)))


def _percent(value: float) -> str:
    return f"{value:.0%}"


def _ratio(value: float) -> str:
    return f"{value:.1f}"


def _site_changes(found: list[Move], label: str, old: dict[str, Any], new: dict[str, Any]) -> None:
    _measured(
        found,
        "change",
        f"{label} requests per day",
        old["per_day"],
        new["per_day"],
        REQUEST_FLOOR,
        _requests,
    )
    _measured(
        found, "change", f"{label} page views", old["views"], new["views"], REQUEST_FLOOR, _requests
    )
    if min(old["requests"], new["requests"]) >= REQUEST_FLOOR:
        _measured(
            found,
            "change",
            f"{label} Meta in-app share",
            old["meta_share"],
            new["meta_share"],
            0,
            _percent,
        )
    if min(old["views"], new["views"]) >= REQUEST_FLOOR:
        _measured(
            found,
            "change",
            f"{label} requests per page view",
            old["per_view"],
            new["per_view"],
            0,
            _ratio,
        )
    _measured(
        found,
        "change",
        f"{label} 404s",
        old["not_found"],
        new["not_found"],
        REQUEST_FLOOR,
        _requests,
    )
    for slug in _compared_titles(old, new):
        before, after = _title(old, slug), _title(new, slug)
        if before is None or after is None:
            continue
        _measured(
            found,
            "change",
            f"{label} /{slug}/ views",
            before["views"],
            after["views"],
            REQUEST_FLOOR,
            _requests,
        )
        if min(before["views"], after["views"]) >= REQUEST_FLOOR:
            _measured(
                found,
                "change",
                f"{label} /{slug}/ requests per view",
                before["per_view"],
                after["per_view"],
                0,
                _ratio,
            )


def _top(site: dict[str, Any]) -> list[str]:
    """A snapshot's top titles; older snapshots stored only those, ranked by views."""
    if "top" in site:
        return list(site["top"])
    return sorted(site["titles"], key=lambda slug: site["titles"][slug]["views"], reverse=True)


def _title(site: dict[str, Any], slug: str) -> dict[str, Any] | None:
    """One title's counts. A snapshot with a top list holds every title, so absent means no
    views; an older one held only its top titles, so absent means unknown."""
    found = site["titles"].get(slug)
    if found is not None:
        return found
    return {"views": 0, "per_view": None, "meta_share": 0.0} if "top" in site else None


def _compared_titles(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    return sorted(set(_top(old)) | set(_top(new)))


def _site_status(found: list[Move], label: str, old: dict[str, Any], new: dict[str, Any]) -> None:
    for name in sorted(set(old["rules"]) | set(new["rules"])):
        before = old["rules"].get(name, {}).get("status")
        after = new["rules"].get(name, {}).get("status")
        if before and after and before != after:
            found.append(
                Move("status", f"{label} rate rule {name}: {before} → {after}", STATUS_SIZE + 1)
            )
    then, now = old.get("burn"), new.get("burn")
    if not then or not now or then["month"] != now["month"]:
        return
    _measured(
        found,
        "drift",
        f"{label} month-end forecast",
        then["forecast"],
        now["forecast"],
        REQUEST_FLOOR,
        _requests,
    )
    for mark, hit in now["crossings"].items():
        was = then["crossings"].get(mark)
        if hit and hit["passed"] and not (was and was["passed"]):
            found.append(Move("status", f"{label} passed {mark} of its plan", STATUS_SIZE + 2))
        elif hit and not hit["passed"] and was is None:
            when = datetime.fromisoformat(hit["at"])
            found.append(
                Move(
                    "status",
                    f"{label} now heads past {mark} of its plan about {when:%b} {when.day}",
                    STATUS_SIZE,
                )
            )


def _restate(
    found: list[Move], label: str, old: float | None, new: float | None, fmt: Any, floor: float = 0
) -> None:
    # None means not measured; a stored zero is a real count, so 0 → 7,000 is a correction.
    if old is None or new is None:
        return
    if abs(new - old) >= floor and _share(old, new) >= RESTATED:
        found.append(Move("restated", f"{label}: {fmt(old)} → {fmt(new)}", _share(old, new)))


def _part(mix: dict[str, int], key: str) -> int | None:
    """One part of a week's mix: zero when the week has a mix without it, None with no mix."""
    return mix.get(key, 0) if mix else None


def _restated(found: list[Move], stored: dict[str, Any], now: dict[str, Any]) -> None:
    """Last report's actuals against the same week worked out again from today's data."""
    week = stored["title"].replace(": ", ", ", 1)  # Week 48, Nov 23 to Nov 29
    for key, site in stored["sites"].items():
        again = now["sites"].get(key)
        if not again:
            continue
        name = f"{site['label']} {{}} for {week}"
        _restate(found, name.format("requests"), site["requests"], again["requests"], _requests)
        _restate(found, name.format("page views"), site["views"], again["views"], _requests)
        _restate(found, name.format("404s"), site["not_found"], again["not_found"], _requests)
        for segment in SEGMENTS:
            _restate(
                found,
                name.format(segment.name.lower()),
                _part(site["mix"], segment.key),
                _part(again["mix"], segment.key),
                _requests,
            )
        for slug in _top(site):
            before, after = _title(site, slug), _title(again, slug)
            if before and after:
                _restate(
                    found,
                    name.format(f"/{slug}/ views"),
                    before["views"],
                    after["views"],
                    _requests,
                )
                # Late file counts move a title's requests per view without moving its views.
                _restate(
                    found,
                    name.format(f"/{slug}/ requests per view"),
                    before.get("per_view"),
                    after.get("per_view"),
                    _ratio,
                )
        for rule, held in site["rules"].items():
            _restate(
                found,
                name.format(f"rate rule {rule} peak"),
                held["peak"],
                again["rules"].get(rule, {}).get("peak"),
                _requests,
            )
    before, after = stored.get("cost"), now.get("cost")
    if before and after:
        _restate(
            found,
            f"FYC cost for {week}",
            before["week"],
            after["week"],
            cost.dollars,
            RESTATED_DOLLARS,
        )


def moved(
    current: dict[str, Any], previous: dict[str, Any] | None, restated: dict[str, Any] | None
) -> tuple[list[Move], str | None]:
    """What moved between the last report and this one, biggest first.

    Args:
        current: This week's snapshot.
        previous: Last report's stored snapshot, or None for a first report.
        restated: Last report's week, worked out again from today's data, or None.

    Returns:
        Every move, status changes first and then by size, and a caveat line or None.
    """
    if previous is None:
        return [], "First report: there is nothing to compare against yet."
    found: list[Move] = []
    for key, site in current["sites"].items():
        old = previous["sites"].get(key)
        if old:
            _site_changes(found, site["label"], old, site)
            _site_status(found, site["label"], old, site)
    then, now = previous.get("cost"), current.get("cost")
    if then and now:
        _measured(
            found,
            "change",
            "FYC cost for the week",
            then["week"],
            now["week"],
            DOLLAR_FLOOR,
            cost.dollars,
        )
        if then["month"] == now["month"] and then["projected"] is not None:
            _measured(
                found,
                "drift",
                "FYC month-end cost",
                then["projected"],
                now["projected"],
                DOLLAR_FLOOR,
                cost.dollars,
            )
    if restated is not None:
        _restated(found, previous, restated)
    notes = []
    if previous["week"] != week_of(week_days(current["week"])[0] - timedelta(days=7)):
        notes.append(f"Compared with {previous['title']}, the last report stored.")
    if (previous.get("code"), previous.get("format")) != (current["code"], current["format"]):
        notes.append("The code changed since that report, so some movement may come from the code.")
    found.sort(key=lambda m: m.size, reverse=True)
    return found, " ".join(notes) or None


def _change(old: float | None, new: float | None) -> str:
    if old is None or new is None or not old:
        return "–"
    return f"{(new - old) / old:+.0%}"


def _row(name: str, old: float | None, new: float | None, fmt: Any) -> str:
    def cell(value: float | None) -> str:
        return "–" if value is None else escape(fmt(value))

    return (
        f"<tr><th>{escape(name)}</th><td>{cell(new)}</td><td>{cell(old)}</td>"
        f"<td>{_change(old, new)}</td></tr>"
    )


def _gaps(site: dict[str, Any]) -> str:
    missing = 7 - site["days_measured"]
    partial = site["days_measured"] - site["complete_days"]
    parts = []
    if missing:
        parts.append(f"{missing} day(s) with no data")
    if partial:
        parts.append(f"{partial} day(s) only partly collected")
    return f'<p class="note">This week: {", ".join(parts)}.</p>' if parts else ""


HEAD = "<thead><tr><th></th><th>This week</th><th>Last week</th><th>Change</th></tr></thead>"


def _table(rows: list[str], head: str = HEAD) -> str:
    return f"<table>{head}<tbody>{''.join(rows)}</tbody></table>"


def _plain(value: Any) -> str:
    return "–" if value is None else escape(str(value))


def _site_card(site: dict[str, Any], old: dict[str, Any]) -> str:
    burn, old_burn = site.get("burn") or {}, old.get("burn") or {}
    same = bool(burn) and burn.get("month") == old_burn.get("month")

    def then(key: str) -> Any:
        return old_burn.get(key) if same else None

    rows = [
        _row("Requests per day", old.get("per_day"), site["per_day"], _requests),
        _row("Page views", old.get("views"), site["views"], _requests),
        _row("Requests per page view", old.get("per_view"), site["per_view"], _ratio),
        _row("404s", old.get("not_found"), site["not_found"], _requests),
    ]
    if burn:
        rows += [
            _row(
                f"Plan used, {burn['month']}", then("share_used"), burn.get("share_used"), _percent
            ),
            _row(f"Month gone, {burn['month']}", then("pace"), burn.get("pace"), _percent),
            _row(
                f"Month-end forecast, {burn['month']}",
                then("forecast"),
                burn["forecast"],
                _requests,
            ),
        ]
    mixed, old_mixed = sum(site["mix"].values()), sum((old.get("mix") or {}).values())
    mix = [
        _row(
            segment.name,
            (old.get("mix") or {}).get(segment.key, 0) / old_mixed if old_mixed else None,
            site["mix"].get(segment.key, 0) / mixed if mixed else None,
            _percent,
        )
        for segment in SEGMENTS
    ]
    titles = []
    for slug in _top(site):
        now, before = _title(site, slug) or {}, (_title(old, slug) or {}) if old else {}
        titles.append(
            f"<tr><th>/{escape(slug)}/</th><td>{_cell(now.get('views'), _requests)}</td>"
            f"<td>{_cell(before.get('views'), _requests)}</td>"
            f"<td>{_change(before.get('views'), now.get('views'))}</td>"
            f"<td>{_cell(now.get('per_view'), _ratio)}</td>"
            f"<td>{_cell(before.get('per_view'), _ratio)}</td></tr>"
        )
    rules = []
    for name, rule in sorted(site["rules"].items()):
        before = (old.get("rules") or {}).get(name, {})
        rules.append(
            f"<tr><th>{escape(name)}</th><td>{rule['limit']:,}</td>"
            f"<td>{_cell(rule['peak'], _requests)}</td>"
            f"<td>{_cell(before.get('peak'), _requests)}</td>"
            f"<td>{_plain(rule['status'])}</td><td>{_plain(before.get('status'))}</td></tr>"
        )
    parts = [
        f'<section class="card"><h3>{escape(site["label"])}</h3>{_table(rows)}{_gaps(site)}',
        f"<h3>Who sent it</h3>{_table(mix)}",
    ]
    if titles:
        parts.append(
            "<h3>Top titles</h3><table><thead><tr><th></th><th>Views</th><th>Last week</th>"
            "<th>Change</th><th>Requests per view</th><th>Last week</th></tr></thead>"
            f"<tbody>{''.join(titles)}</tbody></table>"
        )
    if rules:
        parts.append(
            "<h3>Rate rules: busiest 5 minutes</h3><table><thead><tr><th></th><th>Limit</th>"
            "<th>This week</th><th>Last week</th><th>Status</th><th>Last week</th></tr></thead>"
            f"<tbody>{''.join(rules)}</tbody></table>"
        )
    return "".join(parts) + "</section>"


def _cell(value: float | None, fmt: Any) -> str:
    return "–" if value is None else escape(fmt(value))


def _cost_card(spend: dict[str, Any], old: dict[str, Any]) -> str:
    same = spend["month"] == old.get("month")
    rows = [
        _row("FYC cost for the week", old.get("week"), spend["week"], cost.dollars),
        _row(
            f"FYC {spend['month']} to date",
            old.get("so_far") if same else None,
            spend["so_far"],
            cost.dollars,
        ),
    ]
    if spend.get("projected") is not None:
        rows.append(
            _row(
                f"FYC {spend['month']} month-end",
                old.get("projected") if same else None,
                spend["projected"],
                cost.dollars,
            )
        )
    note = ""
    following = spend.get("next")
    if following:
        read = datetime.fromisoformat(spend["read_at"])
        heading = (
            f" {following['month']} is heading for {cost.dollars(following['projected'])} at the "
            f"rate read {read:%b} {read.day}, {read:%H:%M} UTC."
            if following.get("projected") is not None
            else ""
        )
        note = (
            f'<p class="note">{escape(spend["month"])} has ended; its last days settle over the '
            f"next few days.{escape(heading)}</p>"
        )
    return f'<section class="card"><h3>Cost</h3>{_table(rows)}{note}</section>'


def summary(
    current: dict[str, Any], previous: dict[str, Any] | None, moves: list[Move], note: str | None
) -> str:
    """The report's top: what moved, then this week against last per site and for cost."""
    items = "".join(
        f'<li><span class="kind">{escape(m.kind)}</span> {escape(m.text)}</li>'
        for m in moves[:SHOWN]
    )
    rest = "".join(f"<li>{escape(m.text)}</li>" for m in moves[SHOWN:])
    lists = (
        f"<ol class='moved'>{items}</ol>" if items else "<p>Nothing moved past its threshold.</p>"
    )
    if rest:
        lists += f"<details><summary>{len(moves) - SHOWN} more</summary><ul>{rest}</ul></details>"
    note_html = f'<p class="note">{escape(note)}</p>' if note else ""
    cards = [
        _site_card(site, (previous or {}).get("sites", {}).get(key, {}))
        for key, site in current["sites"].items()
    ]
    if current.get("cost"):
        cards.append(_cost_card(current["cost"], (previous or {}).get("cost") or {}))
    return (
        f"<h2>{escape(current['title'])}</h2>"
        '<section class="card"><h3>What moved</h3>'
        f"{lists}{note_html}"
        '<p class="note">Change: this week against last. Drift: last report\'s forecast against '
        "this one. Restated: last report's numbers, worked out again from today's data.</p>"
        f'</section><div class="grid">{"".join(cards)}</div>'
        "<h2>The week in full</h2>"
    )


def latest(
    data_dir: Path, page: dict[str, Any] | None = None, report: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Updates latest.json: the daily page's coverage and the newest weekly report.

    Args:
        data_dir: The data directory.
        page: New page info, or None to keep the stored one.
        report: New report info, or None to keep the stored one. A report older than the stored
            one is ignored, so a backfill never moves the widget and email back a week.

    Returns:
        The record written.
    """
    path = data_dir / "latest.json"
    stored = json.loads(path.read_text()) if path.exists() else {"page": None, "report": None}
    kept = stored.get("report")
    if report is not None and kept and kept.get("week", "") > report["week"]:
        report = None  # rebuilding an older week leaves the newest report in place
    record = {"page": page or stored.get("page"), "report": report or kept}
    path.write_text(json.dumps(record, indent=1) + "\n")
    return record


def report_info(current: dict[str, Any], moves: list[Move], note: str | None) -> dict[str, Any]:
    """The newest report's entry in latest.json, which the dashboard widget and email read."""
    return {
        "week": current["week"],
        "title": current["title"],
        "html": f"reports/{current['week']}.html",
        "built_at": current["built_at"],
        "moved": [m.as_dict() for m in moves[:SHOWN]],
        "more": max(len(moves) - SHOWN, 0),
        "note": note,
    }


def stored_before(reports: Path, week: str) -> dict[str, Any] | None:
    """The newest stored snapshot from before a week, or None."""
    older = sorted(p for p in reports.glob("*-W*.json") if p.stem < week)
    return json.loads(older[-1].read_text()) if older else None
