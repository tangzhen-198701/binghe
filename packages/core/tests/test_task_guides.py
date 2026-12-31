from dataclasses import replace
from unittest import TestCase

import numpy as np

from game_packs.sgbh.policies.gameplay import current_rules, rule_session
from game_packs.sgbh.tasks.report.quest import game_sample
from game_packs.sgbh.vision.task_guides import fingertips, near_target


class TaskGuideTests(TestCase):
    def test_full_and_cropped_fingertips_and_ambiguous_match(self):
        mask = game_sample("guide_palm")[:,:,0]>0
        image = np.zeros((846,476,3),np.uint8)

        def draw(x,y):
            h = min(mask.shape[0],846-y)
            image[y:y+h,x:x+mask.shape[1]][mask[:h]] = (177,207,248)

        self.assertEqual(list(fingertips(image)),[])
        draw(150,300)
        point, = list(fingertips(image))
        self.assertTrue(near_target(image,point))
        self.assertFalse(near_target(image,(450,660)))
        draw(280,500)
        self.assertFalse(near_target(image,point))
        image[:] = 0
        draw(136,800)
        point, = list(fingertips(image))
        self.assertTrue(near_target(image,point))
        with rule_session(replace(current_rules(),guide_target_assist=False)):
            self.assertFalse(near_target(image,point))
