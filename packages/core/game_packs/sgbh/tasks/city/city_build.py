"""Find a ranked building on the city map after proving a hammer slot is free."""
import re

import numpy as np

from game_packs.sgbh.tasks.beacon.beacon import locate
from game_packs.sgbh.tasks.city.construction import (_back, _close_sheet, _drawer_top, _stable, _submit,
                          idle_build, occupied_slots, recommended, upgrade_panel)
from game_packs.sgbh.tasks.report.quest import ReportRetry
from game_packs.sgbh.tasks.report.report_build import menu
from game_packs.sgbh.navigation.town_queue import _collapse, queue_map


def category(name):
    if re.fullmatch(r"(?:居民|民居|居民房)[甲乙丙丁戊己庚辛壬癸]?", name):
        return "居民房"
    return {"太学院": "研究所", "伐木厂": "伐木场"}.get(name, name)


def visible(reader, im, order):
    if queue_map(im) != "城内" or _collapse(im):
        return []
    candidates = []
    lines = list(reader.labels(im))
    if isinstance(getattr(im, "native", None), np.ndarray):
        lines.extend(reader.labels(np.asarray(im)))
    for text, x, y in lines:
        if not (68 <= x <= 393 and 119 <= y <= 636):
            continue
        # A small label can lose the digits between the name and 级. The
        # actual identity and level are checked again in the upgrade sheet.
        label = text.replace(" ", "").strip("。、.，")
        m = re.fullmatch(r"([一-龥]{2,6}?)(?:(?:等级)?[1-9]\d?级?|级)?", label)
        if not m or category(m[1]) not in order:
            continue
        candidates.append((order.index(category(m[1])), m[1], x, y))
    return sorted(candidates)


def radial(reader, im, target):
    point = locate(im, "poll_upgrade", (75, 210, 405, 730), .78)
    if not point:
        return
    x, y = point
    if not any("升级" in reader.read(im, (x-30, y+13, 60, 34), s) for s in (3,4,5)):
        return
    for scale in (3,4,5):
        text = reader.read(im, (x-45, y-201, 126, 39), scale)
        if target in text:
            return point


class CityViewChanged(ReportRetry):
    """Map navigation interrupted before selecting a building."""


def move(task, phone, direction):
    if task.stop.is_set():
        raise InterruptedError
    im = task.frame()
    if queue_map(im) != "城内" or _collapse(im):
        raise CityViewChanged("建造 · 城内地图已变化，停止查找")
    phone.request("cityView", direction=direction)
    if task.stop.wait(.85):
        raise InterruptedError


def selected_building(task, im, order):
    from game_packs.sgbh.tasks.city.troop_training import CAMPS, training_menu
    for name in order:
        if name in CAMPS and training_menu(task.reader,im,name):
            return name
        if menu(task.reader,im,name+"等级"):
            return name


def probe_center(task, order):
    """Inspect the centered building without committing an upgrade or training."""
    im = task.frame()
    if queue_map(im) != "城内" or _collapse(im):
        return
    if queue_map(task.frame()) != "城内" or _collapse(task.last_image):
        return
    # Location is the center of the current city viewport, after the game's
    # own target shortcut or a camera movement. This is a selection gesture.
    task.click((238,400),1.2)
    im = task.frame()
    name = _stable(task,lambda image:selected_building(task,image,order),3)
    if name:
        task.log(f"城内 · 已点开建筑并核实名称{name}")
        return name
    im = task.frame()
    if queue_map(im) == "城内":
        return
    # A different building can hide the HUD. Close only a verified selection.
    from game_packs.sgbh.navigation.return_path import escape
    from infrastructure.frame_diagnostics import failure
    exit_control = _stable(task,lambda image:escape(task.reader,image),3)
    point = None
    if exit_control:
        task.log(f"城内 · 关闭误打开的{exit_control[0]}")
        point = exit_control[1]
    if not exit_control:
        for other in task.policy.building_order:
            action = menu(task.reader,im,other+"等级")
            if action:
                x,y = action[2]
                if y+145 < 775:
                    point = (238,y+145)
                break
    if point:
        task.click(point,1)
    if queue_map(task.frame()) != "城内":
        failure(task.log,"城内建筑查找",task.last_image,"未核实返回城内")
        raise ReportRetry("城内 · 查找建筑后未核实返回城内")


def find_building(task, phone, order, *, inspect_unlabelled=False):
    # Sweep a 3x3 area, then retrace to the best view. Re-read before every tap.
    route = ("left", "down", "right", "right", "up", "up", "left", "left")
    reverse = {"left":"right", "right":"left", "up":"down", "down":"up"}
    rows = visible(task.reader, task.frame(), order)
    if not rows and inspect_unlabelled:
        if name := probe_center(task,order):
            return name
    if rows and rows[0][0] == 0:
        route = ()
    elif not rows and not task.city_zoomed_out:
        move(task, phone, "out")
        task.city_zoomed_out = True
    best = None
    for step in range(len(route)+1):
        rows = visible(task.reader, task.frame(), order)
        if rows and (not best or rows[0][0] < best[0]):
            best = rows[0][0], step, rows[0][1]
        if not rows and inspect_unlabelled and step:
            if name := probe_center(task,order):
                return name
        if (best and best[0] == 0) or step == len(route):
            break
        move(task, phone, route[step])
    if not best:
        return
    _, position, name = best
    for direction in reversed(route[position:step]):
        move(task, phone, reverse[direction])
    def target(im):
        return next(((x,y) for _, label, x, y in visible(task.reader, im, order) if name == label), None)
    point = _stable(task, target, 3)
    if point:
        task.log(f"建造 · 定位{name}，核对升级菜单")
        task.click(point, 1.2)
        return name


def dismiss(task):
    for _ in range(3):
        im = task.frame()
        if _close_sheet(im):
            point = _stable(task, _close_sheet, 3)
        elif guided := recommended(task.reader, im):
            point = (238, guided[1][1]-45)
        else:
            break
        if not point:
            break
        task.click(point, 1)
    _back(task)


def building_action(reader, im, name):
    action = menu(reader, im, name + "等级")
    if action:
        return action[0], action[2]
    # The guide hand sometimes hides the double chevron but leaves both
    # captions legible. Require the target plaque above this same pair.
    lines = reader.labels(im)
    for text, x, y in lines:
        if text != "加速" or not (145 <= x <= 396 and 245 <= y <= 718):
            continue
        if (any(t in ("立刻完成", "立即完成") and 48 <= x-u <= 115 and abs(v-y) <= 22
                for t,u,v in lines)
                and any(t.lstrip("0123456789") == name and abs(x-u) < 95 and 173 <= y-v <= 241
                        for t,u,v in lines)):
            return "加速", (x, y-30)
    if point := radial(reader, im, name):
        return "升级", point


def build_recommendation(reader, im):
    from game_packs.sgbh.tasks.city.construction import housing_guide
    from game_packs.sgbh.tasks.report.report_build import furnace_detail, progress
    if furnace := furnace_detail(reader,im):
        return furnace.identity, furnace.button
    if direct := recommended(reader, im):
        return direct
    # A moving hand may hide the arrow on a residential furniture panel.
    # Reuse the report's full progress check, never the furniture button.
    guide = housing_guide(reader, im)
    if not guide:
        return
    identity, tip_y = guide
    bar = progress(reader, im, identity[0]+"等级")
    if (bar and bar.ready and bar.identity == identity and
            abs(bar.button[1]-tip_y) <= 16 and abs(bar.button[0]-409) <= 12):
        return identity, (409,bar.button[1])


def run_build(task, phone, db, order, refill, *, page=None, retry_search=True):
    from infrastructure.frame_diagnostics import failure

    def idle_row(image):
        return idle_build(image,task.reader)

    if page is None:
        page = _drawer_top(task, phone)
    if page is None:
        failure(task.log,"建造",task.last_image,"未核实伸缩栏建造队列标题，暂缓")
        return
    if not (point := _stable(task, idle_row, 3)):
        if occupied := occupied_slots(task.reader,task.last_image):
            task.log(f"建造 · 暂无空闲队列，依次为{occupied}")
        else:
            failure(task.log,"建造",task.last_image,"未核实建造队列状态，暂缓")
        return
    task.log(f"建造 · 已核实空闲建造队列，按保存顺序查找：{'、'.join(order)}")
    busy = {category(m[1]) for t,x,y in task.reader.labels(page)
            if x < 215 and y < point[1]+90 and (m := re.fullmatch(r"([一-龥]{2,6})升级中", t))}
    order = tuple(label for label in order if label not in busy or label == "居民房")
    if not order:
        return
    task.click(point, 2.5)

    def read_guide(im):
        return build_recommendation(task.reader, im)

    guided = _stable(task, read_guide, 3)
    original = guided[0][0] if guided else None
    fallback = category(original) if original else None
    if guided and fallback != order[0]:
        task.log(f"建造 · 推荐{original}，关闭弹窗，先查{order[0]}")
        task.click((238, guided[1][1]-45), 1)
        guided = None

    while order:
        if guided:
            name = guided[0][0]
        else:
            unrecognized = None
            if queue_map(task.frame()) != "城内":
                # The sweep ends on a plain map without the original guide.
                # Keep the panel only until we know whether fallback succeeded.
                unrecognized = task.last_image
                _back(task)
            priority = order[:order.index(fallback)] if fallback in order else order
            try:
                name = find_building(task, phone, priority) if priority else None
            except CityViewChanged:
                # Only navigation can be replayed. Never retry an upgrade or refill.
                failure(task.log,"建造",task.last_image,"查找建筑时离开城内地图")
                if not retry_search or not task.recover_map or task.stop.is_set():
                    raise
                task.recover_map()
                if queue_map(task.frame()) != "城内":
                    raise
                task.log("建造 · 已回城，重新核实空位并按原优先级查找一次")
                return run_build(task,phone,db,order,refill,retry_search=False)
            if not name and fallback in order:
                page = _drawer_top(task, phone)
                if page is None or not (point := _stable(task, idle_row, 3)):
                    return
                task.click(point, 2.5)
                name = original
            if not name:
                if unrecognized is not None:
                    failure(task.log,"建造",unrecognized,"未核实推荐面板，城内查找后仍未核实可选建筑")
                else:
                    failure(task.log,"建造",task.last_image,"未核实可选建筑")
                return
            guided = _stable(task, read_guide, 3)
        if guided:
            if guided[0][0] != name:
                task.log("建造 · 推荐建筑已变化，停止升级")
                return
            task.click(guided[1], 1.2)
            break
        action = _stable(task, lambda im: building_action(task.reader, im, name), 3)
        if not action:
            if upgrade_panel(task.reader, task.frame()):
                break
            failure(task.log,"建造",task.last_image,f"未核实{name}升级菜单，跳过")
            return
        if action[0] == "升级":
            task.click(action[1], 1.2)
            break
        task.log(f"建造 · {name}正在升级，跳过加速和立刻完成，继续查找")
        order = order[order.index(category(name))+1:]
        # Keep clear of both paid controls even for a low menu.
        y = action[1][1]
        task.click((238, y+114 if y <= 576 else y-270), 1)
        if not _stable(task, lambda im: queue_map(im) == "城内" and not _collapse(im)
                       and not building_action(task.reader, im, name), 3):
            return
    else:
        return
    offer = _stable(task, lambda im: upgrade_panel(task.reader, im), 3)
    if (not offer or offer.identity[0] != name or (guided and offer.identity != guided[0])):
        task.log(f"建造 · {name}前置条件未通过或建筑已变化，退出")
        return
    task.log(f"建造 · {name} {offer.identity[1]}级，核对普通升级")
    if task.policy.remember_buildings:
        from game_packs.sgbh.tasks.city.building_memory import remember
        remember({name.replace("伐木场","伐木厂"): offer.identity[1]}, "升级详情", task.log)
    _submit(task, phone, db, offer, refill and name != "火炉")
