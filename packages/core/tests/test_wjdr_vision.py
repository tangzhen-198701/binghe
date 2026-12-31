"""Self-drawn fixture OCR. Only a pixel array may enter the recognizer."""
from dataclasses import replace
from random import Random
import unittest

import numpy as np

from game_packs.wjdr.inventory import review
from game_packs.wjdr.synthetic import demo_board, render
from game_packs.wjdr.vision import observe_image


class WinterVisionTest(unittest.TestCase):
    def test_erased_digit_is_not_a_shorter_valid_amount(self):
        for col in (26, 27):
            pixels = render(demo_board())
            x, y = 8 + 18 * col, 6 + 44 * 5
            pixels[y:y+32, x:x+18] = pixels[0, 0]
            seen = observe_image(pixels)
            result = review(seen, seen)
            self.assertIsNone(result.items[0].qty)
            self.assertEqual(result.items[0].status, "NEEDS_REVIEW")

    def test_generated_cards_match_all_ten_source_fields(self):
        # Deterministic variations of a *single* layout. Not an independent game dataset.
        rng = Random(9241)
        base = demo_board()
        for _ in range(150):
            items = [replace(item, qty=rng.randrange(1000000)) for item in base.items]
            rng.shuffle(items)
            b = replace(base, items=tuple(items),
                        now=f"2026-12-20T{rng.randrange(24):02d}:{rng.randrange(60):02d}:00+08:00",
                        event_ends_at=f"2026-12-20T{rng.randrange(24):02d}:00:{rng.randrange(60):02d}Z")
            self.assertEqual(observe_image(render(b)), b)

    def test_pixels_only_changed_digits_order_unknown_and_countdown(self):
        b = demo_board()
        rose, ticket, unknown = b.items
        for amount in (0, 1, 29, 40, 80235, 999999):
            surface = render(replace(b, items=(ticket, replace(rose, qty=amount), unknown),
                                     now="2026-12-20T21:57:26+08:00"))
            seen = observe_image(np.array(surface, copy=True))
            result = review(seen, seen)
            self.assertEqual([r.qty for r in result.items], [120, amount, 3])
            self.assertEqual(result.items[1].remaining_seconds, 154)

    def test_corrupt_amount_has_no_json_fallback(self):
        pixels = render(demo_board())
        pixels[5 * 44 + 12:5 * 44 + 23, 26 * 18 + 11:26 * 18 + 20] = 95
        seen = observe_image(pixels)
        result = review(seen, seen)
        self.assertEqual((result.items[0].qty, result.items[0].status), (None, "NEEDS_REVIEW"))
        self.assertEqual(result.items[1].status, "CARRY_OVER")

    def test_no_match_for_unknown_overlay_wrong_size_or_notice(self):
        from gui_agent.contracts import Pause
        from gui_agent.synthetic import render as other
        original = render(demo_board())
        altered = original.copy()
        altered[0:8, :] = 0
        for image in (altered, original[:-1], np.zeros_like(original), other(overlay="notice")[0]):
            with self.assertRaisesRegex(Pause, "unknown_scene"):
                observe_image(image)
        with self.assertRaisesRegex(Pause, "notice_needs_review"):
            observe_image(render(None))
