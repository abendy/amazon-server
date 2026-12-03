"""The one AWS write: copying the page and the weekly reports to the private report bucket.

It uses the upload profile, not the read profile, so the collect step stays read-only.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .aws import Runner, cli_runner
from .config import Upload

KINDS = {".html": "text/html; charset=utf-8", ".json": "application/json"}
SENT = "uploaded.json"


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def upload(target: Upload, data_dir: Path, runner: Runner = cli_runner) -> list[str]:
    """Puts the reports that changed, then the daily page and latest.json, in the bucket.

    The upload key may only put objects: it can't list or read the bucket. So each file goes
    up by name with `s3 cp`, and uploaded.json in data_dir remembers what each report held
    when it last went up, so unchanged reports aren't sent again. Reports go first, so
    latest.json never names a report the bucket doesn't hold yet. The day files stay on this
    machine: they hold full addresses.

    Args:
        target: The bucket, prefix and profile.
        data_dir: The data directory.
        runner: Runs one AWS CLI command.

    Returns:
        The bucket keys it put.
    """
    base = f"s3://{target.bucket}/{target.prefix.strip('/')}"
    common = ["--profile", target.profile, "--region", target.region, "--only-show-errors"]
    ledger = data_dir / SENT
    sent = json.loads(ledger.read_text()) if ledger.exists() else {}
    reports = data_dir / "reports"
    files = [
        (path, f"reports/{path.name}")
        for path in sorted(reports.glob("*-W*.*") if reports.is_dir() else [])
        if path.suffix in KINDS
    ]
    files += [(data_dir / "index.html", "latest.html"), (data_dir / "latest.json", "latest.json")]
    done = []
    for source, key in files:
        if not source.exists():
            continue
        digest = _digest(source)
        if key.startswith("reports/") and sent.get(key) == digest:
            continue
        runner(
            ["aws", "s3", "cp", str(source), f"{base}/{key}",
             "--content-type", KINDS[source.suffix], *common]
        )  # fmt: skip
        sent[key] = digest
        ledger.write_text(json.dumps(sent, indent=1, sort_keys=True) + "\n")
        done.append(f"{base}/{key}")
    return done
