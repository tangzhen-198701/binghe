"""Local, consent-scoped simulator traces, immutable annotations and scene exports."""
from __future__ import annotations
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

from game_packs import LEGACY, legacy_media


def valid_scene_name(label):
    """Compatibility for the original shadow review UI."""
    return legacy_media().valid_scene_name(label)


_SCHEMA = """
PRAGMA foreign_keys = ON;
PRAGMA secure_delete = ON;
CREATE TABLE IF NOT EXISTS consent (
    id TEXT PRIMARY KEY, created TEXT DEFAULT CURRENT_TIMESTAMP,
    scope TEXT UNIQUE NOT NULL DEFAULT 'simulator/queue.inspect'
);
CREATE TABLE IF NOT EXISTS episodes (
    id TEXT PRIMARY KEY, grant_id TEXT NOT NULL REFERENCES consent ON DELETE CASCADE,
    source TEXT NOT NULL, payload TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS samples (
    id TEXT PRIMARY KEY, grant_id TEXT NOT NULL REFERENCES consent ON DELETE CASCADE,
    digest TEXT NOT NULL, png BLOB NOT NULL, variant INTEGER NOT NULL,
    UNIQUE(grant_id, digest)
);
CREATE TABLE IF NOT EXISTS annotations (
    id TEXT NOT NULL REFERENCES samples ON DELETE CASCADE,
    revision INTEGER NOT NULL, scene TEXT NOT NULL, control TEXT NOT NULL,
    box TEXT NOT NULL, status TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(id, revision)
);
CREATE TABLE IF NOT EXISTS snapshots (
    dataset TEXT NOT NULL, id TEXT NOT NULL, revision INTEGER NOT NULL,
    PRIMARY KEY(dataset, id),
    FOREIGN KEY(id, revision) REFERENCES annotations ON DELETE CASCADE
);
"""
_LATEST = """
    SELECT a.*, s.variant, s.digest FROM samples s JOIN annotations a ON a.id=s.id
    WHERE s.grant_id=? AND a.revision=(SELECT MAX(revision) FROM annotations WHERE id=s.id)
"""


@dataclass(frozen=True, slots=True)
class Item:
    id: str
    scene: str
    control: str
    box: tuple[int, int, int, int]
    status: str
    revision: int
    binding: object = field(default=None, repr=False, compare=False)


def _item(row: sqlite3.Row, binding=None) -> Item:
    return Item(row["id"], row["scene"], row["control"], tuple(json.loads(row["box"])),
                row["status"], row["revision"], binding)


def _val_groups(rows: list[sqlite3.Row]) -> set[int]:
    """Keep every interaction and all screens of a theme on one side.

    The simulator has at most 16 themes. Try a 20% holdout first, then other
    split sizes, requiring every class on both sides even for small datasets.
    """
    groups = sorted({r["variant"] for r in rows})
    classes = {r["scene"] for r in rows}
    by_class = [{r["variant"] for r in rows if r["scene"] == c} for c in classes]
    if len(classes) < 2 or any(len(g) < 2 for g in by_class):
        raise ValueError("至少需要两种已通过审核的场景，每种场景须覆盖两个不同主题。")
    sizes = range(1, len(groups) // 2 + 1)
    for size in sorted(sizes, key=lambda n: abs(n - len(groups) / 5)):
        for selected in combinations(groups, size):
            holdout = set(selected)
            if all(g & holdout and g - holdout for g in by_class):
                return holdout
    raise ValueError("无法按主题分离训练集与验证集，请补充不同主题的样本。")


def _no_link(path: Path) -> Path:
    if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
        raise ValueError("学习目录不支持链接。")
    return path


class Store:
    """One active consent at a time. Reopening a store never grants consent."""

    def __init__(self, root: Path, *, goal=LEGACY.goals[0], guard=nullcontext):
        self._scope = f"simulator/{goal}"
        self._guard = guard
        self.learning = None
        self.root = _no_link(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(_no_link(self.root / "learning.db"))
        self._db.row_factory = sqlite3.Row
        try:
            self._db.executescript(_SCHEMA)
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        self._db.close()

    def active(self) -> str | None:
        row = self._db.execute("SELECT id FROM consent WHERE scope=?", (self._scope,)).fetchone()
        return row[0] if row else None

    def grant(self) -> str:
        with self._guard(), self._db:
            self._db.execute("BEGIN IMMEDIATE")
            self._check_binding()
            current = self.active()
            if current:
                return current
            key = uuid4().hex
            self._db.execute("INSERT INTO consent(id,scope) VALUES (?,?)", (key, self._scope))
            return key

    def _check_binding(self):
        if self.learning is None and self._db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='learning_owner'").fetchone():
            raise ValueError("请从原游戏档案打开学习库。")

    @contextmanager
    def _authorized(self, grant_id: str, *, write=False):
        with self._guard(), self._db:
            self._db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            self._check_binding()
            if type(grant_id) is not str or self.active() != grant_id:
                raise ValueError("需要有效的模拟环境采集授权。")
            yield self._db

    def _media(self):
        # Only the original unscoped store may use the v1 codec implicitly.
        if self.learning is None and self._scope == f"simulator/{LEGACY.goals[0]}":
            return legacy_media()
        adapter = getattr(self.learning.pack, "learning_media", None) if self.learning else None
        if adapter is None:
            raise ValueError("当前任务不接受图像演示。")
        return adapter

    def regions(self, grant_id):
        with self._authorized(grant_id) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='screen_regions'").fetchone():
                return {}
            rows = db.execute("SELECT slot,sw,sh,x,y,w,h FROM screen_regions WHERE grant_id=?", (grant_id,))
            Region = self._media().region_type()
            return {r[0]: Region(r[1:3], r[3:]) for r in rows}

    def set_region(self, grant_id, slot, region):
        if self.learning and not self.learning.spec.skills:
            raise ValueError("只读库存不接受设备校准。")
        Region = self._media().region_type()
        if type(slot) is not int or slot not in (1, 2, 3) or not isinstance(region, (Region, type(None))):
            raise ValueError("校准位置无效。")
        with self._authorized(grant_id, write=True) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS screen_regions(
                grant_id TEXT NOT NULL REFERENCES consent ON DELETE CASCADE,
                slot INTEGER NOT NULL, sw INTEGER, sh INTEGER, x INTEGER, y INTEGER,
                w INTEGER, h INTEGER, PRIMARY KEY(grant_id,slot))""")
            if region is None:
                db.execute("DELETE FROM screen_regions WHERE grant_id=? AND slot=?", (grant_id, slot))
            else:
                db.execute("INSERT OR REPLACE INTO screen_regions VALUES(?,?,?,?,?,?,?,?)",
                           (grant_id, slot, *region.size, *region.box))

    def review_count(self, grant_id):
        with self._authorized(grant_id) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='shadow_reviews'").fetchone():
                return 0
            return db.execute("SELECT count(*) FROM shadow_reviews WHERE grant_id=?", (grant_id,)).fetchone()[0]

    def scene_names(self, grant_id):
        if not self.review_count(grant_id):
            return []
        with self._authorized(grant_id) as db:
            rows = db.execute("""SELECT DISTINCT label FROM shadow_reviews
                WHERE grant_id=? AND label LIKE '自定义:%' ORDER BY label""", (grant_id,))
            return [row[0] for row in rows]

    def recent_reviews(self, grant_id):
        if not self.review_count(grant_id):
            return []
        with self._authorized(grant_id) as db:
            return db.execute("""SELECT png, rule, predicted, version, label, score
                FROM shadow_reviews WHERE grant_id=? ORDER BY rowid DESC LIMIT 30""", (grant_id,)).fetchall()

    def save_observation(self, grant_id, state, label, predicted, version, *, confirmed=False, score=None,
                         source_session=None):
        """Separate manually approved redactions from simulator training snapshots."""
        if self.learning and not self.learning.spec.skills:
            raise ValueError("只读库存不接受窗口截图。")
        png = self._media().checked_png(state, label, predicted, version, confirmed, score)
        with self._authorized(grant_id, write=True) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS shadow_reviews(
                grant_id TEXT NOT NULL REFERENCES consent ON DELETE CASCADE,
                digest TEXT NOT NULL, png BLOB NOT NULL, rule TEXT NOT NULL,
                predicted TEXT, version TEXT, label TEXT NOT NULL, score REAL,
                reviewed TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(grant_id,digest))""")
            db.execute("""INSERT OR REPLACE INTO shadow_reviews
                (grant_id,digest,png,rule,predicted,version,label,score) VALUES(?,?,?,?,?,?,?,?)""",
                (grant_id, sha256(png).hexdigest(), png, state.scene, predicted, version, label, score))
            if self.learning and self.learning.scenes:
                self.learning.scenes.record(db,sha256(png).hexdigest(),label,source_session)

    def revoke(self, grant_id: str) -> None:
        with self._authorized(grant_id, write=True) as db:
            if self.learning is not None:
                self.learning.clear_grant(db, grant_id)
            self._invalidate(grant_id)
            db.execute("DELETE FROM consent WHERE id=?", (grant_id,))

    def collect(self, grant_id: str, episode, source: str = "manual", *, capture_session=None) -> str:
        """Only a fully reproducible in-process simulator episode can supply PNGs."""
        if self._scope != f"simulator/{LEGACY.goals[0]}":
            raise ValueError("当前任务不接受队列演示。")
        with self._authorized(grant_id, write=True) as db:
            if type(source) is not str or source not in ("manual", "auto"):
                raise ValueError("无效的演示来源。")
            data = self._media().encode_episode(
                episode, lambda variant, shot: self._sample(grant_id, variant, shot))
            key = uuid4().hex
            db.execute("INSERT INTO episodes(id,grant_id,source,payload) VALUES (?,?,?,?)",
                       (key, grant_id, source, json.dumps(data)))
            if self.learning:
                ctx = self.learning.context
                db.execute("INSERT INTO episode_origins VALUES (?,?,?,?)",
                           (key, ctx.session_id, ctx.pack_version, ctx.rules_version))
                if capture_session is not None:
                    if source != "auto" or not re.fullmatch("[0-9a-f]{32}", capture_session):
                        raise ValueError("无效的模拟采集会话。")
                    db.execute("INSERT INTO capture_sessions VALUES (?,?)", (key, capture_session))
            return key

    def _sample(self, grant_id: str, variant: int, shot) -> str:
        digest = sha256(shot.png).hexdigest()
        row = self._db.execute("SELECT id,variant FROM samples WHERE grant_id=? AND digest=?",
                               (grant_id, digest)).fetchone()
        if row:
            if row["variant"] != variant:
                raise ValueError("同图出现在不同主题。")
            return row["id"]
        key = uuid4().hex
        self._db.execute("INSERT INTO samples VALUES (?,?,?,?,?)", (key, grant_id, digest, shot.png, variant))
        self._annotate(Item(key, shot.scene, shot.control, shot.box, "pending", 0))
        return key

    def episodes(self, grant_id: str) -> list[str]:
        with self._authorized(grant_id) as db:
            return [r[0] for r in db.execute("SELECT id FROM episodes WHERE grant_id=? ORDER BY rowid DESC",
                                              (grant_id,))]

    def episode(self, grant_id: str, episode_id: str):
        with self._authorized(grant_id) as db:
            record = db.execute("SELECT payload FROM episodes WHERE grant_id=? AND id=?",
                                (grant_id, episode_id)).fetchone()
            if not record:
                raise ValueError("未找到示教轨迹。")
            data = json.loads(record[0])

            def original(key):
                row = db.execute("""SELECT a.* FROM samples s JOIN annotations a ON s.id=a.id
                                    WHERE s.grant_id=? AND s.id=? AND a.revision=0""", (grant_id, key)).fetchone()
                if not row:
                    raise ValueError("轨迹缺少初始标注。")
                return self._image(grant_id, key), _item(row)

            return self._media().decode_episode(data, original)

    def samples(self, grant_id: str) -> list[Item]:
        with self._authorized(grant_id) as db:
            ctx = self.learning.context if self.learning else None
            return [_item(r, ctx) for r in db.execute(_LATEST + " ORDER BY s.rowid", (grant_id,))]

    def image(self, grant_id: str, sample_id: str) -> bytes:
        with self._authorized(grant_id):
            return self._image(grant_id, sample_id)

    def _image(self, grant_id, sample_id):
        row = self._db.execute("SELECT png,digest FROM samples WHERE grant_id=? AND id=?",
                               (grant_id, sample_id)).fetchone()
        if not row or sha256(row["png"]).hexdigest() != row["digest"]:
            raise ValueError("未找到样本或图片已损坏。")
        return row["png"]

    def history(self, grant_id: str, sample_id: str) -> list[Item]:
        with self._authorized(grant_id) as db:
            rows = db.execute("""SELECT a.* FROM annotations a JOIN samples s ON s.id=a.id
                                 WHERE s.grant_id=? AND s.id=? ORDER BY a.revision""", (grant_id, sample_id))
            return [_item(row) for row in rows]

    def _annotate(self, item: Item) -> None:
        self._db.execute("""INSERT INTO annotations(id,revision,scene,control,box,status)
                            VALUES(?,?,?,?,?,?)""",
                         (item.id, item.revision, item.scene, item.control, json.dumps(item.box), item.status))
        if self.learning:
            ctx = self.learning.context
            self._db.execute("INSERT INTO annotation_origins VALUES (?,?,?,?,?)",
                             (item.id, item.revision, ctx.session_id, ctx.pack_version, ctx.rules_version))

    def review(self, grant_id: str, sample_id: str, *, scene: str, control: str,
               box: tuple[int, int, int, int], status: str, revision: int) -> Item:
        with self._authorized(grant_id, write=True) as db:
            row = db.execute(_LATEST + " AND s.id=?", (grant_id, sample_id)).fetchone()
            if not row or type(revision) is not int or row["revision"] != revision:
                raise ValueError("样本不存在或版本已更新，请重新选择。")
            self._media().validate_review(scene, control, status, box)
            item = Item(sample_id, scene, control, box, status, revision + 1)
            if self.learning:
                self.learning.invalidate_sample(db, sample_id)
            self._invalidate(grant_id, sample_id)
            self._annotate(item)
            return item

    def latest_snapshot(self, grant_id: str) -> Path | None:
        with self._authorized(grant_id) as db:
            row = db.execute("""SELECT dataset FROM snapshots AS s JOIN samples USING(id)
                                WHERE grant_id=? ORDER BY s.rowid DESC LIMIT 1""", (grant_id,)).fetchone()
            if row and re.fullmatch("[0-9a-f]{32}", row[0]):
                path = _no_link(_no_link(self.root / "datasets") / row[0])
                if _no_link(path / "manifest.json").is_file() and (
                        self.learning is None or self.learning.dataset_valid(db, path)):
                    return path
        return None

    def freeze(self, grant_id: str, *, include_scenes=False) -> Path:
        """Export approved current revisions. Write the manifest last."""
        with self._authorized(grant_id, write=True) as db:
            sql = _LATEST + " AND a.status='approved'"
            params = [grant_id]
            if self.learning:
                ctx = self.learning.context
                sql += """ AND EXISTS(SELECT 1 FROM annotation_origins o WHERE o.id=a.id
                           AND o.revision=a.revision AND o.pack=? AND o.rules=?)"""
                params.extend((ctx.pack_version, ctx.rules_version))
            rows = db.execute(sql + " ORDER BY s.digest", params).fetchall()
            validation = _val_groups(rows)
            scenes = []
            if include_scenes:
                if include_scenes is not True or not self.learning or not self.learning.scenes:
                    raise ValueError("当前档案不支持自定义场景训练。")
                scenes = self.learning.scenes.approved(db)
                if len(scenes)+len(rows)>10000:
                    raise ValueError("冻结样本总数不能超过 10000 张。")
            key = uuid4().hex
            directory = _no_link(self.root / "datasets") / key
            directory.mkdir(parents=True)
            samples = []
            try:
                for row in rows:
                    png = self._image(grant_id, row["id"])
                    name = row["digest"] + ".png"
                    group = row["variant"]
                    with (directory / name).open("xb") as stream:
                        stream.write(png)
                    samples.append(dict(file=name, scene=row["scene"], group=group,
                                        split="val" if group in validation else "train"))
                    db.execute("INSERT INTO snapshots VALUES (?,?,?)", (key, row["id"], row["revision"]))
                if scenes:
                    self.learning.scenes.export(db,directory,scenes,samples)
                manifest = dict(version=1, grant_id=grant_id, samples=samples)
                with (directory / "manifest.json").open("x", encoding="utf-8") as stream:
                    json.dump(manifest, stream, indent=2)
                if self.learning is not None:
                    self.learning.bind_dataset(db, directory, rows, scenes)
            except Exception:
                self._remove(key, [r["digest"] for r in rows+scenes])
                raise
            return directory

    def _remove(self, key: str, digests: list[str]) -> None:
        # Never use paths from user-editable manifest files or recurse into a directory.
        if not re.fullmatch("[0-9a-f]{32}", key) or any(not re.fullmatch("[0-9a-f]{64}", d) for d in digests):
            raise ValueError("数据集编号无效。")
        directory = _no_link(_no_link(self.root / "datasets") / key)
        (directory / "manifest.json").unlink(missing_ok=True)
        if self.learning is not None:
            (directory / "scope.json").unlink(missing_ok=True)
            self._db.execute("DELETE FROM dataset_origins WHERE dataset=?", (key,))
        (directory / "checkpoint.pt").unlink(missing_ok=True)
        for digest in digests:
            (directory / (digest + ".png")).unlink(missing_ok=True)
        if directory.is_dir() and not any(directory.iterdir()):
            directory.rmdir()

    def _invalidate(self, grant_id: str, sample_id: str | None = None) -> None:
        datasets = self._db.execute("""SELECT DISTINCT dataset FROM snapshots JOIN samples USING(id)
                                       WHERE grant_id=? AND (? IS NULL OR id=?)""",
                                    (grant_id, sample_id, sample_id)).fetchall()
        for (key,) in datasets:
            self._drop_snapshot(grant_id,key)

    def _drop_snapshot(self, grant_id, key):
        digests = [r[0] for r in self._db.execute("""SELECT digest FROM snapshots JOIN samples USING(id)
                   WHERE grant_id=? AND dataset=?""", (grant_id, key))]
        if self.learning:
            digests.extend(r[0] for r in self._db.execute(
                "SELECT digest FROM scene_members WHERE grant_id=? AND dataset=?", (grant_id,key)))
        self._remove(key,digests)
        self._db.execute("DELETE FROM snapshots WHERE dataset=?", (key,))
