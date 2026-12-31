"""Advisory retrieval only. Shared cards contain codes, never coordinates or private text."""
from dataclasses import dataclass

from .teaching import TeachingManager


def choices(policy, scene, level):
    if level == "game":
        return {code: text for target, code, text in policy.advice if target == scene}
    if level == "slg" and policy.family == "slg" and scene == policy.quantity_scene:
        from game_families.slg import COUNT_ADVICE
        return dict(COUNT_ADVICE)
    return {}


def validate_tip(policy, scene, level, value):
    if level == "private" and value.strip() and value.isprintable() and len(value) <= 200:
        return
    if value not in choices(policy, scene, level):
        raise ValueError("共享只能选用适用的固定提示，私人备注限 200 字。")


@dataclass(frozen=True, slots=True)
class Match:
    level: str
    code: str
    text: str
    reason: str


class ExperienceManager:
    def __init__(self, manager: TeachingManager):
        manager._require()
        self.manager = manager
        self.context = manager.context

    def _check(self):
        if self.context is not self.manager.context:
            raise ValueError("原授权已结束。")

    def record(self, scene, level, value):
        self._check()
        return self.manager._create(scene, "tip", level, value)

    def entries(self):
        self._check()
        return self.manager.entries(tips=True)

    def _tip(self, item):
        self._check()
        if item.kind != "tip":
            raise ValueError("请选择经验记录。")
        return self.manager

    def approve(self, item, *, share=False):
        return self._tip(item).approve(item, share=share)

    def correct(self, item, value):
        return self._tip(item).correct(item, value)

    def disable(self, item):
        return self._tip(item).disable(item)

    def revoke(self, item):
        return self._tip(item).withdraw(item)

    def history(self, item):
        return self._tip(item).history(item)

    def retrieve(self, scene: str) -> tuple[Match, ...]:
        """One fresh read transaction. Prefer local guidance, then game, then family."""
        self._check()
        manager, ctx = self.manager, self.context
        if scene not in manager.policy.scenes:
            raise ValueError("当前包不支持这个场景。")
        if manager.registry.manifest(ctx.scope.game_id) != manager.spec:
            return ()
        results = []
        with manager.transaction() as db:
            from .teaching import _LATEST
            rows = db.execute(_LATEST + """ AND status='approved' AND level='private'
                AND scene=? AND pack=? AND rules=? AND kind IN ('tip','skill') ORDER BY l.rowid DESC""",
                (manager.grant, ctx.goal, scene, ctx.pack_version, ctx.rules_version))
            for row in rows:
                if row["kind"] == "tip":
                    results.append(Match("private", "note", row["value"], "同档案、任务、场景与规则版本一致"))
                elif row["value"] in manager.spec.skills and row["evidence"]:
                    results.append(Match("private", "demonstration", "已核验演示步骤 · " + row["value"],
                                         "同档案的独立前后帧和人工审核，仅供参考"))
            for level, topic in (("game", scene), ("slg", "quantity")):
                templates = choices(manager.policy, scene, level)
                if not templates:
                    continue
                cards = db.execute("""SELECT DISTINCT game,goal,pack,rules,code FROM advice.cards
                                      WHERE level=? AND topic=? AND (?='slg' OR (game=? AND goal=?))
                                      ORDER BY code""", (level, topic, level, ctx.scope.game_id, ctx.goal))
                seen = set()
                for card in cards:
                    try:
                        source = manager.registry.manifest(card["game"])
                    except ValueError:
                        continue
                    code = card["code"]
                    if (source.version != card["pack"] or source.rules_version != card["rules"]
                            or card["goal"] not in source.goals or code not in templates or code in seen):
                        continue
                    reason = "同游戏、任务和场景的已审核提示" if level == "game" else "共享的 SLG 数量核对规则"
                    results.append(Match(level, code, templates[code], reason))
                    seen.add(code)
        return tuple(results)
