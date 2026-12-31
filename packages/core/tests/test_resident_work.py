import json
import sqlite3
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

import cv2
import numpy as np

from game_packs.sgbh.policies import gameplay
from game_packs.sgbh.execution import polling
from game_packs.sgbh.tasks.city import resident_work as work
from game_packs.sgbh.tasks.daily.daily import Pause
from game_packs.sgbh.policies.gameplay import WORK_POLL
from game_packs.sgbh.policies.plan_settings import poll_options
from game_packs.sgbh.tasks.report.quest import game_sample
from game_packs.sgbh.execution.round_audit import inventory, verdict


def canvas():
    return np.zeros((846, 476, 3), np.uint8)


def put(im, key, x, y):
    tile = game_sample("work_"+key)
    h, w = tile.shape[:2]
    im[y:y+h, x:x+w] = tile


def city():
    im = canvas()
    put(im, "entry", 270, 39)
    return im


def screen(idle=9, wood=1, iron=3):
    im = canvas()
    put(im, "title", 197, 100)
    put(im, "close", 432, 100)
    put(im, "idle", 332, 140)
    digits = np.hsplit(game_sample("cart_level_digits"), 10)
    for i, n in enumerate(str(idle)):
        x = 386 + i*16
        im[158:176, x:x+12] = cv2.resize(digits[int(n)], (12, 18))
    for key, y, empty in (("kitchen",283,0), ("hunter",356,0), ("wood",429,wood),
                          ("coal",503,0), ("iron",576,iron)):
        im[y-32:y+32,20:458] = (140,185,217)
        put(im, key, 23, y-22)
        for x in (108,194,322)[:empty]:
            put(im, "vacancy", x-21, y-21)
        if empty and idle:
            put(im, "plus", 414, y-16)
            cv2.circle(im, (448, y-16), 8, (20,27,231), -1)
    return im


class ResidentWorkTests(unittest.TestCase):
    def test_policy_migration_and_independent_selection(self):
        data = json.loads(gameplay.RULES_PATH.read_text(encoding="utf-8-sig"))
        self.assertTrue(data.pop("resident_work"))
        self.assertTrue(gameplay._parse(data).resident_work)
        for invalid in (1, None, "false"):
            with self.assertRaises(ValueError):
                gameplay._parse(dict(data, resident_work=invalid))
        options = poll_options(None, None, gameplay.BUILDING_ORDER)
        self.assertIn(WORK_POLL, options["items"])
        old = dict(options, items=[], alliance=False, enabled=False)
        migrated = poll_options(old, None, gameplay.BUILDING_ORDER)
        self.assertIn(WORK_POLL, migrated["items"])
        self.assertFalse(migrated["enabled"])
        self.assertNotIn(WORK_POLL, poll_options(dict(old, work_configured=True), None, [])["items"])
        config = dict(options, items=[WORK_POLL], alliance=False)
        off = replace(gameplay.current_rules(), resident_work=False)
        self.assertIn(("轮询任务", WORK_POLL, "玩法开关关闭或上限为零"), inventory([], off, config))
        self.assertIn(("轮询任务", WORK_POLL, "未勾选"), inventory([], off, old))
        d = Mock(db=sqlite3.connect(":memory:"))
        self.addCleanup(d.db.close)
        with patch.object(polling, "run_resident_work") as run, patch.multiple(
                polling, return_to_town=Mock(), queue_map=lambda *_:"城内", dismiss=Mock(),
                welcome=lambda *_:False, gift_result=lambda *_:False, _collapse=lambda *_:None):
            with gameplay.rule_session(off):
                polling.run_poll(d, config, ":memory:", Mock())
            polling.run_poll(d, old, ":memory:", Mock())
            run.assert_not_called()
            polling.run_poll(d, config, ":memory:", Mock())
            run.assert_called_once()
            self.assertIs(run.call_args.args[0], d)

    def replay(self, *pages, home=None):
        pages = iter(pages)
        d = Mock()
        d.last = city() if home is None else home
        d.frame.side_effect = lambda *_: d.last
        clicks, messages = [], []
        def tap(x, y, delay):
            clicks.append((x, y))
            d.last = next(pages)
        d.tap.side_effect = tap
        d.report.side_effect = messages.append
        with patch.object(work, "queue_map", return_value="城内"):
            work.run_resident_work(d)
        return clicks, verdict(messages)[0]

    def test_one_lumber_three_iron_then_close(self):
        clicks, state = self.replay(screen(), screen(8,0), screen(7,0,2), screen(6,0,1), screen(5,0,0), city())
        self.assertEqual(clicks, [(285,51),(431,430),*[(431,577)]*3,(443,111)])
        self.assertEqual(state, "有成功记录")

    def test_no_badge_full_or_no_idle(self):
        home = city()
        home[40:55, 283:298] = 0
        cv2.circle(home, (251,85), 8, (20,27,231), -1)
        self.assertEqual(self.replay(home=home), ([], "条件不满足"))
        for page in (screen(0), screen(12,0,0)):
            self.assertEqual(self.replay(page, city()), ([(285,51),(443,111)], "条件不满足"))
        self.assertEqual(self.replay(screen(1), screen(0,0), city())[0], [(285,51),(431,430),(443,111)])

    def test_grey_wrong_row_missing_badge_or_minus_never_tapped(self):
        for mode in ("grey","other","no_badge","minus"):
            page = screen()
            if mode == "grey":
                page[413:447,414:449] = 128
            elif mode == "no_badge":
                page[403:423,438:458] = 0
            else:
                page[413:447,414:449] = 0
                put(page,"plus", 367 if mode == "minus" else 414, 413 if mode == "minus" else 487)
            self.assertEqual(self.replay(page, city())[0], [(285,51),(443,111)])

    def test_ambiguous_outcome_does_not_repeat_or_move_on(self):
        for after in (screen(), screen(9,0), screen(8), screen(8,1,2), screen(8,0,2)):
            self.assertEqual(self.replay(screen(), after, city()),
                             ([(285,51),(431,430),(443,111)], "待核实"))

    def test_missing_evidence_or_changing_panel(self):
        for y,x in ((100,197),(100,432),(140,332),(158,386),(407,23)):
            page = screen()
            page[y:y+30,x:x+45] = 0
            self.assertIsNone(work.panel(page))
        d = Mock(last=screen())
        d.frame.return_value = screen(8,0)
        self.assertIsNone(work.stable_panel(d))
        with self.assertRaises(Pause):
            self.replay(screen(), canvas())
