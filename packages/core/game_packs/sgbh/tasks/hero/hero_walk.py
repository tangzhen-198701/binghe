"""Navigate only verified hero controls. Cache is for identity, never a spending quote."""
import base64
import re
from datetime import datetime
from uuid import uuid4

import cv2
import numpy as np

from game_packs.sgbh.tasks.hero import guided_star as guide
from game_packs.sgbh.tasks.hero import hero_training as heroes
from game_packs.sgbh.tasks.hero import star_upgrade as star
from game_packs.sgbh.tasks.hero.hero_plan import active, exchange_eligible, write
from game_packs.sgbh.tasks.report.main_task import icon, MainTask
from game_packs.sgbh.tasks.report.quest import ReportRetry, game_sample, welcome
from infrastructure.sampling import observe, task_capture
from game_packs.sgbh.navigation.town_queue import queue_map


def encode(im):
    return base64.b64encode(cv2.imencode(".png",im)[1]).decode("ascii")


def decode(data):
    return cv2.imdecode(np.frombuffer(base64.b64decode(data),np.uint8),1)


def similarity(area, patch):
    return cv2.matchTemplate(area,patch,cv2.TM_CCOEFF_NORMED).max()


def matches(im, hero):
    badge=decode(hero["badge"])
    return (badge.shape==(92,33,3) and badge.std()>15
            and similarity(im[135:236,32:75],badge)>=.92)


def modal_matches(original, im):
    # The dialog covers the bottom of the name, but not its first character.
    return similarity(im[131:168,33:75],original[134:164,39:69]) >= .85


def identify(im, rows):
    hits=[h for h in rows if matches(im,h)]
    if len(hits)>1:
        raise ReportRetry("武将 · 多个姓名图样匹配，暂停培养")
    return hits[0] if hits else None


def name_from(reader, im):
    known=[name for name in ("貂蝉","赵云","郭嘉","孙尚香","蔡文姬","关银屏","程普",
                             "祝融","小乔","华雄","潘凤","诸葛瑾","马谡","杨修")
           if similarity(im[135:236,32:75],game_sample("hero_badge_"+name))>=.92]
    if len(known)==1:
        return known[0]
    # Lay out the vertical glyphs horizontally for the Windows text recognizer.
    tile=im[135:233,38:70]
    white=(tile.min(2)>178).astype(np.uint8)*255
    spans=np.flatnonzero((white>0).sum(1)>=2)
    if not len(spans):
        return
    lo,hi=spans[0],spans[-1]+1
    n=round((hi-lo)/31)
    if n not in (2,3):
        return
    chars=np.array_split(white[lo:hi],n)
    strip=255-np.hstack([cv2.resize(ch,(32,32)) for ch in chars])
    strip=cv2.copyMakeBorder(strip,5,5,6,6,cv2.BORDER_CONSTANT,value=255)
    words=[reader.read(strip,(0,0,strip.shape[1],strip.shape[0]),s) for s in (3,4)]
    if words[0]==words[1] and re.fullmatch("[一-龥]{2,3}",words[0]):
        return words[0]


def rarity(im):
    hsv=cv2.cvtColor(im[154:214,39:68],cv2.COLOR_BGR2HSV)
    hue=hsv[:,:,0][hsv[:,:,1]>100]
    if hue.size:
        for label,low,high in (("传奇",3,31),("史诗",122,163),("精英",90,121)):
            if np.mean((hue>=low)&(hue<=high))>.57:
                return label
    return "待核实"


def arrow(im):
    mask=(im[411:452,443:472].min(2)>202).astype("uint8")
    template=np.zeros((28,15),np.uint8)
    for y in range(28):
        x=round((13.5-abs(y-13.5))*.5)
        template[y,x:x+7]=1
    if similarity(mask,template)>.69:
        return (455,431)


def stable(task, read, why, attempts=5):
    result=observe(task_capture(task),read,attempts=attempts,timeout=20,stop=task.stop)
    if not result.value:
        raise ReportRetry("武将 · 未连续核实"+why)
    return result.value


def recruit_preview(reader, im):
    # Unowned details follow the last owned hero. Never click 招募.
    if not icon(im,"return") or not guide.blue(im,238,711):
        return False
    lines=reader.labels(im)
    return (any(t=="招募" and 200<x<275 and 683<y<740 for t,x,y in lines)
            and any(re.fullmatch(r"\d+/[1-9]\d*",t) and 175<x<300 and 620<y<668
                    for t,x,y in lines))


def detail(task, previous=None, *, allow_end=False):
    def check(im):
        if previous is not None and heroes.same_detail(previous,im):
            return
        stars=star.detail(im,heroes.GUIDED,guided=True)
        if not stars and allow_end and recruit_preview(task.reader,im):
            return "招募预览"
        if stars is None and star.steps(im,(151,195,239,283,327),522)==25:
            stars=(25,None)
        if stars and icon(im,"return"):
            level=heroes.detail_level(task.reader,im,heroes.FIRST)
            if level:
                return level, stars, arrow(im)
    value=stable(task,check,"武将详情、等级和星格",7)
    im=task.last_image
    fresh=task.frame()
    if not heroes.same_detail(im,fresh) or check(fresh)!=value:
        raise ReportRetry("武将 · 详情身份或星格变化")
    return fresh,value


def roster(task, prompts=None):
    def locate(im):
        if prompts and welcome(im):
            return "欢迎",None
        if heroes.is_roster(task.reader,im):
            return "列表",None
        if queue_map(im):
            point=heroes.home_menu(task.reader,im) or icon(im,"hero")
            if point:
                return "主页",point
    kind,point=stable(task,locate,"地图或武将列表")
    if kind=="欢迎":
        # The welcome card can cover the map after the initial entry checks.
        # Discard every earlier map sample before opening the roster.
        prompts.resolve(task.last_image, welcome_only=True)
        prompts=None
        kind,point=stable(task,locate,"地图或武将列表")
    if kind=="主页":
        task.click(point,1.4)
    def cards(im):
        if heroes.is_roster(task.reader,im):
            seen=heroes.owned_cards(task.reader,im)
            if seen:
                return sorted(seen,key=lambda c:(c.point[1]//10,c.point[0]))
    return stable(task,cards,"已拥有武将列表")


def first(task, cards):
    slot=cards[0].point
    if (abs(slot[1]-146)>7 or heroes.card_slot(slot) is None
            or (slot[0]!=64 and not (cards[0].troop and cards[0].nation))):
        raise ReportRetry("武将 · 未确认首行已拥有卡片")
    task.click(slot,1.3)
    im=task.frame()
    if heroes.is_roster(task.reader,im):
        if roster(task)!=cards:
            raise ReportRetry("武将 · 卡片变化")
        task.click(slot,1.3)
    current=detail(task)
    if heroes.guided_upgrade(current[0]):
        task.click(icon(current[0],"return"),1)
        after=detail(task)
        if not heroes.same_detail(current[0],after[0]) or heroes.guided_upgrade(after[0]):
            raise ReportRetry("武将 · 未能在同一武将详情收起手势")
        return after
    return current


def open_star(task, current):
    im,(_,info,_)=current
    task.click(info[1],1)
    def read(frame):
        state=star.dialog(task.reader,frame)
        if state and state.progress==info[0] and modal_matches(im,frame):
            return state
    return stable(task,read,"升星弹窗身份或星格")


def inventory(reader, im, state):
    y=state.close[1]
    if not guide.blue(im,396,y+430):
        return None
    stock=(guide.number(reader,im,(68,y+498,58,41),r"0|[1-9]\d{0,4}")
           or guide.number(reader,im,(61,y+501,40,40),r"0|[1-9]\d{0,4}")
           or guide.single_stock(reader,im,y))
    return stock[0] if stock else None


def info_row(task, current, old):
    im,(level,info,_)=current
    existing=identify(im,old)
    uid=existing["id"] if existing else uuid4().hex
    name=name_from(task.reader,im) or (existing and existing["name"]) or "待核对"+uid[:4]
    tier=rarity(im)
    power=power_of(task.reader,im)
    row=dict(id=uid,name=name,tier=tier,level=level,progress=info[0],
             badge=encode(im[139:231,37:70]),avatar=encode(cv2.resize(im[92:348,110:366],(62,62))),
             power=power,shards=None,stock=None)
    if existing and not existing["name"].startswith("待核对") and name!=existing["name"]:
        raise ReportRetry("武将 · 姓名与原图样不一致，保留旧名单")
    if info[0]<25:
        state=open_star(task,current)
        row.update(shards=state.shards,stock=inventory(task.reader,task.last_image,state))
        after=star.close_dialog(task,state)
        if not heroes.same_detail(im,after):
            raise ReportRetry("武将 · 关闭升星后身份变化")
    task.log(f"武将扫描 · {name} {tier} {level}级 {info[0]}格，专属 {row['shards']}，通用 {row['stock']}")
    return row


def leave_roster(task):
    def back(im):
        if heroes.is_roster(task.reader,im):
            return icon(im,"return")
    task.click(stable(task,back,"武将列表返回按钮"),1)
    stable(task,queue_map,"返回地图")


def visible_end(image, cards):
    """A continuous grid followed by two dim, still illustrated locked cards."""
    if not 1 <= len(cards) <= 14:
        return False
    def slot(i):
        return 64 + 116*(i%4), 147 + 185*(i//4)
    for i,card in enumerate(cards):
        x,y=slot(i)
        if max(abs(x-card.point[0]),abs(y-card.point[1])) > 4:
            return False
        if np.mean(image[y-78:y+52,x-49:x+49].max(2)>185) < .12:
            return False
    for i in (len(cards),len(cards)+1):
        x,y=slot(i)
        tile=image[y-78:y+52,x-49:x+49]
        if tile.std() < 17 or not 100 <= tile.max() <= 165:
            return False
    return True


def scan(task, turn, force=False, *, prompts=None):
    cards=roster(task, prompts)
    pixels=task.last_image
    # Unowned cards have no bright rim. Check for changes in the owned part.
    stamp=encode(np.hstack([cv2.resize(pixels[y-42:y+35,x-32:x+32],(24,24))
                            for x,y in (c.point for c in cards)]))
    old=turn.roster["heroes"]
    if not force and old and turn.roster.get("stamp") and len(old)==len(cards):
        ref,now=decode(turn.roster["stamp"]),decode(stamp)
        if ref.shape==now.shape and all(tile.mean()<5 for tile in np.hsplit(cv2.absdiff(ref,now),len(cards))):
            task.log("武将扫描 · 已核对名单，复用缓存")
            leave_roster(task)
            return
    complete = visible_end(pixels,cards)
    if complete:
        fresh=task.frame()
        complete = (heroes.is_roster(task.reader,fresh) and visible_end(fresh,cards)
                    and sorted(heroes.owned_cards(task.reader,fresh),
                               key=lambda c:(c.point[1]//10,c.point[0])) == cards)
        if not complete:
            raise ReportRetry("武将 · 列表末尾变化，保留旧名单")
    current=first(task,cards)
    rows=[]
    for _ in range(80):
        im,(_,_,right)=current
        seen=identify(im,rows)
        if seen:
            if seen is not rows[0]:
                raise ReportRetry("武将 · 翻页出现重复身份，保留旧名单")
            break
        row=info_row(task,current,old)
        if any(h["id"]==row["id"] or h["name"]==row["name"] for h in rows):
            raise ReportRetry("武将 · 姓名重复，保留旧名单")
        rows.append(row)
        if complete and len(rows)==len(cards) and all(
                h["tier"]==c.tier for h,c in zip(rows,cards)):
            task.log("武将扫描 · 已逐一核实列表，后续两张均未拥有，不进入招募预览")
            break
        if not right:
            break
        task.click(right,.85)
        current=detail(task,im,allow_end=True)
        if current[1]=="招募预览":
            task.log("武将扫描 · 到达未拥有武将，仅返回，不招募")
            break
    else:
        raise ReportRetry("武将 · 未核实列表末尾")
    if len(rows)<max(len(cards),len(old)):
        raise ReportRetry("武将 · 扫描数量不足，保留旧名单")
    task.click(icon(current[0],"return"),1)
    leave_roster(task)
    turn.roster=dict(heroes=rows,stamp=stamp,time=datetime.now().strftime("%m-%d %H:%M"))
    write(turn.path,turn.roster)
    task.log(f"武将扫描 · 已保存 {len(rows)} 名武将，未升级、升星或兑换")


def scan_account(d, force=False, *, prompts=None):
    turn=active()
    task=MainTask(d.reader,d.frame,d.tap,d.stop,d.log,0,queue_map)
    d.reader.check_available()
    if force:
        from game_packs.sgbh.navigation.web_ready import wait_ready
        image=wait_ready(d.browser,d.frame,lambda im: queue_map(im) or welcome(im)
                         or heroes.is_roster(task.reader,im),d.stop,d.log)
        if welcome(image):
            raise ReportRetry("请登录核对角色，关闭欢迎页并回到地图后再扫描")
        prompts=None
    else:
        from game_packs.sgbh.navigation.startup_prompts import StartupPrompts
        prompts=prompts or StartupPrompts(d)
        prompts.resolve(d.frame(), welcome_only=True)
    if not force and not queue_map(d.last) and not heroes.is_roster(d.reader,d.last):
        turn.blocked=True
        d.log("武将扫描 · 未确认地图或列表，本轮不培养")
        return
    scan(task,turn,force,prompts=prompts)


def seek(task, turn, current, hero):
    rows=turn.roster["heroes"]
    seen=set()
    while True:
        im,(_,_,right)=current
        found=identify(im,rows)
        if not found or found["id"] in seen:
            raise ReportRetry(f"武将 · 无法定位{hero['name']}，禁止替换，请重新扫描")
        if found["id"]==hero["id"]:
            return current
        seen.add(found["id"])
        if right:
            task.click(right,.85)
            current=detail(task,im,allow_end=True)
            if current[1]!="招募预览":
                continue
            im=current[0]
        task.click(icon(im,"return"),1)
        current=first(task,roster(task))


def level_once(task, turn, hero, current):
    im,(level,_,_)=current
    name=hero["name"]
    offer=heroes.upgrade_offer(task.reader,im)
    if not offer:
        reason=heroes.upgrade_block_reason(task.reader,im)
        if not reason.startswith(("经验不足","经验恰好等于费用")):
            raise ReportRetry(f"武将 · {name} · {reason}")
        fresh=task.frame()
        if not matches(fresh,hero) or heroes.upgrade_block_reason(task.reader,fresh)!=reason:
            raise ReportRetry("武将 · 升级条件变化")
        return reason
    def read(frame):
        if matches(frame,hero) and heroes.detail_level(task.reader,frame,heroes.FIRST)==level:
            return heroes.upgrade_offer(task.reader,frame)
    if stable(task,read,"升级身份和经验费用")!=offer:
        raise ReportRetry("武将 · 升级费用变化")
    from contextlib import closing
    from game_packs.sgbh.tasks.daily.daily import Daily
    from game_packs.sgbh.tasks.events.poll_campaign import campaign_state
    journal=Daily(task.phone,task.reader,stop=task.stop,log=task.log)
    with closing(journal.db):
        key="武将升级·"+hero["id"]
        if journal.has_pending(key):
            raise ReportRetry(f"武将 · {name}上次升级待核实")
        entry=journal.record(key)
        task.click(offer[0])
        after,values=detail(task)
        if not matches(after,hero) or values[0]!=level+1:
            raise ReportRetry(f"武将 · {name}升级结果不明，不重复提交")
        journal.confirm(entry)
    turn.update(hero,level=level+1,power=power_of(task.reader,after))
    campaign_state(task.build_db,False)
    task.log(f"武将 · {name}已升至{level+1}级，本轮升级结束")


def power_of(reader,im):
    seen=set()
    for box in ((200,459,86,30),(207,460,76,29)):
        reads=[reader.read(im,box,s) for s in (3,4)]
        seen.update(v for v in reads if isinstance(v,str) and re.fullmatch(r"[1-9]\d{2,8}",v))
        if len(seen)>1:
            return
        if seen and reads[0]==reads[1] and reads[0] in seen:
            return int(reads[0])


def star_once(task, daily, turn, hero, current):
    name,tier=hero["name"],hero["tier"]
    im=current[0]
    if any(daily.has_pending(prefix+n) for n in (name,heroes.GUIDED)
           for prefix in ("指引兑换·","专属碎片升星·")):
        raise ReportRetry(f"升星 · {name}上次结果待核实，不重复提交")
    state=open_star(task,current)
    if not state.shards:
        raise ReportRetry(f"升星 · {name}专属数量未核实")
    stock=inventory(task.reader,task.last_image,state)
    owned,cost=state.shards
    turn.update(hero,shards=state.shards,stock=stock)
    task.log(f"升星 · {name}专属 {owned}/{cost}，通用 {stock if stock is not None else '未核实'}")
    if owned<=cost:
        allowed=(owned<cost and hero["id"] in turn.plan["exchange"]
                 and task.policy.guided_star_exchange and exchange_eligible(name))
        if allowed:
            if tier not in turn.plan["reserve"] or rarity(im)!=tier or stock is None:
                raise ReportRetry("升星 · 品质或通用库存未核实")
            fresh=task.frame()
            if (not modal_matches(im,fresh) or star.dialog(task.reader,fresh)!=state
                    or inventory(task.reader,fresh,state)!=stock):
                raise ReportRetry("升星 · 兑换前身份或库存变化")
            reserve=turn.plan["reserve"][tier]
            needed=guide.gap(owned,cost,max(0,stock-reserve))
            task.log(f"升星 · {name}缺 {cost-owned}，保留 {reserve}，可动用 {max(0,stock-reserve)}")
            if needed:
                task.star_tier=tier
                task.use_exchange_choice=True
                state=guide.exchange(task,daily,name,state,reserve=reserve)
                if state.shards!=(cost,cost):
                    raise ReportRetry("升星 · 未确认补齐本格")
                # Inventory is shared. Invalidate other stale quotes after conversion.
                for other in turn.roster["heroes"]:
                    if other["tier"]==tier:
                        other["stock"]=None
                turn.update(hero,shards=state.shards,stock=stock-needed)
            else:
                allowed=False
        if not allowed:
            star.close_dialog(task,state)
            reason=("专属刚好相等，保留" if owned==cost else "扣除预留后不足或未授权兑换")
            return detail(task),reason
    if (not star.submit(task,daily,name,state,original=im)
            or daily.has_pending("专属碎片升星·"+name)):
        raise ReportRetry(f"升星 · {name}按钮或结果未核实，停止培养")
    after=detail(task)
    image,(level,info,_)=after
    if not matches(image,hero) or info[0]!=state.progress+1:
        raise ReportRetry("升星 · 结果与原武将不一致")
    turn.update(hero,progress=info[0],level=level,power=power_of(task.reader,image),shards=None)
    if info[0]<25:
        fresh=open_star(task,after)
        turn.update(hero,shards=fresh.shards,stock=inventory(task.reader,task.last_image,fresh))
        star.close_dialog(task,fresh)
        after=detail(task)
    return after,None


def cultivate(task, daily, mode, target, *, stage=0):
    turn=active()
    try:
        rows=turn.candidates(mode)
        if not rows:
            return
        current=first(task,roster(task))
        for rank,hero in enumerate(rows,1):
            name=hero["name"]
            if name.startswith("待核对"):
                raise ReportRetry("武将 · 姓名待核对，禁止培养")
            if mode == "level":
                limit=min(target,turn.plan["levels"].get(hero["id"],target))
                label=f"{limit}级"
            else:
                # Account limits are whole stars. Report targets can include partial stars.
                limit=min(target*5+stage,turn.plan["stars"].get(hero["id"],5)*5)
                label=f"{limit//5}星" + (f"{limit%5}阶" if limit%5 else "")
            task.log(f"武将培养 · V{turn.plan['version']} 第{rank}位 {name} · 目标 {label}")
            current=seek(task,turn,current,hero)
            image,(level,info,_)=current
            turn.update(hero,level=level,progress=info[0],power=power_of(task.reader,image))
            if (level if mode=="level" else info[0]) >= limit:
                task.log(f"武将 · {name}已达目标，检查下一位")
                continue
            if mode=="level":
                reason=level_once(task,turn,hero,current)
                if not reason:
                    return
            else:
                current,reason=star_once(task,daily,turn,hero,current)
            if reason:
                wait=turn.plan["wait_"+mode]
                task.log(f"武将 · {name} · {reason}，"+("等待下轮" if wait else "继续检查下一位"))
                if wait:
                    return
    except Exception:
        turn.blocked=True
        task.log("武将培养 · 核验中断，本轮禁止继续培养")
        raise

