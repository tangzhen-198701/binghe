"""Recognize rewards shown on entry to campaign stages and after claiming a prize."""
import re

import cv2

from game_packs.sgbh.tasks.beacon.beacon import locate
from game_packs.sgbh.policies.gameplay import current_rules


def chapter_prize(im):
    """The upper right card also shows a green progress bar before completion."""
    if not current_rules().campaign_chapter_rewards:
        return
    title = locate(im, "campaign_chapter_title", (315, 48, 425, 135), .75)
    if title:
        x, y = title
        point = locate(im, "campaign_chapter_ready", (x-46, y+19, x+51, y+50), .78)
        if point and abs(point[0]-x) < 9 and abs(point[1]-y-34) <= 5:
            return point


def new_hero_continue(reader, im):
    if getattr(im,"shape",None) != (846,476,3):
        return
    share = im[780:816,360:452]
    if cv2.countNonZero(cv2.inRange(share,(0,110,0),(110,255,150))) < 550:
        return
    if (reader.read(im,(347,776,117,46),4) == "分享"
            and reader.read(im,(175,632,134,41),4) == "武将技能"
            and re.fullmatch(r"恭喜获得(?:精英|史诗|传奇)武将[一—-]?[一-龥]{2,5}",reader.read(im,(38,774,307,49),4))
            and reader.read(im,(149,812,175,34),4) == "点击任意位置继续"):
        return 238,830


def reward_action(reader, im):
    """Never treat a generic confirmation or an item selector as a reward."""
    if point := new_hero_continue(reader,im):
        return "新武将展示点继续",point
    title = (locate(im, "rewards", (64, 28, 416, 325), .74)
             or locate(im, "campaign_campaign_reward", (64, 28, 416, 325), .73))
    # A confirmation can be centered or below the item grid. A confirm button
    # alone could also mean buying an item or starting automatic challenges.
    confirm = locate(im, "campaign_confirm", (55, 310, 435, 834), .77)
    if title and not confirm:
        more = locate(im, "continue", (125, 637, 351, 846), .75)
        if more:
            return "点击继续", more
    if not title and not confirm:
        return
    labels = reader.labels(im)
    if any(re.search("购买|消耗|支付|充值|自选|请选择|是否|取消|[￥¥]", t) for t,_,_ in labels):
        return
    if not title and not any(re.match(r"^(?:恭喜.*获得|获得|已获得|成功获得)", t)
                             for t,_,y in labels if y < confirm[1]):
        return
    if confirm:
        return "确认", confirm
    for text, x, y in labels:
        if text in ("确认", "确定", "点击继续") and 45 < x < 431 and 310 < y < 826:
            return text, (x, y)
    # No footer text yet. Only use empty space on the blue results page.
    area = im[758:797, 173:303]
    if cv2.inRange(area, (24, 0, 0), (135, 85, 68)).mean() > 220:
        return "关闭奖励", (238, 779)
