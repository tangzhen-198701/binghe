"""Explicit Tk smoke test. Only clicks the learning center's in-memory simulation."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packages/core"))
sys.path.insert(0, str(ROOT / "apps/desktop"))


@unittest.skipUnless(os.getenv("ICE_LEARNING_TK") == "1", "opt in to Tk window tests")
class CenterUITest(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from learning_center.app import Center
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = tk.Tk()
        self.errors = []
        python = Path(os.getenv("ICE_LEARNING_TRAIN_PYTHON", sys.executable))
        self.app = Center(self.root, Path(temp.name), python)
        self.root.report_callback_exception = lambda _, e, trace: self.errors.append(e)
        self.addCleanup(self.app.close)
        self.root.geometry("1024x700")
        self.root.update()

    def wait_until(self, test, limit=30):
        end = time.monotonic() + limit
        while not test():
            self.root.update()
            if self.errors:
                raise self.errors[0]
            self.assertLess(time.monotonic(), end)
            time.sleep(.02)
        self.root.update()

    def test_gestures_to_model(self):
        app = self.app
        self.assertIsNone(app.session.grant)
        with patch("tkinter.messagebox.askyesno", return_value=True):
            app.consent.invoke()
        capture = app.capture
        capture.begin.invoke()
        self.root.update()
        for point in [(420, 184), (20, 382), (248, 382)]:
            x, y = capture.viewer.project(*point)
            capture.viewer.event_generate("<ButtonPress-1>", x=x, y=y)
            self.root.update()
        self.assertFalse(self.errors)
        self.assertEqual(len(app.session.ids()), 1)
        self.assertEqual(len(app.session.items()), 3)
        capture.batch.invoke()
        self.wait_until(lambda: not capture.busy)
        self.assertGreaterEqual(len(app.session.items()), 20)
        app.show("review")
        self.root.update()
        review = app.review
        key = review.item.id
        v = review.viewer
        for event, point in (("<ButtonPress-1>", (12, 34)), ("<B1-Motion>", (42, 68)),
                             ("<ButtonRelease-1>", (42, 68))):
            x, y = v.project(*point)
            v.event_generate(event, x=x, y=y)
            self.root.update()
        review.accept.invoke()
        history = app.session.history(key)
        self.assertEqual(history[-1].status, "approved")
        self.assertNotEqual(history[0].box, history[1].box)
        for _ in range(len(app.session.items())-1):
            review.accept.invoke()
            self.root.update()
        self.assertTrue(all(i.status == "approved" for i in app.session.items()))
        app.show("training")
        self.root.update()
        app.training.freeze()
        self.assertTrue(app.session.snapshot.is_dir())
        if os.getenv("ICE_LEARNING_TRAIN_PYTHON"):
            app.training.epochs.set(1)
            app.training.train()
            self.wait_until(lambda: not app.training.busy, limit=150)
            self.assertEqual(len(list(app.session.model_dir().glob("*/model.pt"))), 1)
            app.training.epochs.set(2)
            with patch("tkinter.messagebox.askyesno", return_value=False) as confirm:
                app.training.train()
                confirm.assert_called_once()
            self.assertFalse(app.training.busy)
            app.training.resume.set(True)
            app.training.train()
            self.wait_until(lambda: not app.training.busy, limit=150)
            self.assertEqual(len(list(app.session.model_dir().glob("*/model.pt"))), 2)
            app.show("lab")
            self.root.update()
            app.lab.start()
            self.wait_until(lambda: not app.lab.busy, limit=60)
            self.assertEqual(len(app.lab.results), 37)
            self.assertEqual(sum(r["decision"] == "blocked" for r in app.lab.results), 9)
            self.assertTrue(any(app.lab.chart.type(i) == "line" for i in app.lab.chart.find_all()))
            app.lab.versions.current(1)
            app.lab.select_model()
            app.lab.start()
            self.wait_until(lambda: not app.lab.busy, limit=60)
            self.assertEqual(app.lab.compare.size(), 2)
        original_count = len(app.session.items())
        app.show("shadow")
        self.root.update()
        page = app.shadow
        from game_packs.sgbh.tasks.report.quest import reference
        import cv2
        source = Path(self.app.session.root) / "fixture.png"
        import numpy as np
        from learning_center.calibration import Calibration
        window = np.full((1080, 1920, 3), 235, np.uint8)
        window[182:1028,484:960] = reference("raid35")
        source.write_bytes(cv2.imencode(".png", window)[1].tobytes())
        with patch("tkinter.filedialog.askopenfilename", return_value=str(source)), \
                patch("tkinter.messagebox.askyesno", return_value=True):
            page.adjust.invoke()
            self.root.update()
            dialog = next(w for w in self.root.winfo_children() if isinstance(w, Calibration))
            self.assertEqual(dialog.draw().box, (484,182,476,846))
            dialog.set_box((0,0,1920,1080))
            self.assertIsNone(dialog.draw())
            dialog.set_box((484,182,476,846))
            dialog.confirm()
            self.root.update()
            self.assertEqual(page.device.current(), 1)
            page.forget.invoke()
            self.assertEqual(page.device.current(), 0)
        with patch("tkinter.messagebox.askyesno", return_value=False):
            page.begin([source])
        self.assertFalse(page.busy)
        self.assertFalse(page.rows)
        if os.getenv("ICE_LEARNING_TRAIN_PYTHON"):
            page.model.current(1)
        with patch("tkinter.messagebox.askyesno", return_value=True), \
                patch("game_packs.sgbh.tasks.daily.daily.Reader.labels", return_value=[("城池", 200, 260)]):
            page.begin([source])
            self.wait_until(lambda: not page.busy, limit=90)
        self.assertEqual(page.rows[0].state.scene, "city")
        self.assertEqual(page.rows[0].state.region.box, (484,182,476,846))
        if os.getenv("ICE_LEARNING_TRAIN_PYTHON"):
            self.assertIsNotNone(page.rows[0].prediction)
        base = page.rows[0].state.png
        self.assertNotEqual(base, page.rows[0].original)
        from learning_center.viewer import decode
        self.assertTrue(page.full_preview)
        self.assertEqual(page.viewer._image.tobytes(), decode(page.rows[0].original).tobytes())
        page.label.current(2)
        page.commit.invoke()
        self.assertFalse(page.full_preview)
        self.assertEqual(app.session.store.review_count(app.session.require()), 0)
        self.assertEqual(page.viewer._image.tobytes(), decode(base).tobytes())
        page.original_btn.invoke()
        self.assertTrue(page.full_preview)
        page.original_btn.invoke()
        self.assertFalse(page.full_preview)
        page.mask((280, 380, 90, 60))
        self.assertEqual(page.viewer._image.crop((280, 380, 370, 440)).getbbox(), None)
        page.undo()
        self.assertEqual(page.rows[0].state.png, base)
        self.assertEqual(page.viewer._image.crop((0, 0, 70, 70)).getbbox(), None)
        page.mask((280, 380, 90, 60))
        page.label.current(2)
        with patch("tkinter.messagebox.askyesno", return_value=True):
            page.save()
        self.assertEqual(app.session.store.review_count(app.session.require()), 1)
        self.assertIsNone(page.rows[0].original)
        self.assertEqual(len(app.session.items()), original_count)
        with patch("tkinter.messagebox.askyesno", return_value=True):
            page.history()
        self.assertEqual(page.label.current(), 2)
        self.assertIsNone(page.rows[0].original)
        with patch("tkinter.messagebox.askyesno", return_value=True), \
                patch("game_packs.sgbh.tasks.daily.daily.Reader.labels",return_value=[("锻造大师礼包",120,90), ("特惠限购",220,650)]):
            page.begin([source])
            self.wait_until(lambda: not page.busy)
        self.assertEqual(page.rows[0].status,"paid")
        self.assertTrue(page.full_preview)
        page.expire_originals()
        self.assertFalse(page.full_preview)
        self.assertIsNone(page.rows[0].original)
        self.assertTrue(page.rows[0].state.png)
        self.assertEqual(page.commit["state"],"disabled")
        self.assertEqual(page.create["state"],"disabled")
        from learning_center.browser_frames import BrowserWindow
        target = BrowserWindow(10, 20, "三国冰河时代 - Google Chrome")
        unknown = np.full((846,476,3), 140, np.uint8)
        unknown[310:500,130:300] = 50
        page.discover.set(True)
        with patch("learning_center.shadow_page.windows", return_value=[target]), \
                patch.object(BrowserWindow, "capture", return_value=unknown), \
                patch("tkinter.messagebox.askyesno", return_value=True), \
                patch("game_packs.sgbh.tasks.daily.daily.Reader.labels", return_value=[("建筑详情",200,220)]), \
                patch("tkinter.simpledialog.askstring", return_value="建筑详情"):
            page.live.invoke()
            self.wait_until(lambda: not page.busy)
            self.assertEqual(page.rows[0].status, "discovery")
            self.assertIsNone(page.rows[0].prediction)
            page.create.invoke()
            self.assertEqual(page.label.get(), "建筑详情")
            page.commit.invoke()
            self.assertFalse(page.full_preview)
            page.commit.invoke()
            page.history()
            self.assertEqual(page.label.get(), "建筑详情")
            self.assertEqual(len(app.session.items()), original_count)
        page.discover.set(False)
        page.model.current(0)
        with patch("tkinter.messagebox.askyesno", return_value=True), \
                patch("game_packs.sgbh.tasks.daily.daily.Reader.labels", return_value=[("城池", 200, 260)]):
            page.begin([source], watch=True)
            self.wait_until(lambda: bool(page.rows))
            page.pause()
        self.assertFalse(page.busy)
        self.assertEqual(len(page.rows), 1)
        with patch("tkinter.messagebox.askyesno", return_value=True):
            page.begin([source], watch=True)
            page.cancel()
        self.assertFalse(page.busy)
        self.assertFalse(page.rows)
        with patch("tkinter.messagebox.askyesno", return_value=True):
            app.consent.invoke()
        self.root.update()
        self.assertIsNone(app.session.grant)
        self.assertFalse(list(app.session.root.glob("models/*/*/model.pt")))
        self.assertFalse(self.errors)
