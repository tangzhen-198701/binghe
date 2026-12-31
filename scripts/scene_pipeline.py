"""Separate, explicit offline developer commands. No automatic grant, activation, download or upload."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/"packages/core"), str(ROOT/"apps/desktop")]
from game_packs import builtins_registry
from gui_agent.session import Scope, Storage
from gui_agent.training import require, read_file, transfer_policy


def benchmark(s, folder, python, onnx, target=None):
    from learning_center.lab import batch, validate_reply, summarize
    from learning_center.job import _local
    require(_local(python) and python.is_file() and re.fullmatch(
        r"python(?:3(?:\.\d+)?)?t?(?:\.exe)?",python.name,re.I))
    sha = s.models.fingerprint(folder)
    info = json.loads(read_file(folder / "scene.json"))
    manifest = json.loads(read_file(s.root / "datasets" / info["dataset"] / "manifest.json"))
    used = {row["group"] for row in manifest["samples"]}
    fixtures, holdout = s.teaching.pack.scene_benchmark(used)
    args = [str(python.absolute()), "-I", "-B", "-X", "utf8", str(ROOT/"scripts/evaluate_agent_scene.py"),
            str(folder), sha]
    if onnx:
        args.append("--check-onnx")
    result = subprocess.run(args, input=json.dumps(batch(fixtures+holdout)).encode(),
                            capture_output=True, timeout=120)
    require(result.returncode == 0 and len(result.stdout) < 65536 and sha == s.models.fingerprint(folder))
    report = json.loads(result.stdout) if onnx else {"predictions":json.loads(result.stdout)}
    rows = validate_reply(fixtures+holdout, report.pop("predictions"), info["labels"])
    def stats(items):
        n, raw, corrected, accepted, blocked = summarize(items)
        return dict(count=n, raw_correct=raw, cropped_correct=corrected, accepted=accepted, blocked=blocked)
    transfer = "not_evaluated"
    if target:
        initialization = json.loads(read_file(folder/"metrics.json"))["init"]
        transfer = transfer_policy(s.spec, builtins_registry().manifest(target), initialization)
    return dict(report, fixture=stats(rows[:len(fixtures)]), unseen_theme=stats(rows[len(fixtures):]),
                mode="shadow_only", transfer=transfer)


def execute(args):
    scope = Scope(args.game,args.account,args.profile)
    spec = builtins_registry().manifest(args.game)
    require(args.task in spec.goals)
    has_model = spec.scene is not None and args.task == spec.scene.task
    root = args.state_root.absolute()
    require(not root.drive.startswith("\\\\") and root == root.resolve())
    library = root / "profiles" / args.game / args.account / args.profile / "learning" / "learning.db"
    if args.action == "status" and (not has_model or not library.is_file()):
        return dict(mode="rules", supported=has_model)
    require(has_model and library.is_file())
    from learning_center.session import Session
    storage = Storage(root,scope)
    with closing(Session(storage.learning_root(),storage=storage)) as s:
        s.authorize(existing_only=True)
        require(s.teaching.context.goal == args.task)
        if args.action == "status":
            active = s.models.active()
            return dict(mode="shadow_available" if active else "rules",
                        selected=active.name if active else None, supported=True,
                        dataset_version=s.snapshot.name if s.snapshot else None)
        if args.action == "freeze":
            directory = s.freeze_scenes() if args.include_scenes else s.freeze()
            doc = json.loads(read_file(directory / "manifest.json"))
            return dict(dataset_version=directory.name,
                        **{split:sum(row["split"] == split for row in doc["samples"]) for split in ("train","val")})
        if args.action == "benchmark":
            require(args.run and re.fullmatch("[0-9a-f]{32}", args.run))
            return benchmark(s, s.model_dir()/args.run, args.python, args.check_onnx, args.transfer_target)
        require(args.action == "train" and args.dataset_version and
                re.fullmatch("[0-9a-f]{32}", args.dataset_version))
        s.snapshot = s.root / "datasets" / args.dataset_version
        output = s.new_output()
        plan = s.training_plan(output)
        from learning_center.job import Job
        job = Job(args.python,s.snapshot,output,epochs=args.epochs,device=args.device,
                  init=args.init,plan=plan,resume=args.resume,eco=args.eco,augment=args.augment)
        try:
            while not job.done:
                events = job.poll()
                if not job.done:
                    time.sleep(.1)
            if not job.success:
                return dict(error=events[-1]["code"])
            s.models.register(output)
            return dict(run=output.name, mode="candidate", metrics=events[-1],dataset_version=plan.dataset_version)
        finally:
            if not job.done:
                job.cancel()


def main():
    p = argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument("action",choices=("status","freeze","train","benchmark"))
    for arg in ("game","account","profile","task"):
        p.add_argument("--"+arg,required=True)
    p.add_argument("--state-root",type=Path,default=ROOT/"debug/gui-agent")
    p.add_argument("--dataset-version")
    p.add_argument("--include-scenes",action="store_true",help="Freeze approved local scene reviews too")
    p.add_argument("--run")
    p.add_argument("--transfer-target", help="Check eligibility only. Never loads another profile.")
    p.add_argument("--python",type=Path,default=Path(sys.executable))
    p.add_argument("--epochs",type=int,default=3)
    p.add_argument("--device",choices=("cpu","cuda","mps","auto"),default="cpu")
    p.add_argument("--init",choices=("pretrained","scratch"),default="pretrained")
    for flag in ("resume","eco","augment","check-onnx"):
        p.add_argument("--"+flag,action="store_true")
    args = p.parse_args()
    try:
        doc = execute(args)
    except (OSError, ValueError, TypeError, ImportError, KeyError, sqlite3.Error, subprocess.TimeoutExpired):
        doc = dict(error="check_scope_consent_data_or_runtime")
    print(json.dumps(doc, allow_nan=False))
    return int("error" in doc)


if __name__ == "__main__":
    raise SystemExit(main())
