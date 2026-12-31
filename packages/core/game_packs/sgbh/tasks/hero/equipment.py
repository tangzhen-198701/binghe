"""Follow a report to worn equipment. Auto-fill is a preview, never proof of cost."""
from dataclasses import dataclass, replace
import re

import cv2
import numpy as np

from game_packs.sgbh.vision import gear_icons
from game_packs.sgbh.tasks.hero import hero_training as training
from game_packs.sgbh.tasks.report.main_task import enabled


_BLOCKED = re.compile(r"元宝|购买|补足|充值|专属|神器|一键强化|分解|出售|稀有材料|玄铁|汉白玉|锁定|不足|铜币|银币|金币|钻石")
_SLOT = re.compile(r"(?:普通|传奇)?(?:武器|头盔|护臂|铠甲|鞋子|战靴)")
_NAMED = re.compile(r"[\u4e00-\u9fff]{1,6}(?:盔|胄|鍪|护臂|护腕|甲|铠|靴|履|武器)")


def _point(lines, text, top=0, bottom=846):
    points = [(x,y) for t,x,y in lines if t == text and top <= y <= bottom]
    return points[0] if len(points) == 1 else None


def _blocked(lines):
    return any(_BLOCKED.search(t) for t,_,_ in lines)


def _equipment_tab(reader, image, lines):
    tabs = [(x,y) for t,x,y in lines if t == "装备" and 782 <= y <= 840]
    if tabs:
        return tabs[0] if len(tabs) == 1 else None
    if (reader.read(image,(389,794,75,46),3) == "装备"
            or all(reader.read(image,(398,804,59,33),s,82) == "装备" for s in (4,5))):
        return (426,818)


def _wear_labels(reader, image, lines):
    # Full-page OCR often loses the left caption on the two-button row.
    if (_blocked(lines) or any(t in ("提示","取消","确定") for t,_,_ in lines)
            or not enabled(image,(128,717)) or not enabled(image,(324,717))):
        return
    for caption,x,box in (("全部脱下",128,(65,695,127,45)), ("自动穿戴",324,(255,695,139,45))):
        if (not any(t == caption for t,_,_ in lines)
                and all(reader.read(image,box,s,190) == caption for s in (3,4))):
            lines.append((caption,x,717))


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
    if len(names) != 1:
        return
    quality = goal.quality or ("普通" if "普通" in goal.title else "")
    if quality and not (quality in names[0] or _point(lines, quality, 230, 260)):
        return
    return names[0]


def _known_mismatch(lines, goal):
    quality = goal.quality or ("普通" if "普通" in goal.title else "")
    if not quality or not _item(lines, replace(goal, title="", quality="")):
        return False
    visible = [q for q in ("普通", "稀有", "史诗", "传奇") if _point(lines, q, 230, 260)]
    return len(visible) == 1 and visible[0] != quality


def _detail(lines):
    forge = _point(lines, "锻造", 400, 790)
    enhance = _point(lines, "强化", 400, 790)
    if enhance and not forge and _point(lines,"装备详情",140,210) and not _point(lines,"自动填充"):
        return {"强化": enhance}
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


def _stone_balance(reader,image):
    tile = image[585:612,198:279]
    red = cv2.inRange(tile,(0,0,160),(115,115,255))
    binary = 255-(red | cv2.inRange(tile,(180,180,180),(255,255,255)))
    reads = [reader.read(binary,(0,0,81,27),s) for s in (3,4,5)]
    if len(set(reads)) == 1 and re.fullmatch(r"\d{1,8}/[1-9]\d{0,7}",reads[0]):
        return tuple(map(int,reads[0].split("/")))


def _stone_cost(task, image, lines):
    if not gear_icons.forge_stone(image):
        return
    if any(re.search(r"消耗|材料|费用|已选|锻造石", t) for t,_,_ in lines):
        return
    if any(530 < y < 622 and not 195 <= x <= 283 for _,x,y in lines):
        return
    values = [task.reader.read(image,(198,586,81,27),scale) for scale in (4,6)]
    if values[0] != values[1]:
        return
    if not re.fullmatch(r"\d{1,8}/[1-9]\d{0,7}", values[0]):
        balance = _stone_balance(task.reader,image)
        if not balance:
            return
        values[0] = f"{balance[0]}/{balance[1]}"
    return materials([("锻造石:"+values[0],238,600)], "锻造", task.preferences, task.policy.forge_stone_reserve)


def _filled_preview(reader, image, lines, before):
    # On the icon-only sheet the XP bar already shows the *next* level.
    # Require a fresh one-level preview and a changed material grid.
    if before is None or any(re.search("已选|材料|消耗|费用|获取更多|史诗|传奇|提示|确定|取消",t) for t,_,_ in lines):
        return
    previous,grid = before
    if previous is None or _level(lines,"强化") != previous+1 or previous >= 99:
        return
    crop = image[433:632,39:439]
    if np.mean(cv2.absdiff(grid,crop).max(axis=2)>55) < .005:
        return
    row = image[246:280,290:424]
    if cv2.countNonZero(cv2.inRange(row,(30,155,50),(150,255,180))) < 15:
        return
    selected = gear_icons.selected_materials(image)
    if not selected or any(k in ("未知","传奇","史诗") for k in selected):
        return
    expected = rf"{previous}[>›→》]?{previous+1}"
    if all(re.fullmatch(expected,reader.read(image,(293,244,126,36),s)) for s in (3,4)):
        import zlib
        return previous,(f"自动填充预览 {previous}→{previous+1}","、".join(selected),f"材料区 {zlib.crc32(crop.tobytes()):08x}")


def _offer(task, image, lines, action, item, goal, detail, direct, before=None):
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
    if not cost and action == "强化" and task.preferences.allow_equipment_fodder:
        preview = _filled_preview(task.reader,image,lines,before)
        if preview:
            level,cost = preview
    if level is None or (action == "强化" and goal.level and level >= goal.level):
        return
    if cost and point and enabled(image, point):
        return Offer(point, level, cost)


def _forge_levels(reader, image):
    # Single numerals often vanish in full-screen OCR. Repeat the same
    # isolated glyph group and require three equal copies at two scales.
    levels = []
    for x in (218,261):
        mask = cv2.inRange(image[275:310,x-17:x+17], (60,182,90), (255,255,255))
        _,_,w,h = cv2.boundingRect(mask)
        if not (5 <= w <= 31 and 14 <= h <= 24):
            return []
        strip = 255-np.hstack([mask]*3)
        values = [reader.read(strip,(0,0,102,35),scale) for scale in (2,3)]
        match = re.fullmatch(r"(\d{1,2})\1\1",values[0])
        if not match or values[0] != values[1]:
            return []
        levels.append((match[1],x,293))
    return levels


def _tile_level(reader, image):
    values = [reader.read(image,(67,207,43,28),s) for s in (3,4)]
    if values[0] == values[1] and re.fullmatch(r"\+\d{1,3}",values[0]):
        return values[0]
    # The coloured tile sometimes swallows the plus. Require an isolated
    # white cross just left of the digits before accepting bare numbers.
    retry = [reader.read(image,(70,207,38,28),s,190) for s in (3,4)]
    if retry[0] != retry[1] or not re.fullmatch(r"\+?\d{1,3}",retry[0]):
        return
    if any(re.fullmatch(r"\+?\d{1,3}",v) and v.lstrip("+") != retry[0].lstrip("+") for v in values):
        return
    if retry[0].startswith("+"):
        return retry[0]
    white = image[212:231,70:108].min(axis=2) > 180
    _,labels,stats,_ = cv2.connectedComponentsWithStats(white.astype(np.uint8))
    for i,(x,y,w,h,area) in enumerate(stats[1:],1):
        if 5 <= w <= 9 and 5 <= h <= 10 and x+w < 18 and area < .55*w*h:
            mark = labels[y:y+h,x:x+w] == i
            if mark[:,w//2].all() and mark[h//2,:].all():
                return "+" + retry[0]


def _tile_name(reader, image, epic):
    names = [reader.read(image,(115,204,140,32),s) for s in (4,5)]
    if not all(isinstance(n,str) and n for n in names):
        return
    # 台/合 are ambiguous on purple equipment. Require two complete reads
    # of the same 六合 name and matching slot suffixes.
    if epic and any(re.fullmatch(r"六[台合](护臂|战靴)",n) for n in names):
        suffix = names[0][2:]
        if not all(re.fullmatch(r"(?:六[台合]|八台)" + re.escape(suffix),n) for n in names):
            return
        name = "六合" + suffix
        hits = names.count(name)
        for box,scale,threshold in (((115,205,95,27),3,None),((115,205,95,27),5,None),
                                    ((113,205,166,31),4,155),((115,206,100,28),4,110),
                                    ((114,207,91,27),4,115),((114,207,91,27),4,110)):
            hits += reader.read(image,box,scale,threshold) == name
            if hits >= 2:
                return name
        return
    if names[0] == names[1] and _NAMED.fullmatch(names[0]):
        return names[0]


def _labels(reader,image):
    lines = list(reader.labels(image))
    if _point(lines,"装备详情",140,210):
        for text,x,y in list(lines):
            merged = re.fullmatch(r"\+(\d{1,3})([一-龥]{2,7})",text)
            if merged and 110 <= x <= 200 and 207 <= y <= 234:
                lines.extend([("+"+merged[1],93,y),(merged[2],155,y)])
        if not any(t in ("传奇","史诗","稀有","普通") for t,_,_ in lines):
            quality = [reader.read(image,(113,228,74,26),s) for s in (3,4)]
            if quality[0] != quality[1] or not quality[0]:
                retry = [reader.read(image,(114,229,45,26),s,115) for s in (4,5)]
                if all(q == retry[0] or q not in ("传奇","史诗","稀有","普通") for q in quality):
                    quality = retry
            if quality[0] in ("传奇","史诗","稀有","普通") and quality[0] == quality[1]:
                lines.append((quality[0],133,241))
        # Native OCR can merge the item art and + level into the item name.
        # Read them separately. Never infer the level from a garbled prefix.
        titles = [(t,x,y) for t,x,y in lines if 110 <= x <= 300 and 207 <= y <= 234
                  and (_NAMED.fullmatch(t) or _SLOT.fullmatch(t))]
        epic = _point(lines,"史诗",230,260)
        if not titles or (epic and len(titles)==1 and re.fullmatch(r"六台(护臂|战靴)",titles[0][0])):
            if titles:
                lines.remove(titles[0])
            name = _tile_name(reader,image,epic)
            if name and (not titles or name == "六合" + titles[0][0][2:]):
                lines.append((name,155,220))
        if _level(lines,"强化") is None and any(
                100 <= x <= 210 and 207 <= y <= 234 and re.search(r"\d",t) for t,x,y in lines):
            level = _tile_level(reader,image)
            if level:
                lines.append((level,93,220))
        if not _point(lines,"更换",248,285) and all(
                reader.read(image,(368,248,78,35),s) == "更换" for s in (3,4)):
            lines.append(("更换",407,265))
        if (not any(t in ("锻造","提示","取消","确定") for t,_,_ in lines)
                and _point(lines,"脱下",205,245) and _point(lines,"更换",248,285)
                and _point(lines,"强化",761,791) and enabled(image,(126,776))
                and (all(reader.read(image,(70,748,112,53),s) == "锻造" for s in (3,4))
                     or all(reader.read(image,(86,753,80,45),s) == "锻造" for s in (3,5)))):
            lines.append(("锻造",126,776))
    elif _point(lines,"强化",75,165):
        lines = [("自动填充" if t == "自动頃充" and 120<x<210 and 640<y<700
                  else "强化" if t == "《强化" and 270<x<350 and 640<y<700
                  else t,x,y) for t,x,y in lines]
        if (not any(t in ("自动填充","提示","取消","确定") for t,_,_ in lines)
                and enabled(image,(166,671))
                and all(reader.read(image,(105,650,125,42),s) == "自动填充" for s in (3,4))):
            lines.append(("自动填充",166,671))
        if (_panel(lines,"强化") and not _point(lines,"强化",400,795)
                and not _point(lines,"提示") and enabled(image,(310,671))
                and all(reader.read(image,(254,647,115,45),s,190) == "强化" for s in (3,4))):
            lines.append(("强化",310,671))
        if _point(lines,"提示") and _point(lines,"取消") and not _point(lines,"确定"):
            if all(reader.read(image,(272,518,160,46),s) == "确定" for s in (3,4)):
                lines.append(("确定",347,543))
        elif _level(lines,"强化") is None:
            values = [reader.read(image,(18,213,70,32),s) for s in (4,5)]
            if values[0] == values[1] and re.fullmatch(r"\d{1,3}级", values[0]):
                lines.append((values[0],51,230))
    elif _direct_forge(lines) and not any(185<=x<=290 and 279<=y<=307 for _,x,y in lines):
        lines.extend(_forge_levels(reader,image))
    elif not _point(lines,"装备锻造",120,165):
        _wear_labels(reader,image,lines)
    return lines


def _read(task):
    image = task.frame()
    return image, _labels(task.reader,image)


def _rejection(image, lines):
    message = "".join(t for t,_,_ in lines)
    if re.search("请(?:先)?选择强化的材料",message) and _panel(lines,"强化"):
        return "没有选择材料", None
    if not re.search("强化材(?:料)?中包含(?:史?诗|传奇)装备",message):
        return
    cancel = _point(lines,"取消",300,620)
    ok = _point(lines,"确定",300,620)
    if cancel and ok and cancel[0] < ok[0] and abs(cancel[1]-ok[1]) < 12:
        x,y = cancel
        if cv2.inRange(image[y-15:y+15,x-65:x+65],(0,0,145),(120,135,255)).mean() > 80:
            return "含高品质装备", cancel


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
        return "short"
    if not _same_item(image,lines,action,item,goal,detail):
        task.log(f"{item} · 无法确认同一件装备，保留材料")
        task.click(close)
        return False
    if direct and not gear_icons.forge_stone(image):
        balance = _stone_balance(task.reader,image)
        if balance and balance[0] < balance[1]:
            task.log(f"条件不满足 · 锻造石不足 {balance[0]}/{balance[1]}，关闭锻造")
        else:
            task.log("锻造 · 石头图标或余额未确认，保留材料")
        task.click(close)
        return "short" if balance and balance[0] < balance[1] else "uncertain"
    before = None
    if fill:
        if not enabled(image,fill):
            task.log(f"{item} · 自动填充不可用，跳过{action}")
            task.click(close)
            return "uncertain"
        before = (_level(lines,action),image[433:632,39:439].copy())
        task.click(fill)
        image, lines = _read(task)
    if action == "强化" and _panel(lines,action):
        selected = gear_icons.selected_materials(image)
        if "史诗" in selected or "传奇" in selected:
            close = gear_icons.close_corner(image)
            if not close or not _same_item(image,lines,action,item,goal,detail):
                task.log(f"未执行 · {item} · 填充后弹窗变化，不提交")
                return False
            task.log(f"条件不满足 · {item} · 自动填充包含{'、'.join(selected)}，取消本次强化，未提交")
            task.click(close)
            return "short"
    first = _offer(task, image, lines, action, item, goal, detail, direct, before)
    if first:
        image, lines = _read(task)
    result_state = "uncertain"
    if not first and action == "锻造" and _same_item(image, lines, action, item, goal, detail):
        if direct:
            balance = _stone_balance(task.reader, image)
        else:
            pairs = [m.groups() for text,_,_ in lines
                     if (m := re.fullmatch(r"(?:消耗)?锻造石:?([0-9]{1,8})/([1-9][0-9]{0,7})", text))]
            balance = tuple(map(int, pairs[0])) if len(pairs) == 1 else None
        if balance and balance[0] - balance[1] < task.policy.forge_stone_reserve:
            task.log(f"条件不满足 · 锻造石 {balance[0]}/{balance[1]}，扣除预留后不足")
            result_state = "short"
    if not first or first != _offer(task, image, lines, action, item, goal, detail, direct, before):
        if result_state != "short":
            task.log(f"未执行 · {item} · 未能核实{action}等级、全部材料或预留量，保留材料")
    else:
        task.log(f"{item} · {action}前已复核 {', '.join(first.cost)}")
        if task.stop.is_set():
            raise InterruptedError
        entry = history.record("装备"+action)
        result_state = "submitted"
        task.click(first.point)
        for _ in range(5):
            image, lines = _read(task)
            rejection = _rejection(image,lines) if action == "强化" else None
            if rejection:
                reason,cancel = rejection
                if cancel:
                    task.click(cancel)
                    image,lines = _read(task)
                if not _panel(lines,action) or not _same_item(image,lines,action,item,goal,detail):
                    task.log(f"{item} · 取消后画面待核实，不再提交")
                    return False
                history.db.execute("UPDATE actions SET state='cancelled' WHERE rowid=?", (entry,))
                task.log(f"条件不满足 · {item} · {reason}，未强化，关闭强化弹窗")
                break
            # Consuming the final batch may leave an empty material list.
            result = [row for row in lines if row[0] != "当前强化材料及道具不足"]
            if (_same_item(image,result,action,item,goal,detail)
                    and (_direct_forge(lines) if direct else _panel(lines, action))
                    and _level(lines, action) == first.level+1
                    and (not first.cost[0].startswith("自动填充预览") or
                         (not _point(lines,"提示") and any(
                             t == str(first.level+1) and 390<x<460 and 245<y<280 for t,x,y in lines)))):
                history.confirm(entry)
                from game_packs.sgbh.tasks.events.poll_campaign import campaign_state
                campaign_state(getattr(task, "build_db", None), False)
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
    return result_state


def _planned(task, history, goal, turn):
    from game_packs.sgbh.tasks.hero import hero_walk as walk
    from game_packs.sgbh.tasks.hero.hero_plan import MODE_LABELS
    from game_packs.sgbh.tasks.report.quest import ReportRetry

    mode = goal.equipment_mode
    label = MODE_LABELS[mode]
    try:
        rows = turn.candidates(mode)
        for rank, hero in enumerate(rows, 1):
            name = hero["name"]
            if not name or name.startswith("待核对"):
                raise ReportRetry(f"{label} · 姓名待核对")
            task.log(f"{label} · 方案 V{turn.plan['version']} 第{rank}位 {name}")

            def same_hero(frame):
                return walk.identify(frame, turn.roster["heroes"]) is hero

            # 前往 can also open a detail page. Never wear on an unselected hero.
            image = task.frame()
            opened = walk.identify(image, turn.roster["heroes"])
            if opened is not hero:
                if opened:
                    def detail_back(frame):
                        if (walk.identify(frame, turn.roster["heroes"]) is opened
                                and _equipment_tab(task.reader, frame, _labels(task.reader, frame))):
                            return walk.icon(frame, "return")
                    task.click(walk.stable(task, detail_back, "已打开武将的返回按钮"), 1)
                current = walk.first(task, walk.roster(task))
                image, _ = walk.seek(task, turn, current, hero)
            result = _improve_hero(task, history, goal, name, image, same_hero, mode)
            if result == "submitted":
                return
            if result not in ("short", "ineligible"):
                raise ReportRetry(f"{label} · {name}身份、装备或结果未核实，不替换武将")
            wait = result == "short" and turn.plan["wait_" + mode]
            reason = "可用材料不足" if result == "short" else "无符合任务的装备"
            last = rank == len(rows)
            action = "等待下轮" if wait else "名单已检查完" if last else "继续检查下一位"
            task.log(f"{label} · {name} · {reason}，{action}")
            if wait or last:
                return

            # The equipment tab has no attribute-page star bar. Return to the
            # roster and seek the next saved identity, even for reverse order.
            def back(frame):
                if same_hero(frame) and _point(_labels(task.reader, frame), "全部脱下", 480, 770):
                    return walk.icon(frame, "return")
            task.click(walk.stable(task, back, name + "装备页返回按钮"), 1)
    except Exception:
        turn.blocked = True
        task.log(f"{label} · 核验中断，本轮禁止继续培养")
        raise


def improve(task, history, goal):
    """Apply all spend guards before selecting a wearer from the pinned plan."""
    from game_packs.sgbh.tasks.city.building_memory import furnace_level
    level = furnace_level()
    if level is not None and level < task.policy.equipment_furnace_level:
        task.log(f"条件不满足 · 火炉{level}级，武器需火炉{task.policy.equipment_furnace_level}级")
        return
    if level is None:
        task.log("装备 · 暂无火炉记录，须核实已开放的装备入口与操作按钮")
    if goal.equipment_mode == "enhance" and not task.policy.allow_equipment_enhance:
        task.log("未执行 · 强化已禁用")
        return
    if goal.equipment_mode == "forge" and not task.policy.allow_equipment_forge:
        task.log("未执行 · 锻造已禁用")
        return
    if not task.preferences.allow_equipment_fodder:
        return
    if history.db.execute("SELECT 1 FROM actions WHERE kind IN ('装备强化','装备锻造') "
                          "AND state='pending' LIMIT 1").fetchone():
        task.log("装备 · 上次强化或锻造结果待核实，本轮不再提交")
        return
    from game_packs.sgbh.tasks.hero.hero_plan import active
    turn = active()
    if turn is not None:
        return _planned(task, history, goal, turn)
    name = task.preferences.priority[0]
    image = task.frame()
    if not training.is_hero(image, name):
        selection = task.select_card(training.FIRST, allow_menu=True, first=True)
        if not selection:
            task.log(f"装备 · 未定位到{name}，跳过")
            return
        name,card = selection
        task.click(card)
        image = task.frame()
    original = image

    def same_hero(frame):
        if name == training.FIRST:
            return training.same_detail(original,frame)
        return training.is_hero(frame,name)

    return _improve_hero(task, history, goal, name, image, same_hero)


def _improve_hero(task, history, goal, name, image, same_hero, mode=None):
    forge_only = goal.equipment_mode == "forge"
    if not same_hero(image):
        task.log(f"装备 · 未核实{name}的详情，跳过")
        return
    lines = _labels(task.reader,image)
    if not _wear_button(image, lines):
        tab = _equipment_tab(task.reader,image,lines)
        if not tab or tab[0] < 385 or not training.detail_level(task.reader, image, training.FIRST if mode else name):
            task.log(f"{name} · 未确认右下角装备入口")
            return
        task.click(tab)
        image, lines = _read(task)
    wear = _wear_button(image, lines)
    if not wear or not same_hero(image):
        task.log(f"{name} · 未确认自动穿戴和全部脱下按钮")
        return
    if mode:
        fresh, labels = _read(task)
        if not same_hero(fresh) or _wear_button(fresh, labels) != wear:
            return
    task.click(wear)
    image, lines = _read(task)
    if not same_hero(image) or not _point(lines,"全部脱下",480,770):
        return
    slots = gear_icons.worn_slots(image, wear[1])
    if not slots:
        task.log(f"条件不满足 · {name} · 自动穿戴后未见可确认的穿戴装备")
        if mode and gear_icons.empty_slots(image, wear[1]):
            return "ineligible"
        return
    for slot in slots:
        # The upper tile is a hero-specific relic. Only the worn row sits
        # immediately above the wear buttons.
        if not 60 <= wear[1]-slot[1] <= 185:
            continue
        image, lines = _read(task)
        if (not same_hero(image) or not _point(lines,"全部脱下",480,770)
                or slot not in gear_icons.worn_slots(image, wear[1])):
            return
        task.click(slot)
        image, lines = _read(task)
        close = gear_icons.close_corner(image)
        if (close and _point(lines, "装备详情", 140, 210)
                and _point(lines,"脱下",205,245) and _point(lines,"更换",248,285)
                and not _item(lines, goal)):
            if mode and not _known_mismatch(lines, goal):
                return
            task.log("装备 · 未核实任务要求的装备名称和品质，关闭详情并查看下一件")
            task.click(close)
            continue
        buttons = _detail(lines)
        if not buttons or not close:
            task.log("装备 · 未确认装备详情和关闭按钮")
            return
        item = _item(lines, goal)
        level = _level(lines, "强化")
        if mode and not item:
            return
        if not item or (goal.level and level is not None and level >= goal.level):
            task.click(close)
            continue
        legendary = item.startswith("传奇") or _point(lines,"传奇",230,260)
        if forge_only and not (legendary and buttons.get("锻造")):
            task.click(close)
            continue
        result = None
        if not forge_only:
            task.log(f"{name} · 检查{item}强化")
            task.click(buttons["强化"])
            result = _upgrade(task, history, "强化", item, goal, image)
            if not result:
                return
            image, lines = _read(task)
            buttons = _detail(lines)
            if not buttons or _item(lines, goal) != item:
                return
            legendary = item.startswith("传奇") or _point(lines,"传奇",230,260)
        # Unmanaged runs retain their combined action. A saved account order
        # can only spend for the particular action requested by this row.
        if (mode != "enhance" and task.policy.allow_equipment_forge and legendary and buttons.get("锻造")
                and (enabled(image, buttons["锻造"]) or gear_icons.red_button(image, buttons["锻造"]))):
            task.log(f"{name} · 检查{item}锻造")
            task.click(buttons["锻造"])
            result = _upgrade(task, history, "锻造", item, goal, image)
            if not result:
                return
            image, lines = _read(task)
        close = gear_icons.close_corner(image)
        if not close or not _detail(lines) or _item(lines, goal) != item:
            return
        task.click(close)
        if mode == "forge" and result is None:
            continue
        return result
    return "ineligible"
