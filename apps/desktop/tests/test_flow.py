import tempfile
import threading
import unittest

from device import Vision, cv2, np
from game_packs.sgbh.execution.runner import Rules, cycle


class Integration(unittest.TestCase):
    def test_flow(self):
        with tempfile.TemporaryDirectory() as d:
            v = Vision(d)
            for i in range(10):
                a = np.zeros((32, 25, 3), np.uint8)
                cv2.putText(a, str(i), (2, 25), 0, 1, (255, 255, 255), 2)
                v.save(str(i), a)
            im = np.hstack([v.load(str(i)) for i in [6, 0, 1, 0, 2, 3, 4, 5, 7]])
            v.save("send", im)
            v.save("done", 255 - im)

            def box(n):
                return [25 * n, 0, 25, 32]

            s = dict(
                id="send",
                type="出征",
                energy=[0, 0, 50, 32],
                cost=[50, 0, 50, 32],
                level=box(4),
                team=box(5),
                guard=box(6),
                button=box(7),
                back=box(8),
            )
            t = dict(
                name="山贼",
                enabled=True,
                paid=True,
                priority=1,
                limit=1,
                keep=50,
                steps=[s, dict(s, id="done", type="完成")],
            )
            actions = []

            class Phone:
                def screen(self):
                    return 255 - im if actions else im

                def click(self, x, y):
                    actions.append((x, y))

            r = Rules(":memory:")
            self.addCleanup(r.db.close)

            def run():
                return cycle(
                    [t], Phone(), v, r, threading.Event(), lambda x: None, False, 0
                )

            self.assertTrue(run())
            self.assertEqual(actions, [(187, 16)])
            self.assertFalse(run())
            actions.clear()
            t["limit"] = 2
            im[:, 125:150] = 0
            with self.assertRaises(RuntimeError):
                run()
            self.assertFalse(actions)
