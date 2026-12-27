import math
import os
import re
import struct
import tempfile
import zlib
from typing import Optional

from PyQt5.QtCore import QEvent, QObject, Qt
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QApplication,
    QFrame,
    QLabel,
    QListWidget,
    QTableWidget,
    QWidget,
)

# ==========================================
# 藝廊畫冊極簡工作室色票 (Editorial Obsidian Gallery)
# 零藍偏電競感 · 純粹中性炭墨 · 0px 俐落直角 · 1px 極細石紋框線 · 低飽和莫蘭迪微點綴
# ==========================================
BG_SIDEBAR = "#131518"
BG_BASE = "#17191d"
BG_MANTLE = "#1e2025"
BG_ELEVATED = "#262930"
BG_CRUST = "#121417"
SURFACE_0 = "#23262d"
SURFACE_1 = "#2d313a"
BORDER_SUBTLE = "#2b2f36"
BORDER_STRONG = "#40454f"

TEXT_PRIMARY = "#ecebe8"
TEXT_SUB = "#a8a6a1"
TEXT_MUTED = "#76746f"

ACCENT_BLUE = "#9fb0c4"      # 霧灰藍
ACCENT_LAVENDER = "#c4bfb8"  # 暖石白
ACCENT_PURPLE = "#b8a3b4"    # 枯藕紫
ACCENT_TWITCH = "#b39eb8"    # 灰丁香
ACCENT_GREEN = "#90b09b"     # 灰松綠
ACCENT_YELLOW = "#cbb899"    # 香檳沙金
ACCENT_RED = "#b8828b"       # 枯玫瑰紅
ACCENT_CYAN = "#98b3ba"      # 冷青灰

BTN_PRIMARY = "#272b33"
BTN_PRIMARY_HOVER = "#323742"
BTN_GREEN = "#212b26"
BTN_GREEN_HOVER = "#2a3831"
BTN_DANGER = "#302327"
BTN_DANGER_HOVER = "#3d2c31"
BTN_ORANGE = "#302a22"
BTN_STOP = "#332226"

# 藝廊建築感按鈕組（0px 直角 · 1px 細線 · 克制低飽和 · 細字質感）
PRIMARY_BTN_STYLE = """
QPushButton {
    background-color: #252930;
    color: #ecebe8;
    border: 1px solid #49505c;
    border-radius: 0px;
    padding: 7px 14px;
    font-weight: 500;
}
QPushButton:hover { background-color: #30353f; border-color: #8a95a6; color: #ffffff; }
QPushButton:pressed { background-color: #1d2026; }
"""

SUCCESS_BTN_STYLE = """
QPushButton {
    background-color: #1f2924;
    color: #d6e4db;
    border: 1px solid #3f574a;
    border-radius: 0px;
    padding: 7px 14px;
    font-weight: 500;
}
QPushButton:hover { background-color: #28362f; border-color: #6f9480; color: #eef7f1; }
QPushButton:pressed { background-color: #18211d; }
"""

DANGER_BTN_STYLE = """
QPushButton {
    background-color: #2d2125;
    color: #e6d1d6;
    border: 1px solid #5c3f47;
    border-radius: 0px;
    padding: 6px 12px;
    font-weight: 500;
}
QPushButton:hover { background-color: #3b2a2f; border-color: #9c717a; color: #faf0f2; }
QPushButton:pressed { background-color: #23191c; }
QPushButton:disabled { background-color: #121417; color: #76746f; border-color: #2b2f36; }
"""

STOP_BTN_STYLE = """
QPushButton {
    background-color: #302226;
    color: #edd6da;
    border: 1px solid #6b454e;
    border-radius: 0px;
    padding: 7px 14px;
    font-weight: 500;
}
QPushButton:hover { background-color: #3f2c31; border-color: #b8828b; color: #fff0f3; }
QPushButton:pressed { background-color: #24191c; }
"""

PURPLE_BTN_STYLE = """
QPushButton {
    background-color: #28242c;
    color: #e3dce6;
    border: 1px solid #524759;
    border-radius: 0px;
    padding: 7px 14px;
    font-weight: 500;
}
QPushButton:hover { background-color: #342f3a; border-color: #8f7c99; color: #f7f3f9; }
QPushButton:pressed { background-color: #201d24; }
"""

AMBER_BTN_STYLE = """
QPushButton {
    background-color: #2b2721;
    color: #e8dfd2;
    border: 1px solid #5c5040;
    border-radius: 0px;
    padding: 7px 14px;
    font-weight: 500;
}
QPushButton:hover { background-color: #38322a; border-color: #a69274; color: #faf5ed; }
QPushButton:pressed { background-color: #211e19; }
"""

CYAN_BTN_STYLE = """
QPushButton {
    background-color: #20282c;
    color: #d9e5e8;
    border: 1px solid #3f5259;
    border-radius: 0px;
    padding: 7px 14px;
    font-weight: 500;
}
QPushButton:hover { background-color: #29343a; border-color: #74929c; color: #eff7fa; }
QPushButton:pressed { background-color: #192024; }
"""

def _write_minimal_rgba_png(path: str, width: int, height: int, rgba_bytes: bytes) -> None:
    """純 Python 寫出 32-bit RGBA PNG（零外部依賴、不需 QApplication，適用任何打包環境）。"""
    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    raw = bytearray()
    stride = width * 4
    for y in range(height):
        raw.append(0)
        raw.extend(rgba_bytes[y * stride : (y + 1) * stride])
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + _chunk(b"IEND", b"")
    )
    tmp_path = f"{path}.tmp.{os.getpid()}"
    with open(tmp_path, "wb") as f:
        f.write(png)
    os.replace(tmp_path, path)


def _rasterize_polyline_png(path: str, size: int, segments, stroke_w: float, rgb: tuple) -> None:
    """以 4x 超取樣繪製抗鋸齒極簡細線向量圖示（供 SpinBox／ComboBox 箭頭與 CheckBox 勾選使用）。"""
    half_w = stroke_w * 0.5
    r_c, g_c, b_c = rgb
    buf = bytearray(size * size * 4)
    offsets = (0.125, 0.375, 0.625, 0.875)
    for py in range(size):
        for px in range(size):
            hits = 0
            for oy in offsets:
                sy = py + oy
                for ox in offsets:
                    sx = px + ox
                    best = 1e9
                    for x1, y1, x2, y2 in segments:
                        dx = x2 - x1
                        dy = y2 - y1
                        l2 = dx * dx + dy * dy
                        t = 0.0 if l2 <= 1e-9 else max(0.0, min(1.0, ((sx - x1) * dx + (sy - y1) * dy) / l2))
                        cx = x1 + t * dx
                        cy = y1 + t * dy
                        d = math.hypot(sx - cx, sy - cy)
                        if d < best:
                            best = d
                    if best <= half_w:
                        hits += 1
            if hits:
                idx = (py * size + px) * 4
                buf[idx] = r_c
                buf[idx + 1] = g_c
                buf[idx + 2] = b_c
                buf[idx + 3] = int(round(255 * hits / 16.0))
    _write_minimal_rgba_png(path, size, size, bytes(buf))


def _ensure_ui_glyph_paths() -> dict:
    """於系統暫存資料夾快取極細抗鋸齒 UI 箭頭與勾選圖示（自動支援深／淺主題切換）。"""
    base_dir = os.path.join(tempfile.gettempdir(), "ytsc_ui_glyphs_v3")
    try:
        os.makedirs(base_dir, exist_ok=True)
    except Exception:
        base_dir = tempfile.gettempdir()

    specs = {
        "chev_up_dark": ([(5.0, 15.0, 12.0, 8.2), (12.0, 8.2, 19.0, 15.0)], 2.5, (164, 170, 180)),
        "chev_down_dark": ([(5.0, 9.0, 12.0, 15.8), (12.0, 15.8, 19.0, 9.0)], 2.5, (164, 170, 180)),
        "chev_up_light": ([(5.0, 15.0, 12.0, 8.2), (12.0, 8.2, 19.0, 15.0)], 2.5, (92, 90, 84)),
        "chev_down_light": ([(5.0, 9.0, 12.0, 15.8), (12.0, 15.8, 19.0, 9.0)], 2.5, (92, 90, 84)),
        "check_dark": ([(5.0, 12.4, 10.0, 17.4), (10.0, 17.4, 19.0, 7.2)], 2.8, (23, 25, 29)),
        "check_light": ([(5.0, 12.4, 10.0, 17.4), (10.0, 17.4, 19.0, 7.2)], 2.8, (255, 255, 255)),
    }
    urls = {}
    for name, (segs, sw, rgb) in specs.items():
        p = os.path.join(base_dir, f"{name}.png")
        if not os.path.exists(p) or os.path.getsize(p) < 60:
            try:
                _rasterize_polyline_png(p, 24, segs, sw, rgb)
            except Exception:
                pass
        urls[name] = p.replace("\\", "/")
    return urls


_UI_GLYPHS = _ensure_ui_glyph_paths()

MAIN_STYLESHEET = f"""
* {{
    outline: 0;
}}
QWidget {{
    background-color: {BG_BASE};
    color: {TEXT_PRIMARY};
    font-family: "Segoe UI", "Microsoft JhengHei UI", "微軟正黑體", sans-serif;
    font-size: 13px;
}}
QGroupBox {{
    border: 1px solid {BORDER_SUBTLE};
    border-radius: 0px;
    margin-top: 20px;
    padding-top: 8px;
    background-color: {BG_MANTLE};
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 12px;
    padding: 0 8px;
    color: {TEXT_PRIMARY};
    font-weight: 500;
    font-size: 12px;
}}
QPushButton {{
    background-color: {SURFACE_0};
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER_STRONG};
    border-radius: 0px;
    padding: 6px 14px;
    font-weight: 500;
}}
QPushButton:hover {{
    background-color: {SURFACE_1};
    border-color: #7d7b76;
    color: #ffffff;
}}
QPushButton:pressed {{
    background-color: #1c1f24;
    color: {TEXT_PRIMARY};
}}
QPushButton:disabled {{
    background-color: {BG_CRUST};
    color: {TEXT_MUTED};
    border-color: {BORDER_SUBTLE};
}}
QLineEdit, QSpinBox, QDoubleSpinBox, QDateEdit, QComboBox, QTextEdit, QListWidget {{
    background-color: {BG_CRUST};
    border: 1px solid {BORDER_SUBTLE};
    border-radius: 0px;
    padding: 5px 10px;
    color: {TEXT_PRIMARY};
    selection-background-color: #3a3f4a;
    selection-color: #ffffff;
}}
QSpinBox, QDoubleSpinBox {{
    padding: 3px 6px 3px 8px;
}}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QDateEdit:focus, QComboBox:focus, QTextEdit:focus {{
    border: 1px solid {TEXT_SUB};
    background-color: #14161a;
}}
QSpinBox::up-button, QDoubleSpinBox::up-button {{
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 19px;
    border: none;
    border-left: 1px solid {BORDER_SUBTLE};
    border-bottom: 1px solid {BORDER_SUBTLE};
    background: transparent;
}}
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 19px;
    border: none;
    border-left: 1px solid {BORDER_SUBTLE};
    background: transparent;
}}
QSpinBox::up-button:hover, QSpinBox::down-button:hover,
QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover {{
    background-color: {SURFACE_0};
}}
QSpinBox::up-button:pressed, QSpinBox::down-button:pressed,
QDoubleSpinBox::up-button:pressed, QDoubleSpinBox::down-button:pressed {{
    background-color: {SURFACE_1};
}}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    image: url("{_UI_GLYPHS['chev_up_dark']}");
    width: 9px;
    height: 9px;
}}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    image: url("{_UI_GLYPHS['chev_down_dark']}");
    width: 9px;
    height: 9px;
}}
QComboBox::drop-down, QDateEdit::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: top right;
    border: none;
    width: 24px;
}}
QComboBox::down-arrow, QDateEdit::down-arrow {{
    image: url("{_UI_GLYPHS['chev_down_dark']}");
    width: 10px;
    height: 10px;
    border: none;
    margin-right: 4px;
}}
QComboBox QAbstractItemView {{
    background-color: {BG_MANTLE};
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER_STRONG};
    border-radius: 0px;
    selection-background-color: {SURFACE_1};
    selection-color: #ffffff;
    outline: 0;
    padding: 3px;
}}
QCalendarWidget QWidget {{
    background-color: {BG_MANTLE};
    color: {TEXT_PRIMARY};
}}
QCalendarWidget QAbstractItemView {{
    background-color: {BG_BASE};
    color: {TEXT_PRIMARY};
    selection-background-color: {SURFACE_1};
    selection-color: #ffffff;
}}
QListWidget {{
    outline: 0;
    padding: 4px;
}}
QListWidget::item {{
    padding: 6px 8px;
    border-radius: 0px;
    margin: 1px 0;
}}
QListWidget::item:hover {{
    background-color: {BG_ELEVATED};
}}
QListWidget::item:selected {{
    background-color: {SURFACE_1};
    color: #ffffff;
}}
QTableWidget {{
    background-color: {BG_MANTLE};
    alternate-background-color: #1a1c21;
    border: 1px solid {BORDER_SUBTLE};
    border-radius: 0px;
    gridline-color: #252830;
    color: {TEXT_PRIMARY};
    outline: 0;
}}
QHeaderView::section {{
    background-color: {BG_CRUST};
    color: {TEXT_SUB};
    font-weight: 500;
    padding: 8px 6px;
    border: none;
    border-bottom: 1px solid {BORDER_SUBTLE};
    border-right: 1px solid #22252c;
    font-size: 12px;
}}
QTableWidget::item {{
    padding: 6px 8px;
    border: none;
}}
QTableWidget::item:selected {{
    background-color: {SURFACE_1};
    color: #ffffff;
}}
QCheckBox {{
    spacing: 7px;
    color: {TEXT_PRIMARY};
    background: transparent;
}}
QCheckBox::indicator {{
    width: 14px;
    height: 14px;
    border-radius: 0px;
    border: 1px solid {BORDER_STRONG};
    background-color: {BG_CRUST};
}}
QCheckBox::indicator:hover {{
    border-color: #8c95a6;
}}
QCheckBox::indicator:checked {{
    background-color: #cfd4dc;
    border-color: #cfd4dc;
    image: url("{_UI_GLYPHS['check_dark']}");
}}
QSlider {{
    background: transparent;
}}
QSlider::groove:horizontal {{
    border: none;
    height: 2px;
    background: {SURFACE_1};
    border-radius: 0px;
}}
QSlider::sub-page:horizontal {{
    background: #9da6b5;
    border-radius: 0px;
}}
QSlider::handle:horizontal {{
    background: {BG_MANTLE};
    border: 2px solid #d8dce3;
    width: 8px;
    height: 8px;
    margin: -5px 0;
    border-radius: 6px;
}}
QSlider::handle:horizontal:hover {{
    background: #ffffff;
    border-color: #ffffff;
}}
QScrollArea {{
    border: none;
    background-color: transparent;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 6px;
    margin: 2px 0;
}}
QScrollBar::handle:vertical {{
    background: {SURFACE_1};
    min-height: 28px;
    border-radius: 0px;
}}
QScrollBar::handle:vertical:hover {{
    background: {TEXT_MUTED};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: none;
    height: 0px;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 6px;
    margin: 0 2px;
}}
QScrollBar::handle:horizontal {{
    background: {SURFACE_1};
    min-width: 28px;
    border-radius: 0px;
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: none;
    width: 0px;
}}
QSplitter::handle {{
    background-color: transparent;
    width: 6px;
    height: 6px;
}}
QTabWidget::pane {{
    border: 1px solid {BORDER_SUBTLE};
    border-radius: 0px;
    background-color: {BG_BASE};
}}
QTabBar::tab {{
    background: {BG_CRUST};
    color: {TEXT_SUB};
    padding: 8px 16px;
    border: 1px solid {BORDER_SUBTLE};
    border-bottom: none;
    border-radius: 0px;
    margin-right: 2px;
    font-weight: 500;
    font-size: 12px;
}}
QTabBar::tab:selected {{
    background: {BG_MANTLE};
    color: {TEXT_PRIMARY};
    border-top: 2px solid {TEXT_PRIMARY};
}}
QTabBar::tab:hover:!selected {{
    background: {BG_ELEVATED};
    color: {TEXT_PRIMARY};
}}
QMenu {{
    background-color: {BG_MANTLE};
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER_STRONG};
    border-radius: 0px;
    padding: 4px 0;
}}
QMenu::item {{
    padding: 6px 18px;
}}
QMenu::item:selected {{
    background-color: {SURFACE_1};
    color: #ffffff;
}}
QMenu::separator {{
    height: 1px;
    background: {BORDER_SUBTLE};
    margin: 4px 8px;
}}
QToolTip {{
    background-color: {BG_CRUST};
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER_STRONG};
    border-radius: 0px;
    padding: 4px 8px;
    font-size: 12px;
}}
"""

SIDEBAR_STYLE = f"""
QFrame#AppSidebar {{
    background-color: {BG_SIDEBAR};
    border-right: 1px solid {BORDER_SUBTLE};
}}
QPushButton[nav="true"] {{
    background-color: transparent;
    color: {TEXT_SUB};
    border: none;
    border-left: 2px solid transparent;
    border-radius: 0px;
    padding: 11px 14px;
    text-align: left;
    font-size: 13px;
    font-weight: 500;
}}
QPushButton[nav="true"]:hover {{
    background-color: {BG_MANTLE};
    color: {TEXT_PRIMARY};
}}
QPushButton[nav="true"][active="true"] {{
    background-color: {BG_ELEVATED};
    border-left: 2px solid transparent;
    color: #ffffff;
}}
"""

TOP_TAB_STYLE = f"""
QTabWidget::pane {{ border: none; background-color: {BG_BASE}; }}
QTabBar::tab {{
    background: {BG_CRUST};
    color: {TEXT_SUB};
    padding: 9px 20px;
    border: 1px solid {BORDER_SUBTLE};
    border-bottom: none;
    border-radius: 0px;
    margin-right: 2px;
    font-weight: 500;
    font-size: 12px;
}}
QTabBar::tab:selected {{
    background: {BG_MANTLE};
    color: {TEXT_PRIMARY};
    border-top: 2px solid {TEXT_PRIMARY};
}}
QTabBar::tab:hover:!selected {{
    background: {BG_ELEVATED};
    color: {TEXT_PRIMARY};
}}
"""

SUB_TAB_STYLE = f"""
QTabWidget::pane {{
    border: 1px solid {BORDER_SUBTLE};
    border-radius: 0px;
    background-color: {BG_MANTLE};
}}
QTabBar::tab {{
    background: {BG_CRUST};
    color: {TEXT_SUB};
    padding: 8px 16px;
    border: 1px solid {BORDER_SUBTLE};
    border-bottom: none;
    border-radius: 0px;
    margin-right: 2px;
    font-weight: 500;
    font-size: 12px;
}}
QTabBar::tab:selected {{
    background: {BG_ELEVATED};
    color: {TEXT_PRIMARY};
    border-top: 2px solid {TEXT_PRIMARY};
}}
QTabBar::tab:hover:!selected {{
    background: {BG_MANTLE};
    color: {TEXT_PRIMARY};
}}
"""

CARD_FRAME_STYLE = f"""
QFrame {{
    background-color: {BG_MANTLE};
    border: 1px solid {BORDER_SUBTLE};
    border-radius: 0px;
}}
QLabel {{ background: transparent; border: none; }}
"""


def make_card_frame() -> QFrame:
    frame = QFrame()
    frame.setStyleSheet(CARD_FRAME_STYLE)
    return frame


# ==========================================
# 全域深色（藝廊炭墨）↔ 淺色（畫冊象牙紙）無損即時切換引擎 (v0.9)
# - 每個元件首次切換時自動備份原始深色樣式，深↔淺往返 100% 無損可逆
# - 自動跳過所有 OBS 透明懸浮視窗（OBS 外觀維持由「全域風格同步」獨立控制）
# - 透過全域事件過濾器自動涵蓋動態新建的彈窗、選單與狀態切換按鈕
# ==========================================
_CURRENT_UI_THEME: str = "dark"
_APPLYING_THEME: bool = False
_AUTO_THEME_FILTER: Optional[QObject] = None

_OBS_OVERLAY_CLASS_NAMES = frozenset({
    "OBSWaterfallWindow",
    "OBSAlertWindow",
    "OBSProgressBarWindow",
    "OBSKeywordCounterWindow",
    "OBSLiveChatWindow",
    "OBSInteractiveOverlayWindow",
    "OBSLyricsWindow",
    "OBSSetlistWindow",
    "OBSCheckinOverlayWindow",
    "OBSWheelOverlayWindow",
    "OBSVibeSeismographWindow",
    "OBSTerrariumWindow",
    "OBSRaidAuctionWindow",
    "OBSLightstickSeaWindow",
    "OBSTimeCapsuleWindow",
    "OBSPostcardWindow",
    "OBSFortuneWindow",
    "StreamerMonitorChatWindow",
    "LyricsAnimPreviewPopup",
})

# 深色樣式專用 hex → 淺色畫冊象牙紙對照表（全小寫精準比對）
_DARK_TO_LIGHT_HEX = {
    # 主底面與側欄
    "#131518": "#ebe8e1",  # BG_SIDEBAR
    "#17191d": "#f4f2ec",  # BG_BASE
    "#1e2025": "#ffffff",  # BG_MANTLE (藝廊卡片)
    "#262930": "#e8e5dd",  # BG_ELEVATED
    "#121417": "#ebe8e0",  # BG_CRUST (輸入框 / 表頭)
    "#23262d": "#efede7",  # SURFACE_0 (一般按鈕)
    "#2d313a": "#e2dfd6",  # SURFACE_1 (按鈕懸停 / 選取列)
    "#14161a": "#ffffff",  # Input focus bg
    "#16181c": "#f7f5f0",
    "#1a1c21": "#f7f5f0",  # Table alternate row
    "#1c1f24": "#dcd8ce",  # Button pressed
    "#1d2026": "#dcd8ce",
    "#1d2130": "#e5e1d8",  # Table row hairline
    "#252d44": "#dde5f2",  # Audience table selected row (soft gallery slate-blue)
    "#22252c": "#dad6cc",
    "#24272e": "#f2efe7",
    "#252830": "#e5e2d9",
    "#25293b": "#e6e2d8",
    "#232738": "#e6e2d8",
    "#161a27": "#f2efe7",
    "#171a28": "#f7f5f0",  # Revenue session detail log panel bg
    "#1c2030": "#ebe8e0",  # InfoHelpButton & chip bg
    "#29334d": "#dde5f2",  # InfoHelpButton hover bg
    "#2a3147": "#d6d2c8",  # InfoHelpDialog frame border
    "#2f3750": "#c7c2b6",  # InfoHelpDialog chip border
    "#353d56": "#b8b3a8",  # InfoHelpButton border
    "#364869": "#cfd9e6",  # InfoHelpDialog ok hover
    "#4f5b7a": "#b8b3a8",  # Revenue calendar frame border
    "#5b74a3": "#5a7494",
    "#3a4d73": "#8fa8cc",  # SC editor var chip border (blue)
    "#302819": "#f4ede0",  # SC editor var chip bg (amber)
    "#5c4a2b": "#c7b085",  # SC editor var chip border (amber)
    "#192d25": "#e3f0e8",  # SC editor var chip bg (green)
    "#2f5747": "#89b29a",  # SC editor var chip border (green)
    "#292138": "#eee7f5",  # SC editor var chip bg (purple)
    "#4d3d6b": "#b8a4d4",  # SC editor var chip border (purple)
    "#1f2b24": "#e3f0e8",  # flash_button_success bg
    "#496656": "#89b29a",  # flash_button_success border
    "#c8decf": "#1e5938",  # flash_button_success fg
    "#242a3d": "#d6d2c8",  # Separator line
    "#3c424d": "#b8b3a8",  # Avatar border
    "#44557a": "#5a7494",  # Button hover border
    "#2c4f41": "#89b29a",  # Revenue status border
    "#343942": "#dad6cd",
    "#3a3f4a": "#d5d1c7",
    "#212b40": "#e2eaf4",
    "#2f354c": "#d9e1ed",
    "#2f4066": "#dde5f2",
    "#2c3b57": "#dde5f2",
    "#32384f": "#e2dfd6",
    "#445980": "#8fa2ba",
    "#4b515e": "#969084",
    "#3a4566": "#969084",
    "#425882": "#8fa2ba",
    "#132920": "#e3f0e8",
    "#172b23": "#e3f0e8",
    "#1a2620": "#e3f0e8",
    "#2c5443": "#89b29a",
    "#436352": "#89b29a",
    "#071a0e": "#e6f2ea",
    "#221d14": "#f7f1e3",  # Donation message card bg in viewer timeline
    "#231e15": "#f7f1e3",  # Revenue donation row bg
    "#1c1e24": "#f7f5f0",  # Revenue strip bg
    # 框線
    "#2b2f36": "#d6d2c8",  # BORDER_SUBTLE
    "#40454f": "#b8b3a8",  # BORDER_STRONG
    "#7d7b76": "#8f8b82",
    # 主按鈕／綠／紅／紫／琥珀／青按鈕底色與框線（統一採用高對比淺色畫冊紙面，附加額外 padding 樣式時也絕不黑底黑字）
    "#252930": "#dfe5ee",  # Primary btn light gallery slate
    "#30353f": "#cfd9e6",
    "#49505c": "#8fa2ba",
    "#8a95a6": "#5a7494",
    "#2c1d22": "#f5e6e9",  # Home YT badge bg
    "#2a1e25": "#f5e6e9",  # Home YT tag pill bg
    "#4a303d": "#d4a5b0",  # Home YT tag pill border
    "#281f33": "#eee7f5",  # Home TW badge bg
    "#262038": "#eee7f5",  # Home TW tag pill bg
    "#433763": "#b8a4d4",  # Home TW tag pill border
    "#1f2924": "#e5f0e9",  # Success btn
    "#28362f": "#d5e7dc",
    "#18211d": "#c8dfd1",
    "#3f574a": "#89b29a",
    "#6f9480": "#4d8566",
    "#d6e4db": "#214f35",
    "#eef7f1": "#173d27",
    "#2d2125": "#f5e6e9",  # Danger btn
    "#3b2a2f": "#ecd5da",
    "#23191c": "#e2c5cb",
    "#5c3f47": "#c98d99",
    "#9c717a": "#a35867",
    "#e6d1d6": "#7d2e3d",
    "#faf0f2": "#611f2c",
    "#302226": "#f5e6e9",  # Stop btn
    "#3f2c31": "#ecd5da",
    "#24191c": "#e2c5cb",
    "#6b454e": "#c98d99",
    "#edd6da": "#7d2e3d",
    "#fff0f3": "#611f2c",
    "#28242c": "#eee8f3",  # Purple btn
    "#342f3a": "#e2d8ea",
    "#201d24": "#d5c7e0",
    "#524759": "#b29cc2",
    "#8f7c99": "#7f6394",
    "#e3dce6": "#523a66",
    "#f7f3f9": "#3d284f",
    "#2b2721": "#f4eee2",  # Amber btn
    "#38322a": "#ebe1ce",
    "#211e19": "#e0d3ba",
    "#5c5040": "#c7b085",
    "#a69274": "#947643",
    "#e8dfd2": "#6b4e1e",
    "#faf5ed": "#4f3812",
    "#20282c": "#e4eff2",  # Cyan btn
    "#29343a": "#d3e4e9",
    "#192024": "#c4dae0",
    "#3f5259": "#8ab0bb",
    "#74929c": "#4c7d8a",
    "#d9e5e8": "#24505c",
    "#eff7fa": "#193c46",
    # 文字與低飽和莫蘭迪強調色（淺底需加深維持高對比）
    "#ecebe8": "#1b1d22",
    "#a8a6a1": "#55534d",
    "#a3a19c": "#5c5953",
    "#76746f": "#7d7a72",
    "#c8b9a6": "#7c6852",
    "#cfd4dc": "#3c4452",
    "#9da6b5": "#556070",
    "#d8dce3": "#3c4452",
    "#8c95a6": "#5c6676",
    "#c4bfb8": "#57544e",
    "#9fb0c4": "#3a5e82",
    "#9cb8f0": "#2f5c94",
    "#9bb7f7": "#2f5c94",
    "#7aa2f7": "#2b5996",
    "#89b4fa": "#2b5996",
    "#90b09b": "#2e6b48",
    "#7eb898": "#2b6e49",
    "#8fd4ae": "#266e47",
    "#cbb899": "#85652a",
    "#c9b37d": "#85652a",
    "#c9a679": "#8a6229",
    "#e8cf94": "#825f1e",
    "#b8828b": "#993e4e",
    "#c98590": "#993e4e",
    "#e3a3b1": "#993e4e",
    "#b8a3b4": "#694d7a",
    "#b39eb8": "#694d7a",
    "#c7b3eb": "#64448f",
    "#a491c9": "#64448f",
    "#98b3ba": "#2b6470",
    "#a6bfc4": "#2b6470",
    "#92cde6": "#266378",
    "#d6deeb": "#23262d",
    "#e2e8f0": "#23262d",
    "#e5ebf7": "#1b1d22",
    "#cfd8e8": "#2a2e38",
    "#ccd6e6": "#2a2e38",
    "#dce4f2": "#1b1d22",
    "#dce5f5": "#1b1d22",
    "#eef3fc": "#1b1d22",
    "#edf3ff": "#1b1d22",
    "#e4ecff": "#1b1d22",
    "#e6eefc": "#1b1d22",
    "#f1f5f9": "#1b1d22",
    "#c4d8ff": "#2b5996",
    "#dce7ff": "#2b5996",
    "#a8c4f5": "#2b5996",
    "#b8d4c2": "#1f5939",
    "#fbbf24": "#8f5e0c",
    "#a3b1cc": "#555b66",
    "#9ba8c4": "#5b6270",
    "#a8bfe8": "#2b5996",
    "#8a98b5": "#5c6270",
    "#94a3b8": "#5c626e",
    "#7d8ba8": "#606b7d",
    "#7c88a3": "#677080",
    "#66738e": "#707885",
    "#5e6a85": "#6c7585",
    "#c8c6c2": "#3a3d45",
    "#3c414d": "#c7c3b8",
    "#b8b6b0": "#4a4843",  # LabeledSliderWidget label
    "#8c9ab5": "#5c6270",  # InfoHelpDialog subtitle
    "#aaaaaa": "#636058",  # Status muted gray
    "#9bd6b8": "#1e5938",  # Revenue checkbox
    "#a8dec0": "#1e5938",  # Calendar active hint
    "#4ade80": "#1e6e3e",  # Fetch success green
    "#94d1b0": "#1f5e3b",  # Revenue source badge (ECPay)
    "#99d6cc": "#1d5b63",  # Revenue source badge (YT member)
    "#c4b0ea": "#5c3f8a",  # Revenue source badge (Twitch)
    "#e6a0b0": "#963b4e",  # Revenue source badge (YT gift)
    "#e6ce96": "#825b19",  # Revenue source badge (HiveBee)
    "#ebb696": "#8c4e23",  # Revenue source badge (BMAC)
}

_DARK_HEX_RE = re.compile(
    r"(?i)(?:" + "|".join(re.escape(k) for k in _DARK_TO_LIGHT_HEX.keys()) + r")\b"
)

def get_ui_theme() -> str:
    return _CURRENT_UI_THEME


def is_light_theme() -> bool:
    return _CURRENT_UI_THEME == "light"


def theme_hex(dark_hex: str, mode: Optional[str] = None) -> str:
    """依目前深／淺主題將單一深色 hex 轉為對應色票。"""
    target = (mode or _CURRENT_UI_THEME or "dark").lower()
    if target != "light" or not dark_hex:
        return dark_hex
    return _DARK_TO_LIGHT_HEX.get(dark_hex.lower(), dark_hex)


def remap_tag_colors_for_theme(bg: str, bd: str, fg: str, mode: Optional[str] = None) -> tuple:
    """將觀眾自訂深色標籤 (bg, bd, fg) 在淺色模式下無損轉為柔霧紙面高對比配色。"""
    target = (mode or _CURRENT_UI_THEME or "dark").lower()
    if target != "light":
        return (bg, bd, fg)
    c_bg = QColor(bg)
    c_fg = QColor(fg)
    if not c_bg.isValid():
        return ("#efede7", "#cbc6ba", "#2e3138")
    if c_bg.lightness() >= 165:
        return (bg, bd, fg)
    # 沿用原標籤色相，轉成柔和象牙色紙底＋中明度細框＋深邃墨字
    h = c_fg.hslHue() if (c_fg.isValid() and c_fg.hslHue() >= 0) else c_bg.hslHue()
    s = max(25, min(145, c_fg.hslSaturation() if c_fg.isValid() else c_bg.hslSaturation()))
    if h < 0:
        return ("#efede7", "#c7c2b6", "#2c2f36")
    light_bg = QColor.fromHsl(h, min(90, max(28, s // 2)), 234).name()
    light_bd = QColor.fromHsl(h, min(115, max(35, int(s * 0.65))), 180).name()
    light_fg = QColor.fromHsl(h, min(160, max(55, s)), 74).name()
    return (light_bg, light_bd, light_fg)


def remap_html_for_theme(html_str: str, mode: Optional[str] = None) -> str:
    """將 QLabel 內嵌 HTML 的深色 inline style 色票轉為淺色高對比色票。"""
    if not html_str:
        return ""
    target = (mode or _CURRENT_UI_THEME or "dark").lower()
    if target != "light":
        return html_str
    return _DARK_HEX_RE.sub(lambda m: _DARK_TO_LIGHT_HEX[m.group(0).lower()], html_str)


_BG_HEX_RE = re.compile(r"(?i)background(?:-color)?\s*:\s*(#[0-9a-f]{6})\b")
_LIGHT_QSS_CACHE: dict = {}


def _is_custom_dark_swatch_qss(qss: str) -> bool:
    """偵測使用者自訂色票按鈕（背景色為未列在介面色票表中的深色，例如 #000000 / #18181b），保留其白字對比。"""
    if len(qss) > 360 or "QMainWindow" in qss or "QDialog" in qss or "QGroupBox" in qss:
        return False
    m = _BG_HEX_RE.search(qss)
    if not m:
        return False
    bg_hex = m.group(1).lower()
    if bg_hex in _DARK_TO_LIGHT_HEX:
        return False
    c = QColor(bg_hex)
    return c.isValid() and c.lightness() < 128


def remap_stylesheet_for_theme(qss: str, mode: Optional[str] = None) -> str:
    """將標準深色樣式無損轉換為目標主題樣式（具 O(1) 快取，深色直回、無色票字串零正則開銷）。"""
    if not qss:
        return ""
    target = (mode or _CURRENT_UI_THEME or "dark").lower()
    if target != "light":
        return qss
    if "#" not in qss and "rgba" not in qss and "_dark.png" not in qss:
        return qss

    cached = _LIGHT_QSS_CACHE.get(qss)
    if cached is not None:
        return cached

    # 若為自訂深色色票按鈕（如留言文字色／陰影顏色按鈕），保留原底色與白字，避免黑底黑字
    if _is_custom_dark_swatch_qss(qss):
        _LIGHT_QSS_CACHE[qss] = qss
        return qss

    # 先將原本「純白文字色」轉成深炭黑（嚴格使用負向回溯 (?<![-\w])，絕不誤傷 background-color: #ffffff）
    remapped = re.sub(r"(?i)(?<![-\w])color\s*:\s*#ffffff\b", "color: #1b1d22", qss)
    remapped = re.sub(r"(?i)selection-color\s*:\s*#ffffff\b", "selection-color: #1b1d22", remapped)
    # 將深色半透明白色 hover／框線轉為淺色柔霧微暗
    remapped = re.sub(
        r"rgba\(\s*255\s*,\s*255\s*,\s*255\s*,\s*(?:[0-9]|[1-4][0-9]|5[0-9]|60)\s*\)",
        "rgba(0, 0, 0, 16)",
        remapped,
    )
    # 再單趟替換全部深色色票為畫冊象牙紙色票（確保 #1e2025 -> #ffffff 保持純白卡片）
    remapped = _DARK_HEX_RE.sub(lambda m: _DARK_TO_LIGHT_HEX[m.group(0).lower()], remapped)
    # 同步切換 SpinBox / ComboBox / CheckBox 的抗鋸齒向量圖示為淺色高對比版本
    if "_dark.png" in remapped:
        remapped = remapped.replace("_dark.png", "_light.png")
    if len(_LIGHT_QSS_CACHE) > 2048:
        _LIGHT_QSS_CACHE.clear()
    _LIGHT_QSS_CACHE[qss] = remapped
    return remapped


def get_main_stylesheet(mode: Optional[str] = None) -> str:
    return remap_stylesheet_for_theme(MAIN_STYLESHEET + SIDEBAR_STYLE, mode or _CURRENT_UI_THEME)


def _is_obs_overlay_widget(w: QWidget) -> bool:
    cur = w
    while cur is not None:
        if type(cur).__name__ in _OBS_OVERLAY_CLASS_NAMES or bool(cur.property("_ytsc_skip_theme")):
            return True
        cur = cur.parentWidget()
    return False


def _sync_single_widget_qss(w: QWidget, mode: str) -> None:
    if _is_obs_overlay_widget(w):
        return
    cur_qss = w.styleSheet()
    if not cur_qss:
        return
    saved_dark = w.property("_ytsc_dark_qss")

    if saved_dark is None:
        if "#" not in cur_qss and "rgba" not in cur_qss and "_dark.png" not in cur_qss:
            return
        # 若淺色版本與深色完全相同，代表此樣式無需隨主題換色，略過不重設
        light_preview = remap_stylesheet_for_theme(cur_qss, "light")
        if light_preview == cur_qss:
            return
        w.setProperty("_ytsc_dark_qss", cur_qss)
        saved_dark = cur_qss
    else:
        dark_str = str(saved_dark)
        light_str = remap_stylesheet_for_theme(dark_str, "light")
        if cur_qss != dark_str and cur_qss != light_str:
            w.setProperty("_ytsc_dark_qss", cur_qss)
            saved_dark = cur_qss
            light_str = remap_stylesheet_for_theme(cur_qss, "light")
        target_qss = light_str if mode == "light" else str(saved_dark)
        if cur_qss != target_qss:
            w.setStyleSheet(target_qss)
        return

    target_qss = remap_stylesheet_for_theme(str(saved_dark), mode)
    if cur_qss != target_qss:
        w.setStyleSheet(target_qss)


_ITEM_DARK_FG_ROLE = Qt.UserRole + 99


def _sync_label_rich_html(lbl: QLabel, mode: str) -> None:
    txt = lbl.text() or ""
    if ("<span" not in txt and "<div" not in txt) or "style=" not in txt:
        return
    saved_dark = lbl.property("_ytsc_dark_html")
    if saved_dark is None:
        lbl.setProperty("_ytsc_dark_html", txt)
        saved_dark = txt
    else:
        dark_str = str(saved_dark)
        light_str = remap_html_for_theme(dark_str, "light")
        if txt != dark_str and txt != light_str:
            lbl.setProperty("_ytsc_dark_html", txt)
            saved_dark = txt
    target_html = remap_html_for_theme(str(saved_dark), mode)
    if txt != target_html:
        lbl.setText(target_html)


def _sync_item_view_foregrounds(view: QWidget, mode: str) -> None:
    """同步 QTableWidget / QListWidget 個別 item 的自訂前景色（保留深色原色以便無損來回切換）。"""
    if isinstance(view, QTableWidget):
        rows, cols = view.rowCount(), view.columnCount()
        for r in range(rows):
            for c in range(cols):
                it = view.item(r, c)
                if it is None:
                    continue
                saved = it.data(_ITEM_DARK_FG_ROLE)
                if not saved:
                    brush = it.foreground()
                    if brush.style() != Qt.NoBrush and brush.color().isValid():
                        raw_hex = brush.color().name().lower()
                        if raw_hex in _DARK_TO_LIGHT_HEX:
                            it.setData(_ITEM_DARK_FG_ROLE, raw_hex)
                            saved = raw_hex
                if saved:
                    it.setForeground(QColor(theme_hex(str(saved), mode)))
    elif isinstance(view, QListWidget):
        for r in range(view.count()):
            it = view.item(r)
            if it is None:
                continue
            saved = it.data(_ITEM_DARK_FG_ROLE)
            if not saved:
                brush = it.foreground()
                if brush.style() != Qt.NoBrush and brush.color().isValid():
                    raw_hex = brush.color().name().lower()
                    if raw_hex in _DARK_TO_LIGHT_HEX:
                        it.setData(_ITEM_DARK_FG_ROLE, raw_hex)
                        saved = raw_hex
            if saved:
                it.setForeground(QColor(theme_hex(str(saved), mode)))


_COMBO_VIEW_DARK_QSS = (
    f"QAbstractItemView {{ background-color: {BG_MANTLE}; color: {TEXT_PRIMARY}; "
    f"border: 1px solid {BORDER_STRONG}; border-radius: 0px; "
    f"selection-background-color: {SURFACE_1}; selection-color: #ffffff; "
    "outline: 0; padding: 3px; }"
    f"QAbstractItemView::item {{ padding: 4px 8px; color: {TEXT_PRIMARY}; }}"
    f"QAbstractItemView::item:selected {{ background-color: {SURFACE_1}; color: #ffffff; }}"
)


def _sync_combo_popup_style(cmb, mode: str) -> None:
    """強制確保每個 QComboBox 下拉清單擁有不透明且符合深／淺主題的背景與文字（防止上層透明樣式導致 Windows 彈窗全黑）。"""
    try:
        view = cmb.view()
    except Exception:
        return
    if view is None:
        return
    from PyQt5.QtGui import QPalette

    is_light = (mode == "light")
    bg_hex = "#ffffff" if is_light else BG_MANTLE
    fg_hex = "#1b1d22" if is_light else TEXT_PRIMARY
    sel_bg = "#e2dfd6" if is_light else SURFACE_1
    sel_fg = "#1b1d22" if is_light else "#ffffff"

    target_qss = remap_stylesheet_for_theme(_COMBO_VIEW_DARK_QSS, mode)
    if view.styleSheet() != target_qss:
        view.setProperty("_ytsc_dark_qss", _COMBO_VIEW_DARK_QSS)
        view.setStyleSheet(target_qss)

    for target_w in (view, view.viewport()):
        if target_w is None:
            continue
        pal = target_w.palette()
        pal.setColor(QPalette.Base, QColor(bg_hex))
        pal.setColor(QPalette.Window, QColor(bg_hex))
        pal.setColor(QPalette.Text, QColor(fg_hex))
        pal.setColor(QPalette.WindowText, QColor(fg_hex))
        pal.setColor(QPalette.Highlight, QColor(sel_bg))
        pal.setColor(QPalette.HighlightedText, QColor(sel_fg))
        target_w.setPalette(pal)
        target_w.setAutoFillBackground(True)


def _guard_no_hscroll(w: QWidget) -> None:
    """全域防橫向拉軌保護：限制 QComboBox 不被長文字撐爆面板，並關閉一般 QScrollArea 橫向捲軸。"""
    if w is None or w.property("_ytsc_allow_hscroll") or _is_obs_overlay_widget(w):
        return
    from PyQt5.QtWidgets import QComboBox, QScrollArea, QSizePolicy

    if isinstance(w, QComboBox):
        if w.sizeAdjustPolicy() != QComboBox.AdjustToMinimumContentsLengthWithIcon:
            w.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        if w.minimumContentsLength() <= 0:
            w.setMinimumContentsLength(8)
        _sync_combo_popup_style(w, _CURRENT_UI_THEME)
    elif isinstance(w, QScrollArea):
        if w.horizontalScrollBarPolicy() != Qt.ScrollBarAlwaysOff:
            w.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        inner_w = w.widget()
        if inner_w is not None and w.widgetResizable():
            sp = inner_w.sizePolicy()
            if sp.horizontalPolicy() not in (QSizePolicy.Ignored, QSizePolicy.Preferred, QSizePolicy.Expanding):
                sp.setHorizontalPolicy(QSizePolicy.Preferred)
                inner_w.setSizePolicy(sp)


def apply_theme_to_widget(root_widget: QWidget, mode: Optional[str] = None, visible_only: bool = False) -> None:
    """高速遞迴套用深／淺主題至指定視窗及其子元件（批次暫停重繪＋支援隱藏分頁延遲同步）。"""
    global _APPLYING_THEME
    if root_widget is None or _is_obs_overlay_widget(root_widget):
        return
    target = "light" if (mode or _CURRENT_UI_THEME) == "light" else "dark"
    prev_flag = _APPLYING_THEME
    _APPLYING_THEME = True
    try:
        from icons import refresh_label_pixmap
    except Exception:
        refresh_label_pixmap = None

    # 僅在「頂層視窗且目前允許重繪」時才暫停重繪批次更新；切勿在 QStackedWidget 分頁 Show 期間動到子頁的 updatesEnabled，否則分頁會永久停止繪製！
    freeze_updates = bool(root_widget.isWindow() and root_widget.updatesEnabled())
    if freeze_updates:
        root_widget.setUpdatesEnabled(False)
    try:
        _sync_single_widget_qss(root_widget, target)
        if hasattr(root_widget, "_hover_glow_filter") and root_widget._hover_glow_filter is not None:
            try:
                root_widget._hover_glow_filter.refresh_theme()
            except Exception:
                pass
        root_widget.setProperty("_ytsc_theme_synced", target)

        from PyQt5.QtWidgets import QStackedWidget

        _guard_no_hscroll(root_widget)

        # 以顯式堆疊深度優先遍歷：遇到 QStackedWidget 的隱藏分頁可標記延遲同步，切頁瞬間再補套用
        stack = list(root_widget.children())
        while stack:
            obj = stack.pop()
            if not isinstance(obj, QWidget) or _is_obs_overlay_widget(obj):
                continue

            if visible_only and isinstance(obj.parentWidget(), QStackedWidget):
                stk = obj.parentWidget()
                if stk.currentWidget() is not obj:
                    obj.setProperty("_ytsc_theme_synced", "dirty")
                    continue

            _guard_no_hscroll(obj)

            if hasattr(obj, "_hover_glow_filter") and obj._hover_glow_filter is not None:
                try:
                    obj._hover_glow_filter.refresh_theme()
                except Exception:
                    pass
            else:
                _sync_single_widget_qss(obj, target)

            if isinstance(obj, QLabel):
                if refresh_label_pixmap is not None:
                    refresh_label_pixmap(obj)
                _sync_label_rich_html(obj, target)
            elif isinstance(obj, (QTableWidget, QListWidget)):
                _sync_item_view_foregrounds(obj, target)

            if isinstance(obj, QAbstractItemView):
                vp = obj.viewport()
                if vp is not None:
                    vp.update()

            if hasattr(obj, "set_light_theme") and callable(obj.set_light_theme):
                try:
                    obj.set_light_theme(target == "light")
                except Exception:
                    pass

            obj.setProperty("_ytsc_theme_synced", target)
            ch = obj.children()
            if ch:
                stack.extend(ch)
    finally:
        if freeze_updates:
            root_widget.setUpdatesEnabled(True)
        root_widget.update()
        _APPLYING_THEME = prev_flag


class _AutoThemeEventFilter(QObject):
    """全域事件過濾器：自動讓後續開啟的新對話框、延遲同步分頁與動態換色按鈕即時符合目前深／淺主題。"""

    def eventFilter(self, obj, event):
        global _APPLYING_THEME
        if _APPLYING_THEME:
            return False
        et = event.type()
        if et == QEvent.Show and isinstance(obj, QWidget):
            if not _is_obs_overlay_widget(obj):
                from PyQt5.QtWidgets import QComboBox

                # 若是 QComboBox 的彈出下拉框（QComboBoxPrivateContainer），直接同步其父 QComboBox 的 view 樣式，不重複覆寫整個 MAIN_STYLESHEET
                parent_w = obj.parentWidget()
                if isinstance(parent_w, QComboBox) and obj.isWindow():
                    prev_flag = _APPLYING_THEME
                    _APPLYING_THEME = True
                    try:
                        _sync_combo_popup_style(parent_w, _CURRENT_UI_THEME)
                    finally:
                        _APPLYING_THEME = prev_flag
                    return False

                _guard_no_hscroll(obj)
                synced = obj.property("_ytsc_theme_synced")
                if synced == "dirty":
                    apply_theme_to_widget(obj, _CURRENT_UI_THEME, visible_only=False)
                elif obj.isWindow() and synced != _CURRENT_UI_THEME:
                    # 對於未自帶樣式表的系統彈窗／右鍵選單，補上目前主題樣式表
                    if not (obj.styleSheet() or "").strip():
                        obj.setProperty("_ytsc_dark_qss", MAIN_STYLESHEET)
                        obj.setStyleSheet(remap_stylesheet_for_theme(MAIN_STYLESHEET, _CURRENT_UI_THEME))
                    apply_theme_to_widget(obj, _CURRENT_UI_THEME, visible_only=False)
        elif et == QEvent.StyleChange and _CURRENT_UI_THEME == "light" and isinstance(obj, QWidget):
            if not _is_obs_overlay_widget(obj):
                cur_qss = obj.styleSheet() or ""
                if cur_qss:
                    prev_flag = _APPLYING_THEME
                    _APPLYING_THEME = True
                    try:
                        _sync_single_widget_qss(obj, "light")
                        if obj.styleSheet() != cur_qss:
                            st = obj.style()
                            if st is not None:
                                st.unpolish(obj)
                                st.polish(obj)
                    finally:
                        _APPLYING_THEME = prev_flag
        return False


def install_auto_theme_filter(app: Optional[QApplication] = None) -> None:
    global _AUTO_THEME_FILTER
    app_inst = app or QApplication.instance()
    if app_inst is None:
        return
    if _AUTO_THEME_FILTER is None:
        _AUTO_THEME_FILTER = _AutoThemeEventFilter(app_inst)
        app_inst.installEventFilter(_AUTO_THEME_FILTER)


def apply_ui_theme(mode: str, app: Optional[QApplication] = None) -> str:
    """全域瞬切深色（dark）／淺色（light）介面：避開 QApplication 全域重算瓶頸，僅更新頂層視窗與當前可見頁（約 150ms 瞬切）。"""
    global _CURRENT_UI_THEME, _APPLYING_THEME
    target = "light" if str(mode or "").lower() == "light" else "dark"
    _CURRENT_UI_THEME = target

    try:
        from icons import set_icon_theme_mode
        set_icon_theme_mode(target)
    except Exception:
        pass

    app_inst = app or QApplication.instance()
    if app_inst is not None:
        install_auto_theme_filter(app_inst)
        prev_flag = _APPLYING_THEME
        _APPLYING_THEME = True
        try:
            top_widgets = [
                w for w in app_inst.topLevelWidgets()
                if w is not None and not _is_obs_overlay_widget(w) and (w.isVisible() or bool(w.property("_ytsc_main_window")))
            ]
            for w in top_widgets:
                apply_theme_to_widget(w, target, visible_only=True)
        finally:
            _APPLYING_THEME = prev_flag
    return target
