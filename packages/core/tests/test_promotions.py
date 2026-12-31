"""Replay the offer layout without retaining account images or sending input."""
from dataclasses import replace
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, call, patch

import cv2
import numpy as np

from game_packs.sgbh.tasks.daily.daily import Daily
from game_packs.sgbh.policies.gameplay import current_rules, rule_session
from game_packs.sgbh.vision.map_controls import _icon, mall_back_point
from game_packs.sgbh.navigation.promotions import PromotionGuard, promotion_close
from game_packs.sgbh.tasks.report.quest import reference
from game_packs.sgbh.tasks.world.rogue import run_rogue


def corner(image,x,y):
    cv2.circle(image,(x,y),19,(22,68,119),-1)
    for a,b in ((-9,9),(9,-9)):
        cv2.line(image,(x-9,y+a),(x+9,y+b),(136,214,255),4)


def offer(x=422,y=117,*,illustrated=True):
    image = np.full((846,476,3),30,np.uint8)
    corner(image,x,y)
    if illustrated:
        image[286:324,40:430] = (19,40,170)
        image[330:608,55:423] = (175,209,245)
    image[658:712,151:325] = (18,180,250)
    return image


def two_day_offer(x=450,y=74):
    image = np.full((846,476,3),(169,80,40),np.uint8)
    for a,b in ((-11,11),(11,-11)):
        cv2.line(image,(x-11,y+a),(x+11,y+b),(175,215,243),7)
    image[200:233,290:460] = (199,113,0)
    image[729:789,131:345] = (18,180,250)
    return image


def mall(dx=0):
    image = np.full((846,476,3),64,np.uint8)
    image[69:100,212:264] = _icon("mall_title")
    image[765:803,21+dx:65+dx] = _icon("mall_back")
    return image


class Promotions(TestCase):
    def setUp(self):
        device = Path(__file__).resolve().parents[2] / "device"
        self.enterContext(patch.object(sys,"path",[str(device),*sys.path]))
        from browser_connection import PageLoading
        self.loading = PageLoading
        self.reader, self.click, self.stop, self.log = Mock(), Mock(), Mock(), Mock()
        self.stop.is_set.return_value = self.stop.wait.return_value = False
        self.reader.read.return_value = ""
        # Isolate the promotion flow on a map with no outstanding home shortcuts.
        self.world = reference("raidqueue").copy()
        self.world[191:207,195:211] = 0
        self.world[65:108,209:266] = 0
        self.world[710:774,259:320] = 0
        self.guard = PromotionGuard()

    def clear(self,*frames):
        return self.guard.clear(frames[0],self.reader,Mock(side_effect=frames[1:]),
                                self.click,self.stop,self.log)

    def test_illustrated_offer_uses_layout_even_without_text(self):
        for width in (360,476,720,1080):
            scaled = cv2.resize(cv2.resize(offer(),(width,round(width*16/9))),(476,846))
            x,y = promotion_close(scaled,self.reader)
            self.assertLessEqual(max(abs(x-422),abs(y-117)),2)

    def test_two_day_offer_only_closes_confirmed_cross(self):
        page = two_day_offer()
        self.reader.read.side_effect = ["立即获得","次日获得","前往充值",""] * 2
        self.assertIs(self.clear(page,page.copy(),self.world),self.world)
        self.click.assert_called_once_with(450,74)

    def test_repeated_numbered_frame_cannot_confirm_or_repeat_close(self):
        class Frame(np.ndarray):
            pass
        def numbered(serial):
            page = two_day_offer().view(Frame)
            page.metadata = {"frame_id":serial}
            return page
        self.reader.read.side_effect = ["立即获得","次日获得","前往充值",""] * 8
        with self.assertRaises(self.loading):
            self.clear(numbered(7),numbered(7),self.world)
        self.click.assert_not_called()
        with self.assertRaises(self.loading):
            self.clear(numbered(8),numbered(9),numbered(9),numbered(10),self.world)
        self.click.assert_called_once_with(450,74)

    def test_two_day_offer_rejects_partial_ambiguous_and_conflicting_evidence(self):
        page = two_day_offer()
        good = ["立即获得","次日获得","前往充值",""]
        for index,conflict in enumerate(("", "次日领取", "确认支付", "是否确认购买")):
            data = good.copy()
            data[index] = conflict
            self.reader.read.side_effect = data
            self.assertIsNone(promotion_close(page,self.reader))
        duplicate = page.copy()
        duplicate[:128,355:405] = page[:128,425:475]
        for bad in (duplicate,two_day_offer(390,74),page//2):
            self.reader.read.side_effect = good
            self.assertIsNone(promotion_close(bad,self.reader))
        for region in (np.s_[:120],np.s_[200:233,290:370],np.s_[729:789]):
            bad = page.copy()
            bad[region] = 0
            self.reader.read.side_effect = good
            self.assertIsNone(promotion_close(bad,self.reader))
        self.reader.read.side_effect = good + ["立即获得","次日获得","确认支付",""]
        self.clear(page,page.copy())
        self.click.assert_not_called()

    def test_generic_offer_follows_moved_x_and_changed_text(self):
        page = offer(405,174,illustrated=False)
        for title,limit,price in [("段造大师礼包","特惠限购:",""),("","今日限购2/3","¥18"),
                                  ("新春特惠","", "￥6.00")]:
            self.reader.read.side_effect = [title,limit,price]
            self.assertEqual(promotion_close(page,self.reader),(405,174))

    def test_bare_cross_unrelated_screen_and_conflicting_prompts_are_ignored(self):
        bare = offer(illustrated=False)
        for page in (bare,offer()//2,self.world,reference("raid35"),reference("daily/42"),
                     reference("daily/18"),reference("raidwelcome")):
            self.assertIsNone(promotion_close(page,self.reader))
        for title in ("确认购买","登录验证","断线重连","是否退出","自选礼包","领取奖励"):
            self.reader.read.side_effect = [title,"限购:1/1","¥30"]
            self.assertIsNone(promotion_close(offer(),self.reader))
        self.reader.read.side_effect = None
        page = offer()
        corner(page,401,216)
        self.assertIsNone(promotion_close(page,self.reader))
        page = offer()
        page[640:720] = 0
        self.assertIsNone(promotion_close(page,self.reader))

    def test_stacked_and_later_offers_each_use_their_own_confirmed_corner(self):
        a,b = offer(),offer(411,120)
        self.assertIs(self.clear(a,a,b,b,self.world),self.world)
        self.assertIs(self.clear(a,a,self.world),self.world)
        self.assertEqual(self.click.call_args_list,[call(422,117),call(411,120),call(422,117)])

    def test_missed_close_bounded_retry_and_backoff(self):
        a = offer()
        with self.assertRaises(self.loading):
            self.clear(a,a,a,a,a)
        with self.assertRaises(self.loading):
            self.clear(a)
        self.assertEqual(self.click.call_count,2)
        self.assertIs(self.clear(self.world),self.world)

    def test_change_stop_and_disappearance_cancel_old_tap(self):
        a = offer()
        self.assertIs(self.clear(a,self.world),self.world)
        with self.assertRaises(self.loading):
            self.clear(a,offer(401,117))
        self.stop.wait.return_value = True
        with self.assertRaises(InterruptedError):
            self.clear(a)
        self.click.assert_not_called()

    def test_daily_frames_only_close_when_executing_and_recheck_login_before_click(self):
        phone = Mock(mode="background")
        daily = Daily(phone,self.reader,Path(self.enterContext(TemporaryDirectory())),stop=self.stop,log=self.log)
        self.addCleanup(daily.db.close)
        daily.refs[42] = reference("daily/42")
        a = offer()
        phone.screen.side_effect = [a,a,a,self.world,a,daily.refs[42]]
        daily.set_execution(False)
        self.assertIs(daily.frame(),a)
        phone.click.assert_not_called()
        daily.set_execution(True)
        self.assertIs(daily.frame(),self.world)
        with self.assertRaisesRegex(RuntimeError,"登录"):
            daily.frame()
        phone.click.assert_called_once_with(906,299)

    def test_report_preview_config_and_mid_run_reappearance(self):
        for dry,enabled in ((False,True),(True,True),(False,False)):
            phone, vision, rules = Mock(mode="background"),Mock(),Mock()
            vision.load.side_effect = reference
            a = offer()
            active = enabled and not dry
            phone.screen.side_effect = ([a,a,self.world]+[self.world]*6+[a,a,self.world]
                                        if active else [a])
            def ready(phone,frame,predicate,*args,**kwargs):
                image = frame()
                if not active:
                    self.assertIs(image,a)
                    raise InterruptedError
                self.assertTrue(predicate(image))
                return image
            def hunt(task,phone,rules,stop,log,frame,*args):
                self.assertIs(frame(),self.world)
            with rule_session(replace(current_rules(),dismiss_promotions=enabled)), \
                    patch("game_packs.sgbh.tasks.daily.daily.Reader",return_value=self.reader), patch("game_packs.sgbh.tasks.report.quest.hunt",side_effect=hunt), \
                    patch("game_packs.sgbh.navigation.web_ready.wait_ready",side_effect=ready):
                def run():
                    return run_rogue(dict(raid3=True,continuous=True),phone,vision,rules,
                                     self.stop,self.log,dry)
                if active:
                    self.assertTrue(run())
                else:
                    self.assertRaises(InterruptedError,run)
            self.assertEqual(phone.click.call_args_list,[call(906,299)]*2 if active else [])
            rules.reserve.assert_not_called()

    def test_mall_requires_lit_header_and_local_arrow(self):
        for w in (316,476,720,1080):
            scaled = cv2.resize(cv2.resize(mall(),(w,round(w*16/9))),(476,846))
            self.assertEqual(mall_back_point(scaled),(43,784))
        missing_title, missing_back = mall(), mall()
        missing_title[:130] = 0
        missing_back[740:] = 0
        for page in (missing_title, missing_back, mall(95), mall()//2, self.world,
                     reference("raid35"), reference("daily/12"), offer()):
            self.assertIsNone(mall_back_point(page))

    def run_mall(self, frames, *, dry=False, enabled=True, hunt=None):
        self.phone = Mock(mode="background")
        self.phone.screen.side_effect = frames
        vision = Mock()
        vision.load.side_effect = reference
        rules = Mock()
        def ready(phone,frame,predicate,*args,**kwargs):
            page = frame()
            if dry or not enabled:
                self.assertIsNotNone(mall_back_point(page))
                raise InterruptedError
            self.assertTrue(predicate(page))
            return page
        with rule_session(replace(current_rules(),return_from_mall=enabled,dismiss_promotions=False)), \
                patch("game_packs.sgbh.tasks.daily.daily.Reader",return_value=self.reader), patch("game_packs.sgbh.tasks.report.quest.hunt",side_effect=hunt), \
                patch("game_packs.sgbh.navigation.web_ready.wait_ready",side_effect=ready):
            run_rogue(dict(raid3=True,continuous=True),self.phone,vision,rules,
                      self.stop,self.log,dry)
        rules.reserve.assert_not_called()

    def test_mall_at_start_and_during_report_returns_once_per_visit(self):
        city = reference("raid35")
        def hunt(task,phone,rules,stop,log,frame,*args):
            self.assertIs(frame(),city)
        self.run_mall([mall(),mall(),self.world]+[self.world]*6+[mall(),mall(),mall(),city], hunt=hunt)
        self.assertEqual(self.phone.click.call_args_list,[call(527,966)]*2)

    def test_mall_preview_disabled_or_changed_page_never_clicks(self):
        for options in (dict(dry=True),dict(enabled=False)):
            with self.assertRaises(InterruptedError):
                self.run_mall([mall()],**options)
            self.phone.click.assert_not_called()
        self.run_mall([mall(),self.world]+[self.world]*6)
        self.phone.click.assert_not_called()

    def test_stuck_mall_defers_after_one_tap(self):
        self.stop.wait.side_effect = lambda delay: delay == 30
        with self.assertRaises(InterruptedError):
            self.run_mall([mall()]*7)
        self.phone.click.assert_called_once_with(527,966)
