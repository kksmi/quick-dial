# -*- coding: utf-8 -*-
"""滚轮切换轮盘的累积器。

Windows 上报的滚轮量是 WHEEL_DELTA（120）的整数倍，但：
- 有些鼠标一次物理动作会连发 2~3 个 120 的事件；
- 触控板会连发一堆 ±15 的细小增量。

所以不能"一个事件切一次"，而是把同方向的增量累加起来，够阈值才切一格。
阈值按整格取值：灵敏度 10/9/8 → 滚一格就切，1 → 要滚四格。
"""

import threading
import time

STEP_DELTA = 120  # 标准滚轮一格

# 相邻两次切换之间的最小间隔：滚轮高速滚动时事件间隔可能只有几十毫秒，
# 不加限制会"甩一下跳好几个轮盘"，很难停在想要的那个上。
DEFAULT_COOLDOWN = 0.11


def clamp_sens(sens):
    try:
        value = int(sens)
    except (TypeError, ValueError):
        value = 8
    return max(1, min(10, value))


def switch_threshold(sens):
    """灵敏度 -> 触发一次切换所需的滚轮增量。

    一律取「整数格」，避免出现半格阈值：120 + 30 这种 1.5 格会让用户
    滚一格没反应、滚第二格才动，感觉像卡住。现在语义很直白：
    10/9/8 -> 滚 1 格换一个，7/6 -> 2 格，5/4/3 -> 3 格，2/1 -> 4 格。
    """
    sens = clamp_sens(sens)
    if sens >= 8:
        steps = 1
    elif sens >= 6:
        steps = 2
    elif sens >= 3:
        steps = 3
    else:
        steps = 4
    return STEP_DELTA * steps


class ScrollSwitch:
    """把滚轮增量累积成「上一个 / 下一个轮盘」的步进。

    feed() 返回 0 表示还没攒够，返回 +1 / -1 表示该切一次。
    方法内部加锁：reset() 在主线程、feed() 在钩子线程。
    """

    def __init__(self, threshold=STEP_DELTA, cooldown=DEFAULT_COOLDOWN):
        self._lock = threading.Lock()
        self._threshold = max(STEP_DELTA, int(threshold))
        self._cooldown = max(0.0, float(cooldown))
        self._acc = 0
        self._last_ts = None

    @property
    def threshold(self):
        return self._threshold

    def set_threshold(self, threshold):
        threshold = max(STEP_DELTA, int(threshold))
        with self._lock:
            if threshold != self._threshold:
                self._threshold = threshold
                self._acc = 0  # 换了灵敏度，之前的余量不再有意义

    def reset(self):
        with self._lock:
            self._acc = 0

    def feed(self, delta, now=None):
        """累加一次滚轮事件。返回 0 / +1 / -1。"""
        delta = int(delta)
        if delta == 0:
            return 0
        now = time.monotonic() if now is None else float(now)
        with self._lock:
            # 反向滚动：之前的余量作废，否则来回滚会莫名触发切换
            if self._acc and (delta > 0) != (self._acc > 0):
                self._acc = 0
            self._acc += delta
            if abs(self._acc) < self._threshold:
                return 0
            if self._last_ts is not None and now - self._last_ts < self._cooldown:
                # 冷却期内不切，但保留余量：下一个滚轮事件（哪怕只有 ±15）
                # 冷却一过就能立刻接上，连续滚动才能一格一格跟到底。
                return 0
            step = 1 if self._acc > 0 else -1
            self._acc = 0
            self._last_ts = now
            return step
