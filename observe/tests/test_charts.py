"""Chart output: scales, gaps, labels and hover data."""

import json
import re
import unittest
from datetime import UTC, datetime, timedelta

from observe.charts import Chart, Line, compact, nice_max, render
from observe.columns import Segment, StackChart, render_stack


def chart(lines: list[Line]) -> Chart:
    start = datetime(2026, 11, 25, tzinfo=UTC)
    return Chart(
        chart_id="c",
        title="T <b>",
        lines=lines,
        x_start=start,
        x_end=start + timedelta(hours=3),
        y_format=compact,
        x_label=lambda m: m.strftime("%H"),
    )


class Charts(unittest.TestCase):
    def test_compact(self):
        self.assertEqual(compact(9_999), "9,999")
        self.assertEqual(compact(12_500), "12.5K")
        self.assertEqual(compact(1_150_000), "1.15M")

    def test_nice_max(self):
        self.assertEqual(nice_max(0), 1.0)
        self.assertEqual(nice_max(7_300), 10_000)
        self.assertEqual(nice_max(1_900_000), 2_000_000)

    def test_none_breaks_the_line(self):
        start = datetime(2026, 11, 25, tzinfo=UTC)
        points = [(start + timedelta(hours=h), v) for h, v in enumerate([1.0, None, 2.0, 3.0])]
        html = render(chart([Line("A", "--series-1", points)]))
        path = re.search(r'd="([^"]+)"', html).group(1)
        self.assertEqual(path.count("M"), 2)

    def test_title_is_escaped_and_hover_lists_every_series(self):
        start = datetime(2026, 11, 25, tzinfo=UTC)
        a = Line("A", "--series-1", [(start, 1.0), (start + timedelta(hours=1), 2.0)])
        b = Line("B</script>", "--series-2", [(start, 5.0)])
        html = render(chart([a, b]))
        self.assertIn("T &lt;b&gt;", html)
        self.assertNotIn("B</script>", html)
        body = re.search(r'class="hover-data">(.*?)</script>', html, re.S).group(1)
        rows = json.loads(body)["rows"]
        self.assertEqual(len(rows), 2)
        self.assertEqual([v[0] for v in rows[1][2]], ["A", "B</script>"])
        self.assertIsNone(rows[1][2][1][2])
        self.assertIn('class="legend"', html)

    def test_single_series_has_no_legend(self):
        start = datetime(2026, 11, 25, tzinfo=UTC)
        html = render(chart([Line("A", "--series-1", [(start, 1.0)])]))
        self.assertNotIn('class="legend"', html)

    def test_marks_inside_the_range_are_drawn(self):
        start = datetime(2026, 11, 25, tzinfo=UTC)
        c = chart([Line("A", "--series-1", [(start, 1.0)])])
        c.marks = [(start + timedelta(hours=1), "fix <x>"), (start - timedelta(days=1), "old")]
        html = render(c)
        self.assertEqual(html.count('class="mark"'), 1)
        self.assertIn("fix &lt;x&gt;", html)


class Columns(unittest.TestCase):
    def test_one_column_per_day_and_rounded_top_segment(self):
        segments = [Segment("a", "A", "--series-1"), Segment("b", "B", "--series-2")]
        days = [
            (datetime(2026, 11, 25).date(), {"a": 10, "b": 5}),
            (datetime(2026, 11, 26).date(), {"a": 7, "b": 0}),
        ]
        html = render_stack(
            StackChart("T", segments, days, days[0][0], days[1][0], partial=days[1][0])
        )
        self.assertEqual(html.count("<rect"), 1)  # day 1's lower segment
        self.assertEqual(html.count("<path"), 2)  # each day's top segment
        rows = json.loads(re.search(r'hover-data">(.*?)</script>', html, re.S).group(1))["rows"]
        self.assertEqual(rows[1][1], "Nov 26 (so far)")
        self.assertEqual(rows[0][2][-1], ["Total", "", "15"])


if __name__ == "__main__":
    unittest.main()
