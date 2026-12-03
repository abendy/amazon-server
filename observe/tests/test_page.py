"""The page runs on the data's coverage, not the build clock."""

import json
import re
import tempfile
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from observe.model import Peak, RuleWatch, observed_until
from observe.page import build
from observe.watch import _verdict
from tests.test_collect import config


def write_days(data_dir: Path, last: date, covered: datetime) -> None:
    (data_dir / "days").mkdir(parents=True)
    day = date(last.year, last.month, 1)
    while day <= last:
        partial = day == last
        hours = [1000.0] * covered.hour + [None] * (24 - covered.hour) if partial else [1000.0] * 24
        record = {
            "version": 4,
            "day": day.isoformat(),
            "complete": not partial,
            "collected_at": covered.isoformat(),
            "covered_until": (
                covered
                if partial
                else datetime(day.year, day.month, day.day, tzinfo=UTC) + timedelta(days=1)
            ).isoformat(),
            "sites": {"guilds": {"allowed": hours, "requests": hours}},
            "instance": {"cpu_max": [1.0] * 24, "burst_min": [100.0] * 24},
            "databases": {"db1": {"cpu_max": [1.0] * 24, "connections_max": [1.0] * 24}},
        }
        (data_dir / "days" / f"{day.isoformat()}.json").write_text(json.dumps(record))
        day += timedelta(days=1)
    plans = [{"distribution_id": "DIST1", "tier": "PRO", "created_at": "2026-10-01T00:00:00+00:00"}]
    (data_dir / "plans.json").write_text(json.dumps(plans))


def tile(html: str, label: str) -> str:
    return re.search(rf'{label}</div><div class="tile-value">([^<]*)', html).group(1)


class Coverage(unittest.TestCase):
    def test_a_later_build_shows_the_same_numbers(self):
        with tempfile.TemporaryDirectory() as tmp:
            covered = datetime(2026, 11, 20, 12, tzinfo=UTC)
            write_days(Path(tmp), date(2026, 11, 20), covered)
            cfg = config(Path(tmp))
            first = build(cfg, covered + timedelta(minutes=5))
            later = build(cfg, covered + timedelta(days=2))
            for label in ("Counted so far", "Month-end forecast", "Daily average"):
                self.assertEqual(tile(first, label), tile(later, label))
            self.assertNotIn('class="stale"', first)
            self.assertIn('class="stale"', later)

    def test_a_build_after_the_month_turns_shows_the_month_the_data_covers(self):
        with tempfile.TemporaryDirectory() as tmp:
            covered = datetime(2026, 11, 30, 23, tzinfo=UTC)
            write_days(Path(tmp), date(2026, 11, 30), covered)
            html = build(config(Path(tmp)), datetime(2026, 12, 1, 2, tzinfo=UTC))
            # 29 whole days plus 23 hours of the 30th, at 1,000 an hour.
            self.assertEqual(tile(html, "Counted so far"), "719K")
            self.assertIn("Nov 30", html)

    def test_observed_until_falls_back_for_older_files(self):
        days = {date(2026, 11, 1): {"collected_at": "2026-11-03T05:00:00+00:00"}}
        self.assertEqual(observed_until(days), datetime(2026, 11, 2, tzinfo=UTC))


class RateWording(unittest.TestCase):
    def rule(self, peak: int, upper: int) -> RuleWatch:
        at = datetime(2026, 11, 26, 4, 4, tzinfo=UTC)
        return RuleWatch("r", 300, [Peak("1.2.x.x", peak, upper, at, "")])

    def test_bin_edge_case_is_not_called_safe(self):
        self.assertIn("could have", _verdict(self.rule(290, 310)))

    def test_over_and_clear_cases(self):
        self.assertIn("went over", _verdict(self.rule(300, 320)))
        self.assertIn("Even counting the partial minutes", _verdict(self.rule(100, 120)))
        self.assertIn("within 20%", _verdict(self.rule(250, 260)))


if __name__ == "__main__":
    unittest.main()
