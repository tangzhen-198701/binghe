"""Report gathering replay with local frames and simulated OCR, no live dispatch."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from daily import Daily, GatherUnavailable
from quest import reference


class GatheringReport(unittest.TestCase):
    def setUp(self):
        self.phone, self.stop, self.reader = Mock(mode="background"), Mock(), Mock()
        self.stop.wait.return_value = self.stop.is_set.return_value = False
        self.bot = Daily(self.phone,self.reader,Path(self.enterContext(TemporaryDirectory())),
                         stop=self.stop,log=Mock())
        self.addCleanup(self.bot.db.close)
        self.refs = self.bot.refs = {n: reference(f"daily/{n}").copy() for n in
                                     (15,21,23,24,26,28,29,30,31,32,33,34,35,42,61,62)}
        self.phone.screen.side_effect = lambda game_only: self.bot.last
        self.reader.read.side_effect = self.read
        self.recover = Mock()
        self.counts = ("1/3","2/3")
        self.name = "农舍"
        self.clicks = []

    def read(self, image, box, *args):
        if box == (139,201,31,20):
            return self.counts[int(image is self.refs[34])]
        if box == (173,519,135,33):
            for n,level in [(26,7),(28,7),(29,6),(30,5),(31,4),(35,3),(62,7)]:
                if image is self.refs[n]:
                    return f"搜索等级:{level}级"
            return "搜索等级:4级"
        if box in ((170,130,94,35),(182,74,111,42)):
            return self.name
        return {(5,708,240,37):"军队容量:21119/77530",(180,806,118,34):"出征"}.get(box,"")

    def replay(self, *states):
        states = iter(states)
        self.bot.last = self.refs[next(states)]
        def click(x,y):
            self.clicks.append((x-484,y-182))
            self.bot.last = self.refs[next(states)]
        self.phone.click.side_effect = click
        return self.bot.report_gather("农舍",self.recover)

    def test_high_to_low_then_one_direct_march(self):
        self.assertTrue(self.replay(24,31,30,29,26,28,29,29,30,30,31,31,35,32,33,34))
        self.assertEqual(self.clicks.count((404,561)),3)
        self.assertEqual(self.clicks.count((70,562)),4)
        self.assertEqual(self.clicks[-2:],[(236,297),(237,814)])
        self.assertEqual(self.bot.db.execute("SELECT kind,state FROM actions").fetchall(),
                         [("农舍","confirmed")])
        self.recover.assert_not_called()

    def test_unchanged_queue_leaves_pending_not_another_dispatch(self):
        self.counts = ("1/3","1/3")
        self.assertIsNone(self.replay(24,31,30,29,26,32,33,34))
        self.assertEqual(self.clicks.count((237,814)),1)
        self.assertEqual(self.bot.db.execute("SELECT state FROM actions").fetchone(),("pending",))

    def test_full_queue_only_returns_to_map(self):
        self.counts = ("3/3","3/3")
        with patch("quest.dismiss_search",side_effect=lambda image,tap: tap(97,422)):
            self.assertIsNone(self.replay(24,34))
        self.assertEqual(self.clicks,[(97,422)])
        self.assertEqual(self.bot.count("农舍"),0)

    def test_wrong_or_occupied_target_never_opens_formation(self):
        self.bot.last = self.refs[32].copy()
        self.name = "煤矿"
        with self.assertRaisesRegex(GatherUnavailable,"名称"):
            self.bot.open_resource("农舍")
        self.name = "农舍"
        self.bot.last[242:269,358:384] = 0
        with self.assertRaisesRegex(GatherUnavailable,"无人"):
            self.bot.open_resource("农舍")
        self.phone.click.assert_not_called()

    def test_carousel_reveals_iron_and_checks_its_label_and_pointer(self):
        iron = self.refs[62].copy()
        iron[753:798,274:314] = self.refs[61][753:798,374:414]
        iron[753:798,374:414] = 0
        self.bot.last = self.refs[23]
        self.phone.request.side_effect = lambda *a,**kw: setattr(self.bot,"last",iron)
        self.reader.read.side_effect = lambda im,box,*args: (
            "铁矿" if box == (372,762,44,29) else "搜索等级:7级")
        self.assertEqual(self.bot.select_resource("铁矿"),7)
        self.phone.request.assert_called_once_with("scrollSearch",direction="left")
        self.phone.click.assert_called_once_with(878,926)
        self.reader.read.side_effect = lambda *a: "煤矿"
        self.assertIsNone(self.bot.resource_tab("铁矿"))

    def test_different_selected_resource_blocks_search(self):
        self.bot.last = self.refs[61]
        self.assertEqual(self.bot.resource_tab("伐木场"),294)
        self.assertTrue(self.bot.selected_resource("煤矿"))
        with self.assertRaises(GatherUnavailable):
            self.bot.search_resource(4,"伐木场")
        self.phone.click.assert_not_called()
