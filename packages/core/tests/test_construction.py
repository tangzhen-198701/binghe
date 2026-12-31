"""Replay the drawer and the two spending decisions without a game account."""
from dataclasses import replace
import sqlite3
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from game_packs.sgbh.tasks.city import construction as build
from game_packs.sgbh.tasks.report.main_task import MainTask
from game_packs.sgbh.tasks.report.quest import reference, report_map


def paste(image, key, x, y):
    sample = reference("build_x") if key == "x" else build._sample(key)
    h, w = sample.shape[:2]
    x, y = x-w//2, y-h//2
    image[y:y+h, x:x+w] = sample


def panel(missing=()):
    image = np.zeros((846,476,3), np.uint8)
    paste(image,"conditions",238,480)
    paste(image,"x",452,356)
    for i, kind in enumerate(("building","wood","food","coal","iron")):
        y = 512 + round(i*39.5)
        image[y-19:y+19,10:464] = (94,66,44)
        if kind != "building":
            paste(image,kind,65,y)
        if kind in missing:
            for d in (-1,1):
                cv2.line(image,(303,y-8*d),(319,y+8*d),(34,31,240),4)
        else:
            paste(image,"check",311,y)
    image[760:817,242:455] = (215,165,55)
    paste(image,"timed",343,778)
    paste(image,"clock",306,798)
    return image


def supply():
    image = np.zeros((846,476,3), np.uint8)
    image[751:808,115:361] = (215,165,55)
    paste(image,"refill_button",238,780)
    paste(image,"refill_title",238,155)
    paste(image,"x",440,155)
    for cx in (112,228,345,460):
        image[710:720,cx-5:cx+5] = (0,230,50)
    return image


class Construction(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.enterContext(patch("game_packs.sgbh.tasks.city.building_memory.remember"))
        self.reader = Mock()
        self.reader.read.return_value = "民居丁等级19"
        self.reader.labels.return_value = [("民居丁升级中",105,34)]
        self.city = reference("raid35").copy()
        self.busy = self.city.copy()
        self.busy[177:592,:278] = reference("daily/22")[177:592,:278]
        self.busy[175:298,:229] = 40
        paste(self.busy,"heading",38,185)
        self.idle = self.busy.copy()
        paste(self.idle,"hammer",23,264)
        paste(self.idle,"shortcut",193,264)
        paste(self.idle,"idle",108,274)
        self.detail = np.zeros_like(self.city)
        self.detail[338:377,358:462] = (215,165,55)
        paste(self.detail,"guide",411,356)
        self.stop = Mock()
        self.stop.wait.return_value = self.stop.is_set.return_value = False

    def replay(self, *frames, enabled=True):
        state = iter(frames)
        image = next(state)
        clicks = []
        def tap(x,y,delay):
            nonlocal image
            clicks.append((x,y))
            image = next(state)
        task = MainTask(self.reader,lambda: image,tap,self.stop,Mock(),500,report_map,Mock())
        task.policy = replace(task.policy, building_order=task.policy.building_order[::-1])
        build.run_idle(task,Mock(),self.db,enabled)
        self.assertIs(image,self.city)
        return clicks

    def test_only_idle_hammer_rows(self):
        self.assertEqual(build.idle_build(self.idle),(193,264))
        for x,y in [(38,185),(23,264),(193,264),(108,274)]:
            image = self.idle.copy()
            image[y-18:y+18,x-20:x+20] = 0
            self.assertIsNone(build.idle_build(image))
        self.assertEqual(len(self.replay(self.city,self.busy,self.city)),2)

    def test_translucent_idle_row_requires_two_exact_reads_and_same_row_icons(self):
        image = self.idle.copy()
        # The idle caption blends into the map. Keep the hammer and arrow sharp.
        tile = build._sample("idle")
        h,w = tile.shape[:2]
        noise = np.random.default_rng(3).integers(0,256,tile.shape,dtype=np.uint8)
        image[274-h//2:274-h//2+h,108-w//2:108-w//2+w] = cv2.addWeighted(tile,.54,noise,.46,0)
        self.assertIsNone(build.idle_build(image))
        self.reader.read.side_effect = lambda im,box,s: "空闲中" if s in (3,5) else ""
        self.assertEqual(build.idle_build(image,self.reader),(193,264))
        for status in ("点击解锁","升级中","空闲","00:08:20"):
            self.reader.read.side_effect = lambda im,box,s: "空闲中" if s == 3 else status
            self.assertIsNone(build.idle_build(image,self.reader))
        self.reader.read.side_effect = None
        self.reader.read.return_value = "空闲中"
        for x in (23,193):
            bad = image.copy()
            bad[245:281,x-18:x+18] = 0
            self.assertIsNone(build.idle_build(bad,self.reader))

    def test_busy_build_log_needs_both_rows_and_rejects_an_unverified_idle_row(self):
        with patch("game_packs.sgbh.navigation.town_queue.white_timer",return_value=""):
            for status in ("空闲中","", "11:76:00"):
                self.reader.read.side_effect = ["2天22:07:03",status]
                self.assertIsNone(build.occupied_slots(self.reader,self.busy))
            self.reader.read.side_effect = ["00:48:41","点击解锁"]
            self.assertEqual(build.occupied_slots(self.reader,self.busy),"00:48:41、点击解锁")

    def test_unknown_or_nonmaterial_prerequisites_block_submission(self):
        for key in ("wood","food","coal","iron"):
            self.assertEqual(build.upgrade_panel(self.reader,panel([key])).missing,(key,))
        self.assertIsNone(build.upgrade_panel(self.reader,panel(["building","wood"])))
        for y,x in [(512,311),(552,311),(798,306)]:
            image = panel()
            image[y-16:y+16,x-18:x+18] = 0
            self.assertIsNone(build.upgrade_panel(self.reader,image))
        image = supply()
        self.assertEqual(build.refill_button(image),(238,780))
        image[700:730,440:] = 0
        self.assertIsNone(build.refill_button(image))

    def test_disabled_skips_shortage_but_allows_normal_upgrade(self):
        prefix = self.city,self.idle,self.detail
        clicks = self.replay(*prefix,panel(["food"]),self.city,enabled=False)
        self.assertEqual(clicks[1:],[(193,264),(409,356),(452,356)])
        clicks = self.replay(*prefix,panel(),self.city,self.busy,self.city,enabled=False)
        self.assertEqual(clicks[1:4],[(193,264),(409,356),(347,788)])
        self.assertEqual(self.db.execute("SELECT * FROM construction").fetchall(),
                         [("民居丁",19,"confirmed")])

    def test_refill_once_then_recheck_even_when_sheet_stays_open(self):
        clicks = self.replay(self.city,self.idle,self.detail,panel(["wood","iron"]),
                             supply(),supply(),panel(),self.city,self.busy,self.city)
        self.assertEqual(clicks[3:7],[(347,788),(238,780),(440,155),(347,788)])
        self.assertEqual(clicks.count((238,780)),1)
        self.assertEqual(self.db.execute("SELECT state FROM construction").fetchone(),("confirmed",))

    def test_shortage_after_fill_never_resubmitted(self):
        short = panel(["food"])
        prefix = self.city,self.idle,self.detail,short
        clicks = self.replay(*prefix,supply(),short,self.city)
        self.assertEqual(clicks[3:],[(347,788),(238,780),(452,356)])
        self.assertEqual(self.db.execute("SELECT state FROM construction").fetchone(),("pending",))
        self.assertEqual(self.replay(*prefix,self.city)[3:],[(452,356)])

    def test_identity_change_or_stop_never_authorizes_upgrade(self):
        self.reader.read.side_effect = lambda im,box,scale,threshold=None: (
            "民居丁等级19" if im is self.detail else "民居甲等级19")
        clicks = self.replay(self.city,self.idle,self.detail,panel(),self.city)
        self.assertEqual(clicks[3:],[(452,356)])
        self.stop.wait.return_value = True
        with self.assertRaises(InterruptedError):
            self.replay(self.idle)
