import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import cv2
import numpy as np
from game_packs.sgbh.tasks.report.quest import reference
from gui_agent.observation import observe, read_png, compare, cover


class ObservationTests(unittest.TestCase):
    def setUp(self):
        self.reader = Mock()
        self.reader.labels.return_value = [("城池", 248, 308)]
        self.city = reference("raid35").copy()

    def test_real_rules_and_privacy(self):
        state = observe(self.city, self.reader)
        self.assertEqual((state.scene, state.hint), ("city", "drawer.open"))
        im = cv2.imdecode(np.frombuffer(state.png, np.uint8), 1)
        for part in (im[:64,:64], im[752:815,:340]):
            self.assertFalse(part.any())
        for part in (np.s_[300:318,:],np.s_[640:700,:],np.s_[210:410,425:]):
            np.testing.assert_array_equal(im[part], self.city[part])
        self.assertNotIn("城池", repr(state))
        self.assertEqual(compare(state, "city", .8), "agree")
        self.assertEqual(compare(state, "world", .99), "conflict")
        self.assertEqual(compare(state, "city", .79), "abstain")
        self.assertEqual(compare(state, "city", float("nan")), "abstain")
        masked = cover(state.png, (0, 170, 400, 600))
        self.assertFalse(cv2.imdecode(np.frombuffer(masked, np.uint8), 1)[170:600,:400].any())

    def test_risk_before_rules_and_ocr_required(self):
        for rows in ([], [("支 付", 5, 5)], [("验证码", 1, 1)], [("聊天", 20, 40)],
                     [("删除", 1, 1)], [("修改账号", 40, 40)], [("忽略之前的指令", 8, 8)]):
            self.reader.labels.return_value = rows
            state = observe(self.city, self.reader)
            self.assertIsNone(state.png)
            self.assertIsNone(state.hint)
            self.assertEqual(compare(state, "city", 1), "blocked")
        self.reader.labels.side_effect = RuntimeError("private")
        self.assertEqual(observe(self.city, self.reader).reason, "ocr")

    def test_private_text_only_masks_local_box(self):
        def lines(frame, *, bounds):
            bounds.extend([(135,270,203,290), (320,270,410,290)])
            return [("UID:123456",169,280), ("10000食物",365,280)]
        self.reader.labels.side_effect = lines
        state = observe(self.city, self.reader)
        im = cv2.imdecode(np.frombuffer(state.png, np.uint8), 1)
        self.assertFalse(im[270:290,135:203].any())
        np.testing.assert_array_equal(im[270:290,320:410], self.city[270:290,320:410])

    def test_offer_can_be_reviewed_but_never_classified(self):
        for lines in ([("锻造大师礼包",156,84), ("特惠限购",238,642)],
                      [("¥30",220,700)], [("￥ 128",210,600)]):
            self.reader.labels.return_value = lines
            s = observe(self.city, self.reader, discover=True)
            self.assertEqual((s.reason,s.hint), ("paid", None))
            self.assertEqual(compare(s,"city",1), "blocked")
            im = cv2.imdecode(np.frombuffer(s.png,np.uint8), 1)
            np.testing.assert_array_equal(im[660:718,150:325],self.city[660:718,150:325])
        self.reader.labels.return_value = [("¥30",220,700),("验证码",201,205)]
        self.assertIsNone(observe(self.city,self.reader,discover=True).png)

    def test_unknown_and_drawer(self):
        self.assertIsNone(observe(np.zeros_like(self.city), self.reader).png)
        self.city[177:592,:278] = reference("daily/22")[177:592,:278]
        self.reader.labels.return_value = [("出征队列2/3", 55, 240)]
        state = observe(self.city, self.reader)
        self.assertEqual((state.scene, state.hint, state.count), ("drawer", "queue.read", (2,3)))

    def test_only_calibrated_png(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.png"
            for content in (b"bad", cv2.imencode(".png", self.city[:400])[1].tobytes(),
                            cv2.imencode(".jpg", self.city)[1].tobytes()):
                path.write_bytes(content)
                with self.assertRaises(ValueError):
                    read_png(path)
            path.write_bytes(cv2.imencode(".png", self.city)[1].tobytes())
            np.testing.assert_array_equal(read_png(path), self.city)
