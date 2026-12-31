"""Speed up an existing report training batch only. Never chain into the next batch."""
import cv2

from game_packs.sgbh.tasks.report.main_task import label, safe_use, selected
from game_packs.sgbh.tasks.city.research import panel_close
from game_packs.sgbh.tasks.city.speedups import inventory, remaining_seconds


def charge(items, seconds, reserve):
    """Finish within the last natural minute using one verified stack."""
    if type(seconds) is not int or seconds < 60 or type(reserve) is not int or reserve < 500:
        return
    minutes = seconds // 60
    seen = set()
    for i in items:
        key = i.kind, i.minutes
        if (i.kind not in ("troop", "all") or type(i.minutes) is not int or i.minutes not in (1,60)
                or type(i.count) is not int or i.count <= 0 or key in seen):
            return
        seen.add(key)
    for kind in ("troop", "all"):
        stacks = [i for i in items if i.kind == kind]
        if sum(i.minutes*i.count for i in stacks) - minutes < reserve:
            continue
        for i in sorted(stacks, key=lambda i: -i.minutes):
            n, rest = divmod(minutes, i.minutes)
            if not rest and n <= i.count:
                return i, n


def panel(task):
    im = task.frame()
    lines = task.reader.labels(im)
    close = panel_close(lines, im, "练兵加速")
    if not close:
        return
    x,y = label(lines, "练兵加速")
    times = [remaining_seconds([(task.reader.read(im,(x-123,y+43,246,36),s),0,0)])
             for s in (3,4,5)]
    valid = [t for t in times if t]
    if len(set(valid)) > 1:
        return
    if len(valid) < 2:
        from game_packs.sgbh.tasks.report.main_task import build_timer
        timer = build_timer(task.reader,im,(x,y))
        if not timer or (valid and valid[0] != timer):
            return
        valid = [timer]
    items = inventory(im, training_reader=task.reader)
    if items and all(y+110 < i.point[1] < y+230 for i in items):
        return im, lines, valid[0], items


def minus(im, use):
    # Only the blue slider control with a white horizontal stroke.
    x,y = use[0]-161,use[1]-69
    crop = im[y-14:y+14,x-14:x+14]
    if crop.shape[:2] != (28,28):
        return
    blue = cv2.inRange(crop,(145,98,0),(255,215,128))
    light = crop.min(axis=2) > 184
    if blue.mean() > 150 and light[9:19].sum(axis=1).max() >= 12 and light.sum(axis=0).max() < 11:
        return x,y


def accelerate(task, db, goal):
    key = (goal.camp, goal.title, goal.done)
    db.execute("CREATE TABLE IF NOT EXISTS training_speed(camp TEXT,title TEXT,done INTEGER,"
               "PRIMARY KEY(camp,title,done))")
    if db.execute("SELECT 1 FROM training_speed WHERE camp=? AND title=? AND done=?",key).fetchone():
        task.log("训练 · 同一进度已有加速记录，不重复使用")
        return False
    first = panel(task)
    reserve = task.policy.training_speed_reserve_minutes
    if first and 0 < first[2] < 60:
        task.log(f"训练 · 剩余{first[2]}秒，等待自然完成，不消耗加速包")
        if task.stop.wait(first[2]+1):
            raise InterruptedError
        return True
    if not first:
        from infrastructure.frame_diagnostics import failure
        failure(task.log,"训练",task.last_image,"未读清练兵加速面板、倒计时或库存，不加速")
        return False
    if not (plan := charge(first[3],first[2],reserve)):
        task.log(f"训练 · 条件不满足，未核实单叠足量且各留 {reserve} 分钟，不加速")
        return False
    item, _ = plan
    if not selected(first[0],item):
        check = panel(task)
        if not check or check[3] != first[3] or not first[2]-10 <= check[2] <= first[2]:
            task.log("训练 · 加速包位置或库存变化，取消选择")
            return False
        task.click(item.point, 1)
    previous = None
    for _ in range(4):
        fresh = panel(task)
        if not fresh:
            break
        im, lines, seconds, items = fresh
        plan = charge(items,seconds,reserve)
        if (not plan or plan[0] != item or items != first[3] or not first[2]-20 <= seconds <= first[2]
                or [i for i in items if selected(im,i)] != [item]):
            break
        choice = safe_use(im,item,task.reader,item.count,category=item.kind,labels=lines)
        if not choice:
            break
        use,n = choice
        if n == plan[1]+1 and (point := minus(im,use)):
            task.click(point, .6)
            previous = None
            continue
        if n != plan[1]:
            break
        if previous != choice:
            previous = choice
            continue
        with db:
            if not db.execute("INSERT OR IGNORE INTO training_speed VALUES (?,?,?)",key).rowcount:
                return False
        kind = "专用" if item.kind == "troop" else "通用"
        task.log(f"训练 · 使用练兵{kind}包 {n} 张，每张 {item.minutes} 分钟")
        task.click(use, 2)
        # A partial minute must finish naturally. An unverified debit never permits a second use.
        rest = seconds - n*item.minutes*60
        if rest > 2 and task.stop.wait(rest-2):
            raise InterruptedError
        return True
    task.log("训练 · 倒计时、库存、选择或总时间未通过复核，不加速")
    return False
