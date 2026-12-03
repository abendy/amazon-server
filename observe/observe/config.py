"""Loads the dashboard's local config: which AWS profile, sites, instance and databases to read."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

# Cost Explorer services that hold only FYC resources. The account holds other clients' work
# too, so services such as AWS WAF and Route 53 are shown as shared.
DEFAULT_FYC_SERVICES = ("Amazon Lightsail", "CloudFront Flat-Rate Plans")
# Services shared with other clients, where FYC's part is found by a cost-allocation tag.
DEFAULT_TAGGED_SERVICES = ("AWS WAF", "Amazon Route 53")


@dataclass(frozen=True)
class Site:
    """One public site: its CloudFront distribution, web ACL and access-log group."""

    key: str
    label: str
    distribution_id: str
    web_acl: str
    access_log_group: str


@dataclass(frozen=True)
class Database:
    """One Lightsail managed database."""

    name: str
    label: str


@dataclass(frozen=True)
class Upload:
    """Where reports go for the sites to show: a private S3 bucket, written with its own key."""

    profile: str
    bucket: str
    region: str
    prefix: str = "observe/"


@dataclass(frozen=True)
class Config:
    """Everything a collect or build run needs."""

    profile: str
    data_dir: Path
    edge_region: str
    lightsail_region: str
    instance_name: str
    instance_label: str
    sites: tuple[Site, ...]
    databases: tuple[Database, ...]
    fyc_services: tuple[str, ...] = DEFAULT_FYC_SERVICES
    tagged_services: tuple[str, ...] = DEFAULT_TAGGED_SERVICES
    cost_tag: tuple[str, str] | None = None
    upload: Upload | None = None


def load(path: Path) -> Config:
    """Reads and checks a config file.

    Args:
        path: The JSON config file (see config.example.json).

    Returns:
        The parsed config.

    Raises:
        ValueError: The file is missing a field, or data_dir is not absolute.
    """
    raw = json.loads(path.read_text())
    try:
        data_dir = Path(raw["data_dir"])
        if not data_dir.is_absolute():
            raise ValueError(f"data_dir must be an absolute path: {data_dir}")
        return Config(
            profile=raw["profile"],
            data_dir=data_dir,
            edge_region=raw.get("edge_region", "us-east-1"),
            lightsail_region=raw["lightsail_region"],
            instance_name=raw["instance"]["name"],
            instance_label=raw["instance"]["label"],
            sites=tuple(Site(**site) for site in raw["sites"]),
            databases=tuple(Database(**db) for db in raw["databases"]),
            fyc_services=tuple(raw.get("fyc_services", DEFAULT_FYC_SERVICES)),
            tagged_services=tuple(raw.get("tagged_services", DEFAULT_TAGGED_SERVICES)),
            cost_tag=(raw["cost_tag"]["key"], raw["cost_tag"]["value"])
            if "cost_tag" in raw
            else None,
            upload=Upload(**raw["upload"]) if "upload" in raw else None,
        )
    except KeyError as missing:
        raise ValueError(f"config is missing {missing}") from None
