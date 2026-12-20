"""Follow a report to worn equipment. Auto-fill is a preview, never proof of cost."""
from dataclasses import dataclass
import re

import cv2
import numpy as np

import gear_icons
import hero_training as training
from main_task import enabled


_BLOCKED = re.compile(r"元宝|购买|补足|充值|专属|神器|一键强化|分解|出售|稀有材料|玄铁|汉白玉|锁定|不足|铜币|银币|金币|钻石")
_SLOT = re.compile(r"(?:普通|传奇)?(?:武器|头盔|护臂|铠甲|鞋子|战靴)")
_NAMED = re.compile(r"[\u4e00-\u9fff]{1,6}(?:盔|胄|鍪|护臂|护腕|甲|铠|靴|履|武器)")


def _point(lines, text, top=0, bottom=846):
    points = [(x,y) for t,x,y in lines if t == text and top <= y <= bottom]
    return points[0] if len(points) == 1 else None


def _blocked(lines):
    return any(_BLOCKED.search(t) for t,_,_ in lines)


def _wear_button(image, lines):
    wear = _point(lines, "自动穿戴", 480, 770)
    remove = _point(lines, "全部脱下", 480, 770)
    if not wear or not remove or remove[0] >= wear[0] or abs(wear[1]-remove[1]) > 12:
        return
    x,y = wear
    area = cv2.cvtColor(image[y-15:y+15,x-45:x+45],cv2.COLOR_BGR2HSV)
    if np.mean(cv2.inRange(area,(33,90,85),(88,255,255)) > 0) > .32:
        return wear


def _level(lines, action):
    values = [int(m[1]) for text,_,_ in lines
              if (m := re.fullmatch(rf"(?:{action}等级|{action}级别|{action}):?\+?(\d{{1,2}})级?", text))]
    if not values and action == "强化":
        # The detail tile shows +21 and 等级2 together. Only +21 is the
        # enhancement. On the next sheet read 21级 left of the XP bar.
        if _point(lines,"装备详情",140,210):
            values = [int(m[1]) for text,x,y in lines if 73 <= x <= 108 and 208 <= y <= 235
                      and (m := re.fullmatch(r"\+(\d{1,3})",text))]
        else:
            values = [int(m[1]) for text,x,y in lines if 20 <= x <= 86 and 215 <= y <= 244
                      and (m := re.fullmatch(r"(\d{1,3})级",text))]
    if not values and action == "锻造":
        row = sorted((x,t) for t,x,y in lines if 185 <= x <= 290 and 279 <= y <= 307)
        pair = re.fullmatch(r"(\d{1,2})[>›→》](\d{1,2})","".join(t for _,t in row))
        if pair and int(pair[2]) == int(pair[1])+1:
            values = [int(pair[1])]
        elif len(row)==2 and row[0][0] < 230 and row[1][0] > 245:
            a,b = (t for _,t in row)
            if all(re.fullmatch(r"\d{1,2}",v) for v in (a,b)) and int(b) == int(a)+1:
                values = [int(a)]
    return values[0] if len(values) == 1 else None


def _item(lines, goal):
    if _blocked(lines):
        return
    names = [text for text,_,y in lines if _SLOT.fullmatch(text) and y < 580]
    if _point(lines,"装备详情",140,210):
        if not (_point(lines,"脱下",205,245) and _point(lines,"更换",248,285)):
            return
        names = [text for text,x,y in lines if 110 <= x <= 300 and 207 <= y <= 234
                 and (_NAMED.fullmatch(text) or _SLOT.fullmatch(text))]
    if len(names) != 1 or ("武器" in goal.title and "武器" not in names[0]):
        return
    quality = goal.quality or ("普通" if "普通" in goal.title else "")
    if quality and not (quality in names[0] or _point(lines, quality, 230, 260)):
        return
    return names[0]


def _detail(lines):
    forge = _point(lines, "锻造", 400, 790)
    enhance = _point(lines, "强化", 400, 790)
    if (forge and enhance and abs(forge[1]-enhance[1]) <= 15
            and abs(forge[0]-enhance[0]) >= 80 and not _point(lines, "自动填充")):
        return {"强化": enhance, "锻造": forge}


def materials(lines, action, preferences, reserve):
    """Every selected item must be accounted for. An icon or a red dot is insufficient."""
    if _blocked(lines):
        return
    texts = [t for t,_,_ in lines]
    selection = [t for t in texts if re.search("已选|消耗|材料|未穿戴|未装备|锻造石|费用",t)]
    if action == "锻造" and len(selection) == 1:
        stone = re.fullmatch(r"(?:消耗)?锻造石:?(\d{1,8})/([1-9]\d{0,7})", selection[0])
        if stone and int(stone[1])-int(stone[2]) >= reserve:
            return tuple(selection)
    counts = [m for t in selection if (m := re.fullmatch(r"已选(?:择)?(?:材料)?:?([1-9]\d?)件?", t))]
    if len(counts) != 1 or len(selection) != 1 + int(counts[0][1]):
        return
    for text in selection:
        if text == counts[0][0]:
            continue
        row = re.fullmatch(r"([灰绿])色?(?:装备|装|头盔|护臂|铠甲|鞋子|武器)未(?:穿戴|装备)(?:强化)?\+?(\d{1,2})级?", text)
        if not row or not preferences.can_feed_equipment(row[1], equipped=False, level=int(row[2])):
            return
    return tuple(selection)


@dataclass(frozen=True)
class Offer:
    point: tuple[int, int]
    level: int
    cost: tuple[str, ...]


def _panel(lines, action):
    fill = _point(lines, "自动填充", 350, 795)
    if fill and any(t in (action, "装备"+action, "武器"+action) and y < fill[1]-70 for t,_,y in lines):
        return fill


def _direct_forge(lines):
    point = _point(lines,"锻造",645,700)
    if (point and abs(point[0]-238) < 25 and _point(lines,"装备锻造",120,165)
            and not _point(lines,"自动填充")):
        return point


def _same_item(image, lines, action, item, goal, detail):
    if _blocked(lines):
        return False
    if _item(lines,goal) == item and _SLOT.fullmatch(item):
        return True
    # The observed enhancement sheet has no name/quality. The forging sheet
    # retains the name but omits the quality. Never accept a switched item.
    if not _point(lines, "强化" if action=="强化" else "装备锻造",75,165):
        return False
    names = [t for t,_,y in lines if 170 < y < 280 and (_NAMED.fullmatch(t) or _SLOT.fullmatch(t))]
    if (names and names != [item]) or (action=="锻造" and names != [item]):
        return False
    return gear_icons.same_equipment(detail,image,action)


def _stone_cost(task, image, lines):
    if not gear_icons.forge_stone(image):
        return
    if any(re.search(r"消耗|材料|费用|已选|锻造石", t) for t,_,_ in lines):
        return
    if any(530 < y < 622 and not 195 <= x <= 283 for _,x,y in lines):
        return
    values = [task.reader.read(image,(198,586,81,27),scale) for scale in (4,6)]
    if values[0] != values[1] or not re.fullmatch(r"\d{1,8}/[1-9]\d{0,7}", values[0]):
        return
    return materials([("锻造石:"+values[0],238,600)], "锻造", task.preferences, task.policy.forge_stone_reserve)


def _offer(task, image, lines, action, item, goal, detail, direct):
    if not _same_item(image, lines, action, item, goal, detail) or not gear_icons.close_corner(image):
        return
    if direct:
        point = _direct_forge(lines)
        cost = _stone_cost(task, image, lines) if point else None
    else:
        if not _panel(lines, action):
            return
        point = _point(lines, "强化", 400, 795)
        cost = materials(lines, action, task.preferences, task.policy.forge_stone_reserve)
    level = _level(lines, action)
    if level is None or (action == "强化" and goal.level and level >= goal.level):
        return
    if cost and point and enabled(image, point):
        return Offer(point, level, cost)


def _read(task):
    image = task.frame()
    return image, task.reader.labels(image)


def _upgrade(task, history, action, item, goal, detail):
    image, lines = _read(task)
    fill = _panel(lines, action)
    direct = action == "锻造" and bool(_direct_forge(lines))
    close = gear_icons.close_corner(image)
    if not (fill or direct) or not close:
        task.log(f"{item} · 未确认{action}弹窗或装备名称，跳过")
        return False
    if action == "强化" and goal.level and (_level(lines,action) or 0) >= goal.level:
        task.log(f"{item} · 已达到目标等级，跳过强化和锻造")
        task.click(close)
        return False
    if any("没有可消耗" in t or "不足" in t for t,_,_ in lines):
        task.log(f"{item} · {action}材料不足，关闭弹窗，不获取更多")
        task.click(close)
        return True
    if not _same_item(image,lines,action,item,goal,detail):
        task.log(f"{item} · 无法确认同一件装备，保留材料")
        task.click(close)
        return False
    if fill:
        if not enabled(image,fill):
            task.log(f"{item} · 自动填充不可用，跳过{action}")
            task.click(close)
            return True
        task.click(fill)
        image, lines = _read(task)
    first = _offer(task, image, lines, action, item, goal, detail, direct)
    if first:
        image, lines = _read(task)
    if not first or first != _offer(task, image, lines, action, item, goal, detail, direct):
        task.log(f"{item} · 未能核实{action}等级、全部材料或预留量，保留材料")
    else:
        task.log(f"{item} · {action}前已复核 {', '.join(first.cost)}")
        if task.stop.is_set():
            raise InterruptedError
        entry = history.record("装备"+action)
        task.click(first.point)
        for _ in range(5):
            image, lines = _read(task)
            # Consuming the final batch may leave an empty material list.
            result = [row for row in lines if row[0] != "当前强化材料及道具不足"]
            if (_same_item(image,result,action,item,goal,detail)
                    and (_direct_forge(lines) if direct else _panel(lines, action))
                    and _level(lines, action) == first.level+1):
                history.confirm(entry)
                task.log(f"{item} · {action}已升至 {first.level+1} 级")
                break
            if task.stop.wait(.6):
                raise InterruptedError
        else:
            task.log(f"{item} · {action}结果待核实，不再提交")
            return False
    close = gear_icons.close_corner(image)
    if not close or not (_direct_forge(lines) if direct else _panel(lines, action)):
        return False
    task.click(close)
    return True


def improve(task, history, goal):
    """Try one red-marked item, using the configured roster order."""
    if not task.preferences.allow_equipment_fodder:
        return
    if history.db.execute("SELECT 1 FROM actions WHERE kind IN ('装备强化','装备锻造') "
                          "AND state='pending' LIMIT 1").fetchone():
        task.log("装备 · 上次强化或锻造结果待核实，本轮不再提交")
        return
    name = task.preferences.priority[0]
    image = task.frame()
    if not training.is_hero(image, name):
        card = task.hero_card(name, allow_menu=True)
        if not card:
            task.log(f"装备 · 未定位到{name}，跳过")
            return
        task.click(card)
        image = task.frame()
    if not training.is_hero(image, name):
        task.log(f"装备 · 未核实{name}的详情，跳过")
        return
    lines = task.reader.labels(image)
    if not _wear_button(image, lines):
        tab = _point(lines, "装备", 782, 840)
        if not tab or tab[0] < 385 or not training.detail_level(task.reader, image, name):
            task.log(f"{name} · 未确认右下角装备入口")
            return
        task.click(tab)
        image, lines = _read(task)
    wear = _wear_button(image, lines)
    if not wear or not training.is_hero(image, name):
        task.log(f"{name} · 未确认自动穿戴和全部脱下按钮")
        return
    task.click(wear)
    image, lines = _read(task)
    if not training.is_hero(image, name) or not _point(lines,"全部脱下",480,770):
        return
    slots = gear_icons.red_slots(image, wear[1])
    if not slots:
        task.log(f"{name} · 自动穿戴后未见可确认的红点装备")
        return
    for slot in slots:
        # The upper tile is a hero-specific relic. Only the worn row sits
        # immediately above the wear buttons.
        if not 60 <= wear[1]-slot[1] <= 185:
            continue
        image, lines = _read(task)
        if (not training.is_hero(image, name) or not _point(lines,"全部脱下",480,770)
                or slot not in gear_icons.red_slots(image, wear[1])):
            return
        task.click(slot)
        image, lines = _read(task)
        buttons = _detail(lines)
        close = gear_icons.close_corner(image)
        if not buttons or not close:
            task.log("装备 · 未确认装备详情和关闭按钮")
            return
        item = _item(lines, goal)
        level = _level(lines, "强化")
        if not item or (goal.level and level is not None and level >= goal.level):
            task.click(close)
            continue
        task.log(f"{name} · 检查{item}强化和锻造")
        task.click(buttons["强化"])
        if not _upgrade(task, history, "强化", item, goal, image):
            return
        image, lines = _read(task)
        buttons = _detail(lines)
        if not buttons or _item(lines, goal) != item:
            return
        if task.policy.allow_equipment_forge and gear_icons.red_button(image, buttons["锻造"]):
            task.click(buttons["锻造"])
            if not _upgrade(task, history, "锻造", item, goal, image):
                return
            image, lines = _read(task)
        close = gear_icons.close_corner(image)
        if close and _detail(lines) and _item(lines, goal) == item:
            task.click(close)
        return
