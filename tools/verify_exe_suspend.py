# -*- coding: utf-8 -*-
"""真机验证：打包后的 EXE 在设置窗口打开期间，热键是否被挂起。

为了触发"首次运行自动打开设置窗"，会临时把用户配置移走，结束后原样恢复。
"""

import ctypes
import os
import shutil
import subprocess
import sys
import time
from ctypes import wintypes

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(ROOT, "..")))

from app import native  # noqa: E402  （用项目里验证过的 SendInput 实现）

EXE = os.path.join(ROOT, "..", "dist", "快捷转盘.exe")
CFG_DIR = os.path.join(os.environ["APPDATA"], "QuickDial")
CFG = os.path.join(CFG_DIR, "config.json")
BAK = os.path.join(CFG_DIR, "config.json.verifybak")

u = ctypes.windll.user32
ALT, W = 0x12, 0x57
WM_CLOSE = 0x0010
PASS, FAIL = 0, 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  [PASS] %s" % name)
    else:
        FAIL += 1
        print("  [FAIL] %s  %s" % (name, detail))


def windows():
    out = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, lp):
        if u.IsWindowVisible(hwnd):
            n = u.GetWindowTextLengthW(hwnd)
            b = ctypes.create_unicode_buffer(n + 2)
            u.GetWindowTextW(hwnd, b, n + 2)
            cls = ctypes.create_unicode_buffer(256)
            u.GetClassNameW(hwnd, cls, 256)
            out.append((hwnd, b.value, cls.value))
        return True

    u.EnumWindows(cb, 0)
    return out


def settings_hwnd():
    for hwnd, title, cls in windows():
        if "快捷转盘" in title and "设置" in title:
            return hwnd
    return None


def wheel_visible():
    return any("ToolSaveBits" in cls for _, _, cls in windows())


def send_key(vk, up):
    # 之前这里手写 INPUT 结构偏移写错了（wVk 在 offset 8 而非 6），
    # 导致注入完全无效、测试假阳性。统一走 native 的成熟实现。
    native._send_key(vk, up)


def main():
    if not os.path.exists(EXE):
        print("找不到 EXE:", EXE)
        return 1

    moved = False
    if os.path.exists(CFG):
        shutil.move(CFG, BAK)
        moved = True
        print("已移走现有配置（结束会恢复）")

    env = dict(os.environ)
    env["QUICKDIAL_ALLOW_INJECTED"] = "1"
    proc = subprocess.Popen([EXE], env=env)
    try:
        time.sleep(12)
        check("进程存活", proc.poll() is None)
        hwnd = settings_hwnd()
        check("首次运行自动打开设置窗口", hwnd is not None)

        if hwnd:
            print("== 设置窗口打开时按热键（应无反应）==")
            u.SetCursorPos(900, 400)
            time.sleep(0.4)
            send_key(ALT, False)
            time.sleep(0.08)
            send_key(W, False)
            time.sleep(0.7)
            shown = wheel_visible()
            send_key(W, True)
            time.sleep(0.08)
            send_key(ALT, True)
            time.sleep(0.5)
            check("热键被挂起，转盘未弹出", not shown)

            print("== 关闭设置窗口后按热键（应弹出）==")
            u.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            time.sleep(2.5)
            check("设置窗口已关闭", settings_hwnd() is None)
            check("进程仍在运行（未因关窗退出）", proc.poll() is None, proc.poll())
            time.sleep(1.0)

            # 先清一次按键状态，排除上一步残留
            send_key(W, True)
            send_key(ALT, True)
            time.sleep(0.6)

            shown2 = False
            for attempt in (1, 2):
                send_key(ALT, False)
                time.sleep(0.1)
                send_key(W, False)
                time.sleep(1.1)
                shown2 = wheel_visible()
                send_key(W, True)
                time.sleep(0.1)
                send_key(ALT, True)
                time.sleep(0.8)
                print("    第 %d 次尝试，转盘出现=%s" % (attempt, shown2))
                if shown2:
                    break
            check("关闭窗口后热键恢复，转盘弹出", shown2)
    finally:
        subprocess.run(["taskkill", "/IM", "快捷转盘.exe", "/F"], capture_output=True)
        time.sleep(1.5)
        if moved:
            if os.path.exists(CFG):
                os.remove(CFG)
            shutil.move(BAK, CFG)
            print("已恢复原配置")

    print("\n" + "=" * 40)
    print("通过 %d 项，失败 %d 项" % (PASS, FAIL))
    print("=" * 40)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
