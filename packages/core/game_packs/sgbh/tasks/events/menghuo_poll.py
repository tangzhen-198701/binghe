"""One bounded Seven Captures visit, reached from the world search carousel."""
import re
import time

import cv2

from game_packs.sgbh.tasks.beacon.beacon import locate
from game_packs.sgbh.tasks.beacon.beacon_rally import PAID, _button, _opening, _shortage, formation
from game_packs.sgbh.policies.gameplay import current_rules
from game_packs.sgbh.tasks.events.menghuo import MARCH, POLL_MARCH, SUMMON, seconds
from game_packs.sgbh.tasks.report.quest import (ReportRetry, bandit_victory_hd, control, open_search, queue_count, queue_offer_close,
                   search_panel, town_button, reference, match_icon)
from infrastructure.sampling import observe, submit_once, verify_once
from game_packs.sgbh.vision.visual_controls import consensus

HUNT = "孟获取票流寇"


def require(ok, reason):
    if not ok:
        raise ReportRetry("七擒孟获 · " + reason)


def stable(d, read, reason, attempts=5):
    result = observe(d.frame, read, initial=d.last, attempts=attempts, interval=.45, stop=d.stop)
    require(result.value, reason)
    return result.value


def match_text(reader, im, box, pattern):
    for scale in (3, 4, 5):
        m = re.fullmatch(pattern, reader.read(im, box, scale))
        if m:
            return m


def tab(reader, im):
    # Search titles share a baseline, even after selecting another resource.
    if locate(im, "menghuo_tab", (0,754,107,801), .92):
        return (54,744)
    if match_text(reader, im, (5,754,99,44), "七擒孟获"):
        return (54,744)
    if any("七擒孟获" in t and x < 90 and 750 <= y <= 805
           for t,x,y in reader.labels(im)):
        return (54,744)


def sheet(reader, im):
    lines = reader.labels(im)
    region = "".join(t for t,x,y in lines if 435 <= y <= 676)
    if re.search(PAID+"|活动已结束", region):
        return
    timer = seconds(lines,"活动剩余")
    if timer is None:
        label = reader.read(im,(12,435,175,40),4).strip("。、，,. ")
        timer = seconds([(label,0,0)],"活动剩余")
    if timer is None and locate(im, "menghuo_timer", (18,440,105,479), .92):
        # On small canvases OCR confuses the label's last glyph with 亲.
        clock = consensus(reader, im, [((95,445,75,26),(2,3,4,5))], r":?\d{2}:[0-5]\d:[0-5]\d")
        if clock:
            timer = seconds([(clock,0,0)],"")
    if not timer:
        return
    point = (238,635)
    if not _button(im,point):
        return
    text = reader.read(im,(151,607,174,54),4)
    if "前往擒拿" in region+text:
        return ("existing", point, 0)
    if "讨伐流寇" not in region and ("召唤孟获" in region+text
            or locate(im, "menghuo_summon", (188,603,289,637), .92)):
        cost = match_text(reader, im,(198,634,90,27),r"\D{0,2}(\d{1,5})/1")
        if not cost:
            cost = re.fullmatch(r"召唤孟获\D{0,2}(\d{1,5})/1",text)
        if cost and int(cost[1]) > 0:
            return ("summon",point,int(cost[1]))
    if ("讨伐流寇" in region and "召唤道具" in region
            and match_text(reader,im,(171,515,138,42),r"搜索等级:?1级")
            and match_text(reader,im,(185,618,106,44),"搜索")):
        return ("hunt", (238,640), 0)


def search(d):
    def extra(im):
        return tab(d.reader,im) or sheet(d.reader,im)
    open_search(d.frame,d.tap,d.stop,2,d.log,extra_panel=extra)
    for step in range(5):
        point = tab(d.reader,d.last)
        if point:
            require(verify_once(d.frame,lambda im: tab(d.reader,im),point,.3,previous=d.last),
                    "活动分类已移动")
            d.tap(*point,1.2)
            return stable(d,lambda im: sheet(d.reader,im),"未确认活动时间、头冠费用或缺票搜索提示")
        if step == 4 or not (search_panel(d.last) or sheet(d.reader,d.last)):
            break
        d.ensure_active()
        d.browser.request("scrollSearch",direction="right")
        d.frame(.9)
    raise ReportRetry("七擒孟获 · 条件不满足，搜索栏未发现可核实的活动，跳过")


def rallying(lines):
    return any(re.search("集结中|已发起集结|正在集结|等待集结", t)
               for t,x,y in lines if x < 200 or "孟获" in t)


def target(reader, im, hunt=False):
    lines = reader.labels(im)
    name, action = ("流寇","攻击") if hunt else ("孟获","集结攻击")
    if not any(t == name and 90 <= x <= 320 and 35 < y < 275 for t,x,y in lines):
        return
    if any(re.search(PAID+"|已发起|集结中",t) for t,x,y in lines if 100<x<380 and y<460):
        return
    if hunt and not any(t == "等级1" and 90<x<320 and 35<y<275 for t,x,y in lines):
        return
    power = [int(m[1]) for t,x,y in lines if 130<x<340 and 160<y<405
             and (m:=re.fullmatch(r"推荐战力:?([1-9]\d{2,10})", t))]
    buttons = [(x,y) for t,x,y in lines if 170<x<300 and 200<y<441
               and re.fullmatch(action+(r"\D?10" if hunt and "10" in t else ""),t)]
    if len(power)!=1 or len(buttons)!=1 or not _button(im,buttons[0]):
        return
    coords = {(m[1],m[2]) for t,x,y in lines if 80<x<385 and
              (m:=re.search(r"(?:\(|X:?)(\d{1,4})[,，](?:Y:?)?(\d{1,4})\)?",t))}
    if len(coords)==1:
        return power[0],buttons[0],coords.pop()


def three_minutes(reader, im):
    point = _opening(reader,im,False)
    if not point:
        return
    # The green tick must be on the left, not just a visible 3-minute label.
    hsv = cv2.cvtColor(im[410:470,38:93],cv2.COLOR_BGR2HSV)
    if cv2.countNonZero(cv2.inRange(hsv,(35,85,115),(90,255,255))) >= 30:
        return point


def duration(text):
    m = re.fullmatch(r"(?:行军时间:?)?(\d{1,2}):([0-5]\d):([0-5]\d)",text)
    if m:
        return int(m[1])*3600+int(m[2])*60+int(m[3])


def offer(reader, im, hunt):
    name = "流寇" if hunt else "孟获"
    info = formation(reader,im,"目标[:：]?"+name,retry_title=True)
    if not info or info[2] != (10 if hunt else 25):
        return
    power = match_text(reader,im,(4,741,217,34),r"战力:?([1-9]\d{0,10})")
    travel = duration(reader.read(im,(195,782,108,26),4))
    if not travel:
        travel = next((duration(t) for t,x,y in reader.labels(im)
                       if 165<x<310 and 778<y<810 and duration(t)),None)
    if power and travel:
        return int(power[1]),travel,int(info[1][0]),info[2]


def victory(reader,im):
    # The last glyph is frequently missing in OCR. Require the full green
    # reference label, or an exact read of all four characters.
    region = im[734:780,295:465]
    green = cv2.inRange(cv2.cvtColor(region,cv2.COLOR_BGR2HSV),(35,90,105),(90,255,255))
    return cv2.countNonZero(green)>70 and bool(
        bandit_victory_hd(im) or match_icon(region,reference("raid31")[746:767,350:419],.86,(1,.97,1.03))
        or match_text(reader, im, (295,734,170,50), "胜券在握"))


def troops(reader, im):
    if match_text(reader,im,(108,73,260,46),r"目标:?流寇"):
        box = (5,708,240,37)
        pattern = r"军队容量[:·.,]?(\d{1,7})/([1-9]\d{0,6})"
        m = match_text(reader,im,box,pattern)
        if not m:
            # Adjacent 0/1 digits can merge into 'm'. Never guess the digits.
            a,b = (re.fullmatch(pattern,reader.read(im,box,s)) for s in (6,7))
            if not a or not b or a.groups() != b.groups():
                return
            m = a
        if int(m[1]) <= int(m[2]):
            return int(m[1])


def lowest_plus(d):
    # Scroll inside the portrait column. Never drag through the quantity sliders.
    for _ in range(12):
        before = d.last[305:617,:100].copy()
        d.ensure_active()
        d.browser.request("scrollFormation")
        im = d.frame(.9)
        require(troops(d.reader,im)==0,"滚动后未确认空配兵")
        if cv2.absdiff(before,im[305:617,:100]).mean()<2:
            # Find the last enabled plus, including the last partially visible row.
            for bottom in range(624,330,-12):
                hit = match_icon(im[bottom-56:bottom,391:456],reference("raid12")[380:420,404:444],.84,(1,.97,1.03))
                if hit:
                    return (391+hit[0],bottom-56+hit[1])
            break
    raise ReportRetry("七擒孟获 · 未找到最低等级可用兵种")


def minimize(d, recommended):
    reader = d.reader
    stable(d,lambda im: offer(reader,im,True),"未确认流寇配兵或出征费用")
    def adjust(name):
        try:
            point = control(d.last,name)
        except RuntimeError as exc:
            raise ReportRetry(f"七擒孟获 · 未确认{name}，停止配兵") from exc
        d.tap(*point,1)

    if victory(reader,d.last):
        adjust("平均分配")
        stable(d,lambda im: offer(reader,im,True),"平均分配后未确认流寇配兵")
    adjust("清空兵力")
    require(troops(reader,d.last)==0,"清空兵力未确认")
    point = lowest_plus(d)
    for n in range(1,65):
        d.tap(*point,.35)
        require(troops(reader,d.last)==n,"兵数未按预期增加，停止配兵")
        if victory(reader,d.last):
            data = stable(d,lambda im: offer(reader,im,True) if victory(reader,im) else None,
                          "胜券在握或战力不稳定")
            if data[0]>recommended and data[2]==n:
                d.report(f"七擒孟获 · 取票流寇 {n} 兵，战力 {data[0]} > {recommended}，胜券在握")
                return data
    raise ReportRetry("七擒孟获 · 低级兵未满足战力和胜券在握，未出征")


def rejection(reader, im):
    if close := queue_offer_close(reader,im):
        return "出征队列不足，不购买队列", close
    if close := _shortage(reader,im):
        return "体力不足，不自动补充", close


def post_march(d, before, hunt):
    def check(im):
        if blocked := rejection(d.reader,im):
            return blocked
        if not town_button(im):
            return
        if not hunt and rallying(d.reader.labels(im)):
            return "rally"
        now = queue_count(d.reader,im)
        if before and now and before[1:] == now[1:] and int(now[0]) == int(before[0])+1:
            return "march"
    outcome = stable(d,check,"出征结果待核实，未重复提交",attempts=9)
    if isinstance(outcome,tuple):
        return outcome


def dispatch(d, state, before):
    kind, point, stock = state
    hunt = kind == "hunt"
    reader = d.reader
    require(verify_once(d.frame,lambda im: sheet(reader,im),state,.25,previous=d.last),
            "搜索面板已变化，停止操作")
    if kind == "summon":
        d.report(f"七擒孟获 · 头冠 {stock}/1，召唤一次")
        entry = submit_once(d,SUMMON,lambda: d.tap(*point,3))
        require(entry is not None,"上次召唤待核实，不再花票")
    else:
        d.tap(*point,2)
    power, attack, coords = stable(d,lambda im: target(reader,im,hunt),
                                    "未核实目标、坐标、推荐战力或攻击按钮",attempts=8)
    if kind == "summon":
        d.confirm(entry)
    elif kind == "existing" and d.has_pending(SUMMON):
        d.db.execute("UPDATE actions SET state='confirmed' WHERE day=? AND kind=? AND state='pending'",
                     (d.day,SUMMON))
    d.report(f"七擒孟获 · {'流寇' if hunt else '孟获'} {coords}，推荐战力 {power}")
    if not hunt:
        lines = reader.labels(d.last)
        require(not rallying(lines),"已有集结，跳过")
        expiry = seconds(lines,"距离孟获消失") or seconds(lines,"消失倒计时")
        if not expiry:
            expiry = duration(reader.read(d.last,(259,135,110,32),4))
        require(expiry and expiry>180,"未确认孟获剩余时间足够集结")
        deadline = time.monotonic()+expiry
    d.tap(*attack,2)
    def check_blocked():
        blocked = rejection(reader,d.last)
        if blocked and verify_once(d.frame,lambda im: rejection(reader,im),blocked,.3,previous=d.last):
            d.tap(*blocked[1],1)
            raise ReportRetry("七擒孟获 · "+blocked[0])
    check_blocked()
    if hunt:
        data = minimize(d,power)
    else:
        start = stable(d,lambda im: three_minutes(reader,im),"未确认已选3分钟或发起集结按钮")
        d.tap(*start,2)
        check_blocked()
        data = stable(d,lambda im: offer(reader,im,False),"未确认目标、非零配兵、行军时间或25体力")
        require(time.monotonic()+180+data[1]<deadline,"集结加行军时间超过剩余时间")
    require(data[0]>power,"队伍战力未超过推荐值")
    reserve = current_rules().stamina_reserve
    if reserve:
        match = next((m for t,x,y in reader.labels(d.last)
                      if (m:=re.fullmatch(r"体力:?(\d+)/200",t))),None)
        require(match and int(match[1])-data[3]>=reserve,"未核实体力预留，停止出征")
    require(verify_once(d.frame,lambda im: offer(reader,im,hunt),data,.35,previous=d.last)
            and (not hunt or victory(reader,d.last)),"出征条件变化")
    key = HUNT if hunt else POLL_MARCH
    d.report(f"七擒孟获 · {key} 战力 {data[0]}，兵力 {data[2]}，体力 {data[3]}")
    sent = submit_once(d,key,lambda:d.tap(237,815,2))
    require(sent is not None,"有未确认出征记录")
    if blocked := post_march(d,before,hunt):
        d.db.execute("UPDATE actions SET state='rejected' WHERE rowid=?",(sent,))
        d.tap(*blocked[1],1)
        raise ReportRetry("七擒孟获 · "+blocked[0])
    d.confirm(sent)
    d.report(f"七擒孟获 · {key}已出征，战斗结果以战报为准")
    return data[1]


def run_menghuo(d):
    try:
        _visit(d)
    except ReportRetry:
        # A search sheet may leave the map controls visible to the next task.
        def visible(im):
            return bool((search_panel(im) or sheet(d.reader,im))
                        and not any("推荐战力" in t for t,_,_ in d.reader.labels(im)))
        if visible(d.last) and verify_once(d.frame,visible,True,.3,previous=d.last):
            d.tap(267,365,1)
        raise


def _visit(d):
    policy = current_rules()
    if not policy.menghuo_poll:
        return
    d.report("本轮目标 · 七擒孟获 · 检查世界搜索活动")
    for key in (MARCH,POLL_MARCH,HUNT):
        if d.has_pending(key):
            d.report(f"七擒孟获 · {key}上次结果待核实，不重复提交")
            return
    for n in range(policy.menghuo_bandit_limit+1):
        state = search(d)
        kind = state[0]
        before = queue_count(d.reader,d.last)
        lines = d.reader.labels(d.last)
        # An existing target remains visible throughout a rally. Only exclude
        # occupied marches when every one is positively identified as gathering.
        gathering = {y for t,x,y in lines if x<175 and 220<y<435 and t=="采集中"}
        if rallying(lines) or (kind=="existing" and (not before or len(gathering)!=int(before[0]))):
            raise ReportRetry("七擒孟获 · 条件不满足，已有集结或现有目标行军状态不明，跳过")
        if kind!="existing" and d.has_pending(SUMMON):
            raise ReportRetry("七擒孟获 · 上次召唤待核实，不重复用票")
        if kind=="hunt":
            if n>=policy.menghuo_bandit_limit:
                raise ReportRetry("七擒孟获 · 复查仍缺票，已达取票上限")
            d.report(f"七擒孟获 · 缺头冠，搜索取票流寇第 {n+1} 次")
        travel = dispatch(d,state,before)
        if kind!="hunt":
            return
        # Never infer a drop from sending troops. Wait for the return, then re-open search.
        require(before and travel<120,"取票出征后未核实返程条件，留待下轮查票")
        d.frame(travel+2)
        stable(d,lambda im: town_button(im) and queue_count(d.reader,im)==before,
               "取票队伍尚未确认返回，下轮查票",attempts=round(travel/.45)+15)
        d.report("七擒孟获 · 行军数已恢复，重新检查头冠")

