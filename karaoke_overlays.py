"""
歌回 OBS 獨立透明懸浮視窗：
1. OBSLyricsWindow  — 獨立透明歌詞視窗（支援橫式／直式排版、5 種動態動畫＋懶人隨機動畫、
                      三行聚焦流 / 卡拉 OK 掃色 / 簡約雙行浮現 + 雙語副行 + 間奏進拍點 + 自訂字體）
2. OBSSetlistWindow — 獨立透明歌名與本場歌單視窗（即時音頻跳動柱 + Now Playing 膠囊 + 已唱 / 待唱歌單 + 自訂字體）
"""
import math
import os
import random
import re
import sys
import time
from typing import Callable, Dict, List, Optional, Tuple

try:
    import numpy as _np
except Exception:
    _np = None

from PyQt5.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontDatabase,
    QFontMetrics,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PyQt5.QtWidgets import QApplication, QMenu, QWidget

from preset_styles import draw_jp_card_frame


LYRICS_ANIM_MODES = ("stagger_pop", "float_up", "slide_side", "typewriter", "zoom_bloom", "wave_bounce")
LYRICS_EXIT_ANIM_MODES = ("glitch_noise", "fade_drift", "scatter_out", "slice_wipe", "blur_expand", "drop_fall")

LYRICS_ENTER_ANIM_LABELS = {
    "random": "隨機生成（每句自動換）",
    "stagger_pop": "逐字跳入錯落（MV 風）",
    "float_up": "柔順上浮淡入",
    "slide_side": "側向滑入",
    "typewriter": "逐字打字機浮現",
    "zoom_bloom": "綻放微縮放",
    "wave_bounce": "波浪韻律浮動",
}

LYRICS_EXIT_ANIM_LABELS = {
    "glitch_noise": "化作雜訊消散（Glitch）",
    "random": "隨機退場（每句自動換）",
    "fade_drift": "柔順飄散淡出",
    "scatter_out": "逐字錯落彈散",
    "slice_wipe": "掃光擦除退場",
    "blur_expand": "柔光擴散消融",
    "drop_fall": "輕盈下沉淡出",
}

# 局部字詞特效定義：(代碼, 短名稱, 完整說明, 標籤色)
# 支援單一與多重疊加語法：{fx:文字} 或 {fx1+fx2:文字}，例：{big+melt:眼淚}、{hollow+star:星光}
INLINE_WORD_FX_TYPO_SPECS = (
    ("big", "放大", "巨字放大（1.36× 張力強調）", "#f5f7ff"),
    ("small", "縮小", "輕語縮小（0.72× 寬字距留白）", "#b8c5de"),
    ("hollow", "空心", "極簡空心（透明內心＋極細銳利框）", "#dce5f7"),
    ("hatch", "斜線", "空心斜線（細密 45° 條紋＋細框）", "#e4ecff"),
    ("dashed", "虛化", "虛線輪廓（輕透微霧＋極細虛線框）", "#cbd8ee"),
    ("dot", "傍點", "頂部傍點（日系 MV 字元上方圓點）", "#f4e1ba"),
    ("under", "底線", "俐落底線（動態滑出日系雙細底線）", "#d8e4fa"),
    ("strike", "刪除", "反話劃線（俐落劃過＋微壓淡）", "#f2b8c6"),
    ("box", "反白", "雜誌反白（俐落色塊＋深色鏤空字）", "#ffffff"),
    ("frame", "角標", "取景角標（極細直角 ⌜ ⌟ 微距收合）", "#bdd4ff"),
)
INLINE_WORD_FX_ATMO_SPECS = (
    ("slash", "斬裂", "幾何斜切（字元對角錯位＋細切線）", "#f0c8d0"),
    ("star", "閃爍", "星光呼吸（整組同步不規則閃爍＋柔光）", "#fff0be"),
    ("echo", "回音", "迴聲疊影（字元後方柔和餘韻擴散）", "#d4c8ff"),
    ("focus", "對焦", "電影拉焦（由失焦柔霧俐落對焦清晰）", "#d8e6f8"),
    ("rgb", "色散", "底片色散（克制 1.5px 鏡頭青紅色差）", "#8ee8ff"),
    ("melt", "融淚", "淚痕滑落（微濕底緣＋玻璃淚珠細淚痕）", "#bce4ff"),
    ("bubble", "冒泡", "氣泡升騰（水中微浮＋清透氣泡破開）", "#a8f0ff"),
    ("snow", "飄雪", "靜謐飄雪（柔雪微粒輕掠字元前後）", "#e8f2ff"),
)
INLINE_WORD_FX_SPECS = INLINE_WORD_FX_TYPO_SPECS + INLINE_WORD_FX_ATMO_SPECS
INLINE_WORD_FX_CODES = tuple(x[0] for x in INLINE_WORD_FX_SPECS)
INLINE_WORD_FX_LABELS = {code: full for code, _short, full, _col in INLINE_WORD_FX_SPECS}
# 向下相容舊版代碼（若歌曲庫已存舊語法自動平滑對應）
_INLINE_FX_ALIASES = {
    "glitch": "slash",
    "shine": "star",
    "bloom": "star",
    "glow": "star",
    "fire": "slash",
    "neon": "box",
    "rainbow": "hatch",
    "shake": "slash",
    "float": "small",
}
_INLINE_FX_ALL_VALID = set(INLINE_WORD_FX_CODES) | set(_INLINE_FX_ALIASES.keys())
_INLINE_FX_TAG_RE = re.compile(r"\{([a-zA-Z_+]+):([^{}]+)\}")


def _resolve_fx_code(raw_code: str) -> Optional[str]:
    c = (raw_code or "").strip().lower()
    if c in INLINE_WORD_FX_CODES:
        return c
    return _INLINE_FX_ALIASES.get(c)


def resolve_fx_codes(raw_spec: str) -> Tuple[str, ...]:
    """解析單一或 '+' 疊加特效代碼（例 'big+melt' -> ('big', 'melt')）；任一段無效則回傳空 tuple。"""
    if not raw_spec:
        return ()
    parts = [p.strip() for p in raw_spec.split("+") if p.strip()]
    if not parts:
        return ()
    out: List[str] = []
    seen = set()
    for p in parts:
        code = _resolve_fx_code(p)
        if code is None:
            return ()
        if code not in seen:
            seen.add(code)
            out.append(code)
    return tuple(out)


def _split_fx_set(fx: Optional[str]) -> Tuple[str, ...]:
    if not fx:
        return ()
    if "+" not in fx:
        return (fx,)
    return tuple(fx.split("+"))


def parse_styled_chars(text: str) -> List[Tuple[str, Optional[str]]]:
    """解析含 {fx:文字} 或 {fx1+fx2:文字} 局部特效語法的歌詞，回傳 [(字元, 正規化特效字串或None), ...]。"""
    if not text:
        return []
    if "{" not in text:
        return [(ch, None) for ch in text]
    out: List[Tuple[str, Optional[str]]] = []
    pos = 0
    for m in _INLINE_FX_TAG_RE.finditer(text):
        codes = resolve_fx_codes(m.group(1))
        if not codes:
            continue
        norm_key = "+".join(codes)
        if m.start() > pos:
            for ch in text[pos : m.start()]:
                out.append((ch, None))
        for ch in m.group(2):
            out.append((ch, norm_key))
        pos = m.end()
    if pos < len(text):
        for ch in text[pos:]:
            out.append((ch, None))
    return out


def _annotate_fx_runs(styled: List[Tuple[str, Optional[str]]]) -> List[Tuple[str, Optional[str], int, int]]:
    """將逐字清單標註連續特效群組資訊：回傳 [(ch, fx, run_idx, run_len), ...]。"""
    n = len(styled)
    out: List[Tuple[str, Optional[str], int, int]] = []
    i = 0
    while i < n:
        ch, fx = styled[i]
        if fx is None:
            out.append((ch, None, 0, 1))
            i += 1
            continue
        j = i + 1
        while j < n and styled[j][1] == fx:
            j += 1
        run_len = j - i
        for k in range(run_len):
            out.append((styled[i + k][0], fx, k, run_len))
        i = j
    return out


def strip_inline_fx(text: str) -> str:
    """移除合法的 {fx:文字} / {fx1+fx2:文字} 標記，只保留純文字內容。"""
    if not text or "{" not in text:
        return text or ""

    def _repl(m):
        return m.group(2) if resolve_fx_codes(m.group(1)) else m.group(0)

    return _INLINE_FX_TAG_RE.sub(_repl, text)


def has_inline_fx(text: str) -> bool:
    if not text or "{" not in text:
        return False
    for m in _INLINE_FX_TAG_RE.finditer(text):
        if resolve_fx_codes(m.group(1)):
            return True
    return False

# 直排標點符號智慧轉換表（讓日文／中文直排字幕自然如 MV）
_VERTICAL_CHAR_MAP = {
    "「": "﹁",
    "」": "﹂",
    "『": "﹃",
    "』": "﹄",
    "（": "︵",
    "）": "︶",
    "(": "︵",
    ")": "︶",
    "【": "︻",
    "】": "︼",
    "〈": "︿",
    "〉": "﹀",
    "《": "︽",
    "》": "︾",
    "—": "︱",
    "－": "︱",
    "ー": "丨",
    "〜": "︴",
    "~": "︴",
    "…": "︙",
}

_LOADED_CUSTOM_FONTS: Dict[str, str] = {}
_BUNDLED_FONTS_REGISTERED: bool = False
_BUNDLED_GENYO_ALIASES = ("源樣明體月 SB", "GenYoMin2 TW SB", "GenYoMin2 TW")


def _get_bundled_fonts_dir() -> str:
    try:
        from config import resource_path
        p = resource_path("fonts")
        if os.path.isdir(p):
            return p
    except Exception:
        pass
    base = (
        getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
        if getattr(sys, "frozen", False)
        else os.path.dirname(os.path.abspath(__file__))
    )
    return os.path.join(base, "fonts")


def register_bundled_fonts() -> List[str]:
    """啟動時將隨附字體資料夾（fonts/，含 源樣明體月 SB / GenYoMin2-SB.ttc）註冊進 Qt 私有字體庫，免安裝即可顯示。"""
    global _BUNDLED_FONTS_REGISTERED
    loaded: List[str] = []
    if _BUNDLED_FONTS_REGISTERED:
        return loaded
    if QApplication.instance() is None:
        return loaded
    _BUNDLED_FONTS_REGISTERED = True
    fonts_dir = _get_bundled_fonts_dir()
    if os.path.isdir(fonts_dir):
        for fn in sorted(os.listdir(fonts_dir)):
            if fn.lower().endswith((".ttc", ".ttf", ".otf")):
                fp = os.path.join(fonts_dir, fn)
                try:
                    fid = QFontDatabase.addApplicationFont(fp)
                    if fid >= 0:
                        loaded.extend(QFontDatabase.applicationFontFamilies(fid))
                except Exception:
                    pass
    try:
        fams = set(QFontDatabase().families())
        if "源樣明體月 SB" not in fams:
            for alt in ("GenYoMin2 TW SB", "GenYoMin2 TW"):
                if alt in fams:
                    QFont.insertSubstitution("源樣明體月 SB", alt)
                    break
    except Exception:
        pass
    return loaded


def resolve_default_lyrics_font() -> str:
    """鎖定隨附的「源樣明體月 SB」（未安裝於系統時自動對應私有載入的 GenYoMin2 TW SB）。"""
    register_bundled_fonts()
    try:
        fams = set(QFontDatabase().families())
        for cand in _BUNDLED_GENYO_ALIASES:
            if cand in fams:
                return cand
    except Exception:
        pass
    return "Microsoft JhengHei UI"


def register_custom_font(font_path: str) -> Optional[str]:
    """載入外部 .ttf / .otf 字體檔並回傳字體家族名稱（自動快取避免重複載入）"""
    if not font_path or not os.path.exists(font_path):
        return None
    norm = os.path.abspath(font_path)
    if norm in _LOADED_CUSTOM_FONTS:
        return _LOADED_CUSTOM_FONTS[norm]
    try:
        fid = QFontDatabase.addApplicationFont(norm)
        if fid >= 0:
            fams = QFontDatabase.applicationFontFamilies(fid)
            if fams:
                _LOADED_CUSTOM_FONTS[norm] = fams[0]
                return fams[0]
    except Exception:
        pass
    return None


DEFAULT_KARAOKE_OVERLAY_CFG = {
    "karaoke_volume": 80,              # 全曲統一預設伴奏音量 (0 ~ 100%)
    "lyrics_style": "focus_3line",     # focus_3line | karaoke_sweep | minimal_dual
    "lyrics_orientation": "horizontal",  # horizontal | vertical | random
    "lyrics_anim": "random",           # random | stagger_pop | float_up | slide_side | typewriter | zoom_bloom | wave_bounce
    "lyrics_exit_anim": "glitch_noise",  # glitch_noise | random | fade_drift | scatter_out | slice_wipe | blur_expand | drop_fall
    "lyrics_anim_speed": 97,           # 動畫速度百分比 (30 ~ 250%)
    "lyrics_font": "源樣明體月 SB",
    "lyrics_custom_font_path": "",
    "lyrics_size": 25,
    "lyrics_letter_spacing": 0,        # 字距微調 (-4 ~ 24 px)
    "lyrics_accent": "#ffffff",
    "lyrics_text_color": "#ffffff",
    "lyrics_outline_color": "#0b0e17",
    "lyrics_outline_width": 0,
    "lyrics_align": "center",          # center | left | right
    "lyrics_show_sub": True,
    "lyrics_show_intro_info": True,    # 歌詞開唱前（前奏期間）自動顯示歌名、原唱與升降 Key 片頭資訊
    "lyrics_hide_idle": False,
    "setlist_mode": "both",            # both | now_only | full
    "setlist_font": "源樣明體月 SB",
    "setlist_custom_font_path": "",
    "setlist_frame_style": "ed_gallery",
    "setlist_bg_color": "#f2f1ef",
    "setlist_border_color": "#c2bfba",
    "setlist_text_color": "#18181b",
    "setlist_muted_color": "#7a7772",
    "setlist_accent": "#1f1f23",
    "setlist_max_rows": 8,
    "setlist_show_key_badge": True,
    # 聊天室點歌與防洗版規則
    "req_enabled": True,
    "req_cmd": "!點歌",
    "req_vip_only": False,
    "req_lib_only": False,
    "req_max_per_viewer": 2,           # 一般觀眾同時在審核池＋待唱佇列上限 (0=不限)
    "req_member_bonus": 2,             # 會員額外增加的點歌額度
    "req_cooldown_sec": 60,            # 同一位觀眾兩次點歌間隔冷卻秒數 (0=不限)
    "req_block_sung": True,            # 自動擋掉本場已唱過的歌曲（SC 不受限）
}


def get_karaoke_cfg(main_app) -> dict:
    """從主程式 active profile 取得或初始化 karaoke_cfg，並自動註冊已設定的外掛字體"""
    prof = main_app.get_active_profile() if main_app and hasattr(main_app, "get_active_profile") else {}
    cfg = prof.setdefault("karaoke_cfg", {})
    for k, v in DEFAULT_KARAOKE_OVERLAY_CFG.items():
        if k not in cfg:
            cfg[k] = v
    # 自動註冊隨附字體（fonts/GenYoMin2-SB.ttc），並鎖定「源樣明體月 SB / GenYoMin2 TW」
    register_bundled_fonts()
    if cfg.get("lyrics_font") in _BUNDLED_GENYO_ALIASES and not cfg.get("lyrics_custom_font_path"):
        cfg["lyrics_font"] = resolve_default_lyrics_font()
    if cfg.get("setlist_font") in _BUNDLED_GENYO_ALIASES and not cfg.get("setlist_custom_font_path"):
        cfg["setlist_font"] = resolve_default_lyrics_font()
    for path_key in ("lyrics_custom_font_path", "setlist_custom_font_path"):
        fp = cfg.get(path_key, "")
        if fp:
            register_custom_font(fp)
    return cfg


class _ResizableTransparentWindow(QWidget):
    """可拖曳移動與四邊縮放的透明 OBS 懸浮視窗基底類別"""

    EDGE_MARGIN = 12
    closed_signal = pyqtSignal()

    def __init__(self, title: str, min_w: int = 180, min_h: int = 120):
        super().__init__()
        self.setWindowTitle(title)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMinimumSize(min_w, min_h)
        self.setMouseTracking(True)

        self._drag_edge: Optional[str] = None
        self._drag_pos: Optional[QPoint] = None
        self._origin_geo: Optional[QRect] = None
        self._hovered: bool = False

    def _get_edge(self, pos: QPoint) -> Optional[str]:
        w, h, x, y, m = self.width(), self.height(), pos.x(), pos.y(), self.EDGE_MARGIN
        left, right, top, bottom = x < m, x > w - m, y < m, y > h - m
        if top and left:
            return "top_left"
        if top and right:
            return "top_right"
        if bottom and left:
            return "bottom_left"
        if bottom and right:
            return "bottom_right"
        if left:
            return "left"
        if right:
            return "right"
        if top:
            return "top"
        if bottom:
            return "bottom"
        return None

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.setCursor(Qt.ArrowCursor)
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._drag_edge = self._get_edge(event.pos())
            self._drag_pos = event.globalPos()
            self._origin_geo = self.geometry()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_edge and self._origin_geo is not None and event.buttons() == Qt.LeftButton:
            diff = event.globalPos() - self._drag_pos
            geo = QRect(self._origin_geo)
            if "right" in self._drag_edge:
                geo.setWidth(max(self.minimumWidth(), self._origin_geo.width() + diff.x()))
            if "bottom" in self._drag_edge:
                geo.setHeight(max(self.minimumHeight(), self._origin_geo.height() + diff.y()))
            if "left" in self._drag_edge:
                geo.setLeft(self._origin_geo.left() + min(diff.x(), self._origin_geo.width() - self.minimumWidth()))
            if "top" in self._drag_edge:
                geo.setTop(self._origin_geo.top() + min(diff.y(), self._origin_geo.height() - self.minimumHeight()))
            self.setGeometry(geo)
            event.accept()
            return

        if event.buttons() == Qt.LeftButton and not self._drag_edge and self._origin_geo is not None:
            self.move(self._origin_geo.topLeft() + (event.globalPos() - self._drag_pos))
            event.accept()
            return

        edge = self._get_edge(event.pos())
        if edge in ("top_left", "bottom_right"):
            self.setCursor(Qt.SizeFDiagCursor)
        elif edge in ("top_right", "bottom_left"):
            self.setCursor(Qt.SizeBDiagCursor)
        elif edge in ("left", "right"):
            self.setCursor(Qt.SizeHorCursor)
        elif edge in ("top", "bottom"):
            self.setCursor(Qt.SizeVerCursor)
        else:
            self.setCursor(Qt.OpenHandCursor)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._drag_edge = None
            self._drag_pos = None
            self._origin_geo = None
            self.setCursor(Qt.ArrowCursor)
            event.accept()

    _close_menu_label = "❌ 關閉懸浮視窗"

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        act_close = menu.addAction(self._close_menu_label)
        chosen = menu.exec_(event.globalPos())
        if chosen == act_close:
            self.close()

    def closeEvent(self, event) -> None:
        self.closed_signal.emit()
        event.accept()


def _ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


def _ease_out_back(t: float, overshoot: float = 1.85) -> float:
    """帶彈性過衝回彈的緩動曲線（0 -> ~1.12 -> 1.0），讓單字跳入更有活力"""
    t = max(0.0, min(1.0, t))
    c3 = overshoot + 1.0
    return 1.0 + c3 * ((t - 1.0) ** 3) + overshoot * ((t - 1.0) ** 2)


# 逐字錯落 MV 動態的固定藝術節奏表（溫和上下／左右交錯、微韻律，保持整句水平不歪斜）
_STAGGER_OFFSETS = (0.09, -0.10, 0.11, -0.09, 0.10, -0.11, 0.08, -0.10)
_STAGGER_ROTATIONS = (-2.0, 1.8, -1.6, 2.0, -1.8, 1.5, -2.0, 1.6)
_STAGGER_SCALES = (1.02, 0.98, 1.04, 0.98, 1.03, 0.99, 1.02, 0.98)


def _draw_outlined_text(
    painter: QPainter,
    text: str,
    x: float,
    baseline_y: float,
    font: QFont,
    fill_brush,
    outline_color: QColor,
    outline_width: float,
    glow_color: Optional[QColor] = None,
) -> None:
    """使用向量路徑繪製帶細緻柔光、微立體投影與高對比外描邊的字幕文字（OBS 任意背景皆清晰）"""
    if not text:
        return
    path = QPainterPath()
    path.addText(QPointF(x, baseline_y), font, text)

    # 極柔和細緻三層衰減外光（去除粗糙同心圓邊界）
    if glow_color is not None and glow_color.alpha() > 0:
        for extra_w, alpha_mul in (
            (outline_width + 7.2, 0.08),
            (outline_width + 4.0, 0.14),
            (outline_width + 1.8, 0.22),
        ):
            gc = QColor(glow_color)
            gc.setAlpha(int(glow_color.alpha() * alpha_mul))
            pen_g = QPen(gc, extra_w, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            painter.strokePath(path, pen_g)

    # 俐落微陰影增加電影字幕層次感
    if outline_width > 0.2:
        painter.save()
        painter.translate(1.4, 2.0)
        painter.fillPath(path, QColor(4, 7, 14, 92))
        painter.restore()
        pen_o = QPen(outline_color, outline_width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.strokePath(path, pen_o)

    painter.fillPath(path, fill_brush)


def _scale_outline_w(outline_width: float, mul: float = 1.0, min_w: float = 0.0) -> float:
    """當使用者已將外框線設為 0 時，嚴格維持 0.0 絕不自動補回外框線。"""
    if outline_width <= 0.2:
        return 0.0
    return max(min_w, outline_width * mul)


def _star_twinkle_level(t: float) -> Tuple[float, float]:
    """
    計算整個 {star:詞組} 同步共用的「不規則呼吸閃爍」曲線。
    回傳 (body_alpha, glow_intensity)：
      - 整組字元同步呼吸，透過非整數倍頻率調變產生自然不規則星光閃動
      - glow_intensity 控制柔美外光暈同步擴張與收縮
    """
    breath = 0.5 + 0.5 * math.sin(t * 2.15)
    irr1 = 0.5 + 0.5 * math.sin(t * 5.63 + 0.7 * math.sin(t * 1.37))
    irr2 = 0.5 + 0.5 * math.sin(t * 9.81 + 1.4 * math.cos(t * 2.41))
    spark = (irr1 * 0.62 + irr2 * 0.38) ** 1.65
    combined = max(0.0, min(1.0, 0.50 * breath + 0.50 * spark))
    body_alpha = 0.52 + 0.48 * combined
    glow_intensity = 0.14 + 0.86 * (combined ** 1.2)
    return body_alpha, glow_intensity


_MELT_GLYPH_CACHE: Dict[tuple, tuple] = {}


def _get_melt_anchors(ch: str, font: QFont, fm: QFontMetrics) -> List[Tuple[float, float]]:
    """掃描單字真實底部筆畫落點（回傳相對於 (draw_x, baseline_y) 的偏移），讓淚珠自然從筆畫尾端滑出。"""
    key = (ch, font.family(), font.pointSize(), font.weight())
    cached = _MELT_GLYPH_CACHE.get(key)
    if cached is not None:
        return cached

    raw_cw = max(8.0, float(fm.horizontalAdvance(ch)))
    fh = max(12.0, float(fm.height()))
    pad = 4
    iw = int(math.ceil(raw_cw)) + pad * 2
    ih = int(math.ceil(fh)) + pad * 2

    img = QImage(iw, ih, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    ip = QPainter(img)
    ip.setRenderHint(QPainter.Antialiasing, True)
    base_y_local = float(pad) + float(fm.ascent())
    path = QPainterPath()
    path.addText(QPointF(float(pad), base_y_local), font, ch)
    ip.fillPath(path, QBrush(QColor("#ffffff")))
    ip.end()

    anchors: List[Tuple[float, float]] = []
    if _np is not None:
        ptr = img.constBits()
        ptr.setsize(ih * iw * 4)
        alpha = _np.frombuffer(ptr, dtype=_np.uint8).reshape((ih, iw, 4))[:, :, 3]
        ink = alpha > 90
        col_has = ink.any(axis=0)
        ys = _np.arange(ih)
        col_bots = _np.where(col_has, (ink * ys[:, None]).max(axis=0), -1)
        min_y = pad + int(fm.ascent() * 0.55)
        valid_xs = [int(x) for x in range(iw) if col_bots[x] >= min_y]
        if valid_xs:
            # 挑出最自然的 1 個最低主筆畫端點 ＋ 1 個相隔至少 35% 字寬的次端點
            x0 = max(valid_xs, key=lambda x: int(col_bots[x]))
            anchors.append((float(x0 - pad), float(col_bots[x0] - base_y_local)))
            far = [x for x in valid_xs if abs(x - x0) >= raw_cw * 0.35]
            if far:
                x1 = max(far, key=lambda x: int(col_bots[x]))
                anchors.append((float(x1 - pad), float(col_bots[x1] - base_y_local)))
    else:
        col_bots_py = []
        for x in range(iw):
            bot = -1
            for y in range(ih - 1, -1, -1):
                if (img.pixel(x, y) >> 24) & 0xFF > 90:
                    bot = y
                    break
            col_bots_py.append(bot)
        min_y = pad + int(fm.ascent() * 0.55)
        valid_xs = [x for x, b in enumerate(col_bots_py) if b >= min_y]
        if valid_xs:
            x0 = max(valid_xs, key=lambda x: col_bots_py[x])
            anchors.append((float(x0 - pad), float(col_bots_py[x0] - base_y_local)))

    if not anchors:
        anchors = [(raw_cw * 0.52, 0.0)]

    if len(_MELT_GLYPH_CACHE) >= 160:
        _MELT_GLYPH_CACHE.clear()
    _MELT_GLYPH_CACHE[key] = anchors
    return anchors


def _draw_glass_tear_bead(
    painter: QPainter,
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    base_color: QColor,
    alpha: float,
) -> None:
    """繪製像真實淚珠滑過玻璃般晶瑩剔透的水珠（柔和微橢圓＋透明玻璃折射＋纖細月牙反光）。"""
    if rx <= 0.6 or ry <= 0.6 or alpha <= 0.02:
        return
    painter.save()
    # 柔和清透水珠本體（與字色自然融和、微帶月白水光，絕不死白不生硬）
    rg = QRadialGradient(QPointF(cx - rx * 0.24, cy - ry * 0.18), max(rx, ry) * 1.45)
    rg.setColorAt(0.00, QColor(255, 255, 255, int(235 * alpha)))
    rg.setColorAt(0.45, QColor(
        min(255, int(base_color.red() * 0.85 + 36)),
        min(255, int(base_color.green() * 0.92 + 20)),
        255,
        int(175 * alpha),
    ))
    rg.setColorAt(0.85, QColor(210, 238, 255, int(110 * alpha)))
    rg.setColorAt(1.00, QColor(210, 238, 255, 0))
    painter.setPen(Qt.NoPen)
    painter.setBrush(QBrush(rg))
    painter.drawEllipse(QPointF(cx, cy), rx * 1.15, ry * 1.15)

    # 極細清透水珠外緣輪廓（像真實水滴折射邊界）
    rim_c = QColor(232, 246, 255, int(195 * alpha))
    painter.setBrush(Qt.NoBrush)
    painter.setPen(QPen(rim_c, max(0.75, min(1.25, rx * 0.30))))
    painter.drawEllipse(QPointF(cx, cy), rx, ry)

    # 左上小弧面反光
    if rx >= 1.4:
        arx, ary = rx * 0.58, ry * 0.58
        arc_r = QRectF(cx - arx, cy - ary, arx * 2.0, ary * 2.0)
        hl = QPainterPath()
        hl.arcMoveTo(arc_r, 120.0)
        hl.arcTo(arc_r, 120.0, 50.0)
        painter.setPen(QPen(QColor(255, 255, 255, int(235 * alpha)), max(0.75, rx * 0.24), Qt.SolidLine, Qt.RoundCap))
        painter.drawPath(hl)
    painter.restore()


_BUBBLE_ANCHOR_CACHE: Dict[tuple, List[Tuple[float, float]]] = {}


def _get_bubble_anchors(ch: str, font: QFont, fm: QFontMetrics) -> List[Tuple[float, float]]:
    """掃描單字真實筆畫上／中段位置並快取，讓氣泡從真實字元筆畫中湧出。"""
    key = (ch, font.family(), font.pointSize(), font.weight())
    cached = _BUBBLE_ANCHOR_CACHE.get(key)
    if cached is not None:
        return cached

    raw_cw = max(8.0, float(fm.horizontalAdvance(ch)))
    fh = max(12.0, float(fm.height()))
    pad = 4
    iw = int(math.ceil(raw_cw)) + pad * 2
    ih = int(math.ceil(fh)) + pad * 2

    img = QImage(iw, ih, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    ip = QPainter(img)
    ip.setRenderHint(QPainter.Antialiasing, True)
    base_y_local = float(pad) + float(fm.ascent())
    path = QPainterPath()
    path.addText(QPointF(float(pad), base_y_local), font, ch)
    ip.fillPath(path, QBrush(QColor("#ffffff")))
    ip.end()

    # 掃描 4 個水平區塊，找出真實筆畫的上緣與中段湧出點（回傳相對於 (draw_x, baseline_y) 的偏移）
    anchors: List[Tuple[float, float]] = []
    for b_idx in range(4):
        x0 = pad + int(raw_cw * (b_idx * 0.25))
        x1 = min(iw - pad, pad + int(raw_cw * ((b_idx + 1) * 0.25)) + 1)
        found = None
        # 偶數區找上緣筆畫、奇數區找中下段筆畫，層次更立體
        y_range = range(pad, ih - pad) if (b_idx % 2 == 0) else range(pad + int(fm.ascent() * 0.42), ih - pad)
        for y in y_range:
            for x in range(x0, max(x0 + 1, x1)):
                if (img.pixel(x, y) >> 24) & 0xFF > 100:
                    found = (float(x - pad), float(y - base_y_local))
                    break
            if found is not None:
                break
        if found is not None:
            anchors.append(found)

    if not anchors:
        anchors = [
            (raw_cw * 0.25, -fm.ascent() * 0.65),
            (raw_cw * 0.55, -fm.ascent() * 0.42),
            (raw_cw * 0.78, -fm.ascent() * 0.72),
        ]

    if len(_BUBBLE_ANCHOR_CACHE) >= 160:
        _BUBBLE_ANCHOR_CACHE.clear()
    _BUBBLE_ANCHOR_CACHE[key] = anchors
    return anchors


def _draw_bubble_shape(
    painter: QPainter,
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    base_color: QColor,
    alpha: float,
) -> None:
    """繪製現代日系 MV 清透玻璃氣泡（纖細外框＋透明中空＋左上彎月高光弧＋右下反光）。"""
    if rx <= 0.7 or ry <= 0.7 or alpha <= 0.02:
        return
    r_avg = (rx + ry) * 0.5
    painter.save()

    # 極清透微冰藍玻璃內層（保持通透絕不死白）
    fill_grad = QRadialGradient(QPointF(cx - rx * 0.28, cy - ry * 0.28), max(rx, ry) * 1.25)
    fill_grad.setColorAt(0.00, QColor(255, 255, 255, int(46 * alpha)))
    fill_grad.setColorAt(0.58, QColor(198, 240, 255, int(18 * alpha)))
    fill_grad.setColorAt(0.88, QColor(215, 246, 255, int(68 * alpha)))
    fill_grad.setColorAt(1.00, QColor(245, 252, 255, int(115 * alpha)))
    painter.setPen(Qt.NoPen)
    painter.setBrush(QBrush(fill_grad))
    painter.drawEllipse(QPointF(cx, cy), rx, ry)

    # 纖細銳利清透泡泡外框（跟隨字色混微淡冰青）
    rim_c = QColor(
        min(255, int(base_color.red() * 0.80 + 48)),
        min(255, int(base_color.green() * 0.90 + 26)),
        255,
        int(228 * alpha),
    )
    rim_w = max(0.95, min(1.65, r_avg * 0.22))
    painter.setBrush(Qt.NoBrush)
    painter.setPen(QPen(rim_c, rim_w, Qt.SolidLine))
    painter.drawEllipse(QPointF(cx, cy), rx, ry)

    # 左上角俐落彎月形高光反光弧（讓氣泡一眼就有真實透明水泡質感）
    if r_avg >= 2.2:
        arc_r_x = rx * 0.66
        arc_r_y = ry * 0.66
        arc_rect = QRectF(cx - arc_r_x, cy - arc_r_y, arc_r_x * 2.0, arc_r_y * 2.0)
        hl_path = QPainterPath()
        hl_path.arcMoveTo(arc_rect, 118.0)
        hl_path.arcTo(arc_rect, 118.0, 44.0)
        painter.setPen(QPen(QColor(255, 255, 255, int(235 * alpha)), max(0.9, r_avg * 0.19), Qt.SolidLine, Qt.RoundCap))
        painter.drawPath(hl_path)

        # 右下角極微回彈反光點
        if r_avg >= 3.6:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(225, 248, 255, int(155 * alpha)))
            painter.drawEllipse(QPointF(cx + rx * 0.42, cy + ry * 0.42), max(0.6, r_avg * 0.13), max(0.6, r_avg * 0.13))
    painter.restore()


def _draw_bubble_pop(
    painter: QPainter,
    cx: float,
    cy: float,
    base_r: float,
    pop_p: float,
    alpha: float,
) -> None:
    """繪製氣泡「啵！」清脆破開瞬間的微細放射水線與極細水霧小點。"""
    if pop_p <= 0.0 or pop_p >= 1.0 or alpha <= 0.02:
        return
    fade = max(0.0, 1.0 - (pop_p ** 1.25))
    ease = _ease_out_cubic(pop_p)
    painter.save()

    # 破開前 35% 留一絲瞬間擴張消散的極細破膜環
    if pop_p < 0.35:
        ring_a = int(165 * (1.0 - pop_p / 0.35) * alpha)
        ring_r = base_r * (1.05 + 0.38 * (pop_p / 0.35))
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(232, 249, 255, ring_a), 0.9, Qt.DashLine))
        painter.drawEllipse(QPointF(cx, cy), ring_r, ring_r)

    # 6 條極細俐落放射「啵！」破開小水花線
    n_rays = 6
    inner_r = base_r * (0.85 + 0.65 * ease)
    outer_r = base_r * (1.18 + 0.92 * ease)
    ray_col = QColor(235, 250, 255, int(225 * fade * alpha))
    painter.setPen(QPen(ray_col, max(0.9, base_r * 0.15), Qt.SolidLine, Qt.RoundCap))
    for k in range(n_rays):
        ang = (k / n_rays) * math.tau + 0.28
        ca, sa = math.cos(ang), math.sin(ang)
        painter.drawLine(
            QPointF(cx + ca * inner_r, cy + sa * inner_r),
            QPointF(cx + ca * outer_r, cy + sa * outer_r),
        )
    painter.restore()


_FOCUS_GLYPH_CACHE: Dict[tuple, tuple] = {}


def _box_blur_2d_np(arr, radius: int = 2):
    """快速可分離 2D 均勻模糊（2-pass 逼近真實光學散景模糊，供電影拉焦 Rack Focus 使用）。"""
    if radius <= 0 or _np is None:
        return arr
    k = 2 * radius + 1
    p = _np.pad(arr, ((0, 0), (radius, radius)), mode="edge")
    cs = _np.cumsum(p, axis=1)
    cs = _np.pad(cs, ((0, 0), (1, 0)), mode="constant", constant_values=0.0)
    h_blur = (cs[:, k:] - cs[:, :-k]) / float(k)
    p2 = _np.pad(h_blur, ((radius, radius), (0, 0)), mode="edge")
    cs2 = _np.cumsum(p2, axis=0)
    cs2 = _np.pad(cs2, ((1, 0), (0, 0)), mode="constant", constant_values=0.0)
    return (cs2[k:, :] - cs2[:-k, :]) / float(k)


def _draw_rack_focus_glyph(
    painter: QPainter,
    ch: str,
    draw_x: float,
    baseline_y: float,
    font: QFont,
    fm: QFontMetrics,
    fill_brush,
    outline_color: QColor,
    outline_width: float,
    blur_amt: float,
) -> None:
    """電影鏡頭拉焦（Rack Focus）：以 2-pass 真實光學散景模糊將字元由柔霧平滑收束至 100% 銳利清晰。"""
    fh = max(12.0, float(fm.height()))
    fill_col = fill_brush.color() if isinstance(fill_brush, QBrush) and fill_brush.color().isValid() else QColor("#f2f6ff")
    thin_out = _scale_outline_w(outline_width, 0.76, 1.4)
    radius = max(1, min(10, int(round(blur_amt * max(2.5, fh * 0.145)))))

    if _np is None or blur_amt <= 0.03:
        _draw_outlined_text(painter, ch, draw_x, baseline_y, font, fill_brush, outline_color, thin_out, None)
        return

    key = (
        ch, font.family(), font.pointSize(), font.weight(),
        fill_col.rgba(), outline_color.rgba() if thin_out > 0.2 else 0, int(round(thin_out * 10)),
    )
    cached = _FOCUS_GLYPH_CACHE.get(key)
    if cached is None:
        raw_cw = max(8.0, float(fm.horizontalAdvance(ch)))
        pad = int(max(12, round(fh * 0.28 + thin_out)))
        iw = int(math.ceil(raw_cw)) + pad * 2
        ih = int(math.ceil(fh)) + pad * 2
        img = QImage(iw, ih, QImage.Format_ARGB32_Premultiplied)
        img.fill(Qt.transparent)
        ip = QPainter(img)
        ip.setRenderHint(QPainter.Antialiasing, True)
        ip.setRenderHint(QPainter.TextAntialiasing, True)
        by_loc = float(pad) + float(fm.ascent())
        _draw_outlined_text(ip, ch, float(pad), by_loc, font, QBrush(fill_col), outline_color, thin_out, None)
        ip.end()
        ptr = img.constBits()
        ptr.setsize(ih * iw * 4)
        bgra = _np.frombuffer(ptr, dtype=_np.uint8).reshape((ih, iw, 4)).astype(_np.float32) / 255.0
        cached = (bgra.copy(), pad, by_loc, iw, ih)
        if len(_FOCUS_GLYPH_CACHE) >= 160:
            _FOCUS_GLYPH_CACHE.clear()
        _FOCUS_GLYPH_CACHE[key] = cached

    bgra, pad, by_loc, iw, ih = cached
    # 2-pass 分離箱型模糊逼近高斯散景（無外框時只需模糊單通道 alpha，極速順暢）
    out_bgra = _np.empty((ih, iw, 4), dtype=_np.uint8)
    alpha_mul = 0.72 + 0.28 * (1.0 - blur_amt)
    if thin_out <= 0.2:
        a = _box_blur_2d_np(_box_blur_2d_np(bgra[:, :, 3], radius), max(1, radius // 2))
        a255 = _np.clip(a * alpha_mul * 255.0, 0.0, 255.0)
        out_bgra[:, :, 0] = (a255 * (fill_col.blue() / 255.0)).astype(_np.uint8)
        out_bgra[:, :, 1] = (a255 * (fill_col.green() / 255.0)).astype(_np.uint8)
        out_bgra[:, :, 2] = (a255 * (fill_col.red() / 255.0)).astype(_np.uint8)
        out_bgra[:, :, 3] = a255.astype(_np.uint8)
    else:
        for ch_i in range(4):
            b = _box_blur_2d_np(_box_blur_2d_np(bgra[:, :, ch_i], radius), max(1, radius // 2))
            out_bgra[:, :, ch_i] = _np.clip(b * alpha_mul * 255.0, 0.0, 255.0).astype(_np.uint8)

    out_img = QImage(out_bgra.data, iw, ih, iw * 4, QImage.Format_ARGB32_Premultiplied)
    painter.drawImage(QPointF(round(draw_x - pad), round(baseline_y - by_loc)), out_img)


def _draw_snow_overlay(
    painter: QPainter,
    ch: str,
    char_idx: int,
    draw_x: float,
    baseline_y: float,
    raw_cw: float,
    fh: float,
    asc: float,
    age: float,
    run_len: int = 1,
) -> None:
    """靜謐飄雪微粒：2~4 顆帶景深虛實的柔和細雪輕輕斜飄掠過字元，安靜克制不搶戲。"""
    if not ch.strip():
        return
    t = time.monotonic()
    snow_in = _ease_out_cubic(min(1.0, max(0.0, age / 0.55)))
    n_flakes = 2 if run_len >= 4 else 3

    painter.save()
    painter.setPen(Qt.NoPen)
    for k in range(n_flakes):
        seed = char_idx * 2.13 + k * 3.17 + 0.5
        cycle_sec = 2.75 + 0.55 * ((char_idx + k) % 3)
        p = ((t / cycle_sec) + char_idx * 0.31 + k * 0.36) % 1.0
        # 柔和進場與淡出包絡
        env = math.sin(p * math.pi) ** 0.75 * snow_in
        if env <= 0.03:
            continue

        # 輕微斜向左下方飄落＋微風 S 型搖曳
        start_x = draw_x + raw_cw * (0.18 + 0.68 * ((k * 0.41 + (char_idx % 3) * 0.19) % 1.0)) + fh * 0.18
        drift_x = -fh * (0.34 + 0.12 * (k % 2)) * p + math.sin(p * math.tau * 1.15 + seed) * max(2.2, fh * 0.085)
        sx = start_x + drift_x
        sy = (baseline_y - asc * 1.18) + (asc * 1.62) * p

        # 前景實雪（微亮中心）與遠景散景柔雪交錯，營造電影景深感
        is_fg = ((char_idx + k) % 2 == 0)
        rad = max(1.5, fh * (0.056 if is_fg else 0.042))
        a_peak = int((225 if is_fg else 145) * env)
        rg = QRadialGradient(QPointF(sx, sy), rad * 1.45)
        rg.setColorAt(0.00, QColor(255, 255, 255, a_peak))
        rg.setColorAt(0.48, QColor(232, 244, 255, int(a_peak * 0.62)))
        rg.setColorAt(1.00, QColor(215, 236, 255, 0))
        painter.setBrush(QBrush(rg))
        painter.drawEllipse(QPointF(sx, sy), rad * 1.45, rad * 1.45)
    painter.restore()


def _draw_melt_overlay(
    painter: QPainter,
    ch: str,
    char_idx: int,
    draw_x: float,
    baseline_y: float,
    font: QFont,
    fm: QFontMetrics,
    fill_col: QColor,
    age: float,
    run_len: int = 1,
) -> None:
    """融淚覆蓋層（微濕底緣＋雙層玻璃淚珠細淚痕＋雙圈水紋漣漪），可自由疊加在任意字形上。"""
    if not ch.strip():
        return
    fh = max(12.0, float(fm.height()))
    asc = float(fm.ascent())
    t = time.monotonic()
    wet_in = _ease_out_cubic(min(1.0, max(0.0, age / 0.85)))

    path = QPainterPath()
    path.addText(QPointF(draw_x, baseline_y), font, ch)
    br = path.boundingRect()
    if not br.isEmpty():
        bleed_h = max(3.0, fh * 0.14)
        clip_bot = QRectF(br.left() - 2.0, baseline_y - asc * 0.16, br.width() + 4.0, bleed_h + asc * 0.24)
        painter.save()
        painter.setClipRect(clip_bot)
        for dy_off, a_mul in ((bleed_h * 0.38, 0.16), (bleed_h * 0.78, 0.08)):
            wc = QColor(
                min(255, int(fill_col.red() * 0.88 + 30)),
                min(255, int(fill_col.green() * 0.94 + 16)),
                255,
                int(255 * a_mul * wet_in),
            )
            painter.save()
            painter.translate(0.0, dy_off)
            painter.fillPath(path, QBrush(wc))
            painter.restore()
        painter.restore()

    anchors = _get_melt_anchors(ch, font, fm)
    if len(anchors) == 1:
        ax0, ay0 = anchors[0]
        raw_cw = max(8.0, float(fm.horizontalAdvance(ch)))
        alt_x = raw_cw * (0.28 if ax0 > raw_cw * 0.5 else 0.72)
        anchors = [anchors[0], (alt_x, ay0 * 0.85)]

    drop_specs = (
        (0, 2.25, 0.00, 0.056, 0.42),
        (1, 2.65, 0.52, 0.044, 0.32),
    )

    for d_idx, (a_slot, base_cyc, ph_off, r_mul, dist_mul) in enumerate(drop_specs):
        if run_len >= 5 and d_idx == 1 and (char_idx % 2 == 1):
            continue
        ax_off, ay_off = anchors[a_slot % len(anchors)]
        seed = char_idx * 1.87 + d_idx * 2.53 + 0.41
        cycle_sec = base_cyc + 0.32 * ((char_idx + d_idx) % 3)
        p = ((t / cycle_sec) + char_idx * 0.34 + ph_off) % 1.0

        sx = draw_x + ax_off
        sy = baseline_y + ay_off
        slide_dist = max(12.0, fh * dist_mul)
        bead_r = max(1.6, fh * r_mul)

        def _tear_pos(u: float, _sx=sx, _sy=sy, _sd=slide_dist, _seed=seed) -> Tuple[float, float]:
            y = _sy + _sd * (0.18 * u + 0.82 * (u ** 1.85))
            x = _sx + math.sin(u * math.pi * 1.6 + _seed) * max(0.8, fh * 0.028) * (u ** 0.7)
            return x, y

        if p < 0.16:
            sp = p / 0.16
            sc = _ease_out_cubic(sp)
            _draw_glass_tear_bead(
                painter, sx, sy + bead_r * 0.6 * sc,
                bead_r * (0.35 + 0.65 * sc), bead_r * (0.35 + 0.75 * sc),
                fill_col, alpha=0.90 * sp * wet_in,
            )
        elif p < 0.78:
            u = (p - 0.16) / 0.62
            cur_x, cur_y = _tear_pos(u)
            tail_u = max(0.0, u - 0.50)
            tail_x, tail_y = _tear_pos(tail_u)

            trail_fade = max(0.0, 1.0 - max(0.0, u - 0.68) / 0.32)
            if cur_y - tail_y > 1.4:
                trail_path = QPainterPath()
                steps = 8
                for k in range(steps + 1):
                    ku = tail_u + (u - tail_u) * (k / steps)
                    kx, ky = _tear_pos(ku)
                    if k == 0:
                        trail_path.moveTo(kx, ky)
                    else:
                        trail_path.lineTo(kx, ky)
                tg = QLinearGradient(QPointF(tail_x, tail_y), QPointF(cur_x, cur_y))
                tg.setColorAt(0.00, QColor(220, 240, 255, 0))
                tg.setColorAt(0.55, QColor(225, 244, 255, int(78 * trail_fade * wet_in)))
                tg.setColorAt(1.00, QColor(242, 250, 255, int(165 * trail_fade * wet_in)))
                painter.save()
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(QBrush(tg), max(0.95, bead_r * 0.52), Qt.SolidLine, Qt.RoundCap))
                painter.drawPath(trail_path)
                painter.restore()

            bead_alpha = 0.95 * max(0.0, 1.0 - max(0.0, u - 0.80) / 0.20) * wet_in
            _draw_glass_tear_bead(
                painter, cur_x, cur_y,
                bead_r * (1.0 - 0.14 * u), bead_r * (1.10 + 0.36 * u),
                fill_col, alpha=bead_alpha,
            )
        else:
            rp = (p - 0.78) / 0.22
            end_x, end_y = _tear_pos(1.0)
            ease_r = _ease_out_cubic(rp)
            fade_r = max(0.0, 1.0 - (rp ** 1.25))
            rip_rx = bead_r * (1.1 + 2.9 * ease_r)
            rip_ry = rip_rx * 0.36
            painter.save()
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(226, 244, 255, int(172 * fade_r * wet_in)), max(0.8, bead_r * 0.30)))
            painter.drawEllipse(QPointF(end_x, end_y), rip_rx, rip_ry)
            if rp > 0.18:
                painter.setPen(QPen(QColor(235, 248, 255, int(105 * fade_r * wet_in)), max(0.65, bead_r * 0.22)))
                painter.drawEllipse(QPointF(end_x, end_y), rip_rx * 0.54, rip_ry * 0.54)
            painter.restore()


def _draw_bubble_overlay(
    painter: QPainter,
    ch: str,
    char_idx: int,
    draw_x: float,
    baseline_y: float,
    font: QFont,
    fm: QFontMetrics,
    fill_col: QColor,
    age: float,
    run_len: int = 1,
) -> None:
    """冒泡覆蓋層（清透玻璃氣泡搖曳升騰＋頂端啵地破開），可自由疊加在任意字形上。"""
    if not ch.strip():
        return
    fh = max(12.0, float(fm.height()))
    t = time.monotonic()
    emit_in = _ease_out_cubic(min(1.0, max(0.0, age / 0.45)))
    anchors = _get_bubble_anchors(ch, font, fm)
    max_bubbles = 3 if run_len >= 3 else 4
    size_muls = (0.122, 0.072, 0.098, 0.058)
    rise_muls = (1.02, 0.78, 0.92, 0.68)

    for b_idx in range(min(max_bubbles, len(anchors))):
        ax_off, ay_off = anchors[b_idx]
        cycle_sec = 2.05 + 0.34 * ((char_idx + b_idx * 2) % 3)
        p = ((t / cycle_sec) + char_idx * 0.27 + b_idx * 0.26) % 1.0

        base_r = max(2.2, fh * size_muls[(char_idx + b_idx) % len(size_muls)])
        rise_dist = max(24.0, fh * rise_muls[(char_idx + b_idx) % len(rise_muls)])
        wobble_amp = max(2.8, fh * (0.095 + 0.035 * (b_idx % 2)))
        start_x = draw_x + ax_off
        start_y = baseline_y + ay_off

        if p < 0.16:
            sp = p / 0.16
            sc = _ease_out_back(sp, overshoot=1.35)
            rx = base_r * (0.20 + 0.80 * sc) * (1.0 + 0.10 * (1.0 - sp))
            ry = base_r * (0.20 + 0.80 * sc) * (1.0 - 0.08 * (1.0 - sp))
            _draw_bubble_shape(painter, start_x, start_y - sp * rise_dist * 0.08, rx, ry, fill_col, alpha=0.92 * sp * emit_in)
        elif p < 0.84:
            rp = (p - 0.16) / 0.68
            elev = (0.08 + 0.92 * (rp ** 1.15)) * rise_dist
            wobble_dir = 1.0 if ((char_idx + b_idx) % 2 == 0) else -1.0
            cx = start_x + wobble_dir * math.sin(rp * math.pi * 2.3 + b_idx * 1.4) * wobble_amp * (0.4 + 0.6 * rp)
            cy = start_y - elev
            squish = math.sin(rp * math.pi * 5.0 + char_idx) * 0.085
            grow = 0.96 + 0.14 * rp
            _draw_bubble_shape(painter, cx, cy, base_r * grow * (1.0 + squish), base_r * grow * (1.0 - squish), fill_col, alpha=0.96 * emit_in)
        else:
            pp = (p - 0.84) / 0.16
            wobble_dir = 1.0 if ((char_idx + b_idx) % 2 == 0) else -1.0
            cx = start_x + wobble_dir * math.sin(math.pi * 2.3 + b_idx * 1.4) * wobble_amp
            cy = start_y - rise_dist - pp * max(3.0, fh * 0.08)
            _draw_bubble_pop(painter, cx, cy, base_r * 1.10, pp, alpha=emit_in)


def _measure_styled_advance(fm: QFontMetrics, ch: str, fx: Optional[str]) -> float:
    cw = float(fm.horizontalAdvance(ch))
    if not fx:
        return cw
    fxs = set(_split_fx_set(fx))
    mul = 1.03
    if "big" in fxs:
        mul = 1.38
    elif "small" in fxs:
        mul = 0.86
    elif fxs & {"hollow", "hatch", "dashed"}:
        mul = 1.08
    elif "slash" in fxs:
        mul = 1.07
    elif fxs & {"box", "frame"}:
        mul = 1.05
    return cw * mul


def _fx_run_side_pad(fm: QFontMetrics, fx: Optional[str]) -> float:
    """群組型局部字元加工左右預留呼吸留白，支援多重疊加取最大安全間距。"""
    if not fx:
        return 0.0
    fxs = set(_split_fx_set(fx))
    h = float(fm.height())
    pad = 0.0
    if "box" in fxs:
        pad = max(pad, max(9.0, h * 0.22))
    if "frame" in fxs:
        pad = max(pad, max(10.0, h * 0.24))
    if "big" in fxs:
        pad = max(pad, max(4.5, h * 0.11))
    if "small" in fxs:
        pad = max(pad, max(5.0, h * 0.12))
    if "slash" in fxs or "strike" in fxs:
        pad = max(pad, max(5.5, h * 0.12))
    if "under" in fxs:
        pad = max(pad, max(3.0, h * 0.06))
    return pad


def _measure_styled_line_width(fm: QFontMetrics, styled_chars: List[Tuple[str, Optional[str]]], extra_gap: float = 0.0) -> float:
    if not styled_chars:
        return 0.0
    runs = _annotate_fx_runs(styled_chars)
    total = 0.0
    for ch, fx, r_idx, r_len in runs:
        pad = _fx_run_side_pad(fm, fx)
        if r_idx == 0:
            total += pad
        total += _measure_styled_advance(fm, ch, fx)
        if r_idx == r_len - 1:
            total += pad
    if extra_gap > 0.0 and len(styled_chars) > 1:
        total += extra_gap * (len(styled_chars) - 1)
    return total


def _draw_fx_run_backdrop(
    painter: QPainter,
    fx: str,
    run_x0: float,
    run_x1: float,
    baseline_y: float,
    fm: QFontMetrics,
    age: float,
    alpha: float,
) -> None:
    """在連續 {fx:詞組} 下層繪製現代日系 MV 底圖（支援多重疊加：星光呼吸柔光暈／雜誌反白底塊）。"""
    if alpha <= 0.02 or run_x1 <= run_x0 or not fx:
        return
    fxs = set(_split_fx_set(fx))
    asc = float(fm.ascent())
    desc = float(fm.descent())
    fh = float(fm.height())
    sc_mul = 1.28 if "big" in fxs else (0.76 if "small" in fxs else 1.0)

    if "star" in fxs:
        _body_a, glow_lvl = _star_twinkle_level(time.monotonic())
        cx = (run_x0 + run_x1) * 0.5
        cy = baseline_y - asc * 0.36 * sc_mul
        span_w = run_x1 - run_x0
        rad_x = max(fh * 0.85 * sc_mul, span_w * 0.62 + fh * (0.38 + 0.28 * glow_lvl) * sc_mul)
        rad_y = fh * (0.72 + 0.34 * glow_lvl) * sc_mul
        painter.save()
        painter.setOpacity(painter.opacity() * alpha * glow_lvl)
        painter.translate(cx, cy)
        painter.scale(1.0, rad_y / max(1.0, rad_x))
        rg = QRadialGradient(QPointF(0.0, 0.0), rad_x)
        rg.setColorAt(0.00, QColor(255, 252, 240, 108))
        rg.setColorAt(0.36, QColor(218, 232, 255, 52))
        rg.setColorAt(0.72, QColor(185, 210, 255, 16))
        rg.setColorAt(1.00, QColor(185, 210, 255, 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(rg))
        painter.drawEllipse(QPointF(0.0, 0.0), rad_x, rad_x)
        painter.restore()

    if "box" in fxs:
        mid_y = baseline_y - asc * 0.36
        top_y = mid_y - (asc * 0.58) * sc_mul
        bot_y = mid_y + (asc * 0.36 + desc * 0.60) * sc_mul
        rect_h = max(12.0, bot_y - top_y)
        wipe = _ease_out_cubic(min(1.0, max(0.0, age / 0.22)))
        pad_x = max(5.5, fh * 0.14)
        pad_y = max(2.2, fh * 0.055)
        full_rect = QRectF(run_x0 - pad_x, top_y - pad_y, (run_x1 - run_x0) + pad_x * 2.0, rect_h + pad_y * 2.0)
        cur_w = max(4.0, full_rect.width() * wipe)
        plate = QRectF(full_rect.left(), full_rect.top(), cur_w, full_rect.height())

        painter.save()
        painter.setOpacity(painter.opacity() * alpha)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(5, 8, 16, 130))
        painter.drawRoundedRect(plate.translated(2.2, 2.8), 2.5, 2.5)
        painter.setBrush(QColor("#f4f6fa"))
        painter.drawRoundedRect(plate, 2.5, 2.5)
        painter.restore()


def _draw_fx_run_overlay(
    painter: QPainter,
    fx: str,
    run_x0: float,
    run_x1: float,
    baseline_y: float,
    fm: QFontMetrics,
    age: float,
    alpha: float,
    outline_width: float = 0.0,
    fill_col: Optional[QColor] = None,
) -> None:
    """在連續 {fx:詞組} 上層繪製現代日系 MV 向量線條（支援多重疊加：底線／刪除線／角標 ⌜⌟／幾何斜切）。"""
    if alpha <= 0.02 or run_x1 <= run_x0 or not fx:
        return
    fxs = set(_split_fx_set(fx))
    asc = float(fm.ascent())
    desc = float(fm.descent())
    fh = float(fm.height())
    has_outline = outline_width > 0.2
    line_col = QColor(fill_col) if (fill_col is not None and fill_col.isValid()) else QColor("#ffffff")
    if "box" in fxs:
        line_col = QColor("#0c1018")
    sc_mul = 1.28 if "big" in fxs else (0.76 if "small" in fxs else 1.0)
    mid_y = baseline_y - asc * 0.36

    if "under" in fxs:
        wipe = _ease_out_cubic(min(1.0, max(0.0, age / 0.26)))
        y1 = mid_y + (asc * 0.36 + max(4.5, desc * 0.62)) * sc_mul
        y2 = y1 + max(3.4, fh * 0.088)
        lx0 = run_x0 - max(2.0, fh * 0.04)
        lx1 = lx0 + ((run_x1 - run_x0) + max(4.0, fh * 0.08)) * wipe
        if lx1 - lx0 > 2.0:
            w_main = max(1.8, fh * 0.052)
            w_sub = max(0.95, fh * 0.024)
            painter.save()
            painter.setOpacity(painter.opacity() * alpha)
            if has_outline and "box" not in fxs:
                painter.setPen(QPen(QColor(8, 11, 18, 175), w_main + 2.0, Qt.SolidLine, Qt.FlatCap))
                painter.drawLine(QPointF(lx0, y1), QPointF(lx1, y1))
            painter.setPen(QPen(line_col, w_main, Qt.SolidLine, Qt.FlatCap))
            painter.drawLine(QPointF(lx0, y1), QPointF(lx1, y1))

            sub_wipe = _ease_out_cubic(min(1.0, max(0.0, (age - 0.06) / 0.24)))
            sub_x1 = lx0 + (lx1 - lx0) * 0.88 * sub_wipe
            if sub_x1 - lx0 > 2.0:
                sc_sub = QColor(line_col)
                sc_sub.setAlpha(155)
                painter.setPen(QPen(sc_sub, w_sub, Qt.SolidLine, Qt.FlatCap))
                painter.drawLine(QPointF(lx0, y2), QPointF(sub_x1, y2))
            painter.restore()

    if "strike" in fxs:
        # 日系 MV 反話刪除線：俐落微斜主線由左至右一筆劃過＋極細平行微線
        wipe = _ease_out_cubic(min(1.0, max(0.0, age / 0.24)))
        sx0 = run_x0 - max(4.0, fh * 0.10)
        sx1_full = run_x1 + max(4.0, fh * 0.10)
        sx1 = sx0 + (sx1_full - sx0) * wipe
        if sx1 - sx0 > 2.0:
            tilt_dy = max(1.5, min(5.0, (sx1_full - sx0) * 0.028))
            y_start = mid_y + tilt_dy
            y_end = mid_y - tilt_dy * ((sx1 - sx0) / max(1.0, sx1_full - sx0))
            w_st = max(1.6, fh * 0.046)
            painter.save()
            painter.setOpacity(painter.opacity() * alpha)
            if has_outline and "box" not in fxs:
                painter.setPen(QPen(QColor(8, 11, 18, 170), w_st + 2.0, Qt.SolidLine, Qt.FlatCap))
                painter.drawLine(QPointF(sx0, y_start), QPointF(sx1, y_end))
            painter.setPen(QPen(line_col, w_st, Qt.SolidLine, Qt.FlatCap))
            painter.drawLine(QPointF(sx0, y_start), QPointF(sx1, y_end))

            # 第二道極細平行手寫微痕（增加日系 MV 排版層次）
            w2 = max(0.8, fh * 0.020)
            c2 = QColor(line_col)
            c2.setAlpha(125)
            off2 = max(2.6, fh * 0.072)
            painter.setPen(QPen(c2, w2, Qt.SolidLine, Qt.FlatCap))
            painter.drawLine(QPointF(sx0 + 2.0, y_start + off2), QPointF(sx1 - 1.0, y_end + off2))
            painter.restore()

    if "frame" in fxs:
        # 極簡日系取景角標 ⌜ ⌟：純淨幾何細直角微距收合定位（無花俏發光點）
        snap = _ease_out_cubic(min(1.0, max(0.0, age / 0.26)))
        expand = (1.0 - snap) * 7.0
        pad_x = max(7.0, fh * 0.18) + expand
        top_y = mid_y - (asc * 0.60 + max(3.5, fh * 0.08)) * sc_mul - expand * 0.45
        bot_y = mid_y + (asc * 0.36 + desc * 0.65 + max(2.5, fh * 0.06)) * sc_mul + expand * 0.45
        x0 = run_x0 - pad_x
        x1 = run_x1 + pad_x
        arm = max(7.5, min(14.0, fh * 0.26))
        sub_arm = arm * 0.42
        w_f = max(1.15, min(1.85, fh * 0.032))
        fc = QColor("#ffffff") if "box" in fxs else QColor(line_col)

        painter.save()
        painter.setOpacity(painter.opacity() * alpha)
        if has_outline:
            bp = QPen(QColor(8, 11, 18, 155), w_f + 1.6, Qt.SolidLine, Qt.SquareCap, Qt.MiterJoin)
            painter.setPen(bp)
            painter.drawLine(QPointF(x0, top_y + arm), QPointF(x0, top_y))
            painter.drawLine(QPointF(x0, top_y), QPointF(x0 + arm, top_y))
            painter.drawLine(QPointF(x1 - arm, bot_y), QPointF(x1, bot_y))
            painter.drawLine(QPointF(x1, bot_y), QPointF(x1, bot_y - arm))

        fc_main = QColor(fc)
        fc_main.setAlpha(232)
        painter.setPen(QPen(fc_main, w_f, Qt.SolidLine, Qt.SquareCap, Qt.MiterJoin))
        # 左上 ⌜、右下 ⌟
        painter.drawLine(QPointF(x0, top_y + arm), QPointF(x0, top_y))
        painter.drawLine(QPointF(x0, top_y), QPointF(x0 + arm, top_y))
        painter.drawLine(QPointF(x1 - arm, bot_y), QPointF(x1, bot_y))
        painter.drawLine(QPointF(x1, bot_y), QPointF(x1, bot_y - arm))

        # 另兩角極細短定位線
        fc_sub = QColor(fc)
        fc_sub.setAlpha(120)
        painter.setPen(QPen(fc_sub, max(0.85, w_f * 0.72), Qt.SolidLine, Qt.SquareCap))
        painter.drawLine(QPointF(x0, bot_y - sub_arm), QPointF(x0, bot_y))
        painter.drawLine(QPointF(x0, bot_y), QPointF(x0 + sub_arm, bot_y))
        painter.drawLine(QPointF(x1 - sub_arm, top_y), QPointF(x1, top_y))
        painter.drawLine(QPointF(x1, top_y), QPointF(x1, top_y + sub_arm))
        painter.restore()

    if "slash" in fxs:
        wipe = _ease_out_cubic(min(1.0, max(0.0, age / 0.20)))
        cx = (run_x0 + run_x1) * 0.5
        cy = baseline_y - asc * 0.34
        half_w = ((run_x1 - run_x0) * 0.5 + max(9.0, fh * 0.22)) * wipe
        if half_w <= 2.0:
            return
        slope = -0.22
        p0 = QPointF(cx - half_w, cy - half_w * slope)
        p1 = QPointF(cx + half_w, cy + half_w * slope)

        painter.save()
        painter.setOpacity(painter.opacity() * alpha)
        if has_outline:
            painter.setPen(QPen(QColor(8, 11, 18, 170), max(2.8, fh * 0.070), Qt.SolidLine, Qt.FlatCap))
            painter.drawLine(p0, p1)
        g_core = QLinearGradient(p0, p1)
        g_core.setColorAt(0.00, QColor(255, 255, 255, 0))
        g_core.setColorAt(0.14, QColor(255, 255, 255, 240))
        g_core.setColorAt(0.86, QColor(255, 255, 255, 240))
        g_core.setColorAt(1.00, QColor(255, 255, 255, 0))
        painter.setPen(QPen(QBrush(g_core), max(1.3, fh * 0.032), Qt.SolidLine, Qt.FlatCap))
        painter.drawLine(p0, p1)
        painter.restore()


def _draw_fx_char(
    painter: QPainter,
    ch: str,
    fx: Optional[str],
    char_idx: int,
    x: float,
    baseline_y: float,
    font: QFont,
    fill_brush,
    outline_color: QColor,
    outline_width: float,
    glow_color: Optional[QColor],
    adv_w: float,
    run_idx: int = 0,
    run_len: int = 1,
    is_vertical: bool = False,
    age: float = 9.9,
) -> None:
    """
    4 層可自由疊加的現代日系 MV 局部字詞引擎（支援單一 {fx:字} 與任意組合 {fx1+fx2:字}）：
      Layer 0：縮放／水中微浮變換（big / small / bubble / focus）
      Layer 1：後方疊影與光學層（echo / rgb / star 同步呼吸外光暈）
      Layer 2：字元本體樣式（box / slash / hollow / hatch / dashed / focus / 標準字體）
      Layer 3：可疊加標註與詩意微粒（dot / under直排 / melt / bubble / snow）
    嚴格遵守使用者的字體顏色與無外框線（outline_width=0）設定。
    """
    if not ch:
        return
    if fx is None:
        _draw_outlined_text(painter, ch, x, baseline_y, font, fill_brush, outline_color, outline_width, glow_color)
        return

    fxs = set(_split_fx_set(fx))
    if not fxs:
        _draw_outlined_text(painter, ch, x, baseline_y, font, fill_brush, outline_color, outline_width, glow_color)
        return

    fm = QFontMetrics(font)
    raw_cw = float(fm.horizontalAdvance(ch))
    fh = float(fm.height())
    asc = float(fm.ascent())
    draw_x = x + (adv_w - raw_cw) * 0.5
    char_cx = draw_x + raw_cw * 0.5
    char_cy = baseline_y - asc * 0.36
    t = time.monotonic()
    has_outline = outline_width > 0.2
    fill_col = fill_brush.color() if isinstance(fill_brush, QBrush) and fill_brush.color().isValid() else QColor("#ffffff")

    # === Layer 0：計算組合縮放與位移變換（big / small / bubble 水中微浮 / focus 鏡頭呼吸）===
    sc = 1.0
    dy_shift = 0.0
    rot_deg = 0.0
    if "big" in fxs:
        pop_t = min(1.0, max(0.0, (age - run_idx * 0.04) / 0.26))
        sc = 1.36 * (0.76 + 0.24 * _ease_out_back(pop_t, overshoot=1.45)) if pop_t < 1.0 else 1.36
        dy_shift -= fh * 0.04
    elif "small" in fxs:
        sc = 0.72
        dy_shift += fh * 0.02

    if "bubble" in fxs:
        dy_shift += math.sin(t * 2.6 + char_idx * 1.15) * max(1.5, fh * 0.052)
        rot_deg += math.sin(t * 1.85 + char_idx * 1.45) * 1.5

    blur_amt = 0.0
    if "focus" in fxs:
        if age < 0.64:
            blur_amt = (1.0 - _ease_out_cubic(max(0.0, age) / 0.64)) ** 1.35
            sc *= (1.0 + 0.045 * blur_amt)

    # 預先計算 star 同步呼吸曲線（讓星光呼吸能與 hollow / big / echo / melt 任意疊加）
    star_body_a = 1.0
    star_glow_lvl = 0.0
    if "star" in fxs:
        star_body_a, star_glow_lvl = _star_twinkle_level(t)

    # 是否為純輪廓字形（讓 echo / rgb / star 自動跟著用空心或實心）
    is_outline_style = bool(fxs & {"hollow", "hatch", "dashed"})
    path = QPainterPath()
    path.addText(QPointF(draw_x, baseline_y), font, ch)

    painter.save()
    if abs(dy_shift) > 0.01 or abs(rot_deg) > 0.01 or abs(sc - 1.0) > 0.004:
        painter.translate(char_cx, char_cy + dy_shift)
        if abs(rot_deg) > 0.01:
            painter.rotate(rot_deg)
        if abs(sc - 1.0) > 0.004:
            painter.scale(sc, sc)
        painter.translate(-char_cx, -char_cy)

    # 直排反白底塊（橫排由 Pass 1 統一繪製連貫底塊）
    if "box" in fxs and is_vertical:
        pad_x = max(5.0, fh * 0.14)
        pad_y = max(2.0, fh * 0.05)
        plate = QRectF(draw_x - pad_x, baseline_y - asc * 0.94 - pad_y, raw_cw + pad_x * 2.0, fh * 0.96 + pad_y * 2.0)
        painter.save()
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#f4f6fa"))
        painter.drawRoundedRect(plate, 2.5, 2.5)
        painter.restore()

    # === Layer 1：後方疊影與光學層（echo / rgb / star 外光暈）===
    if "echo" in fxs and "box" not in fxs:
        # 2 層柔和向外擴散的迴聲餘韻疊影（自動跟隨實心或空心樣式）
        for e_k in range(2):
            ep = (t * 0.56 + e_k * 0.50) % 1.0
            e_sc = 1.02 + 0.22 * _ease_out_cubic(ep)
            e_a = 0.34 * ((1.0 - ep) ** 1.45)
            if e_a > 0.015:
                painter.save()
                painter.setOpacity(painter.opacity() * e_a)
                painter.translate(char_cx, char_cy - ep * fh * 0.07)
                painter.scale(e_sc, e_sc)
                painter.translate(-char_cx, -char_cy)
                ec = QColor(fill_col)
                if is_outline_style:
                    painter.strokePath(path, QPen(ec, max(0.85, min(1.45, fh * 0.022)), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                else:
                    painter.fillPath(path, QBrush(ec))
                painter.restore()

    if "rgb" in fxs and "box" not in fxs:
        # 克制復古底片 1.5px 光學青／微紅色差（字元本體依然 100% 銳利清晰）
        rgb_off = max(1.2, min(2.4, fh * 0.038)) * (0.78 + 0.22 * math.sin(t * 2.4 + char_idx * 0.6))
        painter.save()
        painter.setOpacity(painter.opacity() * 0.56)
        for ox_rgb, oy_rgb, c_rgb in (
            (-rgb_off, -rgb_off * 0.18, QColor(92, 224, 255, 215)),
            (rgb_off, rgb_off * 0.18, QColor(255, 102, 142, 210)),
        ):
            painter.save()
            painter.translate(ox_rgb, oy_rgb)
            if is_outline_style:
                painter.strokePath(path, QPen(c_rgb, max(0.9, min(1.5, fh * 0.022)), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            else:
                painter.fillPath(path, QBrush(c_rgb))
            painter.restore()
        painter.restore()

    if "star" in fxs and "box" not in fxs:
        if is_vertical:
            rad = fh * (0.72 + 0.30 * star_glow_lvl)
            painter.save()
            painter.setOpacity(painter.opacity() * star_glow_lvl)
            rg = QRadialGradient(QPointF(char_cx, char_cy), rad)
            rg.setColorAt(0.00, QColor(255, 252, 240, 102))
            rg.setColorAt(0.45, QColor(218, 232, 255, 42))
            rg.setColorAt(1.00, QColor(185, 210, 255, 0))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(rg))
            painter.drawEllipse(QPointF(char_cx, char_cy), rad, rad)
            painter.restore()
        bloom_scale = 0.72 + 0.55 * star_glow_lvl
        for w_mul, a_base in ((0.44, 14), (0.30, 22), (0.19, 34), (0.11, 50), (0.055, 72)):
            bw = max(1.6, fh * w_mul * bloom_scale)
            ba = int(a_base * star_glow_lvl)
            if ba > 1:
                painter.strokePath(path, QPen(QColor(238, 246, 255, ba), bw, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))

    # === Layer 2：字元本體樣式（互斥主體層，依設計優先序選擇）===
    body_opacity_mul = star_body_a * (0.80 if "strike" in fxs else 1.0)
    painter.save()
    if body_opacity_mul < 0.999:
        painter.setOpacity(painter.opacity() * max(0.18, body_opacity_mul))

    if "box" in fxs:
        painter.fillPath(path, QBrush(QColor("#0c1018")))
    elif "slash" in fxs:
        rel = (run_idx + 0.5) - run_len * 0.5
        cut_y_mid = char_cy - rel * raw_cw * 0.22
        slope = -0.22
        xL = draw_x - raw_cw * 0.6
        xR = draw_x + raw_cw * 1.6
        yL = cut_y_mid + (xL - char_cx) * slope
        yR = cut_y_mid + (xR - char_cx) * slope
        yTop = baseline_y - asc - fh * 0.6
        yBot = baseline_y + fm.descent() + fh * 0.6
        upper_clip = QPainterPath()
        upper_clip.moveTo(xL, yTop); upper_clip.lineTo(xR, yTop); upper_clip.lineTo(xR, yR); upper_clip.lineTo(xL, yL); upper_clip.closeSubpath()
        lower_clip = QPainterPath()
        lower_clip.moveTo(xL, yL); lower_clip.lineTo(xR, yR); lower_clip.lineTo(xR, yBot); lower_clip.lineTo(xL, yBot); lower_clip.closeSubpath()
        split_p = _ease_out_cubic(min(1.0, max(0.0, age / 0.24)))
        shift = max(2.1, fh * 0.062) * split_p
        thin_out = _scale_outline_w(outline_width, 0.72, 1.4)
        painter.save(); painter.setClipPath(upper_clip); painter.translate(shift, -shift * 0.55)
        _draw_outlined_text(painter, ch, draw_x, baseline_y, font, fill_brush, outline_color, thin_out, None)
        painter.restore()
        painter.save(); painter.setClipPath(lower_clip); painter.translate(-shift, shift * 0.55); painter.setOpacity(painter.opacity() * 0.84)
        _draw_outlined_text(painter, ch, draw_x, baseline_y, font, fill_brush, outline_color, thin_out, None)
        painter.restore()
    elif "hatch" in fxs:
        rim_w = max(0.90, min(1.55, fh * 0.022))
        if has_outline:
            painter.fillPath(path, QColor(8, 11, 18, 118))
            painter.strokePath(path, QPen(QColor(8, 11, 18, 175), rim_w + max(1.0, fh * 0.018), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        br = path.boundingRect()
        if not br.isEmpty():
            step = max(3.2, fh * 0.078)
            stroke_w = max(0.75, min(1.25, fh * 0.019))
            drift = (t * 7.5) % step
            hc = QColor(fill_col); hc.setAlpha(228)
            painter.save(); painter.setClipPath(path)
            painter.setPen(QPen(hc, stroke_w, Qt.SolidLine, Qt.FlatCap))
            x0, y0 = br.left() - step, br.top() - step
            w_span, h_span = br.width() + step * 2.0, br.height() + step * 2.0
            d = -h_span
            while d <= w_span + h_span:
                sx = x0 + d + drift
                painter.drawLine(QPointF(sx, y0 + h_span), QPointF(sx + h_span, y0))
                d += step
            painter.restore()
        painter.strokePath(path, QPen(fill_col, rim_w, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    elif "dashed" in fxs:
        rim_w = max(0.85, min(1.45, fh * 0.021))
        mist_a = int(20 + 11 * (0.5 + 0.5 * math.sin(t * 2.2 + char_idx * 0.55)))
        mc = QColor(fill_col); mc.setAlpha(mist_a)
        painter.fillPath(path, QBrush(mc))
        dash_len = max(2.6, min(4.2, fh * 0.068))
        gap_len = max(2.2, min(3.6, fh * 0.056))
        dash_pattern = [dash_len / max(0.6, rim_w), gap_len / max(0.6, rim_w)]
        dash_off = -((t * 3.6) % (dash_pattern[0] + dash_pattern[1]))
        if has_outline:
            bp = QPen(QColor(8, 11, 18, 155), rim_w + max(0.9, fh * 0.016), Qt.CustomDashLine, Qt.FlatCap, Qt.RoundJoin)
            bp.setDashPattern(dash_pattern); bp.setDashOffset(dash_off)
            painter.strokePath(path, bp)
        fc = QColor(fill_col); fc.setAlpha(232)
        fp = QPen(fc, rim_w, Qt.CustomDashLine, Qt.FlatCap, Qt.RoundJoin)
        fp.setDashPattern(dash_pattern); fp.setDashOffset(dash_off)
        painter.strokePath(path, fp)
    elif "hollow" in fxs:
        rim_w = max(0.85, min(1.55, fh * 0.022))
        if has_outline:
            painter.strokePath(path, QPen(QColor(8, 11, 18, 165), rim_w + max(1.0, fh * 0.018), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.strokePath(path, QPen(fill_col, rim_w, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    elif "focus" in fxs and blur_amt > 0.03:
        _draw_rack_focus_glyph(painter, ch, draw_x, baseline_y, font, fm, fill_brush, outline_color, outline_width, blur_amt)
    else:
        out_mul = 0.62 if "small" in fxs else 0.76
        out_min = 1.2 if "small" in fxs else 1.4
        _draw_outlined_text(
            painter, ch, draw_x, baseline_y, font,
            fill_brush, outline_color, _scale_outline_w(outline_width, out_mul, out_min), None,
        )

    # 字體內部微效果：star 波峰點亮 / bubble 字內微汽水泡
    if "star" in fxs and not is_outline_style and "box" not in fxs:
        peak = max(0.0, (star_glow_lvl - 0.52) / 0.48)
        if peak > 0.04:
            painter.fillPath(path, QColor(255, 255, 255, int(125 * peak)))

    if "bubble" in fxs and ch.strip() and not is_outline_style and "box" not in fxs:
        painter.save()
        painter.setClipPath(path)
        for m_i in range(4):
            mp = (t * (0.58 + m_i * 0.14) + char_idx * 0.33 + m_i * 0.27) % 1.0
            mx = draw_x + raw_cw * (0.16 + 0.22 * m_i) + math.sin(mp * 6.0 + m_i) * (raw_cw * 0.05)
            my = baseline_y + fm.descent() * 0.3 - mp * (asc * 1.08)
            mr = max(1.0, fh * (0.032 + 0.016 * (m_i % 2)))
            ma = int(115 * math.sin(mp * math.pi))
            if ma > 8:
                painter.setPen(QPen(QColor(255, 255, 255, min(220, ma + 65)), 0.85))
                painter.setBrush(QColor(150, 222, 255, ma))
                painter.drawEllipse(QPointF(mx, my), mr, mr)
        painter.restore()
    painter.restore()

    # === Layer 3：可自由疊加的標註與詩意微粒（dot / under直排 / melt / bubble / snow）===
    if "dot" in fxs and ch.strip():
        dot_t = min(1.0, max(0.0, (age - run_idx * 0.055) / 0.22))
        dot_sc = _ease_out_back(dot_t, overshoot=1.65) if dot_t < 1.0 else 1.0
        if dot_sc > 0.05:
            dot_r = max(2.3, fh * 0.066) * dot_sc
            if is_vertical:
                bx, by = draw_x + raw_cw + max(6.5, fh * 0.16), char_cy
            else:
                bx, by = char_cx, baseline_y - asc * 1.04 - max(4.0, fh * 0.095)
            painter.save()
            painter.setPen(QPen(QColor(8, 11, 18, 180), 1.4) if has_outline else Qt.NoPen)
            painter.setBrush(fill_col)
            painter.drawEllipse(QPointF(bx, by), dot_r, dot_r)
            painter.restore()

    if "under" in fxs and is_vertical and ch.strip():
        lx = draw_x + raw_cw + max(5.0, fh * 0.12)
        painter.save()
        painter.setPen(QPen(fill_col, max(1.6, fh * 0.045), Qt.SolidLine, Qt.FlatCap))
        painter.drawLine(QPointF(lx, baseline_y - asc * 0.88), QPointF(lx, baseline_y + fm.descent() * 0.45))
        painter.restore()

    if "strike" in fxs and is_vertical and ch.strip():
        painter.save()
        painter.setPen(QPen(fill_col, max(1.5, fh * 0.042), Qt.SolidLine, Qt.FlatCap))
        painter.drawLine(QPointF(char_cx, baseline_y - asc * 0.90), QPointF(char_cx, baseline_y + fm.descent() * 0.50))
        painter.restore()

    if "melt" in fxs:
        _draw_melt_overlay(painter, ch, char_idx, draw_x, baseline_y, font, fm, fill_col, age, run_len=run_len)

    if "bubble" in fxs:
        _draw_bubble_overlay(painter, ch, char_idx, draw_x, baseline_y, font, fm, fill_col, age, run_len=run_len)

    if "snow" in fxs:
        _draw_snow_overlay(painter, ch, char_idx, draw_x, baseline_y, raw_cw, fh, asc, age, run_len=run_len)

    painter.restore()


def _draw_horizontal_styled_seq(
    painter: QPainter,
    runs: List[Tuple[str, Optional[str], int, int]],
    start_x: float,
    baseline_y: float,
    font: QFont,
    fm: QFontMetrics,
    fill_brush,
    outline_color: QColor,
    outline_width: float,
    glow_color: Optional[QColor],
    extra_gap: float = 0.0,
    age: float = 9.9,
    char_transform_fn=None,
) -> None:
    """
    統一繪製含群組局部字元排版加工（底圖 → 字元 → 上層向量線條）的橫式文字序列。
    完整支援多重疊加（例 {big+box+dot:詞組}、{big+melt:眼淚}、{hollow+star:星光}）。
    """
    positions: List[Tuple[float, float]] = []
    run_spans: List[Tuple[str, float, float, int, int]] = []
    cur_x = start_x
    cur_run_fx = None
    cur_run_x0 = 0.0
    cur_run_start = 0

    for i, (ch, fx, r_idx, r_len) in enumerate(runs):
        pad = _fx_run_side_pad(fm, fx)
        if r_idx == 0 and fx is not None:
            cur_x += pad
            cur_run_fx = fx
            cur_run_x0 = cur_x
            cur_run_start = i
        cw = _measure_styled_advance(fm, ch, fx)
        positions.append((cur_x, cw))
        cur_x += cw
        if r_idx == r_len - 1 and fx is not None:
            run_spans.append((cur_run_fx, cur_run_x0, cur_x, cur_run_start, i))
            cur_x += pad
            cur_run_fx = None
        if extra_gap > 0.0 and i < len(runs) - 1:
            cur_x += extra_gap

    char_states = []
    for i, (ch, fx, r_idx, r_len) in enumerate(runs):
        cx, cw = positions[i]
        if char_transform_fn is not None:
            st = char_transform_fn(i, ch, fx, cx, cw)
        else:
            st = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0)
        char_states.append(st)

    fill_col = fill_brush.color() if isinstance(fill_brush, QBrush) and fill_brush.color().isValid() else QColor("#ffffff")

    # Pass 1：群組下層底圖（box 反白、star 同步呼吸柔光暈）
    for fx, rx0, rx1, si, ei in run_spans:
        fxs = set(_split_fx_set(fx))
        if not (fxs & {"box", "star"}):
            continue
        alphas = [char_states[k][0] for k in range(si, ei + 1)]
        max_a = max(alphas) if alphas else 0.0
        if max_a > 0.02:
            _draw_fx_run_backdrop(painter, fx, rx0, rx1, baseline_y, fm, age, max_a)

    # Pass 2：逐字繪製本體與可疊加粒子層
    _STEADY_Y_FX = {"box", "under", "strike", "frame", "slash", "dot", "small"}
    _STEADY_ROT_FX = {"box", "under", "strike", "frame", "slash", "dot", "big", "small"}
    for i, (ch, fx, r_idx, r_len) in enumerate(runs):
        alpha, dx, dy, rot, sc, rest_dy = char_states[i]
        if alpha <= 0.01:
            continue
        cx, cw = positions[i]
        fxs = set(_split_fx_set(fx))
        use_rest_dy = 0.0 if (fxs & _STEADY_Y_FX) else rest_dy
        use_rot = 0.0 if (fxs & _STEADY_ROT_FX) else rot
        char_cx = cx + cw * 0.5
        char_cy = baseline_y + use_rest_dy - fm.ascent() * 0.35

        painter.save()
        if alpha < 0.999:
            painter.setOpacity(painter.opacity() * max(0.0, min(1.0, alpha)))
        if abs(dx) > 0.01 or abs(dy) > 0.01 or abs(use_rot) > 0.01 or abs(sc - 1.0) > 0.004:
            painter.translate(char_cx + dx, char_cy + dy)
            if abs(use_rot) > 0.01:
                painter.rotate(use_rot)
            if abs(sc - 1.0) > 0.004:
                painter.scale(sc, sc)
            painter.translate(-char_cx, -char_cy)
        _draw_fx_char(
            painter, ch, fx, i, cx, baseline_y + use_rest_dy, font,
            fill_brush, outline_color, outline_width, glow_color, cw,
            run_idx=r_idx, run_len=r_len, is_vertical=False, age=age,
        )
        painter.restore()

    # Pass 3：群組上層向量線條（under 雙細底線、strike 刪除線、frame 角標 ⌜⌟、slash 幾何斜切細線）
    for fx, rx0, rx1, si, ei in run_spans:
        fxs = set(_split_fx_set(fx))
        if not (fxs & {"under", "strike", "frame", "slash"}):
            continue
        alphas = [char_states[k][0] for k in range(si, ei + 1)]
        max_a = max(alphas) if alphas else 0.0
        if max_a > 0.02:
            _draw_fx_run_overlay(painter, fx, rx0, rx1, baseline_y, fm, age, max_a, outline_width=outline_width, fill_col=fill_col)


def _draw_animated_horizontal_line(
    painter: QPainter,
    text: str,
    x: float,
    baseline_y: float,
    font: QFont,
    fill_brush,
    outline_color: QColor,
    outline_width: float,
    glow_color: Optional[QColor],
    anim_mode: str,
    age: float,
    slide_dir: int,
) -> None:
    """套用 6 種橫式進場／動態動畫與局部字詞特效繪製單行字幕"""
    if not text:
        return
    styled = parse_styled_chars(text)
    if not styled:
        return
    runs = _annotate_fx_runs(styled)
    has_fx = any(fx is not None for _c, fx in styled)
    fm = QFontMetrics(font)
    plain_txt = "".join(c for c, _fx in styled)
    tw = _measure_styled_line_width(fm, styled) if has_fx else float(fm.horizontalAdvance(plain_txt))

    # 0. 逐字跳入錯落（保持整句水平不歪斜，逐字從左右／上下交錯彈性跳入並帶柔和錯落感）
    if anim_mode == "stagger_pop":
        n = max(1, len(runs))
        per_char_delay = min(0.065, 0.58 / n)
        extra_gap = max(1.5, fm.height() * 0.04)
        total_w = tw + extra_gap * max(0, n - 1)
        start_x = x - (total_w - tw) * 0.5

        def _stagger_tf(i, _ch, _fx, _cx, _cw):
            local_t = (age - i * per_char_delay) / 0.32
            if local_t <= 0.0:
                return (0.0, 0.0, 0.0, 0.0, 1.0, 0.0)
            eased_c = _ease_out_cubic(local_t)
            eased_b = _ease_out_back(local_t, overshoot=1.65)
            alpha = min(1.0, local_t / 0.35) if local_t < 1.0 else 1.0
            rest_dy = _STAGGER_OFFSETS[i % len(_STAGGER_OFFSETS)] * fm.height()
            rest_rot = _STAGGER_ROTATIONS[i % len(_STAGGER_ROTATIONS)]
            rest_sc = _STAGGER_SCALES[i % len(_STAGGER_SCALES)]
            hop_sign = 1.0 if (i % 2 == 0) else -1.0
            enter_dx = (1.0 - eased_c) * 14.0 * hop_sign
            enter_dy = (1.0 - eased_c) * 18.0 * hop_sign
            enter_rot = (1.0 - eased_c) * (-7.0 * hop_sign)
            cur_sc = rest_sc * (0.48 + 0.52 * eased_b) if local_t < 1.0 else rest_sc
            return (alpha, enter_dx, enter_dy, rest_rot + enter_rot, cur_sc, rest_dy)

        _draw_horizontal_styled_seq(
            painter, runs, start_x, baseline_y, font, fm,
            fill_brush, outline_color, outline_width, glow_color,
            extra_gap=extra_gap, age=age, char_transform_fn=_stagger_tf,
        )
        return

    # 1. 逐字打字機浮現 / 波浪韻律（逐字渲染）
    if anim_mode in ("typewriter", "wave_bounce") and age < 0.85:
        n = max(1, len(runs))
        per_char_delay = min(0.038, 0.34 / n)

        def _tw_tf(i, _ch, _fx, _cx, _cw):
            local_t = (age - i * per_char_delay) / 0.22
            if local_t <= 0.0:
                return (0.0, 0.0, 0.0, 0.0, 1.0, 0.0)
            eased = _ease_out_cubic(local_t)
            if anim_mode == "typewriter":
                dy = (1.0 - eased) * 10.0
                alpha = eased
            else:
                wave = math.sin(min(1.0, local_t) * math.pi) * 9.0
                dy = (1.0 - eased) * 12.0 - wave * 0.45
                alpha = min(1.0, eased * 1.15)
            return (alpha, 0.0, dy, 0.0, 1.0, 0.0)

        _draw_horizontal_styled_seq(
            painter, runs, x, baseline_y, font, fm,
            fill_brush, outline_color, outline_width, glow_color,
            age=age, char_transform_fn=_tw_tf,
        )
        return

    # 2. 整行進場動效（float_up / slide_side / zoom_bloom）
    if age < 0.42:
        eased = _ease_out_cubic(age / 0.36)
        painter.save()
        if anim_mode == "slide_side":
            dx = (1.0 - eased) * 42.0 * slide_dir
            painter.setOpacity(painter.opacity() * max(0.05, eased))
            painter.translate(dx, 0.0)
        elif anim_mode == "zoom_bloom":
            sc = 0.86 + 0.14 * eased
            cx = x + tw * 0.5
            cy = baseline_y - fm.ascent() * 0.35
            painter.setOpacity(painter.opacity() * max(0.05, eased))
            painter.translate(cx, cy)
            painter.scale(sc, sc)
            painter.translate(-cx, -cy)
        else:
            dy = (1.0 - eased) * 15.0
            painter.setOpacity(painter.opacity() * max(0.05, eased))
            painter.translate(0.0, dy)
        if has_fx:
            _draw_horizontal_styled_seq(
                painter, runs, x, baseline_y, font, fm,
                fill_brush, outline_color, outline_width, glow_color,
                age=age,
            )
        else:
            _draw_outlined_text(painter, plain_txt, x, baseline_y, font, fill_brush, outline_color, outline_width, glow_color)
        painter.restore()
        return

    # 進場結束後，wave_bounce 保持輕柔呼吸波動
    if anim_mode == "wave_bounce":
        phase = time.monotonic() * 3.8

        def _wave_tf(i, _ch, _fx, _cx, _cw):
            return (1.0, 0.0, math.sin(phase - i * 0.45) * 2.2, 0.0, 1.0, 0.0)

        _draw_horizontal_styled_seq(
            painter, runs, x, baseline_y, font, fm,
            fill_brush, outline_color, outline_width, glow_color,
            age=age, char_transform_fn=_wave_tf,
        )
        return

    if has_fx:
        _draw_horizontal_styled_seq(
            painter, runs, x, baseline_y, font, fm,
            fill_brush, outline_color, outline_width, glow_color,
            age=age,
        )
        return

    _draw_outlined_text(painter, plain_txt, x, baseline_y, font, fill_brush, outline_color, outline_width, glow_color)


def _draw_animated_vertical_column(
    painter: QPainter,
    text: str,
    col_cx: float,
    center_y: float,
    font: QFont,
    fill_brush,
    outline_color: QColor,
    outline_width: float,
    glow_color: Optional[QColor],
    anim_mode: str,
    age: float,
    slide_dir: int,
    max_height: float,
    letter_spacing: float = 0.0,
) -> Tuple[float, float]:
    """
    繪製直式（由上而下，超長句自動由右至左分欄）動態歌詞列，保證字距充裕絕不重疊。
    回傳 (total_height, used_width)。
    """
    if not text:
        return 0.0, 0.0

    styled_raw = parse_styled_chars(text)
    if not styled_raw:
        return 0.0, 0.0
    chars: List[Tuple[str, Optional[str]]] = [(_VERTICAL_CHAR_MAP.get(ch, ch), fx) for ch, fx in styled_raw]
    n = len(chars)
    avail = max(120.0, max_height - 44.0)

    # 先試著以原字級或溫和縮放（最低至 68%）單欄容納；若仍太長則自動分成兩欄（右到左）
    use_font = QFont(font)
    use_font.setLetterSpacing(QFont.AbsoluteSpacing, 0.0)
    base_pt = max(12, use_font.pointSize())

    def _calc_step(f: QFont) -> float:
        m = QFontMetrics(f)
        return max(16.0, float(m.height()) * 1.08 + outline_width * 0.45 + float(letter_spacing))

    step = _calc_step(use_font)
    columns: List[List[Tuple[str, Optional[str]]]] = [chars]

    if n * step > avail:
        # 嘗試溫和縮小字級讓單欄能完整且不擁擠地排下
        ratio = avail / (n * step)
        if ratio >= 0.72:
            new_pt = max(13, int(round(base_pt * ratio)))
            use_font.setPointSize(new_pt)
            step = _calc_step(use_font)
        else:
            # 句子較長或視窗較矮：自動拆成 2 欄（傳統直排：第一段在右、第二段在左）
            half = (n + 1) // 2
            columns = [chars[:half], chars[half:]]
            max_col_len = max(len(c) for c in columns)
            if max_col_len * step > avail:
                ratio2 = max(0.55, avail / (max_col_len * step))
                use_font.setPointSize(max(12, int(round(base_pt * ratio2))))
                step = _calc_step(use_font)

    fm = QFontMetrics(use_font)
    max_col_chars = max(len(c) for c in columns)
    total_h = step * max_col_chars
    col_gap = max(float(fm.height()) * 1.18 + outline_width, 26.0)
    used_w = col_gap * len(columns)

    # 整組進場變換（float_up / slide_side / zoom_bloom）
    whole_transform = anim_mode in ("float_up", "slide_side", "zoom_bloom") and age < 0.42
    if whole_transform:
        eased = _ease_out_cubic(age / 0.36)
        painter.save()
        painter.setOpacity(painter.opacity() * max(0.05, eased))
        if anim_mode == "slide_side":
            painter.translate(0.0, (1.0 - eased) * 34.0 * slide_dir)
        elif anim_mode == "zoom_bloom":
            sc = 0.86 + 0.14 * eased
            painter.translate(col_cx, center_y)
            painter.scale(sc, sc)
            painter.translate(-col_cx, -center_y)
        else:
            painter.translate((1.0 - eased) * 16.0, 0.0)

    per_char_delay = min(0.065, 0.60 / max(1, n)) if anim_mode == "stagger_pop" else min(0.036, 0.34 / max(1, n))
    phase = time.monotonic() * 3.8
    global_idx = 0

    for c_idx, col_chars in enumerate(columns):
        # 雙欄時：第 0 欄偏右，第 1 欄偏左
        if len(columns) == 1:
            x_center = col_cx
        else:
            x_center = col_cx + (0.5 - c_idx) * col_gap

        col_h = step * len(col_chars)
        top_y = center_y - col_h * 0.5

        for i, (ch, fx) in enumerate(col_chars):
            cw = float(fm.horizontalAdvance(ch))
            cx = x_center - cw * 0.5
            by = top_y + i * step + fm.ascent() * 0.88
            dx = 0.0
            dy = 0.0
            char_alpha = 1.0

            if anim_mode == "stagger_pop":
                local_t = (age - global_idx * per_char_delay) / 0.34
                if local_t <= 0.0:
                    global_idx += 1
                    continue
                eased_c = _ease_out_cubic(local_t)
                eased_b = _ease_out_back(local_t, overshoot=1.85)
                char_alpha = min(1.0, local_t / 0.38) if local_t < 1.0 else 1.0

                hop_sign = -1.0 if (global_idx % 2 == 0) else 1.0
                # 直式溫和左右交錯錯落（保持垂直中軸工整不歪斜）
                rest_dx = hop_sign * fm.height() * 0.14
                rest_rot = _STAGGER_ROTATIONS[global_idx % len(_STAGGER_ROTATIONS)]
                rest_sc = _STAGGER_SCALES[global_idx % len(_STAGGER_SCALES)]

                enter_dx = (1.0 - eased_c) * 20.0 * hop_sign
                enter_dy = (1.0 - eased_c) * 12.0
                enter_rot = (1.0 - eased_c) * (7.0 * hop_sign)
                cur_sc = rest_sc * (0.48 + 0.52 * eased_b) if local_t < 1.0 else rest_sc

                char_cx = cx + cw * 0.5 + rest_dx
                char_cy = by - fm.ascent() * 0.35

                painter.save()
                painter.setOpacity(painter.opacity() * max(0.0, min(1.0, char_alpha)))
                painter.translate(char_cx + enter_dx, char_cy + enter_dy)
                painter.rotate(rest_rot + enter_rot)
                painter.scale(cur_sc, cur_sc)
                painter.translate(-char_cx, -char_cy)
                _draw_fx_char(
                    painter, ch, fx, global_idx, cx + rest_dx, by, use_font, fill_brush, outline_color, outline_width, glow_color, cw,
                    is_vertical=True,
                )
                painter.restore()
                global_idx += 1
                continue

            if anim_mode in ("typewriter", "wave_bounce") and age < 0.85:
                local_t = (age - global_idx * per_char_delay) / 0.22
                if local_t <= 0.0:
                    global_idx += 1
                    continue
                eased = _ease_out_cubic(local_t)
                if anim_mode == "typewriter":
                    dx = (1.0 - eased) * 10.0
                    char_alpha = eased
                else:
                    wave = math.sin(min(1.0, local_t) * math.pi) * 8.0
                    dx = (1.0 - eased) * 10.0 - wave * 0.45
                    char_alpha = min(1.0, eased * 1.15)
            elif anim_mode == "wave_bounce":
                dx = math.sin(phase - global_idx * 0.45) * 2.0

            if char_alpha < 0.999:
                painter.save()
                painter.setOpacity(painter.opacity() * max(0.0, min(1.0, char_alpha)))
                _draw_fx_char(
                    painter, ch, fx, global_idx, cx + dx, by + dy, use_font, fill_brush, outline_color, outline_width, glow_color, cw,
                    is_vertical=True,
                )
                painter.restore()
            else:
                _draw_fx_char(
                    painter, ch, fx, global_idx, cx + dx, by + dy, use_font, fill_brush, outline_color, outline_width, glow_color, cw,
                    is_vertical=True,
                )
            global_idx += 1

    if whole_transform:
        painter.restore()
    return total_h, used_w


def _make_tinted_pixmap(src: QPixmap, color: QColor) -> QPixmap:
    """用指定純色重染透明底 QPixmap（供雜訊 RGB 色散殘影使用）。"""
    out = QPixmap(src.size())
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.drawPixmap(0, 0, src)
    p.setCompositionMode(QPainter.CompositionMode_SourceIn)
    p.fillRect(out.rect(), color)
    p.end()
    return out


def _compute_aligned_x(total_w: float, text_w: float, align: str, pad_x: float) -> float:
    if align == "left":
        return pad_x
    if align == "right":
        return max(pad_x, total_w - pad_x - text_w)
    return (total_w - text_w) * 0.5


def _make_spaced_font(family: str, pt: int, weight: int, letter_spacing: float) -> QFont:
    f = QFont(family, pt, weight)
    if abs(letter_spacing) > 0.01:
        f.setLetterSpacing(QFont.AbsoluteSpacing, float(letter_spacing))
    return f


def _draw_static_lyric_snapshot(
    painter: QPainter,
    w: float,
    h: float,
    cfg: dict,
    line_item: dict,
    orient: str,
    enter_anim_mode: str,
    slide_dir: int,
    size_override: Optional[int] = None,
) -> QRectF:
    """繪製單句完整定位後的歌詞（橫式或直式，含雙語副行），並回傳其視覺包圍框。"""
    txt = (line_item.get("text") or "").strip()
    if not txt:
        return QRectF()
    font_family = cfg.get("lyrics_font", "Microsoft JhengHei UI")
    base_size = max(14, int(size_override if size_override is not None else cfg.get("lyrics_size", 34)))
    accent_col = QColor(cfg.get("lyrics_accent", "#9bb7f7"))
    text_col = QColor(cfg.get("lyrics_text_color", "#f2f6ff"))
    out_col = QColor(cfg.get("lyrics_outline_color", "#0b0e17"))
    out_w = float(cfg.get("lyrics_outline_width", 5))
    if size_override is not None:
        out_w = _scale_outline_w(out_w, base_size / max(18.0, float(cfg.get("lyrics_size", 34))), 1.4)
    align = cfg.get("lyrics_align", "center")
    show_sub = bool(cfg.get("lyrics_show_sub", True))
    letter_sp = float(cfg.get("lyrics_letter_spacing", 0) or 0)
    if size_override is not None:
        letter_sp *= base_size / max(18.0, float(cfg.get("lyrics_size", 34)))
    sub = (line_item.get("sub_text") or "").strip() if show_sub else ""

    glow = QColor(accent_col)
    glow.setAlpha(145)
    keep_mode = "stagger_pop" if enter_anim_mode == "stagger_pop" else "none"

    if orient == "vertical":
        font = QFont(font_family, base_size, QFont.Bold)
        center_x = w * 0.50 + (base_size * 0.65 if sub else 0.0)
        center_y = h * 0.50
        total_h, used_w = _draw_animated_vertical_column(
            painter, txt, center_x, center_y, font, QBrush(text_col), out_col, out_w, glow,
            keep_mode, 9.9, slide_dir, h, letter_sp,
        )
        left_x = center_x - used_w * 0.62
        right_x = center_x + used_w * 0.62
        if sub:
            sf = QFont(font_family, max(10, int(base_size * 0.52)), QFont.DemiBold)
            sc = QColor(accent_col).lighter(124)
            sc.setAlpha(220)
            sub_cx = center_x - max(base_size * 1.55, used_w * 0.72)
            sub_h, sub_w = _draw_animated_vertical_column(
                painter, sub, sub_cx, center_y, sf, QBrush(sc), out_col, _scale_outline_w(out_w, 0.6, 1.5),
                None, "none", 9.9, slide_dir, h, letter_sp * 0.5,
            )
            left_x = min(left_x, sub_cx - sub_w * 0.6)
            total_h = max(total_h, sub_h)
        pad = out_w + 14.0
        return QRectF(
            max(0.0, left_x - pad),
            max(0.0, center_y - total_h * 0.5 - pad),
            min(w, (right_x - left_x) + pad * 2.0),
            min(h, total_h + pad * 2.0),
        )

    font = _make_spaced_font(font_family, base_size, QFont.Bold, letter_sp)
    fm = QFontMetrics(font)
    styled = parse_styled_chars(txt)
    tw = _measure_styled_line_width(fm, styled)
    tx = _compute_aligned_x(w, tw, align, 24.0)
    sub_shift = (base_size * 0.22) if sub else 0.0
    base_y = h * 0.50 - sub_shift + (fm.ascent() - fm.descent()) * 0.5
    _draw_animated_horizontal_line(
        painter, txt, tx, base_y, font, QBrush(text_col), out_col, out_w, glow, keep_mode, 9.9, slide_dir
    )
    top_y = base_y - fm.ascent() - fm.height() * 0.14
    bot_y = base_y + fm.descent() + fm.height() * 0.14
    left_x = tx - 14.0
    right_x = tx + tw + 14.0
    if sub:
        sf = _make_spaced_font(font_family, max(11, int(base_size * 0.52)), QFont.DemiBold, letter_sp * 0.5)
        sfm = QFontMetrics(sf)
        stw = float(sfm.horizontalAdvance(sub))
        stx = _compute_aligned_x(w, stw, align, 24.0)
        sc = QColor(accent_col).lighter(124)
        sc.setAlpha(220)
        sub_by = base_y + sfm.height() * 0.96
        _draw_outlined_text(painter, sub, stx, sub_by, sf, QBrush(sc), out_col, _scale_outline_w(out_w, 0.6, 1.5))
        left_x = min(left_x, stx - 10.0)
        right_x = max(right_x, stx + stw + 10.0)
        bot_y = max(bot_y, sub_by + sfm.descent() + 6.0)
    pad = out_w + 12.0
    return QRectF(
        max(0.0, left_x - pad),
        max(0.0, top_y - pad),
        min(w, (right_x - left_x) + pad * 2.0),
        min(h, (bot_y - top_y) + pad * 2.0),
    )


def _draw_exiting_lyric_line(
    painter: QPainter,
    w: float,
    h: float,
    cfg: dict,
    line_item: dict,
    orient: str,
    enter_anim_mode: str,
    exit_anim_mode: str,
    exit_p: float,
    slide_dir: int,
    cache: Optional[dict] = None,
    size_override: Optional[int] = None,
) -> None:
    """
    繪製 6 種獨立退場動畫（橫／直式皆適用，供 OBSLyricsWindow 與懸停預覽共用）：
      glitch_noise | fade_drift | scatter_out | slice_wipe | blur_expand | drop_fall
    """
    txt = (line_item.get("text") or "").strip()
    if not txt or exit_p >= 1.0:
        return
    p = max(0.0, min(1.0, float(exit_p)))
    ease = _ease_out_cubic(p)
    alpha = max(0.0, 1.0 - (p ** 1.35))
    if alpha <= 0.008 and exit_anim_mode not in ("glitch_noise", "scatter_out", "drop_fall"):
        return

    accent_col = QColor(cfg.get("lyrics_accent", "#9bb7f7"))
    text_col = QColor(cfg.get("lyrics_text_color", "#f2f6ff"))
    out_col = QColor(cfg.get("lyrics_outline_color", "#0b0e17"))
    font_family = cfg.get("lyrics_font", "Microsoft JhengHei UI")
    base_size = max(14, int(size_override if size_override is not None else cfg.get("lyrics_size", 34)))
    out_w = float(cfg.get("lyrics_outline_width", 5))
    if size_override is not None:
        out_w = _scale_outline_w(out_w, base_size / max(18.0, float(cfg.get("lyrics_size", 34))), 1.4)
    letter_sp = float(cfg.get("lyrics_letter_spacing", 0) or 0)
    if size_override is not None:
        letter_sp *= base_size / max(18.0, float(cfg.get("lyrics_size", 34)))
    align = cfg.get("lyrics_align", "center")

    # 1. 化作雜訊消散（Glitch / Noise Dissolve）
    if exit_anim_mode == "glitch_noise":
        iw, ih = max(16, int(round(w))), max(16, int(round(h)))
        cache_key = (
            txt,
            (line_item.get("sub_text") or "").strip(),
            iw,
            ih,
            orient,
            enter_anim_mode,
            font_family,
            base_size,
            cfg.get("lyrics_text_color"),
            cfg.get("lyrics_accent"),
            cfg.get("lyrics_outline_color"),
            int(round(out_w)),
            int(round(letter_sp)),
            align,
        )
        if cache is not None and cache.get("key") == cache_key:
            base_pix = cache["base"]
            cyan_pix = cache["cyan"]
            pink_pix = cache["pink"]
            bbox = cache["bbox"]
        else:
            base_pix = QPixmap(iw, ih)
            base_pix.fill(Qt.transparent)
            bp = QPainter(base_pix)
            bp.setRenderHint(QPainter.Antialiasing, True)
            bp.setRenderHint(QPainter.TextAntialiasing, True)
            bbox = _draw_static_lyric_snapshot(
                bp, float(iw), float(ih), cfg, line_item, orient, enter_anim_mode, slide_dir, size_override=size_override
            )
            bp.end()
            cyan_pix = _make_tinted_pixmap(base_pix, QColor(102, 232, 255, 220))
            pink_pix = _make_tinted_pixmap(base_pix, QColor(255, 108, 178, 210))
            if cache is not None:
                cache.clear()
                cache.update({"key": cache_key, "base": base_pix, "cyan": cyan_pix, "pink": pink_pix, "bbox": bbox})

        if bbox.isEmpty():
            return

        # 固定 26Hz 數位跳動節奏，質感俐落像真正的數位雜訊故障
        step_seed = int(p * 26.0)
        rng = random.Random(step_seed * 7919 + len(txt) * 137)

        bx = max(0.0, bbox.left())
        by = max(0.0, bbox.top())
        bw = max(8.0, min(w - bx, bbox.width()))
        bh = max(8.0, min(h - by, bbox.height()))

        painter.save()

        # Phase A：RGB 色散殘影（前 78% 階段）
        if p < 0.78:
            rgb_alpha = max(0.0, (1.0 - p / 0.78) * 0.58)
            shift_mag = (2.5 + 14.0 * p) * (0.65 + 0.7 * rng.random())
            painter.setOpacity(rgb_alpha)
            painter.drawPixmap(QPointF(-shift_mag, rng.uniform(-1.5, 1.5)), cyan_pix)
            painter.drawPixmap(QPointF(shift_mag, rng.uniform(-1.5, 1.5)), pink_pix)

        # Phase B：水平掃描線撕裂切片 + 漸進像素訊號遺失
        num_strips = max(10, min(22, int(bh / 4.5)))
        strip_h = bh / float(num_strips)
        base_fade = max(0.0, 1.0 - (p ** 1.15))

        for s_i in range(num_strips):
            # 每個切片有自己的訊號遺失門檻，隨進度越往後越多區塊斷訊消失
            slice_rng = random.Random(s_i * 997 + len(txt) * 31)
            dropout_at = 0.24 + 0.76 * slice_rng.random()
            if p > dropout_at:
                continue
            sy = by + s_i * strip_h
            jitter_prob = 0.35 + 0.55 * p
            dx = rng.uniform(-1.0, 1.0) * (5.0 + 34.0 * (p ** 1.15)) if rng.random() < jitter_prob else 0.0
            dy = rng.uniform(-1.5, 1.5) * p
            strip_alpha = base_fade * (0.45 + 0.55 * (1.0 - max(0.0, p - dropout_at + 0.35)))
            painter.setOpacity(max(0.0, min(1.0, strip_alpha)))
            src_r = QRectF(bx, sy, bw, strip_h + 0.6)
            dst_r = QRectF(bx + dx, sy + dy, bw, strip_h + 0.6)
            painter.drawPixmap(dst_r, base_pix, src_r)

        # Phase C：化作細碎數位雜訊微粒向外飄散消逝
        noise_intensity = math.sin(min(1.0, p) * math.pi)
        grain_count = int(28 + 68 * noise_intensity)
        painter.setPen(Qt.NoPen)
        palette = (
            QColor(text_col),
            QColor(accent_col),
            QColor(115, 236, 255),
            QColor(255, 128, 188),
        )
        for _ in range(grain_count):
            gx = bx + rng.uniform(-16.0 * p, bw + 16.0 * p)
            gy = by + rng.uniform(-10.0 * p, bh + 10.0 * p)
            gw = rng.choice((2.0, 3.0, 5.0, 8.0, 12.0)) * (1.0 - 0.35 * p)
            gh = rng.choice((1.5, 2.0, 3.0))
            col = QColor(rng.choice(palette))
            col.setAlpha(int(220 * noise_intensity * rng.uniform(0.35, 1.0)))
            painter.setBrush(col)
            painter.drawRect(QRectF(gx, gy, max(1.5, gw), gh))

        painter.restore()
        return

    # 2. 掃光擦除退場（Beam Wipe Out：光條緊貼文字寬高與起訖範圍，絕不掃出字體外或切到旁邊行）
    if exit_anim_mode == "slice_wipe":
        iw, ih = max(16, int(round(w))), max(16, int(round(h)))
        cache_key = (
            "wipe",
            txt,
            (line_item.get("sub_text") or "").strip(),
            iw,
            ih,
            orient,
            enter_anim_mode,
            font_family,
            base_size,
            cfg.get("lyrics_text_color"),
            cfg.get("lyrics_accent"),
            cfg.get("lyrics_outline_color"),
            int(round(out_w)),
            int(round(letter_sp)),
            align,
        )
        if cache is not None and cache.get("key") == cache_key:
            base_pix = cache["base"]
            bbox = cache["bbox"]
        else:
            base_pix = QPixmap(iw, ih)
            base_pix.fill(Qt.transparent)
            bp = QPainter(base_pix)
            bp.setRenderHint(QPainter.Antialiasing, True)
            bp.setRenderHint(QPainter.TextAntialiasing, True)
            bbox = _draw_static_lyric_snapshot(
                bp, float(iw), float(ih), cfg, line_item, orient, enter_anim_mode, slide_dir, size_override=size_override
            )
            bp.end()
            if cache is not None:
                cache.clear()
                cache.update({"key": cache_key, "base": base_pix, "bbox": bbox})

        if bbox.isEmpty():
            return

        # 緊貼字體實際高度／寬度（讓掃光條與文字本體差不多大小，不超出上下或左右留白）
        raw_w = max(8.0, bbox.width())
        raw_h = max(10.0, bbox.height())
        if orient == "vertical":
            trim_x = min(raw_w * 0.26, out_w + 14.0)
            trim_y = min(raw_h * 0.12, out_w + 6.0)
        else:
            trim_x = min(raw_w * 0.12, out_w + 6.0)
            trim_y = min(raw_h * 0.26, out_w + 16.0)
        bx0 = max(0.0, bbox.left() + trim_x)
        bx1 = min(w, bbox.right() - trim_x)
        by0 = max(0.0, bbox.top() + trim_y)
        by1 = min(h, bbox.bottom() - trim_y)
        bw = max(8.0, bx1 - bx0)
        bh = max(10.0, by1 - by0)

        painter.save()
        beam_alpha = int(230 * math.sin(p * math.pi))
        if orient == "vertical":
            cut_y = by0 + bh * ease
            painter.save()
            painter.setClipRect(QRectF(0.0, cut_y, w, max(0.0, h - cut_y)))
            painter.setOpacity(max(0.0, 1.0 - 0.30 * ease))
            painter.drawPixmap(0, 0, base_pix)
            painter.restore()
            if beam_alpha > 4:
                beam_grad = QLinearGradient(QPointF(bx0, cut_y), QPointF(bx1, cut_y))
                c_mid = QColor(accent_col).lighter(128)
                c_mid.setAlpha(beam_alpha)
                c_end = QColor(accent_col)
                c_end.setAlpha(0)
                beam_grad.setColorAt(0.0, c_end)
                beam_grad.setColorAt(0.5, c_mid)
                beam_grad.setColorAt(1.0, c_end)
                painter.setPen(Qt.NoPen)
                painter.setBrush(beam_grad)
                painter.drawRoundedRect(QRectF(bx0, cut_y - 2.2, bw, 4.4), 2.2, 2.2)
        else:
            cut_x = bx0 + bw * ease
            painter.save()
            painter.setClipRect(QRectF(cut_x, 0.0, max(0.0, w - cut_x), h))
            painter.setOpacity(max(0.0, 1.0 - 0.30 * ease))
            painter.drawPixmap(0, 0, base_pix)
            painter.restore()
            if beam_alpha > 4:
                beam_grad = QLinearGradient(QPointF(cut_x, by0), QPointF(cut_x, by1))
                c_mid = QColor(accent_col).lighter(128)
                c_mid.setAlpha(beam_alpha)
                c_end = QColor(accent_col)
                c_end.setAlpha(0)
                beam_grad.setColorAt(0.0, c_end)
                beam_grad.setColorAt(0.5, c_mid)
                beam_grad.setColorAt(1.0, c_end)
                painter.setPen(Qt.NoPen)
                painter.setBrush(beam_grad)
                painter.drawRoundedRect(QRectF(cut_x - 2.2, by0, 4.4, bh), 2.2, 2.2)
        painter.restore()
        return

    # 3. 柔光擴散消融（Bloom Dissolve）
    if exit_anim_mode == "blur_expand":
        painter.save()
        cx, cy = w * 0.5, h * 0.5
        # 外層夢幻擴散光影
        echo_sc = 1.0 + 0.22 * ease
        painter.save()
        painter.setOpacity(max(0.0, (1.0 - ease) * 0.38))
        painter.translate(cx, cy)
        painter.scale(echo_sc, echo_sc)
        painter.translate(-cx, -cy)
        _draw_static_lyric_snapshot(
            painter, w, h, cfg, line_item, orient, enter_anim_mode, slide_dir, size_override=size_override
        )
        painter.restore()
        # 本體溫和放大淡出
        main_sc = 1.0 + 0.12 * ease
        painter.setOpacity(alpha)
        painter.translate(cx, cy)
        painter.scale(main_sc, main_sc)
        painter.translate(-cx, -cy)
        _draw_static_lyric_snapshot(
            painter, w, h, cfg, line_item, orient, enter_anim_mode, slide_dir, size_override=size_override
        )
        painter.restore()
        return

    # 4 & 5. 逐字錯落彈散 (scatter_out) / 輕盈下沉淡出 (drop_fall)
    if exit_anim_mode in ("scatter_out", "drop_fall"):
        styled = parse_styled_chars(txt)
        n = max(1, len(styled))
        per_delay = min(0.055, 0.36 / n)
        char_span = max(0.32, 1.0 - per_delay * max(0, n - 1))
        glow = QColor(accent_col)
        glow.setAlpha(140)

        if orient == "vertical":
            v_chars = [(_VERTICAL_CHAR_MAP.get(ch, ch), fx) for ch, fx in styled]
            font = QFont(font_family, base_size, QFont.Bold)
            fm = QFontMetrics(font)
            step = max(16.0, float(fm.height()) * 1.06 + out_w * 0.4 + letter_sp)
            avail = max(100.0, h - 36.0)
            if n * step > avail:
                ratio = max(0.58, avail / (n * step))
                font.setPointSize(max(11, int(round(base_size * ratio))))
                fm = QFontMetrics(font)
                step = max(14.0, float(fm.height()) * 1.06 + out_w * 0.4 + letter_sp)
            total_h = step * n
            top_y = h * 0.50 - total_h * 0.5
            cx_col = w * 0.50
            for i, (ch, fx) in enumerate(v_chars):
                lt = (p - i * per_delay) / char_span
                if lt >= 1.0:
                    continue
                lt_c = max(0.0, lt)
                ec = _ease_out_cubic(lt_c)
                ca = max(0.0, 1.0 - ec)
                cw = float(fm.horizontalAdvance(ch))
                cx = cx_col - cw * 0.5
                by = top_y + i * step + fm.ascent() * 0.88
                hop_sign = -1.0 if (i % 2 == 0) else 1.0
                dx = hop_sign * 26.0 * ec if exit_anim_mode == "scatter_out" else -6.0 * ec
                dy = (-10.0 * hop_sign * ec) if exit_anim_mode == "scatter_out" else (26.0 * (lt_c ** 1.6))
                rot = (18.0 * hop_sign * ec) if exit_anim_mode == "scatter_out" else 0.0
                sc = (1.0 - 0.42 * ec) if exit_anim_mode == "scatter_out" else (1.0 - 0.12 * ec)
                char_cx = cx + cw * 0.5
                char_cy = by - fm.ascent() * 0.35
                painter.save()
                painter.setOpacity(ca)
                painter.translate(char_cx + dx, char_cy + dy)
                if abs(rot) > 0.1:
                    painter.rotate(rot)
                painter.scale(sc, sc)
                painter.translate(-char_cx, -char_cy)
                _draw_fx_char(painter, ch, fx, i, cx, by, font, QBrush(text_col), out_col, out_w, glow, cw)
                painter.restore()
            return

        font = _make_spaced_font(font_family, base_size, QFont.Bold, letter_sp)
        fm = QFontMetrics(font)
        extra_gap = max(1.5, fm.height() * 0.04) if enter_anim_mode == "stagger_pop" else 0.0
        total_w = _measure_styled_line_width(fm, styled, extra_gap=extra_gap)
        cur_x = _compute_aligned_x(w, total_w, align, 24.0)
        base_y = h * 0.50 + (fm.ascent() - fm.descent()) * 0.5
        for i, (ch, fx) in enumerate(styled):
            cw = _measure_styled_advance(fm, ch, fx)
            lt = (p - i * per_delay) / char_span
            if lt >= 1.0:
                cur_x += cw + extra_gap
                continue
            lt_c = max(0.0, lt)
            ec = _ease_out_cubic(lt_c)
            ca = max(0.0, 1.0 - ec)
            rest_dy = _STAGGER_OFFSETS[i % len(_STAGGER_OFFSETS)] * fm.height() if enter_anim_mode == "stagger_pop" else 0.0
            hop_sign = 1.0 if (i % 2 == 0) else -1.0
            if exit_anim_mode == "scatter_out":
                dx = hop_sign * 22.0 * ec
                dy = (-20.0 if i % 2 == 0 else 18.0) * ec
                rot = 18.0 * hop_sign * ec
                sc = 1.0 - 0.45 * ec
            else:
                dx = 0.0
                dy = 30.0 * (lt_c ** 1.6)
                rot = 0.0
                sc = 1.0 - 0.12 * ec
            char_cx = cur_x + cw * 0.5
            char_cy = base_y + rest_dy - fm.ascent() * 0.35
            painter.save()
            painter.setOpacity(ca)
            painter.translate(char_cx + dx, char_cy + dy)
            if abs(rot) > 0.1:
                painter.rotate(rot)
            painter.scale(sc, sc)
            painter.translate(-char_cx, -char_cy)
            _draw_fx_char(painter, ch, fx, i, cur_x, base_y + rest_dy, font, QBrush(text_col), out_col, out_w, glow, cw)
            painter.restore()
            cur_x += cw + extra_gap
        return

    # 6. 預設：柔順飄散淡出（fade_drift）
    painter.save()
    painter.setOpacity(alpha)
    if orient == "vertical":
        painter.translate(-20.0 * ease, 0.0)
    else:
        painter.translate(0.0, -18.0 * ease)
    _draw_static_lyric_snapshot(
        painter, w, h, cfg, line_item, orient, enter_anim_mode, slide_dir, size_override=size_override
    )
    painter.restore()


# ==========================================
# 1. OBS 獨立透明歌詞視窗
# ==========================================
class OBSLyricsWindow(_ResizableTransparentWindow):
    """60 FPS 平滑透明歌詞視窗（橫式／直式排版 + 5 種動態動畫與懶人隨機生成）"""

    _close_menu_label = "❌ 關閉歌詞視窗"

    def __init__(self, get_cfg_fn: Callable[[], dict], parent=None):
        super().__init__("YTSC_Karaoke_Lyrics", min_w=200, min_h=160)
        self._get_cfg = get_cfg_fn
        init_orient = (get_cfg_fn() or {}).get("lyrics_orientation", "horizontal")
        if init_orient == "vertical":
            self.resize(440, 660)
        elif init_orient == "random":
            self.resize(640, 520)
        else:
            self.resize(860, 220)

        self._lines: List[dict] = []
        self._active_idx: int = -1
        self._line_progress: float = 0.0
        self._next_wait_ms: int = -1
        self._is_playing: bool = False
        self._song_title: str = ""
        self._song_artist: str = ""
        self._song_pitch: int = 0
        self._song_meta: dict = {}
        self._song_pos_ms: int = 0
        self._first_lyric_ms: int = -1
        self._intro_enter_t: float = time.monotonic()
        self._song_ended: bool = False
        self._end_fade_t: float = 0.0
        self._ended_last_idx: int = -1
        self._line_hidden: bool = False
        self._is_long_gap: bool = False
        self._exit_from_line: Optional[dict] = None
        self._exit_from_idx: int = -1
        self._exit_orient: str = "horizontal"
        self._exit_enter_anim: str = "float_up"
        self._exit_anim_mode: str = "glitch_noise"
        self._exit_fade_t: float = 0.0
        self._exit_pix_cache: dict = {}

        # 平滑動畫與隨機狀態
        self._visual_idx: float = -1.0
        self._line_enter_t: float = time.monotonic()
        self._last_tick: float = time.monotonic()
        self._cur_line_anim: str = "float_up"
        self._cur_exit_anim: str = "glitch_noise"
        self._cur_line_orient: str = "horizontal"
        self._cur_slide_dir: int = 1

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._on_tick)
        self._timer.start(16)

    def closeEvent(self, event) -> None:
        if self._timer.isActive():
            self._timer.stop()
        self._exit_pix_cache.clear()
        super().closeEvent(event)

    def _roll_line_motion(self, cfg: dict) -> None:
        anim_cfg = cfg.get("lyrics_anim", "random")
        if anim_cfg == "random":
            pool = [m for m in LYRICS_ANIM_MODES if m != self._cur_line_anim]
            self._cur_line_anim = random.choice(pool)
        elif anim_cfg in LYRICS_ANIM_MODES:
            self._cur_line_anim = anim_cfg
        else:
            self._cur_line_anim = "float_up"

        exit_cfg = cfg.get("lyrics_exit_anim", "glitch_noise")
        if exit_cfg == "random":
            epool = [m for m in LYRICS_EXIT_ANIM_MODES if m != self._cur_exit_anim]
            self._cur_exit_anim = random.choice(epool)
        elif exit_cfg in LYRICS_EXIT_ANIM_MODES:
            self._cur_exit_anim = exit_cfg
        else:
            self._cur_exit_anim = "glitch_noise"

        orient_cfg = cfg.get("lyrics_orientation", "horizontal")
        if orient_cfg == "random":
            self._cur_line_orient = random.choice(("horizontal", "vertical"))
        elif orient_cfg in ("horizontal", "vertical"):
            self._cur_line_orient = orient_cfg
        else:
            self._cur_line_orient = "horizontal"

        self._cur_slide_dir = -self._cur_slide_dir

    @staticmethod
    def _is_line_visible(lines: List[dict], idx: int, line_hidden: bool) -> bool:
        if line_hidden or idx < 0 or idx >= len(lines):
            return False
        return bool((lines[idx].get("text") or "").strip())

    def set_lyrics_state(
        self,
        lines: List[dict],
        active_idx: int,
        line_progress: float,
        next_wait_ms: int,
        is_playing: bool,
        song_title: str = "",
        song_ended: bool = False,
        line_hidden: bool = False,
        is_long_gap: bool = False,
        song_artist: str = "",
        song_pitch: int = 0,
        song_meta: Optional[dict] = None,
        song_pos_ms: int = 0,
        first_lyric_ms: int = -1,
    ) -> None:
        old_lines = self._lines
        old_idx = self._active_idx
        old_hidden = self._line_hidden
        old_title = self._song_title
        old_playing = self._is_playing
        new_title = song_title or ""
        song_changed = (new_title != old_title) or (lines is not old_lines and active_idx < 0)
        was_visible = (not song_changed) and self._is_line_visible(old_lines, old_idx, old_hidden) and not self._song_ended

        if song_changed:
            self._exit_from_line = None
            self._exit_from_idx = -1
            self._ended_last_idx = -1
            self._exit_pix_cache.clear()
            self._visual_idx = float(active_idx) if active_idx >= 0 else -1.0
            self._intro_enter_t = time.monotonic()
        elif bool(is_playing) and not old_playing and active_idx < 0 and int(song_pos_ms) < 2000:
            self._intro_enter_t = time.monotonic()

        ended_flag = bool(song_ended)
        if ended_flag and not self._song_ended:
            cfg = self._get_cfg()
            self._ended_last_idx = self._active_idx if was_visible else -1
            self._end_fade_t = time.monotonic()
            self._song_ended = True
            self._exit_pix_cache.clear()
            if was_visible:
                self._exit_from_line = dict(old_lines[old_idx])
                self._exit_orient = self._active_orientation(cfg)
                self._exit_enter_anim = self._active_anim(cfg)
                self._exit_anim_mode = self._active_exit_anim(cfg)
            else:
                self._exit_from_line = None
            self.update()
        elif not ended_flag and self._song_ended:
            self._song_ended = False
            self._ended_last_idx = -1
            self._exit_from_line = None
            self._exit_pix_cache.clear()
            self.update()

        self._lines = lines
        self._line_hidden = bool(line_hidden)
        self._is_long_gap = bool(is_long_gap)
        now_visible = self._is_line_visible(lines, active_idx, self._line_hidden) and not self._song_ended

        # 從「有歌詞」切換到「提前退場／區間空檔／手動結束本句」時，啟動所選退場動畫
        if was_visible and not now_visible and not self._song_ended:
            cfg = self._get_cfg()
            self._exit_from_line = dict(old_lines[old_idx])
            self._exit_from_idx = old_idx
            self._exit_orient = self._active_orientation(cfg)
            self._exit_enter_anim = self._active_anim(cfg)
            self._exit_anim_mode = self._active_exit_anim(cfg)
            self._exit_fade_t = time.monotonic()
            self._exit_pix_cache.clear()
            self._active_idx = active_idx
            self.update()
        elif now_visible:
            if was_visible and active_idx != old_idx:
                # 直接由上一句切換到下一句時，讓上一句在底層完整播完退場動畫，絕不硬切
                cfg = self._get_cfg()
                self._exit_from_line = dict(old_lines[old_idx])
                self._exit_from_idx = old_idx
                self._exit_orient = self._active_orientation(cfg)
                self._exit_enter_anim = self._active_anim(cfg)
                self._exit_anim_mode = self._active_exit_anim(cfg)
                self._exit_fade_t = time.monotonic()
                self._exit_pix_cache.clear()
            elif active_idx == self._exit_from_idx:
                # 同一句重新顯示才清掉殘留退場
                self._exit_from_line = None
                self._exit_from_idx = -1
                self._exit_pix_cache.clear()
            if active_idx != old_idx or not was_visible:
                if old_idx < 0 or not was_visible or abs(active_idx - old_idx) > 3:
                    self._visual_idx = float(active_idx)
                self._active_idx = active_idx
                self._line_enter_t = time.monotonic()
                self._roll_line_motion(self._get_cfg())
                self.update()
        else:
            if active_idx != old_idx:
                self._active_idx = active_idx
                self._visual_idx = float(active_idx)
                self.update()

        self._line_progress = max(0.0, min(1.0, float(line_progress)))
        self._next_wait_ms = int(next_wait_ms)
        self._is_playing = bool(is_playing)
        self._song_title = song_title or ""
        self._song_artist = song_artist or ""
        self._song_pitch = int(song_pitch or 0)
        self._song_meta = dict(song_meta) if isinstance(song_meta, dict) else {}
        self._song_pos_ms = max(0, int(song_pos_ms or 0))
        self._first_lyric_ms = int(first_lyric_ms) if first_lyric_ms is not None else -1

    def adapt_window_for_orientation(self, orient: str) -> None:
        """切換橫式／直式排版時，自動將視窗比例調整為舒適尺寸"""
        w, h = self.width(), self.height()
        if orient == "vertical" and (h < 520 or w > h):
            self.resize(440, 660)
        elif orient == "horizontal" and h > w:
            self.resize(860, 220)
        elif orient == "random" and (w < 540 or h < 460):
            self.resize(640, 520)
        self.update()

    def _anim_speed_scale(self, cfg: Optional[dict] = None) -> float:
        c = cfg if cfg is not None else (self._get_cfg() or {})
        raw = float(c.get("lyrics_anim_speed", 100) or 100)
        return max(0.30, min(2.50, raw / 100.0))

    def _make_h_font(self, family: str, pt: int, weight: int, letter_spacing: float) -> QFont:
        f = QFont(family, pt, weight)
        if abs(letter_spacing) > 0.01:
            f.setLetterSpacing(QFont.AbsoluteSpacing, float(letter_spacing))
        return f

    def _on_tick(self) -> None:
        now = time.monotonic()
        dt = min(0.05, max(0.004, now - self._last_tick))
        self._last_tick = now

        speed = self._anim_speed_scale()
        target = float(self._active_idx)
        diff = target - self._visual_idx
        cur_visible = self._is_line_visible(self._lines, self._active_idx, self._line_hidden) and not self._song_ended
        in_enter_anim = cur_visible and ((now - self._line_enter_t) * speed) < 1.55
        in_end_fade = False
        if self._song_ended and self._exit_from_line is not None:
            if ((now - self._end_fade_t) * speed) < 0.46:
                in_end_fade = True
            else:
                self._exit_from_line = None
                self._exit_from_idx = -1
                self._ended_last_idx = -1
                self._exit_pix_cache.clear()
                self.update()
        in_exit_fade = False
        if self._exit_from_line is not None and not self._song_ended:
            if ((now - self._exit_fade_t) * speed) < 0.46:
                in_exit_fade = True
            else:
                self._exit_from_line = None
                self._exit_from_idx = -1
                self._exit_pix_cache.clear()
                self.update()
        wave_active = cur_visible and self._cur_line_anim == "wave_bounce"
        fx_active = cur_visible and has_inline_fx(self._lines[self._active_idx].get("text") or "")
        intro_anim_active = (
            not cur_visible
            and not self._song_ended
            and self._active_idx < 0
            and bool(self._song_title)
            and ((now - self._intro_enter_t) * speed) < 1.35
        )

        if in_end_fade or in_exit_fade:
            self.update()
        elif abs(diff) > 0.002 and cur_visible:
            self._visual_idx += diff * min(1.0, dt * 11.5 * speed)
            self.update()
        elif in_enter_anim or intro_anim_active or wave_active or fx_active or self._is_playing:
            self.update()

    def _active_orientation(self, cfg: dict) -> str:
        o = cfg.get("lyrics_orientation", "horizontal")
        if o == "random":
            return self._cur_line_orient
        return "vertical" if o == "vertical" else "horizontal"

    def _active_anim(self, cfg: dict) -> str:
        a = cfg.get("lyrics_anim", "random")
        if a == "random":
            return self._cur_line_anim
        return a if a in LYRICS_ANIM_MODES else "float_up"

    def _active_exit_anim(self, cfg: dict) -> str:
        ea = cfg.get("lyrics_exit_anim", "glitch_noise")
        if ea == "random":
            return self._cur_exit_anim
        return ea if ea in LYRICS_EXIT_ANIM_MODES else "glitch_noise"

    def _compute_text_x(self, text_w: float, align: str, pad_x: float) -> float:
        w = float(self.width())
        if align == "left":
            return pad_x
        if align == "right":
            return max(pad_x, w - pad_x - text_w)
        return (w - text_w) * 0.5

    def _draw_guide_frame(self, painter: QPainter, subtitle: str) -> None:
        rect = QRectF(4, 4, self.width() - 8, self.height() - 8)
        painter.setPen(QPen(QColor(135, 168, 240, 115), 1.5, Qt.DashLine))
        painter.setBrush(QColor(15, 19, 28, 125))
        painter.drawRoundedRect(rect, 14, 14)

        f = QFont("Microsoft JhengHei UI", 12, QFont.Bold)
        painter.setFont(f)
        painter.setPen(QColor(218, 228, 248, 210))
        painter.drawText(rect.adjusted(14, 14, -14, -14), Qt.AlignCenter | Qt.TextWordWrap, subtitle)

    _INTRO_YT_NOISE_RE = re.compile(
        r"(?i)(?:\s*[\(\[（【]?\s*(?:official\s+(?:music\s+video|lyric\s+video|audio|video|mv)|music\s+video|lyric\s+video|full\s+ver\.?|m/v|mv|完整版|歌詞版|純享版|live)\s*[\)\]）】]?)+$"
    )
    _INTRO_HAS_MV_NOISE_RE = re.compile(
        r"(?i)(?:official\s+(?:music\s+video|lyric\s+video|audio|video|mv)|music\s+video|lyric\s+video|\bm/v\b)"
    )
    _INTRO_CHANNEL_NOISE_RE = re.compile(
        r"(?i)\s*(?:official\s+(?:youtube\s+)?channel|-\s*topic|official\s+artist\s+channel)\s*$"
    )
    _INTRO_BRACKET_SPLIT_RE = re.compile(r"^(.+?)\s*[【『〈《「]([^】』〉》」]{1,80})[】』〉》」]\s*(.*)$")
    _INTRO_CJK_TRAILING_EN_RE = re.compile(
        r"^([\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af][\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af0-9\s，、！？…·・\-]*[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af0-9！？])\s+[A-Za-z][A-Za-z0-9\s'’,\-!?\.&]+$"
    )
    _INTRO_EN_WITH_CJK_PAREN_RE = re.compile(
        r"^[A-Za-z0-9\s'’,\-!?\.&]+\s*[\(（]\s*([^()（）]{1,40})\s*[\)）]\s*$"
    )
    _INTRO_HAS_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")

    def _resolve_intro_song_display(self) -> Tuple[str, str]:
        """整理前奏片頭顯示用的純淨 (歌名, 演唱者)，自動校正反轉的歌手／歌名並移除 YouTube 後綴與英文副標。"""
        meta = self._song_meta or {}
        explicit_ti = (meta.get("ti") or "").strip()
        explicit_ar = (meta.get("ar") or "").strip()
        title = (explicit_ti or self._song_title or "").strip()
        artist = (explicit_ar or self._song_artist or "").strip()

        # 若舊匯入把「歌手 - 歌名 Official Music Video」拆反（artist 帶有 Official Music Video 而 title 沒有），自動對調回來
        if not explicit_ti and not explicit_ar and title and artist:
            if self._INTRO_HAS_MV_NOISE_RE.search(artist) and not self._INTRO_HAS_MV_NOISE_RE.search(title):
                title, artist = artist, title

        if artist:
            artist = self._INTRO_YT_NOISE_RE.sub("", artist).strip(" -/|｜・")
            artist = self._INTRO_CHANNEL_NOISE_RE.sub("", artist).strip(" -/|｜・")

        if title:
            cleaned = self._INTRO_YT_NOISE_RE.sub("", title).strip(" -/|｜・")
            if cleaned:
                title = cleaned

        # 無論資料庫是否已填 artist，若歌名呈現「歌手【歌名】／歌手『歌名』／歌手〈歌名〉」，一律抽出乾淨歌名與歌手
        if title:
            m = self._INTRO_BRACKET_SPLIT_RE.match(title)
            if m:
                left = m.group(1).strip(" -/|｜・")
                inner = m.group(2).strip()
                if inner:
                    title = inner
                    if left and not explicit_ar:
                        artist = self._INTRO_CHANNEL_NOISE_RE.sub("", left).strip(" -/|｜・")

        # 若歌名開頭重複包含歌手名（如「周杰倫 - 擱淺」），去除重複前綴
        if title and artist:
            low_t = title.lower()
            low_a = artist.lower()
            if low_t.startswith(low_a) and len(title) > len(artist):
                rest = title[len(artist) :].lstrip(" -/|｜・—–:：")
                if rest:
                    title = rest

        # 再次清理後綴，並精簡雙語標題／歌手（例：Special Person (特別的人) -> 特別的人、Khalil Fong (方大同) -> 方大同、離開的一路上 Farewell -> 離開的一路上）
        if title:
            title = self._INTRO_YT_NOISE_RE.sub("", title).strip(" -/|｜・")
            m_paren_t = self._INTRO_EN_WITH_CJK_PAREN_RE.match(title)
            if m_paren_t and self._INTRO_HAS_CJK_RE.search(m_paren_t.group(1)):
                title = m_paren_t.group(1).strip()
            else:
                m_en = self._INTRO_CJK_TRAILING_EN_RE.match(title)
                if m_en:
                    title = m_en.group(1).strip()

        if artist and not explicit_ar:
            m_paren_a = self._INTRO_EN_WITH_CJK_PAREN_RE.match(artist)
            if m_paren_a and self._INTRO_HAS_CJK_RE.search(m_paren_a.group(1)):
                artist = m_paren_a.group(1).strip()

        return title, artist

    def _compute_intro_card_state(self, cfg: dict) -> Tuple[bool, float, float]:
        """
        判斷目前是否應在前奏顯示歌名片頭資訊。
        回傳 (should_show, overall_alpha, enter_progress)。
        """
        if not bool(cfg.get("lyrics_show_intro_info", True)):
            return False, 0.0, 0.0
        if self._song_ended or self._active_idx >= 0 or not (self._song_title or "").strip():
            return False, 0.0, 0.0
        if self._exit_from_line is not None:
            return False, 0.0, 0.0
        if not self._is_playing and bool(cfg.get("lyrics_hide_idle", False)) and not self._hovered:
            return False, 0.0, 0.0

        # 若歌曲有時間軸歌詞，且第一句開唱前奏太短（< 4.5 秒），不閃現片頭以免與開唱倒數撞車
        if self._first_lyric_ms >= 0:
            if self._first_lyric_ms < 4500:
                return False, 0.0, 0.0
            remain = self._next_wait_ms if self._next_wait_ms >= 0 else (self._first_lyric_ms - self._song_pos_ms)
            # 在 4.5s -> 3.7s 柔順淡出，3.6s 起無縫交棒給 3 顆進拍倒數圓點（零重疊）
            if remain <= 3700:
                return False, 0.0, 0.0
            fade_out_alpha = 1.0 if remain >= 4500 else max(0.0, min(1.0, (remain - 3700.0) / 800.0))
        else:
            fade_out_alpha = 1.0

        age = max(0.0, time.monotonic() - self._intro_enter_t) * self._anim_speed_scale(cfg)
        enter_p = _ease_out_cubic(min(1.0, age / 0.85))
        overall_alpha = max(0.0, min(1.0, enter_p * fade_out_alpha))
        if overall_alpha <= 0.01:
            return False, 0.0, 0.0
        return True, overall_alpha, enter_p

    def _paint_intro_song_card(self, painter: QPainter, cfg: dict, orient: str, overall_alpha: float, enter_p: float) -> None:
        """在歌詞開始前繪製極簡 MV 片頭（純淨歌名 ＋ 演唱者，單行／單欄不換行，不顯示多餘資訊）。"""
        title, artist = self._resolve_intro_song_display()
        if not title:
            return

        w, h = float(self.width()), float(self.height())
        font_family = cfg.get("lyrics_font", "Microsoft JhengHei UI")
        base_size = max(16, int(cfg.get("lyrics_size", 34)))
        accent_col = QColor(cfg.get("lyrics_accent", "#9bb7f7"))
        text_col = QColor(cfg.get("lyrics_text_color", "#f2f6ff"))
        out_col = QColor(cfg.get("lyrics_outline_color", "#0b0e17"))
        out_w = float(cfg.get("lyrics_outline_width", 5))
        align = cfg.get("lyrics_align", "center")
        letter_sp = float(cfg.get("lyrics_letter_spacing", 0) or 0)

        breath = 0.88 + 0.12 * math.sin(time.monotonic() * 2.1)
        drift_y = (1.0 - enter_p) * 14.0
        sub_p = _ease_out_cubic(max(0.0, min(1.0, (enter_p - 0.16) / 0.84)))

        painter.save()
        painter.setOpacity(overall_alpha)

        if orient == "vertical":
            # 直式極簡 MV 片頭：右側單欄直排歌名、中央極細直線、左側單欄直排演唱者（絕不換欄）
            pad_y = 32.0
            avail_h = max(120.0, h - pad_y * 2.0)
            v_title = "".join(_VERTICAL_CHAR_MAP.get(ch, ch) for ch in title)
            v_sub = "".join(_VERTICAL_CHAR_MAP.get(ch, ch) for ch in artist) if artist else ""

            t_size = max(16, int(round(base_size * 1.05)))
            while t_size > 12:
                t_font = QFont(font_family, t_size, QFont.Bold)
                t_fm = QFontMetrics(t_font)
                step_t = max(float(t_size) * 1.15, float(t_fm.height()) * 0.96) + max(0.0, letter_sp * 0.35)
                if step_t * len(v_title) <= avail_h:
                    break
                t_size -= 1
            t_font = QFont(font_family, t_size, QFont.Bold)
            t_fm = QFontMetrics(t_font)
            step_t = max(float(t_size) * 1.15, float(t_fm.height()) * 0.96) + max(0.0, letter_sp * 0.35)
            col_h = step_t * len(v_title)

            cx = w * 0.50
            title_cx = cx + (t_size * 1.12 if v_sub else 0.0)
            start_y = (h - col_h) * 0.5 + t_fm.ascent() * 0.85 + drift_y

            glow = QColor(accent_col)
            glow.setAlpha(int(145 * breath))
            for idx, ch in enumerate(v_title):
                cw = float(t_fm.horizontalAdvance(ch))
                _draw_outlined_text(
                    painter,
                    ch,
                    title_cx - cw * 0.5,
                    start_y + idx * step_t,
                    t_font,
                    QBrush(text_col),
                    out_col,
                    out_w,
                    glow,
                )

            # 垂直主題極細分隔線
            bar_h = min(avail_h * 0.72, max(84.0, col_h * 0.86)) * enter_p
            bar_x = cx if v_sub else (title_cx - t_size * 0.85)
            bar_top = (h - bar_h) * 0.5
            grad = QLinearGradient(QPointF(bar_x, bar_top), QPointF(bar_x, bar_top + max(1.0, bar_h)))
            c0 = QColor(accent_col)
            c0.setAlpha(0)
            c1 = QColor(accent_col)
            c1.setAlpha(210)
            grad.setColorAt(0.0, c0)
            grad.setColorAt(0.22, c1)
            grad.setColorAt(0.78, c1)
            grad.setColorAt(1.0, c0)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(grad))
            painter.drawRect(QRectF(bar_x - 0.9, bar_top, 1.8, bar_h))

            if v_sub and sub_p > 0.01:
                painter.save()
                painter.setOpacity(overall_alpha * sub_p * 0.90)
                s_size = max(11, int(round(t_size * 0.50)))
                while s_size > 10:
                    s_font = QFont(font_family, s_size, QFont.DemiBold)
                    s_fm = QFontMetrics(s_font)
                    step_s = max(float(s_size) * 1.12, float(s_fm.height()) * 0.92)
                    if step_s * len(v_sub) <= avail_h:
                        break
                    s_size -= 1
                s_font = QFont(font_family, s_size, QFont.DemiBold)
                s_fm = QFontMetrics(s_font)
                step_s = max(float(s_size) * 1.12, float(s_fm.height()) * 0.92)
                sub_h = step_s * len(v_sub)
                sub_cx = cx - t_size * 0.96
                sub_start_y = (h - sub_h) * 0.5 + s_fm.ascent() * 0.85 + (1.0 - sub_p) * 10.0
                sc = QColor(accent_col).lighter(126)
                sc.setAlpha(235)
                s_out = _scale_outline_w(out_w, 0.58, 1.4)
                for idx, ch in enumerate(v_sub):
                    cw = float(s_fm.horizontalAdvance(ch))
                    _draw_outlined_text(
                        painter,
                        ch,
                        sub_cx - cw * 0.5,
                        sub_start_y + idx * step_s,
                        s_font,
                        QBrush(sc),
                        out_col,
                        s_out,
                        None,
                    )
                painter.restore()

            painter.restore()
            return

        # 橫式極簡 MV 片頭：單行主歌名 ＋ 極細主題線 ＋ 單行演唱者（不換行、無多餘文字）
        pad_x = 36.0
        avail_w = max(140.0, w - pad_x * 2.0)

        t_size = max(18, int(round(base_size * 1.08)))
        t_font = self._make_h_font(font_family, t_size, QFont.Bold, min(6.0, letter_sp * 0.85))
        t_fm = QFontMetrics(t_font)
        while t_size > 14 and float(t_fm.horizontalAdvance(title)) > avail_w:
            t_size -= 2
            t_font = self._make_h_font(font_family, t_size, QFont.Bold, min(3.0, letter_sp * 0.5))
            t_fm = QFontMetrics(t_font)
        title_w = float(t_fm.horizontalAdvance(title))

        s_size = max(12, int(round(t_size * 0.46)))
        s_font = self._make_h_font(font_family, s_size, QFont.DemiBold, min(2.5, letter_sp * 0.4))
        s_fm = QFontMetrics(s_font)
        while artist and s_size > 10 and float(s_fm.horizontalAdvance(artist)) > avail_w:
            s_size -= 1
            s_font = self._make_h_font(font_family, s_size, QFont.DemiBold, 0.5)
            s_fm = QFontMetrics(s_font)
        sub_w = float(s_fm.horizontalAdvance(artist)) if artist else 0.0

        gap_title_bar = 10.0 if artist else 0.0
        gap_bar_sub = 10.0 if artist else 0.0
        total_h = float(t_fm.height()) + (gap_title_bar + 2.0 + gap_bar_sub + float(s_fm.height()) if artist else 0.0)
        top_y = (h - total_h) * 0.5

        # 1. 主歌名
        title_x = self._compute_text_x(title_w, align, pad_x)
        title_base_y = top_y + float(t_fm.ascent()) + drift_y
        glow = QColor(accent_col)
        glow.setAlpha(int(155 * breath))
        _draw_outlined_text(
            painter,
            title,
            title_x,
            title_base_y,
            t_font,
            QBrush(text_col),
            out_col,
            out_w,
            glow,
        )

        # 2. 極細主題分隔線 ＋ 演唱者
        if artist:
            bar_y = top_y + float(t_fm.height()) + gap_title_bar
            target_bar_w = max(84.0, min(avail_w * 0.72, max(title_w, sub_w) + 28.0))
            bar_w = target_bar_w * enter_p
            bar_x = self._compute_text_x(bar_w, align, pad_x)
            grad = QLinearGradient(QPointF(bar_x, bar_y), QPointF(bar_x + max(1.0, bar_w), bar_y))
            c_edge = QColor(accent_col)
            c_edge.setAlpha(0)
            c_mid = QColor(accent_col)
            c_mid.setAlpha(220)
            if align == "left":
                grad.setColorAt(0.0, c_mid)
                grad.setColorAt(0.75, c_mid)
                grad.setColorAt(1.0, c_edge)
            elif align == "right":
                grad.setColorAt(0.0, c_edge)
                grad.setColorAt(0.25, c_mid)
                grad.setColorAt(1.0, c_mid)
            else:
                grad.setColorAt(0.0, c_edge)
                grad.setColorAt(0.20, c_mid)
                grad.setColorAt(0.80, c_mid)
                grad.setColorAt(1.0, c_edge)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(grad))
            painter.drawRect(QRectF(bar_x, bar_y, bar_w, 1.8))

            if sub_p > 0.01:
                painter.save()
                painter.setOpacity(overall_alpha * sub_p * 0.90)
                sub_x = self._compute_text_x(sub_w, align, pad_x)
                sub_base_y = bar_y + 2.0 + gap_bar_sub + float(s_fm.ascent()) + ((1.0 - sub_p) * 10.0)
                sub_col = QColor(text_col)
                sub_col.setAlpha(225)
                _draw_outlined_text(
                    painter,
                    artist,
                    sub_x,
                    sub_base_y,
                    s_font,
                    QBrush(sub_col),
                    out_col,
                    _scale_outline_w(out_w, 0.56, 1.4),
                    None,
                )
                painter.restore()

        painter.restore()

    def _draw_countdown_dots(self, painter: QPainter, cfg: dict, y_pos: float) -> None:
        """間奏／前奏進拍倒數 3 顆柔光圓點（距離開唱 <= 3.6 秒時出現）"""
        if not self._is_playing or not (200 <= self._next_wait_ms <= 3600):
            return
        accent = QColor(cfg.get("lyrics_accent", "#9bb7f7"))
        remain_ratio = self._next_wait_ms / 3600.0
        lit_count = 3 if remain_ratio > 0.66 else (2 if remain_ratio > 0.33 else 1)
        pulse = 0.78 + 0.22 * math.sin(time.monotonic() * 9.0)

        align = cfg.get("lyrics_align", "center")
        total_w = 52.0
        start_x = self._compute_text_x(total_w, align, 36.0)
        for i in range(3):
            cx = start_x + 8.0 + i * 18.0
            active = i < lit_count
            r = (4.8 * pulse) if active else 3.2
            col = QColor(accent)
            col.setAlpha(235 if active else 75)
            painter.setPen(Qt.NoPen)
            painter.setBrush(col)
            painter.drawEllipse(QPointF(cx, y_pos), r, r)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.fillRect(self.rect(), Qt.transparent)
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        cfg = self._get_cfg()
        hide_idle = bool(cfg.get("lyrics_hide_idle", False))

        if self._hovered:
            painter.setPen(QPen(QColor(135, 168, 240, 120), 1.4, Qt.DashLine))
            painter.setBrush(QColor(15, 19, 28, 70))
            painter.drawRoundedRect(QRectF(3, 3, self.width() - 6, self.height() - 6), 12, 12)

        if not self._lines:
            orient_idle = self._active_orientation(cfg)
            show_intro, intro_alpha, intro_p = self._compute_intro_card_state(cfg)
            if show_intro:
                self._paint_intro_song_card(painter, cfg, orient_idle, intro_alpha, intro_p)
                return
            if not hide_idle or self._hovered:
                self._draw_guide_frame(
                    painter,
                    "OBS 透明歌詞視窗（可拖曳移動與調整大小）\n在歌回控制台選擇歌曲開始播放後，歌詞會自動同步顯示",
                )
            return

        orient = self._active_orientation(cfg)
        style = cfg.get("lyrics_style", "focus_3line")

        if self._song_ended:
            if self._exit_from_line is None:
                return
            exit_p = ((time.monotonic() - self._end_fade_t) * self._anim_speed_scale(cfg)) / 0.42
            if exit_p >= 1.0:
                return
            if style == "focus_3line" and self._ended_last_idx >= 0:
                self._paint_focus_3line_neighbors(
                    painter, cfg, self._ended_last_idx, self._exit_orient, opacity_mul=max(0.0, 1.0 - (exit_p ** 1.35))
                )
            _draw_exiting_lyric_line(
                painter,
                float(self.width()),
                float(self.height()),
                cfg,
                self._exit_from_line,
                self._exit_orient,
                self._exit_enter_anim,
                self._exit_anim_mode,
                exit_p,
                self._cur_slide_dir,
                cache=self._exit_pix_cache,
            )
            return

        if not self._is_playing and self._active_idx < 0 and hide_idle and not self._hovered:
            return

        # 退場動畫／區間空檔／手動結束本句
        cur_visible = self._is_line_visible(self._lines, self._active_idx, self._line_hidden)
        if not cur_visible:
            exiting_now = False
            exit_p = 1.0
            if self._exit_from_line is not None:
                exit_p = ((time.monotonic() - self._exit_fade_t) * self._anim_speed_scale(cfg)) / 0.42
                if exit_p < 1.0:
                    exiting_now = True

            # 三行聚焦流：短空檔時保留上下／左右兩側相鄰歌詞不閃消失；長間奏則隨退場動畫一同柔順淡出
            ref_idx = self._exit_from_idx if self._exit_from_idx >= 0 else self._active_idx
            if style == "focus_3line" and ref_idx >= 0:
                use_orient = self._exit_orient if exiting_now else orient
                if not self._is_long_gap:
                    self._paint_focus_3line_neighbors(painter, cfg, ref_idx, use_orient, opacity_mul=1.0)
                elif exiting_now:
                    self._paint_focus_3line_neighbors(
                        painter, cfg, ref_idx, use_orient, opacity_mul=max(0.0, 1.0 - (exit_p ** 1.35))
                    )

            if exiting_now:
                _draw_exiting_lyric_line(
                    painter,
                    float(self.width()),
                    float(self.height()),
                    cfg,
                    self._exit_from_line,
                    self._exit_orient,
                    self._exit_enter_anim,
                    self._exit_anim_mode,
                    exit_p,
                    self._cur_slide_dir,
                    cache=self._exit_pix_cache,
                )
            # 僅在退場動畫完全結束後，前奏期間顯示歌名片頭資訊，接近開唱（<= 3.6 秒）無縫切換進拍倒數圓點
            if not exiting_now:
                show_intro, intro_alpha, intro_p = self._compute_intro_card_state(cfg)
                if show_intro:
                    self._paint_intro_song_card(painter, cfg, orient, intro_alpha, intro_p)
                self._draw_countdown_dots(painter, cfg, max(24.0, float(self.height()) * 0.50))
            return

        # 若上一句的退場動畫還有尾段未播完，在底層自然收尾，絕不硬切也不干擾新句進場
        if self._exit_from_line is not None and self._exit_from_idx != self._active_idx:
            tail_p = ((time.monotonic() - self._exit_fade_t) * self._anim_speed_scale(cfg)) / 0.42
            if tail_p < 1.0:
                painter.save()
                painter.setOpacity(0.78)
                _draw_exiting_lyric_line(
                    painter,
                    float(self.width()),
                    float(self.height()),
                    cfg,
                    self._exit_from_line,
                    self._exit_orient,
                    self._exit_enter_anim,
                    self._exit_anim_mode,
                    tail_p,
                    self._cur_slide_dir,
                    cache=self._exit_pix_cache,
                )
                painter.restore()

        if orient == "vertical":
            self._paint_vertical_lyrics(painter, cfg, style)
        elif style == "karaoke_sweep":
            self._paint_karaoke_sweep(painter, cfg)
        elif style == "minimal_dual":
            self._paint_minimal_dual(painter, cfg)
        else:
            self._paint_focus_3line(painter, cfg)

    def _paint_focus_3line_neighbors(
        self,
        painter: QPainter,
        cfg: dict,
        center_idx: int,
        orient: str,
        opacity_mul: float = 1.0,
    ) -> None:
        """在三行模式退場或短空檔時，只繪製中心句之外的相鄰兩行，避免旁邊兩行突然閃消失。"""
        if opacity_mul <= 0.01 or center_idx < 0 or center_idx >= len(self._lines):
            return
        saved_vis = self._visual_idx
        saved_act = self._active_idx
        self._visual_idx = float(center_idx)
        self._active_idx = center_idx
        painter.save()
        if opacity_mul < 0.999:
            painter.setOpacity(painter.opacity() * opacity_mul)
        if orient == "vertical":
            self._paint_vertical_lyrics(painter, cfg, "focus_3line", skip_idx=center_idx)
        else:
            self._paint_focus_3line(painter, cfg, skip_idx=center_idx)
        painter.restore()
        self._visual_idx = saved_vis
        self._active_idx = saved_act

    # ------------------------------------------
    # 直式排版與直式動畫（由右至左 MV 風格）
    # ------------------------------------------
    def _paint_vertical_lyrics(self, painter: QPainter, cfg: dict, style: str, skip_idx: int = -1) -> None:
        w, h = float(self.width()), float(self.height())
        font_family = cfg.get("lyrics_font", "Microsoft JhengHei UI")
        base_size = max(16, int(cfg.get("lyrics_size", 34)))
        accent_col = QColor(cfg.get("lyrics_accent", "#9bb7f7"))
        text_col = QColor(cfg.get("lyrics_text_color", "#f2f6ff"))
        out_col = QColor(cfg.get("lyrics_outline_color", "#0b0e17"))
        out_w = float(cfg.get("lyrics_outline_width", 5))
        show_sub = bool(cfg.get("lyrics_show_sub", True))
        letter_sp = float(cfg.get("lyrics_letter_spacing", 0) or 0)
        anim_mode = self._active_anim(cfg)
        age = max(0.0, time.monotonic() - self._line_enter_t) * self._anim_speed_scale(cfg)

        center_x = w * 0.50
        center_y = h * 0.50

        if style == "karaoke_sweep":
            idx = self._active_idx
            if idx < 0 or idx >= len(self._lines):
                return
            cur = self._lines[idx]
            txt = (cur.get("text") or "").strip()
            if not txt:
                return
            sub = (cur.get("sub_text") or "").strip() if show_sub else ""
            font = QFont(font_family, base_size, QFont.Bold)
            main_cx = center_x + (base_size * 0.65 if sub else 0.0)

            unswept = QColor(text_col)
            unswept.setAlpha(165)
            total_h, used_w = _draw_animated_vertical_column(
                painter, txt, main_cx, center_y, font, QBrush(unswept), out_col, out_w, None, anim_mode, age, self._cur_slide_dir, h, letter_sp
            )
            # 由上而下進度掃色
            top_y = center_y - total_h * 0.5
            sweep_h = total_h * self._line_progress
            if sweep_h > 1.0:
                painter.save()
                painter.setClipRect(QRectF(0.0, top_y - 16.0, w, sweep_h + 16.0))
                grad = QLinearGradient(QPointF(0, top_y), QPointF(0, top_y + max(1.0, total_h)))
                grad.setColorAt(0.0, accent_col.lighter(118))
                grad.setColorAt(0.6, QColor(accent_col))
                grad.setColorAt(1.0, QColor("#ffffff"))
                glow = QColor(accent_col)
                glow.setAlpha(165)
                _draw_animated_vertical_column(
                    painter, txt, main_cx, center_y, font, QBrush(grad), out_col, out_w, glow, anim_mode, age, self._cur_slide_dir, h, letter_sp
                )
                painter.restore()

            if sub:
                sf = QFont(font_family, max(11, int(base_size * 0.52)), QFont.DemiBold)
                sc = QColor(accent_col).lighter(124)
                sc.setAlpha(220)
                _draw_animated_vertical_column(
                    painter, sub, main_cx - max(base_size * 1.55, used_w * 0.72), center_y, sf, QBrush(sc), out_col, _scale_outline_w(out_w, 0.6, 1.5), None, anim_mode, age, self._cur_slide_dir, h, letter_sp * 0.5
                )
            return

        if style == "minimal_dual":
            idx = self._active_idx
            if idx < 0 or idx >= len(self._lines):
                return
            cur = self._lines[idx]
            txt = (cur.get("text") or "").strip()
            if not txt:
                return
            sub = (cur.get("sub_text") or "").strip() if show_sub else ""
            font = QFont(font_family, base_size, QFont.Bold)
            main_cx = center_x + (base_size * 0.75 if sub else 0.0)
            glow = QColor(accent_col)
            glow.setAlpha(140)
            _, used_w = _draw_animated_vertical_column(
                painter, txt, main_cx, center_y, font, QBrush(text_col), out_col, out_w, glow, anim_mode, age, self._cur_slide_dir, h, letter_sp
            )
            if sub:
                sf = QFont(font_family, max(11, int(base_size * 0.52)), QFont.DemiBold)
                sc = QColor(accent_col).lighter(124)
                sc.setAlpha(220)
                _draw_animated_vertical_column(
                    painter, sub, main_cx - max(base_size * 1.55, used_w * 0.72), center_y, sf, QBrush(sc), out_col, _scale_outline_w(out_w, 0.6, 1.5), None, anim_mode, age, self._cur_slide_dir, h, letter_sp * 0.5
                )
            return

        # focus_3line 直式：由右至左展開（上一句靠右淡出、當前句置中聚焦、下一句靠左預告）
        col_step = max(base_size * 3.1, w * 0.30)
        n = len(self._lines)
        base_i = int(round(self._visual_idx))
        for idx in range(max(0, base_i - 1), min(n, base_i + 2)):
            if idx == skip_idx:
                continue
            item = self._lines[idx]
            txt = (item.get("text") or "").strip()
            sub = (item.get("sub_text") or "").strip() if show_sub else ""
            if not txt:
                continue

            delta = idx - self._visual_idx  # 負值=上一句(右), 0=當前(中), 正值=下一句(左)
            dist = abs(delta)
            if dist > 1.65:
                continue

            focus = max(0.0, 1.0 - dist)
            scale = 0.74 + 0.26 * (focus ** 1.3)
            if delta < -0.05:
                alpha = max(0.0, 0.48 * (1.0 - max(0.0, dist - 0.1) * 0.75))
            elif delta > 0.05:
                alpha = max(0.0, 0.64 * (1.0 - max(0.0, dist - 0.1) * 0.65))
            else:
                alpha = 1.0

            cur_size = max(12, int(round(base_size * scale)))
            font = QFont(font_family, cur_size, QFont.Bold if focus > 0.5 else QFont.DemiBold)
            col_cx = center_x - delta * col_step

            fill_c = QColor(text_col)
            fill_c.setAlpha(int(255 * max(0.0, min(1.0, alpha))))
            stroke_c = QColor(out_col)
            stroke_c.setAlpha(int(225 * max(0.0, min(1.0, alpha))))
            glow_c = None
            if focus > 0.35:
                glow_c = QColor(accent_col)
                glow_c.setAlpha(int(175 * focus))

            is_active = (idx == self._active_idx)
            use_anim = anim_mode if is_active else "none"
            draw_txt = txt if is_active else strip_inline_fx(txt)
            _, used_w = _draw_animated_vertical_column(
                painter,
                draw_txt,
                col_cx,
                center_y,
                font,
                QBrush(fill_c),
                stroke_c,
                out_w * (0.65 + 0.35 * focus),
                glow_c,
                use_anim,
                age if is_active else 9.9,
                self._cur_slide_dir,
                h,
                letter_sp * (0.7 + 0.3 * focus),
            )
            if sub and focus > 0.45:
                sf = QFont(font_family, max(10, int(round(base_size * 0.48))), QFont.DemiBold)
                sc = QColor(accent_col).lighter(124)
                sc.setAlpha(int(225 * focus))
                so = QColor(out_col)
                so.setAlpha(int(205 * focus))
                sub_offset = max(cur_size * 1.45, used_w * 0.68)
                _draw_animated_vertical_column(
                    painter,
                    sub,
                    col_cx - sub_offset,
                    center_y,
                    sf,
                    QBrush(sc),
                    so,
                    _scale_outline_w(out_w, 0.6, 1.5),
                    None,
                    use_anim,
                    age if is_active else 9.9,
                    self._cur_slide_dir,
                    h,
                    letter_sp * 0.5,
                )

    # ------------------------------------------
    # 橫式排版與橫式動畫
    # ------------------------------------------
    def _paint_focus_3line(self, painter: QPainter, cfg: dict, skip_idx: int = -1) -> None:
        w, h = float(self.width()), float(self.height())
        font_family = cfg.get("lyrics_font", "Microsoft JhengHei UI")
        base_size = max(16, int(cfg.get("lyrics_size", 34)))
        accent_col = QColor(cfg.get("lyrics_accent", "#9bb7f7"))
        text_col = QColor(cfg.get("lyrics_text_color", "#f2f6ff"))
        out_col = QColor(cfg.get("lyrics_outline_color", "#0b0e17"))
        out_w = float(cfg.get("lyrics_outline_width", 5))
        align = cfg.get("lyrics_align", "center")
        show_sub = bool(cfg.get("lyrics_show_sub", True))
        letter_sp = float(cfg.get("lyrics_letter_spacing", 0) or 0)
        anim_mode = self._active_anim(cfg)
        age = max(0.0, time.monotonic() - self._line_enter_t) * self._anim_speed_scale(cfg)

        center_y = h * 0.50
        step_y = max(base_size * 1.65, h * 0.27)
        pad_x = 32.0

        self._draw_countdown_dots(painter, cfg, max(20.0, center_y - step_y * 0.92))

        n = len(self._lines)
        base_i = int(round(self._visual_idx))
        for idx in range(max(0, base_i - 2), min(n, base_i + 3)):
            if idx == skip_idx:
                continue
            item = self._lines[idx]
            txt = (item.get("text") or "").strip()
            sub = (item.get("sub_text") or "").strip() if show_sub else ""
            if not txt:
                continue

            delta = idx - self._visual_idx
            dist = abs(delta)
            if dist > 1.85:
                continue

            focus = max(0.0, 1.0 - dist)
            scale = 0.74 + 0.26 * (focus ** 1.3)
            if delta < -0.05:
                alpha = max(0.0, 0.50 * (1.0 - max(0.0, dist - 0.1) * 0.72))
            elif delta > 0.05:
                alpha = max(0.0, 0.68 * (1.0 - max(0.0, dist - 0.1) * 0.62))
            else:
                alpha = 1.0

            cur_size = max(12, int(round(base_size * scale)))
            font = self._make_h_font(font_family, cur_size, QFont.Bold if focus > 0.5 else QFont.DemiBold, letter_sp * scale)
            fm = QFontMetrics(font)
            is_active = (idx == self._active_idx)
            plain_txt = strip_inline_fx(txt)
            tw = _measure_styled_line_width(fm, parse_styled_chars(txt)) if is_active else float(fm.horizontalAdvance(plain_txt))
            tx = self._compute_text_x(tw, align, pad_x)

            sub_shift = (cur_size * 0.22) if (sub and focus > 0.45) else 0.0
            y_center = center_y + delta * step_y - sub_shift
            baseline_y = y_center + (fm.ascent() - fm.descent()) * 0.5

            fill_c = QColor(text_col)
            fill_c.setAlpha(int(255 * max(0.0, min(1.0, alpha))))
            stroke_c = QColor(out_col)
            stroke_c.setAlpha(int(225 * max(0.0, min(1.0, alpha))))
            glow_c = None
            if focus > 0.35:
                glow_c = QColor(accent_col)
                glow_c.setAlpha(int(175 * focus))

            if is_active:
                _draw_animated_horizontal_line(
                    painter,
                    txt,
                    tx,
                    baseline_y,
                    font,
                    QBrush(fill_c),
                    stroke_c,
                    out_w * (0.65 + 0.35 * focus),
                    glow_c,
                    anim_mode,
                    age,
                    self._cur_slide_dir,
                )
            else:
                _draw_outlined_text(
                    painter,
                    plain_txt,
                    tx,
                    baseline_y,
                    font,
                    QBrush(fill_c),
                    stroke_c,
                    out_w * (0.65 + 0.35 * focus),
                    glow_color=glow_c,
                )

            if sub and focus > 0.35:
                sub_font = self._make_h_font(font_family, max(11, int(round(base_size * 0.52))), QFont.DemiBold, letter_sp * 0.5)
                sfm = QFontMetrics(sub_font)
                stw = float(sfm.horizontalAdvance(sub))
                stx = self._compute_text_x(stw, align, pad_x)
                sub_baseline = baseline_y + sfm.height() * 0.96
                sub_fill = QColor(accent_col).lighter(122)
                sub_fill.setAlpha(int(230 * focus))
                sub_out = QColor(out_col)
                sub_out.setAlpha(int(210 * focus))
                _draw_outlined_text(
                    painter,
                    sub,
                    stx,
                    sub_baseline,
                    sub_font,
                    QBrush(sub_fill),
                    sub_out,
                    _scale_outline_w(out_w, 0.65, 1.5),
                    glow_color=None,
                )

    def _paint_karaoke_sweep(self, painter: QPainter, cfg: dict) -> None:
        w, h = float(self.width()), float(self.height())
        font_family = cfg.get("lyrics_font", "Microsoft JhengHei UI")
        base_size = max(18, int(cfg.get("lyrics_size", 34)))
        accent_col = QColor(cfg.get("lyrics_accent", "#9bb7f7"))
        text_col = QColor(cfg.get("lyrics_text_color", "#f2f6ff"))
        out_col = QColor(cfg.get("lyrics_outline_color", "#0b0e17"))
        out_w = float(cfg.get("lyrics_outline_width", 5))
        align = cfg.get("lyrics_align", "center")
        show_sub = bool(cfg.get("lyrics_show_sub", True))
        letter_sp = float(cfg.get("lyrics_letter_spacing", 0) or 0)
        anim_mode = self._active_anim(cfg)
        age = max(0.0, time.monotonic() - self._line_enter_t) * self._anim_speed_scale(cfg)
        pad_x = 32.0

        self._draw_countdown_dots(painter, cfg, 24.0)

        idx = self._active_idx
        if idx < 0:
            first = next((it for it in self._lines if (it.get("text") or "").strip()), None)
            if first:
                f = self._make_h_font(font_family, max(14, int(base_size * 0.78)), QFont.DemiBold, letter_sp * 0.78)
                fm = QFontMetrics(f)
                t = strip_inline_fx(first["text"].strip())
                tx = self._compute_text_x(float(fm.horizontalAdvance(t)), align, pad_x)
                c = QColor(text_col)
                c.setAlpha(155)
                oc = QColor(out_col)
                oc.setAlpha(165)
                _draw_outlined_text(painter, t, tx, h * 0.55, f, QBrush(c), oc, out_w * 0.7)
            return

        cur = self._lines[idx] if 0 <= idx < len(self._lines) else None
        nxt = None
        for j in range(idx + 1, len(self._lines)):
            if (self._lines[j].get("text") or "").strip():
                nxt = self._lines[j]
                break

        if cur and (cur.get("text") or "").strip():
            txt = cur["text"].strip()
            sub = (cur.get("sub_text") or "").strip() if show_sub else ""
            font = self._make_h_font(font_family, base_size, QFont.Bold, letter_sp)
            fm = QFontMetrics(font)
            tw = _measure_styled_line_width(fm, parse_styled_chars(txt))
            tx = self._compute_text_x(tw, align, pad_x)
            base_y = h * (0.44 if (sub or nxt) else 0.56) + (fm.ascent() - fm.descent()) * 0.35

            unswept = QColor(text_col)
            unswept.setAlpha(168)
            _draw_animated_horizontal_line(
                painter, txt, tx, base_y, font, QBrush(unswept), out_col, out_w, None, anim_mode, age, self._cur_slide_dir
            )

            sweep_w = tw * self._line_progress
            if sweep_w > 1.0:
                painter.save()
                painter.setClipRect(QRectF(tx - 16.0, 0.0, sweep_w + 16.0, h))
                grad = QLinearGradient(QPointF(tx, 0), QPointF(tx + max(1.0, tw), 0))
                grad.setColorAt(0.0, accent_col.lighter(115))
                grad.setColorAt(0.6, QColor(accent_col))
                grad.setColorAt(1.0, QColor("#ffffff"))
                glow = QColor(accent_col)
                glow.setAlpha(165)
                _draw_animated_horizontal_line(
                    painter, txt, tx, base_y, font, QBrush(grad), out_col, out_w, glow, anim_mode, age, self._cur_slide_dir
                )
                painter.restore()

            next_y_start = base_y + fm.descent() + 10.0
            if sub:
                sf = self._make_h_font(font_family, max(12, int(base_size * 0.52)), QFont.DemiBold, letter_sp * 0.5)
                sfm = QFontMetrics(sf)
                stx = self._compute_text_x(float(sfm.horizontalAdvance(sub)), align, pad_x)
                sc = QColor(accent_col).lighter(125)
                sc.setAlpha(220)
                _draw_outlined_text(painter, sub, stx, next_y_start + sfm.ascent(), sf, QBrush(sc), out_col, _scale_outline_w(out_w, 0.6, 1.5))
                next_y_start += sfm.height() + 6.0

            if nxt:
                nt = strip_inline_fx(nxt["text"].strip())
                nf = self._make_h_font(font_family, max(13, int(base_size * 0.68)), QFont.DemiBold, letter_sp * 0.68)
                nfm = QFontMetrics(nf)
                ntx = self._compute_text_x(float(nfm.horizontalAdvance(nt)), align, pad_x)
                nc = QColor(text_col)
                nc.setAlpha(145)
                noc = QColor(out_col)
                noc.setAlpha(165)
                _draw_outlined_text(
                    painter, nt, ntx, min(h - 14.0, next_y_start + nfm.ascent() + 4.0), nf, QBrush(nc), noc, _scale_outline_w(out_w, 0.65, 1.5)
                )

    def _paint_minimal_dual(self, painter: QPainter, cfg: dict) -> None:
        w, h = float(self.width()), float(self.height())
        font_family = cfg.get("lyrics_font", "Microsoft JhengHei UI")
        base_size = max(16, int(cfg.get("lyrics_size", 34)))
        accent_col = QColor(cfg.get("lyrics_accent", "#9bb7f7"))
        text_col = QColor(cfg.get("lyrics_text_color", "#f2f6ff"))
        out_col = QColor(cfg.get("lyrics_outline_color", "#0b0e17"))
        out_w = float(cfg.get("lyrics_outline_width", 5))
        align = cfg.get("lyrics_align", "center")
        show_sub = bool(cfg.get("lyrics_show_sub", True))
        letter_sp = float(cfg.get("lyrics_letter_spacing", 0) or 0)
        anim_mode = self._active_anim(cfg)
        age = max(0.0, time.monotonic() - self._line_enter_t) * self._anim_speed_scale(cfg)
        pad_x = 32.0

        self._draw_countdown_dots(painter, cfg, 24.0)

        idx = self._active_idx
        if idx < 0 or idx >= len(self._lines):
            return
        cur = self._lines[idx]
        txt = (cur.get("text") or "").strip()
        if not txt:
            return
        sub = (cur.get("sub_text") or "").strip() if show_sub else ""

        font = self._make_h_font(font_family, base_size, QFont.Bold, letter_sp)
        fm = QFontMetrics(font)
        tw = _measure_styled_line_width(fm, parse_styled_chars(txt))
        tx = self._compute_text_x(tw, align, pad_x)
        base_y = h * (0.48 if sub else 0.56)

        gc = QColor(accent_col)
        gc.setAlpha(135)
        _draw_animated_horizontal_line(
            painter, txt, tx, base_y, font, QBrush(text_col), out_col, out_w, gc, anim_mode, age, self._cur_slide_dir
        )

        if sub:
            sf = self._make_h_font(font_family, max(12, int(base_size * 0.54)), QFont.DemiBold, letter_sp * 0.5)
            sfm = QFontMetrics(sf)
            stx = self._compute_text_x(float(sfm.horizontalAdvance(sub)), align, pad_x)
            sc = QColor(accent_col).lighter(125)
            sc.setAlpha(220)
            _draw_outlined_text(painter, sub, stx, base_y + sfm.height() + 4.0, sf, QBrush(sc), out_col, _scale_outline_w(out_w, 0.6, 1.5))


# ==========================================
# 2. OBS 獨立透明「現在播放歌名＋已唱歌單」視窗
# ==========================================
class OBSSetlistWindow(_ResizableTransparentWindow):
    """藝廊畫冊極簡透明歌單視窗（大尺寸「正在播放」主視覺卡片 ＋ 精簡克制本場歌單）"""

    _close_menu_label = "❌ 關閉歌單視窗"

    def __init__(
        self,
        get_cfg_fn: Callable[[], dict],
        get_bars_fn: Callable[[], List[float]],
        parent=None,
    ):
        super().__init__("YTSC_Karaoke_Setlist", min_w=320, min_h=152)
        self._get_cfg = get_cfg_fn
        self._get_bars = get_bars_fn
        self.resize(424, 468)

        self._now_title: str = ""
        self._now_artist: str = ""
        self._now_pitch: int = 0
        self._progress: float = 0.0
        self._is_playing: bool = False
        self._sung_list: List[dict] = []
        self._queue_list: List[dict] = []

        self._timer = QTimer(self)
        self._timer.timeout.connect(self.update)
        self._timer.start(33)

    def set_setlist_state(
        self,
        now_title: str,
        now_artist: str,
        now_pitch: int,
        progress: float,
        is_playing: bool,
        sung_list: List[dict],
        queue_list: List[dict],
    ) -> None:
        self._now_title = now_title or ""
        self._now_artist = now_artist or ""
        self._now_pitch = int(now_pitch or 0)
        self._progress = max(0.0, min(1.0, float(progress)))
        self._is_playing = bool(is_playing)
        self._sung_list = list(sung_list or [])
        self._queue_list = list(queue_list or [])
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.fillRect(self.rect(), Qt.transparent)
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        cfg = self._get_cfg()
        mode = cfg.get("setlist_mode", "both")
        font_family = cfg.get("setlist_font", "Microsoft JhengHei UI")
        fstyle = (cfg.get("setlist_frame_style") or "ed_gallery").strip().lower()
        bg_hex = cfg.get("setlist_bg_color", "#f2f1ef")
        bd_hex = cfg.get("setlist_border_color", "#c2bfba")
        txt_hex = cfg.get("setlist_text_color", "#18181b")
        muted_hex = cfg.get("setlist_muted_color", "#7a7772")
        acc_hex = cfg.get("setlist_accent", "#1f1f23")
        max_rows = max(3, int(cfg.get("setlist_max_rows", 8)))
        show_key = bool(cfg.get("setlist_show_key_badge", True))

        bg_col = QColor(bg_hex)
        bd_col = QColor(bd_hex)
        txt_col = QColor(txt_hex)
        muted_col = QColor(muted_hex)
        accent = QColor(acc_hex)
        is_dark = (bg_col.red() * 0.299 + bg_col.green() * 0.587 + bg_col.blue() * 0.114) < 115

        w = float(self.width())
        h = float(self.height())
        pad = 10.0
        card_w = w - pad * 2.0

        # === 1. 頂部「正在播放」大視覺主卡（明顯放大歌名與層次感） ===
        np_h = 136.0 if mode != "now_only" else max(136.0, min(170.0, h - pad * 2.0))
        np_rect = QRectF(pad, pad, card_w, np_h)

        draw_jp_card_frame(
            painter,
            np_rect,
            frame_style=fstyle if fstyle.startswith("ed_") else "ed_gallery",
            bg_color=bg_hex,
            bg_alpha=246,
            border_color=bd_hex,
            border_width=0.9,
            corner_radius=0.0,
            accent_color=acc_hex,
            title_tag="",
            compact=False,
        )

        # 左側內縮（ed_split 有墨黑直帶，避開 16px 側帶）
        inner_l = pad + (28.0 if fstyle == "ed_split" else 20.0)
        inner_r = np_rect.right() - 20.0
        inner_w = max(80.0, inner_r - inner_l)

        # 頂部細標列：NOW PLAYING ＋ 迷你建築律動條 ＋ 右側 Key 細框標
        top_y = np_rect.top() + 18.0
        f_tag = QFont("Arial", 8, QFont.Normal)
        f_tag.setLetterSpacing(QFont.AbsoluteSpacing, 2.0)
        painter.setFont(f_tag)
        tag_str = "NOW PLAYING" if self._is_playing else "STANDBY"
        tag_col = accent if self._is_playing else muted_col
        painter.setPen(tag_col)
        tag_fm = QFontMetrics(f_tag)
        tag_w = float(tag_fm.horizontalAdvance(tag_str))
        painter.drawText(QRectF(inner_l, top_y, tag_w + 6.0, 16.0), Qt.AlignLeft | Qt.AlignVCenter, tag_str)

        # 迷你 5 條極細音頻律動線（緊貼 NOW PLAYING 右側，完全不佔主歌名寬度）
        eq_x0 = inner_l + tag_w + 12.0
        eq_base_y = top_y + 13.0
        bars = self._get_bars() if self._is_playing else [0.18, 0.24, 0.16, 0.22, 0.14]
        painter.setPen(Qt.NoPen)
        for i, lvl in enumerate(bars[:5]):
            bh = max(2.5, min(11.0, lvl * 11.0)) if self._is_playing else (2.5 + (i % 2) * 1.5)
            bc = QColor(accent if self._is_playing else muted_col)
            bc.setAlpha(220 if self._is_playing else 120)
            painter.setBrush(bc)
            painter.drawRect(QRectF(eq_x0 + i * 4.2, eq_base_y - bh, 2.0, bh))

        # 右側 Key 細框微標（0px 直角）
        if show_key and self._now_title and self._now_pitch != 0:
            key_txt = f"{self._now_pitch:+d} KEY"
            f_key = QFont("Arial", 7, QFont.Normal)
            f_key.setLetterSpacing(QFont.AbsoluteSpacing, 1.2)
            painter.setFont(f_key)
            kfm = QFontMetrics(f_key)
            kw = float(kfm.horizontalAdvance(key_txt)) + 14.0
            krect = QRectF(inner_r - kw, top_y - 1.0, kw, 18.0)
            painter.setPen(QPen(accent, 0.9))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(krect)
            painter.setPen(accent)
            painter.drawText(krect, Qt.AlignCenter, key_txt)

        # 主歌名（大字體視覺核心：22pt 起，長歌名自動微調至 19pt / 17pt 確保大器不憋屈）
        display_title = self._now_title or "等待選歌演唱"
        chosen_pt = 22
        for cand_pt in (22, 19, 17):
            f_try = QFont(font_family, cand_pt, QFont.DemiBold)
            if QFontMetrics(f_try).horizontalAdvance(display_title) <= inner_w:
                chosen_pt = cand_pt
                break
            chosen_pt = cand_pt
        f_title = QFont(font_family, chosen_pt, QFont.DemiBold)
        f_title.setLetterSpacing(QFont.AbsoluteSpacing, 0.6)
        painter.setFont(f_title)
        tfm = QFontMetrics(f_title)
        elided_title = tfm.elidedText(display_title, Qt.ElideRight, int(inner_w))
        title_col = txt_col if self._now_title else muted_col
        painter.setPen(title_col)
        title_y = top_y + 24.0
        painter.drawText(QRectF(inner_l, title_y, inner_w, 40.0), Qt.AlignLeft | Qt.AlignVCenter, elided_title)

        # 原唱副標（柔和克制灰字）
        f_art = QFont(font_family, 10, QFont.Normal)
        f_art.setLetterSpacing(QFont.AbsoluteSpacing, 0.4)
        painter.setFont(f_art)
        afm = QFontMetrics(f_art)
        display_art = f"—  {self._now_artist}" if self._now_artist else ("於歌回控制台點選曲目播放" if not self._now_title else "")
        if display_art:
            elided_art = afm.elidedText(display_art, Qt.ElideRight, int(inner_w))
            painter.setPen(muted_col)
            painter.drawText(QRectF(inner_l, title_y + 42.0, inner_w, 20.0), Qt.AlignLeft | Qt.AlignVCenter, elided_art)

        # 底部 3px 精密建築進度細線 ＋ 垂直刻度針
        prog_y = np_rect.bottom() - 15.0
        track_col = QColor(255, 255, 255, 34) if is_dark else QColor(24, 24, 27, 26)
        painter.setPen(Qt.NoPen)
        painter.setBrush(track_col)
        painter.drawRect(QRectF(inner_l, prog_y, inner_w, 2.8))
        if self._progress > 0.002:
            fill_w = inner_w * self._progress
            painter.setBrush(accent)
            painter.drawRect(QRectF(inner_l, prog_y, fill_w, 2.8))
            painter.drawRect(QRectF(inner_l + fill_w - 0.8, prog_y - 2.2, 1.5, 7.2))

        if mode == "now_only":
            return

        # === 2. 底下精簡克制歌單區（視覺退後一階，不與上方正在播放搶焦點） ===
        list_top = np_rect.bottom() + 8.0
        list_h = h - list_top - pad
        if list_h < 64.0:
            return

        panel_rect = QRectF(pad, list_top, card_w, list_h)
        # 略低於主卡的不透明度與細框線，層次分明
        sub_bg = QColor(bg_col)
        sub_bg.setAlpha(224)
        sub_bd = QColor(bd_col)
        sub_bd.setAlpha(155)
        painter.setPen(QPen(sub_bd, 0.85))
        painter.setBrush(sub_bg)
        painter.drawRect(panel_rect)

        if fstyle == "ed_split":
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#e8e7e4") if is_dark else accent)
            painter.drawRect(QRectF(pad, list_top, 6.0, list_h))

        # 歌單極簡頁眉
        hdr_y = list_top + 10.0
        f_hdr = QFont("Arial", 7, QFont.Normal)
        f_hdr.setLetterSpacing(QFont.AbsoluteSpacing, 1.8)
        painter.setFont(f_hdr)
        painter.setPen(muted_col)
        painter.drawText(QRectF(inner_l, hdr_y, inner_w - 64.0, 16.0), Qt.AlignLeft | Qt.AlignVCenter, "SETLIST  ·  本場歌單")

        count_txt = f"{len(self._sung_list):02d} TRACKS"
        painter.setPen(accent)
        painter.drawText(QRectF(inner_l, hdr_y, inner_w, 16.0), Qt.AlignRight | Qt.AlignVCenter, count_txt)

        div_y = hdr_y + 21.0
        div_col = QColor(bd_col)
        div_col.setAlpha(135)
        painter.setPen(QPen(div_col, 0.75))
        painter.drawLine(QPointF(inner_l, div_y), QPointF(inner_r, div_y))

        # 精簡行距（23px / 9.5pt），讓歌單安靜清爽地襯托上方大標題
        row_y = div_y + 7.0
        row_h = 23.0
        avail_rows = max(1, min(max_rows, int((panel_rect.bottom() - row_y - 10.0) // row_h)))

        next_items = self._queue_list[:2] if (mode == "full" and self._queue_list) else []
        sung_budget = max(1, avail_rows - (len(next_items) + 1 if next_items else 0))
        visible_sung = self._sung_list[-sung_budget:] if self._sung_list else []
        start_num = max(1, len(self._sung_list) - len(visible_sung) + 1)

        f_row = QFont(font_family, 9, QFont.Normal)
        f_row_cur = QFont(font_family, 9, QFont.DemiBold)
        f_num = QFont("Consolas", 8, QFont.Normal)

        if not visible_sung and not next_items:
            painter.setFont(f_row)
            painter.setPen(muted_col)
            painter.drawText(QRectF(inner_l, row_y + 8.0, inner_w, 24.0), Qt.AlignCenter, "尚無演唱紀錄")
            return

        for idx_offset, entry in enumerate(visible_sung):
            num = start_num + idx_offset
            is_latest = (num == len(self._sung_list)) and self._is_playing and (entry.get("title") == self._now_title)

            if is_latest:
                # 僅用極細 2px 左側刻度線標記目前曲目，零厚重圓角底塊
                painter.setPen(Qt.NoPen)
                painter.setBrush(accent)
                painter.drawRect(QRectF(inner_l - 8.0, row_y + 4.0, 2.0, row_h - 9.0))

            painter.setFont(f_num)
            painter.setPen(accent if is_latest else muted_col)
            painter.drawText(QRectF(inner_l, row_y, 22.0, row_h - 2.0), Qt.AlignLeft | Qt.AlignVCenter, f"{num:02d}")

            title_str = entry.get("title", "")
            art_str = (entry.get("artist") or "").strip()
            text_x = inner_l + 24.0
            avail_text_w = max(40.0, inner_r - text_x)

            painter.setFont(f_row_cur if is_latest else f_row)
            rfm = QFontMetrics(painter.font())
            if art_str:
                t_w = rfm.horizontalAdvance(title_str)
                if t_w + 36.0 < avail_text_w:
                    row_ink = txt_col if is_latest else QColor(txt_col.red(), txt_col.green(), txt_col.blue(), 205)
                    painter.setPen(row_ink)
                    painter.drawText(QRectF(text_x, row_y, t_w + 4.0, row_h - 2.0), Qt.AlignLeft | Qt.AlignVCenter, title_str)
                    art_x = text_x + t_w + 7.0
                    art_avail = max(12.0, inner_r - art_x)
                    art_elided = rfm.elidedText(f"· {art_str}", Qt.ElideRight, int(art_avail))
                    painter.setFont(f_row)
                    painter.setPen(muted_col)
                    painter.drawText(QRectF(art_x, row_y, art_avail, row_h - 2.0), Qt.AlignLeft | Qt.AlignVCenter, art_elided)
                else:
                    elided = rfm.elidedText(f"{title_str} · {art_str}", Qt.ElideRight, int(avail_text_w))
                    row_ink = txt_col if is_latest else QColor(txt_col.red(), txt_col.green(), txt_col.blue(), 205)
                    painter.setPen(row_ink)
                    painter.drawText(QRectF(text_x, row_y, avail_text_w, row_h - 2.0), Qt.AlignLeft | Qt.AlignVCenter, elided)
            else:
                elided = rfm.elidedText(title_str, Qt.ElideRight, int(avail_text_w))
                row_ink = txt_col if is_latest else QColor(txt_col.red(), txt_col.green(), txt_col.blue(), 205)
                painter.setPen(row_ink)
                painter.drawText(QRectF(text_x, row_y, avail_text_w, row_h - 2.0), Qt.AlignLeft | Qt.AlignVCenter, elided)
            row_y += row_h

        if next_items and row_y + row_h <= panel_rect.bottom() - 8.0:
            row_y += 5.0
            painter.setPen(QPen(div_col, 0.7))
            painter.drawLine(QPointF(inner_l, row_y), QPointF(inner_r, row_y))
            row_y += 6.0
            painter.setFont(f_hdr)
            painter.setPen(muted_col)
            painter.drawText(QRectF(inner_l, row_y, inner_w, 14.0), Qt.AlignLeft | Qt.AlignVCenter, "NEXT UP  ·  待唱")
            row_y += 16.0
            for q_item in next_items:
                if row_y + row_h > panel_rect.bottom() - 6.0:
                    break
                qt_str = q_item.get("title", "")
                qa_str = (q_item.get("artist") or "").strip()
                q_label = f"{qt_str} · {qa_str}" if qa_str else qt_str
                painter.setFont(f_row)
                qfm = QFontMetrics(f_row)
                elided = qfm.elidedText(q_label, Qt.ElideRight, int(inner_w - 16.0))
                painter.setPen(muted_col)
                painter.drawText(QRectF(inner_l + 4.0, row_y, inner_w - 4.0, row_h - 2.0), Qt.AlignLeft | Qt.AlignVCenter, f"▸  {elided}")
                row_y += row_h


# ==========================================
# 3. 動畫懸停即時 60 FPS 浮動預覽卡片（滑鼠停留 1 秒出現）
# ==========================================
class LyricsAnimPreviewPopup(QWidget):
    """懸停在進場／退場動畫下拉選單上 1 秒後自動出現的即時 60 FPS 動畫預覽窗。"""

    def __init__(self, get_cfg_fn: Callable[[], dict], parent=None):
        super().__init__(parent)
        self._get_cfg = get_cfg_fn
        self.setWindowFlags(Qt.ToolTip | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

        self._kind: str = "enter"          # "enter" | "exit"
        self._requested_mode: str = "stagger_pop"
        self._resolved_mode: str = "stagger_pop"
        self._cycle_start_t: float = time.monotonic()
        self._slide_dir: int = 1
        self._pix_cache: dict = {}

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._on_tick)
        self.resize(344, 152)

    def _pick_resolved_mode(self) -> None:
        if self._kind == "word_fx":
            self._resolved_mode = self._requested_mode if self._requested_mode in INLINE_WORD_FX_CODES else INLINE_WORD_FX_CODES[0]
            self._pix_cache.clear()
            return
        pool = LYRICS_EXIT_ANIM_MODES if self._kind == "exit" else LYRICS_ANIM_MODES
        if self._requested_mode == "random":
            cands = [m for m in pool if m != self._resolved_mode] or list(pool)
            self._resolved_mode = random.choice(cands)
        elif self._requested_mode in pool:
            self._resolved_mode = self._requested_mode
        else:
            self._resolved_mode = pool[0]
        self._slide_dir = -self._slide_dir
        self._pix_cache.clear()

    def _preview_orient(self, cfg: dict) -> str:
        if self._kind == "word_fx":
            return "horizontal"
        o = (cfg or {}).get("lyrics_orientation", "horizontal")
        return "vertical" if o == "vertical" else "horizontal"

    def show_preview(self, kind: str, anim_mode: str, anchor: Optional[QWidget] = None) -> None:
        norm_kind = kind if kind in ("enter", "exit", "word_fx") else "enter"
        changed = (norm_kind != self._kind) or (anim_mode != self._requested_mode) or (not self.isVisible())
        self._kind = norm_kind
        default_m = "big" if norm_kind == "word_fx" else ("glitch_noise" if norm_kind == "exit" else "stagger_pop")
        self._requested_mode = anim_mode or default_m
        if changed:
            self._pick_resolved_mode()
            self._cycle_start_t = time.monotonic()

        cfg = self._get_cfg() or {}
        orient = self._preview_orient(cfg)
        if orient == "vertical":
            self.resize(224, 276)
        elif norm_kind == "word_fx":
            self.resize(376, 166)
        else:
            self.resize(344, 152)

        if anchor is not None:
            self._position_near(anchor)

        if not self._timer.isActive():
            self._timer.start(16)
        if not self.isVisible():
            self.show()
        self.update()

    def hide_preview(self) -> None:
        if self._timer.isActive():
            self._timer.stop()
        self._pix_cache.clear()
        if self.isVisible():
            self.hide()

    def closeEvent(self, event) -> None:
        self.hide_preview()
        super().closeEvent(event)

    def _position_near(self, anchor: QWidget) -> None:
        try:
            top_left = anchor.mapToGlobal(QPoint(0, 0))
            aw, ah = anchor.width(), anchor.height()
        except Exception:
            return
        pw, ph = self.width(), self.height()
        scr = QApplication.screenAt(top_left) or QApplication.primaryScreen()
        if self._kind == "word_fx":
            # 局部字詞特效按鈕為橫向排列，預覽窗優先浮在按鈕正上方，避免遮住左右其他特效按鈕
            x = top_left.x() + (aw - pw) // 2
            y = top_left.y() - ph - 10
            if scr is not None:
                avail = scr.availableGeometry()
                if y < avail.top() + 8:
                    y = top_left.y() + ah + 10
                x = max(avail.left() + 8, min(x, avail.right() - pw - 8))
                y = max(avail.top() + 8, min(y, avail.bottom() - ph - 8))
            self.move(x, y)
            return

        # 優先顯示在右側面板左邊，完全不擋住下拉選項
        x = top_left.x() - pw - 14
        y = top_left.y() + (ah - ph) // 2

        if scr is not None:
            avail = scr.availableGeometry()
            if x < avail.left() + 8:
                x = top_left.x() + aw + 14
            x = max(avail.left() + 8, min(x, avail.right() - pw - 8))
            y = max(avail.top() + 8, min(y, avail.bottom() - ph - 8))
        self.move(x, y)

    def _on_tick(self) -> None:
        if not self.isVisible():
            self._timer.stop()
            return
        cfg = self._get_cfg() or {}
        speed = max(0.30, min(2.50, float(cfg.get("lyrics_anim_speed", 100) or 100) / 100.0))
        elapsed = (time.monotonic() - self._cycle_start_t) * speed
        cycle_len = 1.65 if self._kind == "exit" else 2.15
        if elapsed >= cycle_len:
            self._cycle_start_t = time.monotonic()
            if self._requested_mode == "random":
                self._pick_resolved_mode()
            else:
                self._slide_dir = -self._slide_dir
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        w, h = float(self.width()), float(self.height())
        cfg = self._get_cfg() or {}
        orient = self._preview_orient(cfg)
        accent_col = QColor(cfg.get("lyrics_accent", "#9bb7f7"))

        # 外框暗黑磨砂卡片
        card = QRectF(3.0, 3.0, w - 6.0, h - 6.0)
        painter.setPen(QPen(QColor(accent_col.red(), accent_col.green(), accent_col.blue(), 135), 1.2))
        painter.setBrush(QColor(15, 19, 28, 244))
        painter.drawRoundedRect(card, 12.0, 12.0)

        # 頂部膠囊標籤 + 動畫名稱
        if self._kind == "word_fx":
            badge_txt = "字詞特效"
            badge_bg = QColor("#362b1c")
            badge_fg = QColor("#f5d18c")
            cur_label = INLINE_WORD_FX_LABELS.get(self._resolved_mode, self._resolved_mode)
            title_txt = cur_label
        else:
            badge_txt = "退場預覽" if self._kind == "exit" else "進場預覽"
            badge_bg = QColor("#2e2445") if self._kind == "exit" else QColor("#20324d")
            badge_fg = QColor("#d0baf5") if self._kind == "exit" else QColor("#a5c3fb")
            labels = LYRICS_EXIT_ANIM_LABELS if self._kind == "exit" else LYRICS_ENTER_ANIM_LABELS
            cur_label = labels.get(self._resolved_mode, self._resolved_mode).split("（")[0]
            title_txt = f"隨機 · {cur_label}" if self._requested_mode == "random" else cur_label
        f_badge = QFont("Microsoft JhengHei UI", 8, QFont.Bold)
        painter.setFont(f_badge)
        bfm = QFontMetrics(f_badge)
        bw = bfm.horizontalAdvance(badge_txt) + 14.0
        br = QRectF(14.0, 11.0, bw, 20.0)
        painter.setPen(Qt.NoPen)
        painter.setBrush(badge_bg)
        painter.drawRoundedRect(br, 9.0, 9.0)
        painter.setPen(badge_fg)
        painter.drawText(br, Qt.AlignCenter, badge_txt)

        f_title = QFont("Microsoft JhengHei UI", 9, QFont.Bold)
        painter.setFont(f_title)
        painter.setPen(QColor("#dce5f8"))
        painter.drawText(
            QRectF(br.right() + 8.0, 11.0, max(20.0, w - br.right() - 22.0), 20.0),
            Qt.AlignLeft | Qt.AlignVCenter,
            title_txt,
        )

        # 內層預覽舞台（低對比格紋底，清楚看見透明漸層與雜訊消散）
        stage = QRectF(12.0, 38.0, w - 24.0, h - 50.0)
        painter.save()
        clip_path = QPainterPath()
        clip_path.addRoundedRect(stage, 8.0, 8.0)
        painter.setClipPath(clip_path)
        painter.fillRect(stage, QColor(20, 24, 36, 235))
        tile = 12
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(255, 255, 255, 7))
        sx0, sy0 = int(stage.left()), int(stage.top())
        sx1, sy1 = int(stage.right()) + 1, int(stage.bottom()) + 1
        for gy in range(sy0, sy1, tile):
            row_odd = ((gy - sy0) // tile) % 2
            for gx in range(sx0 + row_odd * tile, sx1, tile * 2):
                painter.drawRect(gx, gy, tile, tile)

        # 將座標原點移至 stage 內部渲染即時動畫
        painter.translate(stage.left(), stage.top())
        sw, sh = stage.width(), stage.height()

        speed = max(0.30, min(2.50, float(cfg.get("lyrics_anim_speed", 100) or 100) / 100.0))
        elapsed = max(0.0, (time.monotonic() - self._cycle_start_t) * speed)
        sample_txt = "星光落在旋律裡" if orient == "horizontal" else "星光落旋律"
        sample_item = {"text": sample_txt, "sub_text": ""}
        preview_pt = 21 if orient == "horizontal" else 19
        preview_cfg = dict(cfg)
        preview_cfg["lyrics_align"] = "center"
        preview_cfg["lyrics_show_sub"] = False

        if self._kind == "word_fx":
            fx_sample = f"星光落在{{{self._resolved_mode}:旋律}}裡"
            font_family = preview_cfg.get("lyrics_font", "Microsoft JhengHei UI")
            text_col = QColor(preview_cfg.get("lyrics_text_color", "#f2f6ff"))
            out_col = QColor(preview_cfg.get("lyrics_outline_color", "#0b0e17"))
            out_w = _scale_outline_w(float(preview_cfg.get("lyrics_outline_width", 5)), 0.62, 1.4)
            letter_sp = float(preview_cfg.get("lyrics_letter_spacing", 0) or 0) * 0.65
            glow = QColor(accent_col)
            glow.setAlpha(110)
            hf = _make_spaced_font(font_family, 24, QFont.Bold, letter_sp)
            fm = QFontMetrics(hf)
            tw = _measure_styled_line_width(fm, parse_styled_chars(fx_sample))
            tx = (sw - tw) * 0.5
            y_ratio = 0.48 if self._resolved_mode == "melt" else (0.67 if self._resolved_mode == "bubble" else 0.55)
            by = sh * y_ratio + (fm.ascent() - fm.descent()) * 0.5
            # 對焦預覽尾段循環柔緩失焦，方便使用者在懸停時完整看見拉焦過程
            fx_age = max(0.02, elapsed)
            if self._resolved_mode == "focus" and elapsed > 1.65:
                fx_age = max(0.02, (2.15 - elapsed) * 1.2)
            _draw_animated_horizontal_line(
                painter, fx_sample, tx, by, hf, QBrush(text_col), out_col, out_w, glow,
                "none", fx_age, 1,
            )
        elif self._kind == "enter":
            # 0.00 ~ 1.85s 播放進場與停留；1.85 ~ 2.15s 短暫淡出準備下一輪
            if elapsed < 1.90:
                fade_mul = 1.0 if elapsed < 1.68 else max(0.0, 1.0 - (elapsed - 1.68) / 0.22)
                painter.setOpacity(fade_mul)
                font_family = preview_cfg.get("lyrics_font", "Microsoft JhengHei UI")
                text_col = QColor(preview_cfg.get("lyrics_text_color", "#f2f6ff"))
                out_col = QColor(preview_cfg.get("lyrics_outline_color", "#0b0e17"))
                out_w = _scale_outline_w(float(preview_cfg.get("lyrics_outline_width", 5)), 0.65, 1.4)
                letter_sp = float(preview_cfg.get("lyrics_letter_spacing", 0) or 0) * 0.65
                glow = QColor(accent_col)
                glow.setAlpha(140)
                if orient == "vertical":
                    vf = QFont(font_family, preview_pt, QFont.Bold)
                    _draw_animated_vertical_column(
                        painter, sample_txt, sw * 0.5, sh * 0.5, vf, QBrush(text_col), out_col, out_w, glow,
                        self._resolved_mode, elapsed, self._slide_dir, sh, letter_sp,
                    )
                else:
                    hf = _make_spaced_font(font_family, preview_pt, QFont.Bold, letter_sp)
                    fm = QFontMetrics(hf)
                    tw = float(fm.horizontalAdvance(sample_txt))
                    tx = (sw - tw) * 0.5
                    by = sh * 0.50 + (fm.ascent() - fm.descent()) * 0.5
                    _draw_animated_horizontal_line(
                        painter, sample_txt, tx, by, hf, QBrush(text_col), out_col, out_w, glow,
                        self._resolved_mode, elapsed, self._slide_dir,
                    )
        else:
            # 退場預覽循環：0.0~0.42s 靜止顯示 → 0.42~1.14s 播放退場動畫 → 1.14~1.65s 留白
            enter_for_rest = cfg.get("lyrics_anim", "float_up")
            if enter_for_rest == "random":
                enter_for_rest = "float_up"
            if elapsed < 0.42:
                _draw_static_lyric_snapshot(
                    painter, sw, sh, preview_cfg, sample_item, orient, enter_for_rest, self._slide_dir, size_override=preview_pt
                )
            elif elapsed < 1.14:
                exit_p = (elapsed - 0.42) / 0.72
                _draw_exiting_lyric_line(
                    painter, sw, sh, preview_cfg, sample_item, orient, enter_for_rest, self._resolved_mode,
                    exit_p, self._slide_dir, cache=self._pix_cache, size_override=preview_pt,
                )

        painter.restore()
        painter.setPen(QPen(QColor(255, 255, 255, 20), 1.0))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(stage, 8.0, 8.0)
