"""Review and promote explicitly selected, masked observations within one learning grant."""
from dataclasses import dataclass, field
from hashlib import sha256
import json
import re



SCHEMA = """
CREATE TABLE IF NOT EXISTS scene_batches(
    grant_id TEXT NOT NULL REFERENCES consent ON DELETE CASCADE,
    digest TEXT NOT NULL, source TEXT NOT NULL, PRIMARY KEY(grant_id,digest,source));
CREATE TABLE IF NOT EXISTS scene_reviews(
    grant_id TEXT NOT NULL REFERENCES consent ON DELETE CASCADE, digest TEXT NOT NULL,
    revision INTEGER NOT NULL, source TEXT NOT NULL, pack TEXT NOT NULL, rules TEXT NOT NULL,
    label TEXT NOT NULL, status TEXT NOT NULL, marks TEXT NOT NULL,
    created TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(grant_id,digest,revision));
CREATE TABLE IF NOT EXISTS scene_members(
    dataset TEXT NOT NULL REFERENCES dataset_origins ON DELETE CASCADE,
    grant_id TEXT NOT NULL, digest TEXT NOT NULL, revision INTEGER NOT NULL,
    PRIMARY KEY(dataset,digest),
    FOREIGN KEY(grant_id,digest,revision) REFERENCES scene_reviews ON DELETE CASCADE);
"""
_LATEST = """SELECT * FROM scene_reviews r WHERE grant_id=? AND revision=(
    SELECT MAX(revision) FROM scene_reviews WHERE grant_id=r.grant_id AND digest=r.digest)"""
SPLITS = ("train", "val")
OPERATIONS = ("点击", "长按", "查看", "返回")
MAX_LABELS = 32


@dataclass(frozen=True)
class SceneItem:
    context: object = field(repr=False)
    digest: str
    revision: int
    source: str
    label: str
    status: str
    marks: tuple


def groups(rows):
    # Keep the simulator's existing theme IDs intact.
    return {s: i for i, s in enumerate(sorted({r["source"] for r in rows}), 16)}


def identity(rows):
    return {r["digest"]: [r["revision"], r["source"], r["label"], r["status"]] for r in rows}


def check_splits(db, grant, rows):
    """A repeated image may have appeared in more than one approved observation batch."""
    selected = {r["digest"]:r for r in rows if r["status"] in SPLITS}
    sides, seen = {}, set()
    for digest, source in db.execute("SELECT digest,source FROM scene_batches WHERE grant_id=?",(grant,)):
        if digest in selected:
            row = selected[digest]
            if source == row["source"]:
                seen.add(digest)
            if sides.setdefault(source,row["status"]) != row["status"]:
                raise ValueError("同批次或重复观察的图片不能跨训练与验证。请另行采集独立画面。")
    if seen != set(selected):
        raise ValueError("部分图片缺少观察批次，请重新回放。")


def checked_members(db, grant, dataset, spec, expected):
    """Read-only worker check against live consent, source pixels and current reviews."""
    rows = []
    for row in db.execute("""SELECT r.*, h.png, h.label AS saved_label FROM scene_members m
            JOIN scene_reviews r USING(grant_id,digest,revision)
            JOIN shadow_reviews h USING(grant_id,digest)
            WHERE m.dataset=? AND m.grant_id=? AND r.pack=? AND r.rules=?
            AND NOT EXISTS(SELECT 1 FROM scene_reviews n WHERE n.grant_id=m.grant_id
                AND n.digest=m.digest AND n.revision>m.revision)""",
            (dataset,grant,spec.version,spec.rules_version)):
        if (row["status"] not in SPLITS or row["label"] != row["saved_label"]
                or sha256(row["png"]).hexdigest() != row["digest"]
                or not re.fullmatch("[a-f0-9]{32}",row["source"])):
            raise ValueError("invalid_scene_source")
        rows.append({k: row[k] for k in ("digest","revision","source","label","status")})
    if not rows or identity(rows) != expected:
        raise ValueError("expired_scene_review")
    check_splits(db,grant,rows)
    return rows


class SceneCatalog:
    def __init__(self, owner):
        self.owner = owner
        self.context = owner.context
        self.grant = owner.grant
        self.media = owner.pack.learning_media

    def _transaction(self, write=False):
        if self.context is not self.owner.context:
            raise ValueError("请重新打开当前档案。")
        return self.owner.transaction(write=write)

    def _item(self, row):
        marks = tuple((n,op,tuple(box)) for n,op,box in json.loads(row["marks"]))
        return SceneItem(self.context,row["digest"],row["revision"],row["source"],
                         row["label"],row["status"],marks)

    def _latest(self, db):
        ctx = self.context
        return db.execute(_LATEST+" AND pack=? AND rules=? ORDER BY rowid DESC",
                          (self.grant,ctx.pack_version,ctx.rules_version)).fetchall()

    def items(self):
        with self._transaction() as db:
            return [self._item(r) for r in self._latest(db)
                    if r["label"]=="unknown" or self.media.valid_scene_name(r["label"])]

    def _current(self, db, item):
        if isinstance(item, SceneItem) and item.context is self.context:
            row = db.execute(_LATEST+" AND digest=?", (self.grant,item.digest)).fetchone()
            if row and self._item(row) == item:
                return
        raise ValueError("场景来自其他会话或已更新，请重新选择。")

    def history(self, item):
        with self._transaction() as db:
            self._current(db,item)
            return [self._item(r) for r in db.execute("""SELECT * FROM scene_reviews
                WHERE grant_id=? AND digest=? ORDER BY revision DESC""",(self.grant,item.digest))]

    def _png(self, db, digest, label):
        row = db.execute("SELECT png FROM shadow_reviews WHERE grant_id=? AND digest=? AND label=?",
                         (self.grant,digest,label)).fetchone()
        if not row or sha256(row[0]).hexdigest() != digest:
            raise ValueError("脱敏图片缺失或已变更。")
        return row[0]

    def image(self, item):
        with self._transaction() as db:
            self._current(db,item)
            return self._png(db,item.digest,item.label)

    def _append(self, db, digest, revision, source, label, status, marks):
        ctx = self.context
        db.execute("INSERT INTO scene_reviews VALUES(?,?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP)",
                   (self.grant,digest,revision,source,ctx.pack_version,ctx.rules_version,
                    label,status,json.dumps(marks)))
        return SceneItem(ctx,digest,revision,source,label,status,marks)

    def _invalidate(self, db, digest):
        keys = db.execute("SELECT dataset FROM scene_members WHERE grant_id=? AND digest=?",
                          (self.grant,digest)).fetchall()
        for (key,) in keys:
            self.owner.store._drop_snapshot(self.grant,key)

    def record(self, db, digest, label, source):
        """Same image retains its first source. A changed label loses approval immediately."""
        row = db.execute(_LATEST+" AND digest=?", (self.grant,digest)).fetchone()
        if source is not None:
            if type(source) is not str or not re.fullmatch("[a-f0-9]{32}",source):
                raise ValueError("缺少有效的观察批次。")
            db.execute("INSERT OR IGNORE INTO scene_batches VALUES (?,?,?)",(self.grant,digest,source))
            if row and row["status"] in SPLITS and row["label"]==label:
                check_splits(db,self.grant,self._latest(db))
        if row:
            if row["label"] == label:
                return
            self._invalidate(db,digest)
            source = row["source"]
        elif source is None:
            return
        self._append(db,digest,row["revision"]+1 if row else 1,source,label,"pending",())

    def review(self, item, status, *, label=None, marks=(), confirmed=False):
        with self._transaction(True) as db:
            self._current(db,item)
            label = item.label if label is None else label
            if (not self.media.valid_scene_name(label) and not (label=="unknown" and status=="rejected")
                    or status not in (*SPLITS,"pending","rejected")):
                raise ValueError("请核对场景名称和审核状态。")
            if status in SPLITS:
                if confirmed is not True:
                    raise ValueError("请单独确认脱敏图的本地训练和验证许可。")
                others = [r for r in self._latest(db) if r["digest"]!=item.digest]
                check_splits(db,self.grant,others+[dict(digest=item.digest,source=item.source,status=status)])
            self._png(db,item.digest,item.label)
            w,h = self.owner.spec.scene.size
            if type(marks) is not tuple or len(marks)>16:
                raise ValueError("每张图最多标注 16 个控件。")
            for name,op,box in marks:
                if (not isinstance(name,str) or not self.media.valid_scene_name("自定义:"+name)
                        or op not in OPERATIONS or type(box) is not tuple or len(box)!=4
                        or not all(type(n) is int for n in box)
                        or not (0<=box[0]<box[0]+box[2]<=w and 0<=box[1]<box[1]+box[3]<=h)):
                    raise ValueError("请核对控件名、操作类型及框选位置。")
            self._invalidate(db,item.digest)
            db.execute("UPDATE shadow_reviews SET label=? WHERE grant_id=? AND digest=?",
                       (label,self.grant,item.digest))
            return self._append(db,item.digest,item.revision+1,item.source,label,status,marks)

    def approved(self, db):
        rows = [r for r in self._latest(db) if r["status"] in SPLITS]
        labels = {r["label"] for r in rows}
        if not rows or len(labels)>MAX_LABELS:
            raise ValueError("请先在场景管理中批准 1 至 32 种自定义场景。")
        for label in sorted(labels):
            if (not self.media.valid_scene_name(label)
                    or {r["status"] for r in rows if r["label"]==label} != set(SPLITS)):
                raise ValueError(f"{label} 需要不同批次的训练图和验证图，请补充或撤销该类审核。")
        check_splits(db,self.grant,rows)
        return rows

    def export(self, db, directory, rows, samples):
        split_groups = groups(rows)
        for r in sorted(rows,key=lambda r:r["digest"]):
            png = self._png(db,r["digest"],r["label"])
            name = r["digest"]+".png"
            with (directory/name).open("xb") as stream:
                stream.write(png)
            samples.append(dict(file=name,scene=r["label"],group=split_groups[r["source"]],split=r["status"]))

    def validation(self, directory):
        """Held-out custom examples only. Never infer on the original window image."""
        with self._transaction() as db:
            if not self.owner.dataset_valid(db,directory):
                raise ValueError("请重新冻结已审核样本。")
            meta = json.loads((directory/"scope.json").read_bytes())
            if not meta.get("scene_reviews"):
                return []
            rows = checked_members(db,self.grant,directory.name,self.owner.spec,meta["scene_reviews"])
            return [(r["label"],self._png(db,r["digest"],r["label"]))
                    for r in sorted(rows,key=lambda r:r["digest"]) if r["status"]=="val"]
