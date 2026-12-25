"""Bounded foreground recovery for OKSS daily tasks, including login."""
import time

import win32api
import win32con
import win32gui

from ok.task.exceptions import FinishedException, ForegroundLost, TaskDisabledException


def can_activate(hwnd):
    # Do not undo a user minimize, drag, or try to interact with a locked desktop.
    return (win32gui.GetForegroundWindow() and win32gui.IsWindow(hwnd)
            and win32gui.IsWindowVisible(hwnd) and win32gui.IsWindowEnabled(hwnd)
            and not win32gui.IsIconic(hwnd)
            and not any(win32api.GetAsyncKeyState(k) & 0x8000 for k in
                        (win32con.VK_LBUTTON, win32con.VK_RBUTTON, win32con.VK_MBUTTON)))


def recover_foreground(task):
    """Called from the executor wait loop. Never call task.sleep or submit input here."""
    executor = task.executor
    options = executor.config.get("windows", {})
    if options.get("interaction") != "Pynput" or not options.get("bring_to_front_on_start"):
        executor._wait_for_activity(.1)
        return
    driver = executor.interaction
    window = getattr(driver, "hwnd_window", None)
    hwnd = window.hwnd if window and window.exists else None
    if not hwnd:
        raise ForegroundLost("日課執行中遊戲視窗已中斷，請重新連線後續跑")

    started = time.monotonic()
    deadline = started + 30
    retry = started + 1
    attempts = 0
    restored = False
    stable = False
    task.log_info(f"遊戲失去前台，等待恢復（視窗 {hwnd}）")
    while True:
        if executor.exit_event.is_set():
            raise FinishedException()
        if executor.current_task is not task or not task.enabled:
            raise TaskDisabledException()
        if executor.paused or task.paused:
            return
        if executor.interaction is not driver or not window.exists or window.hwnd != hwnd:
            raise ForegroundLost("恢復前台時遊戲視窗已變更，請確認畫面後續跑")
        now = time.monotonic()
        if now >= deadline:
            raise ForegroundLost("遊戲失去前台達 30 秒，已停止操作，請切回遊戲後續跑")
        if driver.should_capture():
            if stable:
                task.log_info(f"遊戲已回到前台，耗時 {now-started:.1f} 秒，重新擷取畫面")
                return
            stable = True
        else:
            stable = False
            if now >= retry and can_activate(hwnd):
                if attempts >= 3 and not restored and options.get("restore_on_focus_failure"):
                    restored = True
                    window.restore_for_startup(hwnd, options["exe"])
                else:
                    window.bring_to_front()
                    attempts += 1
                retry = now + (1 if attempts <= 3 and not restored else 8)
        executor._wait_for_activity(.2)
