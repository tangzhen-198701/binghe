"""Offline regression using local calibration screenshots. No browser or live actions."""
import sqlite3
import sys
from tempfile import TemporaryDirectory
from pathlib import Path
import cv2
from unittest.mock import patch
from run_daily import Daily, Reader, run, Pause
from browser_connection import BrowserConnection
from contextlib import closing
import numpy as np


class TemplateReplay:
    def __init__(self, states):
        self.states = iter(states)
        self.current = next(self.states)

    def advance(self):
        self.current = next(self.states)

    def request(self, command):
        assert command == "scrollDaily"
        self.advance()

    def screen(self):
        screen = np.zeros((1032,1920,3),np.uint8)
        screen[182:1028,484:960] = d.refs[self.current]
        return screen

    def click(self,x,y):
        print(self.current,"click",x-484,y-182)
        self.advance()


class ViewportReplay(TemplateReplay):
    """Use real PNG decode, crop and OCR on alternating normal and maximized tabs."""
    mode = "background"

    def screen(self, *, game_only=False):
        large = self.current % 2
        x,y,w,h = (1340,35,705,1253) if large else (360,60,474,843)
        size = (2300,1350) if large else (1200,945)
        tab = np.zeros((size[1],size[0],3),np.uint8)
        tab[y:y+h,x:x+w] = cv2.resize(d.refs[self.current],(w,h))
        conn = BrowserConnection.__new__(BrowserConnection)
        conn.mode = self.mode
        conn.directory = TemporaryDirectory()
        with conn.directory as directory:
            def screen_request(command, *, path):
                assert command == "screen" and Path(path).parent == Path(directory)
                cv2.imencode(".png",tab)[1].tofile(path)
                return dict(game=True,surface=list(size),x=x,y=y,width=w,height=h,
                            backing=[w,h],targetHeight=1920 if large else 1280)
            conn.request = screen_request
            return conn.screen(game_only=game_only)


Replay = ViewportReplay if "--viewport" in sys.argv else TemplateReplay

with closing(Reader()) as reader, patch("game_packs.sgbh.tasks.daily.daily.time.sleep"), patch(
        "game_packs.sgbh.tasks.daily.daily.sqlite3.connect",return_value=sqlite3.connect(":memory:",isolation_level=None)):
    d = Daily(Replay([15,2,17,17,18,19]),reader)
    run(d,True)
    assert d.home()
    if 102 in d.refs:
        d.browser = Replay([102,102])
        d.frame()
        tasks = d.scan()
        assert tasks["每日任务"][1] and tasks["演武场"][1]
        assert not tasks["三国派对"][1]
        reader.close()
        assert reader.read(d.last,(123,20,228,80)) == "今日良策"
    # Frame 35 is the 3-level farm search. Frame 23 has the same level on bandits.
    d.browser = Replay([21,23,31,30,29,26,28,29,29,30,30,31,31,35,32,33,34])
    d.frame()
    d.gather("农舍")
    assert d.count("农舍")==1
    d.browser = Replay([23,24,62])
    d.frame()
    assert d.select_resource("煤矿") == 7
    d.browser = Replay([7,8,10,11])
    d.frame()
    d.fight()
    assert d.count("切磋")==1
    assert d.count("元宝")==0
    d.browser = Replay([47])
    d.frame()
    try:
        d.fight()
    except Pause as exc:
        assert "免费次数" in str(exc)
    else:
        raise AssertionError("零次数未拦截")
    d.browser = Replay([70])
    try:
        d.frame()
    except Pause as exc:
        assert "其他地方" in str(exc)
    else:
        raise AssertionError("登录冲突未拦截")
    d.db.close()
    print("回放通过")

