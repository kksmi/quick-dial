# -*- coding: utf-8 -*-
"""虚拟键盘面板回归测试：几何对齐、标签同构、点选交互、弹出位置。

用 offscreen 平台跑，不弹真窗口，可在 CI 上执行。
"""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from app import config as cfgmod, keys as keymod  # noqa: E402
from app import virtual_keyboard as vkmod  # noqa: E402
from app.settings_ui import KeyField, RecordButton, SettingsWindow  # noqa: E402

PASS, FAIL = 0, 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  [PASS] %s" % name)
    else:
        FAIL += 1
        print("  [FAIL] %s  %s" % (name, detail))


def main():
    app = QApplication(sys.argv)
    board = vkmod.VirtualKeyboard()

    # ---------------------------------------------- 1. 布局几何
    print("== 键盘布局几何 ==")
    rows = vkmod.main_rows()
    widths = []
    all_specs = []
    for row in rows:
        units = sum(s.get("spacer", s.get("units", 0)) for s in row)
        px = sum(vkmod.unit_width(s["units"]) if "units" in s
                 else vkmod.unit_width(s["spacer"]) for s in row)
        px += vkmod.GAP * (len(row) - 1)
        widths.append(px)
        check("每行单位宽合计为 15（%.2f）" % units, abs(units - 15.0) < 1e-6, units)
        all_specs += [s for s in row if "units" in s]
    check("所有行像素宽度一致：%s" % widths, len(set(widths)) == 1, widths)
    check("键总数合理（%d）" % len(all_specs), 60 <= len(all_specs) <= 90, len(all_specs))

    # ---------------------------------------------- 2. 标签同构
    print("== 标签与 VK 映射 ==")
    bad_name, bad_parse, dup = [], [], []
    seen = {}
    for s in all_specs:
        vk = s["vk"]
        name = keymod.vk_to_name(vk)
        if name.startswith("0x") and s["kind"] != "mod":
            bad_name.append(s["text"])
        if s["kind"] == "mod":
            continue
        if vk in seen and seen[vk] != s["text"]:
            dup.append((vk, seen[vk], s["text"]))
        seen[vk] = s["text"]
        label = keymod.make_label([], vk)
        mods, back = keymod.parse_label(label)
        if back != vk:
            bad_parse.append((s["text"], label, back))
    check("所有主键都有可读名", not bad_name, bad_name)
    check("标签可被 parse_label 原样解析回 VK", not bad_parse, bad_parse)
    check("同一 VK 无重名冲突", not dup, dup)
    check("字母键覆盖 A-Z", all(keymod.vk_to_name(0x41 + i) == chr(0x41 + i) for i in range(26)))

    # ---------------------------------------------- 3. 点选交互
    print("== 点选交互 ==")
    labels = []
    board.keyPicked.connect(labels.append)
    ctrl_btn = [b for b, m in board._mod_buttons if m == keymod.MOD_CTRL][0]
    alt_btn = [b for b, m in board._mod_buttons if m == keymod.MOD_ALT][0]

    board.show()
    ctrl_btn.click()
    check("点亮 Ctrl 后按钮为选中态", ctrl_btn.isChecked())
    check("预览显示 Ctrl + ?", board.preview.text() == "Ctrl + ?", board.preview.text())
    alt_btn.click()
    check("预览显示 Ctrl + Alt + ?", board.preview.text() == "Ctrl + Alt + ?",
          board.preview.text())
    ctrl_btn.click()
    check("再次点击 Ctrl 取消点亮", not ctrl_btn.isChecked())
    check("预览退回 Alt + ?", board.preview.text() == "Alt + ?", board.preview.text())
    ctrl_btn.click()  # Ctrl+Alt 组合

    board._pick(0x51)  # Q
    check("点 Q 得到 Ctrl+Alt+Q", labels[-1] == "Ctrl+Alt+Q", labels[-1])
    mods, vk = keymod.parse_label(labels[-1])
    check("标签解析回 mods/vk 正确",
          sorted(mods) == ["alt", "ctrl"] and vk == 0x51, (mods, vk))
    check("选完自动关闭面板", not board.isVisible())

    # 状态在关闭后被重置
    check("关闭后修饰键清零", board._mods == [], board._mods)
    check("修饰按钮取消选中", not any(b.isChecked() for b, _ in board._mod_buttons))

    # 单键（无修饰）
    board.show()
    board._pick(0x70)
    check("单键 F1 标签正确", labels[-1] == "F1", labels[-1])
    check("单键解析正确", keymod.parse_label("F1")[1] == 0x70)

    # 清除
    cleared = []
    board.cleared.connect(lambda: cleared.append(True))
    board.show()
    board._on_clear()
    check("清除按钮发出 cleared", cleared == [True], cleared)

    # ---------------------------------------------- 4. 弹出位置
    print("== 弹出位置 ==")
    holder = QWidget()
    holder.resize(300, 100)
    holder.move(100, 100)
    holder.show()
    board.show_near(holder)
    geo = holder.screen().availableGeometry()
    pos = board.pos()
    check("面板在屏幕内 x", pos.x() >= geo.left() + 5, (pos.x(), geo.left()))
    check("面板在屏幕内 y", pos.y() >= geo.top() + 5, (pos.y(), geo.top()))
    if board.width() < geo.width() and board.height() < geo.height():
        check("右侧不越界", pos.x() + board.width() <= geo.right() - 4,
              (pos.x() + board.width(), geo.right()))
        check("底部不越界", pos.y() + board.height() <= geo.bottom() - 4,
              (pos.y() + board.height(), geo.bottom()))
    board.hide()

    # ---------------------------------------------- 5. 与设置界面集成
    print("== 设置界面集成 ==")
    win = SettingsWindow(cfgmod.default_config())
    win.show()
    app.processEvents()

    got = []
    win.hotkey_field.captured.connect(got.append)
    win.hotkey_field.set_label("Alt+Q")
    check("呼出快捷键显示标签", win.hotkey_field.label() == "Alt+Q")
    check("呼出快捷键控件是 KeyField", isinstance(win.hotkey_field, KeyField))
    win.hotkey_field.open_board()
    app.processEvents()
    check("虚拟键盘已弹出", win.hotkey_field._board is not None
          and win.hotkey_field._board.isVisible())
    win.hotkey_field._board._pick(0x57)  # W
    app.processEvents()
    check("面板选键写回热键标签", win.hotkey_field.label() == "W", win.hotkey_field.label())
    check("热键 vk 已更新为 W", win._wheel()["hotkey"]["vk"] == 0x57,
          win._wheel()["hotkey"])
    check("captured 已转发", got and got[-1] == "W", got)

    # 分区表格里的按键录制单元格也有虚拟键盘入口
    seg0 = win._wheel()["segments"][0]
    seg0["action"] = {"type": cfgmod.ACTION_KEYS, "value": ""}
    win.table.load(win._wheel())
    holder0 = win.table.cellWidget(0, 3)
    field0 = holder0.findChild(KeyField) if holder0 else None
    check("分区单元格存在 KeyField", field0 is not None)
    if field0 is not None:
        field0.open_board()
        app.processEvents()
        field0._board._toggle_mod(keymod.MOD_CTRL)
        field0._board._pick(0x43)  # Ctrl+C
        app.processEvents()
        check("分区动作值写入 Ctrl+C",
              win._wheel()["segments"][0]["action"]["value"] == "Ctrl+C",
              win._wheel()["segments"][0]["action"]["value"])
        check("分区按钮显示 Ctrl+C", field0.label() == "Ctrl+C", field0.label())

    # 录制中打开面板：必须先释放键盘抓取
    field0.record._set_recording(True)
    field0.open_board()
    app.processEvents()
    check("打开面板时录制状态已取消", not field0.record._recording)
    field0._board.hide()

    # 主窗口隐藏时面板一并关闭
    field0.open_board()
    app.processEvents()
    win.hide()
    app.processEvents()
    check("主窗口隐藏后面板关闭", not field0._board.isVisible())

    # 录制按钮仍然可以直接录制（两条路径共存）
    check("录制按钮仍是 RecordButton", isinstance(field0.findChild(RecordButton), RecordButton))

    win.deleteLater()
    app.processEvents()

    print("\n" + "=" * 40)
    print("通过 %d 项，失败 %d 项" % (PASS, FAIL))
    print("=" * 40)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
