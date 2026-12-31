"""Offline training worker for frozen, reviewed scene datasets. No device or UI hooks."""
import argparse
import hashlib
import io
import json
import math
import os
import re
import sys
import tempfile
import time
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packages/core"))
from game_packs import LEGACY
from gui_agent.session import Scope
from gui_agent.training import TrainingPipeline, write_package

CLASSES = LEGACY.scene.labels
WEIGHTS_FILE = "mobilenet_v3_small-047dcff4.pth"
WEIGHTS_SHA256 = "047dcff4addef86ea5bc2eff13c9614dc11f47ab1160d0a71a25e7db994f4e1f"
SEED = 2026
MEAN = (0.485, 0.456, 0.406)
STD = (0.229, 0.224, 0.225)


class TrainingError(ValueError):
    """Only fixed error codes travel to the parent process."""


def emit(event, **fields):
    print(json.dumps(dict(event=event, **fields), allow_nan=False), flush=True)


def local(path):
    if str(path).startswith(("\\\\", "//")) or path.drive.startswith("\\\\"):
        return False
    return not path.is_symlink() and not getattr(path, "is_junction", lambda: False)()


def bounded(path, size):
    if not local(path) or not path.is_file():
        raise TrainingError("invalid_dataset")
    with path.open("rb") as f:
        data = f.read(size + 1)
    if not 0 < len(data) <= size:
        raise TrainingError("invalid_dataset")
    return data


def cached_weights(checkpoints):
    path = checkpoints / WEIGHTS_FILE
    if not path.is_file():
        raise TrainingError("missing_weights")
    try:
        data = bounded(path, 16 * 1024 * 1024)
    except (OSError, TrainingError):
        raise TrainingError("invalid_weights") from None
    if hashlib.sha256(data).hexdigest() != WEIGHTS_SHA256:
        raise TrainingError("invalid_weights")
    return io.BytesIO(data)


def unique_object(pairs):
    obj = dict(pairs)
    if len(pairs) != len(obj):
        raise TrainingError("invalid_dataset")
    return obj


def image_file(path, size=LEGACY.scene.size):
    from PIL import Image
    data = bounded(path, 2 * 1024 * 1024)
    if path.stat().st_nlink != 1 or hashlib.sha256(data).hexdigest() != path.stem:
        raise TrainingError("invalid_dataset")
    with Image.open(io.BytesIO(data), formats=("PNG",)) as image:
        if image.size != size or image.mode != "RGB" or image.n_frames != 1:
            raise TrainingError("invalid_dataset")
        return image.copy()


@dataclass
class Dataset:
    path: Path
    revision: str
    classes: list[str]
    splits: dict
    plan: TrainingPipeline | None = None

    def check_active(self):
        try:
            if self.plan:
                self.plan.check()
            raw = bounded(self.path / "manifest.json", 2 * 1024 * 1024)
        except (OSError, ValueError):
            raise TrainingError("dataset_changed") from None
        if not local(self.path) or hashlib.sha256(raw).hexdigest() != self.revision:
            raise TrainingError("dataset_changed")


def read_dataset(path, plan=None):
    """Validate provenance, file and pixel identity, and disjoint group splits."""
    try:
        if not local(path):
            raise TrainingError("invalid_dataset")
        if plan:
            plan.check()
            if plan.directory != path.absolute():
                raise TrainingError("invalid_dataset")
        elif ((path / "scope.json").exists() or
              (path.parent.name == "datasets" and "profiles" in path.absolute().parts[-7:-6])):
            raise TrainingError("invalid_dataset")
        allowed = plan.labels if plan else CLASSES
        raw = bounded(path / "manifest.json", 2 * 1024 * 1024)
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object)
        if (not isinstance(doc, dict) or doc.keys() != {"version", "grant_id", "samples"}
                or type(doc["version"]) is not int or doc["version"] != 1
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", doc["grant_id"])
                or not isinstance(doc["samples"], list) or not 4 <= len(doc["samples"]) <= 10000):
            raise TrainingError("invalid_dataset")
        groups, pixels, previews = {}, set(), {}
        splits = {"train": [], "val": []}
        for row in doc["samples"]:
            if not isinstance(row, dict) or row.keys() != {"scene", "group", "split", "file"}:
                raise TrainingError("invalid_dataset")
            scene, group, split, filename = (row[k] for k in ("scene", "group", "split", "file"))
            limit = 10016 if plan and plan.schema.endswith("+review-v1") else 16
            if (scene not in allowed or type(group) is not int or not 0 <= group < limit
                    or split not in splits or groups.setdefault(group, split) != split
                    or not re.fullmatch(r"[0-9a-f]{64}\.png", filename)):
                raise TrainingError("invalid_dataset")
            image = image_file(path / filename, plan.size if plan else LEGACY.scene.size)
            # In addition to grouping by simulator capture and theme, reject
            # matching coarse RGB previews across splits (including tiny edits).
            if plan:
                preview = bytes(x // 8 for x in image.resize((16,16)).tobytes())
                if previews.setdefault(preview, split) != split:
                    raise TrainingError("invalid_dataset")
            digest = hashlib.sha256(image.tobytes()).digest()
            if digest in pixels:
                raise TrainingError("invalid_dataset")
            pixels.add(digest)
            splits[split].append((path / filename, scene))
        train, val = ({scene for _, scene in rows} for rows in splits.values())
        if train != val or len(train) < 2:
            raise TrainingError("invalid_dataset")
        classes = [name for name in allowed if name in train]
        revision = hashlib.sha256(raw).hexdigest()
        if plan and (classes != plan.labels or revision != plan.manifest_sha256):
            raise TrainingError("invalid_dataset")
        return Dataset(path, revision, classes, splits, plan)
    except (OSError, TypeError, ValueError, SyntaxError, RecursionError):
        raise TrainingError("invalid_dataset") from None


def choose_device(torch, requested):
    available = {"cpu"}
    if torch.cuda.is_available():
        available.add("cuda")
    if torch.backends.mps.is_available():
        available.add("mps")
    if requested == "auto":
        return next(name for name in ("cuda", "mps", "cpu") if name in available)
    if requested not in available:
        raise TrainingError("unavailable_device")
    return requested


def macro_f1(matrix):
    scores = []
    for i, row in enumerate(matrix):
        scores.append(2 * row[i] / (sum(row) + sum(r[i] for r in matrix)))
    return sum(scores) / len(scores)


def train(args, data, stage):
    import torch
    import torchvision
    from PIL import Image, ImageOps
    from torchvision import transforms

    device = choose_device(torch, args.device)
    torch.set_num_threads(1 if args.eco else min(4, os.cpu_count() or 1))
    torch.manual_seed(SEED)
    if args.init == "pretrained":
        weights = cached_weights(Path(torch.hub.get_dir()) / "checkpoints")
        model = torchvision.models.mobilenet_v3_small(weights=None)
        model.load_state_dict(torch.load(weights, map_location="cpu", weights_only=True))
        model.requires_grad_(False)
        model.classifier[-1] = torch.nn.Linear(model.classifier[-1].in_features, len(data.classes))
    else:
        model = torchvision.models.mobilenet_v3_small(weights=None, num_classes=len(data.classes))
    model.to(device)
    optimizer = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad],
                                  lr=0.003 if args.init == "pretrained" else 0.001)
    criterion = torch.nn.CrossEntropyLoss()
    to_tensor = transforms.Compose([transforms.ToTensor(), transforms.Normalize(MEAN, STD)])

    class Frames:
        def __init__(self, split):
            self.rows = data.splits[split]
            self.training = split == "train"

        def __len__(self):
            return len(self.rows) * (3 if args.augment and self.training else 1)

        def __getitem__(self, index):
            variant, offset = divmod(index, len(self.rows))
            path, label = self.rows[offset]
            # Preserve side controls on the portrait canvas. Never crop to the centre.
            image = ImageOps.pad(image_file(path, data.plan.size if data.plan else LEGACY.scene.size),
                                 (224, 224), Image.Resampling.BILINEAR,
                                 color=(124, 116, 104))
            if variant:
                # Only train examples receive synthetic window margins.
                bg = (40, 40, 40) if variant == 1 else (240, 240, 240)
                framed = Image.new("RGB", (224, 224), bg)
                framed.paste(image.resize((180, 180), Image.Resampling.BILINEAR), (22, 22))
                image = framed
            return to_tensor(image), data.classes.index(label)

    batch = 2 if args.eco else 8
    train_loader = torch.utils.data.DataLoader(Frames("train"), batch_size=batch, shuffle=True)
    val_loader = torch.utils.data.DataLoader(Frames("val"), batch_size=batch)
    sizes = {"train_size": len(train_loader.dataset), "val_size": len(val_loader.dataset)}
    emit("start", device=device, epochs=args.epochs, init=args.init, **sizes)
    best = None
    history = []
    checkpoint = data.path / "checkpoint.pt"
    identity = (data.revision, args.init, device, batch, args.augment, str(torch.__version__), SEED)
    if data.plan:
        identity += (data.plan.origin_sha256, data.plan.schema, tuple(data.classes))
    if args.resume:
        try:
            saved = torch.load(io.BytesIO(bounded(checkpoint, 96 * 1024 * 1024)),
                               map_location="cpu", weights_only=True)
            if saved["identity"] != identity or not 0 < len(saved["history"]) < args.epochs:
                raise ValueError
            model.load_state_dict(saved["state"])
            optimizer.load_state_dict(saved["optimizer"])
            history, best, best_state = saved["history"], saved["best"], saved["best_state"]
            torch.set_rng_state(saved["rng"])
            if device == "cuda":
                torch.cuda.set_rng_state(saved["gpu_rng"])
            elif device == "mps":
                torch.mps.set_rng_state(saved["gpu_rng"])
            torch.save(best_state, stage / "model.pt")
            for i, metrics in enumerate(history, 1):
                emit("epoch", epoch=i, epochs=args.epochs, **metrics)
        except Exception:
            raise TrainingError("invalid_checkpoint") from None
    for epoch in range(len(history)+1, args.epochs + 1):
        data.check_active()
        # Linear probing keeps pretrained batch statistics fixed even on tiny datasets.
        model.train(args.init == "scratch")
        model.classifier[-1].train()
        total_loss = 0.0
        for images, targets in train_loader:
            data.check_active()
            if args.eco:
                time.sleep(.05)
            if device == "cuda" and torch.cuda.mem_get_info()[0] < 256 * 1024 ** 2:
                raise TrainingError("low_memory")
            optimizer.zero_grad(set_to_none=True)
            loss = criterion(model(images.to(device)), targets.to(device))
            loss.backward()
            optimizer.step()
            total_loss += loss.item() * len(targets)

        model.eval()
        matrix = [[0] * len(data.classes) for _ in data.classes]
        total_val_loss = 0.0
        with torch.inference_mode():
            for images, targets in val_loader:
                scores = model(images.to(device))
                total_val_loss += criterion(scores, targets.to(device)).item() * len(targets)
                for expected, predicted in zip(targets.tolist(), scores.argmax(1).tolist()):
                    matrix[expected][predicted] += 1
        accuracy = sum(row[i] for i, row in enumerate(matrix)) / sizes["val_size"]
        metrics = dict(loss=total_loss / sizes["train_size"], val_loss=total_val_loss / sizes["val_size"],
                       val_accuracy=accuracy, macro_f1=macro_f1(matrix))
        if not all(math.isfinite(n) for n in metrics.values()):
            raise TrainingError("nonfinite_loss")
        data.check_active()
        emit("epoch", epoch=epoch, epochs=args.epochs, **metrics)
        if best is None or metrics["val_loss"] < best["val_loss"]:
            best = dict(best_epoch=epoch, confusion_matrix=matrix, **metrics)
            best_state = deepcopy({k:v.cpu() for k,v in model.state_dict().items()})
            torch.save(best_state, stage / "model.pt")
        history.append(metrics)
        if args.checkpoint:
            temp = stage / "checkpoint.tmp"
            try:
                with temp.open("xb") as stream:
                    torch.save(dict(identity=identity, history=history, best=best, best_state=best_state,
                                    state=model.state_dict(), optimizer=optimizer.state_dict(),
                                    rng=torch.get_rng_state(), gpu_rng=torch.cuda.get_rng_state()
                                    if device=="cuda" else torch.mps.get_rng_state() if device=="mps" else None), stream)
                data.check_active()
                temp.replace(checkpoint)
            except FileExistsError:
                raise TrainingError("checkpoint_busy") from None

    metadata = dict(version=1, architecture="mobilenet_v3_small", classes=data.classes,
                    init=args.init, epochs=args.epochs, device=device, seed=SEED, history=history,
                    eco=args.eco, augment=args.augment, resumed=args.resume,
                    dataset_sha256=data.revision, torch=torch.__version__, torchvision=torchvision.__version__,
                    preprocessing=dict(size=[224, 224], resize="pad_bilinear", pad=[124, 116, 104],
                                       mean=MEAN, std=STD), **sizes, **best)
    (stage / "metrics.json").write_text(json.dumps(metadata, indent=2, allow_nan=False), encoding="utf-8")
    return best


class Arguments(argparse.ArgumentParser):
    def error(self, message):
        raise TrainingError("invalid_arguments")


def main():
    parser = Arguments(description=__doc__, allow_abbrev=False)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    for key in ("game", "account", "profile", "task", "dataset-version", "run"):
        parser.add_argument("--" + key)
    parser.add_argument("--device", choices=("auto", "cpu", "cuda", "mps"), default="auto")
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--init", choices=("pretrained", "scratch"), default="pretrained")
    for flag in ("checkpoint", "resume", "eco", "augment"):
        parser.add_argument("--" + flag, action="store_true")
    try:
        args = parser.parse_args()
        if not 1 <= args.epochs <= 100 or not local(args.output):
            raise TrainingError("invalid_arguments")
        if args.output.exists():
            raise TrainingError("output_exists")
        plan = None
        fields = (args.game,args.account,args.profile,args.task,args.dataset_version,args.run)
        if any(k is not None for k in fields):
            try:
                plan = TrainingPipeline.inspect(args.dataset, Scope(*fields[:3]), *fields[3:])
                out = args.output.absolute()
                if out != plan.output and not (
                        out.name == "ready" and re.fullmatch(r"\.scene-job-[a-f0-9]{32}", out.parent.name)
                        and out.parent.parent == plan.output.parent):
                    raise ValueError
            except ValueError:
                raise TrainingError("invalid_dataset") from None
        data = read_dataset(args.dataset, plan)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=args.output.parent, prefix=".scene-") as temp:
            stage = Path(temp) / "candidate"
            stage.mkdir()
            best = train(args, data, stage)
            data.check_active()
            if plan:
                write_package(stage, plan)
            if args.output.exists():
                raise TrainingError("output_exists")
            stage.rename(args.output)
        emit("done", **best)
        return 0
    except TrainingError as exc:
        emit("error", code=str(exc))
    except ImportError:
        emit("error", code="missing_dependencies")
    except Exception:
        # Never send private file paths, labels from invalid inputs or tracebacks to the GUI.
        emit("error", code="training_failed")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
