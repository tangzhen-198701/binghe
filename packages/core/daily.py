"""Daily helper for the calibrated 476 x 846 web game area."""
from pathlib import Path
from contextvars import ContextVar
from contextlib import contextmanager
import logging
import re
import sqlite3
import threading
import time
import unicodedata
from datetime import date
from typing import Protocol, runtime_checkable

import cv2
import numpy as np
from daily_policy import amount, can_fight, queue_delay, search_levels
from frame_diagnostics import failure
from gameplay import DAILY_ITEMS, current_rules
from home_actions import check_home, home_session
from report_goals import GATHER_ROW, RESOURCES, gather_goal

# OCR may include the right-hand progress in the same line as the count title.
GATHER_COUNT = re.compile(r"采集([0-9]+)次(?:[0-9]+/\1)?")


_daily_tried = ContextVar("daily_tried", default=None)
_gather_full = ContextVar("gather_full", default=False)
_gather_sent = ContextVar("gather_sent", default=None)


@contextmanager
def gather_round():
    """Share reservations across the daily and report groups in either order."""
    if _gather_sent.get() is not None:
        yield
        return
    visits = _daily_tried.set(set())
    full = _gather_full.set(False)
    token = _gather_sent.set(set())
    try:
        yield
    finally:
        _gather_full.reset(full)
        _gather_sent.reset(token)
        _daily_tried.reset(visits)


def daily_visits():
    return _daily_tried.get()


def gather_slot_available():
    _gather_full.set(False)


def gather_block(d, name, policy):
    sent = _gather_sent.get()
    if sent is not None and name in sent:
        return "本轮已提交该资源，不重复派遣"
    if not policy.gather_limit or (sent is not None and len(sent) >= policy.gather_limit):
        return "已达本轮采集上限"
    if policy.gather_defer_full and _gather_full.get():
        return "出征队列已满，暂缓其他采集，空位确认后再查"
    if d.count(name):
        if d.has_pending(name):
            return "上次派遣结果待核实，不重复提交"
        if not policy.gather_repeat_incomplete:
            return "今日已有派遣记录，跳过"
    return ""


class Pause(RuntimeError):
    pass


class ManualDecision(Pause):
    """Keep the current dialog open for the player, even between tasks."""


class NewDay(Pause):
    pass


class GatherUnavailable(Pause):
    """A resource or a safe march could not be confirmed."""


class GatherBlocked(GatherUnavailable):
    """No verified slot or search entry for any resource this round."""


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
    native = getattr(frame,"source_pixels",getattr(frame,"native",None))
    if native is None:
        return frame[y:y+h,x:x+w]
    sx = native.shape[1] / frame.shape[1]
    sy = native.shape[0] / frame.shape[0]
    return native[round(y*sy):round((y+h)*sy),round(x*sx):round((x+w)*sx)]


def arena_power_layout(patch, threshold):
    """Check the digit count and decimal spacing independently of OCR on the 476px view."""
    gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
    stats = cv2.connectedComponentsWithStats((gray < threshold).astype(np.uint8))[2][1:]
    glyphs = sorted((int(x), int(w)) for x, _, w, h, _ in stats if h >= 8)
    # The last wide glyph is 万. Reject a missing leading digit or merged strokes.
    if not 2 <= len(glyphs) <= 6 or not 11 <= glyphs[-1][1] <= 17:
        return
    digits = glyphs[:-1]
    if digits[0][0] > 5 or any(not 3 <= w <= 10 for _, w in digits):
        return
    gaps = [b-a-w for (a,w), (b,_) in zip(glyphs, glyphs[1:])]
    # Ordinary digits are 1–3 px apart. A faint decimal still leaves a wider
    # gap before the final digit. Never let a dropped dot grow power tenfold.
    decimal = len(digits) >= 2 and 5 <= gaps[-2] <= 8
    if any(not 1 <= gap <= 3 for i,gap in enumerate(gaps)
           if not decimal or i != len(gaps)-2):
        return
    return len(digits), decimal


def arena_power_text(value):
    if value is None:
        return "未读清"
    return f"{value/10000:.4f}".rstrip("0").rstrip(".") + "万"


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

    def arena_power(self, frame, row):
        """Read only the sword value under the name. The gold footer is the player."""
        own = row is None
        box = (183,647,64,24) if own else (132,219+85*row,70,25)
        x,y,w,h = box
        threshold = 118 if own else 140
        patch = frame[y:y+h,x:x+w]
        layout = arena_power_layout(patch, threshold)
        small = not own and getattr(frame,"source_pixels",frame).shape[1] < 476
        if small and not layout:
            layouts = [arena_power_layout(patch, t) for t in (145,150,155,160)]
            valid = {v for v in layouts if v}
            if len(valid) == 1 and layouts.count(None) <= 2:
                layout = valid.pop()
        if not layout:
            return
        length, decimal = layout
        # The two backgrounds have different contrast. Keep both colour and
        # binary readings, and never treat a missing 万 as a raw power value.
        if own:
            wider = (182,645,66,27)
            attempts = ((box,4,None), (box,4,threshold), (wider,3,None), (wider,5,None), (box,3,None))
        else:
            attempts = ((box,4,None), (box,4,threshold), (box,5,None), (box,3,threshold),
                        (box,2,None), (box,4,115), (box,5,145))
        def readings():
            for region, scale, level in attempts:
                yield self.read(frame,region,scale,level)
            if small:
                # Reuse the calibrated pixels to avoid rounding the native
                # crop into the sword. Widen tightly spaced decimal glyphs.
                for ratio, scales in ((1,(2,3,4)), (1.7,(3,4)), (1.75,(3,4))):
                    strip = np.asarray(patch) if ratio == 1 else cv2.resize(
                        patch,None,fx=ratio,fy=1,interpolation=cv2.INTER_CUBIC)
                    for scale in scales:
                        yield self.read(strip,(0,0,strip.shape[1],h),scale)

        previous = None
        for reading in readings():
            raw = reading.strip("《》[]「」")
            if not raw.endswith("万") or sum(c.isdecimal() for c in raw) != length:
                continue
            value = amount(raw)
            if not value or decimal != any(c in raw for c in ".·、,"):
                continue
            if previous is not None:
                return value if value == previous else None
            previous = value


@runtime_checkable
class GameDevice(Protocol):
    """A matched pair: 476 × 846 BGR captures and points in that same space."""

    def capture_game(self) -> np.ndarray: ...

    def click_game(self, x: int, y: int) -> None: ...


class Daily:
    handoff = False

    def __init__(self, browser, reader, directory=Path("profiles/daily"), *, stop=None, log=print):
        self.stop = stop
        self.log = log
        self.browser, self.reader = browser, reader
        self.refs = {int(p.stem): cv2.imdecode(np.fromfile(p, np.uint8), 1)
                     for p in directory.glob("*.png") if p.stem.isdecimal()}
        self.day = date.today().isoformat()
        self.menghuo_card_day = None
        self.queue_deadline = time.monotonic() + current_rules().report_hours * 3600
        self.promotions = None
        from rotation import account_state
        if account_state is not None:
            directory = account_state / "daily"
            directory.mkdir(parents=True, exist_ok=True)
        self.queue_database = directory.parent / "runs.db"
        self.db = sqlite3.connect(directory / "history.db", isolation_level=None)
        self.db.execute("CREATE TABLE IF NOT EXISTS actions(day TEXT,kind TEXT,qty INTEGER,state TEXT)")
        self.db.execute("""CREATE TABLE IF NOT EXISTS donation_checks(
            entry INTEGER PRIMARY KEY, day TEXT NOT NULL, total INTEGER NOT NULL,
            resource TEXT, cost INTEGER, node TEXT, submitted_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS ally_help_counts(
            entry INTEGER PRIMARY KEY, day TEXT NOT NULL, before_count INTEGER NOT NULL)""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS caravan_loot_counts(
            entry INTEGER PRIMARY KEY, day TEXT NOT NULL, before_count INTEGER NOT NULL)""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS arena_goals(
            battle INTEGER PRIMARY KEY, day TEXT, source TEXT, title TEXT, total INTEGER, done INTEGER,
            remaining INTEGER, portrait BLOB)""")
        self.arena_retry = False
        self.last = None

    def report(self, *parts):
        self.log(" ".join(map(str, parts)))

    def recruit_complete(self):
        return (current_rules().skip_completed_recruit
                and getattr(self.browser, "recruit_complete_day", None) == date.today())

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
        from home_actions import MutualHelp
        self.mutual_help = (getattr(self, "mutual_help", None) or MutualHelp()) if execute else None
        self.promotions = (PromotionGuard() if execute and current_rules().dismiss_promotions
                           and getattr(self.browser,"mode",None) == "background" else None)

    def frame(self, delay=0):
        image = self._capture(delay)
        if getattr(self,"promotions",None):
            self.last = self.promotions.clear(image, self.reader, self._capture, self._click,
                                              self.stop or threading.Event(), self.log)
        if getattr(self, "mutual_help", None):
            self.last = self.mutual_help.check(self.last, self.reader, self._capture, self._click,
                                               self.stop or threading.Event(), self.log)
        return self.last

    def _capture(self, delay=0):
        if self.stop is None:
            time.sleep(delay)
        elif self.stop.wait(delay):
            raise InterruptedError
        if self.day != date.today().isoformat():
            raise NewDay("已跨天，需要重新核对每日任务")
        device = self.browser
        if getattr(self.browser,"mode",None) == "background":
            from browser_connection import PageLoading
            for attempt in range(3):
                self.ensure_active()
                try:
                    self.last = (device.capture_game() if isinstance(device, GameDevice)
                                 else device.screen(game_only=True))
                    break
                except PageLoading as error:
                    if attempt == 2:
                        raise
                    self.report("重新读取画面",error)
                    if self.stop is None:
                        time.sleep(.5)
                    elif self.stop.wait(.5):
                        raise InterruptedError
        elif isinstance(device, GameDevice):
            self.last = device.capture_game()
        else:
            # Legacy calibrated desktop captures use full-window coordinates.
            screen = device.screen()
            check(screen.shape[:2] == (1032,1920), "网页截图尺寸变化")
            self.last = screen[182:1028,484:960].copy()
        check(isinstance(self.last, np.ndarray) and self.last.shape == (846,476,3), "游戏画面尺寸变化")
        check(not self.hit(42,141,389,190,40), "账号在其他地方登录，停止")
        return self.last

    def ensure_active(self):
        if self.stop is not None and self.stop.is_set():
            raise InterruptedError

    def _click(self, x, y):
        check(0 <= x < 476 and 0 <= y < 846, "坐标异常")
        self.ensure_active()
        if isinstance(self.browser, GameDevice):
            self.browser.click_game(x,y)
        else:
            self.browser.click(484+x,182+y)

    def tap(self, x, y, delay=1.6):
        from task_guides import near_target
        if near_target(getattr(self,"last",None),(x,y)):
            self.report("手势 · 与本次已核实的目标控件一致")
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
            from quest import return_to_town, welcome, control
            if not self.in_city() and not daily_point(self.last):
                return_to_town(self.last, self.frame, self.tap, self.stop or threading.Event(), self.log)
            # The map and the bottom navigation may appear before the daily icon.
            claimed = False
            for _ in range(6):
                point = daily_point(self.last)
                fresh = daily_point(self.frame(.4))
                if welcome(self.last):
                    check(not claimed and welcome(self.frame(.3)), "离线收益未稳定或已点击，停止重复领取")
                    self.report("每日任务 · 领取延迟出现的离线收益，重新定位每日入口")
                    self.tap(*control(self.last, "欢迎"), 3)
                    claimed = True
                    continue
                if point and fresh == point and self.home():
                    self.tap(*point)
                    break
            else:
                raise Pause("未确认每日必做入口，停止点击")
        else:
            self.guarded(15,(13,441,34,28),(31,455),tol=32)
        for attempt in range(8):
            if self.menu():
                return
            if attempt == 3 and getattr(self.browser, "mode", None) == "background" and self.home():
                # The first tap can dismiss a guide instead of opening the menu.
                retry = daily_point(self.last)
                if retry and daily_point(self.frame(.4)) == retry and self.home():
                    self.report("每日必做 · 仍在地图，复核入口后重试一次")
                    self.tap(*retry)
                    continue
            self.frame(1)
        if not self.menu():
            raise Pause("未进入每日必做或今日良策")

    def visible_cards(self):
        check(self.menu(), "每日必做列表已变化")
        result = {}
        for n, name, top in [(2,"三国派对",183),(2,"每日任务",391),(2,"演武场",598)]:
            ref = self.refs[n][top:top+34,20:118]
            # The compositor rounds the left edge differently across densities.
            _,score,_,(dx,y) = cv2.minMaxLoc(cv2.matchTemplate(
                self.last[154:733,18:120], ref, cv2.TM_CCOEFF_NORMED))
            if score > .92:
                y += 154
                dx -= 2
                badge = self.last[y+47:y+122,356+dx:448+dx]
                result[name] = (y, int(np.count_nonzero(
                    (badge[:,:,1].astype(int)-badge[:,:,2] > 60) &
                    (badge[:,:,1] > 115))) > 1200)
        return result

    def scan(self, target=None):
        self.open_menu()
        seen = set()

        def read_cards(screen):
            from report_goals import scan_note
            cards = self.visible_cards()
            for name, (y, done) in cards.items():
                reason = "显示已完成" if done else "未显示已完成"
                if target and name != target:
                    reason += f"，本次查找{target}"
                scan_note(self.log, seen, "每日必做", screen, name, reason, y)
            return cards

        screen = 1
        cards = read_cards(screen)
        if target is None:
            return cards
        # The menu remembers its offset. Never use coordinates from an earlier screen.
        for direction in ("down", "up"):
            for step in range(5):
                if target in cards and 154 <= cards[target][0] <= 610:
                    self.frame(.3)
                    fresh = self.visible_cards()
                    if fresh.get(target) == cards[target]:
                        return fresh
                    self.report(target, "卡片位置或完成状态变化，暂缓")
                    return {}
                if step == 4:
                    break
                old = self.last.copy()
                self.ensure_active()
                self.browser.request("scrollDaily", direction=direction)
                self.frame(1)
                screen += 1
                cards = read_cards(screen)
                if target not in cards and cv2.absdiff(old[170:720], self.last[170:720]).mean() < 2:
                    break
        return {}

    def arena_control(self, n, x, y, w, h, tol):
        """Allow resampling of fixed labels, while rejecting dimmed overlays."""
        from visual_controls import match
        if self.hit(n,x,y,w,h,tol):
            return True
        ref = self.refs[n][y:y+h,x:x+w]
        found = match(self.last, ref, (x-5,y-5,x+w+5,y+h+5), .88, grayscale=True)
        if not found:
            return False
        left, top = found.center[0]-w//2, found.center[1]-h//2
        patch = self.last[top:top+h,left:left+w]
        return bool(np.max(np.abs(patch.mean((0,1))-ref.mean((0,1)))) < 24)

    def arena_list(self):
        return (self.arena_control(7,193,102,89,21,12) or
                self.reader.read(self.last,(193,95,93,31),4) == "切磋列表")

    def visible_daily_rows(self, image, candidates=None, observe=None):
        # Scrolling can stop between rows. Anchor each title to its blue 前往 button.
        button = self.refs[18][313:348,352:450]
        top = 305
        scores = cv2.matchTemplate(image[top:711,340:461], button, cv2.TM_CCOEFF_NORMED).max(axis=1)
        peaks = cv2.dilate(scores, np.ones((35,1), np.uint8)).ravel()
        from quest import task_strips
        anchors = [top+int(y)-52 for y in np.flatnonzero((scores >= .90) & (scores == peaks))]
        # Reuse the report's title strips when the scaled blue button is blurry.
        boxes = {y: [(20,y,435,34)] for y in anchors}
        for box, button_y, _ in task_strips(image):
            if not 325 <= button_y <= 690:
                continue
            y = next((a for a in anchors if abs(a-box[1]) <= 6), box[1])
            boxes.setdefault(y, []).append(box)
        for y in sorted(boxes):
            text = self.reader.read(image, boxes[y][0])
            if y not in anchors:
                from visual_controls import green_tick
                status = cv2.cvtColor(image[y+48:y+95,363:439], cv2.COLOR_BGR2HSV)
                if green_tick(status):
                    if observe:
                        observe(text, y, True)
                    elif text.startswith("采集"):
                        self.report("采集 ·", text, "已显示完成，跳过")
                    continue
            if not gather_goal(text) and (not text or re.search("采集|单位的|木材|食物", text)):
                for scale in (5,4,3):
                    other = self.reader.read(image, boxes[y][-1], scale)
                    if gather_goal(other):
                        text = other
                        break
                    if not text or (other.startswith("采集") and not text.startswith("采集")):
                        text = other
            if observe:
                observe(text, y, False)
            if candidates is not None and any(k in text for k in ("捐助","招募","研究")):
                from report_goals import parse_goal
                goal = parse_goal(text)
                if goal and goal.kind in ("同盟捐助","招募","科研") and y+70 <= 690:
                    candidates.append((goal,boxes[y][0],y+70,3))
            if (text.startswith("采集") and not gather_goal(text)
                    and not GATHER_ROW.fullmatch(text) and not GATHER_COUNT.fullmatch(text)
                    and candidates is not None and getattr(image,"metadata",None)):
                failure(self.report, "采集", image, "未识别完整任务进度", boxes=boxes[y])
            yield text

    def daily_rows(self, follow=None, resources=None):
        from quest import same_report_page, task_list_view, task_page, wait_report_scroll
        stop = self.stop or threading.Event()
        from report_goals import parse_goal, scan_label, scan_note, unmatched_scan_reason, visible_progress
        seen = set()

        def observe(text, y, completed):
            if 250 <= y <= 610 and len(text) >= 4:
                anchors.append((text,y))
            goal = parse_goal(text)
            progress = visible_progress(text)
            if completed:
                reason = "已显示完成，不再前往"
                if (follow and text == "完成3次普通招募" and current_rules().skip_completed_recruit
                        and getattr(follow, "check_recruit", False) is True
                        and self.reader.read(image,(15,y,440,36),4) == text):
                    self.browser.recruit_complete_day = date.today()
                    self.report("免费招募 · 今日普通招募进度已满，已核实同行绿勾")
            elif not text:
                reason = "未执行，无法识别任务"
            elif progress and progress[0] >= progress[1]:
                reason = "进度显示达标，不再前往" if progress[0] == progress[1] else "未执行，进度读数超出目标值"
            elif GATHER_COUNT.fullmatch(text):
                reason = "次数统计，不单独派遣"
            elif goal and goal.kind == "采集":
                reason = ("待核对采集条件" if resources is None or goal.resource in resources
                          else "未执行，本次未选该资源或派遣额度已用完")
            elif goal and goal.kind in ("同盟捐助","招募","科研"):
                if y + 70 > 690:
                    reason = "未执行，任务行未完整显示"
                elif not follow:
                    reason = "未执行，本次仅扫描采集"
                else:
                    reason = getattr(follow, "reason", lambda kind: "待核对同行前往")(goal.kind)
            elif goal:
                reason = "本次列表不执行此类任务"
            else:
                reason = unmatched_scan_reason(text)
            label = scan_label(self.reader, image, text, y)
            scan_note(self.log, seen, "日常任务", page+1, label, reason, y)

        rows = []
        previous = None
        stationary = 0
        before_rows = []
        limit = current_rules().report_scan_limit
        settled = None
        for page in range(limit):
            image = task_page(self.reader, self.frame, self.tap, stop, "日常任务", initial=settled)
            view = task_list_view(image)
            anchors = []
            candidates = []
            unchanged = previous is not None and cv2.absdiff(view,previous).mean() < 2
            if unchanged:
                anchors = before_rows
            else:
                page_rows = list(self.visible_daily_rows(image,candidates,observe))
            if unchanged or same_report_page(previous,view,before_rows,anchors):
                stationary += 1
                if stationary == 2:
                    break
            else:
                stationary = 0
                rows.extend(page_rows)
                if follow and follow(image,candidates):
                    # A navigation invalidates every remaining button and progress value.
                    return None
                if (follow and resources == () and getattr(follow,"check_recruit",False) is True
                        and self.recruit_complete() and not follow.remaining()):
                    break
            if getattr(self.browser, "mode", None) != "background":
                break
            previous, before_rows = view, anchors
            self.ensure_active()
            check(page < limit-1, f"日常任务已扫描{limit}屏，仍未确认到底，暂停派遣")
            self.report(f"日常任务 · 已检查第{page+1}屏，继续下滑")
            self.browser.request("scrollQuest")
            settled = wait_report_scroll(image,self.frame,stop)
        return list(dict.fromkeys(rows))

    def balance(self):
        check(self.home(), "请回到地图核对元宝")
        check(self.hit(13,124,45,17,16,22), "元宝图标不匹配")
        return self.reader.money(self.last,(141,39,59,25), exact=True)

    def check_free_arena(self, *, allow_zero=False):
        if self.hit(11,282,143,14,20,6):
            if allow_zero:
                return 0
            raise ArenaUnavailable("免费次数已用完，不自动购买")

        # Only the strip below 切磋列表. The adjacent + can add a bracket or
        # comma on a composited frame. Compare the counts, not the whole line.
        readings = []
        def read_count(region, scale):
            raw = unicodedata.normalize("NFKC", self.reader.read(self.last,region,scale))
            readings.append(raw.strip("《》[]「」,| "))
            match = re.fullmatch(r"(?:今?日)?剩余切[磋蹉]次[数數][:;,·]?([0-9])",
                                 readings[-1])
            if match:
                return int(match[1])

        counts = [read_count((143,138,158,31),4), read_count((150,139,149,30),5)]
        if counts.count(None) == 1:
            # Keep the right edge clear of the + even at smaller window sizes.
            counts[counts.index(None)] = read_count((147,137,152,31),4)
        # Only replace the label with a visual match. Both OCR crops must
        # still have an explicit separator and the same single free count.
        source = getattr(self.last, "source_pixels", None)
        if (counts == [None,None] and isinstance(source,np.ndarray) and source.shape[1] < 476
                and self.arena_page() == "列表" and self.arena_control(7,154,145,126,18,10)):
            tails = [re.fullmatch(r"[^:/购买付费元宝]{4,12}:([0-5])", text) for text in readings]
            if all(tails):
                counts = [int(m[1]) for m in tails]
        check(counts[0] in range(6) and counts[0] == counts[1],
              "未确认剩余免费次数，不自动购买", ArenaUnavailable)
        check(allow_zero or counts[0] > 0, "免费次数已用完，不自动购买", ArenaUnavailable)
        return counts[0]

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
        return (self.hit(8,123,793,113,30,20) and
                (self.hit(8,277,790,117,33,15) or self.hit(8,266,782,139,52,20)))

    def arena_page(self):
        if self.arena_control(7,426,100,26,24,18) and self.arena_list():
            return "列表"
        if (self.arena_control(6,205,14,62,24,22) and self.arena_control(6,25,795,53,30,18)
                and (self.arena_control(6,322,792,67,25,22) or
                     (self.hit(6,307,785,93,47,22)
                      and self.reader.read(self.last,(307,785,93,47),4) == "切磋"))):
            return "演武场"

    def arena_history_open(self):
        im = self.last
        title = self.reader.read(im, (184,100,107,35), 4)
        cross = self.refs[7][103:121,430:449]
        score = cv2.matchTemplate(im[99:140,419:461], cross, cv2.TM_CCOEFF_NORMED).max()
        return title == "切磋记录" and score >= .78

    def arena_history_row(self, remaining, portrait):
        """Only the newest attack may corroborate a missed settlement. Ignore defenses."""
        im = self.last
        check(self.arena_history_open(), "未核实切磋记录和关闭按钮，停止点击")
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
        for _ in range(4):
            if self.arena_history_open():
                break
            self.arena_frame(.5)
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

    def next_arena_count(self, before):
        """Wait for the server's new list. A stale count only permits another capture."""
        previous = None
        reopened = False
        for _ in range(8):
            self.ensure_active()
            self.arena_frame(.5)
            page = self.arena_page()
            if page == "列表":
                try:
                    after = self.check_free_arena(allow_zero=True)
                except ArenaUnavailable:
                    previous = None
                    continue
                if after == before:
                    previous = None
                    continue
                check(after == before-1,
                      f"切磋次数异常（{before} → {after}），不继续开战", ArenaUnavailable)
                return after
            if page == previous == "演武场" and not reopened:
                # A confirmed history check returns here instead of to the list.
                # Never open the purchase flow after the last attempt.
                if before == 1:
                    self.report("演武场 · 最后一次免费切磋已结算，已返回演武场")
                    return None
                self.tap(350,805,2)
                reopened = True
            previous = page
        raise ArenaUnavailable("未核实本场切磋次数扣减，不继续开战")

    def fight(self, target=None, *, single=False):
        """Run daily matches until exhausted. Report objectives recheck progress after one."""
        repeat = not single and target is None and current_rules().arena_use_all_free
        check(not self.pending_battle(), "今日有切磋结果待核实，不重复开战", ArenaUnavailable)
        check(self.arena_list(), "不在切磋列表")
        remaining = self.check_free_arena()
        while True:
            self.ensure_active()
            confirmed = self._arena_match(remaining, target)
            if not confirmed or not repeat:
                return confirmed
            check(not self.pending_battle(), "上场切磋结果待核实，不重复开战", ArenaUnavailable)
            remaining = self.next_arena_count(remaining)
            if remaining is None:
                return True
            if remaining == 0:
                self.report("演武场 · 剩余 0 次，今日免费切磋已用完")
                return True
            self.report(f"演武场 · 已确认扣除 1 次，剩余 {remaining} 次，重新选择对手")

    def _arena_match(self, remaining, target):
        policy = current_rules()
        min_lead = self.arena_lead(target) if target else policy.arena_min_lead
        refresh_limit = policy.arena_free_refresh_limit
        row = None
        for _ in range(refresh_limit + 1):
            check(self.arena_list(), "列表已变化")
            own = self.reader.arena_power(self.last,None)
            check(own, "未能核实自己的战力", ArenaUnavailable)
            powers = [self.reader.arena_power(self.last,i) for i in range(5)]
            self.report(f"演武场 · 剩余 {remaining} 次，我方 {arena_power_text(own)}，"
                        f"对手上限 {arena_power_text(own-min_lead)}，列表 {'、'.join(map(arena_power_text,powers))}")
            candidates = [(power, i) for i,power in enumerate(powers) if can_fight(own,power,min_lead)]
            if candidates:
                row = min(candidates)[1]
                break
            if not all(powers):
                missing = [i for i,p in enumerate(powers) if not p]
                failure(self.report,"演武场",self.last,
                        "未读清对手第" + "、".join(str(i+1) for i in missing) + "行战力",
                        boxes=[(132,219+85*i,70,25) for i in missing])
                raise ArenaUnavailable("对手战力未读全，不刷新")
            label = self.reader.read(self.last,(154,689,174,45),5)
            match = re.fullmatch(r"免费刷新\(?(\d+)/(\d+)\)?",label)
            check(match and int(match[1]) < int(match[2]) and self.count("refresh") < refresh_limit,
                  "免费刷新不可用", ArenaUnavailable)
            self.record("refresh", state="used")
            self.guarded(7,(168,698,94,24),(231,712))
        check(row is not None,"无符合条件的对手", ArenaUnavailable)
        # Verify the chosen row while the real powers are still visible.
        first_list = self.last
        self.frame(.3)
        check(self.arena_list(), "切磋列表已变化", ArenaUnavailable)
        check(self.check_free_arena() == remaining, "免费次数变化，跳过本轮切磋", ArenaUnavailable)
        check(self.reader.arena_power(self.last,None) == own
              and self.reader.arena_power(self.last,row) == powers[row],
              "列表战力变化，跳过本轮切磋", ArenaUnavailable)
        y = 213+row*85
        for image in (first_list,self.last):
            button = image[y-23:y+23,348:438]
            blue = cv2.inRange(button,(160,100,0),(255,222,120))
            check(cv2.countNonZero(blue) > 1150, "切磋按钮不可用，不自动购买", ArenaUnavailable)
            if not self.hit(7,358,y-14,69,27,24, image):
                check(self.reader.read(image,(349,y-22,88,44),4) == "切磋",
                      "未确认切磋按钮", ArenaUnavailable)
        self.report(f"演武场 · 第 {row+1} 位 {arena_power_text(powers[row])}，"
                    f"我方领先 {arena_power_text(own-powers[row])}，进入配阵")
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
        from quest import report_title
        def page():
            if arena_result(self.last, self.refs[10]):
                return "结算"
            if current := self.arena_page():
                return current
            if self.hit(8,35,793,58,24,18) and self.hit(8,123,793,113,30,20):
                return "配阵"
            if (self.hit(18,435,78,25,25,18)
                    and report_title(self.reader,self.last)):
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
                fought = self.fight(target, single=True)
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

    def search_resource(self, level, name=None, *, watch_miss=False):
        from quest import control
        for _ in range(2):
            self.frame(.2)
            check(self.level() == level, "搜索等级变化", GatherUnavailable)
            check(self.selected_resource(name) if name else self.resource_panel(),
                  "未确认资源搜索栏目", GatherUnavailable)
            check(not self.gather_button(), "搜索前已有目标弹窗", GatherUnavailable)
        button = control(self.last, "搜索")
        if not watch_miss:
            self.tap(*button, 4)
            return False

        # The transient message disappears before the normal four-second capture.
        def missed():
            return self.reader.read(self.last, (171,193,134,38), 4) in (
                "没有找到目标", "无法找到目标", "未找到目标")

        check(not missed(), "上次搜索提示尚未消失", GatherUnavailable)
        self.tap(*button, .45)
        for delay in (.55, 3):
            if self.gather_button():
                return False
            if missed():
                self.frame(1.6)
                return True
            self.frame(delay)
        return False

    def resource_panel(self):
        from quest import match_icon
        from visual_controls import match
        # Match both lines. Bandits and resources share the same search button.
        heading = self.refs[61][474:511,93:381]
        return (match_icon(self.last[468:517,88:386], heading, .80, (1,)) is not None
                or match(self.last, heading, (88,468,386,517), .91) is not None)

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
                if match_icon(im[74:119,197:278], self.refs[33][81:111,210:266],.90,(1,)):
                    return True
                # The faction bonus replaces the title. The resource next
                # to carrying capacity still identifies food on this page.
                from quest import game_sample
                return bool(match_icon(im[40:102,140:336], game_sample("gather_faction"),.84,(1,))
                            and match_icon(im[742:774,5:38], self.refs[33][746:765,14:32],.91,(1,)))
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
        from quest import queue_offer_close
        wait_faction_banner(self)
        for _ in range(2):
            im = self.frame(.2)
            if queue_offer_close(self.reader, im):
                self.report("采集 ·", name, "配兵前提示出征队列已满，未派遣")
                raise GatherUnavailable("出征队列已满")
            check(self.resource_name_matches(im,name,formation=True), "出征目标不明", GatherUnavailable)
            capacity = self.reader.read(im,(5,708,240,37),4)
            numbers = re.fullmatch(r"军队容量[:·.,]?(\d+)/(\d+)", capacity)
            if not numbers and capacity.startswith("军队容量"):
                # Narrow digits such as 01 can merge into a letter at 4x.
                # Read the numeric crop again, never substitute a guessed digit.
                for scale in (4,5,6):
                    numbers = re.fullmatch(r"[:·.,]?(\d+)/(\d+)", self.reader.read(im,(85,710,122,38),scale))
                    if numbers:
                        break
            check(numbers and 0 < int(numbers[1]) <= int(numbers[2]), "兵力不足或不明确", GatherUnavailable)
            check(self.hit(33,180,806,118,34,21) and self.reader.read(im,(180,806,118,34),4) == "出征",
                  "未确认无额外消耗的采集出征按钮", GatherUnavailable)
        reason = gather_block(self, name, current_rules())
        check(not reason, reason)
        entry = self.record(name)
        if (sent := _gather_sent.get()) is not None:
            sent.add(name)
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
                        self._iron_glyph = self.last[764:787,x-20:x].copy()
                        return x
            elif coal is not None and 354 <= coal <= 372 and getattr(self,"_iron_glyph",None) is not None:
                # Selecting the fully visible label can snap it to the right
                # edge. Match 铁 from this search and the highlighted tile.
                from quest import match_icon
                x = coal + 100
                edge = self.last[702:775,x-42:x-34]
                if (cv2.countNonZero(cv2.inRange(edge,(71,122,165),(159,202,242))) > 200
                        and match_icon(self.last[760:791,x-24:x+4],self._iron_glyph,.85,(1,))):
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
        x = min(x,436)
        pointer = self.last[674:679,x-5:x+6]
        return cv2.countNonZero(cv2.inRange(pointer,(158,190,203),(225,249,255))) >= 12

    def select_resource(self, name):
        self._iron_glyph = None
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
        return current

    def maximize_resource_level(self, current):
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
                    raise GatherBlocked(str(error)) from error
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
        precheck = current_rules().gather_queue_precheck
        used = None
        if getattr(self.browser, "mode", None) == "background":
            from quest import ReportRetry, open_search, enter_world
            if precheck:
                used = self.gather_slot()
                if used is None:
                    return False
            try:
                stop = self.stop or threading.Event()
                if not precheck:
                    from quest import town_button
                    image = check_home(self.frame(), self.frame, self.tap, stop, self.log)
                    self.last = enter_world(image, self.frame, town_button, self.tap, stop, self.log)
                open_search(self.frame, self.tap, stop, 3, self.log, march_reader=self.reader)
            except ReportRetry as error:
                failure(self.report,"采集",self.last,f"{name} {error} 未派兵，暂缓本组采集")
                # A march can obscure the magnifier.
                # No search or dispatch has been submitted on this path.
                if self.handoff:
                    self.leave_resource(None)
                raise GatherBlocked(str(error)) from error
        else:
            if self.in_city():
                self.frame(.2)
                check(self.in_city(),"城内地图已变化，停止出城")
                self.tap(410,805,5)
            if precheck:
                used, delay = self.queues()
                while delay != 0:
                    check(time.monotonic() < self.queue_deadline, "已到采集队列等待时限")
                    self.frame(30 if delay is None else min(60,delay+2))
                    used, delay = self.queues()
            self.guarded(60,(14,377,31,26),(40,405),3,40)
        try:
            return self.gather_from_search(name, used)
        except GatherUnavailable as exc:
            failure(self.report,"采集",self.last,f"{name} {exc}")
            if getattr(self.browser, "mode", None) == "background":
                self.leave_resource(self.recover_resource_map)
            raise

    def recover_resource_map(self, *, wait_queue=False):
        from web_ready import reload_map
        from town_queue import queue_map
        from quest import welcome
        from return_path import restore_known
        stop = self.stop or threading.Event()
        if restore_known(self.reader,self.frame,self.tap,stop,self.log):
            return
        self.report("采集 · 未确认退出资源页，刷新原页后核对地图")
        reload_map(self.browser,self.frame,lambda im: queue_map(im) or welcome(im),stop,self.log)

    def leave_resource(self, recover_map):
        from quest import ReportRetry, dismiss_search, queue_offer_close, search_panel
        image = self.frame()
        close = queue_offer_close(self.reader, image)
        if close:
            image = self.frame(.4)
            if queue_offer_close(self.reader, image) == close:
                if current_rules().gather_defer_full and _gather_sent.get() is not None:
                    _gather_full.set(True)
                self.report("采集 · 两帧确认队列已满，仅关闭出征队列提示")
                image = self.tap(*close)
        for _ in range(2):
            if not search_panel(image):
                break
            try:
                # A resource card and its search panel can close separately.
                had_card = self.gather_button()
                points = []
                dismiss_search(image, lambda x,y,*_: points.append((x,y)))
                fresh = self.frame(.35)
                if not search_panel(fresh):
                    break
                verified = []
                dismiss_search(fresh, lambda x,y,*_: verified.append((x,y)))
                if not points or verified != points:
                    break
                self.tap(*points[0],1.5)
                if not had_card:
                    break
                image = self.frame(.4)
                if self.gather_button():
                    break
            except ReportRetry as exc:
                from frame_diagnostics import failure
                failure(self.report,"采集",self.last,str(exc))
                break
        if not self.home() or search_panel(self.last):
            if not recover_map:
                raise Pause("采集后未确认地图")
            recover_map(wait_queue=False)
            self.frame()

    def report_gather(self, name, recover_map):
        """Follow 前往. True means sent, False means skipped, None defers further gathering."""
        from quest import ReportRetry, open_search, queue_count, search_icon, search_panel, town_button, town_queue_check
        self.set_execution(True)
        precheck = current_rules().gather_queue_precheck
        used = None
        for _ in range(6):
            if search_panel(self.frame(.5)):
                break
        else:
            if precheck:
                # A full queue can cover the magnifier and the tutorial hand.
                count = queue_count(self.reader, self.last) if town_button(self.last) else None
                if (count and count[0] == count[2]
                        and town_button(self.frame(.4)) and queue_count(self.reader, self.last) == count):
                    self.report("采集 · 行军队列已满", count, "返回奏报等待空位")
                    self.leave_resource(recover_map)
                    return None
            if town_button(self.last) and search_icon(self.last):
                self.report("采集 · 前往后地图仍有放大镜，打开搜索面板",name)
                try:
                    self.last = open_search(self.frame,self.tap,self.stop,3,self.log)
                except ReportRetry as error:
                    self.report("采集 ·", name, error, "未派兵，恢复地图后继续其他任务")
                    self.leave_resource(recover_map)
                    return None
            else:
                self.report("采集 · 前往后未确认搜索面板，跳过",name)
                self.leave_resource(recover_map)
                return False

        if precheck:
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
                    self.report("采集 ·", name, "伸缩栏复查后行军队列仍未读清，暂缓出征")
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
            failure(self.report,"采集",self.last,f"{name} {exc} 本轮跳过")
            result = False
        if not result:
            self.leave_resource(recover_map)
        return result

    def gather_from_search(self, name, used, *, report=False):
        # Keep the existing search frame. No OCR, drawer or wait before dispatch.
        before = self.last
        if used is None:
            self.report("采集 ·", name, "无需队列预检，按默认编队直接出征")
        current = self.select_resource(name)
        rules = current_rules()
        default_first = report and name in ("农舍", "伐木场")
        keep_level = (not rules.report_food_wood_retry_on_miss if default_first
                      else not report and rules.daily_gather_keep_level)
        maximum = current if default_first or keep_level else self.maximize_resource_level(current)
        levels = (current,) if keep_level else search_levels(maximum)
        for level in levels:
            if level < maximum:
                self.guarded(61,(57,550,25,22),(70,562),tol=18,error=GatherUnavailable)
            self.report(f"采集 · 沿用默认等级搜索{level}级{name}" if keep_level else f"采集 · 搜索{level}级{name}")
            missed = self.search_resource(level, name, watch_miss=default_first and not keep_level)
            if self.gather_button():
                break
            if keep_level:
                raise GatherUnavailable("默认等级未确认可采集目标")
            if default_first:
                check(missed, "未确认找不到目标，停止降级", GatherUnavailable)
            check(self.level()==level and self.selected_resource(name), "结果不明，停止降级", GatherUnavailable)
        else:
            raise GatherUnavailable("未找到可采集资源")
        self.open_resource(name)
        entry = self.dispatch_gathering(name)
        from quest import queue_offer_close
        if queue_offer_close(self.reader, self.last):
            self.report("采集 ·", name, "点击出征后提示队列已满，结果待核实，保留记录")
            return None
        if used is None:
            from quest import queue_count
            baseline = queue_count(self.reader, before)
            after = ""
            for attempt in range(4):
                if attempt:
                    self.frame(.6)
                after = queue_count(self.reader, self.last) if self.home() else ""
                if not baseline or (after and after != baseline):
                    break
            if not (baseline and after and baseline[2] == after[2]
                    and int(after[0]) == int(baseline[0]) + 1):
                failure(self.report, "采集", self.last,
                        f"{name} 已点击出征，出征结果待核实，保留记录，不重复派遣"
                        f"（搜索画面 {baseline or '未读到'}，出征后 {after or '未读到'}）")
                return None
        elif report:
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
        self.report("采集 ·",name,"已派出，请待返回后核实进度")
        return True


DAILY_CHOICES = {"农舍": "采集食物", "煤矿": "采煤", "伐木场": "采集木材", "铁矿": "采铁", "演武场": "演武场（免费）"}


@home_session()
@gather_round()
def run(d, preview, selected=None, *, dongzhuo=False, daily_items=None):
    from home_actions import daily_entry, gift_result
    policy = current_rules()
    # An unselected daily run opens at most one new gathering march.
    gather_limit = min(policy.gather_limit, 1) if selected is None else policy.gather_limit
    selected = frozenset(DAILY_CHOICES if selected is None else selected)
    if daily_items is None:
        daily_items = DAILY_ITEMS if dongzhuo and selected != {"演武场"} else ()
    check((selected or daily_items) and selected <= DAILY_CHOICES.keys()
          and set(daily_items) <= set(DAILY_ITEMS), "请选择有效的每日任务")
    from web_ready import wait_ready
    from quest import control, welcome

    arena_only = selected == {"演武场"} and not daily_items

    def ready(image):
        return d.home() or d.menu() or (arena_only and (d.arena_page() or d.arena_list() or arena_result(image, d.refs.get(10)))) or welcome(image) or gift_result(image) or (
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
    if arena_only and not d.home() and not d.menu():
        if d.arena_list():
            d.report("演武场 · 从切磋列表核对免费次数和战力")
            if not preview:
                d.fight()
            return
        if d.arena_page() == "演武场":
            if preview:
                d.report("演武场 · 当前为排行榜，预览不点击")
            else:
                open_arena_list(d)
                d.fight()
            return
    if preview:
        d.report("每日任务 · 只读预览", "、".join(DAILY_CHOICES[k] for k in DAILY_CHOICES if k in selected),
                 "、".join(daily_items), "仅核对当前画面，不打开菜单或领奖")
        return
    if not d.menu() and welcome(d.last):
        check(welcome(d.frame(.3)), "离线收益页面已变化")
        d.tap(*control(d.last, "欢迎"), 3)
        check(not welcome(d.last), "离线收益已点击，未确认弹窗关闭")
    elif not d.home() and not d.menu() and not gift_result(d.last):
        d.guarded(14,(203,641,66,30),(236,657),3)
    daily_entry(d)
    if d.in_city():
        from building_memory import on_city
        on_city(d.reader, d.last, d.log, preview)
    if "群雄讨董" in daily_items and policy.dongzhuo:
        from dongzhuo import run_dongzhuo
        try:
            run_dongzhuo(d)
        except Pause:
            d.report("每日任务 · 群雄讨董中断，后续日常列表尚未扫描")
            raise
    if "七擒孟获" in daily_items and policy.menghuo and getattr(d.browser, "mode", None) == "background":
        from menghuo import run_event
        run_event(d)
    inline = None
    if daily_items and policy.daily_follow_tasks and getattr(d.browser,"mode",None) == "background":
        daily_objectives(d, policy, arena="演武场" in selected)
    if daily_items and policy.daily_follow_tasks:
        kinds = {"同盟捐助":"同盟捐助", "免费招募":"招募"}
        if policy.daily_research:
            kinds["科研加速"] = "科研"
        inline = daily_actions(d, policy, [kind for label,kind in kinds.items() if label in daily_items])
    if "演武场" in selected:
        selected = selected - {"演武场"}
        run_daily_arena(d, resume_gather=bool((selected and gather_limit) or inline))
        if not (selected and gather_limit) and not inline:
            return
    unavailable = set()
    while True:
        _, targets = daily_targets(d, selected, gather_limit, policy, inline)
        for name in targets:
            if name in unavailable:
                continue
            if not gather_limit:
                break
            if reason := gather_block(d, name, policy):
                d.report("采集 ·", name, reason)
                continue
            try:
                sent = d.gather(name)
            except GatherBlocked as error:
                d.report("每日必做 · 本轮暂缓全部采集",error)
                targets = []
                break
            except GatherUnavailable as error:
                d.report("采集 ·",name,"本次未派遣，原因",error)
                if getattr(d.browser, "mode", None) != "background":
                    targets = []
                    break
                unavailable.add(name)
                d.report("采集 · 暂缓",name,"，继续下一项")
                daily_entry(d)
                check(d.home(), "采集切换前未核实地图")
                continue
            if sent is None:
                if not d.home():
                    d.leave_resource(d.recover_resource_map)
                if d.has_pending(name) and policy.gather_continue_after_pending:
                    from quest import available_world_march
                    gather_limit -= 1
                    if gather_limit and (count := available_world_march(d.reader,d.frame)):
                        gather_slot_available()
                        unavailable.add(name)
                        d.report("采集 ·",name,f"本次出征待核实，占用本轮额度，已核实队列{count}仍有空位，继续其他资源")
                        daily_entry(d)
                        continue
                targets = []
                break
            if sent is False:
                d.report("采集 · 队列已空出，重新扫描任务进度和资源缺口")
                break
            gather_limit -= 1
            daily_entry(d)
            if not gather_limit:
                targets = []
                break
        else:
            break
        if not targets:
            break


def open_arena_list(d):
    previous = None
    for _ in range(8):
        d.arena_frame(.3)
        page = d.arena_page()
        if page == previous == "列表":
            return
        if page == previous == "演武场":
            d.report("演武场 · 已确认排行榜，点击底部切磋")
            d.tap(350,805,3)
            for attempt in range(6):
                if attempt:
                    d.arena_frame(.3)
                if d.arena_list():
                    return
            raise Pause("已点击底部切磋，未核实切磋列表，不重复点击")
        previous = page
    raise Pause("未核实演武场切磋入口或列表")


def event_missing(d, name):
    lines = [t for t,x,y in d.reader.labels(d.last) if 150<=y<=705 and x<235]
    if ("每日任务" in lines and any(t=="演武场" or t.startswith("切磋次数") for t in lines)
            and not any(name in t for t in lines)):
        reason = "双向检查每日菜单，暂无活动卡片，开放状态未知"
    else:
        reason = "双向检查后未核实活动卡片或完整菜单"
    failure(d.report,name,d.last,reason)


def find_event_card(d, name, locate):
    """Each event starts at the offset left by the previous daily visit."""
    d.open_menu()
    check(d.menu(), f"{name} · 每日菜单已变化")
    point = locate(d)
    for direction in ("down", "up"):
        for _ in range(4):
            if point:
                return point
            old = d.last[170:720].copy()
            d.ensure_active()
            d.browser.request("scrollDaily", direction=direction)
            d.frame(1)
            check(d.menu(), f"{name} · 滑动后每日菜单已变化")
            point = locate(d)
            if cv2.absdiff(old, d.last[170:720]).mean() < 2:
                break
    return point


def run_daily_arena(d, *, resume_gather):
    arena = d.scan("演武场").get("演武场")
    if not arena or arena[1]:
        d.report("演武场", "每日必做已显示完成" if arena else "未核实到稳定卡片，跳过")
        return
    d.report("演武场 · 未显示已完成，进入核实免费次数和战力")
    d.tap(200, arena[0]+40, 3)
    open_arena_list(d)
    try:
        d.fight()
    except ArenaUnavailable as error:
        if not resume_gather:
            raise
        if "未确认剩余免费次数" in str(error):
            failure(d.report, "演武场", d.last, f"暂缓 {error}", boxes=[(143,138,158,31)])
        else:
            d.report("演武场 · 暂缓", error)
    if resume_gather:
        leave_daily(d)


def wait_faction_banner(d):
    """Wait out the temporary formation banner without tapping the troop controls."""
    from quest import game_sample, match_icon
    for _ in range(10):
        if not match_icon(d.last[40:102,140:336], game_sample("gather_faction"), .84, (1,)):
            return
        d.frame(.65)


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


def leave_gather_list(d):
    """Wait for the menu/map. Retry only a verified, still-open daily list."""
    from quest import report_title
    close = (18,(435,78,25,25),(448,90),2,18)
    d.guarded(*close)
    retried = left_menu = False
    stable = 0
    for _ in range(8):
        if d.menu():
            if not left_menu:
                d.guarded(17,(35,793,58,24),(63,805),2,18)
                left_menu = True
            stable = 0
        elif d.home():
            return
        elif not retried and not left_menu:
            same = d.hit(18,435,78,25,25,18) and report_title(d.reader,d.last) == "日常任务"
            stable = stable + 1 if same else 0
            if stable == 2:
                d.report("采集 · 两帧确认日常任务面板仍打开，重试关闭一次")
                d.guarded(*close)
                retried = True
        d.frame(.5)
    if not d.home():
        raise Pause("采集 · 扫描结束后未确认返回地图，未派兵")


def daily_objectives(d, policy, arena=False):
    """Use the already opened daily panel for both tabs, sharing per-round attempts."""
    from dataclasses import replace
    from main_task import MainTask
    from quest import read_task
    from town_queue import queue_map
    from return_path import restore_known
    kinds = tuple(k for k in policy.main_objectives if k in ("武将","升星","讨伐","训练","建筑","居民事件") or (arena and k == "演武场"))
    if not kinds:
        return
    if "居民事件" in kinds and not d.menu():
        from resident import city_events
        from quest import ReportRetry
        task = MainTask(d.reader, d.frame, d.tap, d.stop or threading.Event(), d.log, 0, queue_map)
        try:
            if city_events(task, d):
                kinds = tuple(k for k in kinds if k != "居民事件")
                if not kinds:
                    return
        except ReportRetry as exc:
            d.report(str(exc))
            if not restore_known(d.reader, d.frame, d.tap, task.stop, d.log):
                raise
            kinds = tuple(k for k in kinds if k != "居民事件")
    tasks = d.scan("每日任务")
    if "每日任务" not in tasks or not d.menu() or not 154 <= tasks["每日任务"][0] <= 650:
        d.report("未执行 · 每日必做未确认每日任务入口")
        return
    stop = d.stop or threading.Event()
    def recover(*, wait_queue=False):
        if not restore_known(d.reader,d.frame,d.tap,stop,d.log):
            raise Pause("每日任务 · 未确认返回地图")
    main = MainTask(d.reader,d.frame,d.tap,stop,d.log,0,queue_map,recover)
    main.policy = replace(policy, main_objectives=kinds)
    d.tap(200,tasks["每日任务"][0]+40,3)
    from contextlib import closing
    with closing(sqlite3.connect(d.queue_database)) as db:
        main.build_db = db
        report = read_task(d.browser,d.reader,d.frame,d.tap,stop,d.log,main=main,
                           eligible=lambda q: False, opened=True)
    d.bandit_found = any(q.done < q.total for q in report)
    if d.bandit_found:
        d.report("每日任务 · 已发现流寇目标，出征前重新核对进度和队列")


def daily_actions(d, policy, kinds):
    """Reuse report validation, navigation and pending-action guards on daily rows."""
    from main_task import MainTask
    from town_queue import queue_map
    allowed = set(kinds).intersection(policy.main_objectives)
    if "招募" in allowed and d.recruit_complete() is True:
        d.report("免费招募 · 今日普通招募进度已满，跳过重复扫描")
        allowed.discard("招募")
    if not policy.alliance_donation_limit:
        allowed.discard("同盟捐助")
    if not allowed:
        return None
    task = MainTask(d.reader,d.frame,d.tap,d.stop or threading.Event(),d.log,0,queue_map)
    task.policy = policy

    def follow(image, candidates):
        from quest import ReportRetry
        if "招募" in allowed and d.recruit_complete() is True:
            allowed.discard("招募")
        if task.research_check:
            from research import check_progress
            check_progress(task, d.browser, image, "日常任务")
        eligible = [c for c in candidates if c[0].kind in allowed - task.tried]
        if not eligible:
            return False
        try:
            return task.follow(d.browser,image,"日常任务",eligible)
        except (ReportRetry, Pause) as error:
            # Alliance navigation uses Pause for a timed-out back button.
            # Recover only these known exits, never a payment or uncertain action.
            if isinstance(error, Pause) and str(error) not in (
                    "同盟 · 等待返回同盟首页", "同盟 · 返回后等待地图"):
                raise
            if any(k in str(error) for k in ("登录","账号","跨天","暂停","OCR","文字识别")):
                raise
            from return_path import restore_known
            d.report("日常任务 ·", error, "，尝试恢复地图后继续其他任务")
            if not restore_known(d.reader,d.frame,d.tap,task.stop,d.log):
                raise
            return True

    def reason(kind):
        if kind not in allowed:
            return "未执行，本次未启用或已达限制"
        if kind in task.tried or kind in (daily_visits() or ()):
            return "未执行，本轮已尝试"
        return "待核对同行前往"

    follow.reason = reason
    follow.check_recruit = "招募" in allowed
    follow.remaining = lambda: bool(allowed - task.tried or task.research_check)
    return follow


def daily_targets(d, selected, gather_limit, policy, inline=None):
    tasks = {}
    gaps = {}
    if (selected and gather_limit) or inline:
        d.report("日常任务 · 逐页检查已启用的任务，核实同行前往后执行" if inline else "采集 · 检查日常任务进度")
        # Each of donation, recruitment and research can invalidate one scan.
        for _ in range(4):
            tasks = d.scan("每日任务")
            check("每日任务" in tasks, "未找到每日任务")
            y = tasks["每日任务"][0]
            check(d.menu() and 154 <= y <= 650, "任务位置异常")
            d.tap(200,y+40,3)
            rows = d.daily_rows(inline, selected if gather_limit else ())
            if rows is not None:
                break
            d.frame(.5)
            check(d.home() or d.menu(), "日常任务处理后未确认地图或每日必做")
            if not selected and not inline.remaining():
                return tasks, []
        else:
            raise Pause("日常任务多次跳转，停止本次扫描")
        d.report("已检查日常任务列表")
        if not selected:
            d.report("日常任务 · 未发现其他可核实的已选任务前往行")
        for row in rows:
            if not selected or not gather_limit:
                break
            if goal := gather_goal(row):
                name = goal.resource
                if name not in selected:
                    d.report("采集 ·", name, "未勾选，跳过")
                    continue
                if reason := gather_block(d, name, policy):
                    d.report("采集 ·", name, reason)
                elif name not in gaps:
                    gaps[name] = (goal.total - goal.done) / goal.total
                    d.report("采集 ·", name, f"进度 {goal.done}/{goal.total}，返回地图后按缺口排序" if policy.gather_order == "relative_gap" else f"进度 {goal.done}/{goal.total}，按列表顺序安排")
            elif not inline and row.startswith(("同盟捐助", "完成3次普通招募")):
                d.report("日常任务 ·", row, "本次仅扫描采集")
            elif GATHER_COUNT.fullmatch(row):
                d.report("采集 ·",row,"属于次数统计，不单独派遣")
            elif row.startswith("采集") and not GATHER_ROW.fullmatch(row):
                d.report("采集 · 未识别完整任务进度，跳过该行", row)
        leave_gather_list(d)
    targets = list(gaps)
    if policy.gather_order == "relative_gap":
        targets.sort(key=gaps.get, reverse=True)
    # The budget counts dispatched teams, not unsuccessful searches.
    if selected and gather_limit:
        d.report("本轮待派遣", targets, "采集上限", gather_limit)
    return tasks, targets


