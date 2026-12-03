"""Cost collection, categories and the cost section."""

import json
import tempfile
import unittest
from datetime import UTC, date, datetime
from pathlib import Path

from observe import collect
from observe.aws import Aws
from observe.cost import daily_rate, dollars, section, tag_status
from observe.model import cost_category, daily_costs, month_costs, tagged_month
from tests.test_collect import config


def group(keys, amount):
    return {"Keys": keys, "Metrics": {"UnblendedCost": {"Amount": str(amount)}}}


class FakeCe:
    def __init__(self):
        self.calls = []

    def __call__(self, args):
        self.calls.append(list(args))
        if "DAILY" in args:
            return json.dumps(
                {
                    "ResultsByTime": [
                        {
                            "TimePeriod": {"Start": "2026-11-25"},
                            "Groups": [
                                group(
                                    ["Amazon Lightsail", "US-CDN:200GB-DataXfer-Out-Overage-Bytes"],
                                    28,
                                ),
                                group(["Amazon Lightsail", "USW2-BundleUsage:4GB"], 0.77),
                                group(
                                    ["CloudFront Flat-Rate Plans", "Global-CloudFrontPlan-Pro"], 5.6
                                ),
                            ],
                        }
                    ]
                }
            )
        return json.dumps(
            {
                "ResultsByTime": [
                    {
                        "TimePeriod": {"Start": "2026-11-01"},
                        "Groups": [
                            group(["Amazon Lightsail"], 378.5),
                            group(["CloudFront Flat-Rate Plans"], 5.6),
                            group(["AWS WAF"], 24.7),
                        ],
                    }
                ]
            }
        )


class Costs(unittest.TestCase):
    def test_categories(self):
        self.assertEqual(cost_category("Amazon Lightsail", "USW2-BundleUsage:4GB"), "instances")
        self.assertEqual(cost_category("Amazon Lightsail", "CDN-BundleUsage:200GB"), "cdn_bundles")
        self.assertEqual(
            cost_category("Amazon Lightsail", "EU-CDN:200GB-DataXfer-Out-Overage-Bytes"),
            "cdn_overage",
        )
        self.assertEqual(cost_category("Amazon Lightsail", "USW2-DatabaseUsage:1GB"), "databases")
        self.assertEqual(cost_category("CloudFront Flat-Rate Plans", "x"), "cloudfront")
        self.assertEqual(cost_category("Amazon Lightsail", "USW2-StaticIP"), "other")

    def test_collect_once_a_day_and_section(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = config(Path(tmp))
            fake = FakeCe()
            now = datetime(2026, 11, 28, 20, tzinfo=UTC)
            self.assertTrue(collect.collect_costs(Aws("t", fake), cfg, now))
            self.assertFalse(collect.collect_costs(Aws("t", fake), cfg, now))
            self.assertEqual(len(fake.calls), 2)
            costs = json.loads((Path(tmp) / "costs.json").read_text())

            fyc, account, _ = month_costs(costs, "2026-11")
            self.assertAlmostEqual(fyc, 384.1)
            self.assertAlmostEqual(account, 408.8)
            ((day, totals),) = daily_costs(costs)
            self.assertEqual(day, date(2026, 11, 25))
            self.assertEqual(totals["cdn_overage"], 28)

            html = section(costs, now)
            self.assertIn("$384", html)
            # Nov 25 is the only settled day ($34.37), so the other 29 run at that rate.
            self.assertIn("$34.37", html)
            self.assertIn(dollars(34.37 * 30), html)
            self.assertIn("Shared", html)

    def test_stopped_charges_leave_the_rate(self):
        recent = [
            {"instances": 1.0, "cdn_overage": 40.0},
            {"instances": 1.0, "cdn_overage": 30.0},
            {"instances": 1.0},
        ]
        self.assertAlmostEqual(daily_rate(recent), 1.0)
        self.assertIsNone(daily_rate([]))

    def test_settled_days_follow_the_read_not_the_build(self):
        costs = {
            "collected_at": "2026-11-28T20:00:00+00:00",
            "fyc_services": ["Amazon Lightsail"],
            "monthly": {"2026-11": {"Amazon Lightsail": 100.0}},
            "daily": {
                "2026-11-25": [["Amazon Lightsail", "USW2-BundleUsage:4GB", 3.0]],
                "2026-11-26": [["Amazon Lightsail", "USW2-BundleUsage:4GB", 3.0]],
                "2026-11-27": [["Amazon Lightsail", "USW2-BundleUsage:4GB", 1.0]],
                "2026-11-28": [["Amazon Lightsail", "USW2-BundleUsage:4GB", 0.2]],
            },
        }
        early = section(costs, datetime(2026, 11, 28, 21, tzinfo=UTC))
        late = section(costs, datetime(2026, 11, 30, 21, tzinfo=UTC))
        self.assertEqual(early, late)
        self.assertIn("$3.00", early)  # Nov 27 and 28 are still partial at the read

    def test_tag_states(self):
        base = {"tagged_services": ["AWS WAF"], "daily": {"2026-11-27": []}}
        self.assertFalse(tag_status({**base, "cost_tag": None})[0])
        waiting = {**base, "cost_tag": ["project", "fyc"], "tagged_daily": {"2026-11-27": []}}
        included, note = tag_status(waiting)
        self.assertFalse(included)
        self.assertIn("No cost carries the tag", note)
        tagged = {
            **base,
            "cost_tag": ["project", "fyc"],
            "tagged_daily": {"2026-11-27": [["AWS WAF", "Global-WebACLV2", 0.5]]},
        }
        self.assertTrue(tag_status(tagged)[0])
        self.assertEqual(tagged_month(tagged, "2026-11"), 0.5)
        self.assertIsNone(tagged_month(tagged, "2026-09"))  # outside the daily read

    def test_dollars(self):
        self.assertEqual(dollars(2.845), "$2.85")
        self.assertEqual(dollars(1234.4), "$1,234")

    def test_no_costs_yet(self):
        self.assertIn("No cost data yet", section(None, datetime(2026, 11, 28, tzinfo=UTC)))


if __name__ == "__main__":
    unittest.main()


class CostHistory(unittest.TestCase):
    """costs.json keeps what older reads found."""

    def stored(self):
        return {
            "collected_at": "2026-11-28T10:00:00+00:00",
            "monthly": {
                "2026-08": {"Amazon Lightsail": 90.0},
                "2026-11": {"Amazon Lightsail": 1.0},
            },
            "daily": {"2026-10-01": [["Amazon Lightsail", "USW2-BundleUsage:4GB", 3.0]]},
            "tagged_daily": {"2026-10-01": [["AWS WAF", "USE1-WebACL", 0.2]]},
        }

    def test_keeps_months_and_days_the_read_misses(self):
        fresh = {
            "collected_at": "2026-12-01T10:00:00+00:00",
            "monthly": {"2026-11": {"Amazon Lightsail": 300.0}},
            "daily": {"2026-11-30": [["Amazon Lightsail", "USW2-BundleUsage:4GB", 4.0]]},
            "tagged_daily": {"2026-11-30": [["AWS WAF", "USE1-WebACL", 0.3]]},
        }
        merged = collect.merge_costs(self.stored(), fresh)
        self.assertEqual(merged["monthly"]["2026-08"], {"Amazon Lightsail": 90.0})
        self.assertEqual(merged["monthly"]["2026-11"], {"Amazon Lightsail": 300.0})
        self.assertEqual(sorted(merged["daily"]), ["2026-10-01", "2026-11-30"])
        self.assertEqual(sorted(merged["tagged_daily"]), ["2026-10-01", "2026-11-30"])
        self.assertEqual(merged["collected_at"], fresh["collected_at"])

    def test_failed_tagged_read_keeps_days_and_marks_them_unknown(self):
        fresh = {
            "collected_at": "2026-12-01T10:00:00+00:00",
            "monthly": {},
            "daily": {},
            "tagged_daily": {"error": "AccessDenied"},
        }
        merged = collect.merge_costs(self.stored(), fresh)
        self.assertIn("2026-10-01", merged["tagged_daily"])
        self.assertEqual(merged["tagged_error"], "AccessDenied")
        self.assertIsNone(tagged_month(merged, "2026-10"))
        self.assertFalse(tag_status({**merged, "cost_tag": ["project", "amazon-fyc"]})[0])
        # The next good read clears the error.
        again = collect.merge_costs(merged, {**fresh, "tagged_daily": {}})
        self.assertNotIn("tagged_error", again)
