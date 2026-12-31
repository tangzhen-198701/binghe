"""Identify a named hero and an experience-only upgrade in the calibrated game view."""
import re

import cv2
import numpy as np

from game_packs.sgbh.policies.daily_policy import amount
from game_packs.sgbh.tasks.report.quest import match_icon, reference


def level_goal(text):
    match = re.fullmatch(r"将([1-5])名武将(?:提升至|升级到|升级至|提升到)([1-9]\d?)级(?:([0-4])/\1)?", text)
    if match and int(match[3] or 0) < int(match[1]):
        return int(match[1]), int(match[2])


def first_side_goal(reader, image, lines, heading):
    """Only the first visible row, with the task and its own 前往 both confirmed."""
    hits = [(text, y) for text, x, y in lines
            if x < 275 and 32 <= y - heading <= 52 and level_goal(text)]
    if len(hits) != 1:
        return
    text, y = hits[0]
    buttons = [(x, by) for word, x, by in lines
               if word == "前往" and 350 < x < 450 and 40 <= by - y <= 62]
    if len(buttons) == 1 and reader.read(image, (15, y-17, 320, 36), 3) == text:
        return text, buttons[0]


def _sample(key):
    try:
        return reference("hero_" + key)
    except (OSError, ValueError, cv2.error):
        return


def _find(image, key, box, threshold=.90):
    x, y, w, h = box
    template = _sample(key)
    if template is not None:
        point = match_icon(image[y:y+h, x:x+w], template, threshold, (1,))
        if point:
            return x + point[0], y + point[1]
        if key == "xp":
            # HD captures round the scroll to 21x17. Only search the currency
            # slot, with an additional colour check for the pink scroll.
            area = image[714:746, 153:208]
            small = cv2.resize(template, None, fx=.96, fy=.96)
            th, tw = small.shape[:2]
            if th > area.shape[0] or tw > area.shape[1]:
                return
            _, score, _, (left, top) = cv2.minMaxLoc(
                cv2.matchTemplate(area, small, cv2.TM_CCOEFF_NORMED))
            delta = cv2.absdiff(area[top:top+th, left:left+tw], small)
            if score >= .81 and np.mean(delta.max(axis=2) < 40) >= .58:
                return 153 + left + tw//2, 714 + top + th//2
            # The 1080p compositor produces a different outline and tint.
            # Match an actual captured scroll in the same currency slot.
            from game_packs.sgbh.tasks.report.quest import game_sample
            hd = game_sample("hero_xp_hd")
            point = match_icon(area,hd,.88,(1,))
            if point:
                h,w = hd.shape[:2]
                x,y = point[0]-w//2,point[1]-h//2
                delta = cv2.absdiff(area[y:y+h,x:x+w],hd)
                if np.mean(delta.max(axis=2)<40) >= .60:
                    return 153+point[0],714+point[1]
            native = getattr(image,"source_pixels",None)
            if native is not None and native.shape[1] < 476:
                return _find(cv2.resize(native,(476,846)),key,box,threshold)


def menu(image):
    # A tutorial hand covers the right half of the helmet.
    return _find(image, "menu", (90, 765, 76, 81))


def home_menu(reader, image):
    point = menu(image)
    if point:
        return point
    # The animated pointer covers both the helmet and its caption. Use the
    # uncovered upper-left of the fixed bottom-bar tile on a verified map.
    tile = _sample("menu")
    if tile is not None:
        partial = tile[:round(tile.shape[0]*.4), :round(tile.shape[1]*.8)]
        point = match_icon(image[780:825,95:155], partial, .86, (1,.95,1.05))
        if point and 15 <= point[0] <= 40 and 14 <= point[1] <= 38:
            return 123, 819
        from game_packs.sgbh.vision.task_guides import near_target
        # The guide may obscure more of the helmet than the normal matcher accepts.
        if near_target(image,(123,819),40):
            point = match_icon(image[780:825,95:155],partial,.76,(1,.95,1.05))
            if point and 15 <= point[0] <= 40 and 14 <= point[1] <= 38:
                return 123,819
    if all(reader.read(image, (83,825,80,21), scale) == "武将" for scale in (3,4)):
        return 123, 819


def is_roster(reader, image):
    return (any(reader.read(image, (105, 0, 266, 60), scale) in ("武将列表", "我的武将")
                for scale in (3, 4, 5))
            or any(reader.read(image, (135, 774, 206, 65), scale) == "武将招募"
                   for scale in (3, 4, 5)))


FIRST = "列表优先武将"
GUIDED = "本次升星武将"


def first_card(image):
    """Two of three gutters suffice when a tutorial hand covers one gap."""
    if image.shape[:2] != (846, 476):
        return
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    gutters = 0
    for center in (122, 238, 354):
        stripe = gray[80:210, center-6:center+7]
        dark = (stripe < 65).mean(axis=0) > .85
        if 3 <= dark.sum() <= 12:
            gutters += 1
    if gutters < 2:
        return
    for x in (18, 134):
        face = gray[80:210, x:x+90]
        if face.std() < 22 or (face > 158).mean() < .06:
            return
    return 64, 145


def recruitable(reader,image,point):
    x,y = point
    if getattr(image,"shape",None) != (846,476,3):
        return False
    # Exclude the green upgrade arrow on the right of a level label.
    label = image[y+43:y+68,x-40:x+25]
    return (label.size and cv2.countNonZero(cv2.inRange(label,(0,130,0),(110,255,149))) > 180
            and any("可招募" in reader.read(image,(x-45,y+43,90,28),s) for s in (4,3)))


def owned_cards(reader,image):
    from game_packs.sgbh.tasks.hero.hero_roster import visible
    return [card for card in visible(image) if not recruitable(reader,image,card.point)]


def still_first(reader, image, point, selected):
    """The rim detector and the gutter detector round card centers differently."""
    if selected is not None and point[0] != 64:
        if selected.point != point or not is_roster(reader,image):
            return False
        cards = owned_cards(reader,image)
        return bool(cards and cards[0] == selected and selected.troop and selected.nation)
    center = first_card(image)
    if not center or max(abs(a-b) for a,b in zip(center,point)) > 3 or not is_roster(reader,image):
        return False
    if selected is None:
        return center == point and not recruitable(reader,image,point)
    cards = owned_cards(reader,image)
    return bool(cards and cards[0] == selected)


def same_detail(before, after):
    # Compare static badge pixels across captures without recognizing any text.
    badge = before[146:229, 36:70]
    region = after[142:233, 32:74]
    return badge.std() > 15 and cv2.matchTemplate(
        region, badge, cv2.TM_CCOEFF_NORMED).max() >= .88


def card_slot(point):
    x, y = point
    for row in range(4):
        for col in range(4):
            if abs(x - (64 + 116*col)) <= 51 and abs(y - (145 + 184*row)) <= 80:
                return row, col


def portrait(image, name):
    tile = _sample("card_" + name)
    if tile is None:
        return
    area = image[50:765]
    h, w = tile.shape[:2]
    if h > len(area) or w > area.shape[1]:
        return
    # The hand and pulse cover different parts of the face. Require matching
    # uncovered pixels as well as correlation. This only opens the detail page.
    _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(area, tile, cv2.TM_CCOEFF_NORMED))
    if score >= .64:
        delta = cv2.absdiff(area[y:y+h, x:x+w], tile)
        if np.mean(delta.max(axis=2) < 18) >= (.33 if score >= .72 else .60):
            return x + w//2, 50 + y + h//2


def is_hero(image, name):
    return _find(image, "name_" + name, (30, 140, 50, 99)) is not None


def detail_level(reader, image, name):
    if name == FIRST or is_hero(image, name):
        box = (45,554,77,40)
        level = re.fullmatch(r"等级([1-9]\d?)", reader.read(image, box, 3))
        if level:
            return int(level[1])
        values = [reader.read(image,box,s) for s in (4,5)]
        if values[0] == values[1] and (level := re.fullmatch(r"等级([1-9]\d?)",values[0])):
            return int(level[1])
        # A crop can lose the label at its edge. Never substitute a skill
        # level below the hero level, or override a conflicting crop.
        valid = {int(v[2:]) for v in values if re.fullmatch(r"等级[1-9]\d?", v)}
        if len(valid) <= 1:
            labels = reader.labels(image)
            if not isinstance(labels,(list,tuple)):
                return
            levels = [int(m[1]) for t,x,y in labels
                      if 55 <= x <= 110 and 562 <= y <= 586
                      and (m := re.fullmatch(r"等级([1-9]\d?)", t))]
            if len(levels) == 1 and (not valid or levels[0] in valid):
                return levels[0]


def describe_detail(task, image, level):
    if not isinstance(image,np.ndarray) or image.shape != (846,476,3):
        return
    names = [name for name in task.priority if is_hero(image,name)]
    # The crossed swords sometimes merge with the first digit. A tighter
    # crop can recover a blank, but must not override a different number.
    seen = set()
    for box in ((200,459,86,30),(207,460,76,29)):
        power = [task.reader.read(image,box,s) for s in (3,4)]
        seen.update(v for v in power if isinstance(v,str) and re.fullmatch(r"[1-9]\d{2,8}",v))
        if len(seen) > 1:
            return
        if seen and power[0] == power[1] and power[0] in seen:
            task.log(f"武将 · {names[0] if len(names)==1 else FIRST} {level}级，战力{power[0]}")
            return


def guided_upgrade(image):
    # Animated hand covers the price. This detection only permits dismissing the guide.
    from game_packs.sgbh.vision.task_guides import fingertips
    if _find(image, "hand", (198, 719, 160, 121), .77) is not None:
        return True
    # The pulse changes the wrist template while the fingertip stays on the button.
    tips = list(fingertips(image))
    return len(tips) == 1 and 155 <= tips[0][0] <= 320 and 686 <= tips[0][1] <= 744


def _upgrade_state(reader, image):
    # Ignore other currencies, grey buttons and red prices even if OCR drops a decimal.
    if guided_upgrade(image):
        return None, "手势遮挡升级费用"
    scroll = _find(image, "xp", (140, 705, 170, 47))
    if not scroll:
        return None, "未识别到升级费用，若无升级按钮则已达当前火炉等级上限"
    button = cv2.cvtColor(image[690:746, 136:340], cv2.COLOR_BGR2HSV)
    price = button[29:, 65:161]
    red = (price[:,:,1] > 125) & (price[:,:,2] > 135) & ((price[:,:,0] < 9) | (price[:,:,0] > 170))
    if np.mean(cv2.inRange(button, (32, 105, 95), (115, 255, 255)) > 0) < .35:
        # Disabled upgrade with a red balance. Do not infer numeric units
        # from the red digits, which often lose the 万 suffix in OCR.
        if (np.mean((button[:,:,1]<36) & (button[:,:,2]>85)) > .65
                and np.count_nonzero(red[:,:52]) >= 35
                and sum(reader.read(image,(130,687,210,35),s) == "升级" for s in (3,4,5)) >= 2):
            return None, "经验不足，升级按钮置灰且余额为红色"
        return None, "未核实蓝色升级按钮"
    if np.count_nonzero(red) > 8:
        return None, "升级费用区检测到红色像素"
    lines = reader.labels(image)
    buttons = [(x, y) for t, x, y in lines if t == "升级" and 215 < x < 260 and 690 < y < 719]
    costs = [t.split("/") for t, x, y in lines if 200 < x < 300 and 719 <= y < 744 and t.count("/") == 1]
    if len(buttons) != 1 or len(costs) != 1 or any(amount(t) is None for t in costs[0]):
        # Full-page OCR can merge the button label with its price. Read each
        # crop independently, requiring two matching values on this frame.
        captions = [reader.read(image,(130,687,210,40),s) for s in (4,5)]
        # A short fraction is centered with its scroll. The fixed crop can
        # include the icon and lose the first digit in the balance.
        price_box = (scroll[0]+14,717,95,29) if scroll[0] >= 193 else (190,719,136,30)
        prices = [reader.read(image,price_box,s) for s in (3,4,5)]
        valid = []
        for raw in prices:
            if isinstance(raw,str) and raw.count("/") == 1:
                pair = tuple(map(amount,raw.split("/")))
                if None not in pair:
                    valid.append(pair)
        if captions == ["升级","升级"] and len(valid) >= 2 and len(set(valid)) == 1:
            have, need = valid[0]
            buttons, costs = [(238,705)], [(str(have),str(need))]
    if len(buttons) == len(costs) == 1:
        have, need = map(amount, costs[0])
        if need and have is not None:
            if have > need:
                return (buttons[0], have, need), ""
            if have == need:
                return None, "经验恰好等于费用，按严格大于规则跳过"
            return None, f"经验不足（{have}/{need}）"
        return None, "升级费用数字未读清"
    return None, "升级文字或经验分数未读清"


def upgrade_offer(reader, image):
    return _upgrade_state(reader,image)[0]


def upgrade_block_reason(reader, image):
    if not isinstance(image,np.ndarray) or image.shape != (846,476,3):
        return "未取得有效武将详情截图"
    offer, reason = _upgrade_state(reader,image)
    return reason or "再次读取时升级信息已可识别，首次未核实"
