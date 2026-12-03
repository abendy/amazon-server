"""Regression cases: rate bounds, full file totals, tagged service rows, midnight coverage."""

import json
import tempfile
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from observe import collect
from observe.aws import LogsUnavailable
from observe.cost import _service_table
from observe.model import Peak, RuleWatch, month_costs, rate_watch, top_titles
from observe.page import build
from observe.traffic import _assets_table
from observe.watch import _rule_table, _verdict
from tests.test_collect import config
from tests.test_page import tile, write_days

CLEAR = "No address came within 20% of the limit."
MIDNIGHT = "2026-11-26T00:00:00+00:00"


def rate_day(day: date, hits: list[dict], others: int | None = 0, lead: bool = True) -> dict:
    start = datetime(day.year, day.month, day.day, tzinfo=UTC)
    rule = {"limit": 300, "top": hits, "partial": False}
    if others is not None:
        rule["others_max"] = others
    rule["from"] = (start - timedelta(minutes=5) if lead else start).isoformat()
    return {"sites": {"guilds": {"rate": {"rate-media": rule}}}}


def hit(peak: int, upper: int | None, at: str = MIDNIGHT) -> dict:
    found = {"ip": "198.51.100.7", "ua": "", "peak": peak, "at": at}
    if upper is not None:
        found["upper"] = upper
    return found


class RateBounds(unittest.TestCase):
    def test_highest_bound_survives_across_days(self):
        days = {
            date(2026, 11, 26): rate_day(date(2026, 11, 26), [hit(235, 235)]),
            date(2026, 11, 27): rate_day(date(2026, 11, 27), [hit(230, 310)]),
        }
        (rule,) = rate_watch(days, "guilds", date(2026, 11, 27), span=2)
        self.assertEqual((rule.peaks[0].peak, rule.peaks[0].upper), (235, 310))
        verdict = _verdict(rule)
        self.assertIn("could have", verdict)
        self.assertNotIn(CLEAR, verdict)

    def test_clear_only_when_every_address_and_window_is_covered(self):
        day = date(2026, 11, 26)
        covered = rate_watch({day: rate_day(day, [hit(100, 120)], others=0)}, "guilds", day, 1)
        self.assertIn(CLEAR, _verdict(covered[0]))
        cases = {
            "legacy bound": rate_day(day, [hit(100, None)]),
            "unknown others": rate_day(day, [hit(100, 120)], others=None),
            "busy others": rate_day(day, [hit(100, 120)], others=280),
            "no midnight lead": rate_day(day, [hit(100, 120)], lead=False),
        }
        for name, record in cases.items():
            with self.subTest(name):
                (rule,) = rate_watch({day: record}, "guilds", day, 1)
                self.assertNotIn(CLEAR, _verdict(rule))

    def test_a_bound_near_the_limit_withholds_clearance(self):
        day = date(2026, 11, 26)
        (rule,) = rate_watch({day: rate_day(day, [hit(210, 250)])}, "guilds", day, 1)
        self.assertNotIn(CLEAR, _verdict(rule))

    def test_a_missing_day_is_a_gap(self):
        day = date(2026, 11, 27)
        (rule,) = rate_watch({day: rate_day(day, [hit(100, 120)])}, "guilds", day, 2)
        self.assertIn("no data for Nov 26", rule.gaps)
        self.assertNotIn(CLEAR, _verdict(rule))

    def test_a_capped_recount_speaks_only_for_the_minutes_read(self):
        day = date(2026, 11, 26)
        record = rate_day(day, [hit(10, 12)])
        record["sites"]["guilds"]["rate"]["rate-media"]["partial"] = True
        (rule,) = rate_watch({day: record}, "guilds", day, 1)
        verdict = _verdict(rule)
        self.assertIn("In the minutes read", verdict)
        self.assertNotIn("Even counting", verdict)
        self.assertNotIn(CLEAR, verdict)

    def test_highest_is_the_largest_peak_whatever_the_order(self):
        day = date(2026, 11, 26)
        hits = [hit(235, 280), {**hit(250, 250), "ip": "203.0.113.9"}]
        (rule,) = rate_watch({day: rate_day(day, hits)}, "guilds", day, 1)
        self.assertEqual(rule.peaks[0].peak, 235)  # sorted by bound
        self.assertIn("Highest: 250 in 5 whole minutes", _rule_table(rule, "Count"))

    def test_an_empty_table_names_the_days_not_read(self):
        day = date(2026, 11, 27)
        (rule,) = rate_watch({day: rate_day(day, [])}, "guilds", day, 2)
        html = _rule_table(rule, "Count")
        self.assertNotIn("No requests in range", html)
        self.assertIn("No requests on the days read. Not read: no data for Nov 26.", html)
        (full,) = rate_watch({day: rate_day(day, [])}, "guilds", day, 1)
        self.assertIn("No requests in range.", _rule_table(full, "Count"))

    def test_row_cap_withholds_clearance(self):
        at = datetime(2026, 11, 26, tzinfo=UTC)
        rule = RuleWatch(
            "r", 300, [Peak("1.2.x.x", 100, 120, at, "")], partial=True, gaps=("row cap",)
        )
        self.assertNotIn(CLEAR, _verdict(rule))
        self.assertIn("row cap", _verdict(rule))

    def test_candidates_bound_the_addresses_left_out(self):
        rows = [{"ip": f"a{i}", "n": str(100 - i)} for i in range(25)]
        picked, others = collect.candidates(rows)
        self.assertEqual(len(picked), collect.CANDIDATES)
        self.assertEqual(others, 2 * 81)  # the 20th address's bin, twice
        self.assertEqual(collect.candidates(rows[:3])[1], 0)

    def test_burst_across_midnight_counts_whole(self):
        start = datetime(2026, 11, 26, tzinfo=UTC)

        class Logs:
            def __init__(self, refuse_before=None):
                self.since = []
                self.refuse_before = refuse_before

            def logs_query(self, region, group, since, end, query, limit=10000):
                if self.refuse_before and since < self.refuse_before:
                    raise LogsUnavailable("past retention")
                self.since.append(since)
                key = "window" if "bin(5m)" in query else "minute"
                first = "23:55" if key == "window" else "23:59"
                return [
                    {"ip": "a", key: "2026-11-26 00:00:00.000", "n": "150"},
                    {"ip": "a", key: f"2026-11-25 {first}:00.000", "n": "150"},
                ]

        rule = {"limit": 300, "endings": [".mp4"]}
        logs = Logs()
        found = collect._rate_rule(logs, config(Path(".")), "g", start, start + timedelta(1), rule)
        self.assertEqual(logs.since, [start - collect.LEAD] * 2)
        self.assertEqual((found["top"][0]["peak"], found["top"][0]["upper"]), (300, 300))
        self.assertEqual(found["others_max"], 0)

        logs = Logs(refuse_before=start)
        found = collect._rate_rule(logs, config(Path(".")), "g", start, start + timedelta(1), rule)
        self.assertEqual(found["from"], start.isoformat())


class FileTotals(unittest.TestCase):
    def test_every_file_is_kept(self):
        rows = [
            {"title": "a", "path": f"/f{i}.jpg", "n": "1", "bytes": str(100 - i)} for i in range(25)
        ]
        self.assertEqual(len(collect._title_assets(rows)["a"]["assets"]), 25)

    def test_a_file_counts_the_days_it_was_small(self):
        def day(n: int, size: int, complete: bool = True) -> dict:
            site = {
                "pages": {"total": 1, "titles": {"a": {"views": 1, "meta": 0}}},
                "title_assets": {
                    "a": {
                        "requests": n,
                        "bytes": size,
                        "assets": [{"path": "/x.jpg", "n": n, "bytes": size, "kind": "image"}],
                    }
                },
            }
            if complete:
                site["title_assets_complete"] = True
            return {"sites": {"guilds": site}}

        days = {date(2026, 11, 26): day(10, 1000), date(2026, 11, 27): day(10, 100)}
        (title,) = top_titles(days, "guilds", date(2026, 11, 27), span=2)
        self.assertEqual((title.assets[0]["n"], title.assets[0]["bytes"]), (20, 1100))
        self.assertEqual(title.gaps, ())
        days[date(2026, 11, 26)] = day(10, 1000, complete=False)
        (title,) = top_titles(days, "guilds", date(2026, 11, 27), span=2)
        self.assertEqual(title.gaps, ("Nov 26: stored before every file was kept",))

    def test_gaps_reach_titles_absent_on_the_cut_day(self):
        def day(slug: str | None, complete: bool = True, logs: str = "read") -> dict:
            site = {
                "logs": logs,
                "pages": {"total": 1, "titles": {}},
                "title_assets": {},
                "title_assets_complete": complete,
            }
            if slug:
                site["pages"]["titles"][slug] = {"views": 1, "meta": 0}
                site["title_assets"][slug] = {
                    "requests": 10,
                    "bytes": 10,
                    "assets": [{"path": "/x.jpg", "n": 10, "bytes": 10, "kind": "image"}],
                }
            return {"sites": {"guilds": site}}

        last = date(2026, 11, 27)
        cases = {
            "capped day without the title": (day(None, complete=False), "row cap"),
            "unavailable day": ({"sites": {"guilds": {"logs": "unavailable"}}}, "no logs"),
            "missing day": (None, "no logs"),
        }
        for name, (first, reason) in cases.items():
            with self.subTest(name):
                days = {last: day("a")}
                if first is not None:
                    days[date(2026, 11, 26)] = first
                (title,) = top_titles(days, "guilds", last, span=2)
                self.assertEqual(len(title.gaps), 1)
                self.assertIn(reason, title.gaps[0])
                self.assertIn("Totals may be low", _assets_table(title))


class TaggedRows(unittest.TestCase):
    def test_each_service_row_shows_its_own_part(self):
        costs = {
            "fyc_services": ["Amazon Lightsail"],
            "tagged_services": ["AWS WAF", "Amazon Route 53"],
            "monthly": {
                "2026-11": {"Amazon Lightsail": 100.0, "AWS WAF": 30.0, "Amazon Route 53": 5.0}
            },
            "daily": {"2026-11-27": [["Amazon Lightsail", "x", 3.0]]},
            "tagged_daily": {
                "2026-11-27": [["AWS WAF", "WebACL", 2.0], ["Amazon Route 53", "HostedZone", 0.5]]
            },
        }
        html = _service_table(costs, ["2026-11"])
        self.assertIn("AWS WAF, FYC's tagged part</td><td class='l'>FYC</td><td>$2.00", html)
        self.assertIn(
            "Amazon Route 53, FYC's tagged part</td><td class='l'>FYC</td><td>$0.50", html
        )
        self.assertEqual(month_costs(costs, "2026-11")[0], 102.5)


class MidnightCoverage(unittest.TestCase):
    def check(self, legacy: bool) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            write_days(data, date(2026, 11, 30), datetime(2026, 11, 30, 23, tzinfo=UTC))
            path = data / "days" / "2026-11-30.json"
            record = json.loads(path.read_text())
            record["sites"]["guilds"]["allowed"] = [1000.0] * 24
            record["complete"] = True
            if legacy:
                del record["covered_until"]
                record["collected_at"] = "2026-12-01T03:00:00+00:00"
            else:
                record["covered_until"] = "2026-12-01T00:00:00+00:00"
            path.write_text(json.dumps(record))
            html = build(config(data), datetime(2026, 12, 1, 1, tzinfo=UTC))
            self.assertEqual(tile(html, "Counted so far"), "720K")
            self.assertIn("runs up to\nDec 1, 00:00 UTC", html)

    def test_coverage_ending_at_midnight_stays_in_its_month(self):
        self.check(legacy=False)

    def test_legacy_fallback_at_midnight_stays_in_its_month(self):
        self.check(legacy=True)


if __name__ == "__main__":
    unittest.main()
