"""Visible roster on the normalized game canvas, highest level first per tier."""
from dataclasses import dataclass, replace
from itertools import combinations

import cv2
import numpy as np

TIERS = ("传奇", "史诗", "精英")
COUNTER = {"吴": "蜀", "蜀": "魏", "魏": "吴"}
_TROOPS = (("骑兵", 0, 9), ("步兵", 48, 73), ("弓兵", 90, 115))


@dataclass(frozen=True)
class Card:
    point: tuple[int, int]
    tier: str
    nation: str
    troop: str


def bonuses(team, enemy=None):
    if (len(team) != 3 or {c.troop for c in team} != {"骑兵", "步兵", "弓兵"}
            or any(c.nation not in ("群", "蜀", "魏", "吴") for c in team)):
        return None
    if len({c.nation for c in team}) != 1:
        return 0, 0
    return 20, 20 if enemy and COUNTER.get(team[0].nation) == enemy else 0


def _badge(area, ranges):
    h, s, v = cv2.split(area)
    hits = [label for label, lo, hi in ranges
            if np.mean((h >= lo) & (h <= hi) & (s > 105) & (v > 145)) > .15]
    return hits[0] if len(hits) == 1 else ""


def _covered_troop(image, hsv, card, cards, tips):
    """Compare the exposed diamond tip with intact badges on this same frame."""
    x,y = card.point
    if not any(75 < x-tx < 125 and abs(y-ty) < 30 for tx,ty in tips):
        return ""
    hand = hsv[y+49:y+62,x-49:x-42]
    if np.mean(cv2.inRange(hand,(0,0,205),(25,130,255)) > 0) < .85:
        return ""

    def edge(frame, point):
        cx,cy = point
        return frame[cy+53:cy+60,cx-32:cx-29]

    colors = edge(hsv,card.point)
    match = _badge(colors,_TROOPS)
    if not match:
        return ""
    _,lo,hi = next(row for row in _TROOPS if row[0] == match)
    if cv2.countNonZero(cv2.inRange(colors,(lo,106,146),(hi,255,255))) < 12:
        return ""
    patch = edge(image,card.point)
    if np.ptp(colors[:,:,2]) < 50:
        return ""
    peers = [c.troop for c in cards if c.troop
             and cv2.absdiff(patch,edge(image,c.point)).mean() < 25]
    return match if len(peers) >= 2 and set(peers) == {match} else ""


def visible(image):
    if getattr(image, "shape", None) != (846, 476, 3):
        return []
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    cards = []
    by,bx = np.ogrid[:18,:18]
    outside_badge = abs(by-10)+abs(bx-10) > 10
    for x in (10, 126, 242, 358):
        # Detect the long horizontal rim and a matching left edge. Dark,
        # unowned portraits and the multicoloured artwork fail these checks.
        h, s, v = cv2.split(hsv[:764, x-2:x+106])
        for tier, lo, hi in zip(TIERS, (10, 132, 95), (26, 152, 112)):
            rim = (h >= lo) & (h <= hi) & (s > 90) & (v > 185)
            last = -200
            for y in np.flatnonzero(rim[:, 15:95].mean(axis=1) > .82):
                y = int(y)
                if not 20 <= y <= 620 or y-last < 160:
                    continue
                if (v[y-5:y-2, 15:95] < 95).mean() < .65:
                    continue
                if rim[y+12:y+137, :6].mean(axis=0).max() < .65:
                    continue
                nation = _badge(hsv[y+6:y+26, x+4:x+27],
                                (("群", 135, 158), ("蜀", 48, 74), ("魏", 92, 117), ("吴", 0, 23)))
                # The blue elite border can otherwise look like an archer badge.
                badge = hsv[y+129:y+147, x+3:x+21].copy()
                badge[outside_badge] = 0
                troop = _badge(badge, _TROOPS)
                cards.append(Card((x+54, y+82), tier, nation, troop))
                last = y
    if any(not c.troop for c in cards):
        from game_packs.sgbh.vision.task_guides import fingertips
        tips = list(fingertips(image))
        cards = [c if c.troop else replace(c,troop=_covered_troop(image,hsv,c,cards,tips))
                 for c in cards]
    return sorted(cards, key=lambda c: (TIERS.index(c.tier), c.point[1]//10, c.point[0]))


def describe(cards, log):
    for nation in ("群", "吴", "蜀", "魏"):
        group = [c for c in cards if c.nation == nation]
        if any(bonuses(team) for team in combinations(group, 3)):
            extra = f"，对{COUNTER[nation]}另加20%" if nation in COUNTER else ""
            log(f"出征参考 · {nation}可配骑步弓，最终伤害+20%{extra}")
