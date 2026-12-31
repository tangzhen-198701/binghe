from infrastructure.ocr import SystemOCR
import time
from pathlib import Path
from game_packs.sgbh.paths import ROOT

import cv2
import numpy as np

from game_packs.sgbh.policies.gameplay import current_rules
from game_packs.sgbh.navigation.home_actions import home_session
from game_packs.sgbh.navigation.promotions import PromotionGuard


def resampled_formation_label(region, sample):
    """Match softened HD text without accepting a dimmed panel or a changed glyph."""
    area = cv2.GaussianBlur(region, (5,5), 1.25)
    label = cv2.GaussianBlur(sample, (5,5), 1.25)
    scores = cv2.matchTemplate(area, label, cv2.TM_CCOEFF_NORMED)
    _, score, _, (x, y) = cv2.minMaxLoc(scores)
    if score < .95:
        return False
    h, w = label.shape[:2]
    difference = cv2.absdiff(area[y:y+h,x:x+w], label)
    return cv2.blur(difference, (10,10)).max() < 21


def energy_floor(im):
    # Ignore both ends of the bar and leave a margin for rounded pixels.
    pixels = im[513:518, 46:108].astype(float)
    b, g, r = cv2.split(pixels)
    filled = (g > 90) & (g > 1.3*r) & (g > 1.25*b)
    width = int(np.cumprod(filled, axis=1).sum(axis=1).max())
    return max(0, width - 3) * 200 // 80


class ReportView:
    """Use the same window, login and stop checks during reports and idle periods."""

    def __init__(self, phone, stop, log):
        self.phone = phone
        self.stop = stop
        self.log = log
        self.origin = None
        self.conflict = None
        if getattr(phone, "mode", None) == "background":
            sample = Path("profiles/daily/42.png")
            if sample.exists():
                self.conflict = cv2.imdecode(np.fromfile(sample, np.uint8), 1)

    def frame(self):
        if self.stop.is_set():
            raise InterruptedError
        if getattr(self.phone, "mode", None) == "background":
            from browser_connection import PageLoading
            for attempt in range(5):
                try:
                    im = self.phone.screen(game_only=True)
                    break
                except PageLoading as exc:
                    if attempt == 4:
                        raise
                    self.log(f"重新读取画面 {exc}")
                    if self.stop.wait(2):
                        raise InterruptedError
        else:
            im = self.phone.screen()
        layout = {(846, 476): (484, 182), (1032, 1920): (484, 182), (1128, 2100): (553, 276)}.get(im.shape[:2])
        if layout is None or (self.origin and self.origin != layout):
            raise RuntimeError("游戏窗口尺寸变化，请恢复已校准的窗口")
        self.origin = layout
        x, y = layout
        area = im if im.shape[:2] == (846,476) else im[y:y+846,x:x+476]
        if self.conflict is not None:
            region = area[389:429,141:331]
            if cv2.norm(region, self.conflict[389:429,141:331]) < 12*np.sqrt(region.size):
                raise RuntimeError("账号已在其他地方登录，停止执行，不自动重连")
        return area

    def click(self, x, y):
        if self.stop.is_set():
            raise InterruptedError
        self.phone.click(x + self.origin[0], y + self.origin[1])

    def tap(self, x, y, delay=1.6):
        self.click(x, y)
        if self.stop.wait(delay):
            raise InterruptedError


@home_session()
def run_rogue(t,phone,v,rules,stop,log,dry):
    from game_packs.sgbh.navigation.home_actions import check_home, gift_result, MutualHelp
    from game_packs.sgbh.tasks.report.quest import (ReportRetry, active_plus, exit_city, open_search, control,
                       dismiss_search, search_panel, town_button)
    from datetime import date
    started_day = date.today()
    deadline = time.monotonic() + 3600
    view = ReportView(phone, stop, log)
    frame, tap = view.frame, view.tap

    def hit(im,n,x,y,w,h,tol=13):
        if (n,x,y,w,h) == (34,384,806,52,31) and getattr(phone,"mode",None)=="background":
            # Correlation alone also matches a darkened 城镇 behind a modal.
            return town_button(im)
        a=im[y:y+h,x:x+w]
        scaled = view.origin == (553, 276) and n in (8,9,10,12,31)
        b=v.load(("scale" if scaled else "raid")+str(n))[y:y+h,x:x+w]
        if not scaled and (view.origin == (553, 276) or getattr(phone,"mode",None)=="background") and (x,y) != (47,501):
            region = im[y-2:y+h+2,x-2:x+w+2]
            score = cv2.matchTemplate(region,b,cv2.TM_CCOEFF_NORMED).max()
            if score >= (0.93 if tol <= 8 else 0.86):
                return True
            if n in (10,31) and getattr(phone, "mode", None) == "background":
                return resampled_formation_label(region, b)
            if (n,x,y,w,h) == (8,96,482,73,22):
                # The small 搜索流寇 title loses sharp edges when the canvas is resampled.
                title = cv2.GaussianBlur(region, (5,5), 1.6)
                sample = cv2.GaussianBlur(b, (5,5), 1.6)
                if cv2.matchTemplate(title, sample, cv2.TM_CCOEFF_NORMED).max() >= .94:
                    return search_panel(im)
        return any(cv2.norm(im[y+d:y+d+h,x:x+w], b) < tol*np.sqrt(a.size)
                   for d in (0,-1,1,-2,2)) or (scaled and cv2.matchTemplate(im[y-2:y+h+2,x-2:x+w+2], b, cv2.TM_CCOEFF_NORMED).max() >= .94)

    def require(ok,msg):
        if not ok: raise RuntimeError("流寇停止 · "+msg)

    def panel(im):
        return hit(im,10,190,85,95,22,8)
    def win(im):
        return hit(im,31,352,748,65,17,7)
    log("流寇 · 正在获取游戏首帧")
    def welcome(image):
        return hit(image,"welcome",130,140,219,57,10) and hit(image,"welcome",148,630,174,58,10)

    guard = PromotionGuard() if not dry and t.get("raid3") and current_rules().dismiss_promotions else None
    return_from_mall = not dry and t.get("raid3") and current_rules().return_from_mall

    # Let the initial welcome/gift flow settle and handle its own handshake.
    mutual_help = None

    def report_frame(reader):
        from game_packs.sgbh.vision.map_controls import mall_back_point
        image = frame()
        if guard:
            image = guard.clear(image, reader, frame, view.click, stop, log)
        if mutual_help:
            image = mutual_help.check(image, reader, frame, view.click, stop, log)
        if return_from_mall and (point := mall_back_point(image)):
            from browser_connection import PageLoading
            if stop.wait(.4):
                raise InterruptedError
            fresh = frame()
            current = mall_back_point(fresh)
            if not current:
                return fresh
            if max(abs(a-b) for a,b in zip(point,current)) > 3:
                raise PageLoading("商城返回按钮位置变化，稍后重新核对")
            log("奏报 · 已确认商城，只点击左下角返回，不购买")
            tap(*current)
            for _ in range(5):
                image = frame()
                if exit_city(image) or town_button(image):
                    log("奏报 · 已从商城返回地图，继续核对任务")
                    return image
                if stop.wait(.5):
                    raise InterruptedError
            raise PageLoading("商城返回后尚未确认地图，等待复查，不连续点击")
        return image

    def ready(image):
        return (exit_city(image) or hit(image,34,384,806,52,31,22)
                or welcome(image) or gift_result(image) or (not dry and t.get("continuous") and (
                    arena_result(image, result_sample)
                    or (panel(image) and hit(image,31,195,809,86,22,7))
                    or (hit(image,8,96,482,73,22) and search_panel(image))
                    or (hit(image,23,26,494,21,27,20) and hit(image,23,32,784,60,34,20)))))

    if getattr(phone, "mode", None) == "background":
        from contextlib import closing
        from game_packs.sgbh.tasks.daily.daily import Daily, Reader, arena_result
        from game_packs.sgbh.tasks.report.quest import reference
        from game_packs.sgbh.navigation.web_ready import wait_ready
        daily_dir = ROOT / "profiles" / "daily"
        result_sample = reference("daily/10") if (daily_dir / "10.png").exists() else None
        # Verify the OCR path before any click, including dismissing a welcome popup.
        with closing(Reader()) as reader:
            reader.check_available()
            log(f"{SystemOCR.name} 本机简体中文文字识别自检通过")
            retry_network = not dry
            while True:
                try:
                    im = wait_ready(phone, lambda: report_frame(reader), ready,
                                    stop, log, retry_network=retry_network)
                    if dry and gift_result(im):
                        log("主页 · 宝箱奖励遮挡，预览和扫描不点击")
                        return False
                    if not dry and t.get("continuous") and arena_result(im, result_sample):
                        log("奏报 · 检测到上次演武场结算，核实后返回地图")
                        daily = Daily(phone, reader, daily_dir, stop=stop, log=log)
                        with closing(daily.db):
                            daily.set_execution(True)
                            daily.report_arena(resume_result=True)
                            im = daily.last
                    # Offline rewards and promotions may arrive after the first map frame.
                    if not dry and not welcome(im) and not gift_result(im):
                        for _ in range(6):
                            if stop.wait(1):
                                raise InterruptedError
                            im = report_frame(reader)
                            if welcome(im) or gift_result(im):
                                break
                    if welcome(im):
                        if dry:
                            log("已识别欢迎回家弹窗，预览不领取")
                            return False
                        log("关闭欢迎回家弹窗，领取免费离线收益")
                        tap(*control(im, "欢迎"),2)
                        im = report_frame(reader)
                    if not dry and t.get("raid3"):
                        im = check_home(im, lambda: report_frame(reader), tap, stop, log, entry=True)
                    if not dry:
                        mutual_help = MutualHelp()
                        im = mutual_help.check(im, reader, frame, view.click, stop, log)
                    if exit_city(im):
                        from game_packs.sgbh.tasks.city.building_memory import on_city
                        on_city(reader, im, log, dry)
                    break
                except RuntimeError as error:
                    from browser_connection import PageLoading
                    if dry or not t.get("continuous") or not isinstance(error, PageLoading):
                        raise
                    if (turn := t.get("report_turn")) and turn.rotating:
                        turn.deferred = True
                        log(f"奏报 · {error}，结束本轮奏报")
                        return False
                    retry_network = False
                    log(f"奏报 · {error}，30 秒后继续检查原页面")
                    if stop.wait(30):
                        raise InterruptedError
    else:
        im=frame()
    log(f"流寇 · 已获取画面 {im.shape[1]}×{im.shape[0]}")
    if not dry and t.get("continuous"):
        if panel(im) and hit(im,31,195,809,86,22,7):
            log("配兵页尚未提交，返回重新核验")
            tap(*control(im, "返回"),2)
            im=frame()
        if hit(im,8,96,482,73,22) and search_panel(im):
            log("关闭流寇搜索页，重新核验地图和体力")
            dismiss_search(im, tap)
            im=frame()
        if hit(im,23,26,494,21,27,20) and hit(im,23,32,784,60,34,20):
            tap(*control(im, "返回"),2)
            im=frame()
    city=exit_city(im)
    world=hit(im,34,384,806,52,31,22)
    if not (city or world) and getattr(phone, "mode", None) == "background":
        if not dry and t.get("continuous"):
            if (turn := t.get("report_turn")) and turn.rotating:
                turn.deferred = True
            log("奏报 · 地图尚未稳定，等待下一轮核对，不点击")
            return False
        raise RuntimeError("未识别地图，请在专用 Chrome 窗口中检查登录状态和弹窗，等待地图加载后再预览")
    require(city or world,"请从城内或城外地图启动")
    if dry:
        if t.get("scan_only") and getattr(phone,"mode",None) == "background":
            from game_packs.sgbh.tasks.report.quest import read_task
            with closing(Reader()) as reader:
                report = read_task(phone,reader,frame,tap,stop,log,navigate=False)
            log(f"扫描结束 · 识别到 {len(report)} 项流寇任务，未完成 {sum(q.done < q.total for q in report)} 项，未出征")
            return False
        log("流寇 · 已识别地图，预览不出征")
        return False
    if getattr(phone,"mode",None) == "background":
        from contextlib import closing
        from game_packs.sgbh.tasks.daily.daily import Reader
        from game_packs.sgbh.tasks.report.quest import hunt
        def map_frame():
            from browser_connection import PageLoading
            try:
                image = report_frame(reader)
            except PageLoading as error:
                raise ReportRetry(f"网页画面暂不可用 · {error}") from error
            if welcome(image):
                log("关闭延迟出现的欢迎回家弹窗")
                tap(*control(image, "欢迎"),3)
                return report_frame(reader)
            return image
        with closing(Reader()) as reader:
            hunt(t,phone,rules,stop,log,map_frame,hit,tap,require,reader)
        return True
    if city:
        tap(*city,4)
    im=frame()
    require((hit(im,4,42,204,36,17,23) or hit(im,34,17,374,32,34,25)) and hit(im,34,384,806,52,31,22),"城外地图未就绪")
    from contextlib import closing
    from game_packs.sgbh.tasks.daily.daily import Reader
    from game_packs.sgbh.tasks.report.quest import wait_for_teams, wait_profile
    with closing(Reader()) as reader:
        im, _ = wait_for_teams(reader, frame, hit, stop, log, image=im,
                       started_day=started_day, reason=lambda: rules.reason(t),
                       timeout=max(0, deadline - time.monotonic()))
        tap(*control(im, "头像"),3)
        im = wait_profile(reader, frame, hit, tap, stop, log)
    # Accept only calibrated values, never guess when the digits change.
    readings = [value for value, ref in ((200, 23), (190, 190))
                if hit(im, ref, 47, 501, 55, 17, 5)]
    energy = readings[0] if len(readings) == 1 else None
    if energy is None:
        from contextlib import closing
        from game_packs.sgbh.tasks.daily.daily import Reader
        from game_packs.sgbh.tasks.report.quest import stamina
        with closing(Reader()) as reader:
            energy = stamina(reader, im)
    require(energy is not None,"体力数字未读清，请核对头像页")
    require(energy > 0,"体力已耗尽")
    require(energy >= 10,"体力不足本次消耗 10")
    started=time.monotonic()
    log(f"流寇体力 {energy}/200，消耗 10")
    require(not rules.reason(t,energy,10),"体力或配置条件不满足")
    tap(*control(im, "返回"),2)
    im = open_search(frame, tap, stop, 1.6, log)
    tap(*control(im, "流寇"),.8)
    im=frame()
    require(hit(im,8,96,482,73,22),"未选中流寇")
    if not hit(im,8,257,526,31,20,6):
        for _ in range(20):
            im=frame()
            require(hit(im,8,96,482,73,22),"搜索页面变化")
            if not hit(im,8,54,545,33,33,18): break
            tap(*control(im, "减级"),.25)
        for _ in range(2):
            im = frame()
            require(hit(im,8,386,545,33,33,18),"等级按钮不可用")
            tap(*control(im, "加级"),.35)
    im = frame()
    require(hit(im,8,257,526,31,20,6),"等级未到3")
    tap(*control(im, "搜索"),2)
    im=frame()
    require(hit(im,9,177,87,45,43,8) and hit(im,9,217,284,44,40,8),"非3级流寇或消耗变化")
    tap(*control(im, "攻击"),2)
    im=frame()
    require(panel(im) and win(im),"队列不可用或没有胜券在握")
    require(hit(im,10,194,624,86,24),"没有清空兵力按钮")
    tap(*control(im, "清空兵力"),.7)
    im=frame()
    require(panel(im) and hit(im,12,88,720,26,21,8),"清空兵力失败")
    for i in range(16):
        im=frame()
        point = active_plus(im)
        require(panel(im) and point and point[1] < 450,"步兵加号或面板变化")
        tap(*point,.65)
    for _ in range(2):
        im=frame()
        require(panel(im) and win(im),"未显示胜券在握")
        # Inventory digit widths shift the infantry field. Check the total separately.
        standard = v.load("raid31")[348:370,339:368]
        samples = [(339, standard), (335, standard)]
        try:
            samples.append((334, v.load("raid1601")))
        except FileNotFoundError:
            pass
        infantry = any(ref.shape == standard.shape and
                       cv2.norm(im[348:370,x:x+29], ref) < 7*np.sqrt(standard.size)
                       for x, ref in samples)
        if view.origin == (553,276):
            samples = [(334, v.load("scale31")[348:370,334:363])]
            infantry = any(cv2.matchTemplate(im[346:372,330:372], ref,
                           cv2.TM_CCOEFF_NORMED).max() >= .94 for _,ref in samples)
        if getattr(phone,"mode",None) == "background":
            infantry = any(cv2.matchTemplate(im[346:372,330:372],ref,
                           cv2.TM_CCOEFF_NORMED).max() >= .94 for _,ref in samples)
        require(hit(im,31,91,719,28,21,7) and infantry,"未确认16名步兵")
        require(hit(im,31,195,809,86,22,7),"出征消耗未确认")
        require(time.monotonic()-started<60 and not rules.reason(t,energy,10),"体力核验超时或不足")
    require(date.today() == started_day, "已跨日，停止出征")
    log("3级流寇 · 16步兵 · 胜券在握 · 出征一次")
    dispatch = control(im, "出征")
    rules.reserve(t["name"])
    tap(*dispatch,2)
    im=frame()
    def returned(current):
        if panel(current):
            return False
        if hit(current,4,42,204,36,17,23):
            return True
        return (t.get("continuous") and hit(current,34,384,806,52,31,22)
                and hit(current,"queue",151,204,16,16,15)
                and hit(current,"queue",11,204,22,16,18))
    for _ in range(4):
        if returned(im):
            break
        if stop.wait(1):
            raise InterruptedError
        im = frame()
    require(returned(im),"出征结果不明，请人工核验")
    log("流寇 · 已出征，等待队伍返回")
    with closing(Reader()) as reader:
        im, _ = wait_for_teams(reader, frame, hit, stop, log, image=im, started_day=started_day,
                       timeout=max(0, deadline - time.monotonic()))
    if t.get("continuous"):
        count = rules.count(t["name"])
        limited = count >= t["limit"]
        log(f"队伍已返回，今日已登记 {count}/{t['limit']} 次，"
            + ("已达每日上限" if limited else "继续下一轮核验"))
        if limited:
            stop.set()
        return True
    log("已返回地图，停止本轮以免重复出征")
    stop.set()
    return True

