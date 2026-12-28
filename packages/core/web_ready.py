"""Wait only before the first game action. Never replay a submitted operation."""
import time


def reload_map(browser, capture, ready, stop, log):
    """Navigation may commit after the browser timeout. Never replay a click."""
    if stop.is_set():
        raise InterruptedError
    try:
        browser.request("reloadMap")
    except RuntimeError as error:
        if "page.reload: Timeout" not in str(error):
            raise
        log("刷新超时，继续核对当前地图，不重复刷新")
    return wait_ready(browser, capture, ready, stop, log)


def wait_ready(browser, capture, ready, stop, log, *, retry_network=False, clock=time.monotonic):
    from browser_connection import CaptureTimeout, PageCrashed, PageLoading
    recovered = False
    deadline = clock() + 120
    next_log = 0
    while True:
        if stop.is_set():
            raise InterruptedError
        try:
            image = capture()
            if ready(image):
                return image
            reason = "等待地图或已知面板"
        except PageCrashed:
            if recovered or getattr(browser,"mode",None) != "background":
                raise
            if stop.is_set():
                raise InterruptedError
            recovered = True
            log("加载时标签页崩溃，改用高清重建页面并重新核对地图")
            browser.request("recover")
            deadline = clock() + 120
            continue
        except PageLoading as exc:
            if isinstance(exc, CaptureTimeout) and clock() >= deadline:
                raise
            reason = str(exc)
            # HTML overlays block canvas reads. Retry only a verified network
            # dialog, once per startup, never in a preview or after submission.
            if retry_network and "遮挡" in reason and clock() >= next_log:
                if stop.is_set():
                    raise InterruptedError
                if browser.request("retryNetwork"):
                    retry_network = False
                    log("已在游戏网络提示中点击重试，等待原页面就绪")
                    continue
        now = clock()
        if now >= deadline:
            break
        if now >= next_log:
            log(f"复用游戏网页 · {reason} · 本轮还剩 {int(deadline-now)} 秒")
            next_log = now + 10
        if stop.wait(min(2, deadline-now)):
            raise InterruptedError
    if getattr(browser, "headless", False) is True:
        raise PageLoading("无窗口网页两分钟内未识别游戏，请点击「打开登录窗口」检查登录状态和弹窗")
    raise PageLoading("两分钟内未识别游戏，已保留原网页，请在专用 Chrome 中检查登录状态和弹窗")
