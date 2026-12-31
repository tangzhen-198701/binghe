"""Calibrated web layout, no live account and no real input."""
from unittest import TestCase
from unittest.mock import Mock, patch
import numpy as np

from game_packs.sgbh.tasks.hero import star_upgrade as star
from game_packs.sgbh.tasks.report.main_task import MainTask
from game_packs.sgbh.tasks.report.quest import reference, ReportRetry


def rays(im, centers, y, n):
    for x in centers:
        for a,b in ((0,-10),(-10,-3),(10,-3),(-6,9),(6,9)):
            im[y+b-3:y+b+4,x+a-3:x+a+4] = (70,212,255) if n>0 else (58,52,62)
            n -= 1


def popup(count=15, enabled=True):
    im = np.zeros((846,476,3),np.uint8)
    im[166:195,427:456] = reference("tab_close")
    rays(im, (142,189,237,284,331), 237, count)
    im[677:729,134:341] = (214,154,28) if enabled else (146,146,146)
    im[596:626,377:414] = (214,154,28)
    return im


def detail(count):
    im = np.zeros((846,476,3),np.uint8)
    rays(im, (151,195,239,283,327),522,count)
    im[504:540,364:402] = (223,153,44)
    im[514:519,375:391] = 255
    im[518:532,378:388] = 255
    return im


class Stars(TestCase):
    def setUp(self):
        self.reader, self.daily, self.tap = Mock(), Mock(), Mock()
        self.daily.has_pending.return_value = False
        self.value = "4/45"
        self.reader.read.side_effect = lambda im,box,s,*args: self.value if box[0] == 185 else "升星"
        self.reader.labels.return_value = [("兑换",60,712),("1",90,690)]
        self.enterContext(patch("game_packs.sgbh.tasks.hero.star_upgrade.is_hero",return_value=True))

    def test_five_segments_per_star(self):
        for n in range(26):
            self.assertEqual(star.detail(detail(n),"貂蝉"),(n,(383,522)))
            self.assertEqual(star.dialog(self.reader,popup(n)).progress,n)
        self.assertIsNone(star.detail(popup(),"貂蝉"))

    def test_blue_unfilled_segment_and_green_bar_threshold(self):
        image = popup(16)
        for x, y in ((284-10,237-3),(284+10,237-3),(284-6,237+9),(284+6,237+9)):
            image[y-2:y+3,x-2:x+3] = (140,100,50)
        self.reader.read.side_effect = lambda im,box,scale,threshold=None: (
            "76/45" if threshold==190 and box[0] in (185,155) else
            "升星" if box[0] not in (185,155,175) else "")
        state = star.dialog(self.reader,image)
        self.assertEqual(state.progress,16)
        self.assertEqual(state.shards,(76,45))
        self.assertIsNotNone(state.button)

    def test_next_white_ray_on_detail_does_not_count_as_filled(self):
        im = detail(17)
        im[517:522,291:296] = (113,76,38)
        im[529:534,287:292] = (122,85,41)
        for shade in ((217,255,250),(255,255,255),(201,255,229)):
            im[529:534,275:280] = shade
            self.assertEqual(star.detail(im,"貂蝉"),(17,(383,522)))
        im[517:522,291:296] = 255
        self.assertIsNone(star.detail(im,"貂蝉"))

    def test_popup_single_preview_ray_and_separated_shard_digits(self):
        im = popup(16)
        im[231:238,271:278] = 255
        im[237:242,269:274] = (90,213,245)
        for dx,dy in ((10,-3),(-6,9),(6,9)):
            im[237+dy-2:237+dy+3,284+dx-2:284+dx+3] = (108,71,37)
        im[601:621,155:325] = (114,218,110)
        for x in (214,223,232,250,259):
            im[605:618,x:x+5] = 255
        for i in range(13):
            im[605+i,244-i//3:246-i//3] = 255
        im[605,215:265:4] = (127,134,155)  # brown text edge
        def read(img,box,scale,*args):
            if img.ndim == 2:
                return "101/45"
            return "1011/45" if box[0] == 185 else "升星"
        self.reader.read.side_effect = read
        state = star.dialog(self.reader,im)
        self.assertEqual((state.progress,state.shards),(16,(101,45)))
        self.assertIsNotNone(state.button)
        im[608:618,205:210] = (10,20,215)
        self.assertIsNone(star.dialog(self.reader,im).button)
        im[608:618,205:210] = (114,218,110)
        self.reader.read.side_effect = lambda img,box,scale,*args: (
            "102/45" if img.ndim == 2 and scale==4 else read(img,box,scale))
        self.assertIsNone(star.dialog(self.reader,im).button)
        im[231:238,291:298] = 255
        self.assertIsNone(star.dialog(self.reader,im).progress)

    def test_ignores_exchange_plus_and_disabled_button(self):
        for value, enabled in [("4/45",False), ("44/45",True), ("45/45",False),
                               ("0/0",True), ("4S/45",True), ("45/45",True)]:
            self.value = value
            state = star.dialog(self.reader,popup(enabled=enabled))
            self.assertEqual(bool(state.button),enabled and value=="45/45")
        self.reader.labels.return_value = [("购买",110,355)]
        self.assertIsNone(star.dialog(self.reader,popup()).button)

    def test_user_example_closes_then_checks_next_and_exits_roster(self):
        home, roster = np.zeros_like(detail(0)), np.zeros_like(detail(0))
        first, second, sheet = detail(15), detail(20), popup(enabled=False)
        stop = Mock()
        stop.is_set.return_value = stop.wait.return_value = False
        self.screen = roster
        def click(x,y,delay):
            self.screen = {(id(roster),60):first,(id(first),383):sheet,(id(sheet),441):first,
                           (id(first),64):roster,(id(roster),180):second,(id(second),64):roster,
                           (id(roster),64):home}[id(self.screen),x]
        self.tap.side_effect = click
        task = MainTask(self.reader,lambda:self.screen,self.tap,stop,Mock(),0,lambda im:im is home)
        task.priority = ("貂蝉","赵云")
        cards = {"貂蝉":(60,142),"赵云":(180,142)}
        task.hero_card = lambda name,allow_menu:cards[name]
        with patch("game_packs.sgbh.tasks.hero.star_upgrade.is_roster", side_effect=lambda r,im: im is roster), \
             patch("game_packs.sgbh.tasks.hero.star_upgrade.portrait",side_effect=lambda im,n:cards[n]), \
             patch("game_packs.sgbh.tasks.report.main_task.building_icon",return_value=None), \
             patch("game_packs.sgbh.tasks.report.main_task.icon",side_effect=lambda im,k: (64,805) if k=="return" and im is not home else None):
            star.promote(task,self.daily,4)
            task.leave()
        self.assertIs(self.screen,home)
        self.assertEqual([c.args[:2] for c in self.tap.call_args_list],
                         [(60,142),(383,522),(441,180),(64,805),(180,142),(64,805),(64,805)])
        self.daily.record.assert_not_called()

    def test_guided_slot_without_name_verifies_result_on_same_detail(self):
        from game_packs.sgbh.tasks.hero import guided_star
        self.value = "46/45"
        before, after = detail(16), detail(17)
        before[146:229,36:70] = np.random.default_rng(9).integers(0,256,(83,34,3),np.uint8)
        after[146:229,36:70] = before[146:229,36:70]
        task = Mock(reader=self.reader, priority=())
        task.stop.wait.return_value = False
        task.frame.side_effect = [before,before,popup(16),popup(16),after,after]
        with patch.object(guided_star,"guided_card",return_value=(412,513)), \
             patch.object(star,"is_hero",side_effect=AssertionError):
            guided_star.promote(task,self.daily,4)
        self.assertEqual([c.args[0] for c in task.click.call_args_list],
                         [(412,513),(383,522),(238,702)])
        self.daily.confirm.assert_called_once()

    def test_direct_equal_is_skipped_but_exact_exchange_may_submit(self):
        from game_packs.sgbh.tasks.hero import guided_star
        task = Mock(reader=self.reader)
        before = detail(16)
        for owned in (45,40,46):
            state = star.Dialog((441,180),16,(owned,45),(238,702) if owned >= 45 else None)
            task.frame.return_value = popup(16)
            with patch.object(guided_star,"guided_card",return_value=(64,145)), \
                 patch.object(guided_star,"stable_detail",return_value=(before,(16,(383,522)))), \
                 patch.object(guided_star,"dialog",return_value=state), \
                 patch.object(guided_star,"exchange",return_value=star.Dialog((441,180),16,(45,45),(238,702))) as exchange, \
                 patch.object(guided_star,"close_dialog") as close, patch.object(guided_star,"submit") as submit:
                guided_star.promote(task,self.daily,4)
                self.assertEqual(exchange.called,owned==40)
                self.assertEqual(submit.called,owned!=45)
                self.assertEqual(close.called,owned==45)

    def test_one_segment_confirmed_not_one_whole_star(self):
        self.value="45/45"
        task=Mock(reader=self.reader)
        task.stop.wait.return_value=False
        state=star.dialog(self.reader,popup(19))
        task.frame.side_effect=[popup(19),detail(20),detail(20)]
        self.assertTrue(star.submit(task,self.daily,"貂蝉",state))
        task.click.assert_called_once_with((238,702),2)
        self.daily.confirm.assert_called_once()
        self.daily.has_pending.return_value=True
        self.assertFalse(star.submit(task,self.daily,"貂蝉",state))
        self.assertEqual(task.click.call_count,1)

    def test_delayed_progress_waits_for_two_detail_frames_without_reclick(self):
        self.value = "101/45"
        task = Mock(reader=self.reader)
        task.stop.wait.return_value = task.stop.is_set.return_value = False
        state = star.dialog(self.reader,popup(16))
        task.frame.side_effect = [popup(16),detail(16),detail(17),detail(17)]
        self.assertTrue(star.submit(task,self.daily,"貂蝉",state))
        task.click.assert_called_once()
        self.daily.confirm.assert_called_once()

    def test_changed_cost_aborts_before_spending(self):
        self.value="45/45"
        task=Mock(reader=self.reader)
        state=star.dialog(self.reader,popup(15))
        self.value="4/45"
        task.frame.return_value=popup(15)
        with self.assertRaises(ReportRetry):
            star.submit(task,self.daily,"貂蝉",state)
        self.daily.record.assert_not_called()
        task.click.assert_not_called()

