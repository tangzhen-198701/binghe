"""Execute verified report objectives and compare arena counters after a match."""
from contextlib import closing
import re
import time
from collections import Counter

import cv2
import numpy as np

from daily import Daily, text_pixels
from cultivation import load_preferences
import hero_training as training
from gameplay import current_rules
from quest import ReportRetry, control, exit_city, match_icon, reference, report_map, task_control
from report_goals import parse_goal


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
    if re.search(r"(火炉|房子|铁矿|煤矿|仓库|大殿|主城|城墙|兵营|农田|伐木场|民居|校场|学院|医馆|建筑|太守府|城镇|军营|书院|驿站|使节馆舍|使节行馆|都督府|军医所).*(达到|提升|升级|升至).*\d+级", text):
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
    if len(digits) < 2 or len(dots) != 1 or not digits[-2] < dots[0] < digits[-1]:
        return None
    votes = Counter()
    for scale, threshold in [(3,None), (4,None), (5,145), (4,175)]:
        raw = reader.read(image, (x,y-13,72,25), scale, threshold)
        if re.fullmatch(r"\d{1,4}[.·]?\d万", raw):
            number = re.sub(r"\D", "", raw)
            if len(number) == len(digits):
                votes[int(number)*1000] += 1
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
            and enemy - own < limit)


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
    from speedups import remaining_seconds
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


def selected(image,item):
    # Match all four brackets around this tile, independent of its icon and count.
    x,y = item.point
    sample = reference("build_selection")
    for ix,iy,dx,dy in ((0,0,-38,-38),(76,0,38,-38),(0,75,-38,37),(76,75,38,37)):
        cx,cy = x+dx,y+dy
        area = image[max(0,cy-16):cy+16,max(0,cx-16):cx+16]
        if not match_icon(area,sample[iy:iy+18,ix:ix+18],.76,(1,.95,1.05)):
            return False
    return True


def selected_count(reader, image, use, minutes, limit, *, single=False, labels=()):
    """Read the slider's 总时间 and require an exact match to the selected stack."""
    from speedups import remaining_seconds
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
            if not re.fullmatch(r"[1-9]\d{0,3}",raw) or int(raw)>limit:
                return None
            if count is not None and count != int(raw):
                return None
            count = int(raw)
        else:
            count = 1
        duration = reader.read(image,(x-2,y-dy,74,height),scale)
        seconds = remaining_seconds([(duration,0,0)])
        if seconds is None:
            continue
        if seconds != count*minutes*60:
            return None
        votes += 1
        if votes == 2:
            return count


def safe_use(image,item,reader,limit,*,category="build",labels=()):
    if category not in ("build","research") or item.kind != category or not selected(image,item):
        return None
    use = building_icon(image,"use")
    gold = building_icon(image,"gold")
    total = building_icon(image,"total")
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
    pattern = r"(?:免费(?:加速|完成|升级|建造)?|(?:立即|立刻)完成免费)"
    labels = reader.labels(image)
    for text,x,y in labels:
        if not re.fullmatch(pattern,text):
            continue
        if title and not 350 <= y-title[1] <= 430:
            continue
        if progress and y <= progress[1]+40:
            continue
        gold = building_icon(image,"gold")
        if gold and abs(x-gold[0])<80 and abs(y-gold[1])<55:
            # The paid button can only become free if its entire price row says 免费.
            x,y = gold[0],gold[1]+11
        if x < 65 or x+65 > image.shape[1] or y < 25 or y+25 > len(image):
            continue
        if any(abs(px-x)<66 and abs(py-y)<26 and re.search(r"\d",word) for word,px,py in labels):
            continue
        area = image[y-25:y+25,x-65:x+65]
        hsv = cv2.cvtColor(area,cv2.COLOR_BGR2HSV)
        if np.mean(cv2.inRange(hsv,(8,85,110),(118,255,255))>0) < .30:
            continue
        if all(re.fullmatch(pattern,reader.read(image,(x-65,y-25,130,50),scale))
               for scale in (3,4)):
            return x,y


class MainTask:
    def __init__(self, reader, frame, tap, stop, log, reserve, is_map, recover_map=None):
        self.policy = current_rules()
        self.preferences = load_preferences() if {"武将", "武器"}.intersection(self.policy.main_objectives) else None
        self.priority = self.preferences.priority if "武将" in self.policy.main_objectives else ()
        self.tried = set()
        self.gather_tried = set()
        self.gather_sent = 0
        self.construction_checked = False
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
        if not headers or not bottom:
            return False
        top = max((y for y in headers if y < bottom[1]), default=0)
        if not top or not 80 < bottom[1]-top < 200:
            return False
        row = image[top:bottom[1]]
        text = self.reader.read(image,(0,top,row.shape[1],row.shape[0]//2))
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
            if not point:
                self.log("主线首项未确认前往，继续扫描任务")
                return False
            point = point[0], point[1]+top
            self.log(f"主线首项 · {text}")
        elif parse_goal(text):
            # Pinned arena/equipment tasks use the same row checks as scrolled rows.
            return False
        else:
            side = self.priority and training.first_side_goal(self.reader, image, lines, bottom[1])
            if not side:
                self.log("未匹配可执行的首项，继续扫描任务")
                return False
            text, point = side
            kind = "武将"
            self.log(f"支线首项 · {text}")
        self.tried.add(kind)
        self.click(point, 3)
        if kind == "武将":
            self.hero(*training.level_goal(text))
        else:
            # Only navigation failures can be replayed, never a submitted use.
            missed = self.build() == "missed"
            self.leave(building=True)
            if missed and self.retry_target is None:
                self.retry_target = target
                self.attempted = False
                self.log("未进入建造加速，返回任务奏报重新点击前往一次")
            elif missed:
                self.log("重新前往仍未成功，跳过本项，继续其他任务")
            return True
        self.leave()
        return True

    def arena_reward(self, image, title, y):
        """A claim can remove the completed row before the next regular scan."""
        if not self.arena_check:
            return
        from quest import task_strips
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

    def follow(self, phone, image, title, candidates):
        """The list may have moved. Require matching text and button on a fresh frame."""
        def button(frame, y):
            try:
                x, by = task_control(frame, "go", y)
            except ReportRetry:
                return
            if 350 < x < 450 and abs(by-y) <= 12 and by <= 690:
                if any(self.reader.read(frame, (x-28,by-14,56,28), s) == "前往" for s in (3,4,5)):
                    return x, by

        if self.policy.gather_order == "relative_gap":
            # Sort only the gathering rows. Keep unrelated objectives in their slots.
            resources = iter(sorted((c for c in candidates if c[0].kind == "采集"),
                                    key=lambda c: c[0].done / c[0].total))
            candidates = [next(resources) if c[0].kind == "采集" else c for c in candidates]
        for goal, box, y, scale in candidates:
            kind = goal.kind
            source = task_source(title, y)
            checking = kind == "演武场" and self.arena_check is not None
            if kind not in self.policy.main_objectives or (kind in self.tried and not checking):
                continue
            if checking:
                previous_source, before, retried = self.arena_check
                if (source, goal.title, goal.total) != (previous_source, before.title, before.total):
                    continue
            if kind == "武器" and not self.preferences.allow_equipment_fodder:
                continue
            if kind == "采集" and (goal.resource in self.gather_tried
                                  or self.gather_sent >= self.policy.gather_limit):
                continue
            if y == 216 and title != "主线任务":
                continue
            point = button(image, y)
            if not point:
                continue
            fresh = self.frame()
            if (self.reader.read(fresh, (172,67,136,46)) != title
                    or parse_goal(self.reader.read(fresh, box, scale)) != goal
                    or button(fresh, y) != point):
                self.log(f"{kind} · 任务行或前往按钮已变化，跳过")
                return False
            if checking:
                self.arena_check = None
                self.log(f"演武场 · {goal.title} 进度 {before.done} → {goal.done}/{goal.total}")
                if goal.done != before.done or retried:
                    continue
            self.log(f"{source} · {goal.title} {goal.done}/{goal.total}")
            if kind == "采集":
                self.gather_tried.add(goal.resource)
                daily = Daily(phone, self.reader, stop=self.stop, log=self.log)
                with closing(daily.db):
                    if daily.count(goal.resource):
                        self.log(f"采集 · {goal.resource} 今日已有派遣记录，跳过")
                        continue
                    self.click(point, 3)
                    sent = daily.report_gather(goal.resource, self.recover_map)
                    if sent is True:
                        self.gather_sent += 1
                    elif sent is None:
                        self.tried.add(kind)
                        if not daily.count(goal.resource):
                            self.gather_tried.discard(goal.resource)
                return True
            self.tried.add(kind)
            if kind == "科研":
                from research import accelerate, history_key
                daily = Daily(phone, self.reader, stop=self.stop, log=self.log)
                with closing(daily.db):
                    key = history_key(source, goal)
                    if daily.count(key):
                        self.log("科研 · 同一进度已有使用记录，等待任务更新")
                        continue
                    self.click(point, 3)
                    entry = accelerate(self, daily, key)
                    if entry is not None:
                        self.research_check = (source, goal, entry)
                return True
            self.click(point, 3)
            if kind == "讨伐":
                self.campaign()
                self.leave()
            else:
                daily = Daily(phone, self.reader, stop=self.stop, log=self.log)
                with closing(daily.db):
                    if kind == "演武场":
                        daily.set_execution(True)
                        if daily.report_arena(target=(source, goal)) is True:
                            self.arena_check = (source, goal, checking or daily.arena_retry)
                    elif kind == "武器":
                        from equipment import improve
                        improve(self, daily, goal)
                        self.leave()
            return True
        return False

    def leave(self, building=False):
        previous = None
        for _ in range(7):
            image, scale = self.panel_frame() if building else (self.frame(),1)
            if building and self.finish_free(image,scale):
                continue
            point = building_icon(image,"cross") or building_icon(image,"x")
            if not point and (building_icon(image,"gold") or building_icon(image,"title")):
                if building and self.recover_map:
                    break
                raise RuntimeError("加速面板未找到关闭按钮，禁止点击其他区域")
            point = point or icon(image,"next") or icon(image,"close") or icon(image,"return") or icon(image,"back")
            if not point:
                point = match_icon(image,reference("tab_close"),.92,(1,))
            if building and not point:
                arrow = building_icon(image,"arrow")
                if arrow and building_icon(image,"building") and arrow[1] >= 42:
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
        raise RuntimeError("主线任务未能返回地图")

    def campaign(self):
        image = self.frame()
        chest = icon(image,"chest")
        if chest and icon(image,"fight"):
            self.click(chest)
            image = self.frame()
            claim = icon(image,"claim")
            if claim and icon(image,"reward"):
                self.click(claim)
                more = icon(self.frame(),"next")
                if more:
                    self.click(more)
            elif icon(image,"close"):
                self.click(icon(image,"close"))
        fight = icon(self.frame(),"fight")
        if not fight:
            self.log("未确认讨伐开战按钮，跳过")
            return
        self.click(fight,3)
        image = self.frame()
        pair = powers(self.reader,image)
        image = self.frame()
        start = icon(image,"start")
        if not start or None in pair or pair != powers(self.reader,image):
            self.log("讨伐战力无法确认，跳过")
            return
        self.log(f"讨伐 · 我方{pair[0]/10000:g}万，对方{pair[1]/10000:g}万")
        limit = self.policy.campaign_deficit_limit
        if not allowed(*pair, limit):
            self.log(f"讨伐战力差达到限制（{limit}），跳过战斗")
            return
        self.click(start,4)
        for _ in range(55):
            image = self.frame()
            more = icon(image,"next") or label(self.reader.labels(image),"点击继续|点击屏幕继续")
            if more:
                self.click(more)
                return
            if icon(image,"fight") or self.is_map(image):
                return
            if self.stop.wait(2):
                raise InterruptedError
        raise RuntimeError("讨伐战斗结果未确认，不重复开战")

    def hero_card(self, name, allow_menu):
        # The pulsing guide can cover the helmet and then the portrait. Only
        # retry observations, never a tap on a card or on the upgrade button.
        for attempt in range(5):
            if attempt and self.stop.wait(.4):
                raise InterruptedError
            image = self.frame()
            if training.is_roster(self.reader, image):
                allow_menu = False
                card = training.portrait(image, name)
                if card:
                    return card
            elif allow_menu and report_map(image):
                menu = training.menu(image) or icon(image, "hero")
                if menu:
                    self.click(menu)
                    allow_menu = False

    def hero(self, count, target):
        candidates = self.priority[:count]
        for index, name in enumerate(candidates):
            card = self.hero_card(name, allow_menu=index == 0)
            if not card:
                self.log(f"未确认武将列表中的{name}头像，保留经验")
                return
            self.click(card)
            image = self.frame()
            if training.guided_upgrade(image):
                back = icon(image, "return")
                if not back or not training.detail_level(self.reader, image, name):
                    self.log("升级引导遮挡，未确认武将或返回按钮")
                    return
                self.click(back)
                image = self.frame()
                if training.guided_upgrade(image):
                    self.log("升级引导仍遮挡费用，保留经验")
                    return
            level = training.detail_level(self.reader, image, name)
            if not level:
                self.log(f"未确认{name}姓名和等级，保留经验")
                return
            if level < target:
                self.upgrade_once(image, name, level)
                return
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
            self.log(f"{name} {level}级 · 升级不可用或经验不足，保留经验")
            return
        fresh = self.frame()
        if (training.detail_level(self.reader, fresh, name) != level
                or training.upgrade_offer(self.reader, fresh) != offer):
            self.log(f"{name}升级信息有变化，保留经验")
            return
        self.click(offer[0])
        if training.detail_level(self.reader, self.frame(), name) != level + 1:
            raise RuntimeError(f"{name}升级结果未确认，停止且不重复提交")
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
        # Only the verified free action may occupy the former gold-price position.
        self.tap(*(round(v/scale) for v in point),2)
        return True

    def build(self):
        from speedups import inventory, plan, usable
        for attempt in range(2):
            if attempt:
                self.log("建造加速面板未就绪，重新识别并尝试一次")
            image, scale = self.panel_frame()
            if self.finish_free(image,scale):
                return
            if not building_icon(image,"title"):
                arrow = building_icon(image,"arrow")
                if arrow and building_icon(image,"building"):
                    self.log("建筑详情 · 点击蓝色上箭头")
                    self.click(arrow)
                    image, scale = self.panel_frame()
                    if self.finish_free(image,scale):
                        return
                speed = building_icon(image,"speed")
                if speed and building_icon(image,"progress") and not building_icon(image,"gold"):
                    self.log("升级中 · 点击黄色加速按钮")
                    self.click(speed)
                    image, scale = self.panel_frame()
                    if self.finish_free(image,scale):
                        return
            title = building_icon(image,"title")
            if title:
                visible = inventory(image)
                if usable(visible):
                    break
                if visible and all(i.kind != "build" for i in visible):
                    self.log("未识别到建造专用加速，不使用通用加速")
                    return
            if self.stop.wait(1):
                raise InterruptedError
        else:
            self.log("未确认建造加速页面或库存")
            return "missed"

        previous = None
        paid_complete = False
        while True:
            for attempt in range(5):
                if attempt:
                    if self.stop.wait(.5):
                        raise InterruptedError
                    image, scale = self.panel_frame()
                if previous and self.finish_free(image,scale):
                    return
                title = building_icon(image,"title")
                if not title:
                    if previous and attempt >= 2:
                        self.log("建造面板已关闭，返回核对任务")
                        return
                    continue
                if paid_complete:
                    # The remaining time qualifies for free completion. Never pay twice.
                    continue
                items = inventory(image)
                counts = usable(items)
                seconds = build_timer(self.reader,image,title)
                if previous:
                    expected, max_time, sent = previous
                    if counts != expected:
                        continue
                    if max_time is not None:
                        elapsed = time.monotonic()-sent
                        if seconds is None or not max_time-elapsed-15 <= seconds <= max_time:
                            continue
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
            if total <= self.reserve or self.reserve < 0:
                self.log(f"建造专用加速库存{total}分钟，已达保留量，停止使用")
                return
            if not building_icon(image,"total"):
                self.log("未确认总时间区域，不使用加速")
                return
            special = [i for i in items if i.kind == "build"]
            # The game preselects an amount that excludes the free completion time.
            active = [i for i in special if selected(image,i)]
            if len(active) > 1:
                self.log("无法唯一确认选中道具，停止加速")
                return
            smallest = min(special,key=lambda i:i.minutes)
            item = active[0] if active else smallest
            # An hour selection only quotes whole hours. When the reserve is tight,
            # get the precise minute quote before committing any hour packs.
            if item.minutes == 60 and smallest.minutes == 1 and (
                    seconds is None or seconds//60 > total-self.reserve or seconds < 3600):
                item = smallest
            kind,minutes = item.kind,item.minutes
            if item not in active:
                self.log(f"选中带锤子的{minutes}分钟建造加速")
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
                reason = "建造专用库存"
                if usable(confirmed) != counts:
                    continue
                item = next(i for i in confirmed if (i.kind,i.minutes)==(kind,minutes))
                reason = "道具数量、总时间或蓝色使用按钮"
                choice = safe_use(fresh,item,self.reader,item.count)
                if not choice:
                    continue
                button,count = choice
                cost = minutes*count
                if not plan(confirmed,cost,self.reserve):
                    self.log(f"总时间{cost}分钟，建造专用库存{total}分钟，扣除保留{self.reserve}分钟后不足")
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
                if cost*60 > remaining:
                    continue
                break
            else:
                self.log(f"三次复核仍未确认{reason}，跳过")
                return
            paid_complete = minutes == 1 and count < item.count and maximum_minutes(fresh,button)
            self.log(f"建造专用库存{total}分钟，保留{self.reserve}分钟，按总时间{cost}分钟使用{count}件{minutes}分钟道具")
            self.click(tuple(round(v/fresh_scale) for v in button),1)
            expected = counts.copy()
            expected[kind,minutes] -= count
            if not expected[kind,minutes]:
                del expected[kind,minutes]
            max_time = remaining-cost*60
            previous = expected, max_time, time.monotonic()
            image, scale = self.panel_frame()
