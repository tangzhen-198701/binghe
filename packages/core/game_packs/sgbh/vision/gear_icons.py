"""Visual checks for worn gear on the calibrated 476 × 846 game view."""
import cv2
import numpy as np

from game_packs.sgbh.tasks.report.quest import reference


def _badges(image):
    """Reject red text, long strips, square artwork and dimmed notifications."""
    mask = cv2.inRange(image, (0, 0, 175), (70, 80, 255))
    for contour in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x,y,w,h = cv2.boundingRect(contour)
        if not (9 <= min(w,h) and max(w,h) <= 21 and abs(w-h) <= 3):
            continue
        _, radius = cv2.minEnclosingCircle(contour)
        if cv2.contourArea(contour) < .69 * np.pi * radius**2:
            continue
        red = mask[y:y+h,x:x+w] > 0
        if red.mean() >= .58 and image[y:y+h,x:x+w,2][red].mean() >= 200:
            yield x+w//2, y+h//2


def _sides(edges, vertical):
    def line(n):
        return np.ones((n,1) if vertical else (1,n), np.uint8)
    joined = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, line(3))
    return cv2.morphologyEx(joined, cv2.MORPH_OPEN, line(16)) > 0


def _slot(vertical, horizontal, x, y):
    # A badge covers the corner. Locate the four straight runs independently
    # instead of using a contour whose bounds may include the notification.
    xs = np.flatnonzero(vertical[y+9:y+39].sum(axis=0) >= 18)
    ys = np.flatnonzero(horizontal[:,x-39:x-9].sum(axis=1) >= 18)
    best = None
    score = .72
    for right in xs[abs(xs-x) <= 9]:
        # Exclude the smaller 40–45 px HUD shortcuts.
        for left in xs[(xs >= right-102) & (xs <= right-47)]:
            width = right-left
            for top in ys[abs(ys-y) <= 9]:
                for bottom in ys[(abs(ys-top-width) <= 5) & (ys >= top+45)]:
                    sides = (*vertical[top+6:bottom-6, [left,right]].mean(axis=0),
                             *horizontal[[top,bottom], left+6:right-6].mean(axis=1))
                    if min(sides) < .55:
                        continue
                    quality = np.mean(sides) - .015*(abs(right-x)+abs(top-y)+abs(bottom-top-width))
                    if quality > score:
                        score = quality
                        best = tuple(map(int,(left,top,right,bottom)))
    return best


def _occupied(image, box):
    left,top,right,bottom = box
    # Ignore the border, bottom level and centre '+' of an empty slot.
    dx,dy = (right-left)//6, (bottom-top)//6
    core = image[top+dy:bottom-dy,left+dx:right-dx]
    h,w = core.shape[:2]
    y,x = np.ogrid[:h,:w]
    corners = core[(abs(x-w//2) > w*.13) & (abs(y-h//2) > h*.13)]
    low, high = np.percentile(corners, (5,95), axis=0)
    return high.max() >= 155 and (high-low).max() >= 55


def red_slots(image, bottom_y):
    """Locate marked item centres above the wear buttons, in reading order."""
    if image.shape != (846,476,3) or not 480 <= bottom_y <= 770:
        return []
    badges = [(x,y) for x,y in _badges(image) if x >= 40 and 120 <= y < bottom_y-60]
    if not badges:
        return []
    edges = cv2.Canny(cv2.GaussianBlur(image, (3,3), .6), 35, 75)
    vertical, horizontal = _sides(edges, True), _sides(edges, False)
    slots = set()
    for x,y in badges:
        box = _slot(vertical, horizontal, x, y)
        if box and box[3] < bottom_y-24 and _occupied(image, box):
            left,top,right,bottom = box
            slots.add(((left+right)//2, (top+bottom)//2))
    return sorted(slots, key=lambda p: (p[1],p[0]))


def empty_slots(image, bottom_y):
    # Absence of a recognized item alone is not evidence of an empty slot.
    y = bottom_y - 97
    for x in (93, 189, 285, 381):
        center = image[y-17:y+17, x-17:x+17]
        if center.shape != (34, 34, 3) or cv2.inRange(center, (0,180,0), (145,255,175)).mean() <= 55:
            return False
    return True


def worn_slots(image, bottom_y):
    """Four standard slots only. Include unmarked gear, exclude empty green pluses."""
    slots = [p for p in red_slots(image,bottom_y) if 60 <= bottom_y-p[1] <= 185]
    for x in (93,189,285,381):
        y = bottom_y-97
        if any(abs(sx-x)<18 and abs(sy-y)<18 for sx,sy in slots):
            continue
        tile = image[y-39:y+39,x-39:x+39]
        if tile.shape != (78,78,3):
            continue
        plus = cv2.inRange(tile[22:56,22:56], (0,180,0), (145,255,175))
        if plus.mean() > 55:
            continue
        if (_occupied(image,(x-38,y-38,x+38,y+38))
                and np.mean(tile[23:59,3:8].max(axis=2)>155) > .68):
            slots.append((x,y))

    def order(point):
        x,y = point
        edge = cv2.cvtColor(image[y-13:y+24,x-35:x-30], cv2.COLOR_BGR2HSV)
        h,s,v = np.median(edge,axis=(0,1))
        tier = 3
        if s > 75 and v > 130:
            if 5 <= h <= 29:
                tier = 0
            elif 120 <= h <= 160:
                tier = 1
            elif 90 <= h < 120:
                tier = 2
        return tier,x
    return sorted(slots,key=order)


def selected_materials(image):
    """Read tile borders only where a red remove button marks a selected item."""
    if getattr(image,"shape",None) != (846,476,3):
        return ()
    result = []
    for y in (445,530,615):
        for x in (95,180,264,349,434):
            badge = image[y-10:y+10,x-10:x+10]
            red = cv2.inRange(badge,(15,25,155),(120,135,255))
            white = cv2.inRange(badge,(210,210,210),(255,255,255))
            if red.mean() < 115 or red.mean() < 2*white.mean():
                continue
            if np.max(np.count_nonzero(white[6:14,3:17],axis=1)) < 7:
                result.append("未知")
                continue
            edge = image[y+15:min(y+40,635),x-56:x-49]
            h,s,v = np.median(cv2.cvtColor(edge,cv2.COLOR_BGR2HSV),axis=(0,1))
            kind = "未知"
            if v >= 140 and s > 90:
                for label,lo,hi in (("传奇",5,29),("史诗",120,158),("稀有",90,117),("绿装",35,83)):
                    if lo <= h <= hi:
                        kind = label
                        break
            elif s < 55 and v >= 95:
                kind = "灰装"
            result.append(kind)
    return tuple(result)


def red_button(image, point):
    """Bind a notification to the coloured button containing the OCR label."""
    if not point or image.shape != (846,476,3):
        return False
    px,py = point
    colours = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(colours, (12,90,140), (125,255,255))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3,3), np.uint8))
    for contour in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x,y,w,h = cv2.boundingRect(contour)
        if not (65 <= w <= 235 and 28 <= h <= 80 and 1.45 <= w/h <= 5.5
                and abs(px-x-w/2) <= .22*w and abs(py-y-h/2) <= .31*h
                and np.count_nonzero(mask[y:y+h,x:x+w]) >= .48*w*h):
            continue
        return any(abs(cx-x-w) <= 11 and abs(cy-y) <= 10 for cx,cy in _badges(image))
    return False


def same_equipment(detail, panel, action):
    """The upgrade sheet can omit the name. Compare the art, excluding both level labels."""
    if detail.shape != (846,476,3) or panel.shape != detail.shape:
        return False
    tile = detail[228:261,40:97]
    if tile.std(axis=(0,1)).max() < 30:
        return False
    y = 145 if action == "强化" else 193
    search = panel[y-6:y+39,202:271]
    error = cv2.matchTemplate(search,tile,cv2.TM_SQDIFF_NORMED).min()
    return error < .035


def forge_stone(image):
    """Check the white hammer on the orange stone and reject red or additional costs."""
    if image.shape != (846,476,3):
        return False
    area = image[527:620,110:366]
    orange = cv2.inRange(cv2.cvtColor(area,cv2.COLOR_BGR2HSV), (8,130,150),(29,255,255))
    boxes = [cv2.boundingRect(c) for c in cv2.findContours(orange,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]]
    cards = [(x,y,w,h) for x,y,w,h in boxes if w >= 50 and h >= 50]
    if len(cards) != 1:
        return False
    x,y,w,h = cards[0]
    if not (70 <= w <= 82 and 70 <= h <= 82 and abs(x+w/2-128) <= 4 and abs(y+h/2-46) <= 4):
        return False
    tile = cv2.resize(area[y:y+h,x:x+w],(78,78))
    if np.count_nonzero(cv2.inRange(tile[56:75,8:-8],(0,0,155),(99,88,255))) > 4:
        return False
    head = np.zeros((54,78),np.uint8)
    cv2.line(head,(28,20),(47,25),255,6)
    cv2.line(head,(37,23),(31,48),255,4)
    white = cv2.inRange(tile[:54],(168,205,225),(255,255,255))
    for shape in (head, np.zeros_like(head)):
        if not shape.any():
            cv2.line(shape,(27,24),(44,30),255,8)
            cv2.line(shape,(35,29),(28,48),255,4)
        if cv2.matchTemplate(white,shape[14:53,21:54],cv2.TM_CCORR_NORMED)[10:19,17:26].max() >= .68:
            return True
    return False


def close_corner(image):
    """Only one lit brown X in a popup's upper-right corner is actionable."""
    if image.shape != (846,476,3):
        return None
    try:
        template = reference("main_close")
    except (OSError, ValueError, cv2.error):
        return None
    area = image[10:420,355:]
    found = None
    for scale in (1,.95,1.05):
        icon = cv2.resize(template, None, fx=scale, fy=scale)
        h,w = icon.shape[:2]
        strokes = icon[:,:,2] < 95
        scores = cv2.matchTemplate(area, icon, cv2.TM_CCOEFF_NORMED)
        for y,x in np.argwhere(scores >= .91):
            region = area[y:y+h,x:x+w]
            blue,green,red = region[strokes].mean(axis=0)
            if not (50 <= red <= 105 and red >= green+18 and green >= blue+8
                    and region[~strokes,2].mean() >= 115):
                continue
            point = int(x)+355+w//2, int(y)+10+h//2
            if found and max(abs(a-b) for a,b in zip(found,point)) > 3:
                return None
            found = found or point
    return found
