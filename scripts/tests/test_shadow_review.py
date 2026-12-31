import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
from unittest.mock import patch
import sqlite3
from contextlib import closing

sys.path[:0] = [str(Path(__file__).resolve().parents[2] / p) for p in ("apps/desktop", "packages/core")]
from learning_center.session import Session
from gui_agent.observation import observe
from game_packs.sgbh.tasks.report.quest import reference
from learning_center.observer import Observer


class ReviewTests(unittest.TestCase):
    def test_paid_preview_is_never_model_input_or_a_sample(self):
        from dataclasses import replace
        import cv2
        reader = Mock()
        image = reference("raid35")
        reader.labels.return_value = [("¥30", 241, 680)]
        paid = observe(image, reader, discover=True)
        worker = Observer([Path("unused")], False, Path("unused"), None)
        worker.model = Path("unused")
        with patch("subprocess.Popen") as proc:
            self.assertEqual(worker.classify(paid).status, "paid")
            proc.assert_not_called()
        with tempfile.TemporaryDirectory() as tmp:
            session = Session(Path(tmp))
            try:
                session.authorize()
                with self.assertRaises(ValueError):
                    session.store.save_observation(session.require(), paid, "city", None, None, confirmed=True)
                reader.labels.return_value = [("城池", 241, 280)]
                state = observe(image, reader)
                forged = replace(state, png=cv2.imencode(".png", image)[1].tobytes())
                with self.assertRaises(ValueError):
                    session.store.save_observation(session.require(), forged, "city", None, None, confirmed=True)
            finally:
                session.close()

    def test_screen_profiles_persist_only_geometry_and_follow_revocation(self):
        from gui_agent.screen_adapter import Region
        with tempfile.TemporaryDirectory() as tmp:
            session = Session(Path(tmp))
            try:
                session.authorize()
                key = session.require()
                region = Region((1920, 1080), (484,182,476,846))
                with self.assertRaises(ValueError):
                    session.store.set_region(key, 9, region)
                session.store.set_region(key, 1, region)
                session.store.set_region(key, 3, region)
                session.store.set_region(key, 3, None)
                self.assertEqual(session.store.regions(key), {1:region})
                session.revoke()
                session.authorize()
                self.assertFalse(session.store.regions(session.require()))
            finally:
                session.close()

    def test_stream_deduplicates_and_pauses_without_model_on_risk(self):
        p = Path("selected.png")
        worker = Observer([p], True, Path("unused"), None)
        frames = [reference("raid35"), reference("raid35"), reference("raidqueue"), reference("daily/22")]
        with patch("learning_center.observer.read_png", side_effect=frames) as source, \
                patch.object(worker.stop, "wait", return_value=False), \
                patch("game_packs.sgbh.tasks.daily.daily.Reader.labels", side_effect=[[("城池", 100, 200)], [("山脉", 100, 210)],
                                                         [("支付", 20, 60)]]), \
                patch("subprocess.Popen") as child:
            worker.run()
            child.assert_not_called()
        self.assertEqual([call.args for call in source.call_args_list], [(p,)] * 4)
        self.assertEqual([worker.events.get_nowait().state.scene for _ in range(3)], ["city", "world", None])
        self.assertEqual(worker.events.get_nowait(), "paused")

    def test_review_separate_and_revocable(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = Session(Path(tmp))
            try:
                reader = Mock()
                reader.labels.return_value = [("城池", 200, 260)]
                state = observe(reference("raid35"), reader)
                store = session.store
                session.authorize()
                key = session.require()
                for granted, confirmed in ((None, True), (key, False)):
                    with self.assertRaises(ValueError):
                        store.save_observation(granted, state, "city", None, None, confirmed=confirmed)
                store.save_observation(key, state, "city", None, None, confirmed=True)
                store.save_observation(key, state, "world", "city", "abcd1234", confirmed=True)
                review, = store.recent_reviews(key)
                self.assertEqual((review["rule"], review["label"]), ("city", "world"))
                self.assertEqual(store.review_count(key), 1)
                self.assertEqual(len(session.items()), 0)
                self.assertIsNone(session.snapshot)
                session.revoke()
                with closing(sqlite3.connect(Path(tmp) / "learning.db")) as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM shadow_reviews").fetchone()[0], 0)
            finally:
                session.close()
