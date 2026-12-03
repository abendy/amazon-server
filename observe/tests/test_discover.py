"""Writing the config from what a fake account holds."""

import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from observe import cli, config, discover
from observe.aws import Aws

PLANS = {
    "subscriptionSummaries": [
        {
            "planFamily": "CloudFront",
            "planTier": "PRO",
            "status": "ACTIVE",
            "resourceArns": [
                "arn:aws:cloudfront::111122223333:distribution/DISTG",
                "arn:aws:wafv2:us-east-1:111122223333:global/webacl/fyc-guilds/abc",
                "arn:aws:route53:::hostedzone/ZONEG",
            ],
        },
        {
            "planFamily": "CloudFront",
            "planTier": "PRO",
            "status": "ACTIVE",
            "resourceArns": [
                "arn:aws:cloudfront::111122223333:distribution/DISTA",
                "arn:aws:wafv2:us-east-1:111122223333:global/webacl/fyc-awards/def",
            ],
        },
        {
            "planFamily": "CloudFront",
            "planTier": "PRO",
            "status": "ACTIVE",
            "resourceArns": [
                "arn:aws:cloudfront::111122223333:distribution/OTHER",
                "arn:aws:wafv2:us-east-1:111122223333:global/webacl/another-client/ghi",
            ],
        },
    ]
}
INSTANCES = {
    "instances": [
        {
            "name": "fyc-staging",
            "tags": [
                {"key": "System", "value": "amazon-fyc"},
                {"key": "Environment", "value": "staging"},
            ],
        },
        {
            "name": "fyc-production",
            "tags": [
                {"key": "System", "value": "amazon-fyc"},
                {"key": "Environment", "value": "production"},
            ],
        },
        {"name": "untagged"},
    ]
}
DATABASES = {
    "relationalDatabases": [
        {"name": "AmazonStudiosGUILDSDb_20260901"},
        {"name": "AmazonStudios_RSVPDb"},
    ]
}
LOG_GROUPS = {
    "logGroups": [{"logGroupName": "fyc-guilds-access"}, {"logGroupName": "fyc-awards-access"}]
}
BUCKETS = {
    "Buckets": [
        {"Name": "reports-111122223333-us-west-2-an", "BucketRegion": "us-west-2"},
        {"Name": "untagged-111122223333-us-west-2-an", "BucketRegion": "us-west-2"},
        {"Name": "global-name-bucket", "BucketRegion": "us-east-1"},
    ]
}


class FakeAccount:
    """Answers the read calls init makes; buckets=False stands for a policy without S3."""

    def __init__(self, buckets: bool = True):
        self.buckets = buckets
        self.calls: list[list[str]] = []

    def __call__(self, args):
        self.calls.append(list(args))
        command = args[1:3]
        if command == ["pricing-plan-manager", "list-subscriptions"]:
            return json.dumps(PLANS)
        if command == ["logs", "describe-log-groups"]:
            return json.dumps(LOG_GROUPS)
        if command == ["lightsail", "get-instances"]:
            return json.dumps(INSTANCES)
        if command == ["lightsail", "get-relational-databases"]:
            return json.dumps(DATABASES)
        if command == ["s3api", "list-buckets"]:
            if not self.buckets:
                raise RuntimeError("aws s3api list-buckets failed: AccessDenied")
            return json.dumps(BUCKETS)
        if command == ["s3api", "get-bucket-tagging"]:
            name = args[args.index("--bucket") + 1]
            if name.startswith("untagged"):
                raise RuntimeError("aws s3api get-bucket-tagging failed: NoSuchTagSet")
            return json.dumps({"TagSet": [{"Key": "purpose", "Value": "observe-reports"}]})
        raise AssertionError(f"unexpected call {args}")


class DiscoverTest(unittest.TestCase):
    def test_finds_every_name(self):
        account = FakeAccount()
        cfg, notes = discover.build(Aws("read", account), "/data", "us-east-1", "us-west-2")
        self.assertEqual(notes, [])
        self.assertEqual(
            cfg["instance"], {"name": "fyc-production", "label": "Production instance"}
        )
        self.assertEqual(
            cfg["sites"],
            [
                {
                    "key": "awards",
                    "label": "Awards",
                    "distribution_id": "DISTA",
                    "web_acl": "fyc-awards",
                    "access_log_group": "fyc-awards-access",
                },
                {
                    "key": "guilds",
                    "label": "Guilds",
                    "distribution_id": "DISTG",
                    "web_acl": "fyc-guilds",
                    "access_log_group": "fyc-guilds-access",
                },
            ],
        )
        self.assertEqual([db["label"] for db in cfg["databases"]], ["Guilds", "RSVP"])
        self.assertEqual(
            cfg["upload"],
            {
                "profile": "amazon-observability-reports-write",
                "bucket": "reports-111122223333-us-west-2-an",
                "region": "us-west-2",
                "prefix": "observe/",
            },
        )
        tagged = [c for c in account.calls if c[2] == "get-bucket-tagging"]
        self.assertEqual(len(tagged), 2, "only account Regional buckets are asked for tags")

    def test_keeps_the_old_configs_choices(self):
        old = {
            "data_dir": "/data",
            "instance": {"name": "renamed", "label": "Prod box"},
            "sites": [{"key": "awards", "label": "AMPAS"}],
            "databases": [{"name": "AmazonStudiosGUILDSDb_20260901", "label": "Guilds"}],
            "cost_tag": {"key": "client", "value": "fyc"},
            "fyc_services": ["Amazon Lightsail"],
        }
        cfg, _ = discover.build(Aws("read", FakeAccount()), "/data", "us-east-1", "us-west-2", old)
        self.assertEqual(cfg["instance"], {"name": "fyc-production", "label": "Prod box"})
        self.assertEqual([s["label"] for s in cfg["sites"]], ["AMPAS", "Guilds"])
        self.assertEqual([db["label"] for db in cfg["databases"]], ["Guilds", "RSVP"])
        self.assertEqual(cfg["cost_tag"], {"key": "client", "value": "fyc"})
        self.assertEqual(cfg["fyc_services"], ["Amazon Lightsail"])

    def test_no_bucket_access_leaves_upload_out_or_kept(self):
        aws = Aws("read", FakeAccount(buckets=False))
        cfg, notes = discover.build(aws, "/data", "us-east-1", "us-west-2")
        self.assertNotIn("upload", cfg)
        self.assertIn("upload left out: can't list buckets", notes[0])
        upload = {"profile": "p", "bucket": "b", "region": "r", "prefix": "observe/"}
        cfg, notes = discover.build(aws, "/data", "us-east-1", "us-west-2", {"upload": upload})
        self.assertEqual(cfg["upload"], upload)
        self.assertIn("upload kept", notes[0])

    def test_one_production_instance_only(self):
        account = FakeAccount()
        twice = {"instances": INSTANCES["instances"] + [INSTANCES["instances"][1]]}
        original = account.__call__

        def answer(args):
            if args[1:3] == ["lightsail", "get-instances"]:
                return json.dumps(twice)
            return original(args)

        with self.assertRaises(discover.NotFound):
            discover.instance(Aws("read", answer), "us-west-2")

    def test_database_labels(self):
        self.assertEqual(discover.database_label("AmazonStudiosAMPASDb_20260901"), "AMPAS")
        self.assertEqual(discover.database_label("AmazonStudios_RSVPDb"), "RSVP")
        self.assertEqual(discover.database_label("other"), "other")


class InitCommandTest(unittest.TestCase):
    def test_writes_a_config_that_loads(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            data = Path(tmp) / "data"
            out = StringIO()
            original = discover.build

            def fake_build(aws, *rest):
                return original(Aws("read", FakeAccount()), *rest)

            discover.build = fake_build
            try:
                with redirect_stdout(out):
                    status = cli.main(["init", "--config", str(path), "--data-dir", str(data)])
                    again = cli.main(["init", "--config", str(path)])
            finally:
                discover.build = original
            self.assertEqual((status, again), (0, 0))
            loaded = config.load(path)
            self.assertEqual(loaded.data_dir, data)
            self.assertEqual(loaded.cost_tag, ("project", "amazon-fyc"))
            self.assertTrue(data.is_dir())

    def test_needs_an_absolute_data_dir(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(StringIO()):
            path = Path(tmp) / "config.json"
            self.assertEqual(cli.main(["init", "--config", str(path)]), 1)
            self.assertEqual(cli.main(["init", "--config", str(path), "--data-dir", "rel"]), 1)
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
