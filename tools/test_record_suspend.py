# -*- coding: utf-8 -*-
"""回归：设置窗口打开 / 录制快捷键时，全局热键必须被挂起。"""

import os
import sys
import time

os.environ["QUICKDIAL_ALLOW_INJECTED"] = "1"
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from PySide6.QtWidgets import QApplication  # noqa: E402

from app import config as cfgmod, native  # noqa: E402
from app.controller import Controller  # noqa: E402
from app.settings_ui import RecordButton  # noqa: E402

ALT, W = 0x12, 0x57
PASS, FAIL = 0, 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  [PASS] %s" % name)
    else:
        FAIL += 1
        print("  [FAIL] %s  %s" % (name, detail))


def pump(app, ms):
    end = time.time() + ms / 1000.0
    while time.time() < end:
        app.processEvents()
        time.sleep(0.005)


def alt_w(app, hold=330):
    """注入 Alt+W，返回转盘是否被呼出。"""
    native._send_key(ALT, False)
    pump(app, 60)
    native._send_key(W, False)
    pump(app, hold)
    opened = app_window_active(app)
    native._send_key(W, True)
    pump(app, 60)
    native._send_key(ALT, True)
    pump(app, 550)
    return opened


def app_window_active(app):
    from app import actions  # 占位，避免循环引用

    return _ctrl.wheel.active


_ctrl = None


def main():
    global _ctrl
    app = QApplication(sys.argv)
    ctrl = Controller(app)
    _ctrl = ctrl
    cfg = cfgmod.default_config()
    cfg["wheels"][0]["hotkey"] = {"vk": W, "mods": ["alt"], "label": "Alt+W"}
    ctrl.cfg = cfg
    if not ctrl.start():
        print("钩子启动失败")
        return 1
    pump(app, 300)

    print("== 未打开设置窗口 ==")
    check("按 Alt+W 能呼出转盘", alt_w(app))

    print("== 打开设置窗口 ==")
    ctrl.show_settings()
    pump(app, 900)
    win = ctrl.settings
    check("设置窗口可见", win.isVisible())
    check("热键已挂起", ctrl._record_paused is True, ctrl._record_paused)
    check("窗口打开时按 Alt+W 不呼出", not alt_w(app))

    # 在设置窗口里改个热键输入框内容，模拟用户操作
    print("== 单元格录制按钮 ==")
    holder = win.table.cellWidget(0, 3)
    btn = holder.findChild(RecordButton) if holder else None
    check("找到分区录制按钮", btn is not None)
    if btn is not None:
        btn._set_recording(True)
        pump(app, 200)
        check("录制中仍挂起", ctrl._record_paused is True)
        check("录制中按 Alt+W 不呼出", not alt_w(app))
        btn._set_recording(False)
        pump(app, 200)
        check("结束录制但窗口仍开，依旧挂起", ctrl._record_paused is True, ctrl._record_paused)
        check("结束录制后仍不误触发", not alt_w(app))

    print("== 关闭设置窗口 ==")
    win.hide()
    pump(app, 600)
    check("窗口隐藏后解除挂起", ctrl._record_paused is False, ctrl._record_paused)
    check("关闭后可正常呼出", alt_w(app))

    print("== 再次打开/关闭 ==")
    ctrl.show_settings()
    pump(app, 700)
    check("再次打开又挂起", ctrl._record_paused is True)
    win.hide()
    pump(app, 600)
    check("再次关闭又恢复", ctrl._record_paused is False)

    ctrl.shutdown()
    ctrl.wheel.finish_close()
    print("\n" + "=" * 40)
    print("通过 %d 项，失败 %d 项" % (PASS, FAIL))
    print("=" * 40)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
