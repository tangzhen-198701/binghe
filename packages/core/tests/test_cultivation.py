from dataclasses import FrozenInstanceError, asdict, replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from game_packs.sgbh.policies.cultivation import Preferences, load_preferences


class CultivationTests(unittest.TestCase):
    def setUp(self):
        self.prefs = Preferences(("貂蝉", "赵云", "吕布"), True, True)

    def test_order_preserved_and_snapshot_immutable(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "cultivation.json"
        path.write_text(json.dumps(asdict(self.prefs)), encoding="utf-8-sig")
        loaded = load_preferences(path)
        self.assertEqual(loaded, self.prefs)
        self.assertIn("貂蝉 → 赵云 → 吕布", loaded.summary())
        self.assertIn("指引任务", loaded.summary())
        with self.assertRaises(FrozenInstanceError):
            loaded.priority = ()

    def test_missing_or_malformed_preferences_never_grant_permission(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "cultivation.json"
        data = asdict(self.prefs)
        valid = json.dumps(data)
        invalid = [None, "", "[]", "{}", valid[:-1] + ', "allow_universal_shards":false}',
                   json.dumps(data | {"unknown": True}), json.dumps(data | {"allow_equipment_fodder": 1}),
                   json.dumps(data | {"prefer_recommended_donations": "false"})]
        invalid.extend(json.dumps(data | {"priority": p})
                       for p in ([], "貂蝉", ["貂蝉", "貂蝉"], [None], [" 赵云"], ["赵云1"]))
        for value in invalid:
            with self.subTest(value=value), self.assertRaisesRegex(RuntimeError, "cultivation.json"):
                if value is not None:
                    path.write_text(value, encoding="utf8")
                load_preferences(path)

    def test_material_must_be_unworn_unenhanced_grey_or_green(self):
        can_feed = self.prefs.can_feed_equipment
        for quality in ("灰", "绿"):
            self.assertTrue(can_feed(quality, equipped=False, level=0))
        for quality, equipped, level in [("蓝", False, 0), ("绿", True, 0), ("灰", False, 1),
                                         ("灰", None, 0), ("绿", False, False), (None, False, 0)]:
            self.assertFalse(can_feed(quality, equipped=equipped, level=level))
        off = replace(self.prefs, allow_equipment_fodder=False)
        self.assertFalse(off.can_feed_equipment("灰", equipped=False, level=0))

    def test_exchange_only_a_complete_step_for_eligible_heroes(self):
        args = dict(hero="貂蝉", owned=28, required=45, available=17, same_quality=True)
        self.assertEqual(self.prefs.shards_needed(**args), 17)
        self.assertEqual(self.prefs.shards_needed(**(args | dict(available=25))), 17)
        for changes in [dict(available=9), dict(owned=45), dict(owned=46), dict(owned=-1),
                        dict(hero="赵云"), dict(hero="吕布"), dict(hero="未知"), dict(required=None),
                        dict(same_quality=False), dict(same_quality=1), dict(owned=True)]:
            self.assertEqual(self.prefs.shards_needed(**(args | changes)), 0)
        self.assertEqual(replace(self.prefs, allow_universal_shards=False).shards_needed(**args), 0)

    def test_legacy_donation_switch_no_longer_sets_order(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "cultivation.json"
        path.write_text(json.dumps(asdict(self.prefs) | {"prefer_recommended_donations": True}))
        self.assertEqual(load_preferences(path), self.prefs)
