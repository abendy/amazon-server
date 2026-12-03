"""Weekly reports: week bounds, snapshots, what moved, and the upload."""

import json
import tempfile
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from observe import publish, report
from observe.config import Upload
from tests.test_collect import config

PLAN = {"distribution_id": "DIST1", "tier": "PRO", "created_at": "2026-11-01T00:00:00+00:00"}


def day_record(day: date, per_hour: float, views: int = 0, complete: bool = True) -> dict:
    return {
        "day": day.isoformat(),
        "complete": complete,
        "covered_until": (
            datetime(day.year, day.month, day.day, tzinfo=UTC) + timedelta(days=1)
        ).isoformat(),
        "sites": {
            "guilds": {
                "allowed": [per_hour] * 24,
                "mix": {"meta": int(per_hour * 12), "browsers": int(per_hour * 12)},
                "pages": {"total": views, "titles": {}},
                "errors": [{"path": "/meta.json", "n": 10}],
            }
        },
    }


def week_of_days(monday: date, per_hour: float, views: int = 1_000) -> dict:
    return {
        monday + timedelta(days=i): day_record(monday + timedelta(days=i), per_hour, views)
        for i in range(7)
    }


def site(**values) -> dict:
    base = {
        "label": "Guilds",
        "counted": {},
        "requests": 70_000.0,
        "per_day": 10_000.0,
        "days_measured": 7,
        "complete_days": 7,
        "mix": {},
        "meta_share": 0.6,
        "views": 5_000,
        "per_view": 14.0,
        "titles": {},
        "rules": {},
        "not_found": 100,
        "burn": {
            "month": "2026-12",
            "used": 1.0,
            "allowance": 10.0,
            "estimated": False,
            "forecast": 300_000.0,
            "crossings": {"50%": None, "80%": None, "100%": None},
        },
    }
    base.update(values)
    return base


def snap(week: str, code: str = "abc", cost: dict | None = None, **values) -> dict:
    return {
        "week": week,
        "title": report.week_title(week),
        "built_at": "2026-12-08T02:00:00+00:00",
        "observed_until": "2026-12-08T00:00:00+00:00",
        "code": code,
        "format": 5,
        "sites": {"guilds": site(**values)},
        "cost": cost,
    }


class Weeks(unittest.TestCase):
    def test_week_bounds_and_title(self):
        days = report.week_days("2026-W49")
        self.assertEqual((days[0], days[-1]), (date(2026, 11, 30), date(2026, 12, 6)))
        self.assertEqual(report.week_title("2026-W49"), "Week 49: Nov 30 to Dec 6")
        self.assertEqual(report.week_of(date(2027, 1, 1)), "2026-W53")

    def test_last_whole_week_waits_for_sunday_midnight(self):
        sunday_end = datetime(2026, 12, 7, tzinfo=UTC)
        self.assertEqual(report.last_whole_week(sunday_end), "2026-W49")
        self.assertEqual(report.last_whole_week(sunday_end - timedelta(hours=1)), "2026-W48")
        self.assertEqual(report.last_whole_week(sunday_end + timedelta(days=3)), "2026-W49")


class Snapshot(unittest.TestCase):
    def test_stops_at_the_weeks_end_and_holds_no_addresses(self):
        days = {
            **week_of_days(date(2026, 11, 30), 100.0),
            date(2026, 12, 7): day_record(date(2026, 12, 7), 9_999.0, complete=False),
        }
        days[date(2026, 12, 1)]["sites"]["guilds"]["rate"] = {
            "rate-media": {
                "limit": 300,
                "partial": False,
                "others_max": 0,
                "from": "2026-11-30T23:55:00+00:00",
                "top": [
                    {
                        "ip": "198.51.100.7",
                        "ua": "x",
                        "peak": 250,
                        "upper": 260,
                        "at": "2026-12-01T05:00:00+00:00",
                    }
                ],
            }
        }
        now = datetime(2026, 12, 8, 2, tzinfo=UTC)
        found = report.snapshot(
            config(Path("/x")), days, None, {"DIST1": PLAN}, "2026-W49", now, "abc"
        )
        guilds = found["sites"]["guilds"]
        self.assertEqual(guilds["requests"], 7 * 2_400.0)  # Dec 7 left out
        self.assertEqual(guilds["per_day"], 2_400.0)
        self.assertEqual(guilds["not_found"], 70)
        self.assertEqual(guilds["rules"]["rate-media"]["status"], "near")
        self.assertEqual(found["observed_until"], "2026-12-07T00:00:00+00:00")
        self.assertEqual(guilds["burn"]["month"], "2026-12")
        self.assertNotIn("198.51.100.7", json.dumps(found))


class Moved(unittest.TestCase):
    def test_first_report_says_so(self):
        moves, note = report.moved(snap("2026-W49"), None, None)
        self.assertEqual(moves, [])
        self.assertIn("First report", note)

    def test_thresholds_ranking_and_status_first(self):
        previous = snap("2026-W48", rules={"rate-media": {"status": "clear"}})
        current = snap(
            "2026-W49",
            per_day=10_400.0,  # +4%: under the threshold
            views=8_000,  # +60%
            not_found=900,  # +800%, but under the 1,000 floor
            rules={"rate-media": {"status": "near"}},
        )
        moves, note = report.moved(current, previous, None)
        texts = [m.text for m in moves]
        self.assertEqual(texts[0], "Guilds rate rule rate-media: clear → near")
        self.assertIn("Guilds page views: 5,000 → 8,000 (+60%)", texts)
        self.assertFalse(any("requests per day" in t for t in texts))
        self.assertFalse(any("404s" in t for t in texts))
        self.assertIsNone(note)

    def test_drift_only_within_a_month(self):
        previous = snap("2026-W48")
        later = site(burn={**site()["burn"], "forecast": 400_000.0})
        current = {**snap("2026-W49"), "sites": {"guilds": later}}
        moves, _ = report.moved(current, previous, None)
        self.assertIn("drift", [m.kind for m in moves])
        new_month = site(burn={**later["burn"], "month": "2027-01"})
        moves, _ = report.moved({**current, "sites": {"guilds": new_month}}, previous, None)
        self.assertNotIn("drift", [m.kind for m in moves])

    def test_plan_mark_passed(self):
        burn = site()["burn"]
        passed = {
            **burn,
            "crossings": {
                **burn["crossings"],
                "50%": {"at": "2026-12-03T00:00:00+00:00", "passed": True},
            },
        }
        moves, _ = report.moved(snap("2026-W49", burn=passed), snap("2026-W48"), None)
        self.assertEqual(moves[0].text, "Guilds passed 50% of its plan")

    def test_restated_numbers_and_code_change(self):
        cost = {"week": 100.0, "per_day": {}, "month": "2026-12", "so_far": 1.0, "projected": 1.0}
        previous = snap("2026-W48", code="old", cost=cost)
        again = snap("2026-W48", requests=71_000.0, cost={**cost, "week": 100.4})
        moves, note = report.moved(snap("2026-W49", cost=cost), previous, again)
        restated = [m.text for m in moves if m.kind == "restated"]
        self.assertEqual(len(restated), 1)  # $0.40 is under the cost floor
        self.assertIn("Guilds requests for Week 48", restated[0])
        self.assertIn("code changed", note)

    def test_gap_between_reports_is_named(self):
        _, note = report.moved(snap("2026-W50"), snap("2026-W48"), None)
        self.assertIn("Compared with Week 48", note)

    def test_widget_entry_caps_the_list(self):
        moves = [report.Move("change", f"item {n}", n) for n in range(8)]
        info = report.report_info(snap("2026-W49"), moves, None)
        self.assertEqual(len(info["moved"]), report.SHOWN)
        self.assertEqual(info["more"], 3)
        self.assertEqual(info["html"], "reports/2026-W49.html")


class Stored(unittest.TestCase):
    def test_previous_report_and_latest_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            (data / "reports").mkdir()
            for week in ("2026-W47", "2026-W48", "2026-W50"):
                (data / "reports" / f"{week}.json").write_text(json.dumps({"week": week}))
            self.assertEqual(report.stored_before(data / "reports", "2026-W50")["week"], "2026-W48")
            self.assertIsNone(report.stored_before(data / "reports", "2026-W47"))
            report.latest(data, report={"week": "2026-W49"})
            record = report.latest(data, page={"built_at": "x", "observed_until": "y"})
            self.assertEqual(record["report"], {"week": "2026-W49"})
            self.assertEqual(record["page"]["built_at"], "x")


class Publish(unittest.TestCase):
    def test_puts_each_file_by_name_reports_first_and_skips_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            (data / "reports").mkdir()
            (data / "days").mkdir()
            (data / "days" / "2026-12-01.json").write_text("{}")
            (data / "reports" / "2026-W49.html").write_text("<p>w49</p>")
            (data / "reports" / "2026-W49.json").write_text("{}")
            for name in ("index.html", "latest.json"):
                (data / name).write_text("x")
            calls = []
            target = Upload("writer", "bucket", "us-west-2", "observe/")
            publish.upload(target, data, lambda args: calls.append(list(args)) or "")
            self.assertTrue(all(c[1:3] == ["s3", "cp"] for c in calls))  # no listing
            keys = [c[4].rsplit("/observe/", 1)[1] for c in calls]
            self.assertEqual(
                keys,
                ["reports/2026-W49.html", "reports/2026-W49.json", "latest.html", "latest.json"],
            )
            self.assertTrue(all("days" not in " ".join(c) for c in calls))
            self.assertTrue(all("writer" in c for c in calls))
            calls.clear()
            publish.upload(target, data, lambda args: calls.append(list(args)) or "")
            self.assertEqual(
                [c[4].rsplit("/", 1)[1] for c in calls], ["latest.html", "latest.json"]
            )
            (data / "reports" / "2026-W49.html").write_text("<p>rebuilt</p>")
            calls.clear()
            publish.upload(target, data, lambda args: calls.append(list(args)) or "")
            self.assertEqual(calls[0][4].rsplit("/", 1)[1], "2026-W49.html")


def titled(views: dict[str, int], top: list[str]) -> dict:
    titles = {slug: {"views": n, "per_view": 3.0, "meta_share": 0.5} for slug, n in views.items()}
    return site(titles=titles, top=top)


class RankChanges(unittest.TestCase):
    def test_leaving_the_top_list_keeps_the_real_count(self):
        others = {f"t{n}": 5_000 for n in range(9)}
        old = titled({**others, "steady": 2_000, "climber": 1_999}, [*others, "steady"])
        new = titled({**others, "steady": 2_000, "climber": 2_001}, [*others, "climber"])
        moves, _ = report.moved(
            {**snap("2026-W49"), "sites": {"guilds": new}},
            {**snap("2026-W48"), "sites": {"guilds": old}},
            None,
        )
        texts = " ".join(m.text for m in moves)
        self.assertNotIn("steady", texts)
        self.assertNotIn("climber", texts)

    def test_snapshot_keeps_every_title(self):
        monday = date(2026, 11, 30)
        days = week_of_days(monday, 100.0)
        for n in range(12):
            days[monday]["sites"]["guilds"]["pages"]["titles"][f"t{n}"] = {
                "views": 100 + n,
                "meta": 0,
            }
        found = report.snapshot(
            config(Path("/x")), days, None, {}, "2026-W49", datetime(2026, 12, 8, tzinfo=UTC), "abc"
        )
        guilds = found["sites"]["guilds"]
        self.assertEqual(len(guilds["titles"]), 12)
        self.assertEqual(len(guilds["top"]), report.TITLES)
        self.assertEqual(guilds["top"][0], "t11")


class Comparisons(unittest.TestCase):
    def test_summary_compares_mix_titles_rules_and_pace(self):
        rules = {"rate-media": {"limit": 300, "peak": 120, "upper": 130, "status": "clear"}}
        burn = {**site()["burn"], "share_used": 0.4, "pace": 0.5}
        now = site(
            mix={"meta": 600, "browsers": 400},
            titles={"hail": {"views": 9, "per_view": 2.0}},
            top=["hail"],
            rules=rules,
            burn=burn,
        )
        html = report.summary(
            {**snap("2026-W49"), "sites": {"guilds": now}}, snap("2026-W48"), [], None
        )
        for text in (
            "Who sent it",
            "Meta in-app browsers",
            "Top titles",
            "/hail/",
            "Rate rules",
            "rate-media",
            "Plan used, 2026-12",
            "Month gone, 2026-12",
        ):
            self.assertIn(text, html)

    def test_late_logs_restate_views_and_mix(self):
        stored = snap("2026-W48", views=5_000, mix={"meta": 600, "browsers": 400})
        again = snap("2026-W48", views=10_000, mix={"meta": 900, "browsers": 100})
        moves, _ = report.moved(snap("2026-W49"), stored, again)
        restated = [m.text for m in moves if m.kind == "restated"]
        self.assertTrue(any("page views" in t for t in restated), restated)
        self.assertTrue(any("meta in-app browsers" in t for t in restated), restated)
        self.assertTrue(any("other browsers" in t for t in restated), restated)


class RestatedFromZero(unittest.TestCase):
    def test_a_stored_zero_is_still_corrected(self):
        cost = {"week": 0.0, "per_day": {}, "month": "2026-12", "so_far": 0.0, "projected": None}
        stored = snap("2026-W48", not_found=0, cost=cost)
        again = snap("2026-W48", not_found=7_000, cost={**cost, "week": 7.0})
        moves, _ = report.moved(snap("2026-W49", cost=cost), stored, again)
        restated = [m.text for m in moves if m.kind == "restated"]
        self.assertIn("Guilds 404s for Week 48, Nov 23 to Nov 29: 0 → 7,000", restated)
        self.assertIn("FYC cost for Week 48, Nov 23 to Nov 29: $0.00 → $7.00", restated)

    def test_unknown_values_stay_apart_and_small_cost_moves_stay_quiet(self):
        cost = {"week": 0.0, "per_day": {}, "month": "2026-12", "so_far": 0.0, "projected": None}
        stored = snap("2026-W48", per_day=None, mix={}, cost=cost)
        again = snap("2026-W48", mix={"meta": 5}, cost={**cost, "week": 0.4})
        moves, _ = report.moved(snap("2026-W49", cost=cost), stored, again)
        self.assertEqual([m for m in moves if m.kind == "restated"], [])

    def test_late_file_counts_restate_requests_per_view(self):
        def week(name: str, per_view: float) -> dict:
            titles = {"hail": {"views": 7_000, "per_view": per_view, "meta_share": 0.5}}
            return {**snap(name), "sites": {"guilds": site(titles=titles, top=["hail"])}}

        moves, _ = report.moved(week("2026-W49", 5.0), week("2026-W48", 2.0), week("2026-W48", 5.0))
        texts = [(m.kind, m.text) for m in moves]
        self.assertIn(
            (
                "restated",
                "Guilds /hail/ requests per view for Week 48, Nov 23 to Nov 29: 2.0 → 5.0",
            ),
            texts,
        )
        self.assertIn(("change", "Guilds /hail/ requests per view: 2.0 → 5.0 (+150%)"), texts)


class MonthEnd(unittest.TestCase):
    def test_a_week_ending_on_the_31st_keeps_its_own_months_cost(self):
        line = lambda amount: [["Amazon Lightsail", "USW2-BundleUsage:4GB", amount]]  # noqa: E731
        daily = {f"2027-01-{n:02d}": line(10.0) for n in range(1, 32)}
        daily["2027-02-01"] = line(10.0)
        costs = {
            "collected_at": "2027-02-01T01:00:00+00:00",
            "fyc_services": ["Amazon Lightsail"],
            "monthly": {
                "2027-01": {"Amazon Lightsail": 310.0},
                "2027-02": {"Amazon Lightsail": 10.0},
            },
            "daily": daily,
        }
        days = week_of_days(date(2027, 1, 25), 100.0)
        found = report.snapshot(
            config(Path("/x")),
            days,
            costs,
            {},
            "2027-W04",
            datetime(2027, 2, 1, 2, tzinfo=UTC),
            "abc",
        )
        spend = found["cost"]
        self.assertEqual(spend["month"], "2027-01")
        self.assertEqual(spend["so_far"], 310.0)
        self.assertIsNone(spend["projected"])
        self.assertEqual(spend["next"]["month"], "2027-02")
        html = report.summary(found, None, [], None)
        self.assertIn("FYC 2027-01 to date", html)
        self.assertNotIn("2027-01 month-end", html)
        self.assertIn("2027-01 has ended", html)


class Backfill(unittest.TestCase):
    def test_an_older_week_never_replaces_the_newest_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            report.latest(data, report={"week": "2026-W47"})
            report.latest(data, report={"week": "2026-W48"})
            record = report.latest(data, report={"week": "2026-W47"})
            self.assertEqual(record["report"]["week"], "2026-W48")
            record = report.latest(data, report={"week": "2026-W48", "title": "rebuilt"})
            self.assertEqual(record["report"]["title"], "rebuilt")
