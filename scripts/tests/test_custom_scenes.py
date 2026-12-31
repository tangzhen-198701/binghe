"""Temporary profiles and drawn scenes only. Never attach a window or a game."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT/"packages/core"),str(ROOT/"apps/desktop")]
from game_packs.sgbh.agent.observation import Observation
from gui_agent.session import Scope, Storage
from learning_center.session import Session


def frame(i):
    im = np.zeros((846,476,3),np.uint8)
    im[100:705,50:426] = (40+10*i,50,230)
    for y in range(145,620,95):
        cv2.rectangle(im,(110,y+i*2),(345,y+40+i*2),(240,231,72),-1)
    return Observation("discovery","unknown",png=cv2.imencode(".png",im)[1].tobytes())


def baseline(s):
    for i in range(4):
        s.collect_group(i)
    for item in s.items():
        s.review(item,item.scene,item.box,True)


class CustomScenes(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.storage = Storage(self.root, Scope("sgbh","example","role"))

    def test_trainer_and_reply_require_exact_profile_labels(self):
        from learning_center.lab import validate_reply
        from learning_center.training import split_counts
        from game_packs.sgbh.agent.validation import Example
        from scripts.train_agent_scene import read_dataset, TrainingError
        s = Session(self.storage.learning_root(),storage=self.storage)
        self.addCleanup(s.close)
        s.authorize()
        baseline(s)
        name = "自定义:建筑升级"
        for i,split in enumerate(("train","val")):
            s.store.save_observation(s.grant,frame(i*5),name,None,None,confirmed=True,source_session=uuid4().hex)
            s.teaching.scenes.review(s.teaching.scenes.items()[0],split,confirmed=True)
        self.assertTrue(hasattr(s,"freeze_scenes"),"training has no explicit mixed freeze")
        ds = s.freeze_scenes()
        plan = s.training_plan(s.new_output())
        self.assertEqual(read_dataset(ds,plan).classes,["city","world","drawer","notice",name])
        with self.assertRaises(TrainingError):
            read_dataset(ds)
        doc = json.loads((ds/"manifest.json").read_bytes())
        self.assertEqual(split_counts(doc,s.grant,plan.labels)[1][name],1)
        with self.assertRaises(ValueError):
            split_counts(doc,s.grant)
        case = Example("custom","建筑升级",name,frame(5).png,(0,0,476,846))
        reply = [[name,.97,name,.97]]
        with self.assertRaises(ValueError):
            validate_reply([case],reply)
        result = validate_reply([case],reply,plan.labels)[0]
        self.assertEqual(result["decision"],"match")
        self.assertEqual(validate_reply([case],[["city",.99,"city",.99]],plan.labels)[0]["decision"],"miss")
        with self.assertRaises(ValueError):
            validate_reply([case],[["自定义:其他",1,name,1]],plan.labels)

    def test_large_validation_batches_remain_bounded_and_ordered(self):
        from learning_center import lab
        from game_packs.sgbh.agent.validation import Example
        self.assertTrue(hasattr(lab,"chunks"))
        cases = [Example("custom",str(i),"A",bytes(900000),(0,0,476,846)) for i in range(11)]
        groups = list(lab.chunks(cases))
        self.assertGreater(len(groups),1)
        self.assertEqual([c for group in groups for c in group],cases)
        self.assertTrue(all(len(json.dumps(lab.batch(g)))<8*1024*1024 for g in groups))
        self.assertEqual([len(g) for g in lab.chunks([cases[0].__class__("custom","a","x",b"a",(1,1,3,3))]*68)],[64,4])

    @unittest.skipUnless(os.getenv("ICE_LEARNING_TK")=="1" and os.getenv("ICE_LEARNING_TRAIN_PYTHON"),
                         "opt in to the isolated CPU trainer and Tk")
    def test_shadow_to_review_to_cpu_and_comparison(self):
        import tkinter as tk
        from learning_center.app import Center
        from learning_center.observer import Result
        win = tk.Tk()
        app = Center(win,self.storage.learning_root(),Path(os.environ["ICE_LEARNING_TRAIN_PYTHON"]),
                     storage=self.storage)
        self.addCleanup(app.close)
        errors = []
        win.report_callback_exception = lambda _,err,tb: errors.append(err)

        def wait(page):
            limit = time.monotonic()+140
            while page.busy:
                win.update()
                if errors:
                    raise errors[0]
                self.assertLess(time.monotonic(),limit)
                time.sleep(.025)
            win.update()
            self.assertEqual(errors,[])

        def train():
            app.training.device.set("cpu")
            app.training.epochs.set("3")
            app.training.train()
            wait(app.training)
            self.assertIsNotNone(app.training.output,app.footer["text"])
            return app.training.output

        with patch("tkinter.messagebox.askyesno",return_value=True):
            app.consent.invoke()
            s = app.session
            self.assertIn("scenes",app.pages)
            baseline(s)
            app.show("training")
            app.training.freeze()
            original = train()
            for i in range(6):
                app.show("shadow")
                page = app.shadow
                page.grant = s.grant
                page.source_session = uuid4().hex
                page.rows.append(Result(frame(i),"discovery"))
                page.listing.insert("end","offline")
                page.listing.selection_set(0)
                page.inspect()
                with patch("tkinter.simpledialog.askstring",return_value="建筑升级"):
                    page.new_scene()
                page.save()
                app.show("scenes")
                catalog = app.scenes
                self.assertEqual(catalog.item.status,"pending")
                catalog.control.insert(0,"升级")
                catalog.mark((135,150,112,28))
                catalog.add_mark()
                catalog.split.current(int(i==5))
                catalog.approve.invoke()
                win.update()
                self.assertFalse(errors)
                self.assertEqual(catalog.item.status,"val" if i==5 else "train")
                self.assertEqual(catalog.item.marks[0][0],"升级")
            catalog.freeze.invoke()
            self.assertEqual(app.current,"training",app.footer["text"])
            self.assertEqual(len(json.loads((s.snapshot/"manifest.json").read_bytes())["samples"]),26)
            candidate = train()
            self.assertTrue(s.models.valid(original))
            self.assertTrue(s.models.valid(candidate))
            app.show("lab")
            lab = app.lab
            self.assertEqual(lab.metrics[candidate]["classes"][-1],"自定义:建筑升级")
            for folder in (original,candidate):
                lab.versions.current(lab.models.index(folder))
                lab.select_model()
                lab.start()
                wait(lab)
                self.assertEqual(len(lab.results),37,app.footer["text"])
                lab.check_custom.invoke()
                wait(lab)
                self.assertEqual(len(lab.custom_cache[folder]),1,app.footer["text"])
            self.assertEqual(lab.custom_cache[original][0]["decision"],"miss")
            self.assertEqual(lab.compare.size(),2)
            self.assertIsNone(s.models.active())
            s.store.save_observation(s.grant,frame(8),"unknown",None,None,confirmed=True,source_session=uuid4().hex)
            app.show("scenes")
            self.assertEqual(app.scenes.item.label,"unknown")
            app.scenes.try_one.invoke()
            wait(lab)
            self.assertEqual(app.current,"lab")
            self.assertEqual(len(lab.results),1)
            self.assertEqual(lab.results[0]["decision"],"suggest")
            self.assertEqual(s.teaching.scenes.items()[0].status,"pending")
            app.show("scenes")
            app.scenes.listing.selection_clear(0,"end")
            app.scenes.listing.selection_set(1)
            app.scenes.select()
            app.scenes.reject.invoke()
            self.assertFalse(s.models.valid(candidate))
            self.assertTrue(s.models.valid(original))
            self.assertFalse(errors)
