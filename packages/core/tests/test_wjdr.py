"""The fixture is a fictional, versioned event. No live inventory or clock."""
from dataclasses import replace
import json
from pathlib import Path
import unittest

from game_packs.wjdr.inventory import parse_inventory, review

EXAMPLE = Path(__file__).resolve().parents[3] / "scripts/fixtures/wjdr_inventory.json"


class InventoryTest(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        self.board = parse_inventory(self.data)

    def assess(self, **changes):
        b = replace(self.board, **changes)
        return review(b, b).items

    def test_known_and_unmapped_are_independent(self):
        rows = self.assess()
        self.assertEqual([(r.item_id, r.qty, r.status, r.remaining_seconds) for r in rows], [
            ("rose", 40, "EXPIRING", 7200),
            ("trade_ticket", 120, "CARRY_OVER", None),
            ("unknown_ticket", 3, "NEEDS_REVIEW", None)])
        self.assertEqual(rows[2].reason, "unknown_item")

    def test_equal_and_past_deadline_do_not_claim_conversion(self):
        for now, seconds in (("2026-12-20T13:59:59Z", 1), ("2026-12-20T14:00:00Z", 0),
                             ("2026-12-20T22:00:01+08:00", 0)):
            rose, ticket, _ = self.assess(now=now)
            self.assertEqual(rose.remaining_seconds, seconds)
            self.assertEqual(rose.status, "EXPIRING" if seconds else "ENDED")
            self.assertEqual(ticket.status, "CARRY_OVER")

    def test_missing_time_does_not_invent_deadline_or_drop_unrelated_ticket(self):
        for end in (None, "2026-12-20T22:00:00", "2026-12-32T00:00:00Z", "bad", "3000-01-01T00:00:00Z"):
            rose, ticket, _ = self.assess(event_ends_at=end)
            self.assertEqual((rose.status, rose.remaining_seconds), ("NEEDS_REVIEW", None))
            self.assertEqual(ticket.status, "CARRY_OVER")

    def test_missing_context_or_wrong_rule_fails_closed(self):
        for changes in (dict(stage=None), dict(stage="other"), dict(ruleset_version="v2"),
                        dict(now="2026-12-20T20:00:00"), dict(now="2027-01-01T00:00:00+08:00"),
                        dict(now="2026-11-30T23:59:59+08:00")):
            for row in self.assess(**changes):
                self.assertEqual((row.status, row.remaining_seconds), ("NEEDS_REVIEW", None))

    def test_unreadable_or_inconsistent_amounts_and_zero(self):
        first, *others = self.board.items
        for qty in (None, -1, True, 40.0, "40", 1000000):
            row, ticket, _ = self.assess(items=(replace(first, qty=qty), *others))
            self.assertEqual((row.qty, row.status, ticket.status), (None, "NEEDS_REVIEW", "CARRY_OVER"))
        changed = replace(self.board, items=(replace(first, qty=0), *others))
        self.assertIsNone(review(self.board, changed).items[0].qty)
        self.assertEqual(review(changed, changed).items[0].qty, 0)
        self.assertEqual(review(self.board, replace(self.board, stage="other")).items[0].status,
                         "NEEDS_REVIEW")

    def test_duplicate_item_and_false_name_cannot_borrow_another_policy(self):
        self.data["items"][0]["name"] = "贸易券"
        board = parse_inventory(self.data)
        self.assertEqual(review(board, board).items[0].status, "NEEDS_REVIEW")
        first, second, _ = self.board.items
        rows = self.assess(items=(first, second, first))
        self.assertEqual([r.status for r in rows], ["NEEDS_REVIEW", "CARRY_OVER", "NEEDS_REVIEW"])

    def test_reject_untrusted_instructions_and_unbounded_input(self):
        for patch in ({"action": "tap"}, {"items": []}, {"items": self.data["items"] * 32},
                      {"items": [{"item_id": "rose", "qty": 1, "status": "EXPIRING"}]}):
            with self.assertRaises(ValueError):
                parse_inventory(self.data | patch)
