"""Bounded handling of entry notices before control passes to a game task."""
from contextlib import contextmanager
from contextvars import ContextVar
import re

import cv2

from game_packs.sgbh.tasks.beacon.beacon import locate, reward_continue
from game_packs.sgbh.execution.errors import Pause
from infrastructure.frame_diagnostics import failure
from game_packs.sgbh.policies.gameplay import current_rules
from game_packs.sgbh.vision.gear_icons import close_corner
from game_packs.sgbh.navigation.home_actions import gift_result
from game_packs.sgbh.navigation.promotions import promotion_close
from game_packs.sgbh.tasks.report.quest import control, welcome
from infrastructure.sampling import fresh_after
from game_packs.sgbh.navigation.town_queue import queue_map


TITLE = re.compile(r"(?:温馨|系统|重要|游戏|更新|活动|奖励)?提示|(?:游戏|系统|更新|活动)?公告|"
                   r"系统消息|通知|(?:每日|登录|签到|在线|离线|回归|补偿|活动|维护|更新|获得|领取)奖励|"
                   r"每日福利|登录礼包|签到有礼|恭喜获得|领取成功")
RISK = re.compile(r"购买|支付|充值|消耗|花费|扣除|元宝|钻石|价格|售价|¥|￥|限购|订阅|兑换|使用|加速|"
                  r"放弃|取消|是否|选择|切换|重登|重新登|登录失效|其他设备|异地|账号|帐号|授权|验证|隐私|"
                  r"同意|断开|断线|重连|重试|退出|删除|重置|绑定|前往|开通|分享|邀请|广告|出征|迁城")
CONTINUE = re.compile(r"点击(?:屏幕)?(?:任意(?:位置|处|区域|地方)|空白处)(?:继续|关闭|退出)?|点击继续")

_welcome_submitted = ContextVar("startup_welcome_submitted", default=None)


@contextmanager
def startup_session():
    """Keep the welcome submission across page reloads and replacement Daily sessions."""
    token = _welcome_submitted.set(False)
    try:
        yield
    finally:
        _welcome_submitted.reset(token)


def button(im, reader, word, x, y):
    """Check the entire colored control, including text outside the OCR line."""
    hsv = cv2.cvtColor(im, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (35, 94, 119), (115, 255, 255))
    mask |= cv2.inRange(hsv, (10, 145, 160), (34, 255, 255))
    for left, top, w, h, area in cv2.connectedComponentsWithStats(mask)[2][1:].tolist():
        if (72 <= w <= 310 and 28 <= h <= 78 and area >= .52*w*h
                and abs(left+w//2-x) <= 12 and abs(top+h//2-y) <= 8):
            if reader.read(im, (left,top,w,h), 4) == word:
                return left+w//2, top+h//2


def notice(im, reader):
    # Other pages may contain a claim button. Require a dimmed backdrop
    # and a centered notice title before considering any ordinary control.
    if max(im[150:690,:7].mean(), im[150:690,-7:].mean()) > 96:
        return
    labels = reader.labels(im)
    if not isinstance(labels, (list, tuple)):
        return
    headers = [(s,x,y) for s,x,y in labels if 65 <= y <= 408 and abs(x-238) <= 37 and TITLE.fullmatch(s)]
    if len(headers) != 1:
        return
    title, cx, cy = headers[0]
    body = [(s,x,y) for s,x,y in labels if cy+18 < y < 830 and 12 < x < 465]
    if not body or RISK.search("".join(s for s,_,_ in body)):
        return
    for word in ("领取", "确定"):
        choices = [(x,y) for s,x,y in body if s == word and y > cy+55 and 60 < x < 416]
        if choices:
            if len(choices) == 1 and (point := button(im, reader, word, *choices[0])):
                return title, word, point
            return
    cross = close_corner(im) or locate(im, "work_close", (355,cy-21,475,cy+22), .85)
    if cross and abs(cross[1]-cy) <= 13:
        return title, "右上角 ×", cross
    for text,x,y in body:
        if CONTINUE.fullmatch(text) and abs(x-238) <= 65 and y > cy+65:
            return title, "任意位置关闭", (x,y)
    # A plain notice without a control can consume a tap on its own title.
    # Do not guess a point among the rewards or on the underlying map.
    if title.endswith(("提示","公告","通知")) and reader.read(im, (cx-80,cy-18,160,36), 3) == title:
        return title, "提示标题区关闭", (cx,cy)


def action(im, reader, policy):
    if welcome(im):
        if policy.poll_claim_welcome and (point := control(im, "欢迎")):
            return "欢迎回家", "领取", point
        return
    if point := gift_result(im) or reward_continue(im):
        return "获得奖励", "点击继续", point
    if queue_map(im):
        return
    if policy.dismiss_promotions and (point := promotion_close(im, reader)):
        return "推广礼包", "右上角 ×", point
    return notice(im, reader)


class StartupPrompts:
    def __init__(self, daily):
        self.d = daily
        self.policy = current_rules()
        self.seen = set()

    def capture(self, delay=0):
        return self.resolve(self.d.frame(delay))

    def resolve(self, image, *, welcome_only=False):
        d = self.d
        if not self.policy.startup_prompts:
            return image
        while not welcome_only or welcome(image):
            first = action(image, d.reader, self.policy)
            if not first:
                return image
            fresh = d.frame(.35)
            if not fresh_after(image, fresh):
                return fresh
            second = action(fresh, d.reader, self.policy)
            tolerance = 0 if welcome_only else 3
            if (not second or second[:2] != first[:2]
                    or max(abs(a-b) for a,b in zip(first[2], second[2])) > tolerance):
                return fresh
            title, label, point = second
            welcome_claim = title == "欢迎回家"
            if ((title, label) in self.seen or len(self.seen) >= 5
                    or (welcome_claim and _welcome_submitted.get())):
                reason = "入场提示未消失或层数过多，停止本轮，不重复提交"
                failure(d.report, "入场提示", fresh, reason)
                raise Pause(reason)
            d.ensure_active()
            self.seen.add((title, label))
            if welcome_claim and _welcome_submitted.get() is not None:
                _welcome_submitted.set(True)
            d.report(f"入场提示 · {title} · 点击{label}")
            image = d.tap(*point, 2 if welcome_only else 1.2)
        return image
