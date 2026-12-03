"""Read-only AWS calls, made through the AWS CLI so the tool needs no Python packages."""

from __future__ import annotations

import base64
import json
import subprocess
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

Runner = Callable[[Sequence[str]], str]


def cli_runner(args: Sequence[str]) -> str:
    """Runs one AWS CLI command and returns its stdout."""
    done = subprocess.run(list(args), capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise RuntimeError(f"{' '.join(args[:3])} failed: {done.stderr.strip()[:400]}")
    return done.stdout


def hour_of(stamp: str) -> datetime:
    """Parses an AWS timestamp (any offset) to the UTC hour it starts."""
    parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


def iso(moment: datetime) -> str:
    """Formats a UTC time the way the CLI accepts it."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class LogsUnavailable(RuntimeError):
    """The logs for a range aren't there: before the group began, or past its retention."""


def path_endings(scope: dict[str, Any] | None) -> list[str] | None:
    """Reads a rate rule's scope when it is "the path ends with one of these".

    Args:
        scope: The rule's ScopeDownStatement, or None.

    Returns:
        The lowercase endings, or None when there is no scope or it has another shape.
    """
    if not scope:
        return None
    parts = scope.get("OrStatement", {}).get("Statements", [scope])
    endings = []
    for part in parts:
        match = part.get("ByteMatchStatement")
        if (
            not match
            or match.get("PositionalConstraint") != "ENDS_WITH"
            or "UriPath" not in match.get("FieldToMatch", {})
        ):
            return None
        endings.append(base64.b64decode(match["SearchString"]).decode().lower())
    return endings


class Aws:
    """The calls the dashboard makes. Every one reads; none writes."""

    def __init__(self, profile: str, runner: Runner = cli_runner, poll_seconds: float = 1.5):
        self.profile = profile
        self.runner = runner
        self.poll_seconds = poll_seconds

    def call(self, region: str, *args: str) -> Any:
        """Runs `aws <args>` for this profile and region and parses the JSON answer."""
        out = self.runner(
            ["aws", *args, "--profile", self.profile, "--region", region, "--output", "json"]
        )
        return json.loads(out) if out.strip() else {}

    def metric_hours(
        self, region: str, queries: list[dict[str, Any]], start: datetime, end: datetime
    ) -> dict[str, dict[datetime, float]]:
        """Reads CloudWatch metrics at one-hour sums or maxima.

        Args:
            region: The metrics' region.
            queries: GetMetricData queries, each with an `Id`.
            start: First hour to read (UTC).
            end: End of the range (UTC, exclusive).

        Returns:
            For each query Id, its value per UTC hour.
        """
        found: dict[str, dict[datetime, float]] = {q["Id"]: {} for q in queries}
        token = None
        while True:
            args = [
                "cloudwatch", "get-metric-data",
                "--start-time", iso(start), "--end-time", iso(end),
                "--metric-data-queries", json.dumps(queries),
            ]  # fmt: skip
            if token:
                args += ["--next-token", token]
            page = self.call(region, *args)
            for result in page.get("MetricDataResults", []):
                for stamp, value in zip(result["Timestamps"], result["Values"], strict=True):
                    found[result["Id"]][hour_of(stamp)] = float(value)
            token = page.get("NextToken")
            if not token:
                return found

    def lightsail_hours(
        self,
        region: str,
        kind: str,
        name: str,
        metric: str,
        unit: str,
        statistic: str,
        start: datetime,
        end: datetime,
    ) -> dict[datetime, float]:
        """Reads one Lightsail instance or database metric at one-hour resolution.

        Args:
            region: The Lightsail region.
            kind: "instance" or "relational-database".
            name: The resource name.
            metric: The metric name, such as CPUUtilization.
            unit: The metric's unit, such as Percent.
            statistic: Maximum, Minimum or Average.
            start: First hour to read (UTC).
            end: End of the range (UTC, exclusive).

        Returns:
            The value per UTC hour.
        """
        name_flag = "--instance-name" if kind == "instance" else "--relational-database-name"
        answer = self.call(
            region, "lightsail", f"get-{kind}-metric-data", name_flag, name,
            "--metric-name", metric, "--period", "3600", "--unit", unit,
            "--statistics", statistic, "--start-time", iso(start), "--end-time", iso(end),
        )  # fmt: skip
        key = statistic[0].lower() + statistic[1:]
        return {hour_of(p["timestamp"]): float(p[key]) for p in answer.get("metricData", [])}

    def logs_query(
        self,
        region: str,
        group: str,
        start: datetime,
        end: datetime,
        query: str,
        limit: int = 10000,
    ) -> list[dict[str, str]]:
        """Runs one Logs Insights query and waits for its rows.

        Args:
            region: The log group's region.
            group: The log group name.
            start: Start of the range (UTC).
            end: End of the range (UTC).
            query: The Logs Insights query.
            limit: Most rows to return. It overrides any limit in the query.

        Raises:
            LogsUnavailable: The range is before the log group began or past its retention.
                AWS gives one error for both.

        Returns:
            One dict per row, field name to value.

        Raises:
            RuntimeError: The query failed, was cancelled, or timed out.
        """
        try:
            started = self.call(
                region, "logs", "start-query", "--log-group-name", group,
            "--start-time", str(int(start.timestamp())), "--end-time", str(int(end.timestamp())),
                "--limit", str(limit), "--query-string", query,
            )  # fmt: skip
        except RuntimeError as failed:
            if "before the log groups creation time" in str(failed):
                raise LogsUnavailable(group) from None
            raise
        query_id = started["queryId"]
        for _ in range(200):
            answer = self.call(region, "logs", "get-query-results", "--query-id", query_id)
            status = answer.get("status")
            if status == "Complete":
                return [
                    {cell["field"]: cell["value"] for cell in row if cell["field"] != "@ptr"}
                    for row in answer.get("results", [])
                ]
            if status in ("Failed", "Cancelled", "Timeout"):
                raise RuntimeError(f"logs query on {group} ended {status}")
            time.sleep(self.poll_seconds)
        raise RuntimeError(f"logs query on {group} did not finish")

    def rate_rules(self, region: str, acl_name: str) -> list[dict[str, Any]]:
        """Reads a CloudFront web ACL's rate-based rules.

        Args:
            region: The WAF region (us-east-1 for CloudFront).
            acl_name: The web ACL's name.

        Returns:
            Per rate rule: name, limit, window in seconds, action, and the path endings its
            scope covers (None when it covers every request, or when its scope isn't a list
            of path endings this tool can read).
        """
        acls = self.call(region, "wafv2", "list-web-acls", "--scope", "CLOUDFRONT")
        match = [a for a in acls.get("WebACLs", []) if a["Name"] == acl_name]
        if not match:
            return []
        acl = self.call(
            region, "wafv2", "get-web-acl", "--scope", "CLOUDFRONT",
            "--name", acl_name, "--id", match[0]["Id"],
        )  # fmt: skip
        rules = []
        for rule in acl["WebACL"].get("Rules", []):
            rate = rule.get("Statement", {}).get("RateBasedStatement")
            if not rate or rate.get("AggregateKeyType") != "IP":
                continue
            rules.append(
                {
                    "name": rule["Name"],
                    "limit": rate["Limit"],
                    "window": rate.get("EvaluationWindowSec", 300),
                    "action": next(iter(rule.get("Action", {"Count": {}}))),
                    "endings": path_endings(rate.get("ScopeDownStatement")),
                    "scoped": "ScopeDownStatement" in rate,
                }
            )
        return rules

    def plans(self, region: str) -> list[dict[str, Any]]:
        """Lists the account's CloudFront flat-rate plans with their distributions."""
        answer = self.call(region, "pricing-plan-manager", "list-subscriptions")
        plans = []
        for sub in answer.get("subscriptionSummaries", []):
            if sub.get("planFamily") != "CloudFront" or sub.get("status") != "ACTIVE":
                continue
            for arn in sub.get("resourceArns", []):
                if ":distribution/" in arn:
                    plans.append(
                        {
                            "distribution_id": arn.rsplit("/", 1)[1],
                            "tier": sub["planTier"],
                            "created_at": sub["createdAt"],
                        }
                    )
        return plans
