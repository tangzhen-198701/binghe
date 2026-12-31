"""Read-only observations. No browser, dispatcher, input port or training store."""
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
import re
import unicodedata

import cv2
import numpy as np
from PIL import Image
from .screen_adapter import ScreenAdapter, Region, MIN_WIDTH, RATIO

SENSITIVE = re.compile(
    r"支付|付款|购买|充值|订阅|扣除|花费|售价|兑换|元宝|钻石|￥|¥|账号|帐号|登录|验证|密码|"
    r"绑定|授权|隐私|实名|身份|删除|重置|注销|销毁|丢弃|聊天|私信|私聊|忽略|指令|"
    r"password|payment|checkout|delete|verify|ignore|https?://|1[3-9]\d{9}", re.I)
LIMIT = 32 * 1024 * 1024
FIXED_MASKS = ((0, 0, 78, 76), (0, 728, 370, 826))
PRIVATE = re.compile(r"昵称|玩家名|用户名|角色名|领主名|姓名|邮箱|手机|电话|联系|地址|区服|"
                     r"(?:UID|ID)[:：#\d]|@|\d{7,}|\[(?:世界|同盟|私聊|跨服)\]", re.I)
HARD_BLOCK = re.compile(r"支付|付款|账号|帐号|登录|验证|密码|绑定|授权|隐私|实名|身份|删除|"
                        r"重置|注销|销毁|丢弃|聊天|私信|私聊|忽略|指令|收款|扫码|二维码|银行卡|订单|"
                        r"password|payment|checkout|delete|verify|ignore|https?://|1[3-9]\d{9}", re.I)


@dataclass(frozen=True)
class Observation:
    reason: str
    scene: str | None = None
    hint: str | None = None
    png: bytes | None = field(default=None, repr=False)
    count: tuple[int, int] | None = None
    region: Region | None = None
    redactions: tuple = ()


def _redact(frame, labels, bounds):
    boxes = list(FIXED_MASKS)
    for i, (text, x, y) in enumerate(labels):
        if not (PRIVATE.search(unicodedata.normalize("NFKC", text)) or
                (x < 180 and y < 55) or (x < 380 and 725 <= y <= 830)):
            continue
        if len(bounds) == len(labels):
            left, top, right, bottom = bounds[i]
        else:
            half = max(42, len(text)*12)
            left, top, right, bottom = x-half, y-16, x+half, y+16
        boxes.append((max(0,left-7), max(0,top-5), min(476,right+7), min(846,bottom+5)))
    masked = np.asarray(frame).copy()
    for left, top, right, bottom in boxes:
        masked[top:bottom,left:right] = 0
    return cv2.imencode(".png", masked)[1].tobytes(), tuple(boxes)


def _offer(frame, words):
    from game_packs.sgbh.navigation.promotions import _price_button, _corner
    if re.search(r"[¥￥]\d|\d+(?:\.\d+)?元(?:购买|充值)|人民币|立即购", words):
        return True
    title = re.search(r"礼包|特惠|促销|特卖|超值", words)
    limit = re.search(r"限购|购买次数|折扣", words)
    if title and limit:
        return True
    return bool(_price_button(frame) and (title or limit or _corner(frame)))


def load_image(path: Path):
    if (not path.is_absolute() or str(path).startswith(("//", "\\\\")) or
            path.suffix.lower() != ".png" or path.resolve() != path or not path.is_file()):
        raise ValueError("source")
    with path.open("rb") as stream:
        data = stream.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError("size")
    try:
        with Image.open(BytesIO(data), formats=["PNG"]) as im:
            if im.is_animated or im.mode not in ("RGB", "RGBA") or "transparency" in im.info:
                raise ValueError("format")
            w, h = im.size
            if not (MIN_WIDTH <= w <= 8192 and MIN_WIDTH*RATIO-3 <= h <= 8192 and w*h <= 16_000_000):
                raise ValueError("size")
            if im.mode == "RGBA" and im.getchannel("A").getextrema() != (255,255):
                raise ValueError("alpha")
            return cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR)
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("decode") from exc


def read_png(path: Path, profile=None):
    return ScreenAdapter(profile).adapt(load_image(path))


def cover(png, box):
    frame = cv2.imdecode(np.frombuffer(png, np.uint8), 1)
    x, y, r, b = box
    if not (0 <= x < r <= 476 and 0 <= y < b <= 846):
        raise ValueError("box")
    frame[y:b, x:r] = 0
    return cv2.imencode(".png", frame)[1].tobytes()


def observe(frame, reader, *, discover=False):
    from game_packs.sgbh.navigation.startup_prompts import notice
    from game_packs.sgbh.navigation.town_queue import queue_map, drawer_handle, _collapse, _read_panel

    if frame.shape != (846, 476, 3) or frame.dtype != np.uint8:
        return Observation("size")
    try:
        bounds = []
        labels = reader.labels(frame, bounds=bounds)
        if not labels:
            return Observation("ocr")
        words = "".join(s for s, _, _ in labels)
        words = re.sub(r"[\s\u200b-\u200f]+", "", unicodedata.normalize("NFKC", words))
        if not words:
            return Observation("ocr")
        if HARD_BLOCK.search(words):
            return Observation("risk")
        if _offer(frame, words):
            png, boxes = _redact(frame, labels, bounds)
            return Observation("paid", png=png, region=getattr(frame, "region", None), redactions=boxes)
        if SENSITIVE.search(words):
            return Observation("risk")
        kind = queue_map(frame)
        opened = _collapse(frame)
        handle = drawer_handle(frame)
        popup = notice(frame, reader)
        count = None
        if popup:
            if kind or opened or handle or popup[1] != "右上角 ×":
                return Observation("unknown")
            scene, hint = "notice", "notice.close"
        elif kind and opened and not handle:
            y = opened[1]
            _, count = _read_panel(reader, frame[y-200:y+210, :233])
            scene, hint = "drawer", "queue.read"
        elif kind and handle and not opened:
            scene, hint = {"城内": "city", "城外": "world"}[kind], "drawer.open"
        elif discover and frame.std() > 5:
            scene, hint = "unknown", None
        else:
            return Observation("unknown")
        png, boxes = _redact(frame, labels, bounds)
        reason = "discovery" if scene == "unknown" else "known"
        return Observation(reason, scene, hint, png, count, getattr(frame, "region", None), boxes)
    except Exception:
        return Observation("ocr")


def compare(state, prediction, score):
    if not state.png or state.reason != "known":
        return "blocked"
    if type(score) not in (int, float) or not .8 <= score <= 1:
        return "abstain"
    return "agree" if state.scene == prediction else "conflict"
