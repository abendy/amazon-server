"""Collects one UTC day of edge, origin and plan data into a JSON file per day.

AWS keeps the access and WAF logs 30 days and Lightsail metrics 14 days, so these daily files
are the long-term record. A day is re-read until it is complete: two hours after it ends, once
log delivery has caught up.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from .aws import Aws, LogsUnavailable, hour_of
from .config import Config, Site

SETTLE = timedelta(hours=2)
HOURS = 24
# Bump when a day record gains fields: stored days from an older version are read again.
VERSION = 5

# Edge results that went back to the origin.
ORIGIN_RESULTS = ("Miss", "RefreshHit")

EDGE_QUERY = "stats count(*) as n by bin(1h) as hour, `x-edge-result-type` as result"

# Who sent each request. Logs Insights groups by at most four fields, so the five yes/no tests
# pack into one number: scanner 16, search engine 8, other bot 4, Meta in-app browser 2,
# refused with a 403 1. MIX_CLASSES reads it back.
MIX_QUERY = (
    "fields `cs(User-Agent)` as ua"
    " | fields (ua like /Chrome\\/51\\.0\\.2704|DyePack/) * 16"
    " + (ua like /(?i)googlebot|bingbot|duckduckbot|applebot|yandexbot|baiduspider|petalbot/) * 8"
    " + (ua like /(?i)bot|crawl|spider|slurp|facebookexternalhit|curl|wget|python|go-http"
    "|headless|scrapy|httpclient|okhttp|axios|node-fetch/) * 4"
    " + (ua like /FB_IAB|FBAN|FBAV|Instagram/) * 2"
    " + (`sc-status` like /^403$/) as flags"
    " | stats count(*) as n by flags"
)
MIX_CLASSES = ("meta", "browsers", "search", "bots", "scanners", "blocked")

# Page views: HTML pages served whole. A title page is /titles/<slug>/; other pages have no
# title. A view counts as from Meta when the link carries fbclid or the browser is Meta's.
PAGES_QUERY = (
    "filter `sc-content-type` like /text\\/html/ and `sc-status` like /^200$/"
    " and `cs-method` = 'GET'"
    " | parse `cs-uri-stem` /^\\/titles\\/(?<title>[^\\/]+)\\/?$/"
    " | fields (`cs-uri-query` like /fbclid/"
    " or `cs(User-Agent)` like /FB_IAB|FBAN|FBAV|Instagram/) as from_meta"
    " | stats count(*) as n by title, from_meta"
)


# Rate-rule evaluation starts after the scanner block, so its requests are left out.
NOT_SCANNER = "`cs(User-Agent)` not like /Chrome\\/51\\.0\\.2704/"
PEAKS_QUERY = (
    "filter {scope} | stats count(*) as n by `c-ip` as ip, bin(5m) as window | sort n desc"
)
SENDERS_QUERY = (
    "filter `c-ip` in [{ips}]"
    " | stats count(*) as n by `c-ip` as ip, `cs(User-Agent)` as ua"
    " | sort n desc"
)
ERRORS_QUERY = (
    "filter `sc-status` like /^404$/ | stats count(*) as n by `cs-uri-stem` as path | sort n desc"
)
HEAVY_QUERY = (
    "stats sum(`sc-bytes`) as bytes, count(*) as n by `cs-uri-stem` as path | sort bytes desc"
)
TITLE_ASSETS_QUERY = (
    "filter `sc-status` not like /^403$/ and `sc-content-type` not like /text\\/html/"
    " | parse `cs(Referer)` /\\/titles\\/(?<title>[^\\/?#]+)/"
    " | filter ispresent(title)"
    " | stats count(*) as n, sum(`sc-bytes`) as bytes by title, `cs-uri-stem` as path"
    " | sort n desc"
)
MINUTES_QUERY = (
    "filter `c-ip` in [{ips}] and {scope} | stats count(*) as n by `c-ip` as ip, bin(1m) as minute"
)
CANDIDATES = 20
ALIGNED_ROWS = 500
MINUTE_ROWS = 10000
ASSET_ROWS = 10000
TOP_PATHS = 25
# A rate rule's window can start up to 5 minutes before midnight and end after it, so the
# rate queries read from 5 minutes before the day starts.
LEAD = timedelta(minutes=5)
ASSET_KINDS = {
    "image": ("jpg", "jpeg", "png", "webp", "avif", "gif", "svg"),
    "video": ("mp4", "webm", "mov", "m3u8", "ts"),
    "audio": ("mp3", "m4a", "wav", "aac"),
    "document": ("pdf",),
    "style": ("css",),
    "script": ("js", "mjs"),
    "font": ("woff", "woff2", "ttf", "otf"),
}
# Fields read from the access logs, kept from a stored day when the logs have expired.
LOG_FIELDS = (
    "origin_fetches", "mix", "pages", "title_assets", "title_assets_complete", "rate", "errors",
    "heavy",
)  # fmt: skip


def rule_scope(endings: list[str] | None) -> str:
    """A rate rule's filter: every request but the scanner's, or only the paths it covers."""
    scope = NOT_SCANNER
    if endings:
        pattern = "|".join(re.escape(e).replace("/", "\\/") for e in endings)
        scope += f" and `cs-uri-stem` like /(?i)({pattern})$/"
    return scope


def peaks_query(endings: list[str] | None) -> str:
    """The aligned 5-minute query that picks a rate rule's candidate addresses."""
    return PEAKS_QUERY.format(scope=rule_scope(endings))


def mix_class(flags: int) -> str:
    """Names the traffic class for a packed flags value (see MIX_QUERY)."""
    if flags & 1:
        return "blocked"
    if flags & 16:
        return "scanners"
    if flags & 8:
        return "search"
    if flags & 4:
        return "bots"
    if flags & 2:
        return "meta"
    return "browsers"


def day_start(day: date) -> datetime:
    """Midnight UTC at the start of a day."""
    return datetime.combine(day, time(0), tzinfo=UTC)


def hourly(values: dict[datetime, float], day: date) -> list[float | None]:
    """Lays per-hour values out as 24 slots for one UTC day; missing hours are None."""
    start = day_start(day)
    return [values.get(start + timedelta(hours=h)) for h in range(HOURS)]


def days_between(first: date, last: date) -> Iterator[date]:
    """Every day from first to last, inclusive."""
    day = first
    while day <= last:
        yield day
        day += timedelta(days=1)


def day_path(data_dir: Path, day: date) -> Path:
    """Where one day's file lives."""
    return data_dir / "days" / f"{day.isoformat()}.json"


def needs_collect(data_dir: Path, day: date) -> bool:
    """A day is read again until its stored file is complete and current."""
    path = day_path(data_dir, day)
    if not path.exists():
        return True
    stored = json.loads(path.read_text())
    return not stored.get("complete", False) or stored.get("version", 1) < VERSION


def edge_metrics(aws: Aws, cfg: Config, day: date, end: datetime) -> dict[str, dict[str, Any]]:
    """CloudFront and WAF per hour for each site."""
    queries = []
    for site in cfg.sites:
        acl = [{"Name": "WebACL", "Value": site.web_acl}, {"Name": "Rule", "Value": "ALL"}]
        dist = [
            {"Name": "DistributionId", "Value": site.distribution_id},
            {"Name": "Region", "Value": "Global"},
        ]
        for qid, namespace, metric, dims in (
            ("allowed", "AWS/WAFV2", "AllowedRequests", acl),
            ("blocked", "AWS/WAFV2", "BlockedRequests", acl),
            ("requests", "AWS/CloudFront", "Requests", dist),
            ("bytes_out", "AWS/CloudFront", "BytesDownloaded", dist),
        ):
            queries.append(
                {
                    "Id": f"{site.key}_{qid}",
                    "MetricStat": {
                        "Metric": {
                            "Namespace": namespace,
                            "MetricName": metric,
                            "Dimensions": dims,
                        },
                        "Period": 3600,
                        "Stat": "Sum",
                    },
                }
            )
    found = aws.metric_hours(cfg.edge_region, queries, day_start(day), end)
    sites: dict[str, dict[str, Any]] = {}
    for site in cfg.sites:
        sites[site.key] = {
            qid: hourly(found[f"{site.key}_{qid}"], day)
            for qid in ("allowed", "blocked", "requests", "bytes_out")
        }
    return sites


def _origin_fetches(rows: list[dict[str, str]]) -> list[int]:
    per_hour = [0] * HOURS
    for row in rows:
        if row.get("result") in ORIGIN_RESULTS:
            per_hour[hour_of(row["hour"].replace(" ", "T")).hour] += int(row["n"])
    return per_hour


def _pages(rows: list[dict[str, str]]) -> dict[str, Any]:
    pages: dict[str, Any] = {"total": 0, "meta": 0, "titles": {}}
    for row in rows:
        views, meta = int(row["n"]), row.get("from_meta") == "1"
        pages["total"] += views
        pages["meta"] += views if meta else 0
        slug = row.get("title")
        if slug:
            title = pages["titles"].setdefault(slug, {"views": 0, "meta": 0})
            title["views"] += views
            title["meta"] += views if meta else 0
    return pages


def asset_kind(path: str) -> str:
    """Names a file's kind from its extension: image, video, audio, document, style, script."""
    ending = path.rsplit(".", 1)[-1].lower() if "." in path.rsplit("/", 1)[-1] else ""
    for kind, endings in ASSET_KINDS.items():
        if ending in endings:
            return kind
    return "other"


def _title_assets(rows: list[dict[str, str]]) -> dict[str, Any]:
    """Per title: requests and bytes its page's files drew, and every file, biggest first.

    Every file is kept, not just a day's top few, so a file's total over several days counts
    the days it was small too.
    """
    titles: dict[str, Any] = {}
    for row in rows:
        title = titles.setdefault(row["title"], {"requests": 0, "bytes": 0, "assets": []})
        n, size = int(row["n"]), int(float(row.get("bytes") or 0))
        title["requests"] += n
        title["bytes"] += size
        title["assets"].append(
            {"path": row["path"], "n": n, "bytes": size, "kind": asset_kind(row["path"])}
        )
    for title in titles.values():
        title["assets"].sort(key=lambda a: a["bytes"], reverse=True)
    return titles


def sliding_peaks(rows: list[dict[str, str]]) -> dict[str, dict[str, Any]]:
    """Each address's busiest 5 whole minutes, from per-minute counts.

    A rate rule counts any 5-minute span, which can start mid-minute. Five whole minutes can
    miss part of a burst; six whole minutes always cover it. So the true peak lies between
    `peak` (5 minutes) and `upper` (6 minutes).

    Args:
        rows: Logs Insights rows with ip, minute and n.

    Returns:
        Per address: peak, upper, and the start of the peak's first minute (ISO, UTC).
    """
    minutes: dict[str, dict[datetime, int]] = {}
    for row in rows:
        moment = datetime.fromisoformat(row["minute"].replace(" ", "T")).replace(tzinfo=UTC)
        minutes.setdefault(row["ip"], {})[moment] = int(row["n"])
    step = timedelta(minutes=1)

    def span(counts: dict[datetime, int], first: datetime, length: int) -> int:
        return sum(counts.get(first + step * k, 0) for k in range(length))

    found = {}
    for ip, counts in minutes.items():
        # The busiest span can always be shifted to start on a minute that has requests.
        first = max(counts, key=lambda m: (span(counts, m, 5), -m.timestamp()))
        found[ip] = {
            "peak": span(counts, first, 5),
            "upper": max(span(counts, m, 6) for m in counts),
            "at": first.isoformat(),
        }
    return found


def candidates(rows: list[dict[str, str]]) -> tuple[dict[str, int], int]:
    """Picks the addresses to recount, and bounds every address left out.

    Rows are aligned 5-minute bins, busiest first. Any address left out has no bin above the
    bin where the list filled, and a 5-minute window overlaps at most two aligned bins, so it
    sent at most twice that many in any 5 minutes.

    Args:
        rows: Aligned-bin rows with ip and n, busiest first, at most ALIGNED_ROWS of them.

    Returns:
        Each candidate's busiest aligned bin, and the most any other address could have sent
        in 5 minutes (0 when every address is a candidate).
    """
    aligned: dict[str, int] = {}
    for row in rows:
        aligned.setdefault(row["ip"], int(row["n"]))
        if len(aligned) == CANDIDATES:
            return aligned, 2 * int(row["n"])
    if len(rows) >= ALIGNED_ROWS:  # the query's row cap cut the list short
        return aligned, 2 * int(rows[-1]["n"])
    return aligned, 0


def _rate_rule(
    aws: Aws, cfg: Config, group: str, start: datetime, end: datetime, rule: dict[str, Any]
) -> dict[str, Any]:
    """One rate rule's candidates by their busiest 5 minutes, and a bound for the rest."""
    scope = rule_scope(rule["endings"])

    def read(since: datetime) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
        rows = aws.logs_query(
            cfg.edge_region, group, since, end, peaks_query(rule["endings"]), limit=ALIGNED_ROWS
        )
        picked, _ = candidates(rows)
        if not picked:
            return rows, []
        query = MINUTES_QUERY.format(ips=", ".join(json.dumps(ip) for ip in picked), scope=scope)
        return rows, aws.logs_query(cfg.edge_region, group, since, end, query, limit=MINUTE_ROWS)

    since = start - LEAD
    try:
        aligned_rows, minute_rows = read(since)
    except LogsUnavailable:  # the minutes before midnight are past retention or before the logs
        since = start
        aligned_rows, minute_rows = read(since)
    aligned, others = candidates(aligned_rows)
    peaks = sliding_peaks(minute_rows)
    top = sorted(
        ({"ip": ip, "aligned": aligned[ip], **peaks[ip]} for ip in peaks if ip in aligned),
        key=lambda hit: (hit["upper"], hit["peak"]),
        reverse=True,
    )
    return {
        "limit": rule["limit"],
        "from": since.isoformat(),
        "top": top,
        "others_max": others,
        "partial": len(minute_rows) >= MINUTE_ROWS,
    }


def site_logs(
    aws: Aws,
    cfg: Config,
    site: Site,
    day: date,
    end: datetime,
    rules: list[dict[str, Any]],
) -> dict[str, Any]:
    """Everything one site's access logs say about one day.

    Raises:
        LogsUnavailable: The day's logs aren't there: before the log group began, or past its
            retention.
    """
    start, group, region = day_start(day), site.access_log_group, cfg.edge_region

    def query(text: str, limit: int = 10000) -> list[dict[str, str]]:
        return aws.logs_query(region, group, start, end, text, limit=limit)

    mix = dict.fromkeys(MIX_CLASSES, 0)
    for row in query(MIX_QUERY):
        mix[mix_class(int(float(row["flags"])))] += int(row["n"])
    per_rule = {}
    for rule in rules:
        if rule["scoped"] and rule["endings"] is None:
            continue  # a scope this tool can't read
        per_rule[rule["name"]] = _rate_rule(aws, cfg, group, start, end, rule)
    addresses = sorted({a["ip"] for r in per_rule.values() for a in r["top"]})
    senders: dict[str, str] = {}
    if addresses:
        ips = ", ".join(json.dumps(a) for a in addresses)
        for row in query(SENDERS_QUERY.format(ips=ips), limit=500):
            senders.setdefault(row["ip"], row.get("ua", ""))
    for rule_result in per_rule.values():
        for entry in rule_result["top"]:
            entry["ua"] = senders.get(entry["ip"], "")
    asset_rows = query(TITLE_ASSETS_QUERY, ASSET_ROWS)
    return {
        "logs": "read",
        "origin_fetches": _origin_fetches(query(EDGE_QUERY)),
        "mix": mix,
        "pages": _pages(query(PAGES_QUERY)),
        "title_assets": _title_assets(asset_rows),
        "title_assets_complete": len(asset_rows) < ASSET_ROWS,
        "rate": per_rule,
        "errors": [{"path": r["path"], "n": int(r["n"])} for r in query(ERRORS_QUERY, TOP_PATHS)],
        "heavy": [
            {"path": r["path"], "bytes": int(float(r["bytes"])), "n": int(r["n"])}
            for r in query(HEAVY_QUERY, TOP_PATHS)
        ],
    }


def origin_load(aws: Aws, cfg: Config, day: date, end: datetime) -> dict[str, Any]:
    """Lightsail instance and database load per hour."""
    start, region = day_start(day), cfg.lightsail_region
    instance = {
        "cpu_max": hourly(
            aws.lightsail_hours(
                region, "instance", cfg.instance_name, "CPUUtilization", "Percent", "Maximum",
                start, end,
            ),
            day,
        ),
        "burst_min": hourly(
            aws.lightsail_hours(
                region, "instance", cfg.instance_name, "BurstCapacityPercentage", "Percent",
                "Minimum", start, end,
            ),
            day,
        ),
    }  # fmt: skip
    databases = {}
    for db in cfg.databases:
        databases[db.name] = {
            "cpu_max": hourly(
                aws.lightsail_hours(
                    region, "relational-database", db.name, "CPUUtilization", "Percent",
                    "Maximum", start, end,
                ),
                day,
            ),
            "connections_max": hourly(
                aws.lightsail_hours(
                    region, "relational-database", db.name, "DatabaseConnections", "Count",
                    "Maximum", start, end,
                ),
                day,
            ),
        }  # fmt: skip
    return {"instance": instance, "databases": databases}


def collect_day(
    aws: Aws,
    cfg: Config,
    day: date,
    now: datetime,
    rules: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Reads one UTC day, up to now if the day is today.

    Args:
        aws: The AWS reader.
        cfg: The config.
        day: The UTC day.
        now: The current time (UTC).
        rules: Each site's WAF rate rules (see Aws.rate_rules); none if left out.

    Returns:
        The day's record, ready to store.
    """
    end = min(day_start(day) + timedelta(days=1), now)
    sites = edge_metrics(aws, cfg, day, end)
    for site in cfg.sites:
        try:
            sites[site.key].update(
                site_logs(aws, cfg, site, day, end, (rules or {}).get(site.key, []))
            )
        except LogsUnavailable:
            # Not a measured zero: the logs aren't there. A stored day keeps its old values.
            sites[site.key]["logs"] = "unavailable"
    record: dict[str, Any] = {
        "version": VERSION,
        "day": day.isoformat(),
        "complete": day_start(day) + timedelta(days=1) + SETTLE <= now,
        "collected_at": now.isoformat(),
        "covered_until": end.isoformat(),
        "sites": sites,
    }
    record.update(origin_load(aws, cfg, day, end))
    return record


def _measured(site: dict[str, Any]) -> bool:
    """Whether a stored site record holds log values that were really read.

    Files before format 4 carry no "logs" marker, and those written for days before the log
    groups existed hold zeros that were never measured. Those don't count.
    """
    if "logs" in site:
        return site["logs"] in ("read", "kept")
    return bool(sum(site.get("mix", {}).values()) or site.get("pages", {}).get("total"))


def keep_old_data(record: dict[str, Any], old: dict[str, Any]) -> dict[str, Any]:
    """Keeps a stored day's values that AWS no longer has.

    Lightsail keeps metrics 14 days and the access logs last 30, so re-reading an older day
    (after a format change) gets nothing back for them. The stored values stay.

    Args:
        record: The day just read.
        old: The same day as stored before.

    Returns:
        The record to store.
    """
    if all(v is None for v in record["instance"]["cpu_max"]) and "instance" in old:
        record["instance"] = old["instance"]
        record["databases"] = old.get("databases", record["databases"])
    for key, site in record["sites"].items():
        stored = old.get("sites", {}).get(key, {})
        if site.get("logs") != "unavailable" or not _measured(stored):
            continue
        for field in LOG_FIELDS:
            if field in stored:
                site[field] = stored[field]
        site["logs"] = "kept" if any(f in stored for f in LOG_FIELDS) else "unavailable"
    return record


def run(aws: Aws, cfg: Config, since: date, now: datetime) -> list[date]:
    """Collects every day from since to today that isn't complete yet, and the plans.

    Args:
        aws: The AWS reader.
        cfg: The config.
        since: The first day to consider.
        now: The current time (UTC).

    Returns:
        The days read.
    """
    (cfg.data_dir / "days").mkdir(parents=True, exist_ok=True)
    plans = aws.plans(cfg.edge_region)
    (cfg.data_dir / "plans.json").write_text(json.dumps(plans, indent=2) + "\n")
    rules = {site.key: aws.rate_rules(cfg.edge_region, site.web_acl) for site in cfg.sites}
    (cfg.data_dir / "rules.json").write_text(json.dumps(rules, indent=2) + "\n")
    read = []
    for day in days_between(since, now.date()):
        if not needs_collect(cfg.data_dir, day):
            continue
        record = collect_day(aws, cfg, day, now, rules)
        path = day_path(cfg.data_dir, day)
        if path.exists():
            record = keep_old_data(record, json.loads(path.read_text()))
        path.write_text(json.dumps(record) + "\n")
        read.append(day)
    return read


def _amounts(groups: list[dict[str, Any]]) -> list[tuple[list[str], float]]:
    return [(g["Keys"], float(g["Metrics"]["UnblendedCost"]["Amount"])) for g in groups]


def collect_costs(aws: Aws, cfg: Config, now: datetime, force: bool = False) -> bool:
    """Reads this and the last two months' cost once a day and adds it to costs.json.

    With a cost tag configured, a third call reads the tagged part of the shared services
    (WAF, Route 53): FYC's own web ACLs and hosted zones.

    It doesn't ask AWS for a forecast: AWS's forecast learns from past months, and after a
    change such as the CDN move it predicts the old spend. The page projects from recent days.

    Each Cost Explorer call costs $0.01, and its numbers move once a day, so a second run on the
    same UTC day reads nothing.

    Args:
        aws: The AWS reader.
        cfg: The config.
        now: The current time (UTC).
        force: Read even if today's costs are stored.

    Returns:
        Whether it read anything.
    """
    path = cfg.data_dir / "costs.json"
    if path.exists() and not force:
        stored = json.loads(path.read_text())
        if stored.get("collected_at", "")[:10] == now.date().isoformat():
            return False
    today = now.date()
    month = today.replace(day=1)
    two_back = (month - timedelta(days=1)).replace(day=1)
    two_back = (two_back - timedelta(days=1)).replace(day=1)
    previous = (month - timedelta(days=1)).replace(day=1)
    tomorrow = (today + timedelta(days=1)).isoformat()
    region = "us-east-1"  # Cost Explorer's endpoint
    monthly = aws.call(
        region, "ce", "get-cost-and-usage",
        "--time-period", f"Start={two_back.isoformat()},End={tomorrow}",
        "--granularity", "MONTHLY", "--metrics", "UnblendedCost",
        "--group-by", "Type=DIMENSION,Key=SERVICE",
    )  # fmt: skip
    services_filter = json.dumps(
        {"Dimensions": {"Key": "SERVICE", "Values": list(cfg.fyc_services)}}
    )
    daily = aws.call(
        region, "ce", "get-cost-and-usage",
        "--time-period", f"Start={previous.isoformat()},End={tomorrow}",
        "--granularity", "DAILY", "--metrics", "UnblendedCost",
        "--filter", services_filter,
        "--group-by", "Type=DIMENSION,Key=SERVICE", "Type=DIMENSION,Key=USAGE_TYPE",
    )  # fmt: skip
    tagged: dict[str, Any] | None = None
    if cfg.cost_tag:
        key, value = cfg.cost_tag
        tag_filter = json.dumps(
            {
                "And": [
                    {"Dimensions": {"Key": "SERVICE", "Values": list(cfg.tagged_services)}},
                    {"Tags": {"Key": key, "Values": [value]}},
                ]
            }
        )
        try:
            answer = aws.call(
                region, "ce", "get-cost-and-usage",
                "--time-period", f"Start={previous.isoformat()},End={tomorrow}",
                "--granularity", "DAILY", "--metrics", "UnblendedCost",
                "--filter", tag_filter,
                "--group-by", "Type=DIMENSION,Key=SERVICE", "Type=DIMENSION,Key=USAGE_TYPE",
            )  # fmt: skip
            tagged = {
                period["TimePeriod"]["Start"]: [
                    [keys[0], keys[1], amount]
                    for keys, amount in _amounts(period.get("Groups", []))
                    if amount
                ]
                for period in answer.get("ResultsByTime", [])
            }
        except RuntimeError as failed:
            tagged = {"error": str(failed)[:300]}
    fresh = {
        "collected_at": now.isoformat(),
        "fyc_services": list(cfg.fyc_services),
        "tagged_services": list(cfg.tagged_services),
        "cost_tag": list(cfg.cost_tag) if cfg.cost_tag else None,
        "tagged_daily": tagged,
        "monthly": {
            period["TimePeriod"]["Start"][:7]: {
                keys[0]: amount for keys, amount in _amounts(period.get("Groups", []))
            }
            for period in monthly.get("ResultsByTime", [])
        },
        "daily": {
            period["TimePeriod"]["Start"]: [
                [keys[0], keys[1], amount]
                for keys, amount in _amounts(period.get("Groups", []))
                if amount
            ]
            for period in daily.get("ResultsByTime", [])
        },
    }
    stored = json.loads(path.read_text()) if path.exists() else None
    path.write_text(json.dumps(merge_costs(stored, fresh), indent=1) + "\n")
    return True


_MERGED = ("monthly", "daily", "tagged_daily")


def merge_costs(stored: dict[str, Any] | None, fresh: dict[str, Any]) -> dict[str, Any]:
    """Adds a new cost read to the stored one, keeping months and days the new read doesn't cover.

    Each read covers only the last three months (monthly) and two (daily), so writing it over
    the file would lose older cost history. Days and months the read covers replace the stored
    ones, because Cost Explorer revises recent amounts until they settle.

    A failed tagged read keeps the stored tagged days and records the error apart, so the page
    can say the tagged part isn't known rather than lose it.

    Args:
        stored: The costs.json on disk, or None.
        fresh: What this read found.

    Returns:
        The record to write.
    """
    if not stored:
        merged = dict(fresh)
        tagged = fresh.get("tagged_daily")
        if isinstance(tagged, dict) and "error" in tagged:
            merged["tagged_daily"], merged["tagged_error"] = {}, tagged["error"]
        return merged
    merged = {**stored, **{k: v for k, v in fresh.items() if k not in _MERGED}}
    merged.pop("tagged_error", None)
    merged["monthly"] = {**stored.get("monthly", {}), **fresh["monthly"]}
    merged["daily"] = {**stored.get("daily", {}), **fresh["daily"]}
    old_tagged = stored.get("tagged_daily") or {}
    if "error" in old_tagged:  # files written before errors were kept apart
        old_tagged = {}
    tagged = fresh.get("tagged_daily")
    if tagged is None:
        merged["tagged_daily"] = None
    elif "error" in tagged:
        merged["tagged_daily"], merged["tagged_error"] = old_tagged, tagged["error"]
    else:
        merged["tagged_daily"] = {**old_tagged, **tagged}
    return dict(sorted(merged.items()))
