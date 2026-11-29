# -*- coding: utf-8 -*-
"""真机验证：虚拟键盘面板在真实桌面上的层级、点选与关闭行为。

不像 test_virtual_keyboard.py 那样用 offscreen，这里用真实窗口 + 真实鼠标事件，
重点抓"面板被主窗口盖住 / 点不动 / 关不掉"这类只在真机上才暴露的问题。
"""

import ctypes
import os
import sys
import time

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app import config as cfgmod, theme  # noqa: E402
from app.settings_ui import KeyField, SettingsWindow  # noqa: E402

PASS, FAIL = 0, 0

USER32 = ctypes.windll.user32
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004


def native_click(x, y):
    """真实系统级点击：走窗口管理器，才能验证 Qt.Popup 的"点外面自动关闭"。"""
    USER32.SetCursorPos(int(x), int(y))
    time.sleep(0.06)
    USER32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    time.sleep(0.04)
    USER32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)


def cursor_pos():
    class POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    pt = POINT()
    USER32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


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


def find_key(board, text):
    """按显示文字找面板上的键按钮。"""
    from PySide6.QtWidgets import QPushButton

    for btn in board.findChildren(QPushButton):
        if btn.text() == text and btn.isVisible():
            return btn
    return None


def main():
    home = cursor_pos()
    app = QApplication(sys.argv)
    app.setStyleSheet(theme.app_stylesheet())

    win = SettingsWindow(cfgmod.default_config())
    win.show()
    pump(app, 400)

    print("== 面板层级与位置 ==")
    win.hotkey_field.open_board()
    pump(app, 500)
    board = win.hotkey_field._board
    check("面板是独立窗口", board.isWindow() and board.isVisible())
    rect = board.frameGeometry()
    screen = board.screen().availableGeometry()
    check("面板完整落在屏幕内",
          screen.contains(rect), (rect.getRect(), screen.getRect()))

    # 抓真实屏幕像素：面板中心必须是卡片白，说明没有被主窗口遮住
    shot = board.screen().grabWindow(0)
    dpr = shot.devicePixelRatio()
    cx = int((rect.x() + rect.width() / 2) * dpr)
    cy = int((rect.y() + rect.height() / 2) * dpr)
    pixel = shot.toImage().pixelColor(cx, cy)
    check("面板中心像素为浅色卡片（未被遮挡）",
          pixel.lightness() > 200, (pixel.name(), cx, cy))
    check("面板在屏幕截图范围内",
          shot.width() > cx > 0 and shot.height() > cy > 0,
          (shot.width(), shot.height(), cx, cy))

    img_path = os.path.join(os.path.dirname(__file__), "..", "assets", "ui_keyboard_screen.png")
    shot.save(img_path)
    print("  屏幕截图：%s" % os.path.abspath(img_path))

    print("== 真实鼠标点选（系统级注入）==")
    ctrl = find_key(board, "Ctrl")
    q_key = find_key(board, "Q")
    check("找到 Ctrl 键", ctrl is not None)
    check("找到 Q 键", q_key is not None)
    if ctrl is None or q_key is None:
        return 1

    native_click(ctrl.mapToGlobal(ctrl.rect().center()).x(),
                 ctrl.mapToGlobal(ctrl.rect().center()).y())
    pump(app, 250)
    check("点击 Ctrl 后点亮", ctrl.isChecked())
    check("预览显示 Ctrl + ?", board.preview.text() == "Ctrl + ?", board.preview.text())

    native_click(q_key.mapToGlobal(q_key.rect().center()).x(),
                 q_key.mapToGlobal(q_key.rect().center()).y())
    pump(app, 350)
    check("点击 Q 后面板关闭", not board.isVisible())
    check("呼出快捷键被改写为 Ctrl+Q",
          win.hotkey_field.label() == "Ctrl+Q", win.hotkey_field.label())
    check("热键 vk 已落到配置",
          win._wheel()["hotkey"]["vk"] == 0x51, win._wheel()["hotkey"])

    print("== 点击面板外关闭 ==")
    win.hotkey_field.open_board()
    pump(app, 400)
    board = win.hotkey_field._board
    check("面板重新打开", board.isVisible())
    # 点主窗口标题栏（面板之外、且属于本程序）
    native_click(win.x() + 240, win.y() + 24)
    pump(app, 450)
    check("点面板外即关闭", not board.isVisible())

    print("== Esc 关闭 ==")
    win.hotkey_field.open_board()
    pump(app, 300)
    board = win.hotkey_field._board
    QTest.keyClick(board, Qt.Key_Escape)
    pump(app, 300)
    check("Esc 关闭面板", not board.isVisible())

    print("== 表格中的面板 ==")
    seg = win._wheel()["segments"][0]
    seg["action"] = {"type": cfgmod.ACTION_KEYS, "value": ""}
    win.table.load(win._wheel())
    field = win.table.cellWidget(0, 3).findChild(KeyField)
    field.open_board()
    pump(app, 400)
    b = field._board
    check("表格面板可见", b.isVisible())
    r = b.frameGeometry()
    check("表格面板未超出屏幕", b.screen().availableGeometry().contains(r),
          (r.getRect(), b.screen().availableGeometry().getRect()))
    del_btn = find_key(b, "Del")
    if del_btn is not None:
        QTest.mouseClick(del_btn, Qt.LeftButton)
        pump(app, 300)
        # 面板上的显示名是 "Del"，落到配置里的是标准名 "Delete"
        check("点 Del 写入动作值 Delete",
              win._wheel()["segments"][0]["action"]["value"] == "Delete",
              win._wheel()["segments"][0]["action"]["value"])
    else:
        check("找到 Del 键", False)

    win.close()
    pump(app, 200)
    USER32.SetCursorPos(int(home[0]), int(home[1]))
    print("\n" + "=" * 40)
    print("通过 %d 项，失败 %d 项" % (PASS, FAIL))
    print("=" * 40)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
