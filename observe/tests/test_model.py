"""Plan allowance, burn-down and hourly series."""

import unittest
from datetime import UTC, date, datetime, timedelta

from observe.model import (
    burn_down,
    hourly_series,
    mask_ip,
    month_allowance,
    path_totals,
    rate_watch,
    requests_per_view,
    top_titles,
    unattributed_share,
)


def record(day: date, allowed: list[float | None], complete: bool = True) -> dict:
    return {
        "day": day.isoformat(),
        "complete": complete,
        "collected_at": "2026-11-28T00:00:00+00:00",
        "sites": {"guilds": {"allowed": allowed, "requests": allowed}},
    }


class MonthAllowance(unittest.TestCase):
    def test_full_month_when_plan_began_earlier(self):
        allowance, estimated = month_allowance(
            "PRO", datetime(2026, 11, 25, tzinfo=UTC), date(2026, 12, 10)
        )
        self.assertEqual(allowance, 10_000_000)
        self.assertFalse(estimated)

    def test_first_month_is_cut_to_the_days_left(self):
        allowance, estimated = month_allowance(
            "PRO", datetime(2026, 11, 25, 12, tzinfo=UTC), date(2026, 11, 28)
        )
        self.assertAlmostEqual(allowance, 10_000_000 * 5.5 / 30)
        self.assertTrue(estimated)


class BurnDown(unittest.TestCase):
    created = datetime(2026, 12, 1, tzinfo=UTC) - timedelta(days=40)

    def test_used_forecast_and_crossings(self):
        days = {date(2026, 12, d): record(date(2026, 12, d), [10_000.0] * 24) for d in range(1, 11)}
        now = datetime(2026, 12, 11, tzinfo=UTC)
        burn = burn_down(days, "guilds", "PRO", self.created, now)
        self.assertEqual(burn.used, 2_400_000)
        self.assertEqual(burn.daily_average, 240_000)
        self.assertAlmostEqual(burn.forecast, 2_400_000 + 240_000 * 21)
        self.assertEqual(burn.crossings[0.5], (datetime(2026, 12, 21, 20, tzinfo=UTC), False))
        self.assertIsNone(burn.crossings[1.0])  # 10M would come after Dec 31
        self.assertEqual(len(burn.actual), 11)
        self.assertEqual(burn.actual[0], (datetime(2026, 12, 1, tzinfo=UTC), 0.0))

    def test_forecast_crossing_falls_inside_the_month(self):
        days = {date(2026, 12, d): record(date(2026, 12, d), [20_000.0] * 24) for d in range(1, 11)}
        now = datetime(2026, 12, 11, tzinfo=UTC)
        burn = burn_down(days, "guilds", "PRO", self.created, now)
        crossing = burn.crossings[0.8]
        self.assertIsNotNone(crossing)
        when, passed = crossing
        self.assertFalse(passed)
        self.assertEqual(when.date(), date(2026, 12, 17))

    def test_passed_mark_is_actual(self):
        days = {date(2026, 12, 1): record(date(2026, 12, 1), [300_000.0] * 24)}
        burn = burn_down(days, "guilds", "PRO", self.created, datetime(2026, 12, 2, 5, tzinfo=UTC))
        self.assertEqual(burn.crossings[0.5], (datetime(2026, 12, 2, tzinfo=UTC), True))

    def test_the_day_a_plan_began_stays_out_of_the_average(self):
        created = datetime(2026, 11, 25, 9, 29, tzinfo=UTC)
        days = {
            date(2026, 11, 25): record(date(2026, 11, 25), [100.0] * 24),
            date(2026, 11, 26): record(date(2026, 11, 26), [200.0] * 24),
        }
        burn = burn_down(days, "guilds", "PRO", created, datetime(2026, 11, 27, 3, tzinfo=UTC))
        self.assertEqual(burn.daily_average, 4_800)

    def test_hours_before_the_plan_began_do_not_count(self):
        created = datetime(2026, 11, 25, 9, 29, tzinfo=UTC)
        days = {date(2026, 11, 25): record(date(2026, 11, 25), [100.0] * 24)}
        burn = burn_down(days, "guilds", "PRO", created, datetime(2026, 11, 26, 3, tzinfo=UTC))
        self.assertEqual(burn.used, 100.0 * 15)  # hours 09:00 to 23:00
        self.assertTrue(burn.estimated)

    def test_today_counts_but_does_not_feed_the_average(self):
        days = {
            date(2026, 12, 1): record(date(2026, 12, 1), [1_000.0] * 24),
            date(2026, 12, 2): record(date(2026, 12, 2), [5_000.0] * 12 + [None] * 12, False),
        }
        burn = burn_down(days, "guilds", "PRO", self.created, datetime(2026, 12, 2, 12, tzinfo=UTC))
        self.assertEqual(burn.used, 24_000 + 60_000)
        self.assertEqual(burn.daily_average, 24_000)


class Traffic(unittest.TestCase):
    def test_top_titles_over_the_window(self):
        def day(d, titles):
            return {"sites": {"guilds": {"pages": {"total": 0, "titles": titles}}}}

        days = {
            date(2026, 11, 20): day(20, {"old": {"views": 999, "meta": 0}}),
            date(2026, 11, 26): day(26, {"a": {"views": 10, "meta": 5}}),
            date(2026, 11, 27): day(
                27, {"a": {"views": 30, "meta": 15}, "b": {"views": 50, "meta": 0}}
            ),
        }
        found = top_titles(days, "guilds", date(2026, 11, 27), span=3)
        self.assertEqual([t.slug for t in found], ["b", "a"])
        self.assertEqual(found[1].views, 40)
        self.assertEqual(found[1].per_day, [0, 10, 30])
        self.assertAlmostEqual(found[1].meta_share, 0.5)

    def test_titles_carry_their_files_and_requests_per_view(self):
        record = {
            "sites": {
                "guilds": {
                    "allowed": [10.0] * 24,
                    "pages": {"total": 20, "titles": {"a": {"views": 10, "meta": 5}}},
                    "title_assets": {
                        "a": {
                            "requests": 50,
                            "bytes": 1000,
                            "assets": [{"path": "/k.jpg", "n": 50, "bytes": 1000, "kind": "image"}],
                        }
                    },
                }
            }
        }
        days = {date(2026, 11, 27): record}
        (title,) = top_titles(days, "guilds", date(2026, 11, 27), span=2)
        self.assertEqual(title.requests_per_view, 6.0)  # the page plus 5 files per view
        self.assertEqual(title.assets[0]["kind"], "image")
        self.assertEqual(title.days, [date(2026, 11, 26), date(2026, 11, 27)])
        # 240 counted; 10 views and 50 files are tied to a title.
        self.assertAlmostEqual(unattributed_share(days, "guilds", date(2026, 11, 27), 2), 0.75)

    def test_requests_per_view(self):
        rec = record(date(2026, 11, 26), [10.0] * 24)
        rec["sites"]["guilds"]["pages"] = {"total": 40}
        empty = record(date(2026, 11, 27), [10.0] * 24)
        series = requests_per_view({date(2026, 11, 26): rec, date(2026, 11, 27): empty}, "guilds")
        self.assertEqual([v for _, v in series], [6.0, None])


class Watch(unittest.TestCase):
    def test_mask_ip(self):
        self.assertEqual(mask_ip("203.0.113.9"), "203.0.x.x")
        self.assertEqual(mask_ip("2001:db8:1::5"), "2001:db8::x")

    def test_rate_watch_keeps_each_address_best_window(self):
        def day(top):
            return {"sites": {"guilds": {"rate": {"rate-all": {"limit": 2000, "top": top}}}}}

        hit = {"ip": "198.51.100.7", "ua": "x"}
        days = {
            date(2026, 11, 26): day([{**hit, "peak": 900, "at": "2026-11-26T04:05:00+00:00"}]),
            date(2026, 11, 27): day(
                [
                    {**hit, "peak": 1700, "at": "2026-11-27T01:00:00+00:00"},
                    {
                        "ip": "203.0.113.9",
                        "ua": "",
                        "peak": 2100,
                        "at": "2026-11-27T02:00:00+00:00",
                    },
                ]
            ),
        }
        (rule,) = rate_watch(days, "guilds", date(2026, 11, 27), span=2)
        self.assertEqual([p.peak for p in rule.peaks], [2100, 1700])
        self.assertEqual(rule.peaks[0].address, "203.0.x.x")
        self.assertEqual((rule.over(), rule.over(0.8)), (1, 2))

    def test_path_totals_sum_across_days(self):
        def day(rows):
            return {"sites": {"guilds": {"heavy": rows}}}

        days = {
            date(2026, 11, 26): day([{"path": "/a", "bytes": 5, "n": 1}]),
            date(2026, 11, 27): day(
                [{"path": "/a", "bytes": 5, "n": 1}, {"path": "/b", "bytes": 7, "n": 9}]
            ),
        }
        found = path_totals(days, "guilds", "heavy", date(2026, 11, 27), span=2)
        self.assertEqual([(f["path"], f["bytes"]) for f in found], [("/a", 10), ("/b", 7)])


class HourlySeries(unittest.TestCase):
    def test_missing_day_gives_none(self):
        day = date(2026, 11, 26)
        days = {day: record(day, [float(h) for h in range(24)])}
        since = datetime(2026, 11, 25, 22, tzinfo=UTC)
        now = datetime(2026, 11, 26, 2, tzinfo=UTC)
        series = hourly_series(days, ("sites", "guilds", "requests"), since, now)
        self.assertEqual([v for _, v in series], [None, None, 0.0, 1.0])


if __name__ == "__main__":
    unittest.main()
