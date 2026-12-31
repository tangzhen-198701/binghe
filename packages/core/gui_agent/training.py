"""Scoped simulator dataset checks shared by the desktop and isolated worker.

No ML imports. A v1 manifest alone cannot prove authorization for a profile.
"""
from contextlib import closing
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3

from game_packs import builtins_registry
from .session import Scope, _check_path
from .settings import strict_json
from .scene_catalog import checked_members, groups, MAX_LABELS


def require(ok, code="invalid_scope"):
    if not ok:
        raise ValueError(code)


def digest(raw):
    return sha256(raw).hexdigest()


def read_file(path, limit=2*1024*1024):
    require(not str(path).startswith(("//", "\\\\")) and path.resolve() == path.absolute())
    _check_path(path)
    require(path.is_file() and 0 < path.stat().st_size <= limit)
    with path.open("rb") as stream:
        raw = stream.read(limit+1)
    require(0 < len(raw) <= limit)
    return raw


def encoded(doc):
    return json.dumps(doc, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def transfer_policy(source, target, initialization, *, approved=False):
    """Eligibility only. Does not grant access to either profile or to any training data."""
    if source.game_id == target.game_id or source.scene is None:
        return "invalid_source"
    if target.scene is None:
        return "missing_target_data"
    if approved is not True:
        return "no_permission"
    # v1 pretrained training freezes every feature layer. There is no learned delta.
    if initialization == "pretrained":
        return "unchanged_backbone"
    return "experiment_only" if initialization == "scratch" else "unknown_origin"


def feature_weights(state, source, target, initialization, *, approved=False):
    """Map a verified state dict to a fresh target's .features submodule only."""
    require(transfer_policy(source,target,initialization,approved=approved) == "experiment_only")
    keys = {key.removeprefix("features."): value for key,value in state.items()
            if key.startswith("features.")}
    require(keys, "no_backbone")
    return keys


@dataclass(frozen=True)
class TrainingPipeline:
    directory: Path
    scope: Scope
    task: str
    dataset_version: str
    run: str
    grant: str
    manifest_sha256: str
    origin_sha256: str
    labels: list
    pack: str
    rules: str
    schema: str
    size: tuple
    counts: tuple

    @classmethod
    def inspect(cls, directory, scope, task, version, run):
        try:
            directory = directory.absolute()
            spec = builtins_registry().manifest(scope.game_id)
            scene = spec.scene
            require(scene and task == scene.task and task in spec.goals, "unsupported_model")
            require(all(type(k) is str and re.fullmatch("[a-f0-9]{32}", k) for k in (version, run)))
            require(directory.parts[-7:] == ("profiles",scope.game_id,scope.account_id,
                    scope.profile_id,"learning","datasets",version))
            origin = read_file(directory / "scope.json")
            manifest = read_file(directory / "manifest.json")
            meta, doc = strict_json(origin), strict_json(manifest)
            grant = meta["grant_id"]
            require(meta["version"] == 1 and meta["scope"] == asdict(scope) and meta["goal"] == task
                    and meta["dataset_version"] == version and meta["pack"] == spec.version
                    and meta["rules"] == spec.rules_version and meta["manifest_sha256"] == digest(manifest)
                    and doc["grant_id"] == grant and re.fullmatch("[a-f0-9]{32}", grant)
                    and doc["version"] == 1 and 4 <= len(doc["samples"]) <= 10000)
            database = directory.parents[1] / "learning.db"
            for suffix in ("", "-wal", "-journal", "-shm"):
                _check_path(database.with_name(database.name + suffix))
            with closing(sqlite3.connect(database.as_uri()+"?mode=ro", uri=True, timeout=2)) as db:
                db.execute("BEGIN")
                require(db.execute("SELECT game,account,profile,goal FROM learning_owner").fetchall()
                        == [(scope.game_id,scope.account_id,scope.profile_id,task)])
                require(db.execute("""SELECT 1 FROM dataset_origins d JOIN consent c ON c.id=d.grant_id
                    JOIN candidate_origins r USING(dataset) WHERE r.run=? AND dataset=? AND grant_id=?
                    AND pack=? AND rules=? AND manifest_digest=? AND origin_digest=? AND scope=?""",
                    (run,version,grant,spec.version,spec.rules_version,digest(manifest),digest(origin),
                     "simulator/"+task)).fetchone(), "expired_dataset")
                rows = db.execute("""SELECT a.id, a.revision, s.digest, s.variant, a.scene
                    FROM snapshots f JOIN annotations a USING(id,revision) JOIN samples s USING(id)
                    JOIN annotation_origins o USING(id,revision) WHERE f.dataset=? AND s.grant_id=?
                    AND a.status='approved' AND o.pack=? AND o.rules=? AND
                    NOT EXISTS(SELECT 1 FROM annotations n WHERE n.id=a.id AND n.revision>a.revision)""",
                    (version, grant, spec.version, spec.rules_version)).fetchall()
                db.row_factory = sqlite3.Row
                extra = checked_members(db,grant,version,spec,meta["scene_reviews"]) if "scene_reviews" in meta else []
                require(len(rows)+len(extra) == len(doc["samples"]) and {r[0]:r[1] for r in rows} == meta["revisions"])
                by_file = {row["file"]: row for row in doc["samples"]}
                require(len(by_file) == len(doc["samples"]))
                sides, membership = {"train": [], "val": []}, {}
                def assign(key, split):
                    require(membership.setdefault(key, split) == split, "source_split")
                selected = {}
                for sid, _, sha, group, label in rows:
                    row = by_file[sha+".png"]
                    split = row["split"]
                    require(row["scene"] == label and row["group"] == group and label in scene.labels)
                    assign(("theme", group), split)
                    selected[sid] = split
                    sides[split].append(label)
                # Track every exposure of a deduplicated image, including repeats in other episodes.
                sourced = set()
                for session, payload in db.execute("""SELECT coalesce(c.source_session,o.session),e.payload
                    FROM episodes e JOIN episode_origins o ON o.id=e.id
                    LEFT JOIN capture_sessions c ON c.episode=e.id
                    WHERE grant_id=? AND pack=? AND rules=? AND source IN ('manual','auto')""",
                    (grant,spec.version,spec.rules_version)):
                    for before, after, *_ in json.loads(payload)[-1]:
                        for sid in (before, after):
                            if sid in selected:
                                assign(("session", session), selected[sid])
                                sourced.add(sid)
                require(sourced == set(selected), "missing_source")
                group_ids = groups(extra)
                custom = sorted({r["label"] for r in extra})
                require(len(custom)<=MAX_LABELS and all(custom_name(k) for k in custom))
                for r in extra:
                    row = by_file[r["digest"]+".png"]
                    split = r["status"]
                    require(row["scene"]==r["label"] and row["split"]==split
                            and row["group"]==group_ids[r["source"]])
                    assign(("session",r["source"]),split)
                    sides[split].append(r["label"])
            labels = [s for s in scene.labels if s in sides["train"]]
            require(len(labels) >= 2 and set(labels+custom) == set(sides["val"]) == set(sides["train"]))
            labels.extend(custom)
            schema = scene.version + ("+review-v1" if custom else "")
            return cls(directory,scope,task,version,run,grant,digest(manifest),digest(origin),
                       labels,spec.version,spec.rules_version,schema,scene.size,
                       (len(sides["train"]),len(sides["val"])))
        except (OSError, sqlite3.Error, KeyError, TypeError, IndexError, RecursionError) as exc:
            raise ValueError("invalid_scope") from exc

    def check(self):
        require(self == self.inspect(self.directory,self.scope,self.task,self.dataset_version,self.run),
                "dataset_changed")

    def flags(self):
        return ["--game",self.scope.game_id,"--account",self.scope.account_id,"--profile",self.scope.profile_id,
                "--task",self.task,"--dataset-version",self.dataset_version,"--run",self.run]

    @property
    def output(self):
        return self.directory.parents[1] / "models" / self.grant / self.run

    def package(self, model, metrics):
        report = strict_json(metrics)
        require(isinstance(report,dict) and report.get("classes") == self.labels
                and report.get("architecture") == "mobilenet_v3_small"
                and report.get("dataset_sha256") == self.manifest_sha256)
        return dict(version=1, game_id=self.scope.game_id, task=self.task, dataset=self.dataset_version,
                    pack=self.pack, rules=self.rules, schema=self.schema, run=self.run,
                    manifest_sha256=self.manifest_sha256, origin_sha256=self.origin_sha256,
                    labels=self.labels, labels_sha256=digest(encoded(self.labels)), size=list(self.size),
                    preprocess="rgb-pad224-imagenet-v1", runtime="torch-weights-only-v1",
                    architecture="mobilenet_v3_small", threshold=.80, purpose="shadow",
                    model_sha256=digest(model), metrics_sha256=digest(metrics))


def custom_name(label):
    return isinstance(label,str) and re.fullmatch("自定义:[一-龥A-Za-z]{2,16}",label) is not None


def write_package(folder, plan):
    plan.check()
    doc = plan.package(read_file(folder/"model.pt", 16*1024*1024), read_file(folder/"metrics.json",262144))
    with (folder/"scene.json").open("xb") as output:
        output.write(encoded(doc))


def verify_package(folder, plan, expected=None):
    require(folder == plan.output)
    raw = read_file(folder/"scene.json", 16384)
    require(expected is None or digest(raw) == expected, "package_changed")
    model = read_file(folder/"model.pt", 16*1024*1024)
    metrics = read_file(folder/"metrics.json", 262144)
    require(raw == encoded(plan.package(model, metrics)), "invalid_package")
    return digest(raw), model, strict_json(metrics)
