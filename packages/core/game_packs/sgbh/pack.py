"""Only the existing local queue inspection is registered."""
from game_packs import SGBH
from gui_agent.registry import TeachingPolicy
from game_packs.sgbh.agent.environment import Replay, Simulator
from .agent import learning_media as queue_media
from .queue import QueueInspection


class ThreeKingdoms:
    manifest = SGBH
    learning_media = queue_media
    teaching = TeachingPolicy(("city", "world", "drawer", "notice"), "drawer", (476, 846),
                              (("notice", "verify_notice", "核对公告正文和唯一关闭控件，敏感弹窗交人工。"),
                               ("drawer", "verify_map", "读取占用和总数后，核实返回原地图。")), "slg",
                              (("used", "已占队列"), ("total", "队列总数")))

    @staticmethod
    def scene_benchmark(used):
        from .agent.validation import Example, examples
        from .agent.demonstration import automate
        holdout, seen = [], set()
        # Keep the worker below its 64-image cap. Never reuse a fitted theme.
        for theme in sorted(set(range(16)) - used)[:8]:
            for kind in ("city","world"):
                for step in automate(kind, True, (theme%4,3), theme).steps:
                    shot = step.before
                    key = (theme, shot.scene)
                    if key not in seen:
                        seen.add(key)
                        holdout.append(Example("unseen", str(theme), shot.scene, shot.png, (0,0,476,846)))
        return list(examples()), holdout

    @staticmethod
    def step_evidence(episode, index):
        from game_packs.sgbh.agent.demonstration import validate
        validate(episode)
        if type(index) is not int or not 0 <= index < len(episode.steps):
            raise ValueError("请选择有效的演示步骤。")
        step = episode.steps[index]
        if step.point is None or step.before.png == step.after.png:
            raise ValueError("只读或缺少独立前后帧的步骤不能标为成功动作。")
        return step.before.scene, step.skill

    def environment(self, replay=None):
        return Replay.from_file(replay) if replay is not None else Simulator(overlay="notice")

    def create_task(self, goal: str):
        if goal not in self.manifest.goals:
            raise ValueError("unsupported_goal")
        return QueueInspection()

    @staticmethod
    def observe_image(pixels, reader):
        # Deliberately accepts no Daily, capture callback, device or dispatcher.
        from game_packs.sgbh.agent.observation import observe
        return observe(pixels, reader)
