"""Collecting days against a fake AWS CLI."""

import base64
import json
import tempfile
import unittest
from datetime import UTC, date, datetime
from pathlib import Path

from observe import collect
from observe.aws import Aws, LogsUnavailable, hour_of
from observe.config import Config, Database, Site


class FakeCli:
    """Answers each AWS CLI call from canned JSON and records what was asked."""

    def __init__(self):
        self.calls: list[list[str]] = []
        self.query = ""

    @staticmethod
    def rows(fields, values):
        names = fields[0]
        results = [
            [{"field": f, "value": v} for f, v in zip(names, row, strict=True)] for row in values
        ]
        return json.dumps({"status": "Complete", "results": results})

    def __call__(self, args):
        self.calls.append(list(args))
        service, op = args[1], args[2]
        if op == "get-metric-data":
            queries = json.loads(args[args.index("--metric-data-queries") + 1])
            return json.dumps(
                {
                    "MetricDataResults": [
                        {
                            "Id": q["Id"],
                            "Timestamps": ["2026-11-25T21:00:00-05:00"],  # 02:00 UTC on the 26th
                            "Values": [5.0],
                        }
                        for q in queries
                    ]
                }
            )
        if service == "lightsail":
            stat = args[args.index("--statistics") + 1]
            key = stat[0].lower() + stat[1:]
            return json.dumps({"metricData": [{"timestamp": "2026-11-26T03:00:00Z", key: 40.0}]})
        if op == "start-query":
            self.query = args[args.index("--query-string") + 1]
            return json.dumps({"queryId": "q1"})
        if op == "list-web-acls":
            return json.dumps({"WebACLs": [{"Name": "acl-guilds", "Id": "id1"}]})
        if op == "get-web-acl":
            media = {
                "OrStatement": {
                    "Statements": [
                        {
                            "ByteMatchStatement": {
                                "SearchString": base64.b64encode(ext.encode()).decode(),
                                "FieldToMatch": {"UriPath": {}},
                                "PositionalConstraint": "ENDS_WITH",
                            }
                        }
                        for ext in (".pdf", ".mp4")
                    ]
                }
            }
            rules = [
                {"Name": "block-scanner", "Action": {"Block": {}}, "Statement": {}},
                {
                    "Name": "rate-media",
                    "Action": {"Count": {}},
                    "Statement": {
                        "RateBasedStatement": {
                            "Limit": 300,
                            "AggregateKeyType": "IP",
                            "ScopeDownStatement": media,
                        }
                    },
                },
                {
                    "Name": "rate-all",
                    "Action": {"Count": {}},
                    "Statement": {"RateBasedStatement": {"Limit": 2000, "AggregateKeyType": "IP"}},
                },
            ]
            return json.dumps({"WebACL": {"Rules": rules}})
        if op == "get-query-results" and "bin(5m)" in self.query:
            rows = [("198.51.100.7", "2026-11-26 04:05:00.000", "250"),
                    ("198.51.100.7", "2026-11-26 09:00:00.000", "90"),
                    ("203.0.113.9", "2026-11-26 05:10:00.000", "40")]  # fmt: skip
            return self.rows([("ip", "window", "n")], rows)
        if op == "get-query-results" and "bin(1m)" in self.query:
            minutes = [
                ("198.51.100.7", f"2026-11-26 04:{m:02d}:00.000", "50") for m in range(5, 10)
            ]
            minutes += [("198.51.100.7", "2026-11-26 04:10:00.000", "30"),
                        ("203.0.113.9", "2026-11-26 05:10:00.000", "40")]  # fmt: skip
            return self.rows([("ip", "minute", "n")], minutes)
        if op == "get-query-results" and self.query == collect.TITLE_ASSETS_QUERY:
            art = "/app/uploads/IPR_KEY_ART.jpg"
            rows = [("i-play-rocky", art, "20", "2.0E7"),
                    ("i-play-rocky", "/app/uploads/trailer.mp4", "3", "9.0E7"),
                    ("project-hail-mary", art, "5", "5.0E6")]  # fmt: skip
            return self.rows([("title", "path", "n", "bytes")], rows)
        if op == "get-query-results" and "`c-ip` in" in self.query:
            return self.rows([("ip", "ua", "n")], [("198.51.100.7", "curl/8.0", "300")])
        if op == "get-query-results" and self.query == collect.ERRORS_QUERY:
            return self.rows([("path", "n")], [("/favicon.ico", "12")])
        if op == "get-query-results" and self.query == collect.HEAVY_QUERY:
            return self.rows([("path", "bytes", "n")], [("/a.jpg", "1.2E7", "10")])
        if op == "get-query-results" and self.query == collect.MIX_QUERY:
            rows = [("0", "50"), ("2", "300"), ("17", "9"), ("12", "4")]
            return json.dumps(
                {
                    "status": "Complete",
                    "results": [
                        [{"field": "flags", "value": f}, {"field": "n", "value": n}]
                        for f, n in rows
                    ],
                }
            )
        if op == "get-query-results" and self.query == collect.PAGES_QUERY:
            rows = [("i-play-rocky", "1", "40"), ("i-play-rocky", "0", "10"), (None, "0", "5")]
            results = []
            for title, meta, n in rows:
                row = [{"field": "from_meta", "value": meta}, {"field": "n", "value": n}]
                if title:
                    row.insert(0, {"field": "title", "value": title})
                results.append(row)
            return json.dumps({"status": "Complete", "results": results})
        if op == "get-query-results":
            return json.dumps(
                {
                    "status": "Complete",
                    "results": [
                        [
                            {"field": "hour", "value": "2026-11-26 04:00:00.000"},
                            {"field": "result", "value": "Miss"},
                            {"field": "n", "value": "7"},
                        ],
                        [
                            {"field": "hour", "value": "2026-11-26 04:00:00.000"},
                            {"field": "result", "value": "Hit"},
                            {"field": "n", "value": "90"},
                        ],
                    ],
                }
            )
        if op == "list-subscriptions":
            return json.dumps(
                {
                    "subscriptionSummaries": [
                        {
                            "planFamily": "CloudFront",
                            "planTier": "PRO",
                            "status": "ACTIVE",
                            "resourceArns": ["arn:aws:cloudfront::1:distribution/DIST1"],
                            "createdAt": "2026-11-25T09:29:12+00:00",
                        }
                    ]
                }
            )
        raise AssertionError(f"unexpected call {args}")


def config(data_dir: Path) -> Config:
    return Config(
        profile="test",
        data_dir=data_dir,
        edge_region="us-east-1",
        lightsail_region="us-west-2",
        instance_name="web",
        instance_label="Web",
        sites=(Site("guilds", "Guilds", "DIST1", "acl-guilds", "guilds-access"),),
        databases=(Database("db1", "Guilds"),),
    )


class Collect(unittest.TestCase):
    def test_day_record_and_completeness(self):
        with tempfile.TemporaryDirectory() as tmp:
            cli = FakeCli()
            cfg = config(Path(tmp))
            now = datetime(2026, 11, 27, 1, tzinfo=UTC)
            read = collect.run(Aws("test", cli, poll_seconds=0), cfg, date(2026, 11, 26), now)
            self.assertEqual(read, [date(2026, 11, 26), date(2026, 11, 27)])

            day = json.loads((Path(tmp) / "days" / "2026-11-26.json").read_text())
            self.assertFalse(day["complete"])  # settles at 02:00 on the 27th
            self.assertEqual(day["sites"]["guilds"]["allowed"][2], 5.0)
            self.assertIsNone(day["sites"]["guilds"]["allowed"][3])
            self.assertEqual(day["sites"]["guilds"]["origin_fetches"][4], 7)
            self.assertEqual(day["instance"]["cpu_max"][3], 40.0)
            self.assertEqual(day["databases"]["db1"]["connections_max"][3], 40.0)
            self.assertEqual(
                day["sites"]["guilds"]["mix"],
                {"meta": 300, "browsers": 50, "search": 4, "bots": 0, "scanners": 0, "blocked": 9},
            )
            pages = day["sites"]["guilds"]["pages"]
            self.assertEqual((pages["total"], pages["meta"]), (55, 40))
            self.assertEqual(pages["titles"]["i-play-rocky"], {"views": 50, "meta": 40})
            self.assertEqual(day["version"], collect.VERSION)
            rate = day["sites"]["guilds"]["rate"]
            self.assertEqual(set(rate), {"rate-media", "rate-all"})
            top = rate["rate-all"]["top"]
            self.assertEqual([t["peak"] for t in top], [250, 40])  # one row per address
            self.assertEqual(top[0]["upper"], 280)  # the sixth minute's 30 may belong to it
            self.assertEqual(top[0]["aligned"], 250)
            self.assertEqual(top[0]["at"], "2026-11-26T04:05:00+00:00")
            self.assertEqual(top[0]["ua"], "curl/8.0")
            self.assertEqual(rate["rate-media"]["limit"], 300)
            self.assertEqual(day["sites"]["guilds"]["errors"], [{"path": "/favicon.ico", "n": 12}])
            self.assertEqual(day["sites"]["guilds"]["heavy"][0]["bytes"], 12_000_000)
            assets = day["sites"]["guilds"]["title_assets"]["i-play-rocky"]
            self.assertEqual((assets["requests"], assets["bytes"]), (23, 110_000_000))
            self.assertEqual(assets["assets"][0]["kind"], "video")  # biggest first
            self.assertEqual(day["sites"]["guilds"]["logs"], "read")
            self.assertEqual(day["covered_until"], "2026-11-27T00:00:00+00:00")
            media_query = [c for c in cli.calls if "start-query" in c and ".pdf" in " ".join(c)]
            self.assertTrue(media_query)
            rules = json.loads((Path(tmp) / "rules.json").read_text())
            self.assertEqual(rules["guilds"][0]["endings"], [".pdf", ".mp4"])

            plans = json.loads((Path(tmp) / "plans.json").read_text())
            self.assertEqual(plans[0]["distribution_id"], "DIST1")
            self.assertTrue(all("--profile" in call for call in cli.calls))

    def test_complete_days_are_not_read_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = config(Path(tmp))
            first = collect.run(
                Aws("test", FakeCli(), poll_seconds=0),
                cfg,
                date(2026, 11, 26),
                datetime(2026, 11, 27, 3, tzinfo=UTC),
            )
            again = collect.run(
                Aws("test", FakeCli(), poll_seconds=0),
                cfg,
                date(2026, 11, 26),
                datetime(2026, 11, 27, 4, tzinfo=UTC),
            )
            self.assertEqual(first, [date(2026, 11, 26), date(2026, 11, 27)])
            self.assertEqual(again, [date(2026, 11, 27)])

    def test_expired_logs_keep_the_stored_traffic(self):
        old = {
            "sites": {
                "guilds": {
                    "logs": "read",
                    "mix": {"meta": 10},
                    "pages": {"total": 10, "meta": 4, "titles": {"a": {"views": 10, "meta": 4}}},
                    "rate": {"r": {"limit": 300, "top": []}},
                    "errors": [{"path": "/x", "n": 1}],
                    "heavy": [],
                    "origin_fetches": [1] * 24,
                }
            },
            "instance": {"cpu_max": [1.0] * 24, "burst_min": [99.0] * 24},
            "databases": {},
        }
        fresh = {
            "sites": {"guilds": {"logs": "unavailable", "allowed": [None] * 24}},
            "instance": {"cpu_max": [None] * 24, "burst_min": [None] * 24},
            "databases": {},
        }
        kept = collect.keep_old_data(fresh, old)
        site = kept["sites"]["guilds"]
        self.assertEqual(site["logs"], "kept")
        never_read = {"sites": {"guilds": {"mix": {"meta": 0}, "pages": {"total": 0}}}}
        empty = {
            "sites": {"guilds": {"logs": "unavailable"}},
            **{k: fresh[k] for k in ("instance", "databases")},
        }
        self.assertNotIn("mix", collect.keep_old_data(empty, never_read)["sites"]["guilds"])
        self.assertEqual(site["pages"]["titles"]["a"]["views"], 10)
        self.assertEqual(site["mix"], {"meta": 10})
        self.assertEqual(site["origin_fetches"][0], 1)

    def test_old_format_day_past_retention_is_reread_without_loss(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = config(Path(tmp))
            (Path(tmp) / "days").mkdir()
            old = {
                "version": 1,
                "day": "2026-10-01",
                "complete": True,
                "collected_at": "2026-10-02T03:00:00+00:00",
                "sites": {"guilds": {"mix": {"meta": 7}, "pages": {"total": 3, "titles": {}}}},
                "instance": {"cpu_max": [5.0] * 24, "burst_min": [100.0] * 24},
                "databases": {"db1": {"cpu_max": [1.0] * 24, "connections_max": [2.0] * 24}},
            }
            path = Path(tmp) / "days" / "2026-10-01.json"
            path.write_text(json.dumps(old))

            class Expired(FakeCli):
                def __call__(self, args):
                    if args[2] == "start-query":
                        raise RuntimeError(
                            "Query's end date and time is either before the log groups "
                            "creation time or exceeds the log groups log retention settings"
                        )
                    if args[1] == "lightsail":
                        return json.dumps({"metricData": []})
                    return super().__call__(args)

            now = datetime(2026, 11, 28, tzinfo=UTC)
            read = collect.run(Aws("t", Expired(), poll_seconds=0), cfg, date(2026, 10, 1), now)
            self.assertIn(date(2026, 10, 1), read)
            day = json.loads(path.read_text())
            self.assertEqual(day["version"], collect.VERSION)
            self.assertEqual(day["sites"]["guilds"]["mix"], {"meta": 7})
            self.assertEqual(day["sites"]["guilds"]["pages"]["total"], 3)
            self.assertEqual(day["instance"]["cpu_max"][0], 5.0)

    def test_older_versions_are_read_again_and_keep_lost_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "days").mkdir()
            old = {
                "day": "2026-11-26",
                "complete": True,
                "instance": {"cpu_max": [1.0] * 24, "burst_min": [99.0] * 24},
                "databases": {"db1": {"cpu_max": [2.0] * 24, "connections_max": [3.0] * 24}},
            }
            (Path(tmp) / "days" / "2026-11-26.json").write_text(json.dumps(old))
            self.assertTrue(collect.needs_collect(Path(tmp), date(2026, 11, 26)))
            fresh = {
                "instance": {"cpu_max": [None] * 24, "burst_min": [None] * 24},
                "databases": {"db1": {"cpu_max": [None] * 24, "connections_max": [None] * 24}},
            }
            fresh["sites"] = {}
            kept = collect.keep_old_data(fresh, old)
            self.assertEqual(kept["instance"]["cpu_max"][0], 1.0)
            self.assertEqual(kept["databases"]["db1"]["connections_max"][0], 3.0)

    def test_peaks_query_scopes_to_the_rule_endings(self):
        self.assertNotIn("cs-uri-stem", collect.peaks_query(None))
        query = collect.peaks_query([".pdf", ".mp3"])
        self.assertIn(r"/(?i)(\.pdf|\.mp3)$/", query)

    def test_mix_class_precedence(self):
        self.assertEqual(collect.mix_class(0), "browsers")
        self.assertEqual(collect.mix_class(2), "meta")
        self.assertEqual(collect.mix_class(1 | 16), "blocked")
        self.assertEqual(collect.mix_class(8 | 4), "search")
        self.assertEqual(collect.mix_class(16 | 2), "scanners")


class LogsBeforeTheGroupExisted(unittest.TestCase):
    def test_raises_unavailable_not_empty(self):
        def refuse(args):
            raise RuntimeError(
                "aws logs start-query failed: Query's end date and time is either before the "
                "log groups creation time or exceeds the log groups log retention settings"
            )

        aws = Aws("test", refuse, poll_seconds=0)
        start = datetime(2026, 11, 15, tzinfo=UTC)
        with self.assertRaises(LogsUnavailable):
            aws.logs_query("us-east-1", "g", start, start, "stats count(*)")


class SlidingPeaks(unittest.TestCase):
    def test_a_burst_across_a_bin_edge_counts_whole(self):
        # 150 requests at 04:04 and 150 at 04:05 straddle the 04:05 bin edge: two half bins,
        # but one 5-minute span holds all 300.
        rows = [
            {"ip": "a", "minute": "2026-11-26 04:04:00.000", "n": "150"},
            {"ip": "a", "minute": "2026-11-26 04:05:00.000", "n": "150"},
        ]
        found = collect.sliding_peaks(rows)["a"]
        self.assertEqual(found["peak"], 300)
        self.assertEqual(found["at"], "2026-11-26T04:04:00+00:00")

    def test_upper_takes_a_sixth_minute(self):
        rows = [{"ip": "a", "minute": f"2026-11-26 04:{m:02d}:00.000", "n": "10"} for m in range(6)]
        found = collect.sliding_peaks(rows)["a"]
        self.assertEqual((found["peak"], found["upper"]), (50, 60))

    def test_asset_kind(self):
        self.assertEqual(collect.asset_kind("/a/b/Trailer.MP4"), "video")
        self.assertEqual(collect.asset_kind("/a/b/key.jpeg"), "image")
        self.assertEqual(collect.asset_kind("/a/b/"), "other")


class HourOf(unittest.TestCase):
    def test_offsets_become_utc_hours(self):
        self.assertEqual(
            hour_of("2026-11-25T19:30:00-05:00"), datetime(2026, 11, 26, 0, tzinfo=UTC)
        )
        self.assertEqual(hour_of("2026-11-26 04:00:00.000"), datetime(2026, 11, 26, 4, tzinfo=UTC))


if __name__ == "__main__":
    unittest.main()
