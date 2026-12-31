"""Opt-in review ledger in the existing profile Store. No executor or training imports."""
from dataclasses import asdict, dataclass, field
from functools import partial
from hashlib import sha256
import json
from pathlib import Path
import re
from uuid import uuid4

from .learning_store import Store
from .scene_catalog import SceneCatalog, SCHEMA as SCENE_SCHEMA, identity
from .session import RunContext, SessionPool, Storage, _check_path
from .settings import Settings


_SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS learning_owner(
    singleton INTEGER PRIMARY KEY CHECK(singleton=1), game TEXT, account TEXT, profile TEXT, goal TEXT);
CREATE TABLE IF NOT EXISTS lessons(
    id TEXT NOT NULL, revision INTEGER NOT NULL, grant_id TEXT NOT NULL REFERENCES consent ON DELETE CASCADE,
    session TEXT NOT NULL, goal TEXT NOT NULL, pack TEXT NOT NULL, rules TEXT NOT NULL,
    kind TEXT NOT NULL, scene TEXT NOT NULL, level TEXT NOT NULL, value TEXT NOT NULL,
    status TEXT NOT NULL, evidence TEXT NOT NULL, publication TEXT NOT NULL,
    created TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(id,revision));
CREATE INDEX IF NOT EXISTS lessons_owner ON lessons(grant_id,goal,kind);
CREATE TABLE IF NOT EXISTS lesson_exports(
    snapshot TEXT NOT NULL, id TEXT NOT NULL, revision INTEGER NOT NULL,
    PRIMARY KEY(snapshot,id), FOREIGN KEY(id,revision) REFERENCES lessons ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS dataset_origins(
    dataset TEXT PRIMARY KEY, grant_id TEXT NOT NULL REFERENCES consent ON DELETE CASCADE,
    pack TEXT NOT NULL, rules TEXT NOT NULL, manifest_digest TEXT NOT NULL, origin_digest TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS candidate_origins(
    run TEXT PRIMARY KEY, dataset TEXT NOT NULL REFERENCES dataset_origins ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS model_packages(
    run TEXT PRIMARY KEY REFERENCES candidate_origins ON DELETE CASCADE, digest TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS model_selection(
    grant_id TEXT PRIMARY KEY REFERENCES consent ON DELETE CASCADE,
    active TEXT, previous TEXT, generation INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS capture_sessions(
    episode TEXT PRIMARY KEY REFERENCES episodes ON DELETE CASCADE, source_session TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS episode_origins(
    id TEXT PRIMARY KEY REFERENCES episodes ON DELETE CASCADE,
    session TEXT NOT NULL, pack TEXT NOT NULL, rules TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS annotation_origins(
    id TEXT NOT NULL, revision INTEGER NOT NULL, session TEXT NOT NULL, pack TEXT NOT NULL, rules TEXT NOT NULL,
    PRIMARY KEY(id,revision), FOREIGN KEY(id,revision) REFERENCES annotations ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS step_origins(
    lesson TEXT NOT NULL, sample TEXT NOT NULL, revision INTEGER NOT NULL,
    PRIMARY KEY(lesson,sample), FOREIGN KEY(sample,revision) REFERENCES annotations ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS advice.cards(
    token TEXT PRIMARY KEY, level TEXT NOT NULL, game TEXT NOT NULL, goal TEXT NOT NULL,
    pack TEXT NOT NULL, rules TEXT NOT NULL, topic TEXT NOT NULL, code TEXT NOT NULL);
"""
_LATEST = """SELECT l.* FROM lessons l WHERE grant_id=? AND goal=?
             AND revision=(SELECT MAX(revision) FROM lessons WHERE id=l.id)"""


@dataclass(frozen=True, slots=True)
class Record:
    # Open an old record under a fresh binding before editing it.
    context: RunContext = field(repr=False)
    id: str
    revision: int
    kind: str
    scene: str
    level: str
    value: str
    status: str
    evidence: str
    session: str
    pack: str
    rules: str
    created: str

    def compatible(self):
        return self.pack == self.context.pack_version and self.rules == self.context.rules_version


class TeachingManager:
    """One authorized learning window. Opening a manager alone has no side effects."""
    def __init__(self, storage: Storage, pool: SessionPool, registry):
        self.storage, self.pool, self.registry = storage, pool, registry
        self.context = self.store = self.grant = None
        self.spec = registry.manifest(storage.scope.game_id)

    def authorize(self, *, existing_only=False):
        if self.context is not None:
            raise ValueError("请先结束原示教会话。")
        pack = self.registry.resolve(self.spec.game_id)
        self.policy = pack.teaching
        self.pack = pack
        settings = Settings.for_pack(self.spec, enabled=True, mode="shadow", allowed_skills=(), max_inputs=0)
        ctx = self.pool.start(self.storage.scope, uuid4().hex, settings, self.spec.goals[0], "simulator")
        self.context = ctx
        try:
            with self.pool.guard(ctx):
                self.store = Store(self.storage.learning_root(), goal=ctx.goal,
                                   guard=partial(self.pool.guard, ctx))
                db = self.store._db
                db.execute("ATTACH DATABASE ? AS advice", (str(self.storage.advice_path()),))
                with db:
                    db.executescript(_SCHEMA + SCENE_SCHEMA)
                    owner = (*asdict(ctx.scope).values(), ctx.goal)
                    if existing_only and (not self.store.active() or
                            not db.execute("SELECT 1 FROM learning_owner").fetchone()):
                        raise ValueError("此操作需要已有档案和授权。")
                    db.execute("INSERT OR IGNORE INTO learning_owner VALUES (1,?,?,?,?)", owner)
                    if (tuple(db.execute("SELECT * FROM learning_owner").fetchone())[1:] != owner
                            or db.execute("SELECT 1 FROM consent WHERE scope<>?", (f"simulator/{ctx.goal}",)).fetchone()):
                        raise ValueError("学习库归属与当前档案不一致。")
                self.store.learning = self
                self.grant = self.store.active() if existing_only else self.store.grant()
                self._require()
                self.scenes = SceneCatalog(self) if self.spec.scene else None
                return self.grant
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.context is not None:
            self.pool.end(self.context)
            if self.store is not None:
                self.store.close()
        self.context = self.store = self.grant = None

    def revoke(self):
        self._require()
        self.store.revoke(self.grant)
        self.close()

    def _require(self):
        if not self.grant or self.context is None:
            raise ValueError("请先授权当前档案。")

    def transaction(self, *, write=False):
        self._require()
        return self.store._authorized(self.grant, write=write)

    def _record(self, row):
        return Record(self.context, **{k: row[k] for k in Record.__dataclass_fields__ if k != "context"})

    def _current(self, db, item):
        if type(item) is not Record or item.context is not self.context:
            raise ValueError("档案或会话已切换，请重新选择。")
        row = db.execute(_LATEST + " AND l.id=?", (self.grant, self.context.goal, item.id)).fetchone()
        if row is None or self._record(row) != item:
            raise ValueError("记录已更新，请刷新后重试。")
        return row

    def entries(self, *, tips=False):
        with self.transaction() as db:
            return [self._record(r) for r in db.execute(
                _LATEST + " AND (kind='tip')=? ORDER BY l.rowid DESC",
                (self.grant, self.context.goal, tips))]

    def history(self, item):
        with self.transaction() as db:
            self._current(db, item)
            return [self._record(r) for r in db.execute(
                "SELECT * FROM lessons WHERE id=? AND grant_id=? ORDER BY revision", (item.id, self.grant))]

    def _validate(self, kind, scene, level, value, evidence):
        if scene not in self.policy.scenes or type(value) is not str:
            raise ValueError("场景或标注类型不匹配。")
        if kind == "tip":
            from .experience import validate_tip
            validate_tip(self.policy, scene, level, value)
            return
        if level != "private":
            raise ValueError("示教记录只能保存在本档案。")
        if kind == "scene" and value in self.policy.scenes:
            return
        if kind == "field" and scene == self.policy.quantity_scene and re.fullmatch("0|[1-9][0-9]{0,5}", value):
            return
        if kind == "box" and re.fullmatch(r"[0-9]{1,4}(,[0-9]{1,4}){3}", value):
            x, y, w, h = map(int, value.split(","))
            width, height = self.policy.size
            if x < x+w <= width and y < y+h <= height:
                return
        if kind == "skill" and evidence and value in self.spec.skills:
            return
        raise ValueError("请核对场景、数值、框或完整的动作前后帧。")

    def record(self, scene, kind, value, *, field_id=None):
        self._require()
        if kind not in ("scene", "field", "box"):
            raise ValueError("动作必须从已有演示轨迹中单独选取。")
        if field_id is not None and (kind != "field" or field_id not in dict(self.policy.fields)):
            raise ValueError("所选字段不属于当前游戏。")
        return self._create(scene, kind, "private", value, f"field/{field_id}" if field_id else "")

    def from_step(self, episode_id, index):
        self._require()
        if not self.spec.skills:
            raise ValueError("只读游戏包没有可标注动作。")
        episode = self.store.episode(self.grant, episode_id)
        scene, skill = self.pack.step_evidence(episode, index)
        with self.transaction(write=True) as db:
            ctx = self.context
            source = db.execute("""SELECT payload FROM episodes JOIN episode_origins USING(id)
                WHERE id=? AND grant_id=? AND pack=? AND rules=?""",
                (episode_id, self.grant, ctx.pack_version, ctx.rules_version)).fetchone()
            if not source:
                raise ValueError("该演示缺少当前版本的来源，请重新演示。")
            before, after, *_ = json.loads(source[0])[-1][index]
            step = episode.steps[index]
            refs = []
            for sample, shot in ((before, step.before), (after, step.after)):
                row = db.execute("""SELECT a.*, o.pack, o.rules FROM annotations a
                    JOIN annotation_origins o USING(id,revision) JOIN samples USING(id)
                    WHERE id=? AND grant_id=? ORDER BY revision DESC LIMIT 1""",
                    (sample, self.grant)).fetchone()
                if (not row or row["status"] == "rejected" or row["scene"] != shot.scene
                        or row["control"] != shot.control or tuple(json.loads(row["box"])) != shot.box
                        or (row["pack"], row["rules"]) != (ctx.pack_version, ctx.rules_version)):
                    raise ValueError("来源样本已变更，请重新核对演示。")
                refs.append((sample, row["revision"]))
            entry = self._append(db, uuid4().hex, 1, "skill", scene, "private", skill,
                                 "pending", f"{episode_id}/{index}")
            db.executemany("INSERT INTO step_origins VALUES (?,?,?)",
                           [(entry.id, sample, rev) for sample, rev in refs])
            return entry

    def invalidate_sample(self, db, sample_id):
        related = db.execute(_LATEST + """ AND status IN ('pending','approved')
            AND l.id IN (SELECT lesson FROM step_origins WHERE sample=?)""",
            (self.grant, self.context.goal, sample_id)).fetchall()
        for row in related:
            item = self._record(row)
            self._clear_exports(db, item.id)
            self._append(db, item.id, item.revision+1, item.kind, item.scene,
                         item.level, item.value, "disabled", item.evidence)

    def _create(self, scene, kind, level, value, evidence=""):
        with self.transaction(write=True) as db:
            return self._append(db, uuid4().hex, 1, kind, scene, level, value, "pending", evidence)

    def _append(self, db, key, revision, kind, scene, level, value, status, evidence):
        ctx = self.context
        token = ""
        if status not in ("revoked", "disabled"):
            self._validate(kind, scene, level, value, evidence)
        if kind == "tip" and level != "private" and status == "approved":
            token = uuid4().hex
            topic = scene if level == "game" else "quantity"
            db.execute("INSERT INTO advice.cards VALUES (?,?,?,?,?,?,?,?)",
                       (token, level, ctx.scope.game_id, ctx.goal, ctx.pack_version, ctx.rules_version, topic, value))
        db.execute("""INSERT INTO lessons(id,revision,grant_id,session,goal,pack,rules,kind,scene,level,
                      value,status,evidence,publication) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                   (key, revision, self.grant, ctx.session_id, ctx.goal, ctx.pack_version, ctx.rules_version,
                    kind, scene, level, value, status, evidence, token))
        return self._record(db.execute("SELECT * FROM lessons WHERE id=? AND revision=?", (key, revision)).fetchone())

    def _change(self, item, status, value=None, *, share=False):
        with self.transaction(write=True) as db:
            row = self._current(db, item)
            if item.status == "revoked" or (not item.compatible() and status != "revoked"):
                raise ValueError("已撤销或版本不兼容，只能查阅。")
            if status == "approved" and (item.status != "pending" or
                                         (item.level != "private" and share is not True)):
                raise ValueError("共享经验需要明确确认发布范围。")
            if status == "disabled" and item.status != "approved":
                raise ValueError("只可禁用已审核的记录。")
            if status == "pending" and (item.kind == "skill" or value is None):
                raise ValueError("动作纠错需撤销后重新选择演示步骤。")
            if status in ("pending", "approved"):
                self._validate(item.kind, item.scene, item.level,
                               item.value if value is None else value, item.evidence)
            if row["publication"]:
                db.execute("DELETE FROM advice.cards WHERE token=?", (row["publication"],))
            self._clear_exports(db, item.id)
            return self._append(db, item.id, item.revision + 1, item.kind, item.scene, item.level,
                                item.value if value is None else value, status, item.evidence)

    def approve(self, item, *, share=False):
        return self._change(item, "approved", share=share)

    def correct(self, item, value):
        return self._change(item, "pending", value)

    def disable(self, item):
        return self._change(item, "disabled")

    def withdraw(self, item):
        return self._change(item, "revoked")

    def provenance(self, key):
        ctx = self.context
        return dict(version=1, scope=asdict(ctx.scope), session_id=ctx.session_id, grant_id=self.grant,
                    goal=ctx.goal, pack=ctx.pack_version, rules=ctx.rules_version, dataset_version=key)

    def bind_dataset(self, db, directory, rows, scenes=()):
        key = directory.name
        provenance = self.provenance(key)
        provenance["revisions"] = {row["id"]: row["revision"] for row in rows}
        if scenes:
            provenance["scene_reviews"] = identity(scenes)
        manifest = sha256((directory / "manifest.json").read_bytes()).hexdigest()
        provenance["manifest_sha256"] = manifest
        raw = json.dumps(provenance, sort_keys=True, indent=2).encode()
        with (directory / "scope.json").open("xb") as out:
            out.write(raw)
        db.execute("INSERT INTO dataset_origins VALUES (?,?,?,?,?,?)", (key, self.grant,
                   self.context.pack_version, self.context.rules_version, manifest, sha256(raw).hexdigest()))
        db.executemany("INSERT INTO scene_members VALUES (?,?,?,?)",
                       [(key,self.grant,r["digest"],r["revision"]) for r in scenes])

    def dataset_valid(self, db, directory):
        if (not re.fullmatch("[a-f0-9]{32}", directory.name)
                or directory.parent != self.store.root / "datasets" or directory.resolve() != directory):
            return False
        row = db.execute("""SELECT * FROM dataset_origins WHERE dataset=? AND grant_id=?
                            AND pack=? AND rules=?""", (directory.name, self.grant,
                            self.context.pack_version, self.context.rules_version)).fetchone()
        if not row:
            return False
        for filename, digest in (("manifest.json", row["manifest_digest"]), ("scope.json", row["origin_digest"])):
            path = directory / filename
            _check_path(path)
            if not path.is_file() or path.stat().st_size > 2097152 or sha256(path.read_bytes()).hexdigest() != digest:
                return False
        return True

    def link_candidate(self, directory, run):
        with self.transaction(write=True) as db:
            if not re.fullmatch("[a-f0-9]{32}", run) or not self.dataset_valid(db, directory):
                raise ValueError("冻结快照已变更或归属不明，请重新审核和冻结。")
            db.execute("INSERT INTO candidate_origins VALUES (?,?)", (run, directory.name))

    def candidate_valid(self, run):
        with self.transaction() as db:
            row = db.execute("SELECT dataset FROM candidate_origins WHERE run=?", (run,)).fetchone()
            return bool(row and self.dataset_valid(db, self.store.root / "datasets" / row[0]))

    def export(self) -> Path:
        """Only current, approved annotation revisions. Never include tips, pixels or user notes."""
        with self.transaction(write=True) as db:
            items = [self._record(row) for row in db.execute(
                _LATEST + " AND kind<>'tip' AND status='approved'", (self.grant, self.context.goal))]
            labels = [item for item in items if item.compatible()]
            if not labels:
                raise ValueError("本档案没有可导出的已审核标签。")
            key = uuid4().hex
            path = self._export_path(key)
            payload = self.provenance(key)
            payload["labels"] = [{name: getattr(r, name) for name in
                                  ("id", "revision", "kind", "scene", "value", "session", "evidence")}
                                 for r in labels]
            db.executemany("INSERT INTO lesson_exports VALUES (?,?,?)",
                           [(key, r.id, r.revision) for r in labels])
            with path.open("x", encoding="utf-8") as out:
                json.dump(payload, out, ensure_ascii=False, indent=2)
            return path

    def _export_path(self, key):
        if not re.fullmatch("[0-9a-f]{32}", key):
            raise ValueError("无效快照编号。")
        folder = self.store.root / "labels"
        _check_path(folder)
        folder.mkdir(exist_ok=True)
        return folder / (key + ".json")

    def _clear_exports(self, db, item_id=None):
        keys = db.execute("""SELECT DISTINCT snapshot FROM lesson_exports JOIN lessons USING(id,revision)
                             WHERE grant_id=? AND (? IS NULL OR id=?)""", (self.grant, item_id, item_id)).fetchall()
        for (key,) in keys:
            self._export_path(key).unlink(missing_ok=True)
            db.execute("DELETE FROM lesson_exports WHERE snapshot=?", (key,))

    def clear_grant(self, db, grant_id):
        db.execute("DELETE FROM advice.cards WHERE token IN (SELECT publication FROM lessons WHERE grant_id=?)",
                   (grant_id,))
        self._clear_exports(db)
