"""Free shortcuts at safe map boundaries, on the task's own thread."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import threading
import time

import cv2
import numpy as np

from game_packs.sgbh.policies.gameplay import current_rules
from game_packs.sgbh.vision.map_controls import _icon
from game_packs.sgbh.navigation.town_queue import is_drawer_open, queue_map


@dataclass
class _HomeSchedule:
    next_due: float = 0
    pending: set[str] = field(default_factory=set)
    help_points: list[tuple[int, int]] = field(default_factory=list)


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
        if policy.home_gift or policy.home_help or policy.march_gift:
            return max(0, state.next_due - time.monotonic())


def _find(im, key, box, minimum=.79):
    x,y,right,bottom = box
    area = im[y:bottom,x:right]
    sample = _icon("back" if key == "back" else "home_" + key)
    h,w = sample.shape[:2]
    _,score,_,(u,v) = cv2.minMaxLoc(cv2.matchTemplate(area,sample,cv2.TM_CCOEFF_NORMED))
    patch = area[v:v+h,u:u+w]
    if score >= minimum and patch.mean() >= .85*sample.mean():
        return x+u+w//2, y+v+h//2


def chat_back(im):
    """At startup a back arrow alone may belong to a task awaiting verification."""
    if (current_rules().home_panel_return and isinstance(im, np.ndarray)
            and im.shape == (846, 476, 3) and _find(im, "chat", (178, 0, 298, 54), .82)):
        return _find(im, "back", (8, 750, 140, 846), .84)


def _panel_exit(im):
    """Only used immediately after a home shortcut has obscured the map."""
    from game_packs.sgbh.vision.gear_icons import close_corner
    if not isinstance(im, np.ndarray) or im.shape != (846, 476, 3):
        return None
    if point := close_corner(im):
        return "右上角 ×", point
    if point := _find(im, "back", (8, 750, 140, 846), .84):
        return "左下角返回", point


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
    if _numbered_badge(im[y-33:y-11,x+5:x+33]):
        return hand


HELP_LABELS = ("同盟帮助", "同盟互助")
MEDICAL_HELP = "医疗求助"


def _hospital_help(im, reader):
    # The blue strip above the timer has a non-interactive 同盟帮助 heading.
    # Only the blue action to the right of the yellow instant finish is safe.
    b, g, r = np.median(im[792:830, 321:438], axis=(0, 1))
    if not (b > 155 and b > g > r + 45):
        return
    from game_packs.sgbh.tasks.city.healing import healing_back
    if healing_back(im) and reader.read(im, (315, 789, 128, 45), 4) in HELP_LABELS:
        return MEDICAL_HELP, (378, 811)


def _medical_shortcut(im, reader):
    # Only the town's green medicine pot above mail, not arbitrary 请求帮助 text.
    area = im[602:652, 416:471]
    hsv = cv2.cvtColor(area, cv2.COLOR_BGR2HSV)
    if (cv2.countNonZero(cv2.inRange(hsv, (35,85,80), (85,255,255))) < 120
            or cv2.countNonZero(cv2.inRange(hsv, (4,105,100), (26,255,255))) < 160):
        return
    from game_packs.sgbh.tasks.beacon.beacon import locate
    mail = locate(im, "mail_entry", (385, 655, 476, 755), .78)
    if (mail and abs(mail[0]-443) <= 10 and 678 <= mail[1] <= 709
            and _map(im) == "城内" and reader.read(im, (410, 640, 66, 25), 4) == "请求帮助"):
        return MEDICAL_HELP, (443, 630)


def scene_button(im, reader):
    """Only read lit button interiors, never queue headings or chat text."""
    hsv = cv2.cvtColor(im, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (34, 110, 125), (112, 255, 255))
    for contour in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, w, h = cv2.boundingRect(contour)
        if not (85 <= w <= 255 and 32 <= h <= 85 and 1.8 <= w/h <= 5):
            continue
        if cv2.contourArea(contour) < w*h*.78 or cv2.countNonZero(mask[y:y+h,x:x+w]) < w*h*.4:
            continue
        text = reader.read(im, (x, y, w, h), 3)
        point = x+w//2, y+h//2
        if text in HELP_LABELS and current_rules().home_help:
            from game_packs.sgbh.tasks.city.healing import healing_back
            if healing_back(im):
                if 345 <= point[0] <= 415 and 792 <= point[1] <= 829:
                    return MEDICAL_HELP, point
                continue
            return text, point
        if not current_rules().scene_free or text not in ("免费", "免費", ""):
            continue
        green = cv2.inRange(hsv[y:y+h,x:x+w], (35,125,140), (85,255,255))
        if cv2.countNonZero(green) < w*h*.5:
            continue
        if reader.read(im,(x,y,w,h),4) not in ("免费","免費"):
            continue
        from game_packs.sgbh.tasks.report.main_task import building_icon
        # The construction loop must see the free tail before it checks
        # the inventory again. It owns both the click and panel cleanup.
        if building_icon(im,"title"):
            continue
        words = [t for t,u,v in reader.labels(im) if x <= u < x+w and y <= v < y+h]
        if len(words) == 1 and words[0] in ("免费","免費"):
            return "免费", point


def handshake(im):
    from game_packs.sgbh.tasks.beacon.beacon import locate
    return help_point(im) or locate(im, "heal_hand", (234, 670, 350, 799), .87)


def construction_hand(im):
    from game_packs.sgbh.tasks.beacon.beacon import locate
    if current_rules().home_help:
        return locate(im, "build_help", (110,155,366,560), .86)


def request_construction_help(task, point):
    """The post-upgrade observation already verified the bubble twice."""
    state = _session.get()
    if state:
        if "建筑握手" in state.pending:
            return
        state.pending.add("建筑握手")
    task.log("建造 · 点击一次建筑上方同盟互助握手")
    task.click(point, 1)


def _near_help(points, point):
    return any(abs(x-point[0]) <= 12 and abs(y-point[1]) <= 12 for x,y in points)


def claim_research_help(point):
    """Share the same one-click guard with the academy's template-based fallback."""
    state = _session.get()
    if state is not None:
        if _near_help(state.help_points, point):
            return False
        state.help_points.append(point)
    return True


class MutualHelp:
    def __init__(self):
        session = _session.get()
        self.pending = session.pending if session else set()
        self.help_points = session.help_points if session else []

    def target(self, im, reader):
        policy = current_rules()
        if policy.home_help:
            if found := _hospital_help(im, reader):
                return found
            if policy.healing_help_shortcut and (found := _medical_shortcut(im, reader)):
                return found
        if found := scene_button(im, reader):
            return found
        if not current_rules().home_help:
            return
        if (point := construction_hand(im)) and _map(im) == "城内":
            return "建筑握手", point
        point = handshake(im)
        if point and _map(im):
            return "help", point

    def check(self, im, reader, capture, click, stop, log):
        from infrastructure.sampling import fresh_after
        if not isinstance(im, np.ndarray) or im.shape != (846,476,3):
            return im
        found = self.target(im, reader)
        if not found or found[0] != "免费":
            self.pending.discard("免费")
        if not found:
            keys = (MEDICAL_HELP, "help", "建筑握手")
            if (self.help_points or self.pending.intersection(keys)) and _map(im):
                self.pending.difference_update(keys)
                self.help_points.clear()
            return im
        key, point = found
        if key in self.pending or (key in HELP_LABELS and _near_help(self.help_points, point)):
            return im
        if stop.wait(.25):
            raise InterruptedError
        fresh = capture()
        if not fresh_after(im, fresh) or self.target(fresh, reader) != found:
            return fresh
        if stop.is_set():
            raise InterruptedError
        if key in HELP_LABELS:
            self.help_points.append(point)
        else:
            self.pending.add(key)
        if key == "免费":
            log("免费 · 已核实独立绿色免费按钮，点击一次")
        elif key == MEDICAL_HELP:
            log("治疗伤兵 · 点击一次同盟帮助，向盟友请求医疗帮助")
        else:
            log("同盟互助 · 点击一次" + ("绿色握手" if key == "help" else key))
        click(*point)
        if stop.wait(.8):
            raise InterruptedError
        after = capture()
        if key == MEDICAL_HELP:
            notice = reader.read(after, (30, 130, 416, 140), 3)
            if "提供医疗帮助" in notice or "发送了帮助请求" in notice:
                log("治疗伤兵 · 已核实收到医疗帮助或请求发送提示")
            elif reader.read(after, (315, 789, 128, 45), 4) == "加速":
                log("治疗伤兵 · 已核实同盟帮助切换为加速，不点加速")
            else:
                log("治疗伤兵 · 医疗求助已点击，反馈未确认，不重复点击")
        return after


def _numbered_badge(badge):
    red = cv2.inRange(badge,(0,0,159),(98,95,255))
    for contour in cv2.findContours(red,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]:
        u,v,w,h = cv2.boundingRect(contour)
        if not (11 <= w <= 27 and 11 <= h <= 19 and cv2.contourArea(contour) >= 90):
            continue
        inside = badge[v+2:v+h-2,u+2:u+w-2]
        white = cv2.inRange(inside,(140,155,205),(255,255,255))
        if cv2.countNonZero(white) >= 6 and np.count_nonzero(white.any(axis=1)) >= 4:
            return True
    return False


def march_gift_point(im):
    """Only the numbered gift immediately to the right of the 行军 header."""
    if not isinstance(im, np.ndarray) or im.shape != (846, 476, 3):
        return
    gift = _find(im, "march_gift", (155, 160, 230, 275), .84)
    if not gift:
        return
    x, y = gift
    # Distance markers can partly cover the text. Verify the header and its
    # alignment without depending on the occupied slots or the badge value.
    header = _find(im, "march", (0, y-18, 100, y+19), .57)
    if header and abs(header[1]-y) <= 3 and 141 <= x-header[0] <= 149:
        if _numbered_badge(im[y-25:y-1, x:x+29]):
            return gift


def loot_cross(im):
    """Only a lit 战利品 panel may provide a claim button."""
    from game_packs.sgbh.tasks.beacon.beacon import locate
    title = _find(im, "loot_title", (140, 0, 336, 332), .77)
    if not title:
        return
    y = title[1]
    cross = locate(im, "allytask_cross", (405, max(0,y-24), 475, y+24), .76)
    if not cross or abs(cross[1]-y) > 6:
        return
    return cross


def loot_panel(im, *, close_only=False):
    cross = loot_cross(im)
    if not cross:
        return
    if close_only:
        return "关闭", cross
    y = cross[1]
    mask = cv2.inRange(cv2.cvtColor(im, cv2.COLOR_BGR2HSV), (30,94,105), (85,255,255))
    buttons = []
    for x,v,w,h,area in cv2.connectedComponentsWithStats(mask)[2].tolist():
        if (v > y+90 and v+h < 811 and 65 <= w <= 260 and 28 <= h <= 65
                and area > .53*w*h and (x > 290 or abs(x+w//2-238) < 26)):
            buttons.append((x,v,w,h))
    if buttons:
        from contextlib import closing
        from game_packs.sgbh.tasks.daily.daily import Reader
        single = None
        with closing(Reader()) as reader:
            for x,v,w,h in sorted(buttons, key=lambda box:-box[2]):
                point = x+w//2, v+h//2
                if w >= 79 and _find(im, "loot_all", (x,v,x+w,v+h), .77):
                    return "一键领取", point
                for scale in (3,4):
                    label = reader.read(im, (x,v,w,h), scale)
                    if label == "一键领取":
                        return label, point
                    if label == "领取":
                        single = single or (label, point)
                        break
        if single:
            return single
    return "关闭", cross


def collect_loot(image, refresh, click, log):
    """Finish the gift interaction before generic map recovery can close it."""
    from game_packs.sgbh.tasks.beacon.beacon import reward_continue
    submitted = received = False
    previous = None
    timeout = current_rules().march_loot_wait_seconds
    deadline = time.monotonic() + timeout
    # Wait for each transition independently. A stale dialog never permits a second claim.
    for attempt in range(64):
        more = reward_continue(image)
        action = ("继续", more) if more else loot_panel(image, close_only=received)
        expired = time.monotonic() >= deadline
        if not action:
            if _map(image) and (attempt >= 2 or not march_gift_point(image)):
                break
        elif previous == action:
            name, point = action
            if name == "继续" and not received:
                log("行军 · 已确认获得奖励，点击继续")
                received = True
            elif name in ("领取", "一键领取") and not submitted and not received:
                log(f"战利品 · 点击{name}")
                submitted = True
            elif name == "关闭" and (received or expired or not submitted and attempt >= 3):
                image = click(point)
                break
            else:
                if expired:
                    break
                image = refresh()
                continue
            image = click(point)
            previous = None
            deadline = time.monotonic() + timeout
            continue
        if expired:
            break
        previous = action
        image = refresh()
    if submitted and not received:
        log("战利品 · 未确认获得奖励，本轮不重复领取")
    return image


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
    if "help" in pending and not handshake(im):
        pending.discard("help")
    if "march" in pending and not march_gift_point(im):
        pending.discard("march")


def check_home(im, frame, tap, stop, log, *, entry=False):
    """Consume a due check only on a safe map. Never navigate out of a task."""
    state = _session.get()
    if state is None:
        return on_entry(im, frame, tap, stop, log) if entry else im
    policy = current_rules()
    if not (policy.home_gift or policy.home_help or policy.march_gift):
        return im
    if stop.is_set():
        raise InterruptedError
    now = time.monotonic()
    if now < state.next_due:
        # A delayed reward can cover the next task even before the next tick.
        if (entry or "gift" in state.pending) and policy.home_gift and gift_result(im):
            return on_entry(im, frame, tap, stop, log, timed=False)
        if state.pending and _map(im):
            _clear_missing(state.pending, im)
        if policy.march_gift and "march" not in state.pending and march_gift_point(im):
            return on_entry(im, frame, tap, stop, log, timed=False)
        return im
    if not _map(im) and not (policy.home_gift and gift_result(im)):
        return im
    if state.next_due:
        log("主页 · 定时检查已启用的礼物和互助入口")
    # Coalesce missed ticks. Record before input so a retry cannot replay a click.
    state.next_due = now + policy.home_recheck_seconds
    return on_entry(im, frame, tap, stop, log)


def on_entry(im, frame, tap, stop, log, *, timed=True, on_reward=None):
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
        from game_packs.sgbh.tasks.report.quest import welcome
        nonlocal im
        point = locate(im)
        if not point:
            pending.discard(key)
            return
        if key in pending:
            return
        location = _map(im)
        for _ in range(3 if key == "gift" else 1):
            im = refresh()
            if welcome(im):
                # Discard the target before returning from an intervening popup.
                im = wait_map(im)
                return
            if not location or _map(im) != location:
                return
            current = locate(im)
            if current == point:
                pending.add(key)
                return point
            if not current or key != "gift":
                return
            # A moving gift must settle at the same spot on two fresh frames.
            point = current

    def wait_map(image, *, awaiting_gift=False):
        from game_packs.sgbh.tasks.report.quest import control, welcome
        claimed = False
        used = set()
        previous = None
        for attempt in range(10):
            if _map(image):
                return image
            prize = gift_result(image)
            if awaiting_gift and prize:
                return image
            if attempt == 9:
                break
            offline = welcome(image)
            if not claimed and offline:
                previous = None
                point = control(image, "欢迎")
                image = refresh()
                if point and welcome(image) and control(image, "欢迎")==point:
                    claimed = True
                    log("主页 · 领取延迟出现的欢迎回家收益，不重复点击原入口")
                    image = click(point)
                continue
            # A shortcut can open chat or a popup above it. Only act on
            # consecutive matching controls, once per type, never on a map.
            current = _panel_exit(image) if policy.home_panel_return and not (prize or offline) else None
            if (current and previous and previous[0] == current[0] and current[0] not in used
                    and max(abs(a-b) for a,b in zip(previous[1], current[1])) <= 3):
                kind, point = current
                used.add(kind)
                previous = None
                log(f"主页 · 快捷操作后出现面板，点击{kind}，不重复点原入口")
                image = click(point)
                continue
            previous = current
            image = refresh()
        from browser_connection import PageLoading
        raise PageLoading("主页快捷操作后尚未返回地图，暂不重复点击")

    if policy.home_gift:
        if timed and not prompt and (point := verify("gift",gift_point)):
            log("居民献礼 · 领取爱心下方的黄色礼物")
            im = click(point)
            for _ in range(5):
                if gift_result(im):
                    break
                im = refresh()
            prompt = gift_result(im)
            if not prompt:
                im = wait_map(im, awaiting_gift=True)
                if not gift_result(im):
                    log("居民献礼 · 宝箱奖励结果不明，不重复领取")
        elif timed and not prompt and on_reward is not None:
            if "gift" in pending:
                log("居民献礼 · 礼盒仍在，不重复点击")
            elif not gift_result(im):
                log("居民献礼 · 暂无可核实的新礼盒")
        if prompt := gift_result(im):
            pending.add("gift")
            # Animation can briefly hide a marker. Require two consecutive
            # full matches, and never replay either tap while waiting.
            for _ in range(5):
                im = refresh()
                current = gift_result(im)
                if current and current == prompt:
                    if on_reward:
                        on_reward(im)
                    log("居民献礼 · 已确认宝箱奖励，点击继续")
                    im = click(current)
                    break
                prompt = current
                if not current and _map(im):
                    log("居民献礼 · 奖励界面消失，结果不明，不重复领取")
                    break
            else:
                log("居民献礼 · 奖励界面持续变化，结果不明，不点击继续")
            im = wait_map(im)
    if timed and policy.home_help and _map(im) and (point := verify("help",help_point)):
        log("主页 · 点击一次带数字的同盟互助握手")
        im = wait_map(click(point))
    if policy.march_gift and _map(im) and (point := verify("march", march_gift_point)):
        log("行军 · 打开带数字角标的战利品礼盒")
        im = wait_map(collect_loot(click(point), refresh, click, log))
        if march_gift_point(im):
            log("行军 · 礼盒角标仍在，暂不重复点击")
    elif not timed and policy.march_gift and _map(im):
        log("行军 · 暂无可核实的新礼盒")
    if pending and _map(im):
        _clear_missing(pending, im)
    return im


def daily_entry(d):
    if getattr(d.browser,"mode",None) == "background":
        d.last = check_home(d.last, d.frame, d.tap, d.stop or threading.Event(), d.log, entry=True)
