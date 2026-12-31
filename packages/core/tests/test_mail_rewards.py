import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

import numpy as np

from game_packs.sgbh.tasks.daily import mail_rewards as mail
from game_packs.sgbh.execution import polling
from game_packs.sgbh.tasks.daily.daily import Pause
from game_packs.sgbh.policies.gameplay import BUILDING_ORDER, MAIL_POLL, current_rules, rule_session
from game_packs.sgbh.policies.plan_settings import poll_options
from game_packs.sgbh.execution.round_audit import inventory, verdict


class MailTests(unittest.TestCase):
    def test_default_and_saved_selection(self):
        default = poll_options(None, None, BUILDING_ORDER)
        self.assertNotIn(MAIL_POLL, default['items'])
        self.assertNotIn(MAIL_POLL, poll_options(default, None, BUILDING_ORDER)['items'])
        default['items'].append(MAIL_POLL)
        self.assertIn(MAIL_POLL, poll_options(default, None, BUILDING_ORDER)['items'])
        self.assertIn(('轮询任务', MAIL_POLL, ''), inventory([], current_rules(), default))

    def test_poll_dispatch_requires_selection_and_permission(self):
        d = Mock()
        config = dict(items=[MAIL_POLL], order=BUILDING_ORDER, alliance=False)
        with patch.multiple(polling, queue_map=lambda *_: "城内", _collapse=lambda *_: None,
                            welcome=lambda *_: False, gift_result=lambda *_: None), \
                patch.object(polling, "run_mail") as run:
            polling.run_poll(d, dict(config, items=[]), ":memory:", Mock())
            with rule_session(replace(current_rules(), mail_claim=False)):
                polling.run_poll(d, config, ":memory:", Mock())
            run.assert_not_called()
            polling.run_poll(d, config, ":memory:", Mock())
            run.assert_called_once_with(d)

    def test_four_tabs_once_and_exit(self):
        d = Mock()
        points = tuple((x, 722) for x in mail.CENTERS)
        states = [(3, points, (65, 805))] + [(i, points, (65, 805)) for i in range(4)]
        results = [(443, 693), states[0]]
        for i in range(4):
            results.extend([((322, 662), True, False), ('信函', ((322, 662), True, False)), states[i+1]])
        results.append('城内')
        with patch.object(mail, 'stable', side_effect=results):
            mail.run_mail(d)
        self.assertEqual([call.args[:2] for call in d.tap.call_args_list],
                         [(443,693), *[p for i in range(4) for p in (points[i], (322,662))], (65,805)])
        self.assertEqual(verdict(['信函领取 · 汇报领取结果不明，本轮不重复提交'])[0], '待核实')

    def test_unknown_result_does_not_retry(self):
        d = Mock()
        points = tuple((x, 722) for x in mail.CENTERS)
        with patch.object(mail, 'stable', side_effect=[(443,693), (3,points,(65,805)), ((322,662),False,True), None]):
            with self.assertRaisesRegex(Pause, '结果不明'):
                mail.run_mail(d)
        self.assertEqual(d.tap.call_count, 3)

    def test_reference_controls_and_selected_tab(self):
        image = np.zeros((846, 476, 3), np.uint8)

        def place(name, x, y):
            tile = mail.sample("mail_" + name)
            h, w = tile.shape[:2]
            left, top = x-w//2, y-h//2
            image[top:top+h, left:left+w] = tile

        place("title", 238, 25)
        place("claim", 322, 662)
        place("back", 65, 805)
        for i, x in enumerate(mail.CENTERS):
            image[704:710, x-20:x+20] = (47, 57, 77)
            place(f"tab{i}", x, 722)
        image[704:710, 307:347] = (69, 80, 102)
        self.assertEqual(mail.page(image)[0], 3)
        self.assertEqual(mail.tab_state(image, 3)[0], (322, 662))
        self.assertIsNone(mail.tab_state(image, 2))
        # The filter at bottom left pushes both buttons to the right.
        image[635:691] = 0
        place("claim", 395, 663)
        image[734:747,357:370] = (12,12,200)
        self.assertEqual(mail.tab_state(image, 3)[::2], ((395, 663),True))
        self.assertIsNone(mail.tab_state(image, 0))
        image[635:691] = 0
        place("claim", 245, 663)  # delete column
        self.assertIsNone(mail.tab_state(image, 3))
        image[704:710, 218:258] = (69, 80, 102)
        self.assertIsNone(mail.page(image))

    def test_blank_page_does_not_authorize_click(self):
        self.assertIsNone(mail.page(np.zeros((846,476,3), np.uint8)))
