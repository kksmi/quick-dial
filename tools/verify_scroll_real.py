# -*- coding: utf-8 -*-
"""真机回归：滚轮切换轮盘 + 悬停锁定后重按热键重新呼出。

与 tools/test_scroll_switch.py 的分工：
- 那个用离屏平台直接调用控制器方法，验逻辑；
- 这个安装真实的键盘/鼠标低层钩子，注入按键与滚轮，验整条链路。

运行时会短暂接管键盘鼠标，并把光标移到转盘上做一次真实点击。
动作执行被替换成空实现，不会真的往当前窗口发按键。
"""

import ctypes
import os
import sys
import tempfile
import time
from ctypes import wintypes

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

os.environ["QUICKDIAL_ALLOW_INJECTED"] = "1"
os.environ["APPDATA"] = tempfile.mkdtemp(prefix="qd_scroll_real_")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from PySide6.QtWidgets import QApplication  # noqa: E402

from app import actions, config as cfgmod, native  # noqa: E402
from app.controller import Controller  # noqa: E402

user32 = ctypes.windll.user32
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004

ALT, W, Q, E = 0x12, 0x57, 0x51, 0x45
PASS, FAIL = 0, 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  [PASS] %s" % name)
    else:
        FAIL += 1
        print("  [FAIL] %s  %s" % (name, detail))


def section(title):
    print("\n== %s ==" % title)


def pump(app, ms):
    end = time.time() + ms / 1000.0
    while time.time() < end:
        app.processEvents()
        time.sleep(0.005)


def scroll(delta):
    user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, int(delta), 0)


def click_at(x, y):
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.08)
    user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    time.sleep(0.04)
    user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)


def press_hotkey(app, mod, key, hold=180):
    native._send_key(mod, False)
    pump(app, 60)
    native._send_key(key, False)
    pump(app, hold)


def release_hotkey(app, mod, key):
    native._send_key(key, True)
    pump(app, 60)
    native._send_key(mod, True)
    pump(app, 420)


def make(name, vk, label, **kw):
    raw = {
        "name": name,
        "hotkey": {"vk": vk, "mods": ["alt"], "label": label},
        "select_mode": cfgmod.SELECT_MOUSE,
        "scroll_switch": True,
        "scroll_sens": 10,
        "diameter": 320,
        "segments": [
            {"name": "甲", "action": {"type": "launch", "value": ""}},
            {"name": "乙", "action": {"type": "launch", "value": ""}},
            {"name": "丙", "action": {"type": "launch", "value": ""}},
            {"name": "丁", "action": {"type": "launch", "value": ""}},
        ],
    }
    raw.update(kw)
    return cfgmod.normalize_wheel(raw)


def main():
    app = QApplication(sys.argv)
    ctrl = Controller(app)
    ctrl.apply_config(
        cfgmod.normalize_config({"wheels": [make("主", W, "Alt+W"), make("副", Q, "Alt+Q")]}),
        save=False,
    )
    # 点击分区时不真的执行动作，避免往当前窗口注入按键
    orig_execute = actions.execute
    actions.execute = lambda action: (True, "")
    if not ctrl.start():
        print("说明：无法安装全局钩子（可能不是交互式桌面会话）")
        return 0

    try:
        section("呼出与滚轮切换")
        native._send_key(ALT, False)
        native._send_key(W, False)
        pump(app, 300)
        check("Alt+W 呼出主轮盘", ctrl.wheel.active and ctrl._active_wheel == 0,
              (ctrl.wheel.active, ctrl._active_wheel))
        check("提示含轮盘序号", "滚轮切换 1/2" in ctrl.wheel._hint, ctrl.wheel._hint)

        scroll(-120)
        pump(app, 260)
        check("向下滚一格切到副轮盘", ctrl._active_wheel == 1, ctrl._active_wheel)
        check("提示序号同步", "滚轮切换 2/2" in ctrl.wheel._hint, ctrl.wheel._hint)

        scroll(-120)
        pump(app, 260)
        check("继续向下滚循环回主轮盘", ctrl._active_wheel == 0, ctrl._active_wheel)

        time.sleep(0.15)
        scroll(120)
        pump(app, 260)
        check("向上滚切到上一个（末位）", ctrl._active_wheel == 1, ctrl._active_wheel)

        release_hotkey(app, ALT, W)
        check("松开热键后转盘关闭", not ctrl.wheel.active)
        pump(app, 200)

        section("悬停锁定后重按热键")
        press_hotkey(app, ALT, Q)
        check("Alt+Q 呼出副轮盘", ctrl.wheel.active and ctrl._active_wheel == 1,
              (ctrl.wheel.active, ctrl._active_wheel))

        cx, cy = ctrl.wheel.center_global()
        r = ctrl.wheel.radius()
        click_at(cx, cy - r * 0.6)  # 点上方扇区
        pump(app, 260)
        check("点击分区后进入悬停锁定", ctrl.wheel.active and ctrl.wheel.click_locked,
              (ctrl.wheel.active, ctrl.wheel.click_locked))
        check("锁定提示已更新", "已锁定" in ctrl.wheel._hint, ctrl.wheel._hint)

        release_hotkey(app, ALT, Q)
        check("松开热键仍保持悬浮", ctrl.wheel.active and ctrl.wheel.click_locked)
        old_x, old_y = ctrl.wheel.center_global()

        # 光标移到别处再按同一个热键：应当解除悬浮并按新位置重新展开
        user32.SetCursorPos(int(old_x + 320), int(old_y + 180))
        pump(app, 120)
        press_hotkey(app, ALT, Q)
        check("重按热键后仍在显示", ctrl.wheel.active)
        check("悬浮锁定被取消", not ctrl.wheel.click_locked, ctrl.wheel.click_locked)
        new_x, new_y = ctrl.wheel.center_global()
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        check("按新光标位置重新展开",
              abs(new_x - pt.x) < 3 and abs(new_y - pt.y) < 3,
              (new_x, new_y, pt.x, pt.y))
        check("位置确实变了", abs(new_x - old_x) > 40 or abs(new_y - old_y) > 40,
              (old_x, old_y, new_x, new_y))

        release_hotkey(app, ALT, Q)
        check("松开后关闭", not ctrl.wheel.active)

        section("Esc 与直接呼出其它轮盘")
        press_hotkey(app, ALT, W)
        check("Alt+W 再次呼出", ctrl.wheel.active and ctrl._active_wheel == 0)
        native._send_key(0x1B, False)
        pump(app, 120)
        native._send_key(0x1B, True)
        pump(app, 400)
        check("Esc 关闭转盘", not ctrl.wheel.active)
        native._send_key(W, True)
        native._send_key(ALT, True)
        pump(app, 300)
    finally:
        actions.execute = orig_execute
        ctrl.shutdown()
        ctrl.wheel.finish_close()

    print("\n" + "=" * 44)
    print("通过 %d 项，失败 %d 项" % (PASS, FAIL))
    print("=" * 44)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
