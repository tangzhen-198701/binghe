"""Learning workspace. No access to a browser, profile, device or gameplay worker."""
import re
from pathlib import Path
from uuid import uuid4

from game_packs import SGBH, builtins_registry
from gui_agent.session import SessionPool
from gui_agent.teaching import TeachingManager
from gui_agent.experience import ExperienceManager
from gui_agent.learning_store import Store
from gui_agent.models import ModelManager
from gui_agent.training import TrainingPipeline
from .job import cleanup_staging


class Session:
    def __init__(self, root: Path, *, storage=None, pool=None):
        self.root = root.resolve()
        self.storage = storage
        self.pool = pool or SessionPool()
        self.registry = builtins_registry()
        self.spec = self.registry.manifest(storage.scope.game_id) if storage else SGBH
        if storage and self.root != storage.learning_root().resolve():
            raise ValueError("档案路径与所选游戏不符。")
        self.queue = self.spec == SGBH
        self.teaching = self.experience = self.models = None
        self.store = None if storage else Store(root)
        self.closed = False
        self.grant = None
        self.demo = None
        self.snapshot = None

    def close(self):
        self.cancel_demo()
        self.closed = True
        if self.teaching:
            self.teaching.close()
        elif self.store:
            self.store.close()
        self.grant = self.snapshot = None

    def authorize(self, *, existing_only=False):
        if self.closed:
            raise ValueError("学习窗口已关闭。")
        if self.grant:
            self.require()
            return
        if self.storage:
            if self.teaching:
                self.teaching.close()
            self.teaching = TeachingManager(self.storage, self.pool, self.registry)
            self.grant = self.teaching.authorize(existing_only=existing_only)
            self.store = self.teaching.store
            self.experience = ExperienceManager(self.teaching)
            self.models = ModelManager(self.teaching)
        else:
            self.grant = self.store.grant()
        self.snapshot = self.store.latest_snapshot(self.grant)

    def require(self):
        if not self.grant or self.store.active() != self.grant:
            raise ValueError("请先确认本地采集授权。")
        return self.grant

    def start(self, map_kind="city", notice=True, count=(2, 3), variant=0):
        if not self.queue:
            raise ValueError("当前包不支持动作示教。")
        from game_packs.sgbh.agent.demonstration import Demo
        self.require()
        self.demo = Demo(map_kind, notice, count, variant)

    def cancel_demo(self):
        self.demo = None

    def click(self, x, y):
        grant = self.require()
        if self.demo is None:
            raise ValueError("请先开始演示。")
        self.demo.click(x, y)
        if self.demo.done:
            episode = self.demo.finish()
            self.demo = None
            return self.store.collect(grant, episode)
        return None

    def collect_group(self, variant):
        if not self.queue:
            raise ValueError("当前包不支持队列采集。")
        from game_packs.sgbh.agent.demonstration import automate
        grant = self.require()
        capture = uuid4().hex  # One independent simulator group per theme, both maps together.
        for kind in ("city", "world"):
            episode = automate(kind, True, (variant % 4, 3), variant)
            self.store.collect(grant, episode, source="auto", capture_session=capture)

    def items(self):
        return self.store.samples(self.require()) if self.grant else []

    def ids(self):
        return self.store.episodes(self.require()) if self.grant else []

    def replay(self, key):
        return self.store.episode(self.require(), key)

    def image(self, key):
        return self.store.image(self.require(), key)

    def history(self, key):
        return self.store.history(self.require(), key)

    def review(self, item, scene, box, approved):
        if self.storage and (not self.teaching or item.binding is not self.teaching.context):
            raise ValueError("样本来自其他会话，请重新选择。")
        from game_packs.sgbh.agent.learning_media import CONTROLS
        updated = self.store.review(self.require(), item.id, scene=scene, control=CONTROLS[scene],
                                    box=box, status="approved" if approved else "rejected",
                                    revision=item.revision)
        self.snapshot = None
        return updated

    def freeze(self):
        self.snapshot = self.store.freeze(self.require())
        return self.snapshot

    def freeze_scenes(self):
        self.snapshot = self.store.freeze(self.require(),include_scenes=True)
        return self.snapshot

    def model_dir(self):
        grant = self.require()
        if not re.fullmatch("[a-f0-9]{32}", grant):
            raise ValueError("授权标识无效。")
        folder = self.root / "models" / grant
        if folder.resolve() != folder:
            raise ValueError("不能使用链接目录保存模型。")
        return folder

    def new_output(self):
        if not self.snapshot or not (self.snapshot / "manifest.json").is_file():
            raise ValueError("请先冻结已审核的样本。")
        key = uuid4().hex
        if self.teaching:
            self.teaching.link_candidate(self.snapshot, key)
        return self.model_dir() / key

    def training_plan(self, output):
        if not self.storage:
            return None
        self.require()
        try:
            plan = TrainingPipeline.inspect(self.snapshot, self.storage.scope, self.teaching.context.goal,
                                            self.snapshot.name, output.name)
            if plan.output != output or plan.grant != self.grant:
                raise ValueError
            return plan
        except ValueError as exc:
            if str(exc) == "source_split":
                raise ValueError("同一采集会话跨训练和验证集，请分组重新采集。") from exc
            raise ValueError("快照来源、授权或标签不符，请重新审核。") from exc

    def revoke(self):
        """The UI stops its child worker before revoking. Keep unrelated files."""
        if self.teaching:
            with self.pool.guard(self.teaching.context):
                return self._revoke()
        self._revoke()

    def _revoke(self):
        self.cancel_demo()
        folder = self.model_dir()
        if folder.is_dir():
            cleanup_staging(folder)
            for run in folder.iterdir():
                if not re.fullmatch("[a-f0-9]{32}", run.name) or run.resolve() != run or not run.is_dir():
                    continue
                for name in ("model.pt", "metrics.json", "scene.json"):
                    (run / name).unlink(missing_ok=True)
                if not any(run.iterdir()):
                    run.rmdir()
        if self.teaching:
            self.teaching.revoke()
            self.teaching = self.experience = self.store = self.models = None
        else:
            self.store.revoke(self.require())
        self.grant = self.snapshot = None
