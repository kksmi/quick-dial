# -*- coding: utf-8 -*-
"""主控制器：把全局钩子、转盘窗口、配置与动作执行串起来。"""

import os
import sys
import time

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from . import actions, config as cfgmod, keys as keymod, native, scroll, theme
from .radial import RadialWheel

# 热键修饰键（配置里的字符串）-> 归一化后的通用 VK
_MOD_STR_TO_VK = {"ctrl": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B}


def make_app_icon(size=64):
    """程序图标：同心的彩色圆环，与转盘视觉一致。"""
    pm = QPixmap(size, size)
    pm.fill(QColor(0, 0, 0, 0))
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    colors = ["#3B82F6", "#22D3EE", "#6366F1", "#14B8A6", "#0EA5E9", "#22D3EE"]
    n = len(colors)
    r = size * 0.46
    cx = cy = size / 2.0
    from PySide6.QtCore import QRectF

    for i, c in enumerate(colors):
        a0 = 90 - i * (360.0 / n)
        p.setBrush(QColor(c))
        p.setPen(QColor(255, 255, 255, 40))
        p.drawPie(QRectF(cx - r, cy - r, r * 2, r * 2), int(a0 * 16), int(-(360.0 / n) * 16 + 24))
    p.setBrush(QColor(12, 17, 27))
    p.setPen(QColor(255, 255, 255, 40))
    p.drawEllipse(QRectF(cx - r * 0.34, cy - r * 0.34, r * 0.68, r * 0.68))
    p.end()
    return QIcon(pm)


class Controller(QObject):
    hotkey_pressed = Signal(int)
    hotkey_released = Signal()
    wheel_scrolled = Signal(int)
    wheel_switched = Signal(int)  # 滚轮切换轮盘：+1 下一个，-1 上一个

    def __init__(self, app: QApplication):
        super().__init__()
        self.app = app
        self.cfg = cfgmod.load_config()
        self.wheel = RadialWheel()
        self.hooks = native.InputHooks(self._on_key_raw, self._on_wheel_raw)
        self.settings = None
        self.tray = None
        self.enabled = True
        self._record_paused = False
        self._win_visible = False
        self._recording = False
        self._active_wheel = -1
        # 钩子线程本地维护的"热键已按下"状态，主线程不参与判断
        self._armed = False
        self._armed_vk = 0
        self._armed_mods = frozenset()
        self._armed_ts = 0.0
        self._pending_action = None
        self._pending_wheel_cfg = None
        self._cancel_pending = False
        self._wait_ms = 0
        self._wait_limit = 1200
        # 滚轮切轮盘的累积器：钩子线程 feed、主线程 reset
        self._scroll = scroll.ScrollSwitch()
        # 本次呼出的滚轮切换开关快照。必须是「会话级」而不是读当前轮盘的配置：
        # 否则切到没勾选的轮盘后 _on_wheel_raw 会直接放行滚轮，看起来就是卡住不循环。
        self._scroll_on = False
        self._scroll_sens = 8

        self.hotkey_pressed.connect(self._open_wheel)
        self.hotkey_released.connect(self._on_release)
        self.wheel_scrolled.connect(self._on_scroll)
        self.wheel_switched.connect(self._cycle_wheel)
        self.wheel.segmentClicked.connect(self._on_segment_clicked)
        self.wheel.dismissRequested.connect(self._on_dismiss)

        # 兜底轮询：无边框窗口在部分场景（打包后点 X / WM_CLOSE）不会触发 hideEvent，
        # 只靠信号会出现「窗口已关但热键还挂着」或「热键一直不恢复」。
        self._suspend_timer = QTimer(self)
        self._suspend_timer.setInterval(400)
        self._suspend_timer.timeout.connect(self._check_settings_visible)

        # 光标轮询：16ms 一帧，只在转盘打开时工作
        self._cursor_timer = QTimer(self)
        self._cursor_timer.setInterval(16)
        self._cursor_timer.timeout.connect(self._poll_cursor)

        # 等待修饰键释放后再执行，避免 Alt+Q 呼出时执行 Ctrl+C 变成 Ctrl+Alt+C
        self._wait_timer = QTimer(self)
        self._wait_timer.setInterval(20)
        self._wait_timer.timeout.connect(self._wait_tick)

    # ------------------------------------------------------------ 启动
    def start(self):
        ok = self.hooks.start()
        if not ok:
            return False
        self._build_tray()
        self._suspend_timer.start()
        return True

    def shutdown(self):
        self._cursor_timer.stop()
        self._wait_timer.stop()
        self._suspend_timer.stop()
        self.hooks.stop()
        if self.tray:
            self.tray.hide()

    # ------------------------------------------------------------ 钩子回调（后台线程）
    def _on_key_raw(self, vk, is_down):
        """返回 True 表示吞掉该按键。此函数运行在钩子线程，必须快速返回。

        关键点：
        1) 低层钩子上报的修饰键是"左右具体码"（Alt = 0xA4），必须先归一化成 0x12，
           否则抬起事件对不上号会被当成普通键吞掉，系统就永远认为 Alt 按着。
        2) "已按下热键"的状态必须在本线程同步维护，不能依赖主线程的 wheel.active，
           否则快速按压时松开事件会在窗口打开前到达，导致转盘卡住不关闭。
        """
        if not self.enabled or self._record_paused:
            return False

        vk = keymod.normalize_vk(vk)
        now = time.monotonic()

        # 主线程迟迟没把转盘弹出来（异常情况）时自动解除武装，避免一直吞键
        # 1 秒内主线程还没把转盘弹出来，说明状态异常（例如被其它事件打断），
        # 自动解锁，避免后续按键被一直吞掉
        if self._armed and not self.wheel.active and (now - self._armed_ts) > 1.0:
            self._armed = False

        if self._armed or self.wheel.active:
            if is_down and vk == 0x1B:  # Esc 取消
                self._armed = False
                self._emit_cancel()
                return True
            # 点击过分区（悬停锁定、热键早已松开）时再按呼出键：
            # 不必先点中心关闭，直接按当前光标位置重新展开一次。
            if is_down and not self._armed:
                index = self._match_hotkey(vk)
                if index is not None:
                    self._arm(index, vk, now)
                    self.hotkey_pressed.emit(index)
                    return True
            if not is_down and (vk == self._armed_vk or vk in self._armed_mods):
                self._armed = False
                self.hotkey_released.emit()
                # 修饰键的抬起仍要透传，否则前台程序会以为修饰键一直按着
                return not keymod.is_modifier_vk(vk)
            # 修饰键透传：呼出时 Alt/Ctrl 的按下已经传给了前台程序，
            # 若把抬起也吞掉，前台程序会一直以为修饰键还按着。
            if keymod.is_modifier_vk(vk):
                return False
            # 其余按键全部吞掉，避免转盘打开时误触前台程序
            return True

        if not is_down:
            return False

        index = self._match_hotkey(vk)
        if index is None:
            return False
        self._arm(index, vk, now)
        self.hotkey_pressed.emit(index)
        return True

    def _arm(self, index, vk, now):
        """记录"本次热键正在按着"，供松手判断与自动解锁使用。"""
        wheel = self.cfg["wheels"][index]
        mods = (wheel.get("hotkey") or {}).get("mods") or []
        self._armed = True
        self._armed_vk = vk
        self._armed_mods = frozenset(_MOD_STR_TO_VK[m] for m in mods if m in _MOD_STR_TO_VK)
        self._armed_ts = now

    def _match_hotkey(self, vk):
        """当前按键是否命中某个轮盘的呼出快捷键，命中返回轮盘序号。"""
        ctrl, alt, shift, win = native.modifier_state()
        for i, w in enumerate(self.cfg["wheels"]):
            hk = w.get("hotkey") or {}
            if keymod.normalize_vk(hk.get("vk", 0)) != vk:
                continue
            mods = hk.get("mods") or []
            if (
                ("ctrl" in mods) == ctrl
                and ("alt" in mods) == alt
                and ("shift" in mods) == shift
                and ("win" in mods) == win
            ):
                return i
        return None

    def _on_wheel_raw(self, delta):
        """滚轮：滚轮选中模式切分区；鼠标模式且开启时切轮盘。"""
        if not self.enabled or not self.wheel.active:
            return False
        wheel_cfg = self.wheel.wheel_config()
        if not wheel_cfg:
            return False

        if wheel_cfg.get("select_mode") == cfgmod.SELECT_WHEEL and not self._scroll_on:
            self.wheel_scrolled.emit(1 if delta > 0 else -1)
            return True

        if not self._scroll_on:
            return False
        if len(self.cfg["wheels"]) <= 1:
            return False  # 只有一个轮盘，滚轮切无可切，交还给前台程序

        step = self._scroll.feed(delta)
        if step:
            self.wheel_switched.emit(step)
        return True

    def _emit_cancel(self):
        # 由钩子线程调用，走信号回主线程
        self._cancel_pending = True
        self.hotkey_released.emit()  # 复用释放信号，主线程再判断取消标记
        # 注：为避免额外的信号定义，取消通过 _cancel_pending 标记传递

    # ------------------------------------------------------------ 主线程：打开/关闭
    def _open_wheel(self, index, anchor=None, keep_lock=False):
        if not (0 <= index < len(self.cfg["wheels"])):
            return
        wheel_cfg = self.cfg["wheels"][index]
        self._active_wheel = index
        self._cancel_pending = False
        self._pending_action = None
        self._wait_timer.stop()
        self._scroll.reset()
        # keep_lock=True 是滚轮切换自己触发的重开，此时沿用本次呼出的快照，
        # 不能按新轮盘的配置重算，否则切到未勾选的轮盘就当場失去滚轮能力。
        if not keep_lock:
            self._scroll_session(wheel_cfg)
        ax, ay = anchor if anchor else (None, None)
        self.wheel.open_wheel(
            wheel_cfg,
            anchor_x=ax,
            anchor_y=ay,
            hint=self._hint_for(wheel_cfg, index, switched=keep_lock),
            keep_lock=keep_lock,
        )
        self._cursor_timer.start()

    def _scroll_session(self, wheel_cfg):
        """呼出瞬间决定本次「滚轮切换轮盘」是否启用、按什么灵敏度。

        启用后整个呼出期间（含滚到其它轮盘后）都不再变化，这样一个方向滚下去
        一定能绕完一圈回到起点，不会在某个未勾选的轮盘上被卡住。
        """
        total = len(self.cfg["wheels"])
        if total <= 1 or wheel_cfg.get("select_mode") != cfgmod.SELECT_MOUSE:
            self._scroll_on = False
            self._scroll_sens = 8
            self._scroll.set_threshold(scroll.switch_threshold(8))
            return
        if wheel_cfg.get("scroll_switch"):
            self._scroll_on = True
            self._scroll_sens = wheel_cfg.get("scroll_sens", 8)
        else:
            # 起手的这个轮盘没勾，但只要别的轮盘勾了，也应该能从它开始滚，
            # 否则用户从副轮盘按热键呼出时就完全滚不动。
            other = next(
                (
                    w
                    for w in self.cfg["wheels"]
                    if w.get("scroll_switch")
                    and w.get("select_mode") == cfgmod.SELECT_MOUSE
                ),
                None,
            )
            self._scroll_on = other is not None
            self._scroll_sens = (other or {}).get("scroll_sens", 8)
        self._scroll.set_threshold(scroll.switch_threshold(self._scroll_sens))

    def _hint_for(self, wheel_cfg, index, switched=False):
        """底部提示：多轮盘且开启滚轮切换时，把序号一起显示出来。"""
        if not wheel_cfg.get("show_hint", True):
            return ""
        parts = []
        total = len(self.cfg["wheels"])
        if total > 1 and self._scroll_on:
            parts.append("滚轮切换 %d/%d" % (index + 1, total))
        label = (wheel_cfg.get("hotkey") or {}).get("label", "")
        if switched:
            # 切换后用户手里按着的还是起手轮盘的热键，此时显示当前轮盘的热键
            # 会让人以为要换一个键按，写成「松开即执行」才不误导。
            parts.append("松开即执行")
        elif label:
            parts.append("松开 %s 执行" % label)
        parts.append("Esc 取消")
        return " · ".join(parts)

    def _cycle_wheel(self, direction):
        """滚轮切到相邻轮盘：圆心保持不动，避免转盘在屏幕上乱跳。"""
        total = len(self.cfg["wheels"])
        if total <= 1 or not self.wheel.active or not self._scroll_on:
            return
        # 按配置里的轮盘顺序循环：最后一个再往后就是第一个（反向前一个同理）
        index = (self._active_wheel + (1 if direction >= 0 else -1)) % total
        self._open_wheel(index, anchor=self.wheel.center_global(), keep_lock=True)

    def _on_release(self):
        cancelled = self._cancel_pending
        # 点击过分区：转盘转为「悬停」状态，松开热键不关闭、不执行
        if self.wheel.click_locked and not cancelled:
            return
        self._cursor_timer.stop()
        idx = self.wheel.index
        wheel_cfg = self.wheel.wheel_config()
        self.wheel.close_wheel()

        if cancelled or idx < 0 or wheel_cfg is None:
            return
        segments = wheel_cfg.get("segments") or []
        if not (0 <= idx < len(segments)):
            return
        self._pending_action = segments[idx].get("action") or {}
        self._pending_wheel_cfg = wheel_cfg
        self._wait_ms = 0
        self._wait_limit = 1200
        self._wait_timer.start()

    # ------------------------------------------------------------ 鼠标点击
    def _on_segment_clicked(self, idx):
        """点击分区：立即执行，并把转盘锁定为悬停状态，可连续点按。"""
        wheel_cfg = self.wheel.wheel_config()
        if wheel_cfg is None:
            return
        segments = wheel_cfg.get("segments") or []
        if not (0 <= idx < len(segments)):
            return
        self.wheel.lock_open()
        self.wheel.update()

        action = segments[idx].get("action") or {}
        # 只有"发送按键"会被按住的修饰键污染，需要等松手；
        # 打开程序/网页/媒体键不受影响，立即执行才跟手。
        if action.get("type") != cfgmod.ACTION_KEYS:
            self._pending_action = None
            self._wait_timer.stop()
            ok, err = actions.execute(action)
            if not ok and self.tray:
                self.tray.showMessage("快捷转盘", err, QSystemTrayIcon.Warning, 2600)
            return

        self._pending_action = action
        self._pending_wheel_cfg = wheel_cfg
        self._wait_ms = 0
        self._wait_limit = 600
        self._wait_timer.start()

    def _on_dismiss(self):
        """点击中心圆 / 转盘外：取消并关闭。"""
        self._cancel_pending = True
        # 关键：点击关闭时热键可能仍按着，必须清掉"已武装"状态，
        # 否则松开前再按热键会被当成"转盘还开着"而吞掉，表现为呼不出来。
        self._armed = False
        self._cursor_timer.stop()
        self.wheel.close_wheel()
        self._pending_action = None
        self._wait_timer.stop()

    def _wait_tick(self):
        """等用户松开修饰键后再发按键，否则组合键会被污染。"""
        self._wait_ms += 20
        ctrl, alt, shift, win = native.modifier_state()
        if (ctrl or alt or shift or win) and self._wait_ms < self._wait_limit:
            return
        self._wait_timer.stop()
        action = self._pending_action
        self._pending_action = None
        if action:
            ok, err = actions.execute(action)
            if not ok and self.tray:
                self.tray.showMessage("快捷转盘", err, QSystemTrayIcon.Warning, 2600)

    def _poll_cursor(self):
        if not self.wheel.active:
            self._cursor_timer.stop()
            return
        x, y = native.get_cursor_pos()
        self.wheel.update_from_cursor(x, y)

    def _on_scroll(self, direction):
        self.wheel.cycle(direction)

    # ------------------------------------------------------------ 配置
    def apply_config(self, new_cfg, save=True):
        self.cfg = cfgmod.normalize_config(new_cfg)
        if save:
            try:
                cfgmod.save_config(self.cfg)
            except OSError as exc:
                if self.tray:
                    self.tray.showMessage("快捷转盘", "配置保存失败：%s" % exc, QSystemTrayIcon.Warning, 3000)
        return self.cfg

    # ------------------------------------------------------------ 托盘
    def _build_tray(self):
        self.tray = QSystemTrayIcon(make_app_icon(), self.app)
        self.tray.setToolTip("快捷转盘")

        menu = QMenu()
        act_settings = QAction("设置…", menu)
        act_settings.triggered.connect(self.show_settings)
        menu.addAction(act_settings)

        self._act_toggle = QAction("暂停热键", menu)
        self._act_toggle.triggered.connect(self._toggle_enabled)
        menu.addAction(self._act_toggle)

        menu.addSeparator()
        act_quit = QAction("退出", menu)
        act_quit.triggered.connect(self.quit)
        menu.addAction(act_quit)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self.show_settings()

    def _toggle_enabled(self):
        self.enabled = not self.enabled
        self._act_toggle.setText("暂停热键" if self.enabled else "启用热键")
        self.tray.setToolTip("快捷转盘" + ("" if self.enabled else "（已暂停）"))

    def show_settings(self):
        from .settings_ui import SettingsWindow

        if self.settings is None:
            self.settings = SettingsWindow(
                self.cfg,
                on_saved=self._on_settings_saved,
                icon=make_app_icon(),
                on_recording=self._on_recording_state,
            )
            self.settings.visibilityChanged.connect(self._on_settings_visible)
        else:
            self.settings.reload(self.cfg)
        self.settings.show()
        self.settings.raise_()
        self.settings.activateWindow()

    # ------------------------------------------------------------ 热键挂起
    def _update_suspend(self):
        """设置窗口可见或正在录制按键时，挂起全局热键。

        只挂「录制中」不够：用户点完录制、或焦点被抢走后热键会立刻恢复，
        在设置界面里随手按一个组合键就会把转盘弹出来。
        """
        self._record_paused = bool(self._win_visible or self._recording)

    def _on_settings_visible(self, visible):
        self._win_visible = bool(visible)
        self._update_suspend()

    def _on_recording_state(self, recording):
        """录制按键期间也挂起（与窗口可见性取或）。"""
        self._recording = bool(recording)
        self._update_suspend()

    def _check_settings_visible(self):
        """兜底：每 400ms 校一次设置窗口可见性，避免信号漏掉导致热键不恢复。"""
        visible = bool(self.settings is not None and self.settings.isVisible())
        if visible != self._win_visible:
            self._win_visible = visible
            self._update_suspend()

    def _on_settings_saved(self, new_cfg):
        self.apply_config(new_cfg)
        self._sync_startup(self.cfg.get("launch_at_startup", False))

    def _sync_startup(self, enable):
        try:
            import winreg

            key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
                if enable:
                    winreg.SetValueEx(key, cfgmod.APP_NAME, 0, winreg.REG_SZ, actions.startup_command())
                else:
                    try:
                        winreg.DeleteValue(key, cfgmod.APP_NAME)
                    except FileNotFoundError:
                        pass
        except OSError as exc:
            if self.tray:
                self.tray.showMessage("快捷转盘", "自启设置失败：%s" % exc, QSystemTrayIcon.Warning, 3000)

    def quit(self):
        self.shutdown()
        self.app.quit()
