"""Replay the December 27 captured recognition failures without a game connection."""
import argparse
from contextlib import closing
from pathlib import Path
import sys
from threading import Event

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / path) for path in ("packages/core", "packages/device")]

from game_packs.sgbh.tasks.alliance.alliance_daily import alliance_entrance
from game_packs.sgbh.tasks.beacon.beacon import entrance, locate
from browser_connection import GameFrame
from game_packs.sgbh.tasks.caravan.caravan import cart_quality, dispatch_dialog, escort_slots, result_back
from game_packs.sgbh.tasks.daily.daily import Reader
from game_packs.sgbh.tasks.hero.hero_training import FIRST, detail_level, upgrade_offer
from game_packs.sgbh.tasks.report.main_task import build_timer, building_icon, safe_use, selected, task_source
from game_packs.sgbh.tasks.report.quest import available_world_march, report_title, rows, search_panel
from game_packs.sgbh.tasks.daily.recruitment import RecruitmentPage, panel, single
from game_packs.sgbh.tasks.report.report_build import running_speed_button
from game_packs.sgbh.tasks.report.report_goals import parse_goal
from game_packs.sgbh.tasks.city.research import academy_accel
from game_packs.sgbh.tasks.city.resident import first_reply
from game_packs.sgbh.navigation.return_path import escape, restore_known
from game_packs.sgbh.tasks.city.speedups import inventory
from game_packs.sgbh.navigation.town_queue import queue_map
from game_packs.sgbh.tasks.city.troop_training import training_menu


def pixels(path):
    image = cv2.imdecode(np.fromfile(path,np.uint8),cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"无法读取截图 {path}")
    return image


def recorded(directory, stamp):
    matches = sorted(directory.glob(f"frame-20261227-{stamp}-*.png"))
    if len(matches) != 1:
        raise ValueError(f"需要唯一的 {stamp} 故障截图，找到 {len(matches)} 张")
    return GameFrame(pixels(matches[0]))


def recovery(reader, image, map_image, expected):
    """Simulate two verified frames then the map that a successful exit would show."""
    assert escape(reader,image) == expected
    frames = iter(GameFrame(frame.native) for frame in (image,image,map_image))
    taps = []
    assert restore_known(reader,lambda:next(frames),lambda x,y,d:taps.append((x,y)),Event(),lambda _:None)
    assert taps == [expected[1]], taps


def replay(directory, reader):
    for stamp in ("000648","000654","002852","002858"):
        labels = {text for text,_,_ in reader.labels(recorded(directory,stamp))}
        assert {"每日任务","演武场"} <= labels
        assert not labels.intersection(("群雄讨董","七擒孟获"))
        print(stamp,"每日必做画面没有讨董、孟获卡片")
    home = recorded(directory,"001025")
    assert queue_map(home) == "城内" and entrance(home)
    print("00:10:25 烽火台地图入口",entrance(home))
    for stamp,camp,point in (("000931","弓兵营",(220,630)),("000957","弓兵营",(220,630)),
                             ("003010","骑兵营",(130,660)),("003038","骑兵营",(130,660))):
        image = recorded(directory,stamp)
        assert training_menu(reader,image,camp), stamp
        recovery(reader,image,home,("城内兵营菜单",point))
        print(stamp,camp,"训练入口与空白退出",point)
    image = recorded(directory,"002000")
    assert academy_accel(reader,image) == (273,505)
    recovery(reader,image,home,("城内太学院菜单",(250,630)))
    print("00:20:00 太学院加速及空白退出通过")
    for stamp in ("001808","001810","002744","002746"):
        image = recorded(directory,stamp)
        layout = panel(reader,image)
        assert layout, stamp
        assert [single(reader,image,head) for head in layout[1]] == [(123,588),(354,588)], stamp
        assert [RecruitmentPage(reader,image).remaining_free(i) for i in (0,1)] == [5,1], stamp
        recovery(reader,image,home,("招贤馆",layout[0]))
        print(stamp,"普通、高级免费单次及返回通过")
    image = recorded(directory,"002225")
    choice = first_reply(reader,image)
    assert choice and choice[0] == (230,735) and "刘备" in choice[1], choice
    assert first_reply(reader,image) == choice
    print("00:22:25 已核实第一条居民回复",choice[0])
    image = recorded(directory,"001447")
    assert result_back(reader,image) == (270,696)
    assert locate(image,"campaign_victory",(230,60,476,260),.78)
    recovery(reader,image,home,("战斗结算",(270,696)))
    print("00:14:47 商队胜利结算和返回通过")
    for stamp,count in (("001109",5),("001125",5),("001135",4)):
        image = recorded(directory,stamp)
        assert cart_quality(reader,image) == "优良" and dispatch_dialog(image)
        assert len(escort_slots(image)) == count
        print(stamp,"优良马车及护卫人数识别通过",count)
    image = recorded(directory,"002643")
    assert search_panel(image)
    recovery(reader,image,home,("搜索面板",(98,422)))
    print("00:26:43 流寇目标和搜索面板退出通过")
    image = recorded(directory,"001632")
    recovery(reader,image,home,("施工详情",(238,314)))
    print("00:16:32 已有施工详情退出通过")
    assert alliance_entrance(recorded(directory,"001741")) == (289,810)
    print("00:17:41 底栏同盟手势遮挡入口通过")
    march = recorded(directory,"001908")
    assert available_world_march(reader,lambda *_:GameFrame(march.native)) == "1/4"
    print("00:19:08 采集结果待核实时可复核空闲队列1/4，不需重复派遣原资源")


def replay_noon(directory, reader):
    """Inspect native game crops only. The taps in recovery() are local assertions."""
    from game_packs.sgbh.tasks.alliance.alliance_board import dialog, gift_close
    from game_packs.sgbh.policies.gameplay import current_rules
    from game_packs.sgbh.tasks.hero.hero_training import GUIDED
    from game_packs.sgbh.tasks.report.report_build import menu
    from game_packs.sgbh.tasks.hero.star_upgrade import detail
    home = recorded(directory,"001025")
    for stamp in ("115850","120006","120123"):
        image = recorded(directory,stamp)
        assert search_panel(image)
        recovery(reader,image,home,("搜索面板",(188,335)))
        print(stamp,"行军栏展开时，两帧确认安全退出位置")
    recovery(reader,recorded(directory,"115421"),home,("战败提示",(238,816)))
    print("115421 战败页底部退出")
    if list(directory.glob("frame-20261227-124610-*.png")):
        from types import SimpleNamespace
        from game_packs.sgbh.tasks.report.report_build import centered
        recovery(reader,recorded(directory,"124610"),home,("董卓伤害新纪录",(441,286)))
        task = SimpleNamespace(reader=reader,build_target="使节馆舍等级达到22级",is_map=lambda _:False)
        assert centered(task,recorded(directory,"124643")) == (238,400)
        print("124610/124643 延迟弹窗及施工计时定位")
    for stamp in ("115736","115758"):
        image = recorded(directory,stamp)
        assert menu(reader,image,"使节馆舍等级达到22级") == ("加速","使节馆舍",(272,505))
        assert not menu(reader,image,"铁矿等级达到22级")
        print(stamp,"已核实使节馆舍加速，排除其他目标")
    if list(directory.glob("frame-20261227-124910-*.png")):
        from game_packs.sgbh.tasks.hero.guided_star import guided_slot
        from game_packs.sgbh.tasks.hero.hero_training import first_card, is_roster
        roster = recorded(directory,"124824")
        assert is_roster(reader,roster) and first_card(roster) == (64,145)
        assert guided_slot(roster) is None
        assert guided_slot(recorded(directory,"124910")) == (2,3)
        print("124824/124910 首张导航及右侧裁切手势")
    if list(directory.glob("frame-20261227-125521-*.png")):
        from game_packs.sgbh.tasks.alliance.alliance_board import tooltip
        from game_packs.sgbh.tasks.beacon.beacon import contest_notice
        from game_packs.sgbh.tasks.city.troop_training import busy_button
        assert busy_button(reader,recorded(directory,"124940"),"步兵营") == (350,718)
        assert contest_notice(reader,recorded(directory,"125314")) == "未勾选"
        assert tooltip(reader.labels(recorded(directory,"125521")),(106,248)) == "武将装备高级随机宝箱"
        print("124940/125314/125521 在训状态、角逐确认和赠礼前物资")
    if list(directory.glob("frame-20261227-130221-*.png")):
        from game_packs.sgbh.tasks.daily.mail_rewards import tab_state
        mail = recorded(directory,"130221")
        assert tab_state(mail,0,reader)[::2] == ((395,663),True)
        assert tab_state(mail,1,reader) is None
        print("130221 信函有筛选按钮时识别最右侧领取，排除删除")
    if list(directory.glob("frame-20261227-130551-*.png")):
        from game_packs.sgbh.tasks.hero.hero_training import upgrade_block_reason
        disabled = recorded(directory,"130551")
        assert detail_level(reader,disabled,FIRST) == 64
        assert not upgrade_offer(reader,disabled) and "经验不足" in upgrade_block_reason(reader,disabled)
        print("130551 首位 64 级，经验余额红色，禁止升级")
    if list(directory.glob("frame-20261227-130723-*.png")):
        from game_packs.sgbh.tasks.hero.star_upgrade import dialog as star_dialog
        state = star_dialog(reader,recorded(directory,"130723"))
        assert state and (state.progress,state.shards,state.button) == (16,(101,45),(238,706))
        print("130723 预览白光不计入已填星格，识别专属碎片 101/45")
    hero = recorded(directory,"120252")
    assert detail(hero,GUIDED,guided=True) == (16,(383,522))
    assert detail_level(reader,hero,FIRST) == 59
    print("120252 手势遮挡时读取星格和等级")
    if list(directory.glob("frame-20261227-131056-*.png")):
        switch = recorded(directory,"131056")
        assert dialog(reader,switch) == ("switch",(92,542))
        print("131056 换车提示只选左侧红色取消")
    if (ROOT/"logs/check-418-balance1.png").is_file():
        from game_packs.sgbh.tasks.hero.star_upgrade import dialog as star_dialog
        from game_packs.sgbh.tasks.hero.hero_training import same_detail
        for i in range(3):
            after = GameFrame(pixels(ROOT/f"logs/check-418-confirmed-detail{i}.png"))
            assert same_detail(hero,after) and detail(after,GUIDED,guided=True)[0] == 17
        for i in range(2):
            after = GameFrame(pixels(ROOT/f"logs/check-418-balance{i}.png"))
            result = star_dialog(reader,after)
            assert result.progress == 17 and result.shards == (56,45)
        print("132130 同一武将三帧均为 17 格，两帧核对余额 56 片")
    gift = recorded(directory,"115703")
    assert gift_close(reader,gift)
    if current_rules().alliance_gift_limit:
        assert dialog(reader,gift) == ("送出礼物",(343,655))
    else:
        assert not dialog(reader,gift)
    print("115703 商队赠礼库存和数量保护")


def replay_afternoon(directory, reader):
    """Cross-check actual button events and screenshots from the second round."""
    from game_packs.sgbh.tasks.alliance.alliance_board import alliance_selected, dialog, wagons
    from game_packs.sgbh.tasks.beacon.beacon import board, board_stamina, completed
    from game_packs.sgbh.tasks.beacon.beacon_aid import aid_target
    from game_packs.sgbh.tasks.beacon.beacon_missions import world_action
    from game_packs.sgbh.tasks.city.resident import continuation
    trace = directory.parent / "verify-three-20261227-133415"
    def shot(stamp):
        path, = trace.glob(stamp+"-*.png")
        return pixels(path)
    clicks = {}
    for line in (trace/"clicks.tsv").read_text(encoding="utf8").splitlines():
        stamp, tag, x, y = line.split("\t")
        clicks[stamp] = (int(x),int(y))
    for stamp in ("133752","133800"):
        image = recorded(directory,stamp)
        assert continuation(reader,image) == ("结算",(390,830))
        recovery(reader,image,recorded(directory,"001025"),("居民事件结算",(390,830)))
    assert escape(reader,recorded(directory,"002225")) != ("居民事件结算",(390,830))
    print("13:37:52 和 13:38:00 居民事件结算及恢复，排除对话选项")
    help_buttons, results = [], []
    for path in sorted(trace.glob("*-tower.png")):
        im = pixels(path)
        stamp = path.stem.removesuffix("-tower")
        if target := aid_target(im):
            help_buttons.append(clicks.get(stamp)==target)
        if board(im) and (marks := completed(im)):
            assert clicks.get(stamp) in marks
            results.append(board_stamina(reader,im))
    assert help_buttons == [False,True]*9, help_buttons
    assert results == list(range(217,176,-5)), results
    print("9 组双帧协助按钮、每组仅点一次，绿勾及扣费后余额",results)
    card = recorded(directory,"134110")
    assert world_action(reader,card,"讨平山贼") == (237,302)
    assert not queue_map(card)
    blocked = np.array(card)
    blocked[304:324,236:273] = 0
    assert not world_action(reader,blocked,"讨平山贼")
    assert not world_action(reader,card//2,"讨平山贼")
    print("13:41:10 远距离山贼核实费用和按钮，遮挡或费用不明时拒绝")
    for stamp in ("134312-933188","134313-552775"):
        assert dialog(reader,shot(stamp)) == ("switch",(92,542))
    assert [pt for t,pt in clicks.items() if "134312" <= t < "134316"] == [(92,542)]
    for stamp in ("134315-429585","134316-047891"):
        image = shot(stamp)
        assert not dialog(reader,image) and alliance_selected(image) and wagons(image)
    assert queue_map(shot("134317-948495"))
    print("同盟商队双帧换车提示仅点红色取消，复核列表和地图")
    recovery(reader,recorded(directory,"115421"),recorded(directory,"001025"),("战败提示",(238,816)))
    print("11:54:21 旧战败现场两帧退出及模拟回地图")
    from game_packs.sgbh.tasks.city.troop_training import busy_button
    training = recorded(directory,"134718")
    assert busy_button(reader,training,"步兵营") == (350,718)
    assert busy_button(reader,training,"骑兵营") is None
    print("13:47:18 核实步兵在训和蓝色加速位置，排除骑兵与立刻完成")
    from types import SimpleNamespace
    import sqlite3
    from game_packs.sgbh.tasks.events import poll_campaign as campaign
    from game_packs.sgbh.policies.gameplay import current_rules
    for stamp in ("135153-608008","135154-158620"):
        assert campaign.formation(reader,shot(stamp)) == ("40-2",2680000,2869000,(335,808))
    steps = ("135229-119598","135229-687047","135231-130353","135231-666747",
             "135232-922210","135233-112676","135233-707148")
    frames = iter(map(shot,steps))
    taps, messages = [], []
    d = SimpleNamespace(reader=reader, frame=lambda delay:next(frames),
                        tap=lambda x,y,delay:taps.append((x,y)), report=messages.append)
    with closing(sqlite3.connect(":memory:")) as db:
        campaign.battle(d,db)
        assert campaign.retry_blocked(db,current_rules(),messages.append)
        assert any("结算后已核实返回地图" in line for line in messages)
    assert taps == [clicks[s] for s in steps if s in clicks] == [(122,643),(65,804)]
    assert queue_map(shot(steps[-1])) == "城内"
    print("40-2 配阵与实战失败页，核实返回、章节退出、城内和战败保护")
    from game_packs.sgbh.tasks.beacon.beacon_missions import detail as mission_detail, duel_start
    detail_image = pixels(trace.parent/"verify-three-20261227-135424/135447-273618-exit.png")
    assert mission_detail(reader,detail_image) == ("讨平山贼",22)
    follow = trace.parent/"verify-three-20261227-135622"
    for stamp in ("135654-601100","135655-607990"):
        formation = GameFrame(pixels(follow/(stamp+"-native.png")))
        d = SimpleNamespace(reader=reader,last=formation,arena_formation=lambda:False)
        assert duel_start(d) == (335,808)
        d.last = shot("135154-158620")
        assert duel_start(d) is None
    print("22 级山贼实图核实双帧绿色开战按钮，排除主线 40-2 配阵")
    success = trace.parent/"verify-three-20261227-140026"
    def native(stamp):
        return GameFrame(pixels(success/(stamp+"-native.png")))
    for stamp in ("140055-978057","140057-391438"):
        im = native(stamp)
        assert mission_detail(reader,im) == ("讨平山贼",22)
        assert board_stamina(reader,im) == 181
    for stamp in ("140101-152310","140102-283720"):
        assert world_action(reader,native(stamp),"讨平山贼") == (237,302)
    for stamp in ("140106-182548","140107-349895"):
        d.last = native(stamp)
        assert duel_start(d) == (335,808)
    for stamp in ("140117-654733","140118-599814"):
        im = native(stamp)
        assert board_stamina(reader,im) == 171 and completed(im) == [(205,213)]
    assert not completed(native("140123-041474"))
    assert queue_map(native("140128-252452")) == "城外"
    print("14:01 补验，原军情、地图目标、开始战斗、扣 10 点、绿勾消失及回图")


def replay_examples(reader,args):
    if args.task_image:
        # This attached image is clipped at the top/bottom. Restore only the
        # canvas margins for read-only strip recognition; never use it to tap.
        raw = pixels(args.task_image)[:,35:398]
        image = GameFrame(cv2.copyMakeBorder(raw,16,25,0,0,cv2.BORDER_CONSTANT,value=(0,0,0)))
        assert report_title(reader,image) == "主线任务"
        observations = []
        list(rows(reader,image,[],lambda text,y:observations.append((task_source("主线任务",y),text))))
        assert len(observations) == 5, observations
        assert observations[0] == ("主线任务","铁矿等级达到21级20/21"), observations
        assert all(source == "支线任务" for source,_ in observations[1:])
        assert parse_goal(observations[3][1]).kind == "升星"
        assert "传奇装备" in observations[4][1]
        print("附图一，主线1项、支线4项逐行读取通过",observations)
    if args.iron_image:
        image = GameFrame(pixels(args.iron_image)[6:645,47:409])
        assert running_speed_button(reader,image,"铁矿等级达到21级") == (238,795)
        print("附图二，黄色加速入口通过")
    if args.speed_image:
        image = GameFrame(pixels(args.speed_image)[:637,91:454])
        title = building_icon(image,"title")
        assert title and build_timer(reader,image,title) == 36832
        items = inventory(image)
        assert sum(i.minutes*i.count for i in items) == 5360
        item = next(i for i in items if selected(image,i))
        assert safe_use(image,item,reader,6,labels=reader.labels(image)) == ((238,722),6)
        print("附图三，工期、库存、选中数量及使用按钮通过")
    if args.hero_image:
        image = GameFrame(pixels(args.hero_image)[57:699,109:471])
        assert detail_level(reader,image,FIRST) == 63
        assert upgrade_offer(reader,image)[1:] == (591000,550000)
        print("附图四，武将等级和一级费用通过")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--afternoon", action="store_true", help="回放第二轮目标与故障现场")
    parser.add_argument("--noon", action="store_true", help="单独回放午间故障现场")
    parser.add_argument("--directory",type=Path,default=ROOT / "debug/recognition")
    for name in ("task","iron","speed","hero"):
        parser.add_argument(f"--{name}-image",type=Path)
    args = parser.parse_args()
    with closing(Reader()) as reader:
        if args.afternoon:
            replay_afternoon(args.directory,reader)
        elif args.noon:
            replay_noon(args.directory,reader)
        else:
            replay(args.directory,reader)
        replay_examples(reader,args)
    print("全部离线回放通过，未连接游戏或提交游戏操作。")


if __name__ == "__main__":
    main()
