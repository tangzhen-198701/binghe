"""Trusted targets for the existing SGBH desktop adapters. No device access."""
GAME_URL = "https://www.wanyiwan.top/game/sgbhsd"
BROWSER_TITLE = "三国冰河时代"
GAME_SIZE = (476, 846)
GAME_LEFT, GAME_TOP = 484, 182


def game_title(title):
    return "".join(title.split()).replace("：", ":") in {"三国:冰河时代", BROWSER_TITLE}


def check_raid_templates(load):
    for n in (4, 6, 7, 8, 9, 10, 12, 23, 31, 34, 35, 190):
        if load(f"raid{n}").shape != (GAME_SIZE[1], GAME_SIZE[0], 3):
            raise ValueError("流寇模板尺寸错误")
