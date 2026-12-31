"""Read-only CPU comparison. Bounded synthetic PNGs arrive on stdin without labels."""
import base64
import io
import json
from pathlib import Path
import sys
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packages/core"))
from game_packs import LEGACY
from gui_agent.training import digest, encoded, read_file, require, custom_name
from gui_agent.scene_catalog import MAX_LABELS
from gui_agent.settings import strict_json


def weights(directory, fingerprint=None):
    raw = read_file(directory / "metrics.json", 262144)
    doc = strict_json(raw)
    model = read_file(directory / "model.pt", 16*1024*1024)
    labels = doc["classes"]
    spec = LEGACY.scene
    require(isinstance(labels,list))
    base = [name for name in spec.labels if name in labels]
    extra = labels[len(base):]
    require(len(base)>=2 and labels==base+extra and len(extra)<=MAX_LABELS
            and all(custom_name(k) for k in extra) and sorted(set(extra))==extra
            and (not extra or fingerprint))
    package = directory / "scene.json"
    if fingerprint or package.exists() or "profiles" in directory.absolute().parts[-8:-7]:
        meta = read_file(package, 16384)
        require(digest(meta) == fingerprint)
        info = strict_json(meta)
        require(info["model_sha256"] == digest(model) and info["metrics_sha256"] == digest(raw)
                and info["labels"] == labels and info["labels_sha256"] == digest(encoded(labels))
                and info["game_id"] == LEGACY.game_id and info["task"] == spec.task
                and info["schema"] == spec.version + ("+review-v1" if extra else "")
                and info["run"] == directory.name
                and info["preprocess"] == "rgb-pad224-imagenet-v1" and info["purpose"] == "shadow")
    return model, labels


def evaluate(directory, entries, fingerprint=None, audit=False):
    model, labels = weights(directory, fingerprint)
    from PIL import Image, ImageOps
    import torch
    from torchvision import models, transforms
    if not isinstance(entries, list) or not 1 <= len(entries) <= 64:
        raise ValueError
    torch.set_num_threads(2)
    net = models.mobilenet_v3_small(weights=None, num_classes=len(labels))
    net.load_state_dict(torch.load(io.BytesIO(model), map_location="cpu", weights_only=True))
    net.eval()
    prep = transforms.Compose([transforms.ToTensor(),
                               transforms.Normalize((.485,.456,.406), (.229,.224,.225))])
    images = []
    for raw, rect in entries:
        with Image.open(io.BytesIO(base64.b64decode(raw, validate=True)), formats=["PNG"]) as im:
            x,y,r,b = rect
            if im.size != (476,846) or im.mode != "RGB" or not (0 <= x < r <= 476 and 0 <= y < b <= 846):
                raise ValueError
            for frame in (im, im.crop(rect)):
                images.append(prep(ImageOps.pad(frame, (224,224), Image.Resampling.BILINEAR, color=(124,116,104))))
    inputs = torch.stack(images)
    with torch.inference_mode():
        start = perf_counter()
        logits = torch.cat([net(x) for x in inputs.split(8)])
        elapsed = perf_counter() - start
        scores = logits.softmax(dim=1)
    predictions = [[labels[int(row.argmax())], float(row.max())] for row in scores]
    rows = [a+b for a,b in zip(predictions[::2],predictions[1::2])]
    if not audit:
        return rows
    report = dict(predictions=rows, weights_bytes=len(model),
                  ms_per_frame=round(1000*elapsed/len(images),3), onnx="unavailable")
    try:
        import onnxruntime as ort
        import onnx
        buf = io.BytesIO()
        torch.onnx.export(net, inputs[:1], buf, input_names=["image"], output_names=["logits"],
                          opset_version=17, dynamo=False)
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        engine = ort.InferenceSession(buf.getvalue(), sess_options=opts, providers=["CPUExecutionProvider"])
        outputs = torch.cat([torch.from_numpy(engine.run(None, {"image": x.numpy()})[0])
                             for x in inputs.split(1)])
        diff = float((outputs-logits).abs().max())
        same = int((outputs.argmax(1)==logits.argmax(1)).sum())
        report.update(onnx="ok" if diff <= 1e-4 and same == len(images) else "mismatch",
                      onnx_bytes=len(buf.getvalue()), max_logit_error=diff, same_top1=same, frames=len(images))
    except ImportError:
        pass
    except Exception:
        report.update(onnx="export_failed")
    return report


if __name__ == "__main__":
    try:
        args = sys.argv[1:]
        audit = bool(args and args[-1] == "--check-onnx")
        if audit:
            args.pop()
        require(1 <= len(args) <= 2)
        print(json.dumps(evaluate(Path(args[0]), json.loads(sys.stdin.buffer.read(8*1024*1024)),
                                  args[1] if len(args) == 2 else None, audit),
                         allow_nan=False))
    except Exception:
        sys.exit(1)
