"""Task-directed bandits. Verify the current formation before changing troops."""
import re
import cv2
import numpy as np

from game_packs.sgbh.tasks.report.quest import ReportRetry, check_troop_shortage, control, match_icon, reference
from infrastructure.frame_diagnostics import failure
from game_packs.sgbh.policies.gameplay import current_rules

POWER = r"战力[:：·.,]?(\d{1,11})"


def march_header(reader, im):
    # Expanded march list has a down triangle and blue recall buttons below it.
    if not any(reader.read(im,(37,198,48,26),s) == "行军" for s in (3,4)):
        return
    white = im[207:219,19:37].min(axis=2) > 150
    if white[:6].sum() > white[7:].sum()+12 and cv2.inRange(
            im[227:366,136:171],(145,80,0),(255,225,125)).mean() > 15:
        return 60,211


def diamond(im):
    region = im[330:482,110:366]
    mask = cv2.inRange(cv2.cvtColor(region,cv2.COLOR_BGR2HSV),(82,58,185),(104,255,255))
    contours = cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]
    points = []
    for c in contours:
        x,y,w,h = cv2.boundingRect(c)
        if 180<w<250 and 65<h<=152 and abs(x+w/2-128)<18:
            # Top vertex plus both sloping edges, even when the search sheet clips the bottom.
            top = c[c[:,:,1].argmin(),0,0]
            if abs(top-128)<22 and y<45:
                points.append((110+x+w//2,330+y+72))
    if len(points)==1:
        return points[0]


def recommended(reader, im):
    scores = [reader.read(im,(145,249,185,34),s) for s in (3,4,5)]
    values = [int(m[1]) for text in scores if (m:=re.fullmatch(r"推荐战力[:：·.,]?([1-9]\d{2,10})",text))]
    if len(values)>=2 and len(set(values))==1:
        return values[0]


def knobs(im):
    tile = reference("raid10")[380:419,379:400]
    scores = cv2.matchTemplate(im[312:615,145:404],tile,cv2.TM_CCOEFF_NORMED)
    peaks = cv2.dilate(scores,np.ones((45,25),np.uint8))
    # Resampling can shift the leftmost knob by a couple of pixels. Keep
    # input inside the device's slider bounds even when the image shifts.
    return [(max(162,int(x)+155),int(y)+331) for y,x in zip(*np.where((scores==peaks)&(scores>.82)))
            if 160 <= 155+x <= 393 and 350 <= y+331 <= 613]


def verified_formation(reader,im):
    from game_packs.sgbh.tasks.events.menghuo_poll import troops, match_text
    return bool(knobs(im) and troops(reader,im) is not None and
                match_text(reader,im,(4,741,217,34),POWER))


def threshold_position(low, high, target):
    """Aim half a soldier above the threshold. A pixel may span 100 soldiers."""
    x, power, count = low
    end, upper, total = high
    if not power <= target < upper or end <= x or total <= count:
        return None
    fraction = (target-power)/(upper-power) + .5/(total-count)
    pos = round(x + (end-x)*fraction, 4)
    return pos if x < pos < end else None


def stable_read(frame,read,stop,initial=None,log=None,*,until_settled=False):
    """Allow the numbers to settle without issuing another input."""
    image = frame() if initial is None else initial
    previous = read(image)
    def describe(data):
        if data is None:
            return "未读清"
        if len(data) == 3:
            count,power,_ = data
        else:
            power,count = data
        return f"{count}兵/战力{power}"
    readings = [describe(previous)]
    observed = set()
    while until_settled or len(readings) < 5:
        if stop.is_set() or (len(readings)>1 and stop.wait(.25)):
            raise InterruptedError
        image = frame()
        data = read(image)
        readings.append(describe(data))
        if data is not None and previous == data:
            return image,data
        if until_settled:
            transition = (previous, data)
            if transition in observed:
                break
            observed.add(transition)
        previous = data
    if log:
        failure(log,"流寇配兵",image,"兵数或战力连续未稳定 · " + " → ".join(readings),readings,
                boxes=[(108,73,260,46),(5,708,240,37),(4,741,217,34)])
    raise ReportRetry("流寇 · 兵数或战力不稳定，未出征")


def odds_absent(reader, im):
    """A dark empty label is distinct from a failed OCR of a warning."""
    box = (295, 734, 170, 50)
    area = im[746:769, 313:454]
    if area.size == 0 or not 12 < area.mean() < 145 or np.ptp(area.astype(float), axis=(0,1)).max() > 35:
        return False
    return all(reader.read(im, box, s) == "" for s in (3,4,5))


def reinforce(reader, phone, frame, stop, log, target, initial, victory):
    """Keep the initial lineup, search both ways and stop on evidence, not a page budget."""
    from game_packs.sgbh.tasks.events.menghuo_poll import troops, match_text
    policy = current_rules()
    if type(target) is not int or target <= 0:
        raise ReportRetry("流寇 · 推荐战力未核实")

    def read(im):
        count = troops(reader, im)
        if count is None:
            return
        power = match_text(reader, im, (4,741,217,34), POWER)
        value = int(power[1]) if power else None
        if count > 0 and victory(im):
            return count, value, "胜券在握"
        if value is None:
            return
        if (count > 0 and value > target and policy.bandit_power_without_odds
                and odds_absent(reader, im)):
            return count, value, "无胜算栏，战力严格高于推荐"
        return count, value, ""

    def checked(im):
        return stable_read(frame, read, stop, im, log, until_settled=True)

    im, data = checked(initial)
    if not data[2] and not policy.bandit_reinforce:
        raise ReportRetry("流寇 · 补兵已关闭，当前编队未达出征条件")
    direction = "up"
    seen = []
    while not data[2]:
        if stop.is_set():
            raise InterruptedError
        # Portrait and level identify the viewport independently of moving knobs.
        page = cv2.resize(im[335:611,10:94], (42,138), interpolation=cv2.INTER_AREA)
        boundary = any(cv2.absdiff(page, old).mean() < 2 for old in seen)
        if boundary:
            if direction == "down":
                raise ReportRetry("流寇 · 未找到可继续增加的兵力且未确认胜券在握或无胜算栏过线，退出本轮")
            direction = "down"
            seen.clear()
            log("流寇 · 向上滑动已到边界，反向检查列表上方兵种")
        seen.append(page)
        tried = set()
        while not boundary and not data[2]:
            if stop.is_set():
                raise InterruptedError
            row = next(((x,y) for x,y in knobs(im) if x < 389
                        and not any(abs(y-b) <= 5 and x <= a for a,b in tried)), None)
            if not row:
                break
            x,y = row
            tried.add(row)
            phone.request("quantityDrag", x=x, y=y, direction=390)
            if stop.wait(.65):
                raise InterruptedError
            im, new = checked(frame())
            if new[0] < data[0] or (new[1] is not None and new[1] < data[1]):
                raise ReportRetry("流寇 · 补兵后兵数或战力减少，未出征")
            if new[0] > data[0]:
                log(f"流寇 · 补兵至{new[0]}兵，战力{new[1]}")
            else:
                log("流寇 · 滑块未增加兵力，检查其余兵种")
            data = new
        if data[2]:
            break
        phone.request("scrollFormation", direction=direction)
        if stop.wait(.8):
            raise InterruptedError
        im, new = checked(frame())
        if data[:2] != new[:2]:
            raise ReportRetry("流寇 · 翻页后配兵变化，停止")
        data = new
    log(f"流寇 · 已核实{data[2]}，{data[0]}兵，战力{data[1]}，推荐{target}，检查出征消耗")
    return im


def minimize(reader, phone, frame, tap, stop, log, target, initial):
    from game_packs.sgbh.tasks.events.menghuo_poll import troops, match_text

    def read(im):
        count = troops(reader,im)
        power = match_text(reader,im,(4,741,217,34),POWER)
        if count is not None and power:
            return int(power[1]), count

    def sample():
        return stable_read(frame,read,stop,log=log)

    def move(x,y,end):
        if stop.is_set() or not 162 <= x <= 393:
            raise ReportRetry("流寇 · 配兵滑块已变化")
        phone.request("quantityDrag",x=x,y=y,direction=end)
        if stop.wait(.55):
            raise InterruptedError
        im, data = sample()
        row = [a for a,b in knobs(im) if abs(b-y)<5]
        if len(row)!=1:
            raise ReportRetry("流寇 · 调整后兵种行未核实")
        return im, data, row[0]

    check_troop_shortage(reader, initial)
    before = read(initial)
    if not before or before != read(frame()):
        raise ReportRetry("流寇 · 未核实初始兵数和战力")
    log(f"流寇 · 推荐战力 {target}，初始 {before[0]}，按实测战力调兵")
    if before[1]:
        tap(*control(initial,"清空兵力"),1)
    im, data = sample()
    if data[1]:
        raise ReportRetry("流寇 · 清空兵力未核实")
    adjusted = False
    for _page in range(12):
        rows = knobs(im)
        log(f"流寇 · 配兵第{_page+1}屏，识别滑块{len(rows)}行，当前{data[1]}兵，战力{data[0]}")
        for x,y in rows:
            if x>185:
                continue
            base = data
            if base[0] <= target:
                im,data,knob = move(x,y,390)
                if data[1]<=base[1] or data[0]<=base[0]:
                    raise ReportRetry("流寇 · 兵数或战力未随滑块增加")
                adjusted = True
                if data[0]<=target:
                    continue
                low,high = (x,*base),(knob,*data)
                for _ in range(current_rules().bandit_drag_probes):
                    unit = (high[1]-low[1])/(high[2]-low[2])
                    if abs(data[0]-target) <= 2*unit:
                        break
                    pos = threshold_position(low,high,target)
                    if pos is None or pos == knob:
                        break
                    previous = data
                    im,data,knob = move(knob,y,pos)
                    log(f"流寇 · 拖动配兵滑块后共{data[1]}兵，战力{data[0]}，推荐{target}")
                    if data == previous or data in (low[1:],high[1:]):
                        break
                    if not (low[1]<data[0]<high[1] and low[2]<data[1]<high[2]):
                        raise ReportRetry("流寇 · 拖动后兵数或战力超出实测范围")
                    if data[0]>target:
                        high = pos,*data
                    else:
                        low = pos,*data
                # A browser may snap to whole pixels. Use the closer measured
                # endpoint instead of walking back across a full pixel with +/-.
                best = min((low,high),key=lambda p:abs(p[1]-target))
                if abs(data[0]-target) > abs(best[1]-target) + 2*unit and knob != best[0]:
                    im,data,knob = move(knob,y,best[0])
                    if data != best[1:]:
                        if not (low[1] <= data[0] <= high[1] and low[2] <= data[1] <= high[2]
                                and abs(data[0]-target) <= 128*unit):
                            raise ReportRetry("流寇 · 临界位置回调后超出实测配兵范围")
                        log(f"流寇 · 滑块取整后实测{data[1]}兵，战力{data[0]}，继续逐兵核验")
            # Prove the boundary with the real +/- controls, including equality.
            for _ in range(128):
                if data[0]>target and data[1]==1:
                    log(f"流寇 · 只需 1 兵，战力 {data[0]} > {target}")
                    return im
                delta = -1 if data[0]>target else 1
                px = 128 if delta<0 else 424
                if cv2.inRange(im[y-15:y+15,px-15:px+15],(145,80,0),(255,225,130)).mean()<75:
                    raise ReportRetry("流寇 · 微调按钮不可用")
                previous = data
                tap(px,y,.35)
                im,data = sample()
                if data[1]!=previous[1]+delta or (data[0]-previous[0])*delta<=0:
                    raise ReportRetry("流寇 · 单兵变化未核实")
                if delta==1 and data[0]>target:
                    log(f"流寇 · 已核实 {previous[0]} ≤ {target} < {data[0]}，共 {data[1]} 兵")
                    return im
            raise ReportRetry("流寇 · 未找到刚超过推荐战力的兵量")
        if stop.is_set():
            raise InterruptedError
        prior = im[326:612,:100].copy()
        phone.request("scrollFormation")
        if stop.wait(.8):
            raise InterruptedError
        im,after = sample()
        if after != data:
            raise ReportRetry("流寇 · 翻页后兵数或战力变化，停止配兵")
        if cv2.absdiff(prior,im[326:612,:100]).mean()<2:
            break
    check_troop_shortage(reader, im)
    reason = (f"已调{data[1]}兵，战力{data[0]}未超过推荐{target}" if adjusted
              else "未确认可操作的空兵力滑块，无法判断可用兵力")
    failure(log, "流寇配兵", im, reason)
    raise ReportRetry(f"流寇 · {reason}，不出征")
