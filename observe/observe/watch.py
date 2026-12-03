"""Page sections for the WAF rate rules' near-misses, top 404s and the heaviest files."""

from __future__ import annotations

import json
from datetime import date, datetime
from html import escape
from pathlib import Path
from typing import Any

from .config import Config
from .model import Peak, RuleWatch, last_day, path_totals, rate_watch, short_agent

SPAN = 7
NEAR = 0.8
SHOWN = 10


def size(value: float) -> str:
    """Bytes as GB, MB or KB."""
    for unit, scale in (("GB", 1e9), ("MB", 1e6), ("KB", 1e3)):
        if value >= scale:
            return f"{value / scale:,.1f} {unit}"
    return f"{value:,.0f} B"


def _rule_actions(data_dir: Path) -> dict[str, dict[str, str]]:
    path = data_dir / "rules.json"
    if not path.exists():
        return {}
    stored = json.loads(path.read_text())
    return {site: {r["name"]: r["action"] for r in rules} for site, rules in stored.items()}


def _status(peak: Peak, limit: int) -> tuple[str, str]:
    if peak.peak >= limit:
        return "critical", "Over"
    if peak.upper is None or peak.upper >= limit:
        return "warning", "Could reach"
    if peak.peak >= limit * NEAR:
        return "warning", "Near"
    return "", ""


def _others(rule: RuleWatch) -> str:
    """What the recount says about the addresses it left out."""
    if rule.others_max is None:
        return ""
    if rule.others_max == 0:
        return " Every address that sent requests was recounted."
    if rule.others_max >= rule.limit:
        return (
            f" The addresses left out sent at most {rule.others_max:,} in any 5 minutes, "
            "so one of them could have reached the limit."
        )
    return f" The addresses left out sent at most {rule.others_max:,} in any 5 minutes."


def _verdict(rule: RuleWatch) -> str:
    """What the recount shows, claiming clearance only when it covers every address and window.

    `over` is proof. The other cases speak for the recounted addresses only, and say what the
    recount leaves out.
    """
    over, could, near = rule.over(), rule.could_reach(), rule.over(NEAR)
    count = len(rule.peaks)
    if over:
        text = f"{over} of {count} recounted address(es) went over the limit in 5 whole minutes."
    elif could:
        text = (
            f"None of the {count} recounted went over in 5 whole minutes, but "
            f"{could} could have, counting the partial minutes at each end."
        )
    elif near:
        text = (
            f"None of the {count} recounted reached the limit; {near} came within 20% of it "
            "in 5 whole minutes."
        )
    elif rule.could_reach(NEAR):
        text = (
            f"None of the {count} recounted came within 20% in 5 whole minutes; counting the "
            "partial minutes, some might."
        )
    elif rule.gaps:
        # Missing minutes or days can't bound anything, so speak only for what was read.
        text = (
            f"In the minutes read, none of the {count} recounted came within 20% of the "
            "limit, even counting partial minutes."
        )
    else:
        text = (
            f"Even counting the partial minutes at each end, none of the {count} recounted "
            "came within 20% of the limit."
        )
    text += _others(rule)
    covered = (
        not over
        and not rule.could_reach(NEAR)
        and not rule.gaps
        and rule.others_max is not None
        and rule.others_max < rule.limit * NEAR
    )
    if covered:
        return text + " No address came within 20% of the limit."
    if rule.gaps:
        text += " This doesn't cover every address and window: " + "; ".join(rule.gaps) + "."
    return text


def _rule_table(rule: RuleWatch, action: str) -> str:
    doing = "blocking" if action == "Block" else "counting only, not blocking"
    head = f"{rule.name}: {rule.limit:,} requests per 5 minutes per address, {doing}"
    if not rule.peaks:
        empty = "No requests in range."
        if rule.gaps:
            # Only the days read were empty; a missing day may have had requests.
            empty = "No requests on the days read. Not read: " + "; ".join(rule.gaps) + "."
        return f"<h4>{escape(head)}</h4><p class='note'>{escape(empty)}</p>"
    highest = max(p.peak for p in rule.peaks)
    summary = (
        f"Highest: {highest:,} in 5 whole minutes ({highest / rule.limit:.0%} of the limit). "
        + _verdict(rule)
    )
    if len(rule.peaks) > SHOWN:
        summary += f' Showing the {SHOWN} with the highest "Up to".'
    else:
        summary += ' Sorted by "Up to".'

    rows = []
    for peak in rule.peaks[:SHOWN]:
        share = peak.peak / rule.limit
        level, label = _status(peak, rule.limit)
        color = f"var(--status-{level})" if level else "var(--series-1)"
        badge = f'<span class="badge {level}">{label}</span>' if label else ""
        rows.append(
            f"<tr><td>{escape(peak.address)}</td><td>{peak.peak:,}</td>"
            f"<td>{'?' if peak.upper is None else f'{peak.upper:,}'}</td>"
            f'<td class="barcell"><span class="meter"><span style="width:'
            f'{min(share, 1) * 100:.1f}%;background:{color}"></span></span> '
            f"{share:.0%} {badge}</td>"
            f'<td class="l nowrap">{peak.at:%b} {peak.at.day}, {peak.at:%H:%M}</td>'
            f'<td class="agent">{escape(short_agent(peak.agent))}</td></tr>'
        )
    return (
        f"<h4>{escape(head)}</h4><p class='note'>{escape(summary)}</p>"
        '<table class="titles"><thead><tr><th>Address</th><th>5 min</th><th>Up to</th>'
        '<th class="l">Of the limit</th><th class="l">From (UTC)</th>'
        '<th class="l">Sender</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table>"
    )


def _paths_card(label: str, days: dict[date, dict[str, Any]], key: str, last: date) -> str:
    errors = path_totals(days, key, "errors", last, SPAN)
    heavy = path_totals(days, key, "heavy", last, SPAN)
    error_rows = "".join(
        f'<tr><td class="path">{escape(e["path"])}</td><td>{e["n"]:,}</td></tr>' for e in errors
    )
    heavy_rows = "".join(
        f'<tr><td class="path">{escape(h["path"])}</td><td>{size(h["bytes"])}</td>'
        f"<td>{h['n']:,}</td><td>{size(h['bytes'] / h['n'] if h['n'] else 0)}</td></tr>"
        for h in heavy
    )
    return (
        f'<section class="card"><h3>{escape(label)}: 404s and heaviest files, last {SPAN} days'
        "</h3><h4>Paths that returned 404</h4>"
        '<table class="titles"><thead><tr><th>Path</th><th>Requests</th></tr></thead>'
        f"<tbody>{error_rows}</tbody></table>"
        "<h4>Files that sent the most bytes</h4>"
        '<table class="titles"><thead><tr><th>Path</th><th>Sent</th><th>Requests</th>'
        "<th>Per request</th></tr></thead>"
        f"<tbody>{heavy_rows}</tbody></table>"
        "<p class='note'>Each day keeps its top 25 paths, so a path that is never in a day's "
        "top 25 doesn't appear.</p></section>"
    )


def sections(cfg: Config, days: dict[date, dict[str, Any]], now: datetime) -> str:
    """The rate-limit watch and the 404 and heavy-file tables.

    Args:
        cfg: The config.
        days: Stored day records.
        now: The current time (UTC).

    Returns:
        The sections' HTML.
    """
    actions = _rule_actions(cfg.data_dir)
    last = last_day(now)
    rate_cards = []
    for site in cfg.sites:
        rules = rate_watch(days, site.key, last, SPAN)
        body = "".join(
            _rule_table(rule, actions.get(site.key, {}).get(rule.name, "")) for rule in rules
        )
        rate_cards.append(
            f'<section class="card"><h3>{escape(site.label)}: closest to the rate limits, '
            f"last {SPAN} days</h3>{body or '<p>No data yet.</p>'}</section>"
        )
    path_cards = [_paths_card(site.label, days, site.key, last) for site in cfg.sites]
    return (
        "<h2>Rate limits</h2>"
        '<p class="lede">A stand-in for the WAF\'s own count, from the access logs. For each rate '
        "rule, each day's 20 busiest addresses (by clock-aligned 5-minute bins) are counted again "
        'minute by minute, from 5 minutes before midnight. "5 min" is their busiest 5 whole '
        "minutes. A rule's window can start mid-minute, so the true peak can be higher, up to "
        '"Up to": the busiest 6 whole minutes. An address left out had no aligned bin above the '
        "20th, and a window spans at most two bins, which bounds it. Addresses are masked here; "
        "whole ones stay in the data directory. Requests the scanner rule blocks never reach "
        "these rules and are left out.</p>"
        f'<div class="grid">{"".join(rate_cards)}</div>'
        "<h2>Errors and heavy files</h2>"
        f'<div class="grid">{"".join(path_cards)}</div>'
    )
