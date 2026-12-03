"""Turns stored days into what the page draws: plan burn-down and hourly load series."""

from __future__ import annotations

import calendar
import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from .collect import HOURS, day_start

# Monthly request allowance per CloudFront flat-rate tier (AWS's published table).
ALLOWANCE = {
    "FREE": 1_000_000,
    "PRO": 10_000_000,
    "BUSINESS": 125_000_000,
    "PREMIUM": 500_000_000,
}
MARKS = (0.5, 0.8, 1.0)
AVERAGE_DAYS = 7


def load_days(data_dir: Path) -> dict[date, dict[str, Any]]:
    """Reads every stored day."""
    days = {}
    for path in sorted((data_dir / "days").glob("*.json")):
        record = json.loads(path.read_text())
        days[date.fromisoformat(record["day"])] = record
    return days


def observed_until(days: dict[date, dict[str, Any]]) -> datetime | None:
    """The latest moment the stored days cover: what forecasts and partial days run up to.

    A page built later from the same files shows the same numbers; only collecting moves it.
    """
    ends = []
    for day, record in days.items():
        if "covered_until" in record:
            ends.append(datetime.fromisoformat(record["covered_until"]))
        else:  # older files: the collect time, capped at the day's end
            collected = datetime.fromisoformat(record["collected_at"])
            ends.append(min(collected, day_start(day) + timedelta(days=1)))
    return max(ends, default=None)


def last_day(moment: datetime) -> date:
    """The last day a coverage end reaches into.

    Coverage ends are exclusive: data that runs up to midnight on Dec 1 covers Nov 30 whole and
    nothing of Dec 1.
    """
    return (moment - timedelta(microseconds=1)).date()


def month_bounds(month: date) -> tuple[datetime, datetime]:
    """Start and end (exclusive) of the UTC month that contains a date."""
    start = datetime(month.year, month.month, 1, tzinfo=UTC)
    length = calendar.monthrange(month.year, month.month)[1]
    return start, start + timedelta(days=length)


def month_allowance(tier: str, created_at: datetime, month: date) -> tuple[float, bool]:
    """The request allowance for one month, cut to the days left if the plan began that month.

    AWS doesn't publish how a first partial month's allowance is set. Its 50% email came when a
    plan started on the 25th was at about 1M of 10M, which matches cutting the allowance to the
    days left, the same way the first month's charge is cut. So a first month is an estimate.

    Args:
        tier: The plan tier, such as PRO.
        created_at: When the plan started.
        month: Any date in the month.

    Returns:
        The allowance, and whether it is an estimate.
    """
    start, end = month_bounds(month)
    full = ALLOWANCE[tier]
    if not start <= created_at < end:
        return float(full), False
    share = (end - created_at) / (end - start)
    return full * share, True


@dataclass(frozen=True)
class BurnDown:
    """One site's month: what it has used, and where it is heading."""

    allowance: float
    estimated: bool
    used: float
    daily_average: float
    forecast: float
    actual: list[tuple[datetime, float]]
    projected: list[tuple[datetime, float]]
    crossings: dict[float, tuple[datetime, bool] | None]
    daily: list[tuple[date, float, bool]]

    @property
    def share_used(self) -> float:
        """Share of the allowance used so far."""
        return self.used / self.allowance if self.allowance else 0.0

    @property
    def share_forecast(self) -> float:
        """Share of the allowance the month is heading for."""
        return self.forecast / self.allowance if self.allowance else 0.0


def counted_hours(record: dict[str, Any], site: str, since: datetime) -> float:
    """Requests that count against the plan in one stored day, from a start time on."""
    allowed = record["sites"][site]["allowed"]
    start = day_start(date.fromisoformat(record["day"]))
    return sum(
        value
        for hour, value in enumerate(allowed)
        if value is not None and start + timedelta(hours=hour) >= since
    )


def burn_down(
    days: dict[date, dict[str, Any]],
    site: str,
    tier: str,
    created_at: datetime,
    now: datetime,
) -> BurnDown:
    """Builds one site's burn-down for the month that now reaches into.

    Counted requests are the web ACL's AllowedRequests: requests the WAF blocks don't count
    against the plan. In the plan's first month, hours before it started are left out.

    Args:
        days: Stored day records.
        site: The site key.
        tier: The plan tier.
        created_at: When the plan started.
        now: The current time (UTC).

    Returns:
        The burn-down.
    """
    start, end = month_bounds(last_day(now))
    allowance, estimated = month_allowance(tier, created_at, last_day(now))
    counting_from = max(start, created_at.replace(minute=0, second=0, microsecond=0))
    used = 0.0
    actual: list[tuple[datetime, float]] = []
    daily: list[tuple[date, float, bool]] = []
    full_days: list[float] = []
    for day in sorted(d for d in days if start.date() <= d < end.date()):
        record = days[day]
        if site not in record["sites"]:
            continue
        counted = counted_hours(record, site, counting_from)
        if day_start(day) + timedelta(days=1) <= counting_from:
            continue
        if not actual:
            actual.append((max(day_start(day), counting_from), 0.0))
        used += counted
        point = min(day_start(day) + timedelta(days=1), now)
        actual.append((point, used))
        daily.append((day, counted, bool(record["complete"])))
        if record["complete"] and day_start(day) >= counting_from:
            full_days.append(counted)

    # The average uses whole, finished days: today is partial, and so is the day a plan began.
    recent = full_days[-AVERAGE_DAYS:]
    average = sum(recent) / len(recent) if recent else 0.0
    left_days = max((end - now) / timedelta(days=1), 0.0)
    forecast = used + average * left_days
    projected = [(now, used), (end, forecast)] if average else []

    crossings: dict[float, tuple[datetime, bool] | None] = {}
    for mark in MARKS:
        target = allowance * mark
        crossings[mark] = None
        for moment, total in actual:
            if total >= target:
                crossings[mark] = (moment, True)
                break
        else:
            if average:
                when = now + timedelta(days=(target - used) / average)
                crossings[mark] = (when, False) if when < end else None
    return BurnDown(
        allowance, estimated, used, average, forecast, actual, projected, crossings, daily
    )


def hourly_series(
    days: dict[date, dict[str, Any]], path: tuple[str, ...], since: datetime, now: datetime
) -> list[tuple[datetime, float | None]]:
    """One stored per-hour value as a time series, from since to now.

    Args:
        days: Stored day records.
        path: Keys into each day record that lead to its 24-slot list, such as
            ("sites", "guilds", "requests").
        since: First hour.
        now: The current time; later hours are left out.

    Returns:
        (hour, value) pairs; a missing hour or day gives None.
    """
    series: list[tuple[datetime, float | None]] = []
    day = since.date()
    while day_start(day) < now:
        record = days.get(day)
        slots: list[float | None] = [None] * HOURS
        if record is not None:
            node: Any = record
            for key in path:
                node = node.get(key, {}) if isinstance(node, dict) else {}
            if isinstance(node, list) and len(node) == HOURS:
                slots = node
        for hour in range(HOURS):
            moment = day_start(day) + timedelta(hours=hour)
            if since <= moment < now:
                series.append((moment, slots[hour]))
        day += timedelta(days=1)
    return series


def daily_mix(days: dict[date, dict[str, Any]], site: str) -> list[tuple[date, dict[str, int]]]:
    """Requests per day by who sent them, for the days that have the traffic split."""
    found = []
    for day in sorted(days):
        mix = days[day]["sites"].get(site, {}).get("mix")
        if mix and sum(mix.values()):  # days before the access logs began have no split
            found.append((day, mix))
    return found


def requests_per_view(
    days: dict[date, dict[str, Any]], site: str
) -> list[tuple[datetime, float | None]]:
    """Counted requests per page view, per day: what one visit costs against the plan."""
    found: list[tuple[datetime, float | None]] = []
    for day in sorted(days):
        record = days[day]["sites"].get(site, {})
        pages = record.get("pages", {}).get("total", 0)
        counted = sum(v for v in record.get("allowed", []) if v is not None)
        found.append((day_start(day), counted / pages if pages else None))
    return found


def _window(last: date, span: int) -> list[date]:
    return [last - timedelta(days=offset) for offset in range(span - 1, -1, -1)]


@dataclass(frozen=True)
class TitleViews:
    """One title page over the last few days: views, the files its page drew, and its days."""

    slug: str
    views: int
    from_meta: int
    per_day: list[int]
    days: list[date]
    requests: int = 0
    bytes: int = 0
    assets: list[dict[str, Any]] = field(default_factory=list)
    files: int = 0
    gaps: tuple[str, ...] = ()

    @property
    def meta_share(self) -> float:
        """Share of views that came from Meta ads or Meta's in-app browsers."""
        return self.from_meta / self.views if self.views else 0.0

    @property
    def requests_per_view(self) -> float | None:
        """The page itself plus the files it drew (by referrer), per view."""
        return (self.views + self.requests) / self.views if self.views else None


def top_titles(
    days: dict[date, dict[str, Any]],
    site: str,
    last: date,
    span: int = 7,
    limit: int = 12,
    files: int = 15,
) -> list[TitleViews]:
    """The most-viewed title pages over the span of days ending on last.

    Files count toward a title when their request's Referer is that title's page. A file a
    page loads through a stylesheet (fonts, say) names the stylesheet instead, so it isn't
    counted toward any title.

    Args:
        days: Stored day records.
        site: The site key.
        last: The last day to count (it counts up to the data's end).
        span: How many days to count.
        limit: How many titles to return.
        files: How many files to list per title.

    Returns:
        Titles by views, most first, each with its top files by bytes. Each carries the span's
        gaps (see title_gaps): days whose files were missing or cut, which apply to every
        title, whether or not it appears on that day.
    """
    window = _window(last, span)
    totals: dict[str, dict[str, Any]] = {}

    def entry(slug: str) -> dict[str, Any]:
        return totals.setdefault(
            slug,
            {
                "views": 0, "meta": 0, "per_day": [0] * span, "requests": 0, "bytes": 0,
                "assets": {},
            },
        )  # fmt: skip

    for index, day in enumerate(window):
        record = days.get(day, {}).get("sites", {}).get(site, {})
        for slug, counts in (record.get("pages", {}).get("titles") or {}).items():
            found = entry(slug)
            found["views"] += counts["views"]
            found["meta"] += counts["meta"]
            found["per_day"][index] += counts["views"]
        for slug, drawn in (record.get("title_assets") or {}).items():
            found = entry(slug)
            found["requests"] += drawn["requests"]
            found["bytes"] += drawn["bytes"]
            for asset in drawn["assets"]:
                known = found["assets"].setdefault(
                    asset["path"],
                    {"path": asset["path"], "kind": asset["kind"], "n": 0, "bytes": 0},
                )
                known["n"] += asset["n"]
                known["bytes"] += asset["bytes"]
    ranked = sorted(totals.items(), key=lambda item: item[1]["views"], reverse=True)[:limit]
    gaps = title_gaps(days, site, last, span)
    return [
        TitleViews(
            slug,
            e["views"],
            e["meta"],
            e["per_day"],
            window,
            e["requests"],
            e["bytes"],
            sorted(e["assets"].values(), key=lambda a: a["bytes"], reverse=True)[:files],
            len(e["assets"]),
            gaps,
        )
        for slug, e in ranked
        if e["views"]
    ]


def title_gaps(
    days: dict[date, dict[str, Any]], site: str, last: date, span: int = 7
) -> tuple[str, ...]:
    """The days in a span whose title views or files are missing or incomplete.

    These apply to every title: a title absent from a cut or missing day may have had views
    and files there.
    """
    gaps = []
    for day in _window(last, span):
        record = days.get(day, {}).get("sites", {}).get(site)
        when = f"{day:%b} {day.day}"
        if not record or record.get("logs") == "unavailable" or "title_assets" not in record:
            gaps.append(f"{when}: no logs")
        elif "title_assets_complete" not in record:
            gaps.append(f"{when}: stored before every file was kept")
        elif not record["title_assets_complete"]:
            gaps.append(f"{when}: the file query hit its row cap")
    return tuple(gaps)


def unattributed_share(
    days: dict[date, dict[str, Any]], site: str, last: date, span: int = 7
) -> float | None:
    """Share of counted requests that neither are a title page view nor name one as referrer."""
    counted = attributed = 0.0
    for day in _window(last, span):
        record = days.get(day, {}).get("sites", {}).get(site, {})
        if "title_assets" not in record:
            continue
        counted += sum(v for v in record.get("allowed", []) if v is not None)
        attributed += sum(t["requests"] for t in record["title_assets"].values())
        attributed += sum(t["views"] for t in record.get("pages", {}).get("titles", {}).values())
    return 1 - attributed / counted if counted else None


def load_marks(data_dir: Path) -> list[tuple[datetime, str]]:
    """Hand-kept change marks (deploys, fixes) from marks.json, if it exists."""
    path = data_dir / "marks.json"
    if not path.exists():
        return []
    marks = []
    for mark in json.loads(path.read_text()):
        moment = datetime.fromisoformat(mark["at"].replace("Z", "+00:00")).astimezone(UTC)
        marks.append((moment, str(mark["label"])))
    return sorted(marks)


def mask_ip(address: str) -> str:
    """Keeps an address's network part: 203.0.113.9 -> 203.0.x.x, 2001:db8:1::5 -> 2001:db8::x."""
    if ":" in address:
        return ":".join(address.split(":")[:2]) + "::x"
    parts = address.split(".")
    return ".".join(parts[:2] + ["x", "x"]) if len(parts) == 4 else "x"


def short_agent(agent: str, width: int = 70) -> str:
    """A user agent from the access logs, decoded and cut to fit a table cell."""
    text = unquote(agent).strip() or "(none)"
    return text if len(text) <= width else text[: width - 1] + "…"


@dataclass(frozen=True)
class Peak:
    """One address's busiest 5-minute window for a rate rule.

    `peak` is its busiest 5 whole minutes; `upper` its busiest 6, which bounds any 5-minute
    window. `upper` is None when a day stored only aligned counts.
    """

    address: str
    peak: int
    upper: int | None
    at: datetime
    agent: str


@dataclass(frozen=True)
class RuleWatch:
    """A rate rule's limit, the addresses recounted for it, and what the recount leaves out.

    `others_max` bounds every address not recounted (None when a day doesn't say). `gaps`
    names what keeps the recount from covering every address and every window.
    """

    name: str
    limit: int
    peaks: list[Peak]
    partial: bool = False
    others_max: int | None = 0
    gaps: tuple[str, ...] = ()

    def over(self, share: float = 1.0) -> int:
        """How many recounted addresses reached a share of the limit in 5 whole minutes."""
        return sum(1 for p in self.peaks if p.peak >= self.limit * share)

    def could_reach(self, share: float = 1.0) -> int:
        """How many could have, counting the partial minutes at each end."""
        return sum(1 for p in self.peaks if p.upper is None or p.upper >= self.limit * share)


def _merge_hit(best: dict[str, Any] | None, hit: dict[str, Any]) -> dict[str, Any]:
    """One address over several days: its highest 5-minute count and, apart, its highest bound.

    The two can come from different days; keeping only the day with the higher count would
    drop a higher bound.
    """
    upper = hit.get("upper")
    if best is None:
        return {**hit, "upper": upper}
    merged = {**hit, "upper": best["upper"]} if hit["peak"] > best["peak"] else dict(best)
    if upper is None or best["upper"] is None:
        merged["upper"] = None
    else:
        merged["upper"] = max(upper, best["upper"])
    return merged


def rate_watch(
    days: dict[date, dict[str, Any]], site: str, last: date, span: int = 7
) -> list[RuleWatch]:
    """Per rate rule, every recounted address over the span, highest bound first.

    Args:
        days: Stored day records.
        site: The site key.
        last: The last day to count.
        span: How many days.

    Returns:
        One entry per rule seen in the span.
    """
    rules: dict[str, dict[str, Any]] = {}
    window = _window(last, span)
    for day in window:
        stored = days.get(day, {}).get("sites", {}).get(site, {}).get("rate", {})
        for name, rule in stored.items():
            entry = rules.setdefault(
                name,
                {
                    "limit": rule["limit"], "best": {}, "partial": False, "others": 0,
                    "gaps": set(), "seen": set(),
                },
            )  # fmt: skip
            entry["seen"].add(day)
            entry["limit"] = rule["limit"]
            entry["partial"] = entry["partial"] or rule.get("partial", False)
            others = rule.get("others_max")
            if others is None:
                entry["others"] = None
                entry["gaps"].add("older days don't say how busy the addresses left out were")
            elif entry["others"] is not None:
                entry["others"] = max(entry["others"], others)
            if "from" not in rule or datetime.fromisoformat(rule["from"]) >= day_start(day):
                entry["gaps"].add("windows across midnight weren't counted on some days")
            for hit in rule["top"]:
                entry["best"][hit["ip"]] = _merge_hit(entry["best"].get(hit["ip"]), hit)
    found = []
    for name, entry in sorted(rules.items()):
        ranked = sorted(
            entry["best"].values(),
            key=lambda h: (h["upper"] if h["upper"] is not None else h["peak"], h["peak"]),
            reverse=True,
        )
        peaks = [
            Peak(
                mask_ip(h["ip"]),
                h["peak"],
                h["upper"],
                datetime.fromisoformat(h["at"]),
                h.get("ua", ""),
            )
            for h in ranked
        ]
        gaps = set(entry["gaps"])
        # A day without this rule's record (no file, logs unavailable) wasn't measured at all.
        missing = [d for d in window if d not in entry["seen"]]
        if missing:
            gaps.add("no data for " + ", ".join(f"{d:%b} {d.day}" for d in missing))
        if entry["partial"]:
            gaps.add("some days hit the minute query's row cap, so minutes may be missing")
        if any(p.upper is None for p in peaks):
            gaps.add("some days stored only clock-aligned counts")
        found.append(
            RuleWatch(
                name,
                entry["limit"],
                peaks,
                entry["partial"],
                entry["others"],
                tuple(sorted(gaps)),
            )  # fmt: skip
        )
    return found


def path_totals(
    days: dict[date, dict[str, Any]],
    site: str,
    kind: str,
    last: date,
    span: int = 7,
    limit: int = 12,
) -> list[dict[str, Any]]:
    """Sums a day's top-path list (404s or heavy files) over the span, biggest first.

    Args:
        days: Stored day records.
        site: The site key.
        kind: "errors" (sorted by requests) or "heavy" (sorted by bytes).
        last: The last day to count.
        span: How many days.
        limit: How many paths.

    Returns:
        One dict per path with its summed counts.
    """
    totals: dict[str, dict[str, Any]] = {}
    for day in _window(last, span):
        for row in days.get(day, {}).get("sites", {}).get(site, {}).get(kind, []):
            entry = totals.setdefault(row["path"], {"path": row["path"], "n": 0, "bytes": 0})
            entry["n"] += row["n"]
            entry["bytes"] += row.get("bytes", 0)
    key = "bytes" if kind == "heavy" else "n"
    return sorted(totals.values(), key=lambda e: e[key], reverse=True)[:limit]


# Cost categories for FYC's own services, bottom of the stack first.
COST_CATEGORIES = (
    ("instances", "Lightsail instances"),
    ("databases", "Lightsail databases"),
    ("snapshots", "Lightsail snapshots"),
    ("cdn_bundles", "Lightsail CDN plans"),
    ("cdn_overage", "Lightsail CDN overage"),
    ("cloudfront", "CloudFront plans"),
    ("waf", "WAF (tagged)"),
    ("route53", "Route 53 (tagged)"),
    ("other", "Other"),
)


def cost_category(service: str, usage_type: str) -> str:
    """Sorts one Cost Explorer line into a cost category by its service and usage type."""
    if service == "CloudFront Flat-Rate Plans" or "CloudFrontPlan" in usage_type:
        return "cloudfront"
    if service == "AWS WAF":
        return "waf"
    if service == "Amazon Route 53":
        return "route53"
    if "-CDN:" in usage_type and "Overage" in usage_type:
        return "cdn_overage"
    if usage_type.startswith("CDN-BundleUsage"):
        return "cdn_bundles"
    if "DatabaseUsage" in usage_type:
        return "databases"
    if "SnapshotUsage" in usage_type:
        return "snapshots"
    if "BundleUsage" in usage_type:
        return "instances"
    return "other"


def load_costs(data_dir: Path) -> dict[str, Any] | None:
    """Reads costs.json, if a collect has written it."""
    path = data_dir / "costs.json"
    return json.loads(path.read_text()) if path.exists() else None


def daily_costs(costs: dict[str, Any]) -> list[tuple[date, dict[str, float]]]:
    """FYC cost per day, summed by category."""
    found = []
    tagged = tagged_daily(costs) or {}
    for day, lines in sorted(costs.get("daily", {}).items()):
        totals: dict[str, float] = {}
        for service, usage_type, amount in [*lines, *tagged.get(day, [])]:
            key = cost_category(service, usage_type)
            totals[key] = totals.get(key, 0.0) + amount
        found.append((date.fromisoformat(day), totals))
    return found


def tagged_daily(costs: dict[str, Any]) -> dict[str, list[list[Any]]] | None:
    """The tagged lines per day, or None when no tag is set or the last read failed."""
    tagged = costs.get("tagged_daily")
    if not tagged or "error" in tagged or costs.get("tagged_error"):
        return None
    return tagged


def tagged_month(costs: dict[str, Any], month: str, service: str | None = None) -> float | None:
    """FYC's tagged part of the shared services in one month, or None if it isn't known.

    Months without stored days return None.

    Args:
        costs: The stored costs.
        month: The month, as YYYY-MM.
        service: One service's part only; all tagged services if left out.
    """
    tagged = tagged_daily(costs)
    if tagged is None:
        return None
    days = [d for d in costs.get("daily", {}) if d.startswith(month)]
    if not days:
        return None
    return sum(
        line[2]
        for d, lines in tagged.items()
        if d.startswith(month)
        for line in lines
        if service is None or line[0] == service
    )


def month_costs(costs: dict[str, Any], month: str) -> tuple[float, float, dict[str, float]]:
    """One month's FYC total (with its tagged shared part, when known), account total, and
    cost per service."""
    services = costs.get("monthly", {}).get(month, {})
    fyc = sum(v for k, v in services.items() if k in costs.get("fyc_services", []))
    fyc += tagged_month(costs, month) or 0.0
    return fyc, sum(services.values()), services
