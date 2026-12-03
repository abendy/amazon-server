"""Finds the config's AWS names with the read profile, so no ID is written down by hand."""

from __future__ import annotations

import re
from typing import Any

from .aws import Aws

UPLOAD_PROFILE = "amazon-observability-reports-write"
DEFAULT_COST_TAG = {"key": "project", "value": "amazon-fyc"}
# The instance the dashboard watches carries these Lightsail tags (set by Terraform).
INSTANCE_TAGS = {"System": "amazon-fyc", "Environment": "production"}
# Each site's web ACL is named fyc-<site key>, and its access-log group fyc-<site key>-access.
SITE_ACL = re.compile(r"^fyc-([a-z0-9]+)$")
# The report bucket carries this tag. It sits in the account Regional namespace (name ends -an).
BUCKET_TAG = ("purpose", "observe-reports")


class NotFound(RuntimeError):
    """A value the config needs isn't in the account, or isn't there exactly once."""


def _tags(raw: list[dict[str, str]] | None) -> dict[str, str]:
    """Turns an AWS tag list (either key spelling) into a dict."""
    out = {}
    for tag in raw or []:
        key = tag.get("key", tag.get("Key"))
        if key is not None:
            out[key] = tag.get("value", tag.get("Value", ""))
    return out


def instance(aws: Aws, region: str) -> str:
    """The production Lightsail instance's name, found by its tags."""
    found = [
        i["name"]
        for i in aws.call(region, "lightsail", "get-instances").get("instances", [])
        if INSTANCE_TAGS.items() <= _tags(i.get("tags")).items()
    ]
    if len(found) != 1:
        wanted = ", ".join(f"{k}={v}" for k, v in INSTANCE_TAGS.items())
        raise NotFound(f"expected one Lightsail instance tagged {wanted}, found {len(found)}")
    return found[0]


def database_label(name: str) -> str:
    """A short label from a database name: AmazonStudiosGUILDSDb_20260901 becomes GUILDS."""
    label = re.sub(r"^AmazonStudios_?", "", name)
    label = re.sub(r"_?Db(_\d+)?$", "", label)
    return label.strip("_") or name


def databases(aws: Aws, region: str) -> list[dict[str, str]]:
    """Every Lightsail managed database in the region, labelled from its name."""
    answer = aws.call(region, "lightsail", "get-relational-databases")
    names = sorted(db["name"] for db in answer.get("relationalDatabases", []))
    return [{"name": name, "label": database_label(name)} for name in names]


def sites(aws: Aws, region: str) -> list[dict[str, str]]:
    """Each site that has a CloudFront flat-rate plan, with its distribution, ACL and logs.

    A plan names its distribution and web ACL together. Sites are the plans whose ACL is
    named fyc-<key>; plans for other ACLs are left out.
    """
    answer = aws.call(region, "pricing-plan-manager", "list-subscriptions")
    groups = aws.call(region, "logs", "describe-log-groups", "--log-group-name-prefix", "fyc-")
    log_groups = {g["logGroupName"] for g in groups.get("logGroups", [])}
    found = []
    for sub in answer.get("subscriptionSummaries", []):
        if sub.get("planFamily") != "CloudFront" or sub.get("status") != "ACTIVE":
            continue
        arns = sub.get("resourceArns", [])
        dists = [a.rsplit("/", 1)[1] for a in arns if ":distribution/" in a]
        acls = [a.split("/webacl/", 1)[1].split("/", 1)[0] for a in arns if "/webacl/" in a]
        keys = [m.group(1) for m in map(SITE_ACL.match, acls) if m]
        if len(dists) != 1 or len(keys) != 1:
            continue
        key = keys[0]
        group = f"fyc-{key}-access"
        if group not in log_groups:
            raise NotFound(f"site {key} has no access-log group {group} in {region}")
        found.append(
            {
                "key": key,
                "label": key.title(),
                "distribution_id": dists[0],
                "web_acl": f"fyc-{key}",
                "access_log_group": group,
            }
        )
    if not found:
        raise NotFound("no active CloudFront plan has an fyc-<site> web ACL")
    return sorted(found, key=lambda s: s["key"])


def bucket(aws: Aws, region: str) -> dict[str, str]:
    """The report bucket's name and region, found by its tag.

    Raises:
        NotFound: The profile can't list buckets or read their tags, or not exactly one
            account Regional bucket carries the tag.
    """
    try:
        answer = aws.call(region, "s3api", "list-buckets")
    except RuntimeError as failed:
        raise NotFound(f"can't list buckets: {failed}") from None
    found = []
    for entry in answer.get("Buckets", []):
        name = entry["Name"]
        if not name.endswith("-an"):
            continue
        where = entry.get("BucketRegion") or region
        try:
            tags = aws.call(where, "s3api", "get-bucket-tagging", "--bucket", name)
        except RuntimeError as failed:
            if "NoSuchTagSet" in str(failed):
                continue
            raise NotFound(f"can't read bucket tags: {failed}") from None
        if _tags(tags.get("TagSet")).get(BUCKET_TAG[0]) == BUCKET_TAG[1]:
            found.append({"bucket": name, "region": where})
    if len(found) != 1:
        raise NotFound(f"expected one bucket tagged {'='.join(BUCKET_TAG)}, found {len(found)}")
    return found[0]


def build(
    aws: Aws,
    data_dir: str,
    edge_region: str,
    lightsail_region: str,
    old: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Builds a config from what the account holds, keeping an old config's own choices.

    The AWS names are always read fresh. Labels, data_dir and the optional settings come from
    the old config when it has them.

    Args:
        aws: The read profile's client.
        data_dir: The absolute data folder.
        edge_region: CloudFront's region for metrics, logs and WAF (us-east-1).
        lightsail_region: The instance's and databases' region.
        old: The config this replaces, if any.

    Returns:
        The config, and notes on anything left out.
    """
    old = old or {}
    notes = []
    old_sites = {s["key"]: s for s in old.get("sites", [])}
    old_dbs = {d["name"]: d for d in old.get("databases", [])}
    found_sites = sites(aws, edge_region)
    for site in found_sites:
        site["label"] = old_sites.get(site["key"], site)["label"]
    site_labels = {s["key"]: s["label"] for s in found_sites}
    found_dbs = databases(aws, lightsail_region)
    for db in found_dbs:
        db["label"] = site_labels.get(db["label"].lower(), db["label"])
        db["label"] = old_dbs.get(db["name"], db)["label"]
    cfg: dict[str, Any] = {
        "profile": aws.profile,
        "data_dir": data_dir,
        "edge_region": edge_region,
        "lightsail_region": lightsail_region,
        "instance": {
            "name": instance(aws, lightsail_region),
            "label": old.get("instance", {}).get("label", "Production instance"),
        },
        "sites": found_sites,
        "databases": found_dbs,
        "cost_tag": old.get("cost_tag", DEFAULT_COST_TAG),
    }
    for optional in ("fyc_services", "tagged_services"):
        if optional in old:
            cfg[optional] = old[optional]
    try:
        place = bucket(aws, lightsail_region)
    except NotFound as missing:
        if "upload" in old:
            cfg["upload"] = old["upload"]
            notes.append(f"upload kept from the old config: {missing}")
        else:
            notes.append(f"upload left out: {missing}")
    else:
        prefix = old.get("upload", {}).get("prefix", "observe/")
        cfg["upload"] = {"profile": UPLOAD_PROFILE, **place, "prefix": prefix}
    return cfg, notes
