"""Collect finished troops and start one normal batch at the same camp."""

from dataclasses import dataclass
from functools import lru_cache
from game_packs.sgbh.paths import ASSETS
import re
import time

import cv2
import numpy as np

from game_packs.sgbh.tasks.beacon.beacon import locate
from game_packs.sgbh.tasks.city.construction import _back, _close_sheet, _drawer_top, _find, refill_button
from infrastructure.sampling import observe, task_capture, stable_task as _stable
from game_packs.sgbh.tasks.report.quest import match_icon, reference, return_to_town
from game_packs.sgbh.navigation.town_queue import _collapse, queue_map, white_timer

CAMPS = {"步兵营": "infantry", "弓兵营": "archer", "骑兵营": "cavalry"}


@lru_cache(None)
def sample(name):
    path = ASSETS / f"training_{name}.png"
    return cv2.imdecode(np.fromfile(path, np.uint8), 1)


def _words(reader, im, box):
    for scale in (4, 3, 5):
        yield reader.read(im, box, scale)


def _status_matches(reader, im, y, expected):
    # Read from the original frame, not the resized translucent drawer.
    # A tight crop keeps map labels and the progress bar out of the text.
    matches = 0
    for box in ((90, y-2, 54, 23), (90, y, 54, 20), (92, y+1, 48, 18)):
        for word in _words(reader, im, box):
            if word == expected:
                matches += 1
                if matches == 2:
                    return True
    return False


def _training_timer(reader, im, y):
    box = (62, y-3, 106, 25)
    pattern = r"\d{2}[:,.·][0-5]\d[:,.·][0-5]\d"
    if any(re.fullmatch(pattern, text) for text in _words(reader, im, box)):
        return True
    # Separate white clock digits from the moving green progress bar.
    return any(re.fullmatch(pattern, reader.read(im, box, scale, 165)) for scale in (4, 3))


def two_camp_drawer(reader, im, rows):
    """Only infer the end of a short list from the following section headings."""
    if set(rows) != {"步兵营","弓兵营"} or not isinstance(im,np.ndarray):
        return False
    labels = [(t,y) for t,x,y in reader.labels(np.asarray(im)[:595,:230]) if x < 90]
    return any((name == "出征队列" and abs(bottom-top-196) <= 5)
               or (name in ("同盟捐助","研究队列") and abs(bottom-top-122) <= 5)
               for title,top in labels if title in ("训兵队列","训练队列")
               for name,bottom in labels)


def training_page(task, phone):
    # A partially scrolled drawer can show all camps without the building header.
    def visible(im):
        if queue_map(im) != "城内":
            return False
        rows = queue_rows(task.reader, im)
        return rows.keys() == CAMPS.keys() or two_camp_drawer(task.reader,im,rows)
    return _drawer_top(task, phone, ready=visible)


def queue_rows(reader, im, *, busy_shortcuts=False):
    """Only the three camp icons between the training and research headings."""
    arrow = _collapse(im)
    if not arrow:
        return {}
    top = arrow[1] - 200
    panel = np.asarray(im[top:top+410, :233])
    template = reference("daily/22")
    heading = match_icon(panel[:, :90], template[303:320, 9:67], .79, (1,))
    if not heading:
        headings = [y for t,x,y in reader.labels(panel)
                    if x < 90 and t in ("训兵队列", "训练队列")]
        if len(headings) != 1:
            return {}
        heading = (0, headings[0])
    rows = {}
    for index, camp in enumerate(CAMPS):
        anchor = 344 + 47 * index
        expected = heading[1] + 33 + 47 * index
        if expected < 22 or expected + 22 > len(panel):
            continue
        icon = template[anchor-11:anchor+11, 17:42]
        pos = match_icon(panel[expected-18:expected+18, :54], icon, .78, (1,))
        if not pos:
            continue
        y = expected - 18 + pos[1]
        right = panel[y-19:y+19, 178:226]
        tick = match_icon(right, sample("tick"), .74, (1, .94, 1.06))
        text = panel[y-4:y+22, 51:177]
        green = cv2.inRange(text, (0, 130, 0), (172, 255, 157))
        if tick and cv2.countNonZero(green) > 18:
            status = (50, y-6, 128, 29)
            if _status_matches(reader, im, top+y, "待领取") or any(
                "待领取" in t for t in _words(reader, panel, status)
            ) or (
                reader.read(255-green, (0, 0, green.shape[1], green.shape[0]), 5) == "待领取"
            ):
                rows[camp] = ("待领取", (178 + tick[0], top + y - 19 + tick[1]))
            continue
        shortcut = _find(panel, "shortcut", (176, y-20, 225, y+20), .76)
        if not shortcut:
            continue
        if _find(panel, "idle", (54, y-6, 178, y+22)) or any(
            t in ("空闲", "空闲中") for t in _words(reader, panel, (60, y-5, 110, 26))
        ):
            rows[camp] = ("空闲中", (shortcut[0], top + shortcut[1]))
        elif _training_timer(reader, im, top+y) or white_timer(reader, panel, y+10):
            rows[camp] = ("训练中", (shortcut[0], top + shortcut[1]) if busy_shortcuts else None)
        elif _status_matches(reader, im, top+y, "空闲中"):
            rows[camp] = ("空闲中", (shortcut[0], top + shortcut[1]))
    return rows


def bubble(im, camp):
    if _collapse(im) or queue_map(im) != "城内":
        return
    area = im[120:624, 44:430]
    portrait = sample(CAMPS[camp])
    point = match_icon(area, portrait, .80, (1, .96, 1.04))
    if not point:
        # The floating portrait shifts by fractions of a pixel during scaling.
        # Compare the full silhouette before trying a hand-obscured helmet.
        point = match_icon(cv2.GaussianBlur(area, (5,5), 1.2),
                           cv2.GaussianBlur(portrait, (5,5), 1.2), .86, (1, .96, 1.04))
    if not point:
        # The guide finger covers the right side and the tier badge changes.
        # Match the unobstructed helmet against this camp only.
        helmet = portrait[:21, :13]
        left = match_icon(area, helmet, .86, (1, .96, 1.04))
        if not left:
            left = match_icon(cv2.GaussianBlur(area,(5,5),1),
                              cv2.GaussianBlur(helmet,(5,5),1), .87, (1, .96, 1.04))
            if left:
                # With the guiding hand over the right side require the
                # unobstructed white left edge as well as the white top.
                x, y = left[0]+51, left[1]+125
                if (im[y-10:y+10, x-23:x-18].min(axis=2) > 220).mean() < .60:
                    return
        if left:
            point = left[0]+7, left[1]+5
    if not point and camp == "弓兵营":
        # The guide covers the level-eight archer's right side at lower
        # compositor resolutions. The uncovered portrait and bubble remain.
        from game_packs.sgbh.vision.task_guides import near_target
        left = match_icon(area,sample("archer_guided"),.88,(1,.96,1.04))
        if left:
            candidate = left[0]+9,left[1]+3
            x,y = candidate[0]+44,candidate[1]+120
            if near_target(im,(x,y),34):
                point = candidate
    if point:
        x, y = point[0]+44, point[1]+120
        # A soldier portrait must sit inside the white map speech bubble.
        if (im[y-25:y-19, x-12:x+12].min(axis=2) > 220).mean() > .50:
            return x, y


def training_menu(reader, im, camp):
    # The tutorial hand covers the caption on the right. Require the soldier
    # silhouette, matching camp plaque and both other radial menu captions.
    radial = locate(im, "training_radial", (140,210,445,700), .86)
    # The expanded radial hides the entire bottom HUD, including 出城.
    # Verify the same camp plaque and both neighboring controls before
    # accepting the partially covered training icon.
    if arrow := locate(im, "research_accel", (200,315,413,707), .80):
        x,y = arrow
        name_box = (x-75,y-197,110,40)
        names = [text.replace("營","营").replace("蔭","营").replace("苣","营").strip("`、,.")
                 for box in (name_box,(x-83,y-189,96,27),(x-73,y-193,97,35)) for text in _words(reader,im,box)]
        if (names.count(camp) >= 2
                and not any(name in CAMPS and name != camp for name in names)
                and any(t == "详情" for t in _words(reader,im,(x-168,y-35,80,43)))
                and any("加速" in t for t in _words(reader,im,(x-30,y+10,75,43)))):
            partial = locate(im,"training_radial",(x+20,y-85,x+100,y+5),.78)
            if partial:
                return partial
            from game_packs.sgbh.vision.task_guides import near_target
            target = (x+56,y-46)
            if near_target(im,target,35):
                return target
    if not radial and (arrow := locate(im, "training_upgrade", (85,245,370,755), .88)):
        # The finger can cover the entire soldier. Anchor to the central
        # arrow, then independently check the camp and both captions below.
        radial = arrow[0]+80, arrow[1]-32
    if not radial and (arrow := locate(im, "research_accel", (200,315,413,707), .80)):
        # Four-button busy menu. The chevrons are only an anchor, never the target.
        x,y = arrow
        if (camp in _words(reader,im,(x-81,y-197,105,40))
                and "详情" in _words(reader,im,(x-173,y-41,72,44))
                and "加速" in _words(reader,im,(x-34,y+17,68,35))
                and "训练" in _words(reader,im,(x+24,y-41,68,44))):
            return x+56,y-46
    if radial:
        x, y = radial
        if (x >= 232 and camp in _words(reader,im,(x-137,y-152,98,43))
                and "详情" in _words(reader,im,(x-227,y+10,72,42))
                and "加速" in _words(reader,im,(x-92,y+52,72,43))):
            return x,y
        if (x >= 206 and any(t.strip("丶、`·,.").replace("苣","营").replace("營","营") == camp for t in
                             _words(reader,im,(x-121,y-170,90,36)))
                and (any(t.strip("()（）《》") == "详情" for t in _words(reader,im,(x-183,y+14,47,34)))
                     or "详情" in _words(reader,im,(x-206,y-8,86,65)))
                and ("升级" in _words(reader,im,(x-124,y+24,88,66))
                     or "加速" in _words(reader,im,(x-92,y+52,72,43)))):
            return x+4, y
    if queue_map(im) == "城内":
        lines = reader.labels(im)
        names = [(x,y) for text,x,y in lines if text.replace(" ","").lstrip("0123456789") == camp]
        buttons = [(x,y) for text,x,y in lines if text == "训练" and 145 <= x <= 445 and 240 <= y <= 730]
        targets = [(x,y-30) for x,y in buttons if any(45 <= x-a <= 165 and 100 <= y-b <= 245 for a,b in names)
                   and any(t in ("详情","加速","升级") and abs(v-y) <= 90 and abs(u-x) <= 180 for t,u,v in lines)]
        if len(targets) == 1:
            return targets[0]
    point = match_icon(im[175:737], sample("menu"), .83, (1, .96, 1.04))
    if not point:
        return
    x, y = point[0], point[1]+175
    # The radial menu places the camp plaque above and left of the training icon.
    if x < 125 or x > 437 or y < 177:
        return
    if (camp in _words(reader, im, (x-121, y-168, 90, 36))
            and ("训练" in _words(reader, im, (x-37, y+13, 74, 35))
                 or "训练" in _words(reader, im, (x-26, y+14, 52, 31)))):
        return x, y


def blank_snow_below(im, menu_point, *, allow_above=False, wall=False):
    """Find a clear snow patch outside the radial menu, buildings and HUD."""
    if not isinstance(im,np.ndarray) or im.shape != (846,476,3):
        return
    x,y = menu_point
    candidates = [(u,v) for u in range(70,431,30) for v in range(420,751,30)
                  if v >= y+125]
    # Fixed-grid candidates keep the target stable as the hand animation moves.
    candidates.sort(key=lambda p: (p[0]-(x-110))**2+(p[1]-(y+170))**2)
    if allow_above:
        above = [(u,v) for u in range(70,431,30) for v in range(180,331,30)
                 if v <= y-220]
        candidates.extend(sorted(above,key=lambda p:(p[0]-x)**2+(p[1]-(y-235))**2))
    def clear(u,v,radius):
        patch = im[v-radius:v+radius+1,u-radius:u+radius+1]
        b,g,r = patch.mean(axis=(0,1))
        return (170 <= b <= 255 and 100 <= g <= 245 and 75 <= r <= 240
                and 10 <= b-g <= 80 and 5 <= g-r <= 45
                and patch.std(axis=(0,1)).max() <= 4
                and np.ptp(patch,axis=(0,1)).max() <= 24)

    for u,v in candidates:
        if clear(u,v,20):
            return u,v
    # Water occupies the lower map at the city wall. Look between buildings
    # above the menu, retaining the snow color and texture checks.
    if wall and allow_above:
        for v in range(180, min(331, y-219), 15):
            for u in range(430,69,-15):
                if clear(u,v,16):
                    return u,v


def camp_menu_close(reader, im):
    """Closing the camp menu needs its layout, not the unreadable camp name."""
    from game_packs.sgbh.policies.gameplay import current_rules
    if not current_rules().training_blank_recovery:
        return
    training = locate(im,"training_radial",(140,210,445,700),.78)
    fast = locate(im,"research_accel",(160,290,413,707),.80)
    upgrade = locate(im,"training_upgrade",(85,245,370,755),.88)
    if training:
        for other in (fast,upgrade):
            if other and 35 <= training[0]-other[0] <= 100 and 16 <= other[1]-training[1] <= 75:
                return blank_snow_below(im,training)
    if not (training or fast or upgrade):
        return
    # Alternate menus may expose only one icon; retain the verified-name route.
    for camp in CAMPS:
        if point := training_menu(reader,im,camp):
            return blank_snow_below(im,point)


def _second_tier_badge(im, x):
    """Check the isolated white numeral, excluding the bright portrait rim."""
    from game_packs.sgbh.tasks.caravan.caravan_levels import _digit
    patch = im[439:457, x-8:x+9].min(axis=2)
    for threshold in (185, 195):
        _, labels, boxes, _ = cv2.connectedComponentsWithStats((patch > threshold).astype(np.uint8))
        digits = [(i, a, b, w, h) for i, (a, b, w, h, _) in enumerate(boxes[1:], 1)
                  if 10 <= h <= 16 and 5 <= w <= 11 and abs(a + w/2 - 8) <= 3]
        if len(digits) != 1:
            return False
        i, a, b, w, h = digits[0]
        if _digit((labels[b:b+h, a:a+w] == i).astype(np.uint8) * 255) != 2:
            return False
    return True


def _tiers(im, at_end=False, *, tuntian=False):
    """Left to right, coloured tiers precede grey locked tiers."""
    strip = cv2.cvtColor(im[364:465], cv2.COLOR_BGR2GRAY)
    disks = cv2.HoughCircles(strip, cv2.HOUGH_GRADIENT, 1, 55, param1=65, param2=19,
                             minRadius=36, maxRadius=43)
    if disks is None:
        return
    centers = sorted(round(float(x)) for x,y,_ in disks[0] if abs(y-50) <= 4 and 39 <= x <= 437)
    if (len(centers) < 4 or any(not 82 <= b-a <= 92 for a,b in zip(centers, centers[1:]))):
        return
    selected = [x for x in centers if 47 <= x <= 428 and all(
        (im[y-6:y+7, u-6:u+7].min(axis=2) > 128).sum() > 12
        for u in (x-41, x+41) for y in (373,455))]
    active = []
    locked = False
    fractions = [(cv2.cvtColor(im[392:435,x-27:x+27],cv2.COLOR_BGR2HSV)[:,:,1]>60).mean()
                 for x in centers]
    if tuntian:
        # The grey armour leaves little colour. Only accept the already
        # selected tier 2 and a complete, unambiguous locked boundary.
        if (len(centers) == 5 and selected == [centers[1]] and min(fractions[:2]) >= .20
                and max(fractions[2:]) < .03 and _second_tier_badge(im, centers[1])):
            return centers[1], True
        return
    for index,(x,fraction) in enumerate(zip(centers,fractions)):
        if fraction < .12:
            locked = True
        elif fraction > .45 and not locked:
            active.append(x)
        elif not locked and fraction >= .20 and any(value > .45 for value in fractions[index+1:]):
            # Low-tier troops can have grey rims while a higher coloured
            # tier is visibly unlocked. Never choose this ambiguous disk.
            continue
        else:
            return
    if not active:
        return "right"
    if not locked and not at_end:
        # A fifth full disk can leave only the grey rim of the next tier
        # visible. Require the same curved edge as a known locked portrait.
        start = centers[-1] + 42
        rim = sample("tiers")[22:79, 368:382]
        if start < 440 or not match_icon(im[382:447, start:], rim, .85, (1,)):
            return "left"
    if len(selected) > 1 or (selected and selected[0] not in active):
        return
    return active[-1], selected == [active[-1]]


@dataclass(frozen=True)
class Batch:
    title: str
    count: int
    missing: tuple
    button: tuple
    verified_level: int | None = None


def _running(reader, im, batch=None):
    """After submission the blue action is evidence only."""
    if "加速" not in _words(reader, im, (286,690,130,58)):
        return False
    target = re.escape(f"{batch.count}个{batch.title}") if batch else r"[1-9]\d{0,4}个(?:步兵|弓兵|骑兵|射手|弓手|弓箭手)[一-龥]{0,6}"
    pattern = r"训练中\d{1,3}[:.][0-5]\d[:.][0-5]\d正在训练" + target
    return any(re.fullmatch(pattern, t) for t in _words(reader, im, (110,593,270,60)))


def _training_cross(reader, im):
    cross = locate(im, "allytask_cross", (398, 0, 471, 438), .81)
    if cross:
        y = max(0, cross[1]-21)
        if any(t in ("加速", "练兵加速", "训练加速", "加速训练", "训练中", "获取更多")
               or re.fullmatch(r"(?:步兵|骑兵|弓兵)[一-龥]{0,6}", t)
               for t in _words(reader, im, (120,y,236,44))):
            return cross


def training_back_point(reader, im):
    if cross := _training_cross(reader, im):
        return cross
    # Leaving the form requires its clock and train caption, never a valid order.
    back = locate(im, "back", (8, 750, 140, 846))
    if not back:
        return
    if _running(reader, im) or busy_button(reader, im, None):
        return back
    for left, right, clock in ((280,442,(278,712,354,757)), (195,280,(177,712,220,757))):
        if (_find(im, "clock", clock, .77)
                and match_icon(im[680:742, left:right], sample("train"), .82, (1,.96,1.04))):
            return back
    # A tutorial hand can hide 加速 while the moving bar obscures the timer.
    # This permits only a return to the map. Confirm the batch via the drawer.
    if any(isinstance(text, str) and re.fullmatch(r"正在训练[1-9]\d{0,4}个(?:步兵|骑兵|弓兵|弓手|弓箭手|射手)[一-龥]{0,6}", text)
           for text in _words(reader, im, (151,623,205,27))):
        return back


def offer(reader, im, camp, at_end=False):
    if im.shape[:2] != (846,476):
        return
    button = match_icon(im[680:742, 280:442], sample("train"), .82, (1, .96, 1.04))
    # Lower tiers have a third (promotion) button. That layout can
    # authorize tier selection only, never a training submission.
    promotion = not button
    if promotion:
        middle = match_icon(im[680:742, 195:280], sample("train"), .82, (1, .96, 1.04))
        if not middle or not _find(im, "clock", (177, 712, 220, 757), .77):
            return
    elif not _find(im, "clock", (278, 712, 354, 757), .77):
        return
    edge = 169 if promotion else 250
    blue = cv2.inRange(im[697:744, edge:edge+45], (145,98,0), (255,215,128))
    if blue.mean() < 145:
        return
    title = next((m[0] for t in _words(reader, im, (197,307,139,52))
                  if (m := re.search(camp[:2]+r"[一-龥]{1,6}$", t))), None)
    if not title and camp == "弓兵营":
        title = next((t for t in _words(reader, im, (175,305,166,55))
                      if re.fullmatch(r"(?:弓兵|弓手|弓箭手|射手)[一-龥]{0,6}", t)), None)
    if not title and not promotion and camp in ("步兵营", "弓兵营"):
        expected = "屯田" + camp[:2]
        votes = list(_words(reader, im, (210,314,99,38)))
        if votes.count(expected) >= 2 and not any(
                t != expected and t in ("屯田步兵", "屯田弓兵", "屯田骑兵") for t in votes):
            title = expected
    if not title:
        return
    tuntian = title.startswith("屯田")
    tiers = _tiers(im, at_end, tuntian=tuntian)
    if not tiers or isinstance(tiers, str):
        return tiers
    x, highest = tiers
    if not highest:
        return (x, 414)
    if promotion:
        return
    quantity = next((int(t) for t in _words(reader, im, (316,634,74,44))
                     if re.fullmatch(r"[1-9]\d{0,4}", t)), None)
    if not quantity:
        # Narrow crop avoids the adjacent + when the count is centered.
        digits = list(_words(reader, im, (325,642,56,29)))
        quantity = next((int(t) for t in digits if digits.count(t) >= 2
                         and re.fullmatch(r"[1-9]\d{0,4}", t)), None)
        if not quantity:
            return
    missing = []
    for resource, x, y in (("food",86,570), ("wood",86,604), ("coal",310,570), ("iron",310,604)):
        if not match_icon(im[y-16:y+16, x-17:x+17], sample(resource), .78, (1, .96, 1.04)):
            return
        cost = im[y-12:y+12, x+14:x+147]
        if cv2.countNonZero(cv2.inRange(cost,(0,0,157),(135,145,255))) > 12:
            missing.append(resource)
        if (cost.min(axis=2) > 165).sum() < 45:
            return
    # The special layout only passes _tiers with a verified tier-2 badge.
    return Batch(title, quantity, tuple(missing), (280+button[0],680+button[1]),
                 verified_level=2 if tuntian else None)


def selected_level(reader, im, batch):
    if batch.verified_level is not None:
        return batch.verified_level
    tiers = _tiers(im, True)
    if not isinstance(tiers, tuple) or not tiers[1]:
        return
    x = tiers[0]
    votes = [t for t in _words(reader, im, (x-14,435,28,25)) if re.fullmatch(r"[1-9]\d?",t)]
    if len(votes) >= 2 and len(set(votes)) == 1:
        return int(votes[0])
    if getattr(im,"source_pixels",None) is None:
        return
    # WinRT commonly omits the single white digit in the coloured badge.
    # Match only that glyph, never the soldier portrait or troop count.
    def glyph(mask):
        count,labels,stats,_ = cv2.connectedComponentsWithStats(mask)
        if count < 2:
            return
        i = 1+int(np.argmax(stats[1:,4]))
        a,b,w,h,area = stats[i]
        if not (4 <= w <= 15 and 8 <= h <= 20 and area >= 20):
            return
        return cv2.resize((labels[b:b+h,a:a+w]==i).astype(np.uint8),(14,18),interpolation=cv2.INTER_NEAREST)>0
    mask = (im[437:460,x-10:x+10].min(axis=2)>185).astype(np.uint8)*255
    actual = glyph(mask)
    if actual is None:
        return
    atlas = sample("tier_digits")[:,:,0]
    scores = []
    for index in range(6):
        variants = [atlas[:,20*index:20*(index+1)]]
        if index+4 == 8:
            variants.append(sample("tier_digit8_live")[:,:,0])
        matches = [np.count_nonzero(actual & digit)/np.count_nonzero(actual | digit)
                   for variant in variants if (digit := glyph(variant)) is not None]
        if matches:
            scores.append((max(matches),index+4))
    scores.sort(reverse=True)
    if len(scores) >= 2 and scores[0][0] >= .80 and scores[0][0]-scores[1][0] >= .09:
        level = scores[0][1]
        if not votes or set(votes) == {str(level)}:
            return level


def unlock_continue(reader, im):
    if getattr(im, "shape", None) != (846,476,3):
        return
    title = reader.read(im,(165,270,146,39),3)
    if (isinstance(title,str) and re.fullmatch(r"新[士土]兵解锁[!！]?", title)
            and reader.read(im,(172,785,133,37),3) == "点击继续"):
        return 238,803


def _choose(task, phone, camp, minimum=None):
    at_end = False
    changed = False
    dismissed = False

    def selection(im):
        if point := unlock_continue(task.reader, im):
            return "解锁", point
        return offer(task.reader, im, camp, at_end)

    for _ in range(7):
        result = _stable(task, selection, 3, label="兵营训练选兵")
        if isinstance(result, tuple) and result[0] == "解锁":
            if dismissed:
                return
            dismissed = True
            task.log(f"训练 · {camp}新士兵解锁，点击继续后重新核实兵营")
            task.click(result[1], 1)
            continue
        if isinstance(result, Batch) and minimum:
            level = _stable(task, lambda im: selected_level(task.reader, im, result)
                            if offer(task.reader, im, camp, at_end) == result else None, 3)
            if not level or level < minimum:
                task.log(f"训练 · 条件不满足，最高等级 {level or '未读清'}，要求至少 {minimum} 级")
                if not level:
                    from infrastructure.frame_diagnostics import failure
                    failure(task.log,"训练",task.last_image,"最高已解锁档位数字未核实")
                return
        if isinstance(result, Batch) or result is None:
            return result
        if isinstance(result, tuple):
            if changed:
                return
            task.click(result, 1)
            changed = True
            # Selection can re-center the list. Recheck the locked boundary.
            at_end = False
            continue
        if task.stop.is_set():
            return
        old = task.last_image[380:464].copy()
        phone.request("scrollTraining", direction=result)
        if task.stop.wait(1):
            raise InterruptedError
        if cv2.absdiff(old, task.frame()[380:464]).mean() < 3:
            if result != "left":
                return
            at_end = True


def _state(db, camp, state):
    with db:
        db.execute("INSERT OR REPLACE INTO troop_training VALUES (?,?)", (camp, state))
        db.execute("CREATE TABLE IF NOT EXISTS troop_checked(camp TEXT PRIMARY KEY, stamp INTEGER)")
        db.execute("INSERT OR REPLACE INTO troop_checked VALUES (?,?)", (camp, int(time.time())))


def _leave_training(task, batch):
    """Re-read every layer, including dialogs over the running troop sheet."""
    used = set()
    confirmed = False

    def destination(im):
        if queue_map(im):
            return "地图", None
        if point := _training_cross(task.reader, im) or _close_sheet(im):
            return ("训练中" if _running(task.reader, im, batch) else "关闭"), point
        if batch and _running(task.reader, im, batch):
            return "训练中", locate(im, "back", (8,750,140,846))
        if point := training_back_point(task.reader, im):
            return "返回", point
        if point := camp_menu_close(task.reader,im):
            return "空白", point

    for _ in range(task.policy.training_exit_steps):
        result = _stable(task, destination, 4, label="兵营训练退出")
        if not result or result in used:
            break
        label, point = result
        if label == "训练中":
            confirmed = True
        if not point:
            break
        used.add(result)
        if label == "空白":
            task.log("训兵 · 点击城内空白雪地，收起兵营菜单")
        else:
            task.log("训兵 · " + ("关闭弹窗" if label == "关闭" else "退出训练页，不加速"))
        task.click(point, 1)
    return confirmed


def _submit(task, phone, db, camp, batch, minimum=None):
    """Return True once exit and verification have run, even if the result is pending."""
    if batch.missing and not task.policy.training_refill:
        task.log(f"训兵 · {camp}资源不足，已关闭补齐")
        return
    # Register before either a paid-in-resources batch or a resource sheet
    # can open. No timeout or process restart may replay this submission.
    with db:
        if not db.execute("UPDATE troop_training SET state='pending' WHERE camp=? AND state='collected'",
                          (camp,)).rowcount:
            return
    task.log(f"训兵 · {camp}最高已解锁兵种 {batch.title}，按当前数量 {batch.count} 训练")
    task.click(batch.button, 2)
    if task.policy.training_refill and (batch.missing or refill_button(task.frame())):
        point = _stable(task, refill_button, 3)
        if not point:
            task.log("训兵 · 未看到已核实的补齐弹窗，保留待核实记录")
            return
        task.log("训兵 · 使用背包资源，一键补齐所有")
        task.click(point, 2)
        close = _stable(task, lambda im: _close_sheet(im) if refill_button(im) else None, 2)
        if close:
            task.click(close, 1)
        updated = _stable(task, lambda im: offer(task.reader, im, camp, True))
        if (not isinstance(updated, Batch) or updated.missing
                or (minimum and (selected_level(task.reader, task.last_image, updated) or 0) < minimum)
                or (updated.title, updated.count) != (batch.title, batch.count)):
            task.log("训兵 · 未确认同一批次资源充足，未再次训练")
            return
        task.click(updated.button, 2)
    if _leave_training(task, batch):
        _state(db, camp, "confirmed")
        task.log(f"训兵 · 已核实{camp}正在训练{batch.count}个{batch.title}")
        return True
    page = training_page(task, phone)
    if page is not None and _stable(task, lambda im: queue_rows(task.reader, im).get(camp), 3) == ("训练中", None):
        _state(db, camp, "confirmed")
        task.log(f"训兵 · 已核实{camp}出现训练倒计时")
    else:
        task.log(f"训兵 · {camp}开训结果待核实，不重复提交")
    return True


def _same_destination(a, b):
    return a == b or (a[0] == b[0] and a[0] in ("领兵","训练") and a[1] is not None and b[1] is not None
                      and abs(a[1][0]-b[1][0]) + abs(a[1][1]-b[1][1]) <= 4)


def _guided_portrait(task, camp):
    """Two actual sightings. Bridge only a stationary bubble on the same camp."""
    anchor = patch = None
    missed = 0

    def read(im):
        nonlocal anchor, patch, missed
        point = bubble(im, camp)
        if anchor:
            x, y = anchor
            if (queue_map(im) != "城内" or _collapse(im)
                    or (im[y-25:y-19,x-12:x+12].min(axis=2) > 220).mean() <= .50
                    or (im[y-10:y+10,x-23:x-18].min(axis=2) > 220).mean() < .60
                    or cv2.absdiff(patch, im[y+40:y+99,x-40:x-6]).mean() >= 18):
                anchor = None
            elif point and _same_destination(("领兵",anchor), ("领兵",point)):
                return point
            elif not point:
                missed += 1
                if missed > task.policy.training_portrait_gap:
                    anchor = None
        if point:
            anchor, missed = point, 0
            x, y = point
            patch = im[y+40:y+99,x-40:x-6].copy()

    return observe(task_capture(task), read, attempts=6, matches=1, first_delay=.35,
                   stop=task.stop, timeout=12).value


def _open_camp(task, phone, db, camp):
    def destination(im):
        if _collapse(im):
            row = queue_rows(task.reader, im).get(camp)
            if row and row[0] == "空闲中":
                return "空闲中", row[1]
            return
        if point := training_menu(task.reader, im, camp):
            return "训练", point
        if offer(task.reader, im, camp):
            return "训练页", None
        if point := bubble(im, camp):
            return "领兵", point
        if location := queue_map(im):
            if location == "城内" and "空闲中" in seen:
                # Some shortcuts only center the map. Do not tap its center
                # blindly, or reuse coordinates from a different camp.
                labels = [(x,y) for text,x,y in task.reader.labels(im)
                          if 125 <= x <= 350 and 210 <= y <= 550
                          and re.fullmatch(rf"(?:[1-9]\d?)?{camp}(?:(?:等级)?[1-9]\d?级?)?", text)]
                if len(labels) == 1:
                    return "兵营", labels[0]
            return location, None

    seen = set()
    for _ in range(5):
        # A bare city is drawn before the guided portrait. Reopening the
        # drawer immediately would cover it and lose the claim.
        found = observe(task_capture(task), destination, attempts=6, first_delay=.35,
                        stop=task.stop, timeout=12, same=_same_destination,
                        defer=lambda stage: not seen and stage[0] == "城内").value
        if not found or found[0] in seen:
            # While the tutorial hand moves, the city becomes visible between
            # glimpses of the soldier. Use two matching portraits, never a city tap.
            if "领兵" in seen:
                return False
            point = _guided_portrait(task, camp)
            if not point:
                return False
            found = "领兵", point
        stage, point = found
        seen.add(stage)
        if stage == "训练页":
            return True
        if stage == "训练":
            task.log(f"训兵 · 已确认{camp}菜单，进入训练")
            task.click(point, 2)
            return True
        if stage == "城外":
            return_to_town(task.last_image, task.frame, task.tap, task.stop, task.log)
        elif stage == "城内":
            # The green check may have collected troops directly. Only use
            # the shortcut belonging to the same, now idle, camp.
            if training_page(task, phone) is None:
                return False
        elif stage == "兵营":
            task.click(point, 1.5)
        elif stage == "空闲中":
            task.log(f"训兵 · {camp}空闲，定位训练入口")
            _state(db, camp, "collected")
            task.click(point, 2)
        elif stage == "领兵":
            x, y = point
            # The guide hand covers the lower right until the claim completes.
            # Compare the uncovered left side of the same camp after it vanishes.
            patch = task.last_image[y+40:y+99, x-40:x-6].copy()
            task.log(f"训兵 · 已定位{camp}士兵头像，点击领取")
            task.click(point, 1.5)
            def building(im):
                if (queue_map(im) == "城内" and not _collapse(im) and not bubble(im, camp)
                        and not training_menu(task.reader, im, camp)
                        and cv2.absdiff(patch, im[y+40:y+99, x-40:x-6]).mean() < 18):
                    return x, y+65
            target = _stable(task, building, 3)
            if target:
                _state(db, camp, "collected")
                task.log(f"训兵 · 已核实头像消失，重新点击原{camp}")
                task.click(target, 2)
    return False


def collect_and_train(task, phone, db, page):
    """Visit finished camps before idle ones, refreshing after each trip."""
    from infrastructure.frame_diagnostics import failure
    if not task.policy.train_troops:
        return page
    visited = set()
    reread = False
    while page is not None and len(visited) < len(CAMPS):
        rows = queue_rows(task.reader, page)
        if not rows:
            failure(task.log,"训兵",page,"未读清兵营状态")
            break
        db.execute("CREATE TABLE IF NOT EXISTS troop_training(camp TEXT PRIMARY KEY, state TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS troop_checked(camp TEXT PRIMARY KEY, stamp INTEGER)")
        states = dict(db.execute("SELECT camp,state FROM troop_training"))
        checked = dict(db.execute("SELECT camp,stamp FROM troop_checked"))
        for camp, (status, point) in sorted(rows.items(), key=lambda row: row[1][0] != "待领取"):
            if camp in visited:
                continue
            state = states.get(camp)
            if status == "训练中" and state == "pending":
                if _stable(task, lambda im: queue_rows(task.reader, im).get(camp), 3) == rows[camp]:
                    _state(db, camp, "confirmed")
                    states[camp] = "confirmed"
            elif status == "待领取" and state in (None, "confirmed"):
                break
            elif (status == "待领取" and state in ("claiming", "collected")
                  and time.time() - checked.get(camp, 0) >= 300):
                # The previous navigation never submitted training. Recheck the
                # green claim row next poll, never replay an uncertain batch.
                break
            elif status == "空闲中" and (
                    state in ("claiming", "collected")
                    or (task.policy.train_idle_camps and state in (None, "confirmed"))):
                break
        else:
            if not visited:
                short = two_camp_drawer(task.reader,page,rows)
                partial = not short and len(rows) < len(CAMPS)
                if partial and not reread:
                    # Refresh the entire drawer once. Never merge positions across frames.
                    page = task_capture(task)(.4)
                    reread = True
                    continue
                summary = "，".join(name + (rows[name][0] if name in rows else "未读清")
                                   for name in CAMPS if not short or name in rows)
                if any(states.get(name) in ("pending","claiming","collected") for name in rows):
                    reason = "上次操作待核实，等待复查"
                elif any(status == "空闲中" for status,_ in rows.values()):
                    reason = "空闲开训未启用，条件不满足"
                else:
                    reason = "暂无可操作队列"
                if partial:
                    failure(task.log,"训兵",page,f"{summary}，{reason}")
                else:
                    task.log(f"训兵 · {summary}，{reason}")
            break
        visited.add(camp)
        if _stable(task, lambda im: queue_rows(task.reader, im).get(camp), 3) != (status, point):
            task.log(f"训兵 · {camp}队列状态变化，等待复查")
            return task.last_image
        if status == "待领取":
            _state(db, camp, "claiming")
            task.log(f"训兵 · 点击{camp}待领取绿勾，等待核实头像或空闲行")
            task.click(point, 2)
        handled = False
        if _open_camp(task, phone, db, camp):
            _state(db, camp, "collected")
            batch = _choose(task, phone, camp)
            if batch:
                handled = _submit(task, phone, db, camp, batch)
            else:
                task.log(f"训兵 · {camp}未核实最高可训等级、数量或蓝色训练按钮")
        else:
            failure(task.log, "训兵", task.last_image, f"{camp}领取或定位结果不明，等待复查")
        if not handled and not queue_map(task.frame()):
            _leave_training(task, None)
        _back(task)
        page = training_page(task, phone)
    return page


def busy_button(reader, im, camp):
    names = r"(?:步兵|骑兵|弓兵|弓手|弓箭手|射手)"
    if camp:
        names = r"(?:弓兵|弓手|弓箭手|射手)" if camp == "弓兵营" else camp[:2]
    status = rf"训练中\d{{1,3}}[:.：][0-5]\d[:.：][0-5]\d正在训练[1-9]\d{{0,4}}个{names}[一-龥]{{0,6}}"
    # The tutorial hand can obscure 速. Require the left blue edge and the running order.
    blue = cv2.inRange(im[698:741,248:287],(145,98,0),(255,215,128))
    if blue.mean() <= 145:
        return
    from game_packs.sgbh.vision.task_guides import near_target
    caption = (any(t in ("加速","加") for t in _words(reader,im,(286,690,130,58)))
               or "加" in _words(reader,im,(325,700,26,34)))
    guided = near_target(im,(350,718),36)
    if not (caption or guided):
        return
    if any(isinstance(t,str) and re.fullmatch(status,t) for t in _words(reader,im,(110,593,270,60))):
        return 350,718
    # The timer can be split by the green bar and the guide obscures 加速.
    # Require the same camp in the separate running-order line and title.
    order = rf"正在训练[1-9]\d{{0,4}}个{names}[一-龥]{{0,6}}"
    if not any(re.fullmatch(order,t) for t in _words(reader,im,(151,623,205,27))):
        return
    title = rf"[《》<>0]*{names}[一-龥]{{1,6}}"
    if not any(re.fullmatch(title,t) for t in _words(reader,im,(197,307,139,52))):
        return
    green = cv2.inRange(cv2.cvtColor(im[600:621,112:267],cv2.COLOR_BGR2HSV),(35,90,100),(90,255,255))
    labels = list(_words(reader,im,(110,593,100,30)))
    if green.mean() > 45 or any("训练中" in t for t in labels):
        return 350,718
    # The tier badge can cover 训. Require the independent order and
    # matching troop type above, plus an unambiguous running timer.
    # A fragment of 训 sometimes survives as a single vertical stroke.
    if (any(re.fullmatch(r"[丨|\\]?练中", label) for label in labels)
            or guided and sum(t.strip("》") == "川练中" for t in labels) >= 2):
        timers = list(_words(reader,im,(282,599,98,28)))
        if (len(set(timers))==1 and re.fullmatch(r"\d{1,3}:[0-5]\d:[0-5]\d",timers[0])
                and int(timers[0].replace(":",""))>0):
            return 350,718


def claim_at_camp(task, db, camp, point):
    x,y = point
    patch = task.last_image[y+40:y+99,x-40:x-6].copy()
    _state(db,camp,"claiming")
    task.log(f"训练 · 点击{camp}上方小兵头像领取")
    task.click(point,1.5)
    def claimed(im):
        if training_menu(task.reader,im,camp) or offer(task.reader,im,camp):
            return "menu"
        if queue_map(im) == "城内" and not _collapse(im) and not bubble(im,camp):
            if cv2.absdiff(patch,im[y+40:y+99,x-40:x-6]).mean() < 18:
                return "camp"
    stage = _stable(task,claimed,6)
    if not stage:
        task.log(f"训练 · {camp}领兵结果待核实，不再点击")
        return False
    _state(db,camp,"collected")
    if stage == "camp":
        task.click((x,y+74),2)
    return True


def locate_camp(task, phone, db, camp):
    from game_packs.sgbh.tasks.city.city_build import find_building
    image = task.frame()
    if queue_map(image) == "城外":
        return_to_town(image, task.frame, task.tap, task.stop, task.log)
    if queue_map(task.frame()) != "城内":
        return False
    page = training_page(task, phone)
    if page is not None:
        def locate_row(im):
            rows = queue_rows(task.reader, im, busy_shortcuts=True)
            if camp == "骑兵营" and two_camp_drawer(task.reader,im,rows):
                return "未列出",_collapse(im)
            return rows.get(camp)
        row = _stable(task, locate_row, 3)
        if row and row[0] == "未列出" and row[1]:
            task.log("训练 · 条件不满足，完整训兵队列仅有步兵营和弓兵营，本轮跳过骑兵营")
            task.click(row[1],1)
            return "未列出"
        if row and row[1]:
            if row[0] == "待领取":
                _state(db,camp,"claiming")
            task.log(f"训练 · 通过训兵队列{camp}同行{row[0]}按钮定位")
            task.click(row[1], 2)
            return True
    image = task.frame()
    if _collapse(image):
        point = _stable(task, _collapse, 3)
        if point:
            task.click(point, 1)
    if queue_map(task.frame()) == "城内":
        return find_building(task, phone, (camp,), inspect_unlabelled=True) is not None
    return False


def follow_training(task, phone, db, goal):
    from game_packs.sgbh.tasks.city.training_speed import accelerate
    from game_packs.sgbh.tasks.city.research import panel_close
    from game_packs.sgbh.tasks.report.quest import ReportRetry

    camp = goal.camp
    db.execute("CREATE TABLE IF NOT EXISTS troop_training(camp TEXT PRIMARY KEY, state TEXT)")
    state = db.execute("SELECT state FROM troop_training WHERE camp=?", (camp,)).fetchone()
    seen = set()

    def destination(im):
        if point := busy_button(task.reader,im,camp):
            return "训练中", point
        if offer(task.reader,im,camp):
            return "选兵", None
        if point := training_menu(task.reader,im,camp):
            return "训练", point
        if point := bubble(im,camp):
            return "领兵", point
        if queue_map(im) == "城内":
            labels = [(x,y) for text,x,y in task.reader.labels(im)
                      if 68 <= x <= 393 and 119 <= y <= 636
                      and re.fullmatch(rf"(?:[1-9]\d?)?{camp}(?:(?:等级)?[1-9]\d?级?)?",text.replace(" ",""))]
            if len(labels) == 1:
                return "兵营", labels[0]

    located = False
    searched = False
    for _ in range(9):
        found = _stable(task,destination,6,same=_same_destination)
        if not found or found[0] in seen:
            if not located and not (state and state[0] in ("pending", "claiming")):
                located = True
                location = queue_map(task.frame()) and locate_camp(task, phone, db, camp)
                if location == "未列出":
                    break
                if location:
                    seen.discard("兵营")
                    continue
            if located and not searched and not (state and state[0] in ("pending", "claiming")) and queue_map(task.frame()) == "城内":
                searched = True
                image = task.frame()
                if _collapse(image):
                    point = _stable(task, _collapse, 3)
                    if point:
                        task.click(point, 1)
                from game_packs.sgbh.tasks.city.city_build import find_building
                if find_building(task, phone, (camp,), inspect_unlabelled=True):
                    seen.discard("兵营")
                    continue
            from infrastructure.frame_diagnostics import failure
            failure(task.log,"训练",task.last_image,f"{camp}定位或状态未核实，不重复点击")
            break
        stage, point = found
        seen.add(stage)
        if state and state[0] in ("pending","claiming"):
            task.log(f"训练 · {camp}上次结果待核实，不重复提交")
            break
        if stage == "领兵":
            if not claim_at_camp(task,db,camp,point):
                break
            continue
        if stage == "训练中":
            task.log(f"训练 · {camp}已有队列，核对练兵加速")
            task.click(point, 2)
            if not accelerate(task,db,goal):
                break
            if not _stable(task,lambda im: True if offer(task.reader,im,camp) else None,6):
                close = _stable(task,lambda im: panel_close(task.reader.labels(im),im,"练兵加速"),3)
                if close:
                    task.click(close,1)
                arrived = _stable(task,destination,4,same=_same_destination)
                if arrived and arrived[0] in ("领兵","兵营","训练","选兵"):
                    seen.difference_update(("领兵","兵营","训练","选兵"))
                    continue
                if queue_map(task.frame()) == "城内":
                    located = searched = False
                    seen.difference_update(("领兵","兵营","训练","选兵"))
                    continue
                task.log("训练 · 加速结果待核实，未确认同兵营空闲，不重复使用")
                break
            task.log(f"训练 · 已核实{camp}恢复空闲")
            stage = "选兵"
        if stage == "选兵":
            batch = _choose(task,phone,camp,goal.level)
            if not batch:
                task.log(f"训练 · 未核实{camp}最高可用兵种和数量，跳过")
                break
            _state(db,camp,"collected")
            _submit(task,phone,db,camp,batch,goal.level)
            break
        task.log(f"训练 · 点击{camp}的{stage}入口")
        task.click(point,2)
    image = task.frame()
    if not queue_map(image) and camp_menu_close(task.reader,image):
        from game_packs.sgbh.navigation.return_path import restore_known
        if not restore_known(task.reader,task.frame,task.tap,task.stop,task.log):
            raise ReportRetry("训练 · 兵营环形菜单未确认返回地图")
        return
    if not queue_map(image):
        if "训练中" in seen:
            close = _stable(task,lambda im: panel_close(task.reader.labels(im),im,"练兵加速"),3)
            if close:
                task.click(close,1)
        _leave_training(task,None)
    if not queue_map(task.frame()):
        from game_packs.sgbh.navigation.return_path import restore_known
        if not restore_known(task.reader, task.frame, task.tap, task.stop, task.log):
            raise ReportRetry("训练 · 未核实返回地图")
