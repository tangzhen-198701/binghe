"""Execute verified report objectives and compare arena counters after a match."""
from contextlib import closing
import re
import time
from collections import Counter

import cv2
import numpy as np

from infrastructure.ocr import text_pixels
from game_packs.sgbh.tasks.daily.daily import Daily, daily_visits, gather_block
from game_packs.sgbh.policies.cultivation import load_preferences
from game_packs.sgbh.tasks.hero import hero_training as training
from game_packs.sgbh.policies.gameplay import current_rules
from game_packs.sgbh.tasks.report.quest import ReportRetry, control, exit_city, match_icon, reference, report_map, report_title, task_control
from game_packs.sgbh.tasks.report.report_goals import parse_goal, visible_progress


def visit_key(goal):
    if goal.kind == "武器":
        from game_packs.sgbh.tasks.hero.hero_plan import active, MODE_LABELS
        if active() is not None:
            return MODE_LABELS[goal.equipment_mode]
    return goal.camp if goal.kind == "训练" else goal.kind


def cultivation_skip(goal):
    from game_packs.sgbh.tasks.hero.hero_plan import active, MODE_LABELS
    turn = active()
    if turn is None:
        return "分阶升星需要账号培养方案" if goal.star_stage else None
    if turn.blocked:
        return "武将培养已暂停"
    mode, resource = ("star","碎片") if goal.kind == "升星" else ("level","经验")
    if not turn.plan["version"] or not turn.plan[mode]:
        return f"{MODE_LABELS[mode]}顺序为空，保留{resource}"
    if mode in turn.used:
        return MODE_LABELS[mode] + "本轮已检查"


def equipment_skip(task, goal):
    from game_packs.sgbh.tasks.hero.hero_plan import active, MODE_LABELS
    if not task.preferences.allow_equipment_fodder:
        return "培养偏好已禁用装备材料"
    mode = goal.equipment_mode
    label = MODE_LABELS[mode]
    if not getattr(task.policy, "allow_equipment_" + mode):
        return label + "已禁用"
    turn = active()
    if turn is not None:
        if turn.blocked:
            return "武将培养已暂停"
        if not turn.plan["version"] or not turn.plan[mode]:
            return label + "顺序为空，保留装备材料"
        if mode in turn.used:
            return label + "本轮已检查"


def task_source(title, y):
    return "支线任务" if title == "主线任务" and y != 216 else title


def icon(image, key):
    return match_icon(image, reference("main_"+key), .83, (1, .96, 1.04, .9, 1.1))


def objective(text):
    text = re.sub("[一—–－]", "-", text)
    if re.search(r"讨伐通过\d+-\d+关", text):
        return "讨伐"
    if training.level_goal(text):
        return "武将"
    if re.search(r"(火炉|房子|铁矿|煤矿|仓库|大殿|主城|城墙|兵营|农田|伐木场|民居|校场|学院|医馆|建筑|太守府|城镇|厨房|伐木厂|研究所|猎人小屋|居民房|军营|书院|驿站|使节馆舍|使节行馆|都督府|军医所).*(达到|提升|升级|升至).*\d+级", text):
        return "建筑"


def power(reader, image, point, left):
    x, y = point
    x += 11 if left else -83
    if x < 0 or y < 13 or x+72 > image.shape[1]:
        return None
    patch = image[y-13:y+12, x:x+72]
    # Check punctuation independently: OCR often drops the decimal before 万.
    binary = (patch.min(axis=2) > 155).astype(np.uint8)
    parts = cv2.connectedComponentsWithStats(binary)[2][1:]
    digits = sorted(a for a,b,w,h,size in parts if 9 <= h <= 17 and 2 <= w <= 12)
    dots = [a for a,b,w,h,size in parts if 1 <= w <= 4 and h <= 4 and 14 <= b <= 20]
    if len(digits) < 2:
        return None
    # 249万 has no decimal glyph. Require continuous digit spacing and a
    # separate 万 glyph so a faint/missing dot cannot multiply power by ten.
    whole = (not dots and all(7 <= b-a <= 12 for a,b in zip(digits,digits[1:]))
             and any(13 <= w <= 20 and 13 <= h <= 20 and 8 <= a-digits[-1] <= 15
                     for a,b,w,h,size in parts))
    if not whole and (len(dots) != 1 or not digits[-2] < dots[0] < digits[-1]):
        return None
    trim = max(0, int(digits[0])-7) if whole else 0
    votes = Counter()
    for scale, threshold in [(3,None), (4,None), (5,145), (4,175)]:
        raw = reader.read(image, (x+trim,y-13,72-trim,25), scale, threshold)
        if re.fullmatch(r"[1-9]\d{1,3}万" if whole else r"\d{1,4}[.·]?\d万", raw):
            number = re.sub(r"\D", "", raw)
            if len(number) == len(digits):
                votes[int(number)*(10000 if whole else 1000)] += 1
    if votes and votes.most_common(1)[0][1] >= 3:
        return votes.most_common(1)[0][0]


def powers(reader, image):
    a, b = icon(image, "left"), icon(image, "right")
    if a and b and a[0] < b[0] and abs(a[1]-b[1]) < 8:
        return power(reader,image,a,True), power(reader,image,b,False)
    return None, None


def allowed(own, enemy, limit=None):
    if limit is None:
        limit = current_rules().campaign_deficit_limit
    return (type(own) is int and own > 0 and type(enemy) is int and enemy > 0
            and enemy - own <= limit)


def label(lines, pattern):
    hits = [(x,y) for text,x,y in lines if re.fullmatch(pattern,text)]
    return hits[0] if len(hits) == 1 else None


def enabled(image, point):
    x,y = point
    area = image[max(0,y-14):y+15, max(0,x-64):x+65]
    hsv = cv2.cvtColor(area,cv2.COLOR_BGR2HSV)
    return np.mean(cv2.inRange(hsv,(32,105,95),(110,255,255)) > 0) > .35


def building_icon(image, key):
    if key == "speed":
        # The tutorial hand obscures 速 and its pulsing halo changes the button edges.
        glyph = reference("build_speed_text")[:,:30]
        point = match_icon(cv2.cvtColor(image,cv2.COLOR_BGR2GRAY),
                           cv2.cvtColor(glyph,cv2.COLOR_BGR2GRAY),.87,(1,.96,1.04))
        if point:
            x,y = point[0]+14,point[1]
            if 100 <= x <= image.shape[1]-100 and 17 <= y <= image.shape[0]-17:
                band = cv2.cvtColor(image[y-17:y+17,x-100:x+100],cv2.COLOR_BGR2HSV)
                yellow = cv2.inRange(band,(12,90,150),(37,255,255))
                if all(np.mean(edge>0)>.52 for edge in (yellow[:,:35],yellow[:,-35:])):
                    return x,y
        return match_icon(image,reference("build_speed_plain"),.88,(1,.97,1.03))
    if key == "arrow":
        point = match_icon(image,reference("build_up"),.87,(1,.97,1.03))
        if point:
            return point
    template = reference("build_"+key)
    if key == "gold":
        template = template[:26]  # 元宝价格随剩余时间改变
    if key == "building":
        template = template[:22]  # 耗时下方的生产秒数会变
    return match_icon(image,template,.86,(1,.97,1.03))


def clock_digits(reader, band):
    """Isolate the white clock strokes from the green bar, retaining all six digits."""
    votes = Counter()

    def vote(mask, scale):
        raw = reader.read(mask,(0,0,mask.shape[1],mask.shape[0]),scale)
        if re.fullmatch(r"[0-9]{2}[:.,]?[0-5][0-9][:.,]?[0-5][0-9]",raw):
            votes[re.sub(r"[^0-9]","",raw)] += 1

    channel = band.min(axis=2)
    for threshold in (130,160):
        mask = np.where(channel > threshold,0,255).astype(np.uint8)
        for scale in (4,5):
            vote(cv2.resize(mask,(112*scale,26*scale),interpolation=cv2.INTER_CUBIC),1)
    if not votes or max(votes.values()) < 2:
        # Thin strokes sometimes disappear at the edge of a digit. Try a padded crop.
        dy = max(1,round(channel.shape[0]/26))
        dx = round(channel.shape[1]*10/112)
        for threshold in (160,170,130,150):
            mask = np.where(channel[dy:-dy,dx:] > threshold,0,255).astype(np.uint8)
            enlarged = cv2.resize(mask,(510,120))
            vote(np.pad(enlarged,25,constant_values=255),1)
    if channel.shape[0] > 26 and (not votes or max(votes.values()) < 2):
        # Preserve the native stroke width when the fixed-size masks lose narrow digits.
        for threshold in (115,175):
            mask = np.where(channel > threshold,0,255).astype(np.uint8)
            for scale in (2,3,4):
                vote(mask,scale)
    if len(votes)==1 and max(votes.values())>=2:
        return next(iter(votes))


def build_timer(reader, image, title):
    from game_packs.sgbh.tasks.city.speedups import remaining_seconds
    x,y = title
    if x < 56 or y+73 > len(image) or x+56 > image.shape[1]:
        return None
    # Read only the construction progress bar, never the selected item's duration.
    values = [reader.read(image,(x-56,y+47,112,26),scale) for scale in (3,4,5)]
    votes = Counter(remaining_seconds([(value,0,0)]) for value in values)
    value, count = votes.most_common(1)[0]
    if value is not None and count >= 2:
        return value
    narrow = [reader.read(image,(x-18,y+49,60,22),scale) for scale in (3,4)]
    if narrow[0] == narrow[1] and re.fullmatch(r"\d{2}[:.]\d{2}[:.]\d{2}", narrow[0]):
        value = remaining_seconds([(narrow[0],0,0)])
        if value is not None and all(v is None or v == value for v in votes):
            return value
    digits = clock_digits(reader,text_pixels(image,(x-56,y+47,112,26)))
    if digits:
        value = remaining_seconds([(f"{digits[:2]}:{digits[2:4]}:{digits[4:]}",0,0)])
        if all(v is None or v == value for v in votes):
            return value
        return None
    native = getattr(image,"source_pixels",None)
    if native is not None and native.shape[1] < 476:
        # Small-window white clock strokes become readable on a binary crop.
        reads = [reader.read(image,(x-30,y+47,70,26),s,175) for s in (3,4,5)]
        valid = [remaining_seconds([(v,0,0)]) for v in reads]
        valid = [v for v in valid if v is not None]
        if len(valid) >= 2 and len(set(valid)) == 1 and all(v is None or v == valid[0] for v in votes):
            return valid[0]


def selected(image,item):
    # Match all four brackets around this tile, independent of its icon and count.
    x,y = item.point
    sample = reference("build_selection")
    for ix,iy,dx,dy in ((0,0,-38,-38),(76,0,38,-38),(0,75,-38,37),(76,75,38,37)):
        cx,cy = x+dx,y+dy
        area = image[max(0,cy-16):cy+16,max(0,cx-16):cx+16]
        if not match_icon(area,sample[iy:iy+18,ix:ix+18],.76,(1,.95,1.05,17/18)):
            return False
    return True


def selected_count(reader, image, use, minutes, limit, *, single=False, labels=()):
    """Read the slider's 总时间 and require an exact match to the selected stack."""
    from game_packs.sgbh.tasks.city.speedups import remaining_seconds
    x,y = use
    if x+179 > image.shape[1] or y < 123 or limit < 1:
        return None
    count = None
    votes = 0
    for scale,dy,height in ((3,123,27),(4,123,27),(5,122,24),(3,122,24)):
        if not single:
            raw = reader.read(image,(x+107,y-87,72,37),scale)
            if not raw and labels:
                # Single digits can disappear in a tightly cropped OCR pass.
                nearby = [t for t,cx,cy in labels if abs(cx-x-143)<28 and abs(cy-y+68)<16]
                if len(nearby) == 1:
                    raw = nearby[0]
            if not raw:
                from game_packs.sgbh.tasks.city.speedups import slider_digit
                crop = image[y-87:y-50,x+107:x+179]
                digit = slider_digit(crop)
                if digit is None and minutes == 1 and building_icon(image,"title"):
                    from game_packs.sgbh.tasks.city.speedups import slider_pair
                    digit = slider_pair(crop)
                native = getattr(image,"source_pixels",None)
                if digit is None and native is not None and native.shape[1] < 476:
                    scaled = cv2.resize(native,(476,846))
                    digit = slider_digit(scaled[y-87:y-50,x+107:x+179])
                raw = str(digit or "")
            if not re.fullmatch(r"[1-9]\d{0,3}",raw) or int(raw)>limit:
                return None
            if count is not None and count != int(raw):
                return None
            count = int(raw)
        else:
            count = 1
        duration = reader.read(image,(x-2,y-dy,74,height),scale)
        seconds = remaining_seconds([(duration,0,0)])
        if seconds is None and duration.startswith(("》",".","·")):
            # The clock rim can leak into the left margin. Read the entire
            # time again without it, still requiring two exact agreements.
            duration = reader.read(image,(x,y-dy,74,height),scale)
            seconds = remaining_seconds([(duration,0,0)])
        if seconds is None:
            continue
        if seconds != count*minutes*60:
            return None
        votes += 1
        if votes == 2:
            return count
    if count and minutes == 60 and isinstance(image, np.ndarray) and building_icon(image,"title"):
        # A pair of adjacent zeros may merge in the small green total.
        # Require the whole HH:MM:SS twice, never infer duration from the slider.
        for box, threshold in (((x-2,y-123,74,27),145), ((x-1,y-124,80,28),146)):
            raw = reader.read(image,box,2,threshold)
            if remaining_seconds([(raw,0,0)]) != count*3600:
                return None
        return count


def safe_use(image,item,reader,limit,*,category="build",labels=()):
    if category not in ("build","research","all","troop") or item.kind != category or not selected(image,item):
        return None
    use = building_icon(image,"use")
    gold = building_icon(image,"gold")
    total = building_icon(image,"total")
    if category == "research" and use and not gold:
        # On the HD research panel the five-digit price touches the heading.
        # Cross-check the yellow button against both OCR and its template.
        heading = label(labels, "立刻完成")
        action = label(labels, "使用")
        if heading and action and label(labels, "科研加速"):
            candidate = match_icon(image, reference("build_gold")[:26], .84, (1,))
            if (candidate and abs(candidate[0]-heading[0]) < 5 and abs(candidate[1]-heading[1]) < 5
                    and abs(action[0]-use[0]) < 5 and abs(action[1]-use[1]) < 5):
                gold = candidate
    if not (use and gold and total):
        return None
    if (use[0]-gold[0]>120 and abs(use[1]-gold[1])<24 and
            abs(total[0]-use[0]+37)<15 and 95 <= use[1]-total[1] <= 130 and
            item.point[1] < total[1] and enabled(image,use)):
        one = building_icon(image,"one")
        single = bool(one and abs(one[0]-use[0]-142)<20 and abs(one[1]-use[1]+69)<18)
        count = selected_count(reader,image,use,item.minutes,limit,single=single,labels=labels)
        if count:
            return use,count


def maximum_minutes(image, use):
    # At the free boundary the + button to the right of the slider turns grey.
    x,y = use
    patch = image[y-86:y-51,x+64:x+99]
    if patch.shape[:2] != (35,35):
        return False
    hsv = cv2.cvtColor(patch,cv2.COLOR_BGR2HSV)
    return np.mean(cv2.inRange(hsv,(0,0,98),(179,45,255))>0) > .60


def free_button(reader, image):
    """Restrict free actions to the action row of a construction screen."""
    title = building_icon(image,"title")
    progress = None if title else (building_icon(image,"progress") or building_icon(image,"building"))
    if not (title or progress):
        return None
    pattern = r"免费(?:加速|完成|升级|建造)?"
    labels = reader.labels(image)
    for text,x,y in labels:
        if not re.fullmatch(pattern,text.replace("免費","免费")):
            continue
        if title and not 350 <= y-title[1] <= 430:
            continue
        if progress and y <= progress[1]+40:
            continue
        gold = building_icon(image,"gold")
        if gold and abs(x-gold[0])<80 and abs(y-gold[1])<55:
            continue
        if x < 65 or x+65 > image.shape[1] or y < 25 or y+25 > len(image):
            continue
        if any(abs(px-x)<66 and abs(py-y)<26 and re.search(r"\d",word) for word,px,py in labels):
            continue
        area = image[y-25:y+25,x-65:x+65]
        hsv = cv2.cvtColor(area,cv2.COLOR_BGR2HSV)
        if np.mean(cv2.inRange(hsv,(8,85,110),(118,255,255))>0) < .30:
            continue
        if all(re.fullmatch(pattern,reader.read(image,(x-65,y-25,130,50),scale).replace("免費","免费"))
               for scale in (3,4)):
            return x,y


class MainTask:
    def __init__(self, reader, frame, tap, stop, log, reserve, is_map, recover_map=None):
        self.policy = current_rules()
        self.preferences = load_preferences() if {"武将", "武器", "升星"}.intersection(self.policy.main_objectives) else None
        self.priority = self.preferences.priority if {"武将","升星"}.intersection(self.policy.main_objectives) else ()
        self.tried = set()
        self.shared_skips = set()
        self.gather_tried = set()
        self.gather_pending = set()
        self.gather_sent = 0
        self.construction_checked = False
        self.city_zoomed_out = False
        self.arena_check = None
        self.research_check = None
        self.reader, self.tap = reader, tap
        self.stop, self.log, self.is_map = stop, log, is_map
        self.reserve = max(reserve, self.policy.build_speed_reserve_minutes)
        self.attempted = False
        self.retry_target = None
        self.recover_map = recover_map
        self.last_image = None
        self.capture = frame
        self.free_clicked = False
        self.build_target = None
        self.build_close_only = False
        self.build_db = None
        self.phone = None

    def frame(self):
        self.last_image = self.capture()
        return self.last_image

    def click(self, point, delay=2):
        if self.stop.is_set():
            raise InterruptedError
        if isinstance(self.last_image, np.ndarray):
            x,y = point
            nearby = self.last_image[max(0,y-75):y+75,max(0,x-160):x+160]
            gold = building_icon(nearby,"gold")
            if gold and abs(gold[0]-min(x,160))<80 and abs(gold[1]-min(y,75))<55:
                raise RuntimeError("已拦截立刻完成区域的点击，保护元宝")
        from game_packs.sgbh.vision.task_guides import near_target
        if getattr(self.tap,"__func__",None) is not getattr(Daily,"tap",None) and near_target(self.last_image,point):
            self.log("手势 · 与本次已核实的目标控件一致")
        self.tap(*point, delay)

    def attempt(self, image):
        if self.attempted:
            return False
        self.attempted = True
        self.last_image = image
        # The gold pinned row sits between the main and secondary section headings.
        lines = self.reader.labels(image)
        headers = [y for t,x,y in lines if t=="主线任务"]
        bottom = label(lines, "支线任务")
        if not bottom and len(headers) >= 2:
            bottom = label(lines, "支线仔务")
        if not headers or not bottom:
            return False
        top = max((y for y in headers if y < bottom[1]), default=0)
        if not top or not 80 < bottom[1]-top < 200:
            return False
        row = image[top:bottom[1]]
        text = self.reader.read(image,(0,top,row.shape[1],row.shape[0]//2))
        if (not objective(text) and re.search("达到|升级",text)
                and row.shape[1] == 476 and not parse_goal(text)):
            # Small report rows can merge the level suffix with the counter.
            readings = []
            for scale in (2,5):
                raw = self.reader.read(image,(0,top,476,len(row)//2),scale).replace("倉","仓")
                raw = re.sub(r"等达到", "等级达到", raw)
                if objective(raw) == "建筑" and re.search(r"(\d+)级\d+/\1$",raw):
                    readings.append(raw)
            if len(readings) == 2 and readings[0] == readings[1]:
                text = readings[0]
        if (progress := visible_progress(text)) and progress[0] >= progress[1]:
            self.log("主线首项进度已达标或异常，继续扫描任务")
            return False
        kind = objective(text)
        if kind and kind not in self.policy.main_objectives:
            self.log(f"玩法规则已跳过主线{kind}，继续扫描任务")
            return False
        target = text.split("/")[0].rstrip("0123456789")
        if self.retry_target and (kind != "建筑" or target != self.retry_target):
            self.log("主线首项已变化，取消重试")
            return False
        if kind == "讨伐":
            # Require the progress counters and the same 前往 on two frames.
            return False
        if kind:
            point = icon(row,"go") or match_icon(row, reference("tab_go"), .85)
            if not point and kind == "建筑":
                from game_packs.sgbh.vision.visual_controls import match
                found = match(row, reference("tab_go"), (320,0,476,len(row)), .89)
                if found:
                    point = found.center
            if not point:
                self.log("主线首项未确认前往，继续扫描任务")
                return False
            point = point[0], point[1]+top
            self.log(f"本轮目标 · {kind} · 主线前往")
            self.log(f"主线首项 · {text}")
        elif parse_goal(text):
            # Pinned arena/equipment tasks use the same row checks as scrolled rows.
            return False
        else:
            side = "武将" in self.policy.main_objectives and (self.policy.hero_level_first or self.priority) and training.first_side_goal(self.reader, image, lines, bottom[1])
            if not side:
                self.log("未匹配可执行的首项，继续扫描任务")
                return False
            text, point = side
            kind = "武将"
            self.log(f"本轮目标 · {kind} · 支线前往")
            self.log(f"支线首项 · {text}")
        if kind == "建筑" and daily_visits() is not None:
            key = ("建筑",target)
            if key in daily_visits() and not self.retry_target:
                self.log(f"建造 · {target}本轮已尝试，跳过重复前往")
                return False
            daily_visits().add(key)
        if kind == "武将" and daily_visits() is not None:
            if kind in daily_visits():
                return False
            daily_visits().add(kind)
        self.tried.add(kind)
        self.click(point, 3)
        if kind == "武将":
            self.hero(*training.level_goal(text))
        else:
            # Only navigation failures can be replayed, never a submitted use.
            self.build_target = target
            missed = self.build() == "missed"
            self.leave(building=True)
            if missed and self.retry_target is None:
                self.retry_target = target
                self.attempted = False
                self.log("未定位到建筑操作，返回任务奏报重新点击前往一次")
            elif missed:
                self.log("重新前往仍未成功，跳过本项，继续其他任务")
            return True
        self.leave()
        return True

    def arena_reward(self, image, title, y):
        """A claim can remove the completed row before the next regular scan."""
        if not self.arena_check:
            return
        from game_packs.sgbh.tasks.report.quest import task_strips
        source, before, _ = self.arena_check
        for box, by, scales in task_strips(image):
            if abs(y-by) > 12 or source != task_source(title, by):
                continue
            for scale in scales:
                goal = parse_goal(self.reader.read(image, box, scale), completed_arena=True)
                if (goal and goal.title == before.title and goal.total == before.total
                        and goal.done == goal.total):
                    self.log(f"演武场 · {goal.title} {before.done} → {goal.done}/{goal.total}，已完成")
                    self.arena_check = None
                    return

    def follow(self, phone, image, title, candidates, *, on_decision=None):
        """The list may have moved. Require matching text and button on a fresh frame."""
        def button(frame, y):
            try:
                x, by = task_control(frame, "go", y)
            except ReportRetry:
                return
            if 350 < x < 450 and abs(by-y) <= 12 and by <= 690:
                from game_packs.sgbh.vision.task_guides import near_target
                if (any(self.reader.read(frame, (x-28,by-14,56,28), s) == "前往" for s in (3,4,5))
                        or near_target(frame,(x,by),28)):
                    return x, by

        if self.policy.gather_order == "relative_gap":
            # Sort only the gathering rows. Keep unrelated objectives in their slots.
            resources = iter(sorted((c for c in candidates if c[0].kind == "采集"),
                                    key=lambda c: c[0].done / c[0].total))
            candidates = [next(resources) if c[0].kind == "采集" else c for c in candidates]
        for goal, box, y, scale in candidates:
            kind = goal.kind
            visit = visit_key(goal)
            source = task_source(title, y)
            if kind == "武器" and goal.quality == "传奇" and goal.title.endswith("装备"):
                self.log(f"未执行 · {goal.title} · 跳过传奇装备持有任务")
                continue
            if kind in ("招募", "同盟捐助", "武将", "升星", "讨伐", "训练", "居民事件", "科研"):
                if kind in ("招募", "同盟捐助", "居民事件") and source != "日常任务":
                    continue
                if daily_visits() is not None and visit in daily_visits():
                    if kind not in self.tried and kind not in self.shared_skips:
                        self.log(f"{kind} · 本轮已尝试，跳过重复前往")
                        self.shared_skips.add(kind)
                    continue
            if kind == "训练" and (not self.policy.train_troops or self.build_db is None):
                self.log("未执行 · 训练 · 训兵开关关闭或缺少兵营记录库")
                continue
            if kind == "同盟捐助" and not self.policy.alliance_donation_limit:
                continue
            checking = kind == "演武场" and self.arena_check is not None
            if kind not in self.policy.main_objectives or (visit in self.tried and not checking):
                continue
            if checking:
                previous_source, before, retried = self.arena_check
                if (source, goal.title, goal.total) != (previous_source, before.title, before.total):
                    continue
            if kind == "武器" and (reason := equipment_skip(self, goal)):
                self.log("未执行 · 武器 · " + reason)
                continue
            if kind in ("武将","升星") and (reason := cultivation_skip(goal)):
                self.log(f"未执行 · {kind} · {goal.title} · {reason}")
                continue
            if kind == "采集" and (goal.resource in self.gather_tried
                                  or self.gather_sent >= self.policy.gather_limit):
                continue
            if y == 216 and title != "主线任务":
                continue
            point = button(image, y)
            if not point:
                self.log(f"未执行 · {kind} · {goal.title} 未找到同行前往按钮")
                if on_decision:
                    on_decision(goal,y,"未执行，未核实同行前往按钮")
                continue
            fresh = self.frame()
            if (report_title(self.reader, fresh) != title
                    or parse_goal(self.reader.read(fresh, box, scale)) != goal
                    or button(fresh, y) != point):
                self.log(f"{kind} · 任务行或前往按钮已变化，跳过")
                if on_decision:
                    on_decision(goal,y,"未执行，点击前任务行或前往按钮已变化")
                return False
            if checking:
                self.arena_check = None
                self.log(f"演武场 · {goal.title} 进度 {before.done} → {goal.done}/{goal.total}")
                if goal.done != before.done or retried:
                    if on_decision:
                        on_decision(goal,y,"已复核演武场进度，本轮不再挑战")
                    continue
            self.log(f"本轮目标 · {kind} · 核对任务行")
            self.log(f"{source} · {goal.title} {goal.done}/{goal.total}")
            if kind == "采集":
                self.gather_tried.add(goal.resource)
                daily = Daily(phone, self.reader, stop=self.stop, log=self.log)
                with closing(daily.db):
                    if reason := gather_block(daily, goal.resource, self.policy):
                        self.log(f"采集 · {goal.resource} {reason}")
                        if on_decision:
                            on_decision(goal,y,f"未执行，{reason}")
                        continue
                    if on_decision:
                        on_decision(goal,y,"已核实同行前往，开始尝试，结果见动作日志")
                    self.click(point, 3)
                    sent = daily.report_gather(goal.resource, self.recover_map)
                    if sent is True:
                        self.gather_sent += 1
                    elif sent is None:
                        self.tried.add(kind)
                        if daily.has_pending(goal.resource):
                            self.gather_pending.add(goal.resource)
                            self.gather_sent += 1
                            from game_packs.sgbh.tasks.report.quest import available_world_march
                            count = (available_world_march(daily.reader,daily.frame)
                                     if self.policy.gather_continue_after_pending
                                     and self.gather_sent < self.policy.gather_limit else None)
                            if count:
                                from game_packs.sgbh.tasks.daily.daily import gather_slot_available
                                gather_slot_available()
                                self.tried.discard(kind)
                                self.log(f"采集 · {goal.resource}出征待核实，占用本轮额度，已核实队列{count}仍有空位，继续检查其他资源")
                            if on_decision:
                                on_decision(goal,y,"已尝试，出征结果待核实，该资源保留记录不重复派遣")
                        else:
                            self.gather_tried.discard(goal.resource)
                return True
            if on_decision:
                on_decision(goal,y,"已核实同行前往，开始尝试，结果见动作日志")
            self.tried.add(visit)
            if kind in ("招募","同盟捐助","武将","升星","讨伐","训练","居民事件","科研") and daily_visits() is not None:
                daily_visits().add(visit)
            if kind == "训练":
                from game_packs.sgbh.tasks.city.troop_training import follow_training
                self.click(point, 3)
                follow_training(self, phone, self.build_db, goal)
                return True
            if kind == "武将":
                self.click(point, 3)
                self.hero(goal.total, goal.level)
                self.leave()
                return True
            if kind == "升星":
                from game_packs.sgbh.tasks.hero.guided_star import promote
                daily = Daily(phone, self.reader, stop=self.stop, log=self.log)
                with closing(daily.db):
                    self.click(point, 3)
                    promote(self, daily, goal.level, stage=goal.star_stage)
                    self.leave()
                return True
            if kind == "同盟捐助":
                from game_packs.sgbh.tasks.alliance.alliance_daily import report_donation
                daily = Daily(phone, self.reader, stop=self.stop, log=self.log)
                with closing(daily.db):
                    daily.set_execution(True)
                    self.log("同盟捐助 · 已核实同行前往，点击进入")
                    self.click(point, 3)
                    daily.donation_not_started = False
                    entered = None
                    try:
                        entered = report_donation(daily)
                    finally:
                        if ((entered is False or daily.donation_not_started is True)
                                and getattr(daily,"unjoined",False) is not True
                                and self.policy.report_retry_missed_donation and daily_visits() is not None):
                            # Navigation can fail while leaving an unstable tree. No node was touched.
                            daily_visits().discard(kind)
                            self.log("同盟捐助 · 未进入稳定科技树，未提交，后续任务组可重新核对")
                return True
            if kind == "招募":
                from game_packs.sgbh.tasks.daily.recruitment import recruit
                daily = Daily(phone, self.reader, stop=self.stop, log=self.log)
                with closing(daily.db):
                    self.click(point, 3)
                    recruit(self, daily)
                return True
            if kind == "居民事件":
                from game_packs.sgbh.tasks.city.resident import handle_event
                daily = Daily(phone, self.reader, stop=self.stop, log=self.log)
                with closing(daily.db):
                    handle_event(self, daily, point)
                return True
            if kind == "科研":
                from game_packs.sgbh.tasks.city.research import accelerate, history_key
                daily = Daily(phone, self.reader, stop=self.stop, log=self.log)
                with closing(daily.db):
                    key = history_key(source, goal)
                    if daily.count(key):
                        self.log("科研 · 同一进度已有使用记录，等待任务更新")
                        continue
                    self.click(point, 3)
                    if source == "日常任务":
                        from game_packs.sgbh.tasks.city.academy import start_daily
                        if start_daily(self, daily):
                            return True
                    entry = accelerate(self, daily, key)
                    if entry is not None:
                        self.research_check = (source, goal, entry)
                return True
            self.click(point, 3)
            if kind == "讨伐":
                if self.campaign() != "recovered":
                    self.leave()
            else:
                daily = Daily(phone, self.reader, stop=self.stop, log=self.log)
                with closing(daily.db):
                    if kind == "演武场":
                        daily.set_execution(True)
                        if daily.report_arena(target=(source, goal)) is True:
                            self.arena_check = (source, goal, checking or daily.arena_retry)
                    elif kind == "武器":
                        from game_packs.sgbh.tasks.hero.equipment import improve
                        improve(self, daily, goal)
                        self.leave()
            return True
        return False

    def leave(self, building=False):
        previous = None
        for _ in range(7):
            image, scale = self.panel_frame() if building else (self.frame(),1)
            if building and not self.build_close_only and self.finish_free(image,scale):
                continue
            if building and scale == 1 and self.building_menu(image):
                self.log("建造 · 收起建筑菜单")
                self.click((238, 650))
                continue
            point = None
            if building and self.build_target:
                from game_packs.sgbh.tasks.report.report_build import busy_close
                from game_packs.sgbh.tasks.city.construction import _close_sheet
                point = busy_close(self.reader,image) or _close_sheet(image)
            point = point or building_icon(image,"cross") or building_icon(image,"x")
            if not point and (building_icon(image,"gold") or building_icon(image,"title")):
                if building and self.recover_map:
                    break
                raise RuntimeError("加速面板未找到关闭按钮，禁止点击其他区域")
            point = point or icon(image,"next") or icon(image,"close") or icon(image,"return") or icon(image,"back")
            if not point:
                point = match_icon(image,reference("tab_close"),.92,(1,))
            if building and not point:
                arrow = building_icon(image,"arrow")
                from game_packs.sgbh.tasks.report.report_build import running_detail
                if arrow and arrow[1] >= 42 and (building_icon(image,"building") or
                        (self.build_target and running_detail(self.reader,image,self.build_target))):
                    # Dismiss the building sheet on its outside backdrop, above the header.
                    point = (image.shape[1]//2, arrow[1]-41)
            if not point and (self.is_map(image) or exit_city(image)):
                return
            if not point:
                try:
                    point = control(image,"返回")
                except RuntimeError:
                    point = label(self.reader.labels(image), "返回|关闭")
            if not point:
                if self.stop.wait(1):
                    raise InterruptedError
                continue
            point = tuple(round(v/scale) for v in point)
            if building and point == previous:
                if self.stop.wait(1):
                    raise InterruptedError
                continue
            previous = point
            self.click(point)
        if building and self.recover_map:
            self.recover_map()
            return
        raise ReportRetry("主线任务未能返回地图")

    def campaign(self):
        from game_packs.sgbh.tasks.events.poll_campaign import advance_chapter, arrival, dismiss_defeat, battle_start, campaign_state, failure, read_formation, retry_blocked, stage

        def refresh(delay):
            if delay and self.stop.wait(delay):
                raise InterruptedError
            return self.frame()

        def tap(x, y, delay):
            self.click((x, y), delay)

        from types import SimpleNamespace
        from game_packs.sgbh.execution.errors import Pause
        from game_packs.sgbh.tasks.events.poll_campaign import timed_chest, victory_exit
        view = SimpleNamespace(reader=self.reader, frame=refresh, tap=tap, report=self.log)
        state = arrival(self.reader, refresh, tap, self.log)
        visited = False
        try:
            if state and state[0] == "南征北战":
                if self.policy.report_campaign_chest:
                    state, visited = timed_chest(view,state)
                self.click(state[1], 1.4)
                state = arrival(self.reader, refresh, tap, self.log)
            if state and state[0] in ("关卡","章节完成") and not visited and self.policy.report_campaign_chest:
                state, visited = timed_chest(view,state)
                if not visited:
                    self.log("讨伐 · 未发现可确认的计时宝箱，检查关卡")
        except Pause as exc:
            raise ReportRetry(str(exc)) from exc
        if dismiss_defeat(state,self.build_db,tap,self.log) or retry_blocked(self.build_db, self.policy, self.log):
            return
        state = advance_chapter(state, self.reader, refresh, tap, self.log)
        if dismiss_defeat(state,self.build_db,tap,self.log):
            return
        if not state:
            self.log("讨伐 · 未核实章节页，跳过开战")
            return
        expected = None
        if state[0] == "关卡":
            fight = icon(self.frame(),"fight")
            if not fight:
                self.log("未确认讨伐开战按钮，跳过")
                return
            expected = stage(self.reader, self.last_image, (180, 775, 124, 30))
            self.click(fight,3)
        result = read_formation(self.reader,refresh,self.policy.campaign_start_unrated)
        if not result:
            from infrastructure.frame_diagnostics import failure as diagnose
            diagnose(self.log,"讨伐",self.last_image,"配阵画面不稳定或战力未核实，跳过")
            return
        start = battle_start(result, expected, self.policy, self.log)
        if not start:
            return
        self.click(start,4)
        deadline = time.monotonic() + self.policy.campaign_result_seconds
        while time.monotonic() < deadline:
            image = self.frame()
            exit_point = victory_exit(self.reader,image) if isinstance(image,np.ndarray) else None
            if exit_point:
                if victory_exit(self.reader,refresh(.35)) != exit_point:
                    continue
                self.log("讨伐 · 已核实胜利结算，点击底部退出")
                self.click(exit_point,1.5)
                return
            more = icon(image,"next")
            if not more:
                lines = self.reader.labels(image)
                point = failure(self.reader, image, lines)
                if point:
                    if failure(self.reader, refresh(.35)) != point:
                        continue
                    campaign_state(self.build_db, True)
                    self.log("讨伐 · 战败，点击返回，等待武将培养提升后再挑战")
                    self.click(point, 1.5)
                    if not failure(self.reader, self.frame()):
                        return
                    # Never let generic navigation replay a lingering return.
                    self.log("讨伐 · 结算页仍在，恢复地图，不重复点击")
                    break
                more = label(lines,"点击继续|点击屏幕继续")
            if more:
                self.click(more)
                return
            if icon(image,"fight") or self.is_map(image):
                return
            if self.stop.wait(2):
                raise InterruptedError
        else:
            self.log("讨伐 · 等待战斗结果超时，恢复地图，不重复开战")
        if not self.recover_map:
            raise ReportRetry("讨伐结算未能退出，本轮不重复开战")
        self.recover_map(wait_queue=False)
        return "recovered"

    def hero_card(self, name, allow_menu):
        selected = self.select_card(name, allow_menu)
        return selected[1] if selected else None

    def select_card(self, name, allow_menu, *, first=False, rank=0):
        # The pulsing guide can cover the helmet and then the portrait. Only
        # retry observations, never a tap on a card or on the upgrade button.
        from game_packs.sgbh.navigation.town_queue import queue_map
        roster = None
        menu_attempt = None
        for attempt in range(9):
            if attempt and self.stop.wait(.4):
                raise InterruptedError
            image = self.frame()
            if training.is_roster(self.reader, image):
                allow_menu = False
                roster = image
                if first:
                    from game_packs.sgbh.tasks.hero.hero_roster import describe
                    cards = training.owned_cards(self.reader,image)
                    if cards:
                        if rank >= len(cards):
                            return
                        selected = cards[rank]
                        self.ranked_card = selected
                        if not rank:
                            describe(cards, self.log)
                        self.log(f"武将 · 按品质、等级选第{rank+1}位 {selected.tier}{selected.nation}{selected.troop}")
                        return training.FIRST, selected.point
                    card = training.first_card(image)
                    if card and not rank and not training.recruitable(self.reader,image,card):
                        self.log("武将 · 已确认列表和卡片间隙，点击左上第一张")
                        return training.FIRST, card
                    continue
                card = training.portrait(image, name)
                if card:
                    return name, card
            elif allow_menu and (report_map(image) or queue_map(image)):
                menu = training.home_menu(self.reader, image) or icon(image, "hero")
                if menu and menu_attempt is None:
                    self.log("武将 · 主页底栏定位武将入口")
                    self.click(menu, 3)
                    menu_attempt = attempt
                elif menu and attempt-menu_attempt >= 3:
                    self.log("武将 · 仍在已核实主页，重新进入武将列表一次")
                    self.click(menu,3)
                    allow_menu = False

        if first:
            from infrastructure.frame_diagnostics import failure
            failure(self.log, "武将", roster if roster is not None else image,
                    "列表已打开，首行卡片或间隙未确认" if roster is not None else "未确认武将列表页")

    def hero(self, count, target):
        from game_packs.sgbh.tasks.hero.hero_plan import active
        if active() is not None:
            from game_packs.sgbh.tasks.hero.hero_walk import cultivate
            return cultivate(self, None, "level", target)
        first = self.policy.hero_level_first
        candidates = (training.FIRST,)*16 if first else self.priority[:count]
        for index, name in enumerate(candidates):
            selected = self.select_card(name, allow_menu=index == 0, first=first, rank=index)
            if not selected:
                if not first:
                    self.log("未确认武将卡片，保留经验")
                return
            name, card = selected
            self.click(card)
            image = self.frame()
            if training.guided_upgrade(image):
                back = icon(image, "return")
                if not back or not training.detail_level(self.reader, image, name):
                    self.log("升级引导遮挡，未确认武将或返回按钮")
                    return
                before = image
                self.click(back)
                image = self.frame()
                if first and not training.same_detail(before, image):
                    self.log("武将 · 收起引导后详情变化，保留经验")
                    return
                if training.guided_upgrade(image):
                    self.log("升级引导仍遮挡费用，保留经验")
                    return
            level = training.detail_level(self.reader, image, name)
            selected_card = getattr(self,"ranked_card",None)
            if not level and first and not index and training.still_first(self.reader,image,card,selected_card):
                from infrastructure.sampling import fresh_after
                if self.stop.wait(.45):
                    raise InterruptedError
                check = self.frame()
                if fresh_after(image,check) and training.still_first(self.reader,check,card,selected_card):
                    self.log("武将 · 两帧仍在列表，重新打开首位已拥有武将一次")
                    self.click(card,2)
                    image = self.frame()
                else:
                    image = check
                if not training.guided_upgrade(image):
                    level = training.detail_level(self.reader,image,name)
            if not level:
                from infrastructure.frame_diagnostics import failure
                failure(self.log,"武将",image,f"未确认{name}详情等级，保留经验",boxes=((45,554,77,40),))
                return
            if first and self.priority and getattr(self,"ranked_card",None):
                training.describe_detail(self,image,level)
            if level < target:
                if self.upgrade_once(image, name, level) is not False or not first:
                    return
            else:
                self.log(f"{name}已达{level}级")
            if index + 1 == len(candidates):
                return
            back = icon(image, "return")
            if not back:
                return
            self.click(back)

    def upgrade_once(self, image, name, level):
        offer = training.upgrade_offer(self.reader, image)
        if not offer:
            reason = training.upgrade_block_reason(self.reader,image)
            if reason.startswith(("经验不足", "经验恰好等于费用")):
                self.log(f"武将 · {name} {level}级 · 条件不满足，{reason}，保留经验")
            else:
                from infrastructure.frame_diagnostics import failure
                failure(self.log, "武将", image, f"{name} {level}级 · {reason}，保留经验，升星和装备任务独立检查")
            return False
        fresh = self.frame()
        if ((name == training.FIRST and not training.same_detail(image, fresh))
                or training.detail_level(self.reader, fresh, name) != level
                or training.upgrade_offer(self.reader, fresh) != offer):
            self.log(f"{name}升级信息有变化，保留经验")
            return
        from infrastructure.sampling import fresh_after, task_capture
        capture = task_capture(self)
        self.log(f"武将 · {name} {level}级，提交一次升级，等待等级变化")
        self.click(offer[0])
        previous = fresh
        confirmed = False
        for attempt in range(5):
            after = capture(.45 if attempt else 0)
            if not fresh_after(previous, after):
                continue
            previous = after
            if name == training.FIRST and not training.same_detail(fresh, after):
                continue
            observed = training.detail_level(self.reader, after, name)
            if observed is not None and observed != level:
                confirmed = observed == level + 1
                break
        if not confirmed:
            from infrastructure.frame_diagnostics import failure
            failure(self.log, "武将", after, f"{name}升级后未核实{level+1}级，不重复提交")
            raise RuntimeError(f"{name}升级结果未确认，停止且不重复提交")
        from game_packs.sgbh.tasks.events.poll_campaign import campaign_state
        campaign_state(self.build_db, False)
        self.log(f"{name}已升至{level+1}级")

    def panel_frame(self):
        image = self.frame()
        # Some browsers render the entire panel at the smaller button scale.
        if match_icon(image,reference("build_use_small"),.91,(1,)):
            enlarged = cv2.resize(image,None,fx=1.55,fy=1.55)
            if building_icon(enlarged,"title") and building_icon(enlarged,"use"):
                if getattr(image,"native",None) is not None:
                    enlarged = enlarged.view(type(image))
                    enlarged.native = image.native
                return enlarged,1.55
        return image,1

    def finish_free(self, image, scale):
        if self.free_clicked:
            return False
        point = free_button(self.reader,image)
        if not point:
            return False
        if self.stop.is_set():
            raise InterruptedError
        self.free_clicked = True
        self.log("建造 · 已确认免费按钮，点击完成")
        self.tap(*(round(v/scale) for v in point),2)
        return True

    def building_menu(self, image):
        from game_packs.sgbh.tasks.report.report_build import menu
        return menu(self.reader,image,self.build_target)

    def build(self):
        from game_packs.sgbh.tasks.report.report_build import (advance, busy_close, centered, confirmation, furnace_seconds, matches, progress,
                                  queue_message, running_detail, running_free_button, running_speed_button, upgrade)
        from game_packs.sgbh.tasks.city.speedups import inventory, construction_counts, construction_affordable
        self.free_clicked = False
        self.build_close_only = False
        focused = False
        opened_detail = False
        opened_speed = False
        detail_seconds = None
        notice_closed = False
        for attempt in range(4):
            image, scale = self.panel_frame()
            if not opened_detail and not opened_speed and scale == 1 and self.build_target and not building_icon(image,"title"):
                from game_packs.sgbh.tasks.events.dongzhuo import record_close
                if cross := record_close(self.reader,image):
                    if not notice_closed and record_close(self.reader,self.frame()) == cross:
                        self.log("建造 · 关闭延迟出现的董卓伤害新纪录，重新核对建筑")
                        self.click(cross,1.2)
                        notice_closed = True
                    continue
                from game_packs.sgbh.tasks.city.construction import upgrade_panel
                if busy_close(self.reader,image) or queue_message(self.reader,image):
                    self.build_close_only = True
                    self.log("建造 · 队列不足，关闭后继续其他任务")
                    return
                free = running_free_button(self.reader,image,self.build_target) if self.policy.scene_free else None
                if free:
                    if running_free_button(self.reader,self.frame(),self.build_target) != free:
                        continue
                    self.free_clicked = True
                    self.log("建造 · 已核实目标施工详情，点击绿色免费完成，回查任务进度")
                    self.click(free,2)
                    return
                direct = running_speed_button(self.reader,image,self.build_target)
                if direct:
                    if not self.policy.build_detail_speed:
                        self.log("建造 · 已在施工，详情页加速已关闭")
                        return
                    fresh = running_speed_button(self.reader,self.frame(),self.build_target)
                    if not fresh or max(abs(a-b) for a,b in zip(direct,fresh)) > 2:
                        continue
                    detail_seconds = furnace_seconds(self.reader,self.last_image,self.build_target)
                    self.log("建造 · 已核实目标建筑施工倒计时及底部黄色加速按钮，点击进入建造加速")
                    opened_speed = True
                    self.click(fresh,1.5)
                    image, scale = self.panel_frame()
                detail = None if opened_speed else running_detail(self.reader,image,self.build_target)
                if detail:
                    if not self.policy.build_detail_speed:
                        self.log("建造 · 已在施工，详情页加速已关闭")
                        return
                    if running_detail(self.reader,self.frame(),self.build_target) != detail:
                        continue
                    (name, level), arrow = detail
                    self.log(f"建造 · 已核实{name}{level}级施工倒计时，点击进度条右侧蓝色箭头")
                    opened_detail = True
                    self.click(arrow,1.5)
                    image, scale = self.panel_frame()
                elif not opened_speed and progress(self.reader,image,self.build_target):
                    self.build_close_only = True
                    return advance(self,self.build_target)
                sheet = None if opened_detail or opened_speed else upgrade_panel(self.reader, image)
                if sheet and matches(sheet.identity[0],self.build_target):
                    self.build_close_only = True
                    return upgrade(self, sheet.identity[0], self.build_target)
            entry = not opened_detail and not opened_speed and scale == 1 and self.building_menu(image)
            if entry:
                action,name,point = entry
                from infrastructure.sampling import fresh_after
                fresh = self.frame()
                confirmed = self.building_menu(fresh)
                if (not fresh_after(image,fresh) or not confirmed or confirmed[:2] != entry[:2]
                        or any(abs(a-b)>2 for a,b in zip(confirmed[2],point))):
                    continue
                point = confirmed[2]
                self.log(f"建造 · 定位到{name}，点击{action}")
                self.click(point,1.5)
                if action == "升级":
                    self.build_close_only = True
                    return upgrade(self,name,self.build_target)
                opened_speed = True
                image,scale = self.panel_frame()
            if self.finish_free(image,scale):
                return
            if not building_icon(image,"title"):
                arrow = building_icon(image,"arrow")
                if arrow and building_icon(image,"building") and not self.build_target:
                    self.log("建筑详情 · 点击蓝色上箭头")
                    self.click(arrow)
                    image, scale = self.panel_frame()
                    if self.finish_free(image,scale):
                        return
                speed = building_icon(image,"speed")
                if self.build_target and not opened_detail and not opened_speed and not focused and not entry and not speed and scale == 1:
                    point = centered(self,image)
                    if point and centered(self,self.frame()) == point:
                        self.log("建造 · 核实目标建筑，点击展开菜单")
                        self.click(point,1.5)
                        focused = True
                        continue
                    from game_packs.sgbh.navigation.town_queue import queue_map
                    if self.phone is not None and queue_map(image) == "城内":
                        from game_packs.sgbh.tasks.city.city_build import find_building
                        candidates = tuple(name for name in self.policy.building_order if matches(name,self.build_target))
                        if not candidates:
                            name = re.match(r"^将?([一-龥]{2,8}?)(?:等级|达到|提升|升级|升至)", self.build_target)
                            candidates = (name[1],) if name else ()
                        if candidates:
                            focused = True
                            self.log("建造 · 任务前往停在城内，按建筑名称查找")
                            try:
                                found = find_building(self,self.phone,candidates,inspect_unlabelled=True)
                            except ReportRetry:
                                # 前往 can open the radial menu after the map HUD appears.
                                # Let the normal two-frame check above verify it before input.
                                if not self.building_menu(self.frame()):
                                    raise
                                self.log("建造 · 目标菜单延迟出现，停止移动地图并重新核实")
                                continue
                            if found:
                                continue
                if (speed and not opened_speed and building_icon(image,"progress")
                        and not building_icon(image,"gold")):
                    self.log("升级中 · 点击黄色加速按钮")
                    opened_speed = True
                    self.click(speed)
                    image, scale = self.panel_frame()
                    if self.finish_free(image,scale):
                        return
            title = building_icon(image,"title")
            if title:
                visible = inventory(image)
                if construction_counts(visible):
                    break
                if visible and all(i.kind not in ("build","all") for i in visible):
                    self.log("未识别到可用的建造或通用加速")
                    return
            if self.stop.wait(1):
                raise InterruptedError
        else:
            if opened_speed:
                from infrastructure.frame_diagnostics import failure
                failure(self.log, "建造", image, "已点黄色加速，未核实建造加速面板或库存，不重复点击")
                return
            if opened_detail:
                from infrastructure.frame_diagnostics import failure
                failure(self.log, "建造", image, "已点施工蓝箭头，未核实建造加速面板或库存，不重复点击")
                return
            from infrastructure.frame_diagnostics import failure
            failure(self.log, "建造", image, "未确认目标建筑菜单或建造加速库存")
            return "missed"

        if self.build_target:
            self.reserve = max(3100, self.reserve)
        previous = None
        paid_complete = False
        while True:
            for attempt in range(5):
                if attempt:
                    if self.stop.wait(.5):
                        raise InterruptedError
                    image, scale = self.panel_frame()
                title = building_icon(image,"title")
                # A dimmed title can still template-match behind the modal.
                if previous and (ok := confirmation(self.reader,image,overflow=True)):
                    if confirmation(self.reader,self.frame(),overflow=True) == ok:
                        self.log("建造 · 核实溢出时间返还行囊，确认")
                        self.click(ok,1)
                        image,scale = self.panel_frame()
                        self.finish_free(image,scale)
                    return
                if previous and self.finish_free(image,scale):
                    return
                if not title:
                    if previous and attempt >= 2:
                        from infrastructure.frame_diagnostics import failure
                        failure(self.log, "建造", self.last_image,
                                f"加速面板不再可见，最后一批{cost}分钟扣量待核实，不追加，返回核对任务")
                        return
                    continue
                if paid_complete:
                    # The remaining time qualifies for free completion. Never pay twice.
                    continue
                items = inventory(image)
                counts = construction_counts(items)
                seconds = build_timer(self.reader,image,title)
                if not previous and detail_seconds and (seconds is None or abs(detail_seconds-seconds)>120):
                    from infrastructure.frame_diagnostics import failure
                    failure(self.log,"建造",image,
                            f"火炉详情工期{detail_seconds}秒与加速面板{seconds}秒未核对一致，不使用加速")
                    return
                if previous:
                    expected, max_time, sent = previous
                    if counts != expected:
                        continue
                    if max_time is not None:
                        elapsed = time.monotonic()-sent
                        if seconds is None or not max_time-elapsed-15 <= seconds <= max_time:
                            continue
                    self.log(f"建造 · 已核实上一批{cost}分钟扣量和工期变化")
                if counts:
                    break
            else:
                if paid_complete:
                    self.log("已使用总时间对应的分钟包，未见免费按钮，不追加道具")
                else:
                    self.log("多次复核仍无法确认建造倒计时或库存变化，停止加速")
                return
            if seconds is not None and seconds < 60:
                self.log(f"建造剩余{seconds}秒，不再使用加速")
                return
            total = sum(m*n for (_,m),n in counts.items())
            if not construction_affordable(counts, seconds, self.reserve):
                self.log(f"库存{total}分钟，保留{self.reserve}分钟，工期{(seconds+59)//60 if seconds else '未知'}分钟，未确认能完工，跳过加速")
                return
            if not building_icon(image,"total"):
                self.log("未确认总时间区域，不使用加速")
                return
            special = [i for i in items if i.kind in ("build","all")]
            # The game preselects an amount that excludes the free completion time.
            active = [i for i in special if selected(image,i)]
            if len(active) > 1:
                self.log("无法唯一确认选中道具，停止加速")
                return
            smallest = min(special,key=lambda i:i.minutes)
            item = active[0] if active else smallest
            if item.minutes == 60 and smallest.minutes == 1 and seconds < 3600:
                item = smallest
            kind,minutes = item.kind,item.minutes
            if item not in active:
                self.log(f"选中{minutes}分钟加速道具")
                self.click(tuple(round(v/scale) for v in item.point), .6)
            for check in range(3):
                if check and self.stop.wait(.5):
                    raise InterruptedError
                fresh, fresh_scale = self.panel_frame()
                if self.finish_free(fresh,fresh_scale):
                    return
                title = building_icon(fresh,"title")
                reason = "建造加速面板"
                if not title:
                    continue
                confirmed = inventory(fresh)
                reason = "建造可用库存"
                if construction_counts(confirmed) != counts:
                    continue
                item = next(i for i in confirmed if (i.kind,i.minutes)==(kind,minutes))
                reason = "道具数量、总时间或蓝色使用按钮"
                choice = safe_use(fresh,item,self.reader,item.count,category=kind)
                if not choice:
                    continue
                button,count = choice
                cost = minutes*count
                if cost > total-self.reserve:
                    self.log(f"总时间{cost}分钟，建造可用库存{total}分钟，扣除保留{self.reserve}分钟后不足")
                    return
                # The quote and the current countdown must both permit this charge.
                time_left = build_timer(self.reader,fresh,title)
                if time_left is None:
                    reason = "当前建造倒计时"
                    continue
                if time_left < 60:
                    self.log(f"建造剩余{time_left}秒，不再使用加速")
                    return
                reason = "总时间与剩余工期"
                if seconds is not None and not seconds-15 <= time_left <= seconds:
                    continue
                remaining = time_left
                if cost > ((remaining+60*minutes-1)//(60*minutes))*minutes:
                    continue
                after = counts.copy()
                after[kind,minutes] -= count
                if remaining > cost*60 and not construction_affordable(after, remaining-cost*60, self.reserve):
                    reason = "扣除本批后无法保留预留并覆盖余下工期"
                    continue
                break
            else:
                from infrastructure.frame_diagnostics import failure
                failure(self.log,"建造加速",fresh,f"三次复核仍未确认{reason}，跳过")
                return
            paid_complete = minutes == 1 and count < item.count and maximum_minutes(fresh,button)
            self.log(f"建造 · 可用库存{total}分钟，保留{self.reserve}分钟，剩余工期{remaining}秒，准备使用{count}件{minutes}分钟道具，共{cost}分钟")
            self.click(tuple(round(v/fresh_scale) for v in button),1)
            expected = counts.copy()
            expected[kind,minutes] -= count
            if not expected[kind,minutes]:
                del expected[kind,minutes]
            max_time = remaining-cost*60
            previous = expected, max_time, time.monotonic()
            image, scale = self.panel_frame()
