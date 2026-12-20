"""Follow the game-recommended building from an idle hammer row."""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import re

import cv2
import numpy as np

from main_task import building_icon
from quest import ReportRetry, match_icon, reference
from town_queue import _collapse, drawer_handle, queue_map


@lru_cache(None)
def _sample(key):
    file = Path(__file__).with_name("beacon_assets") / f"construction_{key}.png"
    return cv2.imdecode(np.fromfile(file, np.uint8), 1)


def _find(im, key, box, minimum=.84):
    x,y,right,bottom = box
    area = im[max(0,y):bottom, max(0,x):right]
    sample = _sample(key)
    h,w = sample.shape[:2]
    if area.shape[0] < h or area.shape[1] < w:
        return
    _,score,_,(u,v) = cv2.minMaxLoc(cv2.matchTemplate(area,sample,cv2.TM_CCOEFF_NORMED))
    if score >= minimum and area[v:v+h,u:u+w].mean() >= .79*sample.mean():
        return max(0,x)+u+w//2, max(0,y)+v+h//2


def _blue(area):
    return area.size and cv2.inRange(area,(145,98,0),(255,215,128)).mean() > 135


def construction_heading(im):
    arrow = _collapse(im)
    if arrow:
        y = arrow[1]-210
        return (_find(im,"heading",(0,y,104,y+65),.79)
                or _find(im,"top",(0,y,104,y+65),.82))


def idle_build(im):
    heading = construction_heading(im)
    if not heading:
        return
    # Require all three marks in the same row and only under 建造队列.
    for offset in (42,89):
        y = heading[1]+offset
        idle = _find(im,"idle",(53,y-17,173,y+18))
        if not idle:
            continue
        y = idle[1]
        hammer = _find(im,"hammer",(0,y-32,60,y+14),.77)
        go = _find(im,"shortcut",(162,y-33,232,y+10),.75)
        if hammer and go and abs(hammer[1]-go[1]) <= 6:
            return go


def _identity(reader, im, box):
    for scale in (4,5,3):
        text = reader.read(im,box,scale)
        match = re.fullmatch(r"([\u4e00-\u9fff]{2,10})等级([1-9]\d?)", text)
        if match:
            return match[1], int(match[2])


def recommended(reader, im):
    # The hand often obscures the tip of the arrow. Avoid the lower furniture button.
    point = (_find(im,"guide",(365,150,466,595),.78)
             or match_icon(im,reference("build_up"),.87,(1,)))
    if not point or not 380 <= point[0] <= 445:
        return
    y = point[1]
    if not (_blue(im[y-14:y+14,361:388]) and _blue(im[y-14:y+9,434:456])):
        return
    name = _identity(reader, im, (4,y-21,200,39))
    if name:
        return name, (409,y)


@dataclass(frozen=True)
class Upgrade:
    identity: tuple
    button: tuple
    requirements: tuple
    missing: tuple


def _red_cross(tile):
    mask = cv2.inRange(tile,(0,0,162),(150,148,255))
    for contour in cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]:
        x,y,w,h = cv2.boundingRect(contour)
        if 12 <= w <= 30 and 12 <= h <= 30 and abs(w-h) <= 5:
            square = cv2.resize(mask[y:y+h,x:x+w], (17,17))
            if (square.trace(dtype=int) > 2700 and np.fliplr(square).trace(dtype=int) > 2700
                    and square.mean() < 185):
                return True
    return False


def _resource(im, y):
    for key in ("wood","food","coal","iron"):
        if _find(im,key,(40,y-19,89,y+20),.75):
            return key


def upgrade_panel(reader, im):
    header = _find(im,"conditions",(144,170,335,610),.79)
    if not header:
        return
    cross = building_icon(im,"x") or building_icon(im,"cross")
    if not cross or cross[0] < 425 or cross[1] >= header[1]-20:
        return
    identity = _identity(reader,im,(133,cross[1]-19,210,40))
    if not identity:
        return
    clock = _find(im,"clock",(262,738,362,839),.78)
    if not clock:
        return
    y = clock[1]-10
    blue = im[y-17:y+18,251:447]
    if not (_blue(blue[:,:40]) and _blue(blue[:,-34:])):
        return
    # The normal button has a timer; the gold instant completion is on the left.
    if not (_find(im,"timed",(293,y-27,400,y+10),.77)
            or reader.read(im,(302,y-22,90,28),4) == "升级"):
        return
    requirements, missing = [], []
    for index in range(9):
        cy = header[1]+32+round(index*39.5)
        if cy+17 >= y-28:
            return
        # The table alternates two blue backgrounds. A clipped or unmarked
        # row is unknown, never implicitly satisfied.
        strip = im[cy-6:cy+6,16:38]
        if cv2.inRange(strip,(84,56,35),(109,82,65)).mean() < 160:
            if im[cy-14:cy+14,40:409].max() > 155:
                return
            break
        tile = im[cy-17:cy+17,287:338]
        green = _find(im,"check",(285,cy-17,338,cy+17),.78)
        red = _red_cross(tile)
        if bool(green) == red:
            return
        kind = _resource(im,cy)
        if red:
            if not kind:
                return  # Building level or other non-resource prerequisite.
            missing.append(kind)
        requirements.append(kind or "building")
    else:
        return
    if requirements:
        return Upgrade(identity,(347,y),tuple(requirements),tuple(missing))


def refill_button(im):
    """Recognize only the resource-pack sheet, not shop offers or single-use buttons."""
    title = _find(im,"refill_title",(160,42,318,335),.8)
    button = _find(im,"refill_button",(137,570,339,846),.82)
    if not title or not button or button[1]-title[1] < 340:
        return
    x,y = button
    if not _blue(im[y-12:y+10,x-108:x-77]) or not _blue(im[y-12:y+10,x+77:x+108]):
        return
    # The four basic resource tabs sit just above the single blue action.
    strip = im[y-90:y-37,:]
    green = cv2.inRange(strip,(0,173,0),(162,255,154))
    if not all(cv2.countNonZero(green[:,cx-18:cx+18]) > 34 for cx in (112,228,345,460)):
        return
    return button


def _stable(task, read, tries=5):
    previous = None
    for _ in range(tries):
        if task.stop.wait(.35):
            raise InterruptedError
        current = read(task.frame())
        if current and current == previous:
            return current
        previous = current


def _drawer_top(task, phone):
    image = task.frame()
    location = queue_map(image)
    if not location:
        return
    if not _collapse(image):
        handle = drawer_handle(image)
        if not handle or drawer_handle(task.frame()) != handle or queue_map(task.last_image) != location:
            return
        task.click(handle,1)
    for attempt in range(5):
        image = task.frame()
        if not _collapse(image) or queue_map(image) != location:
            return
        if construction_heading(image):
            return image
        if attempt < 4:
            if task.stop.is_set():
                raise InterruptedError
            phone.request("scrollTown", direction="up")
            if task.stop.wait(1):
                raise InterruptedError


def _close_sheet(im):
    title = _find(im,"refill_title",(160,42,318,335),.8)
    header = _find(im,"conditions",(144,170,335,610),.79)
    if not (title or header):
        return
    point = building_icon(im,"x") or building_icon(im,"cross")
    if not point or point[0] <= 425:
        return
    if title:
        if abs(point[1]-title[1]) <= 8:
            return point
    elif point[1] < header[1]-20:
        return point


def _back(task):
    image = task.frame()
    if _collapse(image):
        point = _stable(task, _collapse, 3)
        if point:
            task.click(point,1)
            image = task.frame()
    if queue_map(image) and not _collapse(image):
        return
    # Only close a positively identified building or supply panel. Never
    # reuse a close location on an unrelated confirmation.
    for _ in range(2):
        point = _stable(task,_close_sheet,2)
        if not point:
            break
        task.click(point,1)
        if queue_map(task.frame()):
            return
    if task.recover_map:
        task.recover_map(wait_queue=False)
    else:
        raise ReportRetry("建造 · 尚未确认返回地图，暂不操作其他任务")


def _started(task, phone, identity):
    name, level = identity
    for _ in range(4):
        image = task.frame()
        if queue_map(image):
            page = _drawer_top(task,phone)
            if page is None:
                return False
            top = construction_heading(page)[1]
            lines = task.reader.labels(np.asarray(page[top+10:top+109,:206]))
            return any(name+"升级中" in text for text,_,_ in lines)
        if building_icon(image,"progress") and building_icon(image,"speed"):
            if any(name+"等级"+str(level) in t for t,_,_ in task.reader.labels(image)):
                return True
        if task.stop.wait(.6):
            raise InterruptedError
    return False


def _submit(task, phone, db, offer, allow_refill):
    name, level = offer.identity
    if offer.missing and not allow_refill:
        task.log("建造 · 资源不足，已关闭一键补齐，跳过升级")
        return
    # Persist before the first interaction that might spend anything. A lost
    # screenshot or a restart must never authorize a second submission.
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS construction(
            name TEXT, level INTEGER, state TEXT, PRIMARY KEY(name,level))""")
        inserted = db.execute("INSERT OR IGNORE INTO construction VALUES(?,?,'pending')",
                              offer.identity).rowcount
    if not inserted:
        task.log(f"建造 · {name} {level}级已提交过，不重复升级或补齐")
        return
    task.click(offer.button,2)
    if offer.missing:
        refill = _stable(task,refill_button)
        if not refill:
            task.log("建造 · 未核实一键补齐所有按钮，保留待核实记录")
            return
        task.log("建造 · 仅点击一次「一键补齐所有」，使用已有资源道具")
        task.click(refill,2)
        def after_fill(im):
            if _find(im,"refill_title",(160,42,318,335),.8):
                return _close_sheet(im)
            return upgrade_panel(task.reader,im)

        updated = _stable(task,after_fill)
        if isinstance(updated,tuple):  # 获取更多 stayed open. Only dismiss it.
            task.click(updated,1)
            updated = _stable(task,lambda im: upgrade_panel(task.reader,im))
        if (not updated or updated.identity != offer.identity or updated.missing
                or updated.requirements != offer.requirements):
            task.log("建造 · 未确认原建筑条件全部满足，不再点击")
            return
        task.log(f"建造 · {name} 资源已补齐，开始普通升级")
        task.click(updated.button,2)
    if _started(task,phone,offer.identity):
        with db:
            db.execute("UPDATE construction SET state='confirmed' WHERE name=? AND level=?",
                       offer.identity)
        task.log(f"建造 · 已确认{name}升级中")
    else:
        task.log("建造 · 未确认开工，保留待核实记录，不重复提交")


def run_idle(task, phone, db, allow_refill, *, build=True):
    """Service completed training first, then at most one idle building."""
    image = _drawer_top(task,phone)
    if image is not None and task.policy.train_troops:
        from troop_training import collect_and_train
        image = collect_and_train(task, phone, db, image)
    if image is None and not _collapse(task.last_image):
        return
    def follow():
        if image is None or not idle_build(image):
            task.log("建造 · 未发现可核实的空闲建造队列")
            return
        point = _stable(task,idle_build)
        if not point:
            return
        task.log("建造 · 已确认空闲建造队列，查看游戏推荐")
        task.click(point,3)
        guided = _stable(task,lambda im: recommended(task.reader,im))
        if not guided:
            task.log("建造 · 未核实建筑名称和引导箭头，跳过")
            return
        identity, point = guided
        task.log(f"建造 · 推荐{identity[0]} {identity[1]}级，核对升级前置条件")
        task.click(point,2)
        offer = _stable(task,lambda im: upgrade_panel(task.reader,im))
        if not offer or offer.identity != identity:
            task.log("建造 · 建筑不符、前置条件未满足或按钮未读清，跳过")
            return
        from gameplay import current_rules
        from building_memory import remember
        if current_rules().remember_buildings:
            remember({identity[0].replace("伐木场","伐木厂"): identity[1]}, "升级详情", task.log)
        _submit(task,phone,db,offer,allow_refill)

    if build:
        follow()
    if not task.stop.is_set():
        _back(task)
