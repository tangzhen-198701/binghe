"""Local observations only. Never infer a level from a requirement or a timer."""
import re
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

NAMES = ("火炉", "厨房", "猎人小屋", "伐木厂", "煤矿", "铁矿", "仓库", "城墙", "太学院", "军医所", "使节馆舍")
LABEL = re.compile(r"(火炉|厨房|猎人小屋|伐木[场厂]|煤矿|铁矿|仓库|城墙|太学院|军医所|使节馆舍)(?:等级[:：]?|Lv\.?|(?=\d{1,2}级))([1-9]\d?)(?:级)?(?:→\d+级?)?", re.I)


def labels(text):
    values = {}
    for line in text.splitlines():
        match = LABEL.fullmatch(line.replace(" ", ""))
        if match:
            name = match[1].replace("伐木场", "伐木厂")
            values.setdefault(name, set()).add(int(match[2]))
    return {k: next(iter(v)) for k,v in values.items() if len(v)==1}


def remember(levels, source, log, path=Path("profiles/buildings.db")):
    from scheduler.rotation import account_state
    if account_state is not None:
        path = account_state / "buildings.db"
    path.parent.mkdir(exist_ok=True, parents=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS observations (seen TEXT, source TEXT, name TEXT, level INTEGER)")
        now = datetime.now().astimezone().isoformat()
        db.executemany("INSERT INTO observations VALUES(?,?,?,?)",
                       [(now,source,k,v) for k,v in levels.items()])
        prior = dict(db.execute("SELECT name,level FROM observations ORDER BY rowid"))
    current = [f"{k} {v}级" for k,v in levels.items()]
    log("建筑记录 · " + source + " · " + ("、".join(current) or "未看到可确认的等级"))
    if source == "进城":
        missing = [k + (f"（上次{prior[k]}级）" if k in prior else "")
                   for k in NAMES[:4] if k not in levels]
        if missing:
            log("建筑待核实 · " + "、".join(missing))


def furnace_level():
    """Read the most recent observation for this account without creating a DB."""
    from scheduler.rotation import account_state
    path = (account_state or Path("profiles")) / "buildings.db"
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
        row = db.execute("SELECT level FROM observations WHERE name='火炉' ORDER BY rowid DESC LIMIT 1").fetchone()
    return row[0] if row and type(row[0]) is int and 1 <= row[0] <= 99 else None


def on_city(reader, image, log, preview=False):
    from game_packs.sgbh.policies.gameplay import current_rules
    if not current_rules().remember_buildings or getattr(image,"shape",None) != (846,476,3):
        return
    lines = []
    for text,x,y in reader.labels(image):
        if not (50 <= x <= 424 and 120 <= y <= 660) or not labels(text):
            continue
        left = max(0,min(256,x-110))
        second = reader.read(image,(left,y-19,220,38),4)
        if labels(text)==labels(second):
            lines.append(text)
    levels = labels("\n".join(lines))
    if preview:
        log("建筑预览 · " + str(levels or "未看到可确认的等级"))
    else:
        remember(levels,"进城",log)

