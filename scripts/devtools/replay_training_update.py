"""Replay the player-provided training and recruitment screenshots offline."""
from pathlib import Path
import sys
from types import SimpleNamespace

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / path) for path in ("packages/core", "packages/device")]

from browser_connection import GameFrame
from game_packs.sgbh.tasks.daily.daily import Reader
from game_packs.sgbh.tasks.daily.recruitment import RecruitmentPage, reward_exit
from game_packs.sgbh.tasks.city.troop_training import bubble, busy_button, offer, selected_level, training_back_point
from game_packs.sgbh.tasks.city.training_speed import panel, charge
from game_packs.sgbh.navigation.return_path import escape
from game_packs.sgbh.tasks.alliance.alliance_daily import recommended_node
from game_packs.sgbh.tasks.hero.hero_training import FIRST, detail_level, upgrade_offer


def screenshot(directory, identifier, rectangle, top=0):
    path = next(directory.glob(f"codex-clipboard-{identifier}*.png"))
    raw = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
    x,y,w,h = rectangle
    canvas = cv2.copyMakeBorder(raw[y:y+h,x:x+w],top,645-top-h,0,0,cv2.BORDER_CONSTANT)
    return GameFrame(canvas)


def replay(directory):
    reader = Reader()
    busy = screenshot(directory,"1c266df7",(56,0,363,516),129)
    assert busy_button(reader,busy,"骑兵营") == (350,718)
    print("骑兵训练中：识别手势遮挡的蓝色加速按钮")
    speed = screenshot(directory,"609dce5a",(39,0,363,500),145)
    result = panel(SimpleNamespace(frame=lambda:speed,reader=reader))
    assert result is not None
    _,lines,seconds,items = result
    assert seconds == 8376, seconds
    item,count = charge(items,seconds,500)
    assert (item.kind,item.minutes,count) == ("troop",1,139)
    print(f"练兵加速：剩余 {seconds} 秒，专用一分钟包 {item.count} 个，可用 {count} 个")
    idle = screenshot(directory,"df776e2d",(48,0,363,448),197)
    batch = offer(reader,idle,"步兵营",True)
    assert batch and batch.count == 471 and not batch.missing, batch
    assert selected_level(reader,idle) == 8
    print("空闲训练：识别471人及蓝色训练按钮")
    running = screenshot(directory,"7c1198af",(49,0,363,456),189)
    assert busy_button(reader,running,"步兵营") and training_back_point(reader,running)
    print("训练提交后：识别训练中和左下返回")
    recruit = screenshot(directory,"f05d5fdd",(51,17,363,645))
    page = RecruitmentPage(reader,recruit)
    assert all(isinstance(page.single_draw(i),tuple) for i in range(2))
    assert [page.remaining_free(i) for i in range(2)] == [5,1]
    print("免费招募：两列绿色单次按钮，普通5次、高级1次")
    result = screenshot(directory,"c486138c",(49,8,363,645))
    assert reward_exit(reader,result) == (238,530)
    print("招募奖励：识别安全空白退出点")
    captured = ROOT / "debug/recognition/frame-20261227-094846-1b2409dc6aaa.png"
    if captured.is_file():
        furnace = GameFrame(cv2.imdecode(np.fromfile(captured,np.uint8),cv2.IMREAD_COLOR))
        assert escape(reader,furnace) == ("建筑详情",(238,314))
        print("实测火炉详情：核实建筑名称、当前效果和关闭区域")
    captures = ROOT / "debug/recognition"
    ring = captures / "frame-20261227-095345-34b5c32c5e4d.png"
    if ring.is_file():
        frame = GameFrame(cv2.imdecode(np.fromfile(ring,np.uint8),cv2.IMREAD_COLOR))
        assert escape(reader,frame) == ("城内建筑菜单",(280,270))
        print("实测使节馆舍环形菜单：识别上方空白雪地")
    technology = captures / "frame-20261227-095430-51e9a3688eb3.png"
    if technology.is_file():
        frame = GameFrame(cv2.imdecode(np.fromfile(technology,np.uint8),cv2.IMREAD_COLOR))
        assert recommended_node(frame) == (82,396)
        print("实测同盟科技：识别手势及绿色点赞推荐节点")
    technology_animated = captures / "frame-20261227-101023-6260b80a55f0.png"
    if technology_animated.is_file():
        frame = GameFrame(cv2.imdecode(np.fromfile(technology_animated,np.uint8),cv2.IMREAD_COLOR))
        assert recommended_node(frame) == (78,400)
        print("实测同盟科技动画：亮圈覆盖点赞时仍定位同一科技")
    hero = captures / "frame-20261227-100542-1dd2bae31d8b.png"
    if hero.is_file():
        frame = GameFrame(cv2.imdecode(np.fromfile(hero,np.uint8),cv2.IMREAD_COLOR))
        assert detail_level(reader,frame,FIRST) == 63
        assert upgrade_offer(reader,frame) == ((238,705),841000,550000)
        print("实测武将详情：63级，84.1万/55万经验，可以升级一次")
    archer = captures / "frame-20261227-102649-fd4bf717e9e3.png"
    if archer.is_file():
        frame = GameFrame(cv2.imdecode(np.fromfile(archer,np.uint8),cv2.IMREAD_COLOR))
        assert bubble(frame,"弓兵营") == (238,331)
        assert bubble(frame,"步兵营") is None and bubble(frame,"骑兵营") is None
        print("实测弓兵头像：有手势遮挡，仍能区别同营士兵")
    lower = captures / "frame-20261227-102949-5c089129b289.png"
    if lower.is_file():
        frame = GameFrame(cv2.imdecode(np.fromfile(lower,np.uint8),cv2.IMREAD_COLOR))
        assert offer(reader,frame,"步兵营") == "left"
        print("实测低等级步兵：三按钮布局继续滑动查找最高等级")
    chosen = captures / "frame-20261227-105638-66924a766464.png"
    if chosen.is_file():
        frame = GameFrame(cv2.imdecode(np.fromfile(chosen,np.uint8),cv2.IMREAD_COLOR))
        assert selected_level(reader,frame) == 8
        batch = offer(reader,frame,"步兵营",True)
        assert batch and batch.count == 471 and not batch.missing
        print("实测720p选兵页：最高已解锁8级，471人及普通训练按钮")
    reader.close()


if __name__ == "__main__":
    replay(Path(sys.argv[1]))
