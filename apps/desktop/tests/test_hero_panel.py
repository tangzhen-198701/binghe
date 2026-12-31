import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
from sgbh_ui import hero_panel as ui
from game_packs.sgbh.tasks.hero import hero_plan as plans
from game_packs.sgbh.tasks.hero.hero_walk import encode


class HeroPanelTests(unittest.TestCase):
    def test_save_reorder_and_switch_accounts_without_opening_browser(self):
        root=tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        with tempfile.TemporaryDirectory() as tmp, patch.object(ui,"ROOT",Path(tmp)), \
                patch.object(ui,"load_settings",return_value=({"A":"甲","B":"乙"},None)), \
                patch.object(ui,"turn") as worker:
            avatar=encode(np.zeros((62,62,3),np.uint8))
            rows=[dict(id=k,name=k,avatar=avatar,tier="史诗",level=59,power=368468,
                       progress=18,stock=0,shards=[0,45]) for k in ["小乔","祝融","赵云"]]
            plans.write(Path(tmp)/"profiles/accounts/A/heroes.json",dict(heroes=rows))
            panel=ui.HeroPanel(Mock(win=root))
            panel.window.deiconify=Mock()
            panel.show("A")
            panel.choice.set("star")
            panel.draw()
            panel.toggle("小乔")
            self.assertEqual(panel.plan["exchange"],["小乔"])
            panel.toggle("祝融")
            self.assertEqual(panel.plan["exchange"],["小乔","祝融"])
            panel.toggle_exchange()
            panel.move(-1)
            panel.toggle("赵云")
            panel.toggle_exchange()
            for mode in ("enhance","forge"):
                panel.choice.set(mode)
                panel.draw()
                self.assertTrue(panel.target.instate(["disabled"]))
                self.assertTrue(panel.exchange.instate(["disabled"]))
                panel.toggle("小乔")
                panel.toggle("祝融")
            panel.move(-1)
            panel.wait.set(True)
            panel.change_wait()
            panel.toggle("赵云")
            panel.toggle("赵云")
            panel.reserve["史诗"].set("29")
            panel.save()
            panel.show("B")
            self.assertEqual(panel.table.get_children(),())
            self.assertEqual(panel.plan,plans.empty())
            panel.show("A")
            self.assertEqual(panel.table.get_children(),("祝融","小乔","赵云"))
            self.assertEqual(panel.plan["enhance"],["小乔","祝融"])
            self.assertEqual(panel.plan["forge"],["祝融","小乔"])
            self.assertFalse(panel.plan["wait_enhance"])
            self.assertTrue(panel.plan["wait_forge"])
            self.assertEqual(panel.plan["star"],["祝融","小乔","赵云"])
            self.assertEqual(panel.plan["exchange"],["小乔"])
            self.assertEqual(panel.plan["reserve"]["史诗"],29)
            self.assertEqual(panel.plan["level"],[])
            worker.assert_not_called()
