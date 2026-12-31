import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

sys.path[:0] = [str(Path(__file__).resolve().parents[2] / p) for p in ("apps/desktop", "packages/core")]
from learning_center.browser_frames import BrowserWindow, WindowChanged
from learning_center.observer import Observer
from learning_center.session import Session
from gui_agent.observation import observe
from game_packs.sgbh.tasks.report.quest import reference


class BrowserTests(unittest.TestCase):
    def setUp(self):
        self.window = BrowserWindow(15, 200, "三国冰河时代 - Google Chrome")
        self.image = reference("raid35")

    def test_checks_window_before_and_after_capture(self):
        with patch("learning_center.browser_frames.identify", side_effect=[self.window, None]), \
                patch("learning_center.browser_frames._grab", return_value=self.image) as grab:
            with self.assertRaises(WindowChanged):
                self.window.capture()
            grab.assert_called_once_with(15)
        with patch("learning_center.browser_frames.identify", return_value=None), \
                patch("learning_center.browser_frames._grab") as grab:
            with self.assertRaises(WindowChanged):
                self.window.capture()
            grab.assert_not_called()

    def test_watch_does_not_switch_window_or_read_files(self):
        worker = Observer([], True, Path("unused"), None, browser=self.window)
        with patch("learning_center.browser_frames.identify", side_effect=[self.window,self.window,None]), \
                patch("learning_center.browser_frames._grab", return_value=self.image), \
                patch("learning_center.observer.read_png") as file_reader, \
                patch.object(worker.stop, "wait", return_value=False), \
                patch("game_packs.sgbh.tasks.daily.daily.Reader.labels", return_value=[("城内",100,240)]):
            worker.run()
            file_reader.assert_not_called()
        self.assertEqual(worker.events.get_nowait().state.scene, "city")
        self.assertEqual(worker.events.get_nowait(), "window")

    def test_discovery_is_not_model_input_or_automatic_training(self):
        reader = Mock()
        reader.labels.return_value = [("建筑详情", 210, 380)]
        image = np.full((846,476,3), 128, np.uint8)
        image[350:450,100:350] = 70
        self.assertIsNone(observe(image, reader).png)
        state = observe(image, reader, discover=True)
        self.assertEqual(state.reason, "discovery")
        self.assertTrue(state.png)
        worker = Observer([Path("unused")], False, Path("unused"), None)
        worker.model = Path("unused")
        with patch("subprocess.Popen") as child:
            self.assertEqual(worker.classify(state).status, "discovery")
            child.assert_not_called()
        reader.labels.return_value = [("支付",210,300)]
        self.assertIsNone(observe(image,reader,discover=True).png)
        with tempfile.TemporaryDirectory() as tmp:
            session = Session(Path(tmp))
            try:
                session.authorize()
                key = session.require()
                store = session.store
                for name in ("name:123456", "自定义:账号123", "city\ntext", "自定义:支付"):
                    with self.assertRaises(ValueError):
                        store.save_observation(key, state, name, None, None, confirmed=True)
                store.save_observation(key, state, "自定义:建筑详情", None, None, confirmed=True)
                self.assertEqual(store.scene_names(key), ["自定义:建筑详情"])
                self.assertEqual(store.recent_reviews(key)[0]["rule"], "unknown")
                self.assertEqual(session.items(), [])
                session.revoke()
                session.authorize()
                self.assertFalse(store.scene_names(session.require()))
            finally:
                session.close()
