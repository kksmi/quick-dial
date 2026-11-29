# -*- coding: utf-8 -*-
"""冒烟：打包后的 EXE 里虚拟键盘是否正常工作。

用临时 APPDATA 让 EXE 以为自己是首次运行，从而自动弹出设置窗口；
再按窗口坐标点一下"呼出快捷键"旁的键盘图标，检查面板窗口是否真的出现
（验证 Qt.Popup、阴影特效、自绘图标在 onefile 里都没被裁掉）。

注意：onefile 的父进程只是引导器，真正的窗口属于子进程，所以结束时要按
"启动前后新增的 PID"精确清理，不能用 Popen.terminate()。
"""

import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

EXE = os.path.join(ROOT, "dist", "快捷转盘.exe")
ASSETS = os.path.join(ROOT, "assets")
NAME = "快捷转盘.exe"
# 窗口内坐标（窗口 1240x900 下由 Qt 布局实测得出，见 tools/print_ui_anchors.py）：
# 呼出快捷键行的键盘图标按钮 30x30，位于 (1176,127)，中心 (1191,142)
ICON_CENTER = (1191, 142)
WIN_SIZE = (1240, 900)
TITLE_SETTINGS = "快捷转盘 · 设置"
TITLE_BOARD = "选择快捷键"

USER32 = ctypes.windll.user32
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_SHOWWINDOW = 0x0040
WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

PASS, FAIL = 0, 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  [PASS] %s" % name)
    else:
        FAIL += 1
        print("  [FAIL] %s  %s" % (name, detail))


def pump(app, sec):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def list_windows(title_part=None, visible_only=True):
    """[(hwnd, title, pid)]"""
    out = []

    def cb(hwnd, _lparam):
        if visible_only and not USER32.IsWindowVisible(hwnd):
            return True
        n = USER32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        USER32.GetWindowTextW(hwnd, buf, n + 1)
        title = buf.value
        if title_part and title_part not in title:
            return True
        pid = wintypes.DWORD()
        USER32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        out.append((hwnd, title, pid.value))
        return True

    USER32.EnumWindows(WNDENUMPROC(cb), 0)
    return out


def window_rect(hwnd):
    class RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                    ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    r = RECT()
    USER32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def native_click(x, y):
    USER32.SetCursorPos(int(x), int(y))
    time.sleep(0.05)
    USER32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    time.sleep(0.04)
    USER32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)


def force_foreground(hwnd):
    """把 EXE 的窗口抢到最前。

    直接 SetForegroundWindow 会被 Windows 的前台锁拦下（前台属于别的进程时
    只闪一下任务栏），于是后续的坐标点击全部打在别的窗口上——这正是本脚本
    第一版误判"面板没弹出"的原因。AttachThreadInput 是绕过该锁的标准手法。

    前台锁偶尔还是抢不下来（比如当前前台进程刚发生过输入），此时退化为
    置顶窗口：置顶后不会被别的窗口遮挡，坐标点击照样落在它身上。
    """
    USER32.ShowWindow(hwnd, 5)  # SW_RESTORE
    fg = USER32.GetForegroundWindow()
    tid_fg = USER32.GetWindowThreadProcessId(fg, None)
    tid_me = ctypes.windll.kernel32.GetCurrentThreadId()
    attached = False
    if tid_fg and tid_fg != tid_me:
        attached = bool(USER32.AttachThreadInput(tid_me, tid_fg, True))
    USER32.BringWindowToTop(hwnd)
    USER32.SetForegroundWindow(hwnd)
    if attached:
        USER32.AttachThreadInput(tid_me, tid_fg, False)
    if USER32.GetForegroundWindow() == hwnd:
        return True
    # 前台锁抢不下来时退化为置顶
    USER32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_SHOWWINDOW)
    return USER32.GetForegroundWindow() == hwnd or bool(USER32.IsWindowVisible(hwnd))


def move_topleft(hwnd):
    """把窗口挪到左上角再点。

    桌面上常有别的置顶窗口（阅读器、悬浮工具条）压在设置窗口右半边，
    而键盘图标正好在最右侧——不挪开的话坐标点击会落到那个窗口上。
    """
    USER32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_NOSIZE | SWP_SHOWWINDOW)


def drop_topmost(hwnd):
    USER32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)


KERNEL32 = ctypes.windll.kernel32
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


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
    控制台下按 UTF-8 解码会变乱码，导致 pid 集合永远为空：既杀不掉残留
    实例，下次测试时新进程还会被单实例机制转交给旧实例后直接退出。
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


def kill_new_pids(before):
    for pid in sorted(exe_pids() - before):
        subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                       capture_output=True, text=True, errors="replace")


def main():
    if not os.path.exists(EXE):
        print("未找到 EXE:", EXE)
        return 1

    app = QApplication(sys.argv)
    screen = app.primaryScreen()
    dpr = screen.devicePixelRatio()
    before = exe_pids()

    tmp = tempfile.mkdtemp(prefix="qd_exe_")
    env = dict(os.environ)
    env["APPDATA"] = tmp
    env.pop("QUICKDIAL_ALLOW_INJECTED", None)

    boot = subprocess.Popen([EXE], env=env)
    print("启动 EXE，引导进程 PID", boot.pid)
    pump(app, 10)

    wins = list_windows(TITLE_SETTINGS)
    check("设置窗口已弹出（新模块可导入、EXE 未崩溃）", bool(wins), wins)
    if not wins:
        kill_new_pids(before)
        shutil.rmtree(tmp, ignore_errors=True)
        return 1

    hwnd = wins[0][0]
    check("设置窗口已置于最前（前台或置顶）", force_foreground(hwnd),
          "foreground=%s" % USER32.GetForegroundWindow())
    move_topleft(hwnd)
    pump(app, 0.8)
    x, y, w, h = window_rect(hwnd)
    print("  设置窗口：%d,%d %dx%d" % (x, y, w, h))

    shot = screen.grabWindow(0).toImage()
    crop = shot.copy(int(x * dpr), int(y * dpr), int(w * dpr), int(h * dpr))
    crop.save(os.path.join(ASSETS, "ui_settings_exe.png"))

    sized_ok = (w, h) == WIN_SIZE
    check("窗口尺寸与布局基准一致 %s" % (WIN_SIZE,), sized_ok, (w, h))

    cx, cy = x + ICON_CENTER[0], y + ICON_CENTER[1]
    print("  键盘图标点击点：(%d, %d)" % (cx, cy))
    native_click(cx, cy)
    pump(app, 0.5)
    if not list_windows(TITLE_BOARD):
        native_click(cx, cy)  # 第一下可能只用于激活窗口
        pump(app, 0.9)
    hit = bool(list_windows(TITLE_BOARD))

    check("点击图标后虚拟键盘面板弹出", hit)
    if not hit:
        screen.grabWindow(0).save(os.path.join(ASSETS, "ui_board_exe_fail.png"))
        kill_new_pids(before)
        shutil.rmtree(tmp, ignore_errors=True)
        return 1

    board_win = list_windows(TITLE_BOARD)[0]
    bx, by, bw, bh = window_rect(board_win[0])
    check("面板尺寸符合设计（约 710x428）", abs(bw - 710) <= 12 and abs(bh - 428) <= 12,
          (bw, bh))
    check("面板完整在屏幕内",
          screen.availableGeometry().contains(QRect(bx, by, bw, bh)),
          (bx, by, bw, bh))

    screen.grabWindow(0).save(os.path.join(ASSETS, "ui_board_exe.png"))

    # 点面板上的 Q 键（第三行第二列）：面板坐标约 (112, 141)
    native_click(bx + 112, by + 141)
    pump(app, 0.8)
    check("点 Q 后面板关闭", not list_windows(TITLE_BOARD))
    shot2 = screen.grabWindow(0).toImage()
    shot2.copy(int(x * dpr), int(y * dpr), int(w * dpr), int(h * dpr)).save(
        os.path.join(ASSETS, "ui_settings_exe_after.png"))

    drop_topmost(hwnd)
    kill_new_pids(before)
    shutil.rmtree(tmp, ignore_errors=True)
    print("  已结束进程并清理临时配置")

    print("\n" + "=" * 40)
    print("通过 %d 项，失败 %d 项（截图需人工复核）" % (PASS, FAIL))
    print("=" * 40)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
