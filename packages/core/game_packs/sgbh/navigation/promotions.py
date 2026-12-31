"""Dismiss a verified in-game promotion without touching the purchase area."""
import re
import time

import cv2
import numpy as np

from infrastructure.sampling import fresh_after


_CROSS = np.zeros((29,29),np.uint8)
for _a,_b in ((5,23),(23,5)):
    cv2.line(_CROSS,(5,_a),(23,_b),255,4)

_WIDE_CROSS = np.zeros((33,33),np.uint8)
for _a,_b in ((6,26),(26,6)):
    cv2.line(_WIDE_CROSS,(6,_a),(26,_b),255,7)


def _corner(image):
    # Only look in the game canvas. The close control is gold on a brown disc.
    area = image[30:300,335:476]
    gold = cv2.inRange(area,(80,155,210),(214,250,255))
    if cv2.countNonZero(gold) < 75:
        return
    candidates = []
    for size in (29,25,33):
        template = cv2.resize(_CROSS,(size,size))
        scores = cv2.matchTemplate(gold,template,cv2.TM_CCOEFF_NORMED)
        for y,x in np.argwhere(scores >= .72):
            tile = area[y:y+size,x:x+size]
            if cv2.countNonZero(cv2.inRange(tile,(0,28,75),(90,135,205))) < .4*size*size:
                continue
            candidates.append((scores[y,x],int(x)+335+size//2,int(y)+30+size//2))
    if candidates:
        _,x,y = max(candidates)
        if all(abs(u-x)<=4 and abs(v-y)<=4 for _,u,v in candidates):
            return x,y


def _price_button(image):
    mask = cv2.inRange(cv2.cvtColor(image[510:790,60:416],cv2.COLOR_BGR2HSV),
                       (12,125,175),(34,255,255))
    buttons = []
    for contour in cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]:
        x,y,w,h = cv2.boundingRect(contour)
        if (112 <= w <= 290 and 35 <= h <= 79 and abs(x+w/2-178) <= 28
                and cv2.contourArea(contour) > .72*w*h):
            buttons.append((60+x,510+y,w,h))
    return buttons[0] if len(buttons)==1 else None


def _two_day_close(image, reader):
    """Full-screen two-day offer. Only the detected gold X is actionable."""
    gold = cv2.inRange(image[30:130,335:476],(75,148,204),(225,255,255))
    if cv2.countNonZero(gold) < 250:
        return
    scores = cv2.matchTemplate(gold,_WIDE_CROSS,cv2.TM_CCOEFF_NORMED)
    _,score,_,(u,v) = cv2.minMaxLoc(scores)
    x,y = 335+u+16,30+v+16
    if score < .80 or not (432 <= x <= 458 and 60 <= y <= 88):
        return
    if any(abs(a-u)>3 or abs(b-v)>3 for b,a in np.argwhere(scores >= .75)):
        return
    button = _price_button(image)
    if not button:
        return
    left,top,w,h = button
    if not (720 <= top <= 740 and 200 <= w <= 228 and 48 <= h <= 70):
        return
    for start,title in ((293,"立即获得"),(381,"次日获得")):
        strip = image[198:228,start:start+76]
        if (cv2.inRange(strip,(170,90,0),(255,155,90)).mean() < 90
                or reader.read(image,(start,198,76,30),3) != title):
            return
    if reader.read(image,(left+4,top+6,w-9,h-10),3) != "前往充值":
        return
    body = reader.read(image,(56,268,364,308),3)
    if not re.search("登录|登陆|重连|断线|验证|确认|确定|支付|是否|自选|选择|领取|取消|放弃|退出|购买",body):
        return x,y


def promotion_close(image, reader):
    """Locate the X independently of the offer's name, countdown, price and stock."""
    if image.shape != (846,476,3):
        return
    if not (point := _corner(image)):
        return _two_day_close(image,reader)
    x,y = point
    if max(image[180:710,:14].mean(),image[180:710,-14:].mean()) > 90:
        return
    button = _price_button(image)
    if not button:
        return
    left,top,w,h = button
    upper = max(0,y-64)
    title = reader.read(image,(24,upper,x-50,y-upper-6),3)
    limit = reader.read(image,(115,top-41,247,38),3)
    price = reader.read(image,(left-6,top-6,w+12,h+12),3)
    if re.search(r"登录|登陆|重连|断线|验证|确认|确定|支付|是否|自选|选择|领取|取消|放弃|退出",title+limit+price):
        return
    # The cues must be in separate regions, not just anywhere in the image.
    cues = (bool(re.search("礼包|特惠|特卖|促销|超值|限时购",title)),
            bool(re.search("限购|购买次数|折扣",limit)),
            bool(re.fullmatch(r"[¥￥]\d+(?:\.\d{1,2})?",price)))
    if sum(cues) >= 2:
        return point
    # Fallback for the illustrated card: red sale ribbon above a pale item
    # list, then the centred gold price button. Never use a bare X.
    if not (396 <= x <= 449 and 90 <= y <= 145 and 626 <= top <= 690):
        return
    ribbon = image[y+167:y+202,49:425]
    items = image[y+226:top-48,128:405]
    if (cv2.inRange(ribbon,(0,0,120),(95,106,255)).mean() > 85
            and cv2.inRange(items,(118,175,213),(226,245,255)).mean() > 168):
        return point


class PromotionGuard:
    """Read a fresh frame after each close, including stacked and later offers."""

    def __init__(self):
        self.retry_at = 0

    def clear(self, image, reader, capture, click, stop, log):
        point = promotion_close(image,reader)
        if not point:
            self.retry_at = 0
            return image
        from browser_connection import PageLoading
        if time.monotonic() < self.retry_at:
            raise PageLoading("推广弹窗仍在，稍后再核对关闭按钮")
        for attempt in range(2):
            if stop.wait(.4):
                raise InterruptedError
            fresh = capture()
            if not fresh_after(image,fresh):
                raise PageLoading("推广弹窗复核画面未更新，暂不操作")
            current = promotion_close(fresh,reader)
            if not current:
                return fresh
            if max(abs(a-b) for a,b in zip(current,point)) > 3:
                raise PageLoading("推广弹窗位置变化，等待画面稳定")
            if stop.is_set():
                raise InterruptedError
            log(f"识别到推广礼包 · 仅点击右上角 ×（{attempt+1}/2），不购买")
            click(*current)
            if stop.wait(1.5):
                raise InterruptedError
            image = capture()
            if not fresh_after(fresh,image):
                self.retry_at = time.monotonic()+30
                raise PageLoading("推广弹窗关闭后画面未更新，30 秒后重新核对")
            point = promotion_close(image,reader)
            if not point:
                self.retry_at = 0
                log("推广弹窗已收起，重新核对当前页面")
                return image
        self.retry_at = time.monotonic()+30
        raise PageLoading("仍有推广弹窗，30 秒后重新核对，暂不操作地图")
