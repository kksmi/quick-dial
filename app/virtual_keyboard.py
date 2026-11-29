# -*- coding: utf-8 -*-
"""虚拟键盘面板：点选按键生成快捷键标签。

存在的理由：录制快捷键虽然最快，但用户有时并不知道"那个键叫什么"
（PrinterScreen / Menu / Numpad 之类），或者笔记本键盘上根本没有某个键。
面板给出与实体键盘一致的布局，先点亮修饰键（Ctrl/Alt/Shift/Win），
再点一个主键，直接得到 "Ctrl+Alt+Q" 这样的标签。

所有键一律走 `keys.make_label()` 生成标签，保证与物理录制的结果完全同构，
下游 `keys.parse_label()` 能原样解析回 (mods, vk)。
"""

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsDropShadowEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import keys as keymod
from . import theme

# 几何量：一个标准键宽 40px，键与键间距 4px。
# 每行总宽度 = 15 个单位，于是所有行的像素宽度严格相等（656px），不会参差。
UNIT = 40
GAP = 4
KEY_H = 32
CHIP_H = 28
PAD = 14

# 面板里点亮修饰键用的映射：VK -> mod 名
MOD_BY_VK = {0x10: keymod.MOD_SHIFT, 0x11: keymod.MOD_CTRL,
             0x12: keymod.MOD_ALT, 0x5B: keymod.MOD_WIN, 0x5C: keymod.MOD_WIN}

# 额外键区（主键区放不下的功能键 / 媒体键）
_EXTRA_KEYS = [
    ["PrtSc", "Ins", "Del", "Home", "End", "PgUp", "PgDn"],
    ["NumLk", "ScrLk", "Pause", "←", "↑", "↓", "→"],
    ["静音", "音量-", "音量+", "上一曲", "播放", "下一曲", "停止"],
]
_EXTRA_VK = [
    [0x2C, 0x2D, 0x2E, 0x24, 0x23, 0x21, 0x22],
    [0x90, 0x91, 0x13, 0x25, 0x26, 0x28, 0x27],
    [0xAD, 0xAE, 0xAF, 0xB1, 0xB3, 0xB0, 0xB2],
]


def _key(text, vk, units=1, kind="key"):
    return {"text": text, "vk": int(vk), "units": float(units), "kind": kind}


def main_rows():
    """主键区布局（6 行，每行 15 个单位宽）。"""
    rows = []
    # 功能键行：Esc + F1~F12，右侧留 2 单位空白对齐
    row = [_key("Esc", 0x1B)]
    for i in range(12):
        row.append(_key("F%d" % (i + 1), 0x70 + i))
    row.append({"spacer": 2.0})
    rows.append(row)

    row = [_key("`", 0xC0)]
    for ch in "1234567890":
        row.append(_key(ch, ord(ch)))
    row += [_key("-", 0xBD), _key("=", 0xBB), _key("Backspace", 0x08, 2)]
    rows.append(row)

    row = [_key("Tab", 0x09, 1.5)]
    for ch in "QWERTYUIOP":
        row.append(_key(ch, ord(ch)))
    row += [_key("[", 0xDB), _key("]", 0xDD), _key("\\", 0xDC, 1.5)]
    rows.append(row)

    row = [_key("Caps", 0x14, 1.75)]
    for ch in "ASDFGHJKL":
        row.append(_key(ch, ord(ch)))
    row += [_key(";", 0xBA), _key("'", 0xDE), _key("Enter", 0x0D, 2.25)]
    rows.append(row)

    row = [_key("Shift", 0x10, 2.25, "mod")]
    for ch in "ZXCVBNM":
        row.append(_key(ch, ord(ch)))
    row += [_key(",", 0xBC), _key(".", 0xBE), _key("/", 0xBF),
            _key("Shift", 0x10, 2.75, "mod")]
    rows.append(row)

    row = [
        _key("Ctrl", 0x11, 1.25, "mod"),
        _key("Win", 0x5B, 1.25, "mod"),
        _key("Alt", 0x12, 1.25, "mod"),
        _key("Space", 0x20, 6.25),
        _key("Alt", 0x12, 1.25, "mod"),
        _key("Win", 0x5C, 1.25, "mod"),
        _key("Menu", 0x5D, 1.25),
        _key("Ctrl", 0x11, 1.25, "mod"),
    ]
    rows.append(row)
    return rows


def unit_width(units):
    """把"单位数"换算成像素宽度；乘 44 再减间距，保证整行严格对齐。"""
    return int(round(units * (UNIT + GAP))) - GAP


def keyboard_icon(color=None, size=16):
    """画一个小键盘图标（不依赖字体里的符号字形，打包后不会变豆腐块）。"""
    color = color or theme.UI_SUB
    ratio = 2  # 2 倍图，高分屏下不糊
    pm = QPixmap(size * ratio, size * ratio)
    pm.setDevicePixelRatio(ratio)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    pen = QPen(QColor(color))
    pen.setWidthF(1.2)
    p.setPen(pen)
    p.drawRoundedRect(QRectF(0.9, 3.2, size - 1.8, size - 6.4), 2.2, 2.2)
    # 两排"键帽"小点 + 空格键短横
    dot = QColor(color)
    p.setPen(Qt.NoPen)
    p.setBrush(dot)
    for row_y in (size * 0.40, size * 0.56):
        for i in range(5):
            cx = 3.4 + i * 2.3
            p.drawEllipse(QPointF(cx, row_y), 0.7, 0.7)
    p.drawRoundedRect(QRectF(size * 0.34, size * 0.70, size * 0.32, 1.2), 0.6, 0.6)
    p.end()
    return QIcon(pm)


class VirtualKeyboard(QFrame):
    """浮动键盘面板。点选主键后发出 keyPicked(label) 并自动关闭。"""

    keyPicked = Signal(str)
    cleared = Signal()

    def __init__(self, parent=None, title="选择按键"):
        super().__init__(parent, Qt.Popup | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowTitle(title)
        self._title = title
        self._mods = []          # 当前点亮的修饰键（有序，按 MOD_ORDER）
        self._mod_buttons = []   # [(button, mod_name)]
        self._anchor = None
        self._build_ui()

    # ---------------------------------------------------- 构建
    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)  # 给阴影留出边距
        outer.setSpacing(0)

        card = QFrame()
        card.setObjectName("BoardCard")
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(28)
        shadow.setOffset(0, 8)
        shadow.setColor(QColor(15, 23, 42, 60))
        card.setGraphicsEffect(shadow)
        outer.addWidget(card)

        lay = QVBoxLayout(card)
        lay.setContentsMargins(PAD, PAD - 2, PAD, PAD - 2)
        lay.setSpacing(10)

        # ---- 标题行 + 当前组合预览
        head = QHBoxLayout()
        head.setSpacing(10)
        cap = QLabel(self._title)
        cap.setObjectName("BoardTitle")
        head.addWidget(cap)
        head.addStretch(1)
        self.preview = QLabel("请点选一个主键")
        self.preview.setObjectName("BoardPreview")
        head.addWidget(self.preview)
        lay.addLayout(head)

        # ---- 主键区
        board = QWidget()
        rows_box = QVBoxLayout(board)
        rows_box.setContentsMargins(0, 0, 0, 0)
        rows_box.setSpacing(GAP)
        for row in main_rows():
            rows_box.addLayout(self._build_row(row))
        lay.addWidget(board)

        # ---- 额外键区
        extra = QGridLayout()
        extra.setContentsMargins(0, 0, 0, 0)
        extra.setHorizontalSpacing(GAP)
        extra.setVerticalSpacing(GAP)
        for r, (texts, vks) in enumerate(zip(_EXTRA_KEYS, _EXTRA_VK)):
            for c, (text, vk) in enumerate(zip(texts, vks)):
                btn = self._make_key_button(text, "BoardChip")
                btn.setFixedHeight(CHIP_H)
                btn.clicked.connect(lambda _=False, v=vk: self._pick(v))
                extra.addWidget(btn, r, c)
            extra.setColumnStretch(r, 1)
        for c in range(7):
            extra.setColumnStretch(c, 1)
        lay.addLayout(extra)

        # ---- 底部说明与操作
        foot = QHBoxLayout()
        foot.setSpacing(8)
        tip = QLabel("先点 Ctrl / Alt / Shift / Win（可叠加），再点主键即完成")
        tip.setObjectName("BoardHint")
        foot.addWidget(tip)
        foot.addStretch(1)
        btn_clear = QPushButton("清除绑定")
        btn_clear.setObjectName("BoardGhost")
        btn_clear.setCursor(Qt.PointingHandCursor)
        btn_clear.setFixedHeight(28)
        btn_clear.clicked.connect(self._on_clear)
        btn_cancel = QPushButton("取消")
        btn_cancel.setObjectName("BoardGhost")
        btn_cancel.setCursor(Qt.PointingHandCursor)
        btn_cancel.setFixedHeight(28)
        btn_cancel.clicked.connect(self.close)
        foot.addWidget(btn_clear)
        foot.addWidget(btn_cancel)
        lay.addLayout(foot)

        self.setStyleSheet(_STYLE % {
            "card": theme.UI_CARD,
            "border": theme.UI_BORDER,
            "text": theme.UI_TEXT,
            "sub": theme.UI_SUB,
            "accent": theme.UI_ACCENT,
        })

    def _build_row(self, row):
        box = QHBoxLayout()
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(GAP)
        for spec in row:
            if "spacer" in spec:
                box.addSpacing(unit_width(spec["spacer"]))
                continue
            text, vk, kind = spec["text"], spec["vk"], spec["kind"]
            btn = self._make_key_button(text, "BoardKey")
            btn.setFixedSize(unit_width(spec["units"]), KEY_H)
            if kind == "mod":
                mod = MOD_BY_VK[vk]
                btn.setCheckable(True)
                btn.setProperty("modkey", "true")
                btn.clicked.connect(lambda _=False, m=mod: self._toggle_mod(m))
                self._mod_buttons.append((btn, mod))
                btn.setToolTip("点亮后与主键组合，例如 %s+Q" % text)
            else:
                btn.clicked.connect(lambda _=False, v=vk: self._pick(v))
            box.addWidget(btn)
        return box

    def _make_key_button(self, text, style_name):
        btn = QPushButton(text)
        btn.setObjectName(style_name)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setFocusPolicy(Qt.NoFocus)  # 焦点留在面板上，物理键盘事件才收得到
        return btn

    # ---------------------------------------------------- 交互
    def _toggle_mod(self, mod):
        if mod in self._mods:
            self._mods.remove(mod)
        else:
            self._mods.append(mod)
        # 统一按 MOD_ORDER 排序，标签顺序才对（Win+Ctrl+Alt+Shift）
        self._mods = [m for m in keymod.MOD_ORDER if m in self._mods]
        self._refresh()

    def _refresh(self):
        for btn, mod in self._mod_buttons:
            btn.setChecked(mod in self._mods)
        if self._mods:
            parts = [keymod.MOD_LABEL[m] for m in keymod.MOD_ORDER if m in self._mods]
            self.preview.setText(" + ".join(parts + ["?"]))
        else:
            self.preview.setText("请点选一个主键")

    def _pick(self, vk):
        label = keymod.make_label(self._mods, vk)
        if not label:
            return
        self.keyPicked.emit(label)
        self.close()

    def _on_clear(self):
        self.cleared.emit()
        self.close()

    # ---------------------------------------------------- 显示位置
    def show_near(self, anchor):
        """贴在 anchor 控件下方展开；放不下就翻到上方，并夹在屏幕内。"""
        self._anchor = anchor
        self._mods = []
        self._refresh()
        self.adjustSize()

        origin = anchor.mapToGlobal(QPoint(0, 0))
        w = self.sizeHint().width()
        h = self.sizeHint().height()

        screen = QApplication.screenAt(origin) or QApplication.primaryScreen()
        avail = screen.availableGeometry()

        x = origin.x() - 8
        y = origin.y() + anchor.height() + 6
        if y + h > avail.bottom() - 6:
            y = origin.y() - h - 6
        x = max(avail.left() + 6, min(x, avail.right() - w - 6))
        y = max(avail.top() + 6, min(y, avail.bottom() - h - 6))
        self.move(x, y)
        self.show()
        self.raise_()
        self.activateWindow()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.close()
            event.accept()
            return
        # 面板打开时也允许直接按物理键盘，省得来回点
        label = keymod.label_from_qt(event.key(), event.modifiers())
        if label:
            mods, vk = keymod.parse_label(label)
            if vk is not None:
                merged = list(dict.fromkeys(list(self._mods) + list(mods or [])))
                self.keyPicked.emit(keymod.make_label(merged, vk))
                self.close()
                event.accept()
                return
        super().keyPressEvent(event)

    def hideEvent(self, event):
        self._mods = []
        self._refresh()
        super().hideEvent(event)


_STYLE = """
#BoardCard {
    background: %(card)s;
    border: 1px solid %(border)s;
    border-radius: 14px;
}
#BoardTitle { color: %(text)s; font-size: 13px; font-weight: 600; }
#BoardPreview {
    color: %(accent)s;
    font-size: 13px;
    font-weight: 700;
    letter-spacing: 0.6px;
}
#BoardHint { color: %(sub)s; font-size: 11px; }
QPushButton#BoardKey {
    background: #F7F9FD;
    border: 1px solid #E1E7F2;
    border-radius: 7px;
    color: %(text)s;
    padding: 0px 2px;
    font-size: 12px;
}
QPushButton#BoardKey:hover { background: #EAF1FE; border-color: #B9CDF2; }
QPushButton#BoardKey:pressed { background: #DCE8FF; }
QPushButton#BoardKey[modkey="true"] { color: %(sub)s; }
QPushButton#BoardKey[modkey="true"]:checked {
    background: %(accent)s;
    border-color: %(accent)s;
    color: #FFFFFF;
    font-weight: 700;
}
QPushButton#BoardChip {
    background: #FAFBFE;
    border: 1px solid #E5EAF4;
    border-radius: 7px;
    color: %(text)s;
    padding: 0px 2px;
    font-size: 12px;
}
QPushButton#BoardChip:hover { background: #EAF1FE; border-color: #B9CDF2; }
QPushButton#BoardGhost {
    background: transparent;
    border: 1px solid %(border)s;
    border-radius: 8px;
    color: %(sub)s;
    padding: 2px 12px;
    font-size: 12px;
}
QPushButton#BoardGhost:hover { background: #EEF2FA; color: %(text)s; }
"""
