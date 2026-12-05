"""Cases for sync-data.py's RSVP copy plan: what a source's schema holds back, masks and skips.

Run from the repo root: python3 -m unittest discover -s scripts/tests
No database and no network. The script finds its workspace on import, so the repo must sit in
the workspace layout (a parent holding _db/ and _server/).
"""

import importlib.util
import sys
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "sync-data.py"
spec = importlib.util.spec_from_file_location("sync_data", SCRIPT)
sync = importlib.util.module_from_spec(spec)
sys.modules["sync_data"] = sync
spec.loader.exec_module(sync)


def schema(without=(), **replaced):
    """Return a source schema with every table and column the copy names, then changed."""
    tables = {table: ["id"] for table in sync.RSVP_TRANSIENT}
    for table, columns in {**sync.STAFF_MASKS, **sync.ATTENDEE_MASKS}.items():
        tables[table] = ["id", *columns]
    for table in without:
        del tables[table]
    tables.update(replaced)
    return tables


class RsvpPlan(unittest.TestCase):
    def test_none_holds_back_attendee_tables_and_masks_staff_mailboxes(self):
        structure_only, masks, skipped = sync.rsvp_plan("none", schema())
        self.assertEqual(structure_only, sync.RSVP_TRANSIENT + list(sync.ATTENDEE_MASKS))
        self.assertEqual(masks, sync.STAFF_MASKS)
        self.assertEqual(skipped, [])

    def test_masked_masks_attendee_tables_instead_of_holding_them_back(self):
        structure_only, masks, skipped = sync.rsvp_plan("masked", schema())
        self.assertEqual(structure_only, sync.RSVP_TRANSIENT)
        self.assertEqual(masks, {**sync.STAFF_MASKS, **sync.ATTENDEE_MASKS})
        self.assertEqual(skipped, [])

    def test_real_masks_nothing_and_still_holds_back_transient_rows(self):
        structure_only, masks, _ = sync.rsvp_plan("real", schema())
        self.assertEqual((structure_only, masks), (sync.RSVP_TRANSIENT, {}))

    def test_no_table_is_both_held_back_and_masked(self):
        for attendees in ("none", "masked", "real"):
            structure_only, masks, _ = sync.rsvp_plan(attendees, schema())
            self.assertEqual(set(structure_only) & set(masks), set(), attendees)

    def test_the_waitlist_is_held_back_or_masked_like_attendees(self):
        structure_only, masks, _ = sync.rsvp_plan("none", schema())
        self.assertIn("waitlist", structure_only)
        self.assertNotIn("waitlist", masks)
        _, masks, _ = sync.rsvp_plan("masked", schema())
        self.assertEqual(masks["waitlist"], {
            "first_name": "guest", "last_name": "row_id", "email": "attendee_email",
        })

    def test_one_person_keeps_one_masked_address_across_attendees_and_waitlist(self):
        self.assertEqual(sync.ATTENDEE_MASKS["waitlist"]["email"],
                         sync.ATTENDEE_MASKS["attendees"]["email"])

    def test_both_screening_mailboxes_are_masked_outside_real(self):
        for attendees in ("none", "masked"):
            _, masks, _ = sync.rsvp_plan(attendees, schema())
            self.assertEqual(masks["screenings"], {
                "rsvp_email": "staff_email", "reply_to_email": "staff_email",
            }, attendees)

    def test_a_table_newer_than_the_source_is_skipped(self):
        structure_only, _, skipped = sync.rsvp_plan("none", schema(without=["audit_log"]))
        self.assertNotIn("audit_log", structure_only)
        self.assertEqual(skipped, ["audit_log"])

    def test_a_source_on_production_s_schema_copies_what_it_has(self):
        source = schema(without=["audit_log", "waitlist"], screenings=["id", "rsvp_email"])
        for attendees in ("none", "masked"):
            structure_only, masks, skipped = sync.rsvp_plan(attendees, source)
            self.assertEqual(skipped, ["audit_log", "screenings.reply_to_email", "waitlist"])
            self.assertEqual(masks["screenings"], {"rsvp_email": "staff_email"}, attendees)
            self.assertNotIn("waitlist", structure_only + list(masks), attendees)

    def test_a_newer_table_that_exists_must_have_its_masked_columns(self):
        with self.assertRaisesRegex(RuntimeError, r"waitlist\.email"):
            sync.rsvp_plan("masked", schema(waitlist=["id", "first_name", "last_name"]))

    def test_a_newer_column_does_not_excuse_its_missing_table(self):
        with self.assertRaisesRegex(RuntimeError, "screenings"):
            sync.rsvp_plan("none", schema(without=["screenings"]))

    def test_any_other_missing_table_stops_the_copy(self):
        for attendees, table in (("none", "attendees"), ("masked", "attendees"),
                                 ("none", "ci_sessions"), ("none", "cities")):
            with self.assertRaisesRegex(RuntimeError, table):
                sync.rsvp_plan(attendees, schema(without=[table]))

    def test_a_missing_masked_column_stops_the_copy(self):
        with self.assertRaisesRegex(RuntimeError, r"attendees\.email"):
            sync.rsvp_plan("masked", schema(attendees=["id", "first_name", "last_name"]))
        with self.assertRaisesRegex(RuntimeError, r"cities\.rsvp_email"):
            sync.rsvp_plan("none", schema(cities=["city_id", "city_name"]))

    def test_every_mask_kind_has_an_expression(self):
        for table, columns in {**sync.STAFF_MASKS, **sync.ATTENDEE_MASKS}.items():
            for column, kind in columns.items():
                expression = sync.mask_expression(kind, column, "key")
                self.assertIn(f"`{column}`", expression, f"{table}.{column}")


if __name__ == "__main__":
    unittest.main()
