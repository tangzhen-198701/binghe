"""Desktop menu order is stable for existing saved targets and login shortcuts."""
from enum import IntEnum
from typing import NamedTuple


class Target(IntEnum):
    DESKTOP = 0
    USB = 1
    LOGIN = 2
    VISIBLE = 3
    HEADLESS = 4
    YINGYONGBAO = 5

    @property
    def runs_tasks(self):
        return self in (Target.VISIBLE, Target.HEADLESS)

    @property
    def preview_only(self):
        return self in (Target.USB, Target.YINGYONGBAO)

    @property
    def uses_web_worker(self):
        return self.runs_tasks or self == Target.LOGIN

    @property
    def saved_key(self):
        # Pending manual logins are never resumed automatically.
        return "background" if self in (Target.LOGIN, Target.VISIBLE) else self.name.lower()

    @classmethod
    def from_saved(cls, key):
        return next((mode for mode in cls if mode != cls.LOGIN and mode.saved_key == key), cls.VISIBLE)

    def can_reuse(self, previous):
        # Switching window visibility requires releasing the profile first.
        if self == Target.HEADLESS:
            return previous == Target.HEADLESS
        return self in (Target.VISIBLE, Target.LOGIN) and previous in (Target.VISIBLE, Target.LOGIN)


def available_targets(platform):
    if platform == "darwin":
        return (Target.USB, Target.LOGIN, Target.VISIBLE, Target.HEADLESS)
    return tuple(Target)


LABELS = {
    Target.DESKTOP: "PC 前台",
    Target.USB: "安卓 USB（只读）",
    Target.LOGIN: "独立登录",
    Target.VISIBLE: "可视网页",
    Target.HEADLESS: "无窗口网页",
    Target.YINGYONGBAO: "应用宝（只读）",
}

HINTS = {
    Target.DESKTOP: "旧版电脑窗口连接，仅用于采集，不能执行日常任务。",
    Target.USB: "仅连接一台已授权的安卓真机。游戏保持前台，确认后取一张屏幕截图，不会点击。",
    Target.LOGIN: "在专用 Chrome 中登录支付宝游戏，进入主城后点「登录完成」。",
    Target.VISIBLE: "在「多账号轮转」登录并选择账号，每个运行中的账号打开独立 Chrome 窗口。",
    Target.HEADLESS: "在「多账号轮转」逐个登录并关闭窗口，执行时复用各账号登录状态。",
    Target.YINGYONGBAO: "请先在 Windows 应用宝中打开微信小游戏。仅预览独立游戏窗口，不会点击或执行任务。",
}

USB_CHANNELS = {"支付宝小游戏": "alipay", "微信小游戏": "wechat", "独立 App": "app"}


class Route(NamedTuple):
    mode: Target
    hint: str
    usb_channel: str | None = None


def login_routes(platform):
    """Suggest an entry only. A login method does not identify a character."""
    wechat = "请使用同一微信号，核对区服和角色。"
    app = Route(Target.USB, "请在安卓真机的独立 App 中沿用原登录方式和账号。", "独立 App")
    windows = Route(Target.YINGYONGBAO, wechat)
    return {
        "支付宝网页或手机支付宝": Route(Target.VISIBLE, "请使用同一支付宝账号，也可手动选择无窗口网页。"),
        "微信小游戏": windows if platform == "win32" else Route(Target.USB, wechat, "微信小游戏"),
        "独立 App · 微信登录": windows if platform == "win32" else Route(Target.USB, wechat, "独立 App"),
        "独立 App · 手机号登录": Route(Target.USB, "请沿用同一手机号登录，不能换成微信登录。", "独立 App"),
        "独立 App · 其他登录方式": app,
    }
