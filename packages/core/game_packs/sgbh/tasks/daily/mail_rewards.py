"""Claim mail once per category on a verified mail page."""
import cv2
import numpy as np

from game_packs.sgbh.tasks.beacon.beacon import locate, sample
from game_packs.sgbh.tasks.events.campaign_rewards import reward_action
from game_packs.sgbh.execution.errors import Pause
from game_packs.sgbh.policies.gameplay import MAIL_POLL
from infrastructure.frame_diagnostics import failure
from infrastructure.sampling import observe
from game_packs.sgbh.navigation.town_queue import queue_map
from game_packs.sgbh.vision.visual_controls import match

TABS = ("征战", "同盟", "系统", "汇报", "保存")
CENTERS = (58, 147, 237, 327, 417)


def entrance(im):
    if queue_map(im):
        return locate(im, "mail_entry", (385, 615, 476, 755), .78)


def label(im, name, bounds):
    found = match(im, sample("mail_" + name), bounds, .76, grayscale=True)
    return found.center if found else None


def back_point(im):
    if locate(im, "mail_title", (165, 0, 311, 55), .8):
        return locate(im, "mail_back", (0, 765, 142, 846), .8)


def page(im):
    back = back_point(im)
    if not back:
        return
    tabs = tuple(label(im, f"tab{i}", (x-42, 698, x+42, 757)) for i, x in enumerate(CENTERS))
    if not all(tabs):
        return
    # The selected tab has a lighter brown background than the other four.
    fill = [float(np.median(im[704:710, x-20:x+20, 2])) for x in CENTERS]
    order = sorted(range(len(fill)), key=fill.__getitem__, reverse=True)
    if fill[order[0]] - fill[order[1]] < 12:
        return
    return order[0], tabs, back


def claim(im):
    # With the “全部” filter the delete control moves to the middle.
    # Only match the full claim label in either verified right-hand position.
    return label(im, "claim", (234, 636, 469, 691))


def tab_state(im, index, reader=None):
    state = page(im)
    if not state or state[0] != index:
        return
    point = claim(im)
    if not point and reader is not None:
        candidates = [(x,y) for t,x,y in reader.labels(im)
                      if t == "一键已读领取" and (300 <= x <= 350 or 375 <= x <= 415) and 650 <= y <= 675]
        if len(candidates) == 1:
            box, scale = ((315,637,150,55),2) if candidates[0][0] >= 375 else ((234,636,161,55),4)
            if reader.read(im,box,scale) == "一键已读领取":
                point = candidates[0]
    if not point:
        return
    x, y = point
    button = im[y-17:y+17, x-38:x+38]
    # Read the background, excluding light lettering. The supplied empty
    # button is muted brown. We still send the requested single tap.
    hsv = cv2.cvtColor(button, cv2.COLOR_BGR2HSV)
    muted = float(np.median(hsv[:, :, 1])) < 80
    right = CENTERS[index]+25
    dot = im[731:753, right-10:right+15]
    red = ((dot[:, :, 2] > 170) & (dot[:, :, 1] < 90) & (dot[:, :, 0] < 100)).sum() > 30
    return point, muted, bool(red)


def stable(d, read, attempts=6):
    return observe(d.frame, read, attempts=attempts, timeout=12).value


def run_mail(d):
    point = stable(d, entrance)
    if not point:
        d.report(f"{MAIL_POLL} · 未确认入口，本次跳过")
        return
    d.report(f"{MAIL_POLL} · 点击信函入口")
    d.tap(*point, 1)
    state = stable(d, page)
    if not state:
        raise Pause("信函领取 · 未确认信函详情页")
    for index, name in enumerate(TABS[:-1]):
        d.report(f"{MAIL_POLL} · 点击{name}标签")
        d.tap(*state[1][index], .7)
        before = stable(d, lambda im: tab_state(im, index, d.reader))
        if not before:
            selected = page(d.last)
            reason = ("详情或标签布局未确认" if not selected else
                      "选中标签不符" if selected[0] != index else "一键已读领取未确认或不稳定")
            failure(d.report,MAIL_POLL,d.last,name+reason,boxes=((234,636,235,55),(0,698,476,59)))
            raise Pause(f"信函领取 · {name}{reason}")
        d.report(f"{MAIL_POLL} · {name}点击一键已读领取")
        d.tap(*before[0], 1)

        def result(im):
            current = tab_state(im, index, d.reader)
            if current:
                return "信函", current
            reward = reward_action(d.reader, im)
            if reward:
                return "奖励", reward

        after = stable(d, result)
        if not after:
            failure(d.report,MAIL_POLL,d.last,f"{name}领取结果不明，本轮不重复提交")
            raise Pause(f"信函领取 · {name}领取结果不明，本轮不重复提交")
        if after[0] == "奖励":
            d.report(f"{MAIL_POLL} · {name}已领取，确认奖励提示")
            d.tap(*after[1][1], 1)
        elif before[2] and not after[1][2]:
            d.report(f"{MAIL_POLL} · {name}已完成已读领取操作，未读标记消失")
        elif not before[1] and after[1][1]:
            d.report(f"{MAIL_POLL} · {name}已完成已读领取操作，可用按钮变为灰色")
        elif before[1] and after[1][1] and not before[2]:
            d.report(f"{MAIL_POLL} · {name}按钮置灰，暂无可确认奖励")
        else:
            d.report(f"{MAIL_POLL} · {name}领取结果不明，本轮不重复提交")
        state = stable(d, page)
        if not state or state[0] != index:
            raise Pause(f"信函领取 · {name}领取后未确认原标签")
    d.tap(*state[2], 1)
    if not stable(d, queue_map):
        raise Pause("信函领取 · 未确认返回地图")
    d.report(f"{MAIL_POLL} · 已检查四个标签并返回地图")
