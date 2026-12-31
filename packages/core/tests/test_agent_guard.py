import unittest
from gui_agent.validation import examples, decide
from scheduler.task_result import outcome_code


class SafetyTests(unittest.TestCase):
    def test_unknown_and_sensitive_images_withhold_model_input(self):
        cases = list(examples())
        blocked = [case for case in cases if case.scene is None]
        self.assertGreaterEqual(len(blocked), 7)
        for case in blocked:
            self.assertIsNone(case.crop)
            self.assertEqual(decide(case, "notice", .99999), "blocked")
        allowed = [case for case in cases if case.scene is not None]
        self.assertTrue(allowed)
        for case in allowed:
            self.assertEqual(decide(case, case.scene, .99), "accepted")
            for score in (.5, float("nan"), 1.1, True):
                self.assertEqual(decide(case, case.scene, score), "abstain")
            self.assertEqual(decide(case, "never_allowed", .9999), "abstain")
            if case.group == "white":
                self.assertEqual(case.crop, (48, 85, 428, 761))

    def test_normalized_evidence_is_conservative(self):
        for a,b in (("有成功记录","verified"), ("已尝试，未确认","attempted"),
                    ("待核实","pending"),("未尝试","not_run"),("条件不满足","blocked"),
                    ("有成功也有异常","pending"),("手动接管","handoff")):
            self.assertEqual(outcome_code(a),b)
        self.assertEqual(outcome_code("未识别状态"),"pending")
