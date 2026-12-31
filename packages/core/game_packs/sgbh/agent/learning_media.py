"""Queue-specific image verification and v1 episode serialization. No database access."""
import re


def valid_scene_name(label):
    from .observation import SENSITIVE
    return (isinstance(label, str) and re.fullmatch("自定义:[一-龥A-Za-z]{2,16}", label) is not None
            and not SENSITIVE.search(label))


CONTROLS = {"city": "drawer.expand", "world": "drawer.expand",
             "drawer": "drawer.collapse", "notice": "notice.x"}


def region_type():
    from .screen_adapter import Region
    return Region


def checked_png(state, label, predicted, version, confirmed, score):
    from .observation import Observation, FIXED_MASKS
    import cv2
    import numpy as np
    named = valid_scene_name(label)
    if (confirmed is not True or not isinstance(state, Observation)
            or not ((state.reason == "known" and state.scene in CONTROLS)
                    or (state.reason == "discovery" and state.scene == "unknown"
                        and state.hint is None and predicted is None and score is None))
            or (label not in (*CONTROLS, "unknown") and not named)
            or (predicted not in (*CONTROLS, None) and not valid_scene_name(predicted))
            or (predicted is None) != (version is None)
            or score is not None and (type(score) not in (float, int) or not 0 <= score <= 1)
            or version is not None and not re.fullmatch("[a-f0-9]{8}", version)
            or not state.png or len(state.png) > 1500000):
        raise ValueError("未确认脱敏或标注无效。")
    im = cv2.imdecode(np.frombuffer(state.png, np.uint8), 1)
    if (im is None or im.shape != (846, 476, 3)
            or any(im[y:b, x:r].any() for x,y,r,b in (*FIXED_MASKS, *state.redactions))):
        raise ValueError("请保留账户、聊天和隐私文字遮罩。")
    png = cv2.imencode(".png", im)[1].tobytes()
    return png


def validate_review(scene, control, status, box):
    if (type(scene) is not str or type(control) is not str or CONTROLS.get(scene) != control
            or type(status) is not str or status not in ("approved", "rejected")
            or type(box) is not tuple or len(box) != 4 or any(type(i) is not int for i in box)):
        raise ValueError("请核对场景、控件和审核结果。")
    x, y, w, h = box
    if not (0 <= x < x+w <= 476 and 0 <= y < y+h <= 846):
        raise ValueError("标注框必须位于图片内。")


def encode_episode(episode, save):
    from .demonstration import validate
    validate(episode)
    steps = []
    for step in episode.steps:
        before = save(episode.variant, step.before)
        after = save(episode.variant, step.after)
        steps.append((before, after, step.skill, step.point))
    return episode.map_kind, episode.notice, episode.count, episode.variant, steps


def decode_episode(data, load):
    from .demonstration import Episode, Shot, Transition
    kind, notice, count, variant, steps = data

    def original(key):
        image, item = load(key)
        return Shot(image, item.scene, item.control, item.box,
                    tuple(count) if item.scene == "drawer" else None)

    trace = tuple(Transition(original(a), original(b), skill, tuple(point) if point else None)
                  for a, b, skill, point in steps)
    return Episode(kind, notice, tuple(count), variant, trace)
