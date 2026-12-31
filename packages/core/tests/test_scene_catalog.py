"""Only separately reviewed, source-bound masked examples can extend the classifier."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

import cv2
import numpy as np

from game_packs import builtins_registry
from game_packs.sgbh.agent.demonstration import automate
from game_packs.sgbh.agent.observation import Observation
from gui_agent.session import Scope, Storage, SessionPool
from gui_agent.teaching import TeachingManager
from gui_agent.training import TrainingPipeline, write_package
from gui_agent.models import ModelManager


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.t = self.open()
        self.store = self.t.store
        self.assertTrue(hasattr(self.t, "scenes"), "missing private scene review catalog")
        self.c = self.t.scenes

    def open(self, game="sgbh", account="a", role="r"):
        t = TeachingManager(Storage(self.root, Scope(game, account, role)), SessionPool(), builtins_registry())
        t.authorize()
        self.addCleanup(t.close)
        return t

    def save(self, color, name="建筑升级", batch=None):
        im = np.zeros((846,476,3),np.uint8)
        im[90:685,32:421] = (color, 150, 15)
        state = Observation("discovery","unknown",png=cv2.imencode(".png",im)[1].tobytes())
        self.store.save_observation(self.t.grant,state,"自定义:"+name,None,None,confirmed=True,
                                    source_session=batch or uuid4().hex)
        return next(i for i in self.c.items() if self.c.image(i)==state.png)

    def base(self):
        for v in range(2):
            for kind in ("city","world"):
                self.store.collect(self.t.grant, automate(kind,True,(v,3),v),
                                   source="auto", capture_session=uuid4().hex)
        for i in self.store.samples(self.t.grant):
            self.store.review(self.t.grant,i.id,scene=i.scene,control=i.control,box=i.box,
                              status="approved",revision=i.revision)
        return self.store.freeze(self.t.grant)

    def plan(self, dataset):
        run = uuid4().hex
        self.t.link_candidate(dataset, run)
        return TrainingPipeline.inspect(dataset,self.t.context.scope,self.t.context.goal,dataset.name,run)

    def test_private_review_needs_permission_and_latest_version(self):
        item = self.save(31)
        self.assertEqual(item.status,"pending")
        for other in (self.open(account="b"), self.open(role="z")):
            self.assertEqual(other.scenes.items(),[])
            with self.assertRaises(ValueError):
                other.scenes.review(item,"train",confirmed=True)
        self.assertIsNone(self.open("wjdr").scenes)
        with self.assertRaises(ValueError):
            self.c.review(item,"train")
        for invalid in (("购买","点击",(1,1,15,15)),("升级","点击",(0,20,700,90)),
                        ("升级","运行脚本",(110,100,12,23))):
            with self.assertRaises(ValueError):
                self.c.review(item,"train",marks=(invalid,),confirmed=True)
        marks = (("升级","点击",(100,200,75,60)),("返回","返回",(15,500,35,29)))
        updated = self.c.review(item,"train",marks=marks,confirmed=True)
        self.assertEqual(updated.marks,marks)
        with self.assertRaises(ValueError):
            self.c.review(item,"val",confirmed=True)
        self.assertEqual(self.c.history(updated),[updated,item])
        corrected = self.c.review(updated,"pending",label="自定义:建筑详情")
        self.assertEqual(self.store.scene_names(self.t.grant),["自定义:建筑详情"])
        self.assertEqual(self.c.review(corrected,"rejected").status,"rejected")

    def test_holdout_must_use_different_capture_round(self):
        batch = uuid4().hex
        self.base()
        first = self.save(30,batch=batch)
        self.c.review(first,"train",confirmed=True)
        second = self.save(200,batch=batch)
        with self.assertRaises(ValueError):
            self.c.review(second,"val",confirmed=True)
        with self.assertRaises(ValueError):
            self.store.freeze(self.t.grant,include_scenes=True)
        self.assertEqual(self.save(30).source,batch)

    def test_one_image_in_two_batches_does_not_bridge_train_and_val(self):
        batch = uuid4().hex
        self.c.review(self.save(31),"train",confirmed=True)
        self.save(31,batch=batch)
        other = self.save(204,batch=batch)
        with self.assertRaises(ValueError):
            self.c.review(other,"val",confirmed=True)

    def test_unknown_is_not_a_trainable_label_and_needs_renaming(self):
        state = Observation("discovery","unknown",png=self.c.image(self.save(120)))
        self.store.save_observation(self.t.grant,state,"unknown",None,None,confirmed=True,
                                    source_session=uuid4().hex)
        self.assertEqual(len(self.c.items()),1)
        item = self.c.items()[0]
        with self.assertRaises(ValueError):
            self.c.review(item,"train",confirmed=True)
        self.assertEqual(self.c.review(item,"pending",label="自定义:城墙详情").status,"pending")

    def test_revoking_or_relabeling_invalidates_only_dependent_model(self):
        old = self.plan(self.base())
        self.c.review(self.save(32),"train",confirmed=True)
        val = self.c.review(self.save(212),"val",confirmed=True)
        self.save(111,"科技研究")
        default = self.plan(self.store.freeze(self.t.grant))
        self.assertEqual(default.labels,["city","world","drawer","notice"])
        plan = self.plan(self.store.freeze(self.t.grant,include_scenes=True))
        self.assertEqual(plan.labels,default.labels+["自定义:建筑升级"])
        self.assertEqual(plan.counts,(6,6))
        self.assertEqual(len(self.c.validation(plan.directory)),1)
        model = plan.output
        model.mkdir(parents=True)
        (model/"model.pt").write_bytes(b"local")
        (model/"metrics.json").write_text(json.dumps(dict(classes=plan.labels,
            dataset_sha256=plan.manifest_sha256,architecture="mobilenet_v3_small")))
        write_package(model,plan)
        manager = ModelManager(self.t)
        manager.register(model)
        manager.activate(model,reviewed=True)
        self.assertEqual(manager.active(),model)
        self.assertEqual(self.save(212,"城墙详情").status,"pending")
        self.assertFalse(plan.directory.exists())
        self.assertIsNone(manager.active())
        self.assertFalse(manager.valid(model))
        default.check()
        old.check()
        with self.assertRaises(ValueError):
            self.c.image(val)

    def test_invalidation_protects_frozen_data_and_revoke_erases_files(self):
        self.base()
        self.c.review(self.save(25),"train",confirmed=True)
        self.c.review(self.save(200),"val",confirmed=True)
        plan = self.plan(self.store.freeze(self.t.grant,include_scenes=True))
        with self.t.transaction(write=True) as db:
            db.execute("UPDATE shadow_reviews SET png=x'0001'")
        with self.assertRaises(ValueError):
            plan.check()
        self.t.revoke()
        self.assertFalse(plan.directory.exists())
        self.assertFalse(list(self.root.rglob("*.png")))
