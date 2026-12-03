"""Command line: write the config, collect, build, both, a weekly report, or an upload."""

from __future__ import annotations

import argparse
import json
import subprocess
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from . import collect, config, discover, page, publish, report
from .aws import Aws
from .model import load_costs, load_days, observed_until

HERE = Path(__file__).resolve().parent.parent


def main(argv: list[str] | None = None) -> int:
    """Runs one command.

    Args:
        argv: Arguments; defaults to the process's own.

    Returns:
        The exit status.
    """
    parser = argparse.ArgumentParser(prog="run.py", description=__doc__)
    parser.add_argument(
        "command", choices=("init", "collect", "build", "refresh", "report", "upload")
    )
    parser.add_argument("--config", type=Path, default=HERE / "config.json")
    parser.add_argument(
        "--since",
        type=date.fromisoformat,
        help="first UTC day to collect (default: 14 days ago, as far back as Lightsail keeps)",
    )
    parser.add_argument(
        "--costs",
        action="store_true",
        help="read Cost Explorer again even if today's costs are stored ($0.01 per call)",
    )
    parser.add_argument(
        "--week",
        help="ISO week to report, such as 2026-W49 (default: the last whole week, once)",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        help="init: absolute folder for the day files and pages (default: the config's own)",
    )
    parser.add_argument(
        "--profile",
        default="amazon-observability-read",
        help="init: the read-only AWS profile that finds the config's names",
    )
    args = parser.parse_args(argv)
    if args.command == "init":
        return _init(args.config, args.data_dir, args.profile)
    cfg = config.load(args.config)
    now = datetime.now(UTC)
    if args.command in ("collect", "refresh"):
        since = args.since or (now - timedelta(days=13)).date()
        aws = Aws(cfg.profile)
        read = collect.run(aws, cfg, since, now)
        print(f"collected {len(read)} day(s): {', '.join(d.isoformat() for d in read) or 'none'}")
        costs = collect.collect_costs(aws, cfg, now, force=args.costs)
        print("collected costs" if costs else "costs already collected today")
    if args.command in ("build", "refresh"):
        out = cfg.data_dir / "index.html"
        out.write_text(page.build(cfg, now))
        observed = observed_until(load_days(cfg.data_dir)) or now
        page_info = {"built_at": now.isoformat(), "observed_until": observed.isoformat()}
        report.latest(cfg.data_dir, page=page_info)
        print(f"built {out}")
    if args.command == "report":
        return _report(cfg, now, args.week)
    if args.command == "upload":
        if cfg.upload is None:
            print("no upload set in the config")
            return 1
        for target in publish.upload(cfg.upload, cfg.data_dir):
            print(f"uploaded {target}")
    return 0


def _init(path: Path, data_dir: Path | None, profile: str) -> int:
    """Writes the config from what the read profile finds, keeping the old config's choices."""
    old = json.loads(path.read_text()) if path.exists() else {}
    folder = data_dir or (Path(old["data_dir"]) if "data_dir" in old else None)
    if folder is None or not folder.is_absolute():
        print("init needs --data-dir with an absolute path")
        return 1
    try:
        cfg, notes = discover.build(
            Aws(profile),
            str(folder),
            old.get("edge_region", "us-east-1"),
            old.get("lightsail_region", "us-west-2"),
            old,
        )
    except (discover.NotFound, RuntimeError) as failed:
        print(f"init stopped: {failed}")
        return 1
    folder.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg, indent=2) + "\n")
    config.load(path)
    print(f"wrote {path}")
    print(f"instance: {cfg['instance']['name']}")
    for site in cfg["sites"]:
        print(f"site {site['key']}: {site['distribution_id']}, {site['web_acl']}")
    print(f"databases: {', '.join(db['name'] for db in cfg['databases'])}")
    if "upload" in cfg:
        print(f"upload: {cfg['upload']['bucket']} ({cfg['upload']['region']})")
    for note in notes:
        print(note)
    return 0


def _code() -> str:
    """The Git commit this code runs from, with -dirty for local changes, or unknown."""
    try:
        sha = subprocess.run(
            ["git", "-C", str(HERE), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()  # fmt: skip
        dirty = subprocess.run(
            ["git", "-C", str(HERE), "status", "--porcelain", "--", "observe"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()  # fmt: skip
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return f"{sha}-dirty" if dirty else sha


def _report(cfg: config.Config, now: datetime, asked: str | None) -> int:
    """Builds one weekly report: its snapshot, its page, and latest.json's entry for it.

    Without a week named, it reports the last whole week once; naming a week rebuilds it.
    """
    days = load_days(cfg.data_dir)
    observed = observed_until(days)
    week = asked or (report.last_whole_week(observed) if observed else None)
    if week is None:
        print("no whole week stored yet")
        return 0
    reports = cfg.data_dir / "reports"
    reports.mkdir(exist_ok=True)
    stored = reports / f"{week}.json"
    if stored.exists() and asked is None:
        print(f"{week} already reported")
        return 0
    costs = load_costs(cfg.data_dir)
    plans = {p["distribution_id"]: p for p in json.loads((cfg.data_dir / "plans.json").read_text())}
    code = _code()
    current = report.snapshot(cfg, days, costs, plans, week, now, code)
    previous = report.stored_before(reports, week)
    again = (
        report.snapshot(cfg, days, costs, plans, previous["week"], now, code) if previous else None
    )
    moves, note = report.moved(current, previous, again)
    top = report.summary(current, previous, moves, note)
    html = page.build(cfg, now, until=report.week_days(week)[-1], before=top)
    stored.write_text(json.dumps(current, indent=1) + "\n")
    (reports / f"{week}.html").write_text(html)
    report.latest(cfg.data_dir, report=report.report_info(current, moves, note))
    print(f"reported {week}: {len(moves)} moved")
    return 0
