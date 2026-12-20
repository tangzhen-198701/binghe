from pathlib import Path

import cv2
import numpy as np

PACKAGE = "com.eg.android.AlipayGphone"


class Phone:
    def __init__(self):
        import adbutils
        from maa.controller import AdbController
        from maa.toolkit import Toolkit

        if not Toolkit.init_option("."):
            raise RuntimeError("Maa 初始化失败")
        devices = adbutils.adb.device_list()
        if len(devices) != 1:
            raise RuntimeError("请仅连接一台已授权的安卓设备")
        self.dev = devices[0]
        self.ctrl = AdbController(adbutils.adb_path(), self.dev.serial)
        self.ctrl.set_screenshot_use_raw_size(True)
        if not self.ctrl.post_connection().wait().succeeded:
            raise RuntimeError("连接失败")

    def check(self):
        if self.dev.app_current().package != PACKAGE:
            raise RuntimeError("支付宝不在前台")

    def screen(self):
        self.check()
        job = self.ctrl.post_screencap().wait()
        if not job.succeeded:
            raise RuntimeError("截图失败")
        image = job.get()
        if image is None or image.ndim != 3 or image.shape[2] != 3 or image.max() < 12:
            raise RuntimeError("无法读取有效游戏画面")
        return image.copy()

    def click(self, x, y):
        self.check()
        if not self.ctrl.post_click(x, y).wait().succeeded:
            raise RuntimeError("点击失败")


def crop(im, box):
    x, y, w, h = box
    if min(x, y) < 0 or min(w, h) < 2 or y + h > len(im) or x + w > im.shape[1]:
        raise ValueError("区域越界")
    return im[y : y + h, x : x + w]


def match(im, ref):
    if (
        im.shape != ref.shape
        or min(ref.shape[:2]) < 4
        or ref.astype(float).std(axis=(0, 1)).max() < 10
    ):
        return False
    return cv2.norm(im, ref, cv2.NORM_L2) / np.sqrt(im.size) < 12


class Vision:
    def __init__(self, root):
        self.root = Path(root)

    def preflight(self, tasks):
        for task in tasks:
            if not task["enabled"]:
                continue
            if task.get("raid3"):
                for n in (4,6,7,8,9,10,12,23,31,34,35,190):
                    if self.load(f"raid{n}").shape != (846,476,3):
                        raise ValueError("流寇模板尺寸错误")
                continue
            for step in (
                task["steps"]
                + task.get("return", [])
                + ([task["busy"]] if task.get("busy") else [])
            ):
                ref = self.load(step["id"])
                keys = ["guard", "button"]
                if step["type"] == "出征":
                    keys.extend(["team", "level", "back"])
                    for field in ("energy", "cost"):
                        self.number(ref, step[field])
                for key in keys:
                    region = crop(ref, step[key])
                    if not match(region, region):
                        raise ValueError(f"{step['id']} 的 {key} 缺少可识别图案")

    def load(self, name):
        if not name.isalnum():
            raise ValueError("无效模板名")
        im = cv2.imdecode(np.fromfile(self.root / (name + ".png"), np.uint8), 1)
        if im is None:
            raise ValueError(name)
        return im

    def save(self, name, im):
        cv2.imencode(".png", im)[1].tofile(self.root / (name + ".png"))

    def has(self, im, step, key):
        ref = self.load(step["id"])
        return im.shape == ref.shape and match(
            crop(im, step[key]), crop(ref, step[key])
        )

    def number(self, im, box):
        # Tight, fixed-height numeric field. Every foreground column must be accounted for.
        img = crop(im, box)
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        mask = gray >= 180
        cols = np.flatnonzero(mask.any(axis=0))
        if (
            not len(cols)
            or cols[0] == 0
            or cols[-1] == img.shape[1] - 1
            or mask[[0, -1]].any()
        ):
            raise ValueError("数字缺失或截断")
        groups = np.split(cols, np.where(np.diff(cols) > 1)[0] + 1)
        if len(groups) > 4:
            raise ValueError("数字过长")
        out = ""
        for g in groups:
            part = mask[:, g].astype(np.uint8) * 255
            found = []
            for n in range(10):
                ref = cv2.cvtColor(self.load(str(n)), cv2.COLOR_BGR2GRAY) >= 180
                ref = ref[:, ref.any(axis=0)].astype(np.uint8) * 255
                if ref.shape == part.shape and np.mean(ref != part) < 0.015:
                    found.append(str(n))
            if len(found) != 1:
                raise ValueError("数字识别不确定")
            out += found[0]
        return int(out)
