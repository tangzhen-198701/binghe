"""Follow the game-recommended building from an idle hammer row."""
from dataclasses import dataclass
from functools import lru_cache
from game_packs.sgbh.paths import ASSETS
import re

from infrastructure.sampling import stable_task as _stable
import cv2
import numpy as np

from game_packs.sgbh.tasks.report.main_task import building_icon
from game_packs.sgbh.tasks.report.quest import ReportRetry, match_icon, reference
from game_packs.sgbh.navigation.town_queue import _collapse, drawer_handle, queue_map


@lru_cache(None)
def _sample(key):
    file = ASSETS / f"construction_{key}.png"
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
                or _find(im,"top",(0,y,104,y+65),.82)
                or (_find(im,"top",(0,y,104,y+65),.73)
                    and _find(im,"heading",(0,y,104,y+65),.74)))


def idle_build(im, reader=None):
    heading = construction_heading(im)
    if not heading:
        return
    # Require all three marks in the same row and only under 建造队列.
    for offset in (42,89):
        y = heading[1]+offset
        box = (53,y-17,173,y+18)
        idle = _find(im,"idle",box)
        if not idle and reader is not None:
            # The map shows through the idle caption. A weak template alone
            # never authorizes opening a slot (the locked row has an arrow too).
            idle = _find(im,"idle",box,.68)
            if idle:
                x,cy = idle
                reads = (reader.read(im,(x-27,cy-12,54,23),s) for s in (4,3,5))
                if sum(word == "空闲中" for word in reads) < 2:
                    continue
        if not idle:
            continue
        y = idle[1]
        hammer = _find(im,"hammer",(0,y-32,60,y+14),.77)
        go = _find(im,"shortcut",(162,y-33,232,y+10),.75)
        if hammer and go and abs(hammer[1]-go[1]) <= 6:
            return go


def occupied_slots(reader, im):
    """Read-only evidence for a skip. Never use these strings to click."""
    from game_packs.sgbh.navigation.town_queue import white_timer
    heading = construction_heading(im)
    if not heading:
        return
    rows = []
    for offset in (42,89):
        y = heading[1]+offset
        box = (62,y-12,110,24)
        status = white_timer(reader,np.asarray(im),y) or reader.read(im,box,4,195)
        if not re.fullmatch(r"点击解锁|未解锁|(?:[1-9]\d?天)?\d{2}:[0-5]\d:[0-5]\d", status):
            return
        rows.append(status)
    return "、".join(rows)


def _identity(reader, im, box):
    readings = set()
    for scale in (4,5,3):
        text = reader.read(im,box,scale).replace("倉库", "仓库")
        match = re.fullmatch(r"([\u4e00-\u9fff]{2,10})等级([1-9]\d?)", text)
        if match:
            identity = match[1], int(match[2])
            if identity in readings:
                return identity
            readings.add(identity)


def housing_guide(reader, im):
    """Identify the residence and the hand above the furniture controls."""
    from game_packs.sgbh.vision.task_guides import fingertips
    from game_packs.sgbh.policies.gameplay import current_rules
    if not current_rules().guide_target_assist:
        return
    tips = list(fingertips(im))
    if len(tips) != 1:
        return
    x, y = tips[0]
    if not (380 <= x <= 445 and 180 <= y <= 510 and _blue(im[y-10:y+18,361:388])):
        return
    identity = _identity(reader,im,(4,y-14,200,39))
    if not identity or not re.fullmatch("民居[甲乙丙丁戊己庚辛壬癸]?",identity[0]):
        return
    if (reader.read(im,(153,y+94,170,42),4) == "当前选择"
            and re.fullmatch(r"需要建筑等级达到:?[1-9]\d?级",reader.read(im,(109,y+257,270,45),4))):
        return identity,y


def housing_backdrop(reader, im):
    """Dismiss a guided residential furniture panel without tapping either upgrade."""
    if guide := housing_guide(reader, im):
        return 238,guide[1]-45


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


def upgrade_panel(reader, im, *, diagnostics=None):
    def blocked(reason):
        if diagnostics is not None:
            diagnostics.append(reason)

    header = _find(im,"conditions",(144,170,335,610),.79)
    if not header:
        return blocked("未识别升级条件标题")
    cross = building_icon(im,"x") or building_icon(im,"cross")
    if not cross or cross[0] < 425 or cross[1] >= header[1]-20:
        return blocked("未核实升级面板关闭按钮")
    identity = _identity(reader,im,(133,cross[1]-19,210,40))
    if not identity:
        # A wide title can be clipped on a resampled frame. Only use a
        # complete name and level agreed by independent scale readings.
        box = (118,cross[1]-21,240,44)
        matches = [m.groups() for scale in (3,4,5)
                   if (m := re.fullmatch(r"([一-龥]{2,10})等级([1-9]\d?)", reader.read(im,box,scale)))]
        if len(matches) < 2 or len(set(matches)) != 1:
            return blocked("未读清建筑名称和当前等级")
        identity = matches[0][0], int(matches[0][1])
    clock = _find(im,"clock",(262,738,362,839),.78)
    if not clock:
        return blocked("未核实普通升级计时图标")
    y = clock[1]-10
    blue = im[y-17:y+18,251:447]
    # On the guided panel the hand can hide the right half of the label
    # and part of the button. Require both the outer rim and the timed glyph.
    timed = _find(im,"timed",(293,y-27,400,y+10),.77)
    if not (_blue(blue[:,:40]) and (_blue(blue[:,-34:]) or
            (timed and _blue(im[y-14:y+8,438:452])))):
        return
    # The normal button has a timer; the gold instant completion is on the left.
    from game_packs.sgbh.vision.task_guides import near_target
    if not (timed or near_target(im, (347,y), 40)
            or reader.read(im,(302,y-22,90,28),4) == "升级"):
        return
    requirements, missing = [], []
    for index in range(9):
        cy = header[1]+32+round(index*39.5)
        # A four-row sheet ends at the original-time caption above the buttons.
        if requirements and y-50 <= cy <= y-30 and not _blue(im[cy-5:cy+5,16:38]) and (
                cv2.inRange(im[cy-5:cy+5,16:38],(84,56,35),(109,82,65)).mean() < 40
                or cv2.inRange(im[cy-7:cy+7,20:220],(87,55,32),(93,61,38)).mean() > 235):
            break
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
            return blocked(f"第{index+1}行条件标记未核实")
        kind = _resource(im,cy)
        if red:
            if not kind:
                return blocked(f"第{index+1}行前置条件未满足或资源类型未核实")
            missing.append(kind)
        requirements.append(kind or "building")
    else:
        return
    if requirements:
        return Upgrade(identity,(347,y),tuple(requirements),tuple(missing))


def refill_button(im, tabs=4):
    """Recognize only the resource-pack sheet, not shop offers or single-use buttons."""
    title = _find(im,"refill_title",(160,42,318,335),.8)
    button = _find(im,"refill_button",(137,570,339,846),.82)
    if not title or not button or button[1]-title[1] < 340:
        return
    x,y = button
    if not _blue(im[y-12:y+10,x-108:x-77]) or not _blue(im[y-12:y+10,x+77:x+108]):
        return
    if tabs not in range(1,5):
        return
    strip = im[y-90:y-37,:]
    green = cv2.inRange(strip,(0,173,0),(162,255,154))
    if not all(cv2.countNonZero(green[:,cx-18:cx+18]) > 34 for cx in (112,228,345,460)[:tabs]):
        return
    return button


def _drawer_top(task, phone, *, ready=None):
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
        if attempt == 0 and not _collapse(image) and queue_map(image) == location and drawer_handle(image):
            # The first post-click capture can still show the closed drawer.
            if task.stop.wait(.45):
                raise InterruptedError
            image = task.frame()
        if not _collapse(image) or queue_map(image) != location:
            return
        if construction_heading(image) or (ready and ready(image)):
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
    if not reserve_upgrade(db, offer.identity):
        task.log(f"建造 · {name} {level}级已提交过，不重复升级或补齐")
        return
    _apply_upgrade(task, phone, db, offer)


def reserve_upgrade(db, identity):
    # Persist before the first interaction that might spend anything. A lost
    # screenshot or a restart must never authorize a second submission.
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS construction(
            name TEXT, level INTEGER, state TEXT, PRIMARY KEY(name,level))""")
        inserted = db.execute("INSERT OR IGNORE INTO construction VALUES(?,?,'pending')",
                              identity).rowcount
    return bool(inserted)


def _apply_upgrade(task, phone, db, offer):
    name, level = offer.identity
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

        updated = _stable(task,after_fill,label="建筑补齐后核验")
        if isinstance(updated,tuple):  # 获取更多 stayed open. Only dismiss it.
            task.click(updated,1)
            updated = _stable(task,lambda im: upgrade_panel(task.reader,im),label="建筑升级面板")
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
        from game_packs.sgbh.tasks.city.troop_training import collect_and_train
        image = collect_and_train(task, phone, db, image)
    if image is None and not _collapse(task.last_image):
        return
    if build and image is not None:
        from game_packs.sgbh.tasks.city.city_build import dismiss, move, run_build
        run_build(task, phone, db, task.policy.building_order, allow_refill, page=image)
        if not task.stop.is_set():
            dismiss(task)
            if task.city_zoomed_out:
                move(task, phone, "in")
                task.city_zoomed_out = False
    elif not task.stop.is_set():
        _back(task)
