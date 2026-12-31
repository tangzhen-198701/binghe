"""Stop and recovery signals shared by SGBH tasks."""


class Pause(RuntimeError):
    pass


class ManualDecision(Pause):
    """Keep the current dialog open for the player, even between tasks."""


class NewDay(Pause):
    pass


class GatherUnavailable(Pause):
    """A resource or a safe march could not be confirmed."""


class GatherBlocked(GatherUnavailable):
    """No verified slot or search entry for any resource this round."""


class ArenaUnavailable(Pause):
    """No safe free match was found. No battle has been submitted."""


def check(condition, message, error=Pause):
    if not condition:
        raise error(message)
