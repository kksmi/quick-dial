# -*- coding: utf-8 -*-
"""抓虚拟键盘面板截图，人工检查键位布局与配色（不参与打包）。"""

import os
import sys

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app import config as cfgmod, theme  # noqa: E402
from app import virtual_keyboard as vkmod  # noqa: E402
from app.settings_ui import SettingsWindow  # noqa: E402

app = QApplication(sys.argv)
app.setStyleSheet(theme.app_stylesheet())

out_dir = os.path.join(os.path.dirname(__file__), "..", "assets")

# 1) 面板单独截图（点亮 Ctrl + Alt 的状态）
board = vkmod.VirtualKeyboard()
board.show()
app.processEvents()
board._toggle_mod("ctrl")
board._toggle_mod("alt")
for _ in range(3):
    app.processEvents()
img = board.grab().toImage()
canvas = QImage(img.width(), img.height(), QImage.Format_ARGB32)
canvas.fill(QColor("#E8ECF5"))
p = QPainter(canvas)
p.drawImage(0, 0, img)
p.end()
path = os.path.join(out_dir, "ui_keyboard.png")
canvas.save(path)
print("saved", os.path.abspath(path), canvas.width(), canvas.height())

# 2) 整窗截图（面板挂在呼出快捷键旁边）
win = SettingsWindow(cfgmod.default_config())
win.show()
app.processEvents()
win.hotkey_field.open_board()
for _ in range(4):
    app.processEvents()
shot = win.grab().toImage()
full = QImage(shot.width(), shot.height(), QImage.Format_ARGB32)
full.fill(QColor("#E8ECF5"))
p = QPainter(full)
p.drawImage(0, 0, shot)
p.end()
path2 = os.path.join(out_dir, "ui_keyboard_window.png")
full.save(path2)
print("saved", os.path.abspath(path2), full.width(), full.height())
