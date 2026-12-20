"""Identify a named hero and an experience-only upgrade in the calibrated game view."""
import re

import cv2
import numpy as np

from daily_policy import amount
from quest import match_icon, reference


def level_goal(text):
    match = re.fullmatch(r"将([1-5])名武将提升至([1-9]\d?)级(?:([0-4])/\1)?", text)
    if match and int(match[3] or 0) < int(match[1]):
        return int(match[1]), int(match[2])


def first_side_goal(reader, image, lines, heading):
    """Only the first visible row, with the task and its own 前往 both confirmed."""
    hits = [(text, y) for text, x, y in lines
            if x < 275 and 32 <= y - heading <= 52 and level_goal(text)]
    if len(hits) != 1:
        return
    text, y = hits[0]
    buttons = [(x, by) for word, x, by in lines
               if word == "前往" and 350 < x < 450 and 40 <= by - y <= 62]
    if len(buttons) == 1 and reader.read(image, (15, y-17, 320, 36), 3) == text:
        return text, buttons[0]


def _sample(key):
    try:
        return reference("hero_" + key)
    except (OSError, ValueError, cv2.error):
        return


def _find(image, key, box, threshold=.90):
    x, y, w, h = box
    template = _sample(key)
    if template is not None:
        point = match_icon(image[y:y+h, x:x+w], template, threshold, (1,))
        if point:
            return x + point[0], y + point[1]


def menu(image):
    # A tutorial hand covers the right half of the helmet.
    return _find(image, "menu", (90, 765, 76, 81))


def is_roster(reader, image):
    return (reader.read(image, (130, 4, 218, 42), 3) in ("武将列表", "我的武将")
            or reader.read(image, (175, 783, 126, 41), 3) == "武将招募")


def portrait(image, name):
    tile = _sample("card_" + name)
    if tile is None:
        return
    area = image[50:765]
    h, w = tile.shape[:2]
    if h > len(area) or w > area.shape[1]:
        return
    # The hand and pulse cover different parts of the face. Require matching
    # uncovered pixels as well as correlation. This only opens the detail page.
    _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(area, tile, cv2.TM_CCOEFF_NORMED))
    if score >= .64:
        delta = cv2.absdiff(area[y:y+h, x:x+w], tile)
        if np.mean(delta.max(axis=2) < 18) >= (.33 if score >= .72 else .60):
            return x + w//2, 50 + y + h//2


def is_hero(image, name):
    return _find(image, "name_" + name, (30, 140, 50, 99)) is not None


def detail_level(reader, image, name):
    if is_hero(image, name):
        level = re.fullmatch(r"等级([1-9]\d?)", reader.read(image, (45, 554, 77, 40), 3))
        if level:
            return int(level[1])


def guided_upgrade(image):
    # Animated hand covers the price. This detection only permits dismissing the guide.
    return _find(image, "hand", (198, 719, 160, 121), .77) is not None


def upgrade_offer(reader, image):
    # Ignore other currencies, grey buttons and red prices even if OCR drops a decimal.
    if guided_upgrade(image) or not _find(image, "xp", (140, 705, 170, 47)):
        return
    button = cv2.cvtColor(image[690:746, 136:340], cv2.COLOR_BGR2HSV)
    if np.mean(cv2.inRange(button, (32, 105, 95), (115, 255, 255)) > 0) < .35:
        return
    price = button[29:, 65:161]
    if np.count_nonzero((price[:,:,1] > 125) & (price[:,:,2] > 135)
                        & ((price[:,:,0] < 9) | (price[:,:,0] > 170))) > 8:
        return
    lines = reader.labels(image)
    buttons = [(x, y) for t, x, y in lines if t == "升级" and 215 < x < 260 and 690 < y < 719]
    costs = [t.split("/") for t, x, y in lines if 200 < x < 300 and 719 <= y < 744 and t.count("/") == 1]
    if len(buttons) == len(costs) == 1:
        have, need = map(amount, costs[0])
        if need and have is not None and have >= need:
            return buttons[0], have, need
