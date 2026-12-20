"""Free shortcuts at safe map boundaries, on the task's own thread."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import threading
import time

import cv2
import numpy as np

from gameplay import current_rules
from map_controls import _icon
from town_queue import is_drawer_open, queue_map


@dataclass
class _HomeSchedule:
    next_due: float = 0
    pending: set[str] = field(default_factory=set)


_session = ContextVar("home_session", default=None)


@contextmanager
def home_session():
    """One clock per run, shared by nested tasks and report rounds."""
    if _session.get() is not None:
        yield
        return
    token = _session.set(_HomeSchedule())
    try:
        yield
    finally:
        _session.reset(token)


def home_delay():
    """Seconds until the next safe opportunity, or None outside a timed run."""
    state = _session.get()
    if state is not None:
        policy = current_rules()
        if policy.home_gift or policy.home_help:
            return max(0, state.next_due - time.monotonic())


def _find(im, key, box, minimum=.79):
    x,y,right,bottom = box
    area = im[y:bottom,x:right]
    sample = _icon("home_" + key)
    h,w = sample.shape[:2]
    _,score,_,(u,v) = cv2.minMaxLoc(cv2.matchTemplate(area,sample,cv2.TM_CCOEFF_NORMED))
    patch = area[v:v+h,u:u+w]
    if score >= minimum and patch.mean() >= .85*sample.mean():
        return x+u+w//2, y+v+h//2


def gift_point(im):
    # The number varies. Match the heart rim and check for dark digits inside.
    heart = _find(im,"heart",(194,5,280,48),.64)
    if not heart:
        return
    x,y = heart
    digits = im[y+7:y+25,x-22:x+23]
    if cv2.countNonZero(cv2.inRange(digits,(0,0,45),(58,57,146))) < 35:
        return
    gift = _find(im,"gift",(196,53,280,121),.63)
    if gift and abs(x-gift[0]) <= 4 and 57 <= gift[1]-y <= 70:
        u,v = gift
        yellow = cv2.inRange(im[v-10:v+10,u-22:u+22],(0,150,220),(186,255,255))
        if cv2.countNonZero(yellow) >= 340:
            return gift


def help_point(im):
    ally = _find(im,"alliance",(245,785,342,846))
    hand = _find(im,"hand",(241,685,345,780))
    if not ally or not hand or abs(ally[0]-hand[0]) > 5 or not 70 <= ally[1]-hand[1] <= 92:
        return
    x,y = hand
    # A plain red dot or the separate badge on the 同盟 menu is insufficient.
    badge = im[y-33:y-11,x+5:x+33]
    red = cv2.inRange(badge,(0,0,159),(98,95,255))
    for contour in cv2.findContours(red,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]:
        u,v,w,h = cv2.boundingRect(contour)
        if not (11 <= w <= 27 and 11 <= h <= 19 and cv2.contourArea(contour) >= 90):
            continue
        inside = badge[v+2:v+h-2,u+2:u+w-2]
        white = cv2.inRange(inside,(140,155,205),(255,255,255))
        if cv2.countNonZero(white) >= 6 and np.count_nonzero(white.any(axis=1)) >= 4:
            return hand


def gift_result(im):
    if not isinstance(im,np.ndarray) or im.shape != (846,476,3):
        return
    # The awarded item, player name and countdown are all variable.
    prompt = _find(im,"next",(140,662,336,846),.73)
    if (prompt and _find(im,"timer",(134,395,342,613),.71)
            and _find(im,"chest",(90,205,386,524),.73)):
        return prompt


def _map(im):
    return (isinstance(im,np.ndarray) and im.shape == (846,476,3)
            and not is_drawer_open(im) and queue_map(im))


def _clear_missing(pending, im):
    if "gift" in pending and not gift_point(im):
        pending.discard("gift")
    if "help" in pending and not help_point(im):
        pending.discard("help")


def check_home(im, frame, tap, stop, log, *, entry=False):
    """Consume a due check only on a safe map. Never navigate out of a task."""
    state = _session.get()
    if state is None:
        return on_entry(im, frame, tap, stop, log) if entry else im
    policy = current_rules()
    if not (policy.home_gift or policy.home_help):
        return im
    if stop.is_set():
        raise InterruptedError
    now = time.monotonic()
    if now < state.next_due:
        # A delayed reward can cover the next task even before the next tick.
        if (entry or "gift" in state.pending) and policy.home_gift and gift_result(im):
            return on_entry(im, frame, tap, stop, log, close_only=True)
        if state.pending and _map(im):
            _clear_missing(state.pending, im)
        return im
    if not _map(im) and not (policy.home_gift and gift_result(im)):
        return im
    if state.next_due:
        log("主页 · 定时检查已启用的礼物和互助入口")
    # Coalesce missed ticks. Record before input so a retry cannot replay a click.
    state.next_due = now + policy.home_recheck_seconds
    return on_entry(im, frame, tap, stop, log)


def on_entry(im, frame, tap, stop, log, *, close_only=False):
    """Called only for execution. Return a fresh frame after each shortcut."""
    policy = current_rules()
    prompt = gift_result(im)
    if not prompt and not _map(im):
        return im
    state = _session.get()
    pending = state.pending if state is not None else set()

    def refresh():
        if stop.wait(.35):
            raise InterruptedError
        return frame()

    def click(point):
        if stop.is_set():
            raise InterruptedError
        result = tap(*point, 1)
        return result if isinstance(result,np.ndarray) else frame()

    def verify(key, locate):
        nonlocal im
        point = locate(im)
        if not point:
            pending.discard(key)
            return
        if key in pending:
            return
        location = _map(im)
        im = refresh()
        if location and _map(im) == location and locate(im) == point:
            pending.add(key)
            return point

    def wait_map(image, *, awaiting_gift=False):
        from quest import control, welcome
        claimed = False
        for _ in range(6):
            if _map(image) or (awaiting_gift and gift_result(image)):
                return image
            if not claimed and welcome(image):
                point = control(image, "欢迎")
                image = refresh()
                if point and welcome(image) and control(image, "欢迎")==point:
                    claimed = True
                    log("主页 · 领取延迟出现的欢迎回家收益，不重复点击原入口")
                    image = click(point)
                continue
            image = refresh()
        from browser_connection import PageLoading
        raise PageLoading("主页快捷操作后尚未返回地图，暂不重复点击")

    if policy.home_gift:
        if not prompt and (point := verify("gift",gift_point)):
            log("主页 · 领取爱心下方的黄色礼物")
            im = click(point)
            for _ in range(5):
                if gift_result(im):
                    break
                im = refresh()
            prompt = gift_result(im)
            if not prompt:
                log("主页 · 未确认宝箱奖励，不重复领取")
                im = wait_map(im, awaiting_gift=True)
        if prompt := gift_result(im):
            pending.add("gift")
            im = refresh()
            if gift_result(im) == prompt:
                log("主页 · 已确认宝箱奖励，点击继续")
                im = click(prompt)
            im = wait_map(im)
    if not close_only and policy.home_help and _map(im) and (point := verify("help",help_point)):
        log("主页 · 点击一次带数字的同盟互助握手")
        im = wait_map(click(point))
    if pending and _map(im):
        _clear_missing(pending, im)
    return im


def daily_entry(d):
    if getattr(d.browser,"mode",None) == "background":
        d.last = check_home(d.last, d.frame, d.tap, d.stop or threading.Event(), d.log, entry=True)
