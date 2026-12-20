"""Daily helper for the calibrated 476 x 846 web game area."""
from pathlib import Path
import logging
import re
import sqlite3
import threading
import time
import unicodedata
from datetime import date

import cv2
import numpy as np
from daily_policy import amount, can_fight, queue_delay, search_levels
from gameplay import current_rules
from home_actions import check_home, home_session
from report_goals import GATHER_ROW, RESOURCES, gather_goal


class Pause(RuntimeError):
    pass


class NewDay(Pause):
    pass


class GatherUnavailable(Pause):
    """A resource or a safe march could not be confirmed."""


class ArenaUnavailable(Pause):
    """No safe free match was found. No battle has been submitted."""


def check(condition, message, error=Pause):
    if not condition:
        raise error(message)


def arena_score(image):
    """Read the player's score change on a verified result, never the opponent's."""
    b, g, r = cv2.split(image[426:446,115:149].astype(np.int16))
    gain = np.count_nonzero((g > 175) & (g-r > 65) & (g-b > 55))
    loss = np.count_nonzero((r > 155) & (r-g > 65) & (r-b > 50))
    if gain >= 16 and loss < 6:
        return "胜利"
    if loss >= 16 and gain < 6:
        return "失败"
    return "胜负未读清"


def arena_result(image, sample):
    """Recognize the arena scoreboard even when HD resampling softens the text."""
    if (not isinstance(image, np.ndarray) or not isinstance(sample, np.ndarray)
            or image.shape != (846, 476, 3) or sample.shape != image.shape):
        return False

    def matches(x, y, w, h, threshold):
        # Compare local contrast and absolute colour. A dimmed result under a
        # modal can still have a near-perfect correlation with the original.
        region = cv2.GaussianBlur(image[y-10:y+h+10, x-8:x+w+8], (5,5), 1.15)
        label = cv2.GaussianBlur(sample[y:y+h, x:x+w], (5,5), 1.15)
        scores = cv2.matchTemplate(region, label, cv2.TM_CCOEFF_NORMED)
        _, score, _, (u, v) = cv2.minMaxLoc(scores)
        return score >= threshold and cv2.absdiff(region[v:v+h,u:u+w], label).mean() < 22

    # The purchase dialog has the same exit text. A loss can lack a reward strip.
    rank = matches(213, 407, 50, 26, .83)
    duel = matches(190, 340, 95, 66, .87)
    return ((rank or duel) and matches(164, 802, 148, 23, .80)
            or rank and duel and matches(192, 476, 86, 30, .80))


def text_pixels(frame, box):
    """Map both edges from template coordinates into this frame's native pixels."""
    x,y,w,h = box
    native = getattr(frame,"native",None)
    if native is None:
        return frame[y:y+h,x:x+w]
    sx = native.shape[1] / frame.shape[1]
    sy = native.shape[0] / frame.shape[0]
    return native[round(y*sy):round((y+h)*sy),round(x*sx):round((x+w)*sx)]


class Reader:
    """Use the local WinRT API, not a PowerShell stdin/stdout worker."""

    def __init__(self):
        self.engine = None

    def close(self):
        self.engine = None

    @staticmethod
    def _create_engine():
        from winrt.windows.globalization import Language
        from winrt.windows.media.ocr import OcrEngine

        # The game's labels are Chinese; an English profile engine is unsafe.
        language = Language("zh-Hans")
        if not OcrEngine.is_language_supported(language):
            raise Pause("Windows 简体中文文字识别不可用，请在 Windows 语言设置中安装中文 OCR 语言包")
        engine = OcrEngine.try_create_from_language(language)
        if engine is None:
            raise Pause("Windows 简体中文文字识别引擎初始化失败，请检查中文 OCR 语言包")
        return engine

    def check_available(self):
        # Exercise recognition too: creating an engine alone is not a health check.
        self.read(np.full((32, 128, 3), 255, np.uint8), (0, 0, 128, 32), 1)

    def recognize(self, region, *, positions=False):
        try:
            from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
            from winrt.windows.storage.streams import Buffer

            if self.engine is None:
                self.engine = self._create_engine()
        except ImportError as exc:
            raise Pause("Windows 文字识别依赖缺失或无法加载，请关闭助手后运行 pnpm run setup") from exc
        pixels = cv2.cvtColor(region, cv2.COLOR_GRAY2BGRA if region.ndim == 2 else cv2.COLOR_BGR2BGRA)
        buffer = Buffer(pixels.nbytes)
        buffer.length = pixels.nbytes
        memoryview(buffer).cast("B")[:] = pixels.tobytes()
        height, width = pixels.shape[:2]
        bitmap = SoftwareBitmap.create_copy_from_buffer(buffer, BitmapPixelFormat.BGRA8, width, height)
        try:
            result = self.engine.recognize_async(bitmap).get()
            if positions:
                sx,sy = positions
                lines = []
                for line in result.lines:
                    words = list(line.words)
                    if not words:
                        continue
                    boxes = [word.bounding_rect for word in words]
                    x = min(b.x for b in boxes)
                    y = min(b.y for b in boxes)
                    right = max(b.x+b.width for b in boxes)
                    bottom = max(b.y+b.height for b in boxes)
                    text = unicodedata.normalize("NFKC", "".join(w.text for w in words)).replace(" ", "")
                    lines.append((text, round((x+right)/(2*sx)), round((y+bottom)/(2*sy))))
                return lines
            return "".join(word.text for line in result.lines for word in line.words)
        finally:
            bitmap.close()

    def labels(self, frame):
        pixels = getattr(frame,"native",None)
        if pixels is None:
            pixels = cv2.resize(frame,None,fx=2,fy=2)
        return self._recognize(pixels, frame.shape, positions=(pixels.shape[1]/frame.shape[1],
                                                               pixels.shape[0]/frame.shape[0]))

    def _recognize(self, region, box, **options):
        """Retry OCR on the same pixels only. Never repeat an input action."""
        for attempt in range(3):
            try:
                return self.recognize(region, **options)
            except OSError as exc:
                logging.getLogger("ice").exception("Windows OCR 识别失败，第 %d/3 次，区域 %s", attempt + 1, box)
                self.close()
                if attempt == 2:
                    raise Pause(f"Windows 文字识别连续失败 3 次，任务已停止：{exc}；详情见 logs/errors.log") from exc
                time.sleep(.3)

    def read(self, frame, box=(0, 0, 476, 846), scale=3, threshold=None):
        x, y, w, h = box
        if (frame is None or frame.ndim not in (2, 3) or scale <= 0 or
                min(x, y) < 0 or min(w, h) <= 0 or
                x + w > frame.shape[1] or y + h > frame.shape[0]):
            raise Pause("文字识别区域无效或超出截图范围，请核对游戏窗口尺寸")
        # Scale only the requested patch, directly from the native capture.
        pixels = text_pixels(frame,box)
        size = (round(w*scale),round(h*scale))
        region = cv2.resize(pixels,size,interpolation=cv2.INTER_CUBIC)
        if threshold is not None:
            gray = region if region.ndim == 2 else cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)
            region = cv2.threshold(gray, threshold, 255, cv2.THRESH_BINARY)[1]
            if threshold > 140:
                region = 255 - region
        value = self._recognize(region, box)
        if not value and threshold is None and getattr(frame,"native",None) is not None:
            # Keep the retry on this exact frame. Isolate thin strokes when colour OCR is blank.
            gray = region if region.ndim == 2 else cv2.cvtColor(region,cv2.COLOR_BGR2GRAY)
            _,binary = cv2.threshold(gray,0,255,cv2.THRESH_BINARY | cv2.THRESH_OTSU)
            value = self._recognize(binary if binary.mean() >= 127 else 255-binary, box)
        return unicodedata.normalize("NFKC", value).replace(" ", "")

    def money(self, frame, box, threshold=175, *, exact=False):
        readings = []
        for level in (None, threshold, None):
            raw = self.read(frame, box, 4 if len(readings) == 2 else 5, level)
            # Rounded 万 labels are useful for comparing power, never a verified balance.
            value = None if exact and not raw.isdecimal() else amount(raw.strip("《》¥￥"))
            readings.append(value)
        return next((v for v in readings if v and readings.count(v) >= 2), None)


class Daily:
    handoff = False

    def __init__(self, browser, reader, directory=Path("profiles/daily"), *, stop=None, log=print):
        self.stop = stop
        self.log = log
        self.browser, self.reader = browser, reader
        self.refs = {int(p.stem): cv2.imdecode(np.fromfile(p, np.uint8), 1)
                     for p in directory.glob("*.png") if p.stem.isdecimal()}
        self.day = date.today().isoformat()
        self.queue_deadline = time.monotonic() + current_rules().report_hours * 3600
        self.promotions = None
        self.db = sqlite3.connect(directory / "history.db", isolation_level=None)
        self.db.execute("CREATE TABLE IF NOT EXISTS actions(day TEXT,kind TEXT,qty INTEGER,state TEXT)")
        self.db.execute("""CREATE TABLE IF NOT EXISTS arena_goals(
            battle INTEGER PRIMARY KEY, day TEXT, source TEXT, title TEXT, total INTEGER, done INTEGER,
            remaining INTEGER, portrait BLOB)""")
        self.arena_retry = False
        self.last = None

    def report(self, *parts):
        self.log(" ".join(map(str, parts)))

    def count(self, kind):
        return self.db.execute("SELECT coalesce(sum(qty),0) FROM actions WHERE day=? AND kind=?",
                               (self.day, kind)).fetchone()[0]

    def record(self, kind, qty=1, state="pending"):
        return self.db.execute("INSERT INTO actions VALUES(?,?,?,?)",
                               (self.day,kind,qty,state)).lastrowid

    def confirm(self, entry):
        self.db.execute("UPDATE actions SET state='confirmed' WHERE rowid=?", (entry,))

    def has_pending(self, kind):
        return self.db.execute(
            "SELECT 1 FROM actions WHERE day=? AND kind=? AND state='pending' LIMIT 1",
            (self.day, kind),
        ).fetchone() is not None

    def hit(self, n, x, y, w, h, tol=12, im=None):
        frame = self.last if im is None else im
        ref = self.refs[n][y:y+h, x:x+w]
        # HD and native canvases round HUD positions differently by up to two pixels.
        area = frame[max(0,y-2):y+h+2, max(0,x-2):x+w+2]
        if ref.shape[:2] != (h,w) or area.shape[0] < h or area.shape[1] < w:
            return False
        error = cv2.matchTemplate(area, ref, cv2.TM_SQDIFF).min()
        return bool(error < tol**2 * ref.size)

    def set_execution(self, execute):
        from promotions import PromotionGuard
        self.promotions = (PromotionGuard() if execute and current_rules().dismiss_promotions
                           and getattr(self.browser,"mode",None) == "background" else None)

    def frame(self, delay=0):
        image = self._capture(delay)
        if getattr(self,"promotions",None):
            self.last = self.promotions.clear(image, self.reader, self._capture, self._click,
                                              self.stop or threading.Event(), self.log)
        return self.last

    def _capture(self, delay=0):
        if self.stop is None:
            time.sleep(delay)
        elif self.stop.wait(delay):
            raise InterruptedError
        if self.day != date.today().isoformat():
            raise NewDay("已跨天，需要重新核对每日任务")
        if getattr(self.browser,"mode",None) == "background":
            from browser_connection import PageLoading
            for attempt in range(3):
                self.ensure_active()
                try:
                    self.last = self.browser.screen(game_only=True)
                    break
                except PageLoading as error:
                    if attempt == 2:
                        raise
                    self.report("重新读取画面",error)
                    if self.stop is None:
                        time.sleep(.5)
                    elif self.stop.wait(.5):
                        raise InterruptedError
            check(self.last.shape[:2] == (846,476), "游戏画面尺寸变化")
        else:
            screen = self.browser.screen()
            check(screen.shape[:2] == (1032,1920), "网页截图尺寸变化")
            self.last = screen[182:1028,484:960].copy()
        check(not self.hit(42,141,389,190,40), "账号在其他地方登录，停止")
        return self.last

    def ensure_active(self):
        if self.stop is not None and self.stop.is_set():
            raise InterruptedError

    def _click(self, x, y):
        check(0 <= x < 476 and 0 <= y < 846, "坐标异常")
        self.ensure_active()
        self.browser.click(484+x,182+y)

    def tap(self, x, y, delay=1.6):
        self._click(x,y)
        return self.frame(delay)

    def guarded(self, n, box, point, delay=1.6, tol=12, *, error=Pause):
        for _ in range(2):
            self.frame(.2)
            check(self.hit(n,*box,tol), f"页面变化，未点击 {point}", error)
        return self.tap(*point,delay)

    def home(self):
        from quest import town_button
        return self.in_city() or self.hit(21,387,805,52,31,23) or town_button(self.last)

    def in_city(self):
        # The exit caption is anti-aliased on native canvases. Also verify the tower.
        from quest import exit_city
        return self.hit(15,387,805,52,31,23) or exit_city(self.last) is not None

    def menu(self):
        return (self.hit(2,123,33,224,52,19) or
                (102 in self.refs and self.hit(102,123,33,224,52,19)))

    def open_menu(self):
        if self.menu():
            return
        check(self.home(), "请从主城或城外地图开始")
        if getattr(self.browser, "mode", None) == "background":
            from map_controls import daily_point
            from quest import return_to_town
            if not self.in_city() and not daily_point(self.last):
                return_to_town(self.last, self.frame, self.tap, self.stop or threading.Event(), self.log)
            point = daily_point(self.last)
            check(point and daily_point(self.frame(.3)) == point and self.home(),
                  "未确认每日必做入口，停止点击")
            self.tap(*point)
        else:
            self.guarded(15,(13,441,34,28),(31,455),tol=32)
        for _ in range(8):
            if self.menu():
                return
            self.frame(1)
        raise Pause("未进入每日必做或今日良策")

    def scan(self):
        self.open_menu()
        result = {}
        for _ in range(5):
            check(self.menu(), "每日必做列表已变化")
            for n, name, top in [(2,"三国派对",183),(2,"每日任务",391),(2,"演武场",598)]:
                ref = self.refs[n][top:top+34,20:118]
                _,score,_,(_,y) = cv2.minMaxLoc(cv2.matchTemplate(
                    self.last[154:733,20:118], ref, cv2.TM_CCOEFF_NORMED))
                if score > .92:
                    y += 154
                    badge = self.last[y+47:y+122,356:448]
                    result[name] = (y, int(np.count_nonzero(
                        (badge[:,:,1].astype(int)-badge[:,:,2] > 60) &
                        (badge[:,:,1] > 115))) > 1200)
            old = self.last.copy()
            self.ensure_active()
            self.browser.request("scrollDaily")
            self.frame(1)
            if cv2.absdiff(old[170:720], self.last[170:720]).mean() < 2:
                break
        self.report("每日必做",result)
        return result

    def arena_list(self):
        return (self.hit(7,193,102,89,21) or
                self.reader.read(self.last,(193,95,93,31),4) == "切磋列表")

    def visible_daily_rows(self, image):
        # Scrolling can stop between rows. Anchor each title to its blue 前往 button.
        button = self.refs[18][313:348,352:450]
        top = 305
        scores = cv2.matchTemplate(image[top:711,340:461], button, cv2.TM_CCOEFF_NORMED).max(axis=1)
        peaks = cv2.dilate(scores, np.ones((35,1), np.uint8)).ravel()
        for y in np.flatnonzero((scores >= .90) & (scores == peaks)):
            box = (20,top+int(y)-52,435,34)
            text = self.reader.read(image, box)
            if text.startswith("采集") and not GATHER_ROW.fullmatch(text):
                text = self.reader.read(image, box, 5)
            yield text

    def daily_rows(self):
        from quest import task_list_view, task_page
        stop = self.stop or threading.Event()
        rows = []
        previous = None
        stationary = 0
        for page in range(16):
            image = task_page(self.reader, self.frame, self.tap, stop, "日常任务")
            view = task_list_view(image)
            if previous is not None and cv2.absdiff(view, previous).mean() < 2:
                stationary += 1
                if stationary == 2:
                    break
            else:
                stationary = 0
                rows.extend(self.visible_daily_rows(image))
            if getattr(self.browser, "mode", None) != "background":
                break
            previous = view
            self.ensure_active()
            check(page < 15, "日常任务已扫描16屏，仍未确认到底，暂停派遣")
            self.report(f"日常任务 · 已检查第{page+1}屏，继续下滑")
            self.browser.request("scrollQuest")
            if stop.wait(3.5):
                raise InterruptedError
        return list(dict.fromkeys(rows))

    def balance(self):
        check(self.home(), "请回到地图核对元宝")
        check(self.hit(13,124,45,17,16,22), "元宝图标不匹配")
        return self.reader.money(self.last,(141,39,59,25), exact=True)

    def check_free_arena(self):
        check(not self.hit(11,282,143,14,20,6), "免费次数已用完，不自动购买", ArenaUnavailable)
        # The left edge of the counter can be read as a leading 《 on HD.
        counts = [self.reader.read(self.last, (143,138,158,31), s).removeprefix("《") for s in (3,4)]
        check(counts[0] == counts[1] and re.fullmatch(r"今日剩余切磋次数:[1-5]", counts[0]),
              "未确认剩余免费次数，不自动购买", ArenaUnavailable)
        return int(counts[0][-1])

    def arena_lead(self, target):
        policy = current_rules()
        self.arena_retry = False
        if target:
            source, goal = target
            previous = self.db.execute("""
                SELECT g.done FROM arena_goals g JOIN actions a ON a.rowid=g.battle AND a.day=g.day
                WHERE g.day=? AND g.source=? AND g.title=? AND g.total=?
                  AND a.kind='切磋' AND a.state='confirmed' ORDER BY g.battle DESC LIMIT 1
            """, (self.day, source, goal.title, goal.total)).fetchone()
            if previous:
                check(goal.done >= previous[0], "任务进度倒退，跳过本轮切磋", ArenaUnavailable)
                if goal.done == previous[0]:
                    self.arena_retry = True
                    lead = max(policy.arena_min_lead, policy.arena_retry_min_lead)
                    self.report(f"演武场 · {goal.title} 进度未增加，改选至少领先 {lead} 的对手")
                    return lead
        return policy.arena_min_lead

    def pending_battle(self):
        row = self.db.execute(
            "SELECT rowid FROM actions WHERE day=? AND kind='切磋' AND state='pending' LIMIT 1",
            (self.day,)).fetchone()
        return row[0] if row else None

    def confirm_battle(self, battle):
        self.confirm(battle)
        self.db.execute("UPDATE arena_goals SET portrait=NULL WHERE battle=?", (battle,))

    def arena_frame(self, delay):
        """Retry only the capture on transient timeouts, never the battle input."""
        if getattr(self.browser, "mode", None) != "background":
            return self.frame(delay)
        from browser_connection import PageLoading
        for attempt in range(3):
            try:
                return self.frame(delay)
            except PageLoading:
                if attempt == 2:
                    raise
                self.report("演武场 · 截图暂不可用，等候新画面，不重复点击")
                delay = 2

    def exit_arena_result(self, battle):
        check(arena_result(self.last, self.refs[10]), "未看到演武场结算，不点击")
        if battle:
            self.confirm_battle(battle)
        self.report(f"演武场 · 已确认本场结算（{arena_score(self.last)}），点击空白处退出")
        for attempt in range(1 + current_rules().arena_exit_retries):
            if attempt:
                self.report("演武场 · 结算页仍在，重试退出一次")
            self._click(236, 734)
            for delay in (1.6, .8):
                if not arena_result(self.arena_frame(delay), self.refs[10]):
                    return
        raise Pause("演武场结算页未关闭，本场已确认，不重复开战")

    def arena_formation(self):
        # The title may be absent and both powers may be placeholders. Only
        # use this layout within the arena flow, never to resume an unknown duel.
        return (self.hit(8,123,793,113,30,20) and self.hit(8,277,790,117,33,15))

    def arena_page(self):
        if self.hit(7,426,100,26,24,18) and self.arena_list():
            return "列表"
        if (self.hit(6,205,14,62,24,22) and self.hit(6,322,792,67,25,22)
                and self.hit(6,25,795,53,30,18)):
            return "演武场"

    def arena_history_row(self, remaining, portrait):
        """Only the newest attack may corroborate a missed settlement. Ignore defenses."""
        im = self.last
        title = self.reader.read(im, (184,100,107,35), 4)
        cross = self.refs[7][103:121,430:449]
        score = cv2.matchTemplate(im[99:140,419:461], cross, cv2.TM_CCOEFF_NORMED).max()
        check(title == "切磋记录" and score >= .78, "未核实切磋记录和关闭按钮，停止点击")
        count = self.reader.read(im, (142,143,159,33), 4)
        if not re.search(rf"切磋次数[:,;]?{remaining-1}$", count):
            return
        # Orange crossed-swords tile for attacks, gray shield for defenses.
        b, g, r = cv2.split(im[188:233,19:99])
        if np.count_nonzero((r > 215) & (g > 90) & (g < 190) & (b < 80)) < 1100:
            return
        if portrait.std() < 8 or cv2.matchTemplate(
                im[192:262,108:177], portrait, cv2.TM_CCOEFF_NORMED).max() < .84:
            return
        b, g, r = cv2.split(im[229:252,305:338].astype(np.int16))
        gain = np.count_nonzero(g-r > 25)
        loss = np.count_nonzero((r-g > 55) & (g < 120))
        if gain >= 20 and loss < 12:
            return "胜利"
        if loss >= 20 and gain < 12:
            return "失败"

    def verify_arena_history(self, battle, page, remaining, portrait):
        self.report("演武场 · 未截到结算，核对右上角切磋记录")
        if page == "列表":
            self._click(439,112)
            self.arena_frame(1.5)
        for delay in (0, .4):
            self.arena_frame(delay)
            check(self.arena_page() == "演武场" and self.hit(6,428,73,21,19,32),
                  "未确认演武场切磋记录入口，不点击")
        self._click(439,82)
        self.arena_frame(1.5)
        first = self.arena_history_row(remaining, portrait)
        self.arena_frame(.5)
        second = self.arena_history_row(remaining, portrait)
        if first and first == second:
            self.confirm_battle(battle)
            self.report(f"演武场 · 切磋记录核实本场{first}")
        else:
            self.report("演武场 · 记录无法对应本场，保留待核实状态，不重复开战")
        self._click(439,119)
        self.arena_frame(1.5)
        return bool(first and first == second)

    def fight(self, target=None):
        policy = current_rules()
        min_lead = self.arena_lead(target) if target else policy.arena_min_lead
        refresh_limit = policy.arena_free_refresh_limit
        check(not self.pending_battle(), "今日有切磋结果待核实，不重复开战", ArenaUnavailable)
        check(self.arena_list(), "不在切磋列表")
        remaining = self.check_free_arena()
        own_box = (184,645,63,27)
        row = None
        for _ in range(refresh_limit + 1):
            check(self.arena_list(), "列表已变化")
            own = self.reader.money(self.last,own_box,115)
            check(own, "未能核实自己的战力", ArenaUnavailable)
            # Exclude the crossed-swords icon. Its edge can mask the first digit on HD.
            x,y,w,h = (127,220,70,23) if getattr(self.last, "native", None) is not None else (125,216,74,31)
            powers = [self.reader.money(self.last,(x,y+i*85,w,h),115) for i in range(5)]
            self.report("对手列表",powers,"我方",own)
            candidates = [(power, i) for i,power in enumerate(powers) if can_fight(own,power,min_lead)]
            if candidates:
                row = min(candidates)[1]
                break
            check(all(powers), "对手战力未读全，不刷新", ArenaUnavailable)
            label = self.reader.read(self.last,(154,689,174,45),5)
            match = re.fullmatch(r"免费刷新\(?(\d+)/(\d+)\)?",label)
            check(match and int(match[1]) < int(match[2]) and self.count("refresh") < refresh_limit,
                  "免费刷新不可用", ArenaUnavailable)
            self.record("refresh", state="used")
            self.guarded(7,(168,698,94,24),(231,712))
        check(row is not None,"无符合条件的对手", ArenaUnavailable)
        # Verify the chosen row while the real powers are still visible.
        rival_box = (x, y+row*85, w, h)
        first_list = self.last
        self.frame(.3)
        check(self.arena_list(), "切磋列表已变化", ArenaUnavailable)
        check(self.check_free_arena() == remaining, "免费次数变化，跳过本轮切磋", ArenaUnavailable)
        check(self.reader.money(self.last,own_box,115) == own
              and self.reader.money(self.last,rival_box,115) == powers[row],
              "列表战力变化，跳过本轮切磋", ArenaUnavailable)
        y = 213+row*85
        if not self.hit(7,358,y-14,69,27,24):
            # Canvas scaling can shift the blue button relative to the power text.
            for image in (first_list,self.last):
                button = image[y-23:y+23,348:438]
                blue = cv2.inRange(button,(160,100,0),(255,222,120))
                check(cv2.countNonZero(blue) > 1150 and
                      self.reader.read(image,(349,y-22,88,44),4) == "切磋",
                      "未确认切磋按钮", ArenaUnavailable)
        self.report(f"演武场 · 第 {row+1} 位，列表战力领先 {own-powers[row]}，进入配阵")
        selected = self.last
        self.tap(392,y,2)
        stable = False
        for _ in range(12):
            ready = self.arena_formation()
            if ready and stable:
                break
            stable = ready
            self.frame(.3)
        else:
            raise ArenaUnavailable("未确认配阵和开始战斗按钮，未开战")
        self.ensure_active()
        self.report("演武场 · 已确认配阵，按列表战力开始战斗")
        battle = self.record("切磋")
        if target:
            source, goal = target
            # Keep only the icon crop while pending, so an interrupted run can
            # verify the latest attack without retaining the whole list.
            self.db.execute("INSERT INTO arena_goals VALUES(?,?,?,?,?,?,?,?)",
                            (battle, self.day, source, goal.title, goal.total, goal.done, remaining,
                             selected[192+85*row:238+85*row,43:89].tobytes()))
        self._click(334,806)
        previous = None
        for attempt in range(46):
            if arena_result(self.arena_frame(3 if attempt == 0 else 2), self.refs[10]):
                self.exit_arena_result(battle)
                return True
            page = self.arena_page()
            if page and page == previous:
                return self.verify_arena_history(battle, page, remaining,
                                                 selected[192+85*row:238+85*row,43:89])
            previous = page
        raise Pause("战斗结果未确认")

    def report_arena(self, *, resume_result=False, target=None) -> bool:
        """After a verified report 前往, try one free battle and return to the map."""
        def page():
            if arena_result(self.last, self.refs[10]):
                return "结算"
            if current := self.arena_page():
                return current
            if self.hit(8,35,793,58,24,18) and self.hit(8,123,793,113,30,20):
                return "配阵"
            if (self.hit(18,435,78,25,25,18)
                    and self.reader.read(self.last,(172,67,136,46)) in ("主线任务","日常任务")):
                return "奏报"
            if self.home():
                return "地图"

        def stable(allowed):
            previous = None
            for _ in range(12):
                self.arena_frame(.4)
                current = page()
                if current in allowed and current == previous:
                    return current
                previous = current
            raise Pause("演武场 · 未确认" + "或".join(allowed) + "，停止点击")

        start = stable(("结算",) if resume_result else ("结算","列表","演武场","地图","奏报"))
        fought = False
        if start == "结算":
            self.exit_arena_result(self.pending_battle())
            fought = target is None
        elif start in ("地图","奏报"):
            self.report("演武场 · 前往后仍在" + start + "，跳过本轮")
        elif battle := self.pending_battle():
            evidence = self.db.execute(
                "SELECT remaining,portrait FROM arena_goals WHERE day=? AND battle=?",
                (self.day,battle)).fetchone()
            if evidence and isinstance(evidence[1], bytes) and len(evidence[1]) == 46*46*3:
                portrait = np.frombuffer(evidence[1], np.uint8).reshape(46,46,3)
                self.verify_arena_history(battle, start, evidence[0], portrait)
            else:
                self.report("演武场 · 今日有切磋结果待核实，跳过，不重复开战")
        else:
            if start == "演武场":
                self.tap(350,805,2)
                stable(("列表",))
            try:
                fought = self.fight(target)
            except ArenaUnavailable as error:
                self.report("演武场 ·", error)

        # A return can skip one or more panels. Do not click the same control twice.
        back = {"配阵":(64,806), "列表":(439,112), "演武场":(50,811), "奏报":(448,90)}
        route = (*back, "地图")
        while True:
            current = stable(route)
            if current == "地图":
                return fought
            self._click(*back[current])
            self.arena_frame(1.5)
            route = route[route.index(current)+1:]

    def queues(self):
        from quest import queue_count
        text = queue_count(self.reader, self.last)
        check(text, "队列数量未识别")
        used, total = map(int, text.split("/"))
        timers = []
        for i in range(used):
            value = self.reader.read(self.last,(55,247+43*i,72,20))
            if re.fullmatch(r"\d\d:[0-5]\d:[0-5]\d",value):
                h,m,s = map(int,value.split(":"))
                timers.append(3600*h+60*m+s)
        delay = queue_delay(used,total,timers,True)
        self.report("队列",text,"预计剩余秒数",timers)
        return used, delay

    def level(self):
        from quest import search_level, search_panel
        check(search_panel(self.last), "搜索面板已关闭", GatherUnavailable)
        try:
            level = search_level(self.reader, self.last)
        except Pause:
            raise
        except RuntimeError as exc:
            raise GatherUnavailable(str(exc)) from exc
        check(level > 0, "未确认资源等级", GatherUnavailable)
        return level

    def search_resource(self, level, name=None):
        from quest import control
        for _ in range(2):
            self.frame(.2)
            check(self.level() == level, "搜索等级变化", GatherUnavailable)
            check(self.selected_resource(name) if name else self.resource_panel(),
                  "未确认资源搜索栏目", GatherUnavailable)
            check(not self.gather_button(), "搜索前已有目标弹窗", GatherUnavailable)
        self.tap(*control(self.last, "搜索"), 4)

    def resource_panel(self):
        from quest import match_icon
        # Match both lines. Bandits and resources share the same search button.
        return match_icon(self.last[468:517,88:386], self.refs[61][474:511,93:381], .80, (1,)) is not None

    def gather_button(self):
        return self.hit(32,166,277,141,48,23)

    def resource_name_matches(self, im, name, *, formation=False):
        from quest import match_icon
        box = (182,74,111,42) if formation else (170,130,94,35)
        for scale in (4,5,3):
            text = self.reader.read(im,box,scale)
            if text in RESOURCES.values():
                return text == name
        # Downsampling can turn 农舍 into 衣舍. Compare the actual two glyphs.
        if name == "农舍":
            if formation:
                return bool(match_icon(im[74:119,197:278], self.refs[33][81:111,210:266],.90,(1,)))
            return bool(match_icon(im[127:165,168:237], self.refs[32][136:161,177:225],.90,(1,)))
        return False

    def open_resource(self, name):
        from quest import match_icon
        for _ in range(2):
            im = self.frame(.3)
            check(self.gather_button() and self.resource_name_matches(im,name),
                  "采集按钮或资源名称不符", GatherUnavailable)
            # Require the actual 无 glyph beside 采集者, not just a pale label area.
            check(match_icon(im[242:269,358:384],self.refs[32][246:265,362:380],.92,(1,)),
                  "未确认资源点无人采集", GatherUnavailable)
        self.tap(236,297,3)

    def dispatch_gathering(self, name):
        for _ in range(2):
            im = self.frame(.2)
            check(self.resource_name_matches(im,name,formation=True), "出征目标不明", GatherUnavailable)
            capacity = self.reader.read(im,(5,708,240,37),4)
            numbers = re.fullmatch(r"军队容量[:.,]?(\d+)/(\d+)", capacity)
            if not numbers and capacity.startswith("军队容量"):
                numbers = re.fullmatch(r"[:·]?(\d+)/(\d+)", self.reader.read(im,(85,710,122,38),4))
            check(numbers and 0 < int(numbers[1]) <= int(numbers[2]), "兵力不足或不明确", GatherUnavailable)
            check(self.hit(33,180,806,118,34,21) and self.reader.read(im,(180,806,118,34),4) == "出征",
                  "未确认无额外消耗的采集出征按钮", GatherUnavailable)
        check(not self.count(name), "已有派遣记录")
        entry = self.record(name)
        self.tap(237,814,5)
        return entry

    def resource_tab(self, name):
        """Resolve a label in the moving carousel, never the one-click gathering tile."""
        area = self.last[753:798]
        if name == "铁矿":
            # Iron is immediately to the right of coal. Verify its own text as well.
            coal = self.resource_tab("煤矿")
            if coal is not None and coal + 123 <= 476:
                x = coal + 100
                for scale, threshold in ((3,None),(5,130),(4,180),(5,None)):
                    if self.reader.read(self.last,(x-22,762,44,29),scale,threshold) == name:
                        return x
            return None
        x = {"农舍":194, "伐木场":294, "煤矿":394}[name]
        refs = [self.refs[61][764:787,x-20:x+20]]
        if name == "煤矿":
            refs.append(self.refs[24][764:787,433:473])
        for ref in refs:
            _,score,_,(pos,_) = cv2.minMaxLoc(cv2.matchTemplate(area,ref,cv2.TM_CCOEFF_NORMED))
            if score >= .84:
                return pos+20

    def selected_resource(self, name):
        x = self.resource_tab(name)
        if x is None or not self.resource_panel():
            return False
        # The cream pointer under the search sheet tracks the selected tab.
        pointer = self.last[674:679,x-5:x+6]
        return cv2.countNonZero(cv2.inRange(pointer,(158,190,203),(225,249,255))) >= 12

    def select_resource(self, name):
        check(name in RESOURCES.values(), "未知采集资源", GatherUnavailable)
        for attempt in range(4):
            self.level()
            x = self.resource_tab(name)
            if x is not None:
                self.tap(x,744,2)
                break
            if attempt == 3:
                raise GatherUnavailable("未确认资源栏目 " + name)
            if name == "煤矿" and (farm := self.resource_tab("农舍")) and farm > 280:
                self.tap(farm,744,2)
                continue
            if getattr(self.browser,"mode",None) != "background":
                raise GatherUnavailable("未确认资源栏目 " + name)
            direction = "left" if name in ("煤矿","铁矿") else "right"
            self.ensure_active()
            self.report("采集 · 滑动底部分类栏查找",name)
            self.browser.request("scrollSearch",direction=direction)
            self.frame(1)
        current = self.level()
        check(self.selected_resource(name), "未确认已选中"+name, GatherUnavailable)
        for _ in range(16):
            if self.hit(62,390,547,27,28,18):
                return current
            self.guarded(61,(390,547,27,28),(404,561),tol=18,error=GatherUnavailable)
            check(self.level() == current+1,"资源等级没有递增", GatherUnavailable)
            current += 1
        raise GatherUnavailable("未确认等级上限")

    def gather_slot(self):
        from quest import ReportRetry, enter_world, town_button, town_queue_check, verified_teams
        stop = self.stop or threading.Event()

        def on_wait(image):
            self.last = check_home(image, self.frame, self.tap, stop, self.log)
            return self.last is not image

        recover = town_queue_check(self.browser, self.reader, self.frame, self.tap, stop, self.log,
                                   on_wait=on_wait)
        while time.monotonic() < self.queue_deadline:
            try:
                image = check_home(self.frame(), self.frame, self.tap, stop, self.log)
                world = enter_world(image, self.frame, town_button, self.tap, stop, self.log)
                _, waited, used = verified_teams(
                    self.reader, self.frame, lambda im,*args: town_button(im), stop, self.log,
                    image=world, free_slot=True, recover=recover, label="采集",
                    defer_busy=self.handoff, on_wait=on_wait,
                    timeout=max(0, self.queue_deadline - time.monotonic()))
                # The returning march may already have supplied the requested resource.
                return None if waited else used
            except (ReportRetry, NewDay) as error:
                self.report("采集 ·", error)
                if self.handoff:
                    raise GatherUnavailable(str(error)) from error
                if self.day != date.today().isoformat():
                    # This handler is only active before opening a resource or dispatching.
                    self.day = date.today().isoformat()
                    self.frame()
                    return None
                if stop.wait(30):
                    raise InterruptedError
        raise Pause("已到采集队列等待时限")

    def gather(self, name):
        check(self.home(),"请先回地图")
        if getattr(self.browser, "mode", None) == "background":
            from quest import open_search
            used = self.gather_slot()
            if used is None:
                return False
            open_search(self.frame, self.tap, self.stop or threading.Event(), 3, self.log)
        else:
            if self.in_city():
                self.frame(.2)
                check(self.in_city(),"城内地图已变化，停止出城")
                self.tap(410,805,5)
            used, delay = self.queues()
            while delay != 0:
                check(time.monotonic() < self.queue_deadline, "已到采集队列等待时限")
                self.frame(30 if delay is None else min(60,delay+2))
                used, delay = self.queues()
            self.guarded(60,(14,377,31,26),(40,405),3,40)
        try:
            return self.gather_from_search(name, used)
        except GatherUnavailable:
            if self.handoff:
                self.leave_resource(None)
            raise

    def leave_resource(self, recover_map):
        from quest import ReportRetry, dismiss_search, search_panel
        image = self.frame()
        if search_panel(image):
            try:
                dismiss_search(image,self.tap)
            except ReportRetry as exc:
                self.report("采集 ·",exc)
        if not self.home() or search_panel(self.last):
            if not recover_map:
                raise Pause("采集后未确认地图")
            recover_map(wait_queue=False)
            self.frame()

    def report_gather(self, name, recover_map):
        """Follow 前往. True means sent, False means skipped, None defers further gathering."""
        from quest import open_search, queue_count, search_panel, town_queue_check
        self.set_execution(True)
        for _ in range(6):
            if search_panel(self.frame(.5)):
                break
        else:
            self.report("采集 · 前往后未确认搜索面板，跳过",name)
            self.leave_resource(recover_map)
            return False

        # Read the exposed march header twice. If it is obscured, use the drawer.
        previous = None
        for _ in range(4):
            im = self.frame(.4)
            count = queue_count(self.reader, im) if search_panel(im) else ""
            if count and count == previous:
                break
            previous = count
        else:
            self.report("采集 · 行军数未读清，返回地图查伸缩栏")
            self.leave_resource(recover_map)
            recover = town_queue_check(self.browser,self.reader,self.frame,self.tap,self.stop,self.log)
            self.last, count = recover(self.last)
            if not count:
                return None

        used, total = map(int,count.split("/"))
        if used >= total:
            self.report("采集 · 行军队列已满",count,"返回奏报等待空位")
            self.leave_resource(recover_map)
            return None
        self.report("采集 · 已核实队列",count)
        if not search_panel(self.last):
            self.last = open_search(self.frame,self.tap,self.stop,3,self.log)
        try:
            result = self.gather_from_search(name,used,report=True)
        except GatherUnavailable as exc:
            self.report("采集 ·",name,exc,"本轮跳过")
            result = False
        if not result:
            self.leave_resource(recover_map)
        return result

    def gather_from_search(self, name, used, *, report=False):
        maximum = self.select_resource(name)
        for level in search_levels(maximum):
            if level < maximum:
                self.guarded(61,(57,550,25,22),(70,562),tol=18,error=GatherUnavailable)
            self.report(f"采集 · 搜索{level}级{name}")
            self.search_resource(level, name)
            if self.gather_button():
                break
            check(self.level()==level and self.selected_resource(name), "结果不明，停止降级", GatherUnavailable)
        else:
            raise GatherUnavailable("未找到可采集资源")
        self.open_resource(name)
        entry = self.dispatch_gathering(name)
        if report:
            from quest import queue_count
            for _ in range(4):
                count = queue_count(self.reader,self.last) if self.home() else ""
                if count and int(count.split("/")[0]) == used+1:
                    break
                self.frame(1)
            else:
                self.report("采集 ·",name,"出征结果待核实，保留记录，不重复派遣")
                return None
        else:
            check(self.queues()[0] == used+1,"派遣结果待确认，请勿重复")
        self.confirm(entry)
        self.report(name,"已派出，请待返回后核实进度")
        return True


DAILY_CHOICES = {"农舍": "采集食物", "煤矿": "采煤", "伐木场": "采集木材", "铁矿": "采铁", "演武场": "演武场（免费）"}


@home_session()
def run(d, preview, selected=None):
    from home_actions import daily_entry, gift_result
    policy = current_rules()
    # An unselected daily run opens at most one new gathering march.
    gather_limit = min(policy.gather_limit, 1) if selected is None else policy.gather_limit
    selected = frozenset(DAILY_CHOICES if selected is None else selected)
    check(selected and selected <= DAILY_CHOICES.keys(), "请选择有效的每日任务")
    from web_ready import wait_ready
    from quest import control, welcome

    arena_only = selected == {"演武场"}

    def ready(image):
        return d.home() or d.menu() or (arena_only and (d.arena_list() or arena_result(image, d.refs.get(10)))) or welcome(image) or gift_result(image) or (
            d.hit(14,154,142,169,55) and d.hit(14,203,641,66,30))

    d.reader.check_available()
    d.set_execution(not preview)
    d.report("Windows 本机简体中文文字识别自检通过")
    wait_ready(d.browser, d.frame, ready, d.stop or threading.Event(), d.log)
    # On cold starts the map is drawn just before the offline-reward overlay.
    if getattr(d.browser, "mode", None) == "background" and d.home():
        check(ready(d.frame(1.5)), "地图尚未稳定，未打开每日必做")
    if arena_only and arena_result(d.last, d.refs.get(10)):
        if preview:
            d.report("演武场 · 当前为结算页，预览不点击")
        else:
            d.report_arena(resume_result=True)
        return
    if arena_only and not d.home() and not d.menu() and d.arena_list():
        d.report("演武场 · 从切磋列表核对免费次数和战力")
        if not preview:
            d.fight()
        return
    if preview:
        d.report("每日任务 · 只读预览", "、".join(DAILY_CHOICES[k] for k in DAILY_CHOICES if k in selected),
                 "仅核对当前画面，不打开菜单或领奖")
        return
    if not d.home() and not d.menu() and not gift_result(d.last):
        if welcome(d.last):
            check(welcome(d.frame(.3)), "离线收益页面已变化")
            d.tap(*control(d.last, "欢迎"), 3)
        else:
            d.guarded(14,(203,641,66,30),(236,657),3)
    daily_entry(d)
    if d.in_city():
        from building_memory import on_city
        on_city(d.reader, d.last, d.log, preview)
    while True:
        tasks, targets = daily_targets(d, selected, gather_limit, policy)
        for name in targets:
            try:
                sent = d.gather(name)
            except GatherUnavailable as error:
                d.report("每日必做 · 暂缓采集",error)
                targets = []
                break
            if sent is False:
                d.report("采集 · 队列已空出，重新扫描任务进度和资源缺口")
                break
            gather_limit -= 1
            daily_entry(d)
        else:
            break
        if not targets:
            break
    if "演武场" not in selected:
        return
    if "演武场" in tasks and not tasks["演武场"][1]:
        d.open_menu()
        y = d.scan()["演武场"][0]
        d.tap(200,y+40,3)
        d.guarded(6,(322,792,67,25),(350,805),3,22)
        d.fight()
    else:
        d.report("演武场已完成或不在列表，跳过")


def leave_daily(d):
    """Exit only known daily/arena screens before switching tasks."""
    from town_queue import queue_map
    seen = set()
    for _ in range(5):
        d.ensure_active()
        d.frame(.45)
        if queue_map(d.last):
            return
        page = "每日" if d.menu() else d.arena_page()
        buttons = {"列表":(439,112), "演武场":(50,811), "每日":(63,805)}
        check(page in buttons and page not in seen,"每日任务结束后未确认返回地图")
        seen.add(page)
        d.frame(.35)
        if page == "每日":
            check(d.menu() and d.hit(17,35,793,58,24,18),"每日必做返回按钮未核实")
        else:
            check(d.arena_page()==page,"演武场页面已变化")
        d.tap(*buttons[page])
    raise Pause("每日任务返回地图超时")


def daily_targets(d, selected, gather_limit, policy):
    tasks = d.scan()
    gaps = {}
    if selected - {"演武场"} and gather_limit:
        check("每日任务" in tasks, "未找到每日任务")
        y = tasks["每日任务"][0]
        check(d.menu() and 154 <= y <= 650, "任务位置异常")
        d.tap(200,y+40,3)
        rows = d.daily_rows()
        d.report("已检查日常任务列表")
        for row in rows:
            if goal := gather_goal(row):
                name = goal.resource
                if name not in selected:
                    continue
                if d.count(name):
                    d.report(name,"今日有派遣记录，跳过")
                elif name not in gaps:
                    gaps[name] = (goal.total - goal.done) / goal.total
        d.guarded(18,(435,78,25,25),(448,90),2,18)
        if d.menu():
            d.guarded(17,(35,793,58,24),(63,805),2,18)
        check(d.home(),"未返回地图")
    targets = list(gaps)
    if policy.gather_order == "relative_gap":
        targets.sort(key=gaps.get, reverse=True)
    targets = targets[:gather_limit]
    if selected - {"演武场"}:
        d.report("本轮待派遣", targets, "采集上限", gather_limit)
    if "演武场" in selected:
        d.report("演武场", "待切磋" if "演武场" in tasks and not tasks["演武场"][1] else "已完成或不在列表")
    return tasks, targets


