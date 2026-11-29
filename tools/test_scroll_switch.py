# -*- coding: utf-8 -*-
"""回归：滚轮切换轮盘 + 悬停锁定后重按热键重新呼出。

覆盖四层：
1) 灵敏度阈值与滚轮累积器的纯逻辑；
2) 配置字段的默认值与容错；
3) 转盘窗口在换轮盘时的锁定/淡入保持；
4) 控制器：滚轮事件的三种走向 + 重按热键重开。
"""

import os
import sys
import tempfile

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QUICKDIAL_SKIP_HOOKS"] = "1"
os.environ["APPDATA"] = tempfile.mkdtemp(prefix="qd_scroll_")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from PySide6.QtGui import QCursor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app import config as cfgmod, native, scroll  # noqa: E402
from app.controller import Controller  # noqa: E402
from app.radial import RadialWheel  # noqa: E402
from app.settings_ui import SettingsWindow  # noqa: E402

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


def make(name, vk, label, mods, **kw):
    raw = {
        "name": name,
        "hotkey": {"vk": vk, "mods": mods, "label": label},
        "select_mode": cfgmod.SELECT_MOUSE,
    }
    raw.update(kw)
    return cfgmod.normalize_wheel(raw)


# ---------------------------------------------------------------- 纯逻辑
def test_threshold():
    section("灵敏度阈值")
    check("灵敏度 10 -> 一格(120)", scroll.switch_threshold(10) == 120, scroll.switch_threshold(10))
    check("灵敏度 8 -> 一格(120)", scroll.switch_threshold(8) == 120, scroll.switch_threshold(8))
    check("灵敏度 6 -> 两格(240)", scroll.switch_threshold(6) == 240, scroll.switch_threshold(6))
    check("灵敏度 3 -> 三格(360)", scroll.switch_threshold(3) == 360, scroll.switch_threshold(3))
    check("灵敏度 1 -> 四格(480)", scroll.switch_threshold(1) == 480, scroll.switch_threshold(1))
    check("超范围被夹紧", scroll.switch_threshold(99) == 120)
    check("非法值回落默认(8)", scroll.switch_threshold("x") == 120, scroll.switch_threshold("x"))
    values = [scroll.switch_threshold(s) for s in range(1, 11)]
    check("阈值随灵敏度单调不增", values == sorted(values, reverse=True), values)
    check("所有阈值都是整数格", all(v % scroll.STEP_DELTA == 0 for v in values), values)


def test_accumulator():
    section("滚轮累积器")
    sw = scroll.ScrollSwitch(threshold=180, cooldown=0.0)
    check("不足一格阈值时不切", sw.feed(120) == 0)
    check("攒够 180 切一格", sw.feed(60) == 1)
    check("切换后余量清零", sw.feed(120) == 0)

    sw = scroll.ScrollSwitch(threshold=180, cooldown=0.0)
    sw.feed(120)
    check("反向滚动清空余量", sw.feed(-120) == 0, "反向不应沿用正向余量")
    check("反向继续累积到阈值", sw.feed(-120) == -1)

    sw = scroll.ScrollSwitch(threshold=180, cooldown=0.0)
    check("一次大增量只切一格", sw.feed(480) == 1)
    check("大增量不残留余量", sw.feed(60) == 0)

    sw = scroll.ScrollSwitch(threshold=120, cooldown=0.11)
    check("首次触发不受冷却影响", sw.feed(120, now=1.0) == 1)
    check("冷却期内不连切", sw.feed(120, now=1.05) == 0)
    check("冷却结束后恢复", sw.feed(120, now=1.2) == 1)

    # 连续快速滚动时，冷却期内不能把余量一起丢掉：否则用户一路滚下去，
    # 每个 110ms 都要重新攒满阈值，手感像「滚两下才动一格」。
    sw = scroll.ScrollSwitch(threshold=120, cooldown=0.11)
    check("首格触发", sw.feed(120, now=2.0) == 1)
    check("冷却期内保留余量不出步", sw.feed(120, now=2.03) == 0)
    check("冷却一过小增量即接上", sw.feed(15, now=2.2) == 1,
          "冷却后应立刻接上一格，而不是重新攒满")

    sw = scroll.ScrollSwitch(threshold=180, cooldown=0.0)
    sw.feed(120)
    sw.set_threshold(120)
    check("改灵敏度清空余量", sw.feed(60) == 0, "换了阈值后旧余量不该继续用")
    check("新阈值立刻生效", sw.feed(60) == 1)

    sw = scroll.ScrollSwitch(threshold=120, cooldown=0.0)
    sw.feed(120)
    sw.reset()
    check("reset 清空累积", sw.feed(60) == 0)


# ---------------------------------------------------------------- 配置
def test_config():
    section("配置字段")
    wheel = cfgmod.make_wheel()
    check("默认不开启滚轮切换", wheel["scroll_switch"] is False)
    check("默认切换灵敏度 8", wheel["scroll_sens"] == 8, wheel["scroll_sens"])

    norm = cfgmod.normalize_wheel({"scroll_switch": "yes", "scroll_sens": "99"})
    check("开启标记被规范为 True", norm["scroll_switch"] is True)
    check("灵敏度上限夹到 10", norm["scroll_sens"] == 10)

    norm = cfgmod.normalize_wheel({"scroll_sens": -5})
    check("灵敏度下限夹到 1", norm["scroll_sens"] == 1, norm["scroll_sens"])

    old = cfgmod.normalize_wheel({"name": "旧配置"})
    check("旧配置缺字段时补默认", old["scroll_switch"] is False and old["scroll_sens"] == 8)

    cfg = cfgmod.normalize_config({"wheels": [{"scroll_switch": True}, {"name": "b"}]})
    check("多轮盘各自独立", cfg["wheels"][0]["scroll_switch"] and not cfg["wheels"][1]["scroll_switch"])


# ---------------------------------------------------------------- 转盘窗口
def test_window(app):
    section("换轮盘时保持锁定与淡入")
    w = RadialWheel()
    a = cfgmod.make_wheel(name="A")
    b = cfgmod.make_wheel(name="B")
    w.open_wheel(a, anchor_x=400, anchor_y=400)
    w._fade = 1.0
    w.lock_open()
    check("已锁定", w.click_locked)

    w.open_wheel(b, anchor_x=400, anchor_y=400, keep_lock=True)
    check("换轮盘后锁定保持", w.click_locked)
    check("换轮盘不重新淡入", w._fade == 1.0, w._fade)
    check("换轮盘后提示仍为已锁定", "已锁定" in w._hint, w._hint)
    check("轮盘数据已切换", w.wheel_config()["name"] == "B")

    w.open_wheel(a, anchor_x=400, anchor_y=400)
    check("不 keep_lock 时解除锁定", not w.click_locked)

    w._fade = 1.0
    w.open_wheel(b, anchor_x=400, anchor_y=400)
    check("全新呼出仍会淡入", w._fade == 1.0, "已经是可见状态，保留 fade 才不闪")
    w.finish_close()
    w.deleteLater()


# ---------------------------------------------------------------- 控制器
def test_controller(app):
    section("控制器：滚轮切换轮盘")
    ctrl = Controller(app)
    ctrl._scroll = scroll.ScrollSwitch(cooldown=0.0)

    main = make("主", 0x57, "Alt+W", ["alt"], scroll_switch=True, scroll_sens=10)
    side = make("副", 0x51, "Alt+Q", ["alt"], scroll_switch=True, scroll_sens=10)
    third = make("三", 0x45, "Alt+E", ["alt"], scroll_switch=False, scroll_sens=10)
    ctrl.cfg["wheels"] = [main, side, third]

    ctrl._open_wheel(0, anchor=(500, 500))
    ctrl._cursor_timer.stop()
    check("打开主轮盘", ctrl._active_wheel == 0 and ctrl.wheel.active)
    check("提示里带轮盘序号", "滚轮切换 1/3" in ctrl.wheel._hint, ctrl.wheel._hint)

    eaten = ctrl._on_wheel_raw(120)
    check("滚轮事件被吞掉", eaten is True)
    check("向下滚切到副轮盘", ctrl._active_wheel == 1, ctrl._active_wheel)
    check("切换后数据同步", ctrl.wheel.wheel_config()["name"] == "副")
    ctrl._cursor_timer.stop()

    cx, cy = ctrl.wheel.center_global()
    check("切换时圆心不动", abs(cx - 500) < 2 and abs(cy - 500) < 2, (cx, cy))
    check("切到未勾选的轮盘仍吞滚轮", ctrl._on_wheel_raw(120) is True)
    check("从副轮盘切到第三个", ctrl._active_wheel == 2, ctrl._active_wheel)
    ctrl._cursor_timer.stop()
    check("未勾选轮盘上也显示序号 3/3", "滚轮切换 3/3" in ctrl.wheel._hint,
          ctrl.wheel._hint)
    check("切换后提示改为「松开即执行」", "松开即执行" in ctrl.wheel._hint,
          ctrl.wheel._hint)
    check("切换后不再显示别的轮盘热键", "松开 Alt" not in ctrl.wheel._hint,
          ctrl.wheel._hint)

    # 关键回归：最后一个再往后滚必须绕回第一个。
    # 用户实际配置就是「只有主轮盘勾了滚轮切换」，旧实现切到未勾选的轮盘后
    # 直接放行滚轮，于是卡在最后一个轮盘上，看起来就是不能循环。
    check("最后一个继续滚仍被吞", ctrl._on_wheel_raw(120) is True)
    check("最后一个再滚回到第一个", ctrl._active_wheel == 0, ctrl._active_wheel)
    ctrl._cursor_timer.stop()
    check("绕回后提示恢复 1/3", "滚轮切换 1/3" in ctrl.wheel._hint, ctrl.wheel._hint)

    # 反向：第一个往前滚就是最后一个
    ctrl._on_wheel_raw(-120)
    check("第一个往前滚回到最后一个", ctrl._active_wheel == 2, ctrl._active_wheel)
    ctrl._cursor_timer.stop()

    # 一整个来回 6 次仍能稳定循环
    order = []
    for _ in range(6):
        ctrl._on_wheel_raw(120)
        order.append(ctrl._active_wheel)
        ctrl._cursor_timer.stop()
    check("连续滚动按 0/1/2 循环", order == [0, 1, 2, 0, 1, 2], order)

    # 兜底：从没勾选的轮盘起手，只要别处勾了就照样能滚
    ctrl._open_wheel(2, anchor=(500, 500))
    ctrl._cursor_timer.stop()
    check("未勾选轮盘起手也启用滚轮切换", ctrl._scroll_on is True)
    ctrl._on_wheel_raw(120)
    check("从第三个滚回第一个", ctrl._active_wheel == 0, ctrl._active_wheel)
    ctrl._cursor_timer.stop()

    # 悬停锁定时切换
    ctrl.cfg["wheels"][2]["scroll_switch"] = True
    ctrl._open_wheel(0, anchor=(500, 500))
    ctrl._cursor_timer.stop()
    ctrl.wheel.lock_open()
    ctrl._on_wheel_raw(120)
    check("悬停中也能滚轮切换", ctrl._active_wheel == 1)
    check("悬停锁定在切换后保持", ctrl.wheel.click_locked)
    ctrl._cursor_timer.stop()

    section("控制器：滚轮选中模式不受影响")
    wheel_mode = make("滚轮模式", 0x57, "Alt+W", ["alt"],
                      select_mode=cfgmod.SELECT_WHEEL, scroll_switch=True)
    ctrl.cfg["wheels"] = [wheel_mode, side]
    ctrl._open_wheel(0, anchor=(500, 500))
    ctrl._cursor_timer.stop()
    before = ctrl.wheel.index
    eaten = ctrl._on_wheel_raw(120)
    check("滚轮仍用于选分区", eaten is True and ctrl.wheel.index != before,
          (eaten, before, ctrl.wheel.index))
    check("滚轮选中模式不切换轮盘", ctrl._active_wheel == 0, ctrl._active_wheel)
    ctrl._cursor_timer.stop()

    section("控制器：未开启/单轮盘")
    plain = make("单", 0x57, "Alt+W", ["alt"], scroll_switch=False)
    ctrl.cfg["wheels"] = [plain]
    ctrl._open_wheel(0, anchor=(500, 500))
    ctrl._cursor_timer.stop()
    check("单轮盘未开启时不吞滚轮", ctrl._on_wheel_raw(120) is False)

    plain["scroll_switch"] = True
    ctrl.cfg["wheels"] = [plain]
    ctrl._open_wheel(0, anchor=(500, 500))
    ctrl._cursor_timer.stop()
    check("单轮盘开启后也不吞滚轮", ctrl._on_wheel_raw(120) is False)
    check("单轮盘不会切走", ctrl._active_wheel == 0)

    ctrl.shutdown()
    ctrl.wheel.finish_close()


def test_reopen(app):
    section("悬停锁定后重按热键重新呼出")
    ctrl = Controller(app)
    fired = []
    ctrl.hotkey_pressed.connect(lambda i: fired.append(i))

    # 用无修饰键的 F9，测试时不受真实修饰键状态影响
    wheel = make("主", 0x78, "F9", [], scroll_switch=True)
    other = make("副", 0x79, "F10", [])
    ctrl.cfg["wheels"] = [wheel, other]

    orig_mods = native.modifier_state
    native.modifier_state = lambda: (False, False, False, False)
    try:
        ctrl._open_wheel(0, anchor=(300, 300))
        ctrl._cursor_timer.stop()
        check("先呼出一次", ctrl.wheel.active and ctrl._active_wheel == 0)

        # 模拟松开热键 + 点击分区进入悬停
        ctrl._on_key_raw(0x78, False)
        ctrl.wheel.lock_open()
        ctrl.wheel.update()
        check("进入悬停锁定", ctrl.wheel.active and ctrl.wheel.click_locked)
        check("热键已松开", ctrl._armed is False)

        fired.clear()
        eaten = ctrl._on_key_raw(0x78, True)
        ctrl._cursor_timer.stop()
        check("重按热键被吞掉", eaten is True)
        check("重按触发了一次呼出", fired == [0], fired)
        check("悬停锁定被取消", not ctrl.wheel.click_locked)
        check("转盘仍在显示", ctrl.wheel.active)
        cx, cy = ctrl.wheel.center_global()
        pt = QCursor.pos()
        check("按当前光标位置重新展开",
              abs(cx - pt.x()) < 2 and abs(cy - pt.y()) < 2,
              (cx, cy, pt.x(), pt.y()))

        # 按住期间自动重复不应重复呼出
        fired.clear()
        eaten = ctrl._on_key_raw(0x78, True)
        check("按住期间重复按键被吞", eaten is True)
        check("按住期间不重复呼出", fired == [], fired)
        ctrl._cursor_timer.stop()

        # 另一个轮盘的热键在悬停时也能直接切过去
        ctrl._on_key_raw(0x78, False)
        ctrl.wheel.lock_open()
        fired.clear()
        ctrl._on_key_raw(0x79, True)
        ctrl._cursor_timer.stop()
        check("悬停时按其它轮盘热键也能切换", fired == [1], fired)
        check("切换后活动轮盘正确", ctrl._active_wheel == 1, ctrl._active_wheel)
        check("切换后锁定解除", not ctrl.wheel.click_locked)

        # 正常呼出（末锁定）时松开仍然关闭
        ctrl._on_key_raw(0x79, False)
        check("松开后关闭", not ctrl.wheel.active)
    finally:
        native.modifier_state = orig_mods
        ctrl.shutdown()
        ctrl.wheel.finish_close()


def test_settings_ui(app):
    section("设置界面：滚轮切换控件")
    cfg = cfgmod.normalize_config(
        {
            "wheels": [
                {"name": "主", "hotkey": {"vk": 0x57, "mods": ["alt"], "label": "Alt+W"}},
                {"name": "副", "hotkey": {"vk": 0x51, "mods": ["alt"], "label": "Alt+Q"}},
            ]
        }
    )
    win = SettingsWindow(cfg)
    win.show()
    app.processEvents()

    wheel = win._wheel()
    check("默认不勾选", win.scroll_check.isChecked() is False)
    check("鼠标模式下可勾选", win.scroll_check.isEnabled())
    check("未勾选时切换灵敏度禁用", not win.scroll_sens_slider.isEnabled())

    win.scroll_check.setChecked(True)
    app.processEvents()
    check("勾选写回配置", wheel["scroll_switch"] is True)
    check("勾选后灵敏度可用", win.scroll_sens_slider.isEnabled())

    win.scroll_sens_slider.setValue(4)
    app.processEvents()
    check("灵敏度写回配置", wheel["scroll_sens"] == 4, wheel["scroll_sens"])
    check("灵敏度标签同步", win.scroll_sens_label.text() == "4 / 10", win.scroll_sens_label.text())

    win.select_combo.setCurrentIndex(win.select_combo.findData(cfgmod.SELECT_WHEEL))
    app.processEvents()
    check("滚轮选中模式下复选框禁用", not win.scroll_check.isEnabled())
    check("给出禁用原因", "滚轮切换选中" in win.scroll_check.toolTip(), win.scroll_check.toolTip())

    win.select_combo.setCurrentIndex(win.select_combo.findData(cfgmod.SELECT_MOUSE))
    app.processEvents()
    check("切回鼠标模式恢复可用", win.scroll_check.isEnabled())
    win.hide()
    win.deleteLater()

    single = SettingsWindow(cfgmod.default_config())
    single.show()
    app.processEvents()
    check("单轮盘给出提示", "只有 1 个轮盘" in single.scroll_check.toolTip(),
          single.scroll_check.toolTip())
    single.hide()
    single.deleteLater()


def main():
    app = QApplication.instance() or QApplication(sys.argv)
    test_threshold()
    test_accumulator()
    test_config()
    test_window(app)
    test_controller(app)
    test_reopen(app)
    test_settings_ui(app)

    print("\n" + "=" * 44)
    print("通过 %d 项，失败 %d 项" % (PASS, FAIL))
    print("=" * 44)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
