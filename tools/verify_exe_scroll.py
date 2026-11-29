# -*- coding: utf-8 -*-
"""冒烟：打包后的 EXE 里「滚轮切换轮盘」整条链路是否成立。

与 verify_scroll_real.py 的分工：那个加载 app 源码，这个只跟真实的 EXE 进程
打交道——预置好配置（三个轮盘、只有主轮盘开启滚轮切换，正是用户的真实配置）、
注入热键与滚轮，再截图比对转盘内容有没有换、最后一个之后有没有绕回第一个。

判定依据：
- 转盘窗口是直径 × 1.30 的无边框 Tool 窗口，尺寸可用来识别；
- 换轮盘后圆盘配色与文字全变，两张截图的差异会很明显；
- 绕回第一个后，截图应与首张几乎一致（< 1%），与中间那张明显不同。
"""

import ctypes
import json
import os
import shutil
import subprocess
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

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)

from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app import native  # noqa: E402  仅借用它验证过的 SendInput 封装

EXE = os.path.join(ROOT, "dist", "快捷转盘.exe")
ASSETS = os.path.join(ROOT, "assets")
NAME = "快捷转盘.exe"
DIAMETER = 360
WHEEL_SIZE = int(round(DIAMETER * 1.30))
TITLE_SETTINGS = "快捷转盘 · 设置"

USER32 = ctypes.windll.user32
KERNEL32 = ctypes.windll.kernel32
MOUSEEVENTF_WHEEL = 0x0800
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
PASS, FAIL = 0, 0


class RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  [PASS] %s" % name)
    else:
        FAIL += 1
        print("  [FAIL] %s  %s" % (name, detail))


def proc_path(pid):
    h = KERNEL32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return ""
    buf = ctypes.create_unicode_buffer(1024)
    size = wintypes.DWORD(1024)
    ok = KERNEL32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size))
    KERNEL32.CloseHandle(h)
    return buf.value if ok else ""


def exe_pids():
    """所有 快捷转盘.exe 的进程号。

    按可执行文件路径匹配，而不是解析 tasklist 的中文进程名——后者在 GBK
    控制台下按 UTF-8 解码会变乱码，导致"一个实例都找不到"，于是旧实例
    留在后台被单实例机制接管，新启动的 EXE 立刻退出。
    """
    pids = set()

    def cb(hwnd, _lparam):
        pid = wintypes.DWORD()
        USER32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value and proc_path(pid.value).lower().endswith(NAME.lower()):
            pids.add(pid.value)
        return True

    USER32.EnumWindows(WNDENUMPROC(cb), 0)
    return pids


def window_title(hwnd):
    n = USER32.GetWindowTextLengthW(hwnd)
    if not n:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    USER32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def enum_visible(pids):
    """[(hwnd, x, y, w, h, title)]：属于这些进程的所有可见窗口。"""
    found = []

    def cb(hwnd, _lparam):
        if not USER32.IsWindowVisible(hwnd):
            return True
        pid = wintypes.DWORD()
        USER32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value not in pids:
            return True
        rect = RECT()
        USER32.GetWindowRect(hwnd, ctypes.byref(rect))
        found.append((hwnd, rect.left, rect.top,
                      rect.right - rect.left, rect.bottom - rect.top, window_title(hwnd)))
        return True

    USER32.EnumWindows(WNDENUMPROC(cb), 0)
    return found


def wheel_windows(pids):
    """转盘窗口：标题固定为「快捷转盘」，正方形。

    尺寸不能写死——光标贴近屏幕边缘时转盘会等比缩小，所以按标题识别。
    """
    return [w for w in enum_visible(pids)
            if w[5] == "快捷转盘" and abs(w[3] - w[4]) <= 2 and w[3] >= 150]


def shot_region(x, y, w, h, path, screen):
    dpr = screen.devicePixelRatio()
    img = screen.grabWindow(0).toImage()
    crop = img.copy(int(x * dpr), int(y * dpr), int(w * dpr), int(h * dpr))
    return crop.save(path)


def diff_ratio(path_a, path_b, skip_bottom=0.0):
    """两张截图的像素差异比例。

    skip_bottom：裁掉底部多少比例不比。转盘底部的提示胶囊从「松开 F9 执行」
    变成「松开即执行」，单这一行字就有 2% 差异，会盖住圆盘本身是否绕回原样，
    所以判断「绕回第一个」时只比圆盘区域。
    """
    a, b = QImage(path_a), QImage(path_b)
    if a.isNull() or b.isNull() or a.size() != b.size():
        return -1.0
    limit = int(a.height() * (1.0 - skip_bottom))
    total = diff = 0
    step = 4  # 每 4 像素采样，够用且快
    for y in range(0, limit, step):
        for x in range(0, a.width(), step):
            total += 1
            if a.pixel(x, y) != b.pixel(x, y):
                diff += 1
    return diff / float(total) if total else -1.0


def send_key(vk, up=False):
    """用 app/native 里验证过的封装。

    INPUT 结构体手写极易错（union 少了 mi/hi 时 sizeof 只有 32 而不是 40，
    SendInput 直接失败且不报错），这里不再重复造轮子。
    """
    native._send_key(vk, up)


def scroll(delta):
    """用 SendInput 注入滚轮。

    不直接调 mouse_event：它没有声明 argtypes，x64 下 dwExtraInfo 会按 32 位
    传，实测有时根本产生不了事件（键盘的 SendInput 封装则一直可靠）。
    """
    inp = native.INPUT()
    inp.type = 0  # INPUT_MOUSE
    inp.mi = native.MOUSEINPUT(
        dx=0, dy=0, mouseData=int(delta) & 0xFFFFFFFF,
        dwFlags=MOUSEEVENTF_WHEEL, time=0, dwExtraInfo=0,
    )
    native.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(native.INPUT))


def kill_pids(pids):
    for pid in sorted(pids):
        subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                       capture_output=True, text=True, errors="replace")


def make_wheel(name, vk, label, seg_names, scroll_switch=True, scroll_sens=10):
    return {
        "name": name,
        "hotkey": {"vk": vk, "mods": [], "label": label},
        "select_mode": "mouse",
        "scroll_switch": scroll_switch,
        "scroll_sens": scroll_sens,
        "diameter": DIAMETER,
        "show_hint": True,
        "segments": [
            {"name": n, "action": {"type": "launch", "value": ""}} for n in seg_names
        ],
    }


def main():
    if not os.path.exists(EXE):
        print("未找到 EXE:", EXE)
        return 1
    if exe_pids():
        print("先结束已在运行的实例（否则会命中单实例逻辑被转交）")
        kill_pids(exe_pids())
        time.sleep(1)

    app = QApplication(sys.argv)
    screen = app.primaryScreen()

    tmp = tempfile.mkdtemp(prefix="qd_exe_scroll_")
    cfgdir = os.path.join(tmp, "QuickDial")
    os.makedirs(cfgdir, exist_ok=True)
    with open(os.path.join(cfgdir, "config.json"), "w", encoding="utf-8") as f:
        json.dump({"version": 1,
                   "wheels": [make_wheel("主轮盘", 0x78, "F9", "甲乙丙丁",
                                         scroll_switch=True, scroll_sens=8),
                              make_wheel("副轮盘", 0x79, "F10", "戊己庚辛",
                                         scroll_switch=False),
                              make_wheel("轮盘 3", 0x7A, "F11", "子丑寅卯",
                                         scroll_switch=False)]},
                  f, ensure_ascii=False)

    env = dict(os.environ)
    env["APPDATA"] = tmp
    env["QUICKDIAL_ALLOW_INJECTED"] = "1"

    boot = subprocess.Popen([EXE], env=env)
    print("启动 EXE，引导进程 PID", boot.pid)
    time.sleep(12)
    pids = exe_pids()
    check("EXE 仍在运行", bool(pids), pids)
    if not pids:
        shutil.rmtree(tmp, ignore_errors=True)
        return 1

    visible = enum_visible(pids)
    check("预置配置后不再弹设置窗口",
          not any(w[5] == TITLE_SETTINGS for w in visible),
          [w[5] for w in visible])

    print("== 呼出 ==")
    # 先把光标放到屏幕中央：贴边时转盘会自动缩小，尺寸断言就没法写了
    USER32.SetCursorPos(960, 540)
    time.sleep(0.3)
    send_key(0x78, False)
    time.sleep(0.9)
    wins = wheel_windows(pids)
    check("F9 呼出转盘窗口", bool(wins), wins)
    if not wins:
        kill_pids(pids)
        shutil.rmtree(tmp, ignore_errors=True)
        return 1

    _hwnd, x, y, w, h, _t = wins[0]
    check("只存在一个转盘窗口（切换是复用而不是新建）", len(wins) == 1, len(wins))
    check("转盘尺寸符合直径设置（约 %dpx）" % WHEEL_SIZE, abs(w - WHEEL_SIZE) <= 4, (w, h))
    main_png = os.path.join(ASSETS, "ui_wheel_exe_main.png")
    check("截取第一个轮盘", shot_region(x, y, w, h, main_png, screen))

    print("== 滚轮切换：3 个轮盘按顺序循环 ==")
    steps = []  # 每次滚动一格后的截图
    for i in range(3):
        scroll(-120)
        time.sleep(0.5)
        now = wheel_windows(pids)
        if not now:
            check("第 %d 格滚动后转盘仍在" % (i + 1), False)
            break
        _h, xx, yy, ww, hh, _t = now[0]
        check("第 %d 格滚动后圆心未移动" % (i + 1), (xx, yy) == (x, y), ((x, y), (xx, yy)))
        png = os.path.join(ASSETS, "ui_wheel_exe_step%d.png" % (i + 1))
        if not shot_region(xx, yy, ww, hh, png, screen):
            check("第 %d 格截图成功" % (i + 1), False)
            break
        steps.append(png)
        if i == 0:
            # 兼容旧截图名（README 与演示里引用过）
            shutil.copyfile(png, os.path.join(ASSETS, "ui_wheel_exe_switched.png"))

    if len(steps) == 3:
        d1 = diff_ratio(main_png, steps[0])
        d12 = diff_ratio(steps[0], steps[1])
        d32 = diff_ratio(steps[1], steps[2], skip_bottom=0.18)
        d_back = diff_ratio(main_png, steps[2], skip_bottom=0.18)
        print("  差异：第1格 %.3f / 第2格 %.3f / 第3格 %.3f（圆盘区）/ 绕回 %.3f"
              % (d1, d12, d32, d_back))
        check("第 1 格换到另一个轮盘（与首图不同）", d1 > 0.01, "%.3f" % d1)
        check("第 2 格再换一个（与第 1 格不同）", d12 > 0.01, "%.3f" % d12)
        # 三个轮盘的扇区配色相同，换轮盘只有扇区名变了，圆盘区差异约 1%；
        # 「没换」时是 0.1% 级别，取 0.005 作分界有 5 倍余量。
        check("第 3 格圆盘确实又换了", d32 > 0.005, "%.3f" % d32)
        check("第 3 格绕回主轮盘（圆盘区与首图一致）", d_back < 0.01, "%.3f" % d_back)

        # 再滚一格：应再次到第 1 格那个轮盘，确认循环不是偶然
        scroll(-120)
        time.sleep(0.5)
        again = wheel_windows(pids)
        if again:
            _h4, x4, y4, w4, h4, _t4 = again[0]
            png4 = os.path.join(ASSETS, "ui_wheel_exe_step4.png")
            if shot_region(x4, y4, w4, h4, png4, screen):
                d4 = diff_ratio(steps[0], png4)
                check("第 4 格回到第 1 格的位置（循环稳定）", d4 < 0.01, "%.3f" % d4)
        else:
            check("第 4 格滚动后转盘仍在", False)

    print("== 松开关闭 ==")
    send_key(0x78, True)
    time.sleep(1.0)
    check("松开 F9 后转盘关闭", not wheel_windows(pids))

    kill_pids(exe_pids())
    shutil.rmtree(tmp, ignore_errors=True)
    print("  已结束进程并清理临时配置")

    print("\n" + "=" * 40)
    print("通过 %d 项，失败 %d 项（截图需人工复核）" % (PASS, FAIL))
    print("=" * 40)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
