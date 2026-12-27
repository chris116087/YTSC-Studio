import copy
from datetime import datetime
import html
import os
import re
import threading
import time
import weakref

from PyQt5.QtCore import QPoint, QRectF, QSize, Qt, QTimer, pyqtSignal, pyqtSlot
from PyQt5.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QFontMetrics,
    QIcon,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMenu,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from config import ICON_FILE
from database import get_tag_style_colors
from icons import get_duotone_icon, get_duotone_pixmap
from preset_styles import StylePresetBar, draw_jp_card_frame, get_default_preset_data, resolve_preset_path
from theme import (
    ACCENT_BLUE,
    ACCENT_GREEN,
    BG_CRUST,
    BG_MANTLE,
    BORDER_SUBTLE,
    DANGER_BTN_STYLE,
    MAIN_STYLESHEET,
    PRIMARY_BTN_STYLE,
    SUB_TAB_STYLE,
    SUCCESS_BTN_STYLE,
    TEXT_SUB,
)
from ui_animations import animate_card_border_flash, animate_page_fade
from utils import (
    BoundedLRUCache,
    format_display_name,
    get_cached_badge,
    get_cached_bg,
    get_http_session,
    get_local_emote_path,
    get_platform_icon,
)
from widgets_common import LabeledSliderWidget, NoFocusItemDelegate

_chat_avatar_cache = BoundedLRUCache(maxsize=200)
_chat_emote_cache = BoundedLRUCache(maxsize=300)
_EMOJI_PATTERN = re.compile(r"\[\[EMOJI:(.*?)\|(.*?)\]\]")


def _default_chat_style(name: str = "預設聊天室") -> dict:
    base = {
        "name": name,
        # 視窗與卡片尺寸
        "win_width": 460,
        "win_height": 620,
        "card_width": 420,
        "min_height": 64,
        "corner_radius": 16,
        "msg_gap": 10,
        "pad_bottom": 12,
        # 背景與邊框
        "show_bg": True,
        "bg_color": "#141826",
        "bg_alpha": 206,
        "bg_path": "",
        "bg_opacity": 100,
        "border_color": "#4f6599",
        "border_width": 1,
        # 頭像與元素座標
        "show_avatar": True,
        "avatar_x": 14,
        "avatar_y": 12,
        "avatar_size": 38,
        "show_platform": True,
        "show_time": False,
        "name_x": 62,
        "name_y": 10,
        "msg_x": 62,
        "msg_y": 33,
        "msg_w": 334,
        # 字體與顏色
        "font_family": "源樣明體月 SB",
        "name_size": 12,
        "name_color": "#93c5fd",
        "twitch_name_color": "#c4b5fd",
        "use_platform_name_color": True,
        "msg_size": 13,
        "msg_color": "#f1f5f9",
        "time_color": "#94a3b8",
        "enable_shadow": True,
        "shadow_color": "#000000",
        # 動態與保留
        "max_messages": 12,
        "fade_seconds": 0,  # 0 = 常駐不自動消失
        "slide_animation": True,
        # 初見觀眾專屬標記
        "enable_first_badge": True,
        "first_badge_text": "初見",
        "first_badge_bg": "#7dd3fc",
        "first_badge_text_color": "#0b192c",
        "first_border_color": "#93c5fd",
        "first_bg_tint": "#17243b",
        "first_mark_whole_session": True,
        # 裝飾貼紙
        "stickers": [],
    }
    base.update(get_default_preset_data("live_chat"))
    return base


def get_chat_style_list(main_app) -> list:
    cfg = main_app.get_active_profile()
    styles = cfg.get("live_chat_styles")
    if not isinstance(styles, list) or not styles:
        cfg["live_chat_styles"] = [_default_chat_style("預設聊天室")]
        cfg["live_chat_active_index"] = 0
        return cfg["live_chat_styles"]
    # 補齊可能缺少的新欄位
    defaults = _default_chat_style()
    for st in styles:
        if isinstance(st, dict):
            for k, v in defaults.items():
                st.setdefault(k, copy.deepcopy(v))
    return styles


def get_chat_cfg(main_app) -> dict:
    cfg = main_app.get_active_profile()
    styles = get_chat_style_list(main_app)
    idx = cfg.get("live_chat_active_index", 0)
    if not (0 <= idx < len(styles)):
        idx = 0
        cfg["live_chat_active_index"] = 0
    return styles[idx]


def _get_emote_pixmap(url: str, size: int) -> QPixmap:
    key = f"{url}_{size}"
    cached = _chat_emote_cache.get(key)
    if cached is not None:
        return cached
    local_p = get_local_emote_path(url)
    if local_p and os.path.exists(local_p):
        pix = QPixmap(local_p)
        if not pix.isNull():
            scaled = pix.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            _chat_emote_cache.set(key, scaled)
            return scaled
    return QPixmap()


def _tokenize_message(text: str) -> list:
    """將訊息拆成 [('text', char/str), ('emote', url, fallback_txt)] 串列"""
    tokens = []
    last = 0
    for m in _EMOJI_PATTERN.finditer(text or ""):
        if m.start() > last:
            tokens.append(("text", text[last : m.start()]))
        tokens.append(("emote", m.group(1), m.group(2)))
        last = m.end()
    if last < len(text or ""):
        tokens.append(("text", (text or "")[last:]))
    return tokens


def _layout_rich_lines(text: str, fm: QFontMetrics, max_width: int, emote_size: int) -> list:
    """將包含文字與貼圖的訊息自動換行，回傳每行的分段清單"""
    safe_w = max(80, int(max_width))
    lines = []
    curr_line = []
    curr_w = 0

    def _flush():
        nonlocal curr_line, curr_w
        lines.append(curr_line)
        curr_line = []
        curr_w = 0

    for tok in _tokenize_message(text):
        if tok[0] == "emote":
            e_url, e_txt = tok[1], tok[2]
            pix = _get_emote_pixmap(e_url, emote_size)
            if not pix.isNull():
                item_w = emote_size + 2
                if curr_w + item_w > safe_w and curr_line:
                    _flush()
                curr_line.append(("pix", pix, item_w))
                curr_w += item_w
            else:
                for ch in e_txt:
                    cw = fm.horizontalAdvance(ch)
                    if curr_w + cw > safe_w and curr_line:
                        _flush()
                    if curr_line and curr_line[-1][0] == "str":
                        curr_line[-1][1] += ch
                        curr_line[-1][2] += cw
                    else:
                        curr_line.append(["str", ch, cw])
                    curr_w += cw
        else:
            for ch in tok[1]:
                if ch == "\n":
                    _flush()
                    continue
                cw = fm.horizontalAdvance(ch)
                if curr_w + cw > safe_w and curr_line:
                    _flush()
                if curr_line and curr_line[-1][0] == "str":
                    curr_line[-1][1] += ch
                    curr_line[-1][2] += cw
                else:
                    curr_line.append(["str", ch, cw])
                curr_w += cw

    if curr_line or not lines:
        lines.append(curr_line)
    return lines


def _make_circular_avatar(raw_pix: QPixmap, size: int) -> QPixmap:
    src = raw_pix.scaled(size, size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    out = QPixmap(size, size)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    path = QPainterPath()
    path.addEllipse(0, 0, size, size)
    p.setClipPath(path)
    p.drawPixmap((size - src.width()) // 2, (size - src.height()) // 2, src)
    p.end()
    return out


def measure_chat_bubble_height(msg_item: dict, style: dict) -> int:
    """預先計算該則聊天卡片的實際繪製高度"""
    font_family = style.get("font_family", "微軟正黑體")
    msg_size = int(style.get("msg_size", 13))
    msg_font = QFont(font_family, msg_size)
    fm = QFontMetrics(msg_font)
    emote_sz = max(18, int(fm.height() * 1.15))
    line_h = max(fm.height() + 4, emote_sz + 2)
    msg_w = max(80, int(style.get("msg_w", 342)))

    lines = _layout_rich_lines(msg_item.get("message", ""), fm, msg_w, emote_sz)
    msg_y = int(style.get("msg_y", 33))
    pad_bottom = int(style.get("pad_bottom", 12))
    content_bottom = msg_y + len(lines) * line_h + pad_bottom

    av_bottom = 0
    if style.get("show_avatar", True):
        av_bottom = int(style.get("avatar_y", 12)) + int(style.get("avatar_size", 38)) + pad_bottom

    return max(int(style.get("min_height", 64)), content_bottom, av_bottom)


def render_chat_bubble(
    painter: QPainter,
    x: float,
    y: float,
    msg_item: dict,
    style: dict,
    opacity: float = 1.0,
    highlight_rect=None,
) -> int:
    """在指定座標繪製單則即時聊天卡片，並回傳卡片實際高度"""
    card_w = int(style.get("card_width", 420))
    radius = int(style.get("corner_radius", 14))
    font_family = style.get("font_family", "微軟正黑體")

    name_font = QFont(font_family, int(style.get("name_size", 12)), QFont.Bold)
    msg_font = QFont(font_family, int(style.get("msg_size", 13)))
    fm_name = QFontMetrics(name_font)
    fm_msg = QFontMetrics(msg_font)
    emote_sz = max(18, int(fm_msg.height() * 1.15))
    line_h = max(fm_msg.height() + 4, emote_sz + 2)
    msg_w = max(80, int(style.get("msg_w", 342)))

    lines = _layout_rich_lines(msg_item.get("message", ""), fm_msg, msg_w, emote_sz)
    msg_y = int(style.get("msg_y", 33))
    pad_bottom = int(style.get("pad_bottom", 12))
    av_bottom = (
        int(style.get("avatar_y", 12)) + int(style.get("avatar_size", 38)) + pad_bottom
        if style.get("show_avatar", True)
        else 0
    )
    card_h = max(int(style.get("min_height", 64)), msg_y + len(lines) * line_h + pad_bottom, av_bottom)

    is_first = bool(msg_item.get("is_first_time", False)) and bool(style.get("enable_first_badge", True))
    platform = msg_item.get("platform", "YouTube")

    painter.save()
    painter.translate(x, y)
    if opacity < 0.999:
        painter.setOpacity(max(0.0, min(1.0, opacity)))

    frame_style = (style.get("frame_style") or "classic").strip().lower()
    bw = int(style.get("border_width", 1))
    alpha = int(style.get("bg_alpha", 205)) if style.get("show_bg", True) else 0
    base_hex = style.get("first_bg_tint", "#132920") if is_first else style.get("bg_color", "#17191d")
    active_bd = style.get("first_border_color", "#4ade80") if is_first else style.get("border_color", "#2f354c")
    active_bw = max(2, bw) if is_first else bw
    accent_hex = style.get("first_border_color", active_bd) if is_first else style.get("accent_color", active_bd)

    if frame_style != "classic" and style.get("show_bg", True):
        outer_path = draw_jp_card_frame(
            painter,
            QRectF(0, 0, card_w, card_h),
            frame_style=frame_style,
            bg_color=base_hex,
            bg_alpha=alpha,
            border_color=active_bd,
            border_width=float(active_bw),
            corner_radius=float(radius),
            accent_color=accent_hex,
            title_tag="02. FIRST" if is_first else "01. CHAT",
            compact=True,
        )
        bg_path = style.get("bg_path", "")
        if bg_path and os.path.exists(bg_path):
            bg_pix = get_cached_bg(bg_path, card_w, card_h)
            if bg_pix and not bg_pix.isNull():
                painter.save()
                painter.setClipPath(outer_path)
                painter.setOpacity(painter.opacity() * (int(style.get("bg_opacity", 100)) / 100.0))
                painter.drawPixmap(0, 0, bg_pix)
                painter.restore()
    else:
        outer_path = QPainterPath()
        outer_path.addRoundedRect(0, 0, card_w, card_h, radius, radius)

        # 1. 背景底色（初見觀眾套用柔和強調底色）
        if alpha > 0:
            bg_col = QColor(base_hex)
            bg_col.setAlpha(alpha)
            painter.fillPath(outer_path, bg_col)

        # 2. 自訂背景圖片
        bg_path = style.get("bg_path", "")
        if bg_path and os.path.exists(bg_path):
            bg_pix = get_cached_bg(bg_path, card_w, card_h)
            if bg_pix and not bg_pix.isNull():
                painter.save()
                painter.setClipPath(outer_path)
                painter.setOpacity(painter.opacity() * (int(style.get("bg_opacity", 100)) / 100.0))
                painter.drawPixmap(0, 0, bg_pix)
                painter.restore()

        # 3. 卡片邊框（初見使用強調色邊框）
        if is_first:
            painter.setPen(QPen(QColor(active_bd), max(2, bw)))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(outer_path)
        elif bw > 0:
            painter.setPen(QPen(QColor(active_bd), bw))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(outer_path)

    # 4. 下層貼紙
    stickers = style.get("stickers", [])

    def _draw_stickers(front_layer: bool):
        for st in stickers:
            if bool(st.get("front", True)) != front_layer:
                continue
            if st.get("only_first", False) and not is_first:
                continue
            p = resolve_preset_path(st.get("path", ""))
            if not p or not os.path.exists(p):
                continue
            sz = int(st.get("size", 48))
            pix = get_cached_badge(p, sz, sz)
            if pix and not pix.isNull():
                painter.drawPixmap(int(st.get("x", card_w - 56)), int(st.get("y", 8)), pix)

    _draw_stickers(False)

    # 5. 頭像
    if style.get("show_avatar", True):
        ax = int(style.get("avatar_x", 14))
        ay = int(style.get("avatar_y", 12))
        asz = int(style.get("avatar_size", 38))
        av_url = msg_item.get("avatar", "")
        av_pix = None
        if av_url:
            ck = f"{av_url}_{asz}"
            av_pix = _chat_avatar_cache.get(ck)
            if av_pix is None and os.path.exists(av_url):
                raw = QPixmap(av_url)
                if not raw.isNull():
                    av_pix = _make_circular_avatar(raw, asz)
                    _chat_avatar_cache.set(ck, av_pix)

        if av_pix and not av_pix.isNull():
            painter.drawPixmap(ax, ay, av_pix)
        else:
            # 無頭像時畫出質感圓形首字頭像
            is_ed = frame_style.startswith("ed_")
            if is_ed:
                av_bg = QColor("#6e6c68") if is_first else QColor("#3e4147")
            else:
                av_bg = QColor("#65a887") if is_first else (QColor("#876cb5") if platform == "Twitch" else QColor("#6b85bf"))
            painter.setPen(Qt.NoPen)
            painter.setBrush(av_bg)
            painter.drawEllipse(ax, ay, asz, asz)
            clean_n = format_display_name(msg_item.get("name", "?"))
            initial = clean_n[0].upper() if clean_n else "?"
            ini_font = QFont(font_family, max(10, asz // 3), QFont.Normal if is_ed else QFont.Bold)
            painter.setFont(ini_font)
            painter.setPen(QColor("#f5f5f3"))
            painter.drawText(QRectF(ax, ay, asz, asz), Qt.AlignCenter, initial)

        # 初見頭像光環
        if is_first:
            painter.setPen(QPen(QColor(style.get("first_border_color", "#4ade80")), 1.2 if frame_style.startswith("ed_") else 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(ax, ay, asz, asz)

    # 6. 平台圓點 + 觀眾名稱 + 初見標籤 + 時間
    nx = int(style.get("name_x", 62))
    ny = int(style.get("name_y", 10))
    cur_x = nx
    name_h = fm_name.height()
    is_ed = frame_style.startswith("ed_")
    card_bg_c = QColor(base_hex)
    card_is_dark = (card_bg_c.red() * 0.299 + card_bg_c.green() * 0.587 + card_bg_c.blue() * 0.114) < 120

    if style.get("show_platform", True):
        if is_ed:
            dot_sz = 5
            dot_y = ny + (name_h - dot_sz) / 2.0
            dot_col = QColor(style.get("accent_color", "#9c717a"))
            if card_is_dark and (dot_col.red() * 0.299 + dot_col.green() * 0.587 + dot_col.blue() * 0.114) < 90:
                dot_col = QColor("#d4d2cd")
        else:
            dot_sz = max(8, min(12, name_h - 4))
            dot_y = ny + (name_h - dot_sz) / 2.0
            dot_col = QColor("#9a80c7") if platform == "Twitch" else QColor("#b85c68")
        painter.setPen(Qt.NoPen)
        painter.setBrush(dot_col)
        painter.drawEllipse(QRectF(cur_x, dot_y, dot_sz, dot_sz))
        cur_x += dot_sz + 6

    clean_name = format_display_name(msg_item.get("name", "觀眾"))
    if style.get("use_platform_name_color", True) and platform == "Twitch":
        name_col = QColor(style.get("twitch_name_color", "#c084fc"))
    else:
        name_col = QColor(style.get("name_color", "#7aa2f7"))
    if is_ed and is_first:
        bg_luma = card_bg_c.red() * 0.299 + card_bg_c.green() * 0.587 + card_bg_c.blue() * 0.114
        nm_luma = name_col.red() * 0.299 + name_col.green() * 0.587 + name_col.blue() * 0.114
        if abs(nm_luma - bg_luma) < 60:
            name_col = QColor("#d4d2cd") if card_is_dark else QColor("#52525b")

    enable_shadow = bool(style.get("enable_shadow", True))
    shadow_col = QColor(style.get("shadow_color", "#000000"))
    shadow_col.setAlpha(185)

    painter.setFont(name_font)
    max_name_w = max(60, card_w - cur_x - (110 if is_first else 20))
    elided_name = fm_name.elidedText(clean_name, Qt.ElideRight, int(max_name_w))
    name_w = fm_name.horizontalAdvance(elided_name)

    if enable_shadow:
        painter.setPen(shadow_col)
        painter.drawText(QRectF(cur_x + 1, ny + 1, name_w + 6, name_h + 2), Qt.AlignLeft | Qt.AlignVCenter, elided_name)
    painter.setPen(name_col)
    painter.drawText(QRectF(cur_x, ny, name_w + 6, name_h + 2), Qt.AlignLeft | Qt.AlignVCenter, elided_name)
    cur_x += name_w + 8

    # 初見專屬標籤（藝廊風與經典風皆完整尊重使用者設定的標籤底色、標籤文字色與圓角）
    if is_first:
        badge_text = (style.get("first_badge_text") or "FIRST").strip()
        badge_bg_col = QColor(style.get("first_badge_bg") or ("#f2f1ef" if (is_ed and card_is_dark) else "#22c55e"))
        badge_fg_col = QColor(style.get("first_badge_text_color") or ("#18181b" if (is_ed and card_is_dark) else "#071a0e"))
        if is_ed:
            badge_font = QFont(font_family, max(8, int(style.get("name_size", 12)) - 3), QFont.Bold)
            badge_font.setLetterSpacing(QFont.AbsoluteSpacing, 0.8)
            fm_b = QFontMetrics(badge_font)
            bw_px = fm_b.horizontalAdvance(badge_text) + 12
            bh_px = max(16, fm_b.height() + 3)
            by = ny + (name_h - bh_px) / 2.0
            b_rect = QRectF(cur_x, by, bw_px, bh_px)
            b_rad = min(bh_px / 2.0, max(0.0, float(radius) * 0.45))
            painter.setPen(QPen(QColor(badge_fg_col.red(), badge_fg_col.green(), badge_fg_col.blue(), 110), 0.8))
            painter.setBrush(badge_bg_col)
            if b_rad > 0.1:
                painter.drawRoundedRect(b_rect, b_rad, b_rad)
            else:
                painter.drawRect(b_rect)
            painter.setFont(badge_font)
            painter.setPen(badge_fg_col)
            painter.drawText(b_rect, Qt.AlignCenter, badge_text)
        else:
            badge_font = QFont(font_family, max(9, int(style.get("name_size", 12)) - 2), QFont.Bold)
            fm_b = QFontMetrics(badge_font)
            bw_px = fm_b.horizontalAdvance(badge_text) + 14
            bh_px = max(18, fm_b.height() + 4)
            by = ny + (name_h - bh_px) / 2.0
            b_rect = QRectF(cur_x, by, bw_px, bh_px)
            painter.setPen(Qt.NoPen)
            painter.setBrush(badge_bg_col)
            painter.drawRoundedRect(b_rect, bh_px / 2.0, bh_px / 2.0)
            painter.setFont(badge_font)
            painter.setPen(badge_fg_col)
            painter.drawText(b_rect, Qt.AlignCenter, badge_text)
        cur_x += bw_px + 8

    if style.get("show_time", False):
        ts = msg_item.get("time_short") or datetime.now().strftime("%H:%M")
        t_font = QFont(font_family, max(9, int(style.get("name_size", 12)) - 2))
        painter.setFont(t_font)
        painter.setPen(QColor(style.get("time_color", "#94a3b8")))
        painter.drawText(QRectF(cur_x, ny, 60, name_h + 2), Qt.AlignLeft | Qt.AlignVCenter, ts)

    # 7. 留言內文（自動換行 + 支援 YouTube 表情貼圖；藝廊初見反轉卡自動維持高對比字色）
    mx = int(style.get("msg_x", 62))
    msg_col = QColor(style.get("msg_color", "#f1f5f9"))
    if is_ed and is_first:
        bg_luma = card_bg_c.red() * 0.299 + card_bg_c.green() * 0.587 + card_bg_c.blue() * 0.114
        msg_luma = msg_col.red() * 0.299 + msg_col.green() * 0.587 + msg_col.blue() * 0.114
        if abs(msg_luma - bg_luma) < 60:
            msg_col = QColor("#f2f1ef") if card_is_dark else QColor("#18181b")
    painter.setFont(msg_font)

    for li, segs in enumerate(lines):
        ly = msg_y + li * line_h
        lx = mx
        for seg in segs:
            if seg[0] == "pix":
                pix = seg[1]
                py = ly + (line_h - pix.height()) / 2.0
                painter.drawPixmap(int(lx), int(py), pix)
                lx += seg[2]
            else:
                txt, tw = seg[1], seg[2]
                r = QRectF(lx, ly, tw + 6, line_h)
                if enable_shadow:
                    painter.setPen(shadow_col)
                    painter.drawText(r.translated(1, 1), Qt.AlignLeft | Qt.AlignVCenter, txt)
                painter.setPen(msg_col)
                painter.drawText(r, Qt.AlignLeft | Qt.AlignVCenter, txt)
                lx += tw

    # 8. 上層貼紙
    _draw_stickers(True)

    # 9. 編輯器拖曳高亮框
    if highlight_rect is not None:
        painter.setPen(QPen(QColor("#7aa2f7"), 2, Qt.DashLine))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(highlight_rect)

    painter.restore()
    return card_h


# ==========================================
# OBS 透明即時聊天室懸浮視窗
# ==========================================
class OBSLiveChatWindow(QWidget):
    avatar_loaded = pyqtSignal(str, bytes)

    def __init__(self, main_app):
        super().__init__()
        self.main_app = main_app
        self.setWindowTitle("[OBS 畫面] 即時聊天室")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAutoFillBackground(False)
        self.setMouseTracking(True)

        self.messages = []  # [{"platform", "name", "message", "avatar", "is_first_time", "time_short", "added_at"}]
        self._dragging = False
        self._resizing = False
        self._drag_offset = QPoint()
        self._resize_start_pos = QPoint()
        self._resize_start_size = None
        self._alive = True

        self.avatar_loaded.connect(self._on_avatar_bytes)

        cfg = get_chat_cfg(self.main_app)
        self.resize(int(cfg.get("win_width", 460)), int(cfg.get("win_height", 620)))

        # 60 FPS 動畫與淡出計時器
        self.anim_timer = QTimer(self)
        self.anim_timer.setInterval(16)
        self.anim_timer.timeout.connect(self._tick_animation)
        self.anim_timer.start()

    def _fetch_avatar_async(self, url: str) -> None:
        if not url or not url.startswith("http"):
            return
        cfg = get_chat_cfg(self.main_app)
        asz = int(cfg.get("avatar_size", 38))
        if _chat_avatar_cache.get(f"{url}_{asz}") is not None:
            return
        self_ref = weakref.ref(self)

        def _task():
            try:
                r = get_http_session().get(url, timeout=4)
                if r.status_code == 200 and r.content:
                    inst = self_ref()
                    if inst is not None and inst._alive:
                        try:
                            inst.avatar_loaded.emit(url, r.content)
                        except RuntimeError:
                            pass
            except Exception:
                pass

        threading.Thread(target=_task, daemon=True).start()

    @pyqtSlot(str, bytes)
    def _on_avatar_bytes(self, url: str, data: bytes) -> None:
        if not self._alive:
            return
        cfg = get_chat_cfg(self.main_app)
        asz = int(cfg.get("avatar_size", 38))
        img = QImage()
        if img.loadFromData(data):
            pix = _make_circular_avatar(QPixmap.fromImage(img), asz)
            _chat_avatar_cache.set(f"{url}_{asz}", pix)
            self.update()

    def add_message(self, data: dict) -> None:
        cfg = get_chat_cfg(self.main_app)
        ts_raw = data.get("timestamp", "")
        time_short = ts_raw[11:16] if len(ts_raw) >= 16 else datetime.now().strftime("%H:%M")

        item = {
            "platform": data.get("platform", "YouTube"),
            "name": data.get("name", "觀眾"),
            "message": data.get("message", ""),
            "avatar": data.get("avatar", ""),
            "is_first_time": bool(data.get("is_first_time", False)),
            "time_short": time_short,
            "added_at": time.monotonic(),
        }
        self.messages.append(item)
        max_keep = max(3, int(cfg.get("max_messages", 12)))
        if len(self.messages) > max_keep:
            self.messages = self.messages[-max_keep:]

        if item["avatar"]:
            self._fetch_avatar_async(item["avatar"])
        self.update()

    def clear_messages(self) -> None:
        self.messages.clear()
        self.update()

    def refresh_display(self) -> None:
        cfg = get_chat_cfg(self.main_app)
        max_keep = max(3, int(cfg.get("max_messages", 12)))
        if len(self.messages) > max_keep:
            self.messages = self.messages[-max_keep:]
        self.update()

    def _tick_animation(self) -> None:
        if not self.messages:
            return
        cfg = get_chat_cfg(self.main_app)
        now = time.monotonic()
        fade_sec = int(cfg.get("fade_seconds", 0))
        need_repaint = False

        if fade_sec > 0:
            before = len(self.messages)
            self.messages = [m for m in self.messages if (now - m["added_at"]) < (fade_sec + 0.6)]
            if len(self.messages) != before:
                need_repaint = True

        for m in self.messages:
            age = now - m["added_at"]
            if age < 0.35 or (fade_sec > 0 and age > fade_sec - 0.1):
                need_repaint = True
                break

        if need_repaint:
            self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.fillRect(self.rect(), Qt.transparent)
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        cfg = get_chat_cfg(self.main_app)
        card_w = int(cfg.get("card_width", 420))
        gap = int(cfg.get("msg_gap", 10))
        fade_sec = int(cfg.get("fade_seconds", 0))
        use_slide = bool(cfg.get("slide_animation", True))
        now = time.monotonic()

        # 若尚未有真實訊息，顯示低調待機提示（不影響 OBS 構圖）
        if not self.messages:
            hint_rect = QRectF(12, self.height() - 56, min(card_w, self.width() - 24), 44)
            painter.setPen(QPen(QColor(122, 162, 247, 130), 1, Qt.DashLine))
            painter.setBrush(QColor(22, 24, 34, 130))
            painter.drawRoundedRect(hint_rect, 10, 10)
            painter.setPen(QColor(200, 210, 235, 200))
            painter.setFont(QFont(cfg.get("font_family", "微軟正黑體"), 10))
            painter.drawText(hint_rect, Qt.AlignCenter, "即時聊天室就緒（拖曳移動 / 右下角調整大小 / 右鍵選單）")
            return

        # 從底部往上堆疊繪製最新訊息
        x_base = max(4, (self.width() - card_w) // 2)
        cur_bottom = self.height() - 10

        for m in reversed(self.messages):
            h = measure_chat_bubble_height(m, cfg)
            top_y = cur_bottom - h
            if top_y + h < -20:
                break

            age = max(0.0, now - m["added_at"])
            opacity = 1.0
            slide_dy = 0.0
            if use_slide and age < 0.28:
                t = age / 0.28
                eased = 1.0 - (1.0 - t) ** 3
                opacity = eased
                slide_dy = (1.0 - eased) * 22.0

            if fade_sec > 0 and age > fade_sec:
                fade_t = min(1.0, (age - fade_sec) / 0.5)
                opacity *= max(0.0, 1.0 - fade_t)

            if opacity > 0.01:
                render_chat_bubble(painter, x_base, top_y + slide_dy, m, cfg, opacity=opacity)

            cur_bottom = top_y - gap

    def _in_resize_corner(self, pos: QPoint) -> bool:
        return pos.x() >= self.width() - 22 and pos.y() >= self.height() - 22

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            if self._in_resize_corner(event.pos()):
                self._resizing = True
                self._resize_start_pos = event.globalPos()
                self._resize_start_size = self.size()
            else:
                self._dragging = True
                self._drag_offset = event.globalPos() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._resizing:
            diff = event.globalPos() - self._resize_start_pos
            new_w = max(280, self._resize_start_size.width() + diff.x())
            new_h = max(220, self._resize_start_size.height() + diff.y())
            self.resize(new_w, new_h)
            event.accept()
        elif self._dragging:
            self.move(event.globalPos() - self._drag_offset)
            event.accept()
        else:
            self.setCursor(Qt.SizeFDiagCursor if self._in_resize_corner(event.pos()) else Qt.OpenHandCursor)

    def mouseReleaseEvent(self, event) -> None:
        if self._resizing:
            cfg = get_chat_cfg(self.main_app)
            cfg["win_width"] = self.width()
            cfg["win_height"] = self.height()
            self.main_app.save_config()
        self._dragging = False
        self._resizing = False

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        act_test = menu.addAction("發送測試訊息")
        act_first = menu.addAction("發送初見測試")
        act_clear = menu.addAction("清空畫面訊息")
        menu.addSeparator()
        act_close = menu.addAction("關閉聊天室視窗")
        chosen = menu.exec_(event.globalPos())
        if chosen == act_test:
            self.add_message({"platform": "YouTube", "name": "小明", "message": "安安，今天直播辛苦了。", "is_first_time": False})
        elif chosen == act_first:
            self.add_message({"platform": "YouTube", "name": "小美", "message": "初次見面，剛訂閱進來看看。", "is_first_time": True})
        elif chosen == act_clear:
            self.clear_messages()
        elif chosen == act_close:
            self.close()

    def closeEvent(self, event) -> None:
        self._alive = False
        self.anim_timer.stop()
        if hasattr(self.main_app, "on_live_chat_window_closed"):
            self.main_app.on_live_chat_window_closed()
        event.accept()


# ==========================================
# 互動拖曳預覽畫布（同時預覽一般 + 初見卡片）
# ==========================================
class LiveChatPreviewWidget(QWidget):
    def __init__(self, dialog):
        super().__init__()
        self.dialog = dialog
        self.setMinimumHeight(230)
        self.dragging = None
        self.drag_offset = QPoint()
        self.highlight_rect = None
        self._card_rects = []  # [(x, y, w, h)]
        self.sample_msgs = [
            {
                "platform": "YouTube",
                "name": "小明",
                "message": "安安，今天的聊天室排版很清楚。",
                "avatar": "",
                "is_first_time": False,
                "time_short": "20:15",
            },
            {
                "platform": "Twitch",
                "name": "小美",
                "message": "初次見面，路過點進來看看。",
                "avatar": "",
                "is_first_time": True,
                "time_short": "20:16",
            },
        ]

    def _get_card_positions(self, cfg: dict):
        card_w = int(cfg.get("card_width", 420))
        gap = int(cfg.get("msg_gap", 10))
        h0 = measure_chat_bubble_height(self.sample_msgs[0], cfg)
        h1 = measure_chat_bubble_height(self.sample_msgs[1], cfg)
        total_h = h0 + gap + h1
        ox = max(16, (self.width() - card_w) // 2)
        oy = max(14, (self.height() - total_h) // 2)
        return [(ox, oy, card_w, h0), (ox, oy + h0 + gap, card_w, h1)]

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        # 棋盤格透明背景提示
        tile = 16
        c1, c2 = QColor("#181b28"), QColor("#131622")
        for yy in range(0, self.height(), tile):
            for xx in range(0, self.width(), tile):
                painter.fillRect(xx, yy, tile, tile, c1 if ((xx // tile + yy // tile) % 2 == 0) else c2)

        painter.setPen(QPen(QColor(BORDER_SUBTLE), 1))
        painter.drawRect(0, 0, self.width() - 1, self.height() - 1)

        cfg = self.dialog.get_cfg()
        self._card_rects = self._get_card_positions(cfg)

        for idx, (ox, oy, _w, _h) in enumerate(self._card_rects):
            render_chat_bubble(
                painter,
                ox,
                oy,
                self.sample_msgs[idx],
                cfg,
                opacity=1.0,
                highlight_rect=self.highlight_rect if idx == 1 else None,
            )

        painter.setPen(QColor("#94a3b8"))
        painter.setFont(QFont("微軟正黑體", 9))
        painter.drawText(10, self.height() - 8, "提示：直接拖曳頭像、名稱、內文或貼紙即可調整位置（下方為初見標記預覽）")

    def _hit_test(self, pos: QPoint):
        cfg = self.dialog.get_cfg()
        rects = self._get_card_positions(cfg)
        for card_idx in (1, 0):
            ox, oy, cw, ch = rects[card_idx]
            cx, cy = pos.x() - ox, pos.y() - oy
            if not (-40 <= cx <= cw + 40 and -40 <= cy <= ch + 40):
                continue

            # 1. 貼紙優先
            stickers = cfg.get("stickers", [])
            for i in reversed(range(len(stickers))):
                st = stickers[i]
                if st.get("locked", False):
                    continue
                if st.get("only_first", False) and card_idx == 0:
                    continue
                sz = int(st.get("size", 48))
                r = QRectF(st.get("x", 360), st.get("y", 8), sz, sz)
                if r.contains(cx, cy):
                    return ("sticker", i), card_idx, QPoint(int(cx - r.x()), int(cy - r.y())), r

            # 2. 頭像
            if cfg.get("show_avatar", True):
                asz = int(cfg.get("avatar_size", 38))
                r = QRectF(cfg.get("avatar_x", 14), cfg.get("avatar_y", 12), asz, asz)
                if r.contains(cx, cy):
                    return "avatar", card_idx, QPoint(int(cx - r.x()), int(cy - r.y())), r

            # 3. 名稱列
            nr = QRectF(cfg.get("name_x", 62), cfg.get("name_y", 10), 220, 24)
            if nr.contains(cx, cy):
                return "name", card_idx, QPoint(int(cx - nr.x()), int(cy - nr.y())), nr

            # 4. 內文區
            mr = QRectF(cfg.get("msg_x", 62), cfg.get("msg_y", 33), cfg.get("msg_w", 342), max(28, ch - cfg.get("msg_y", 33)))
            if mr.contains(cx, cy):
                return "msg", card_idx, QPoint(int(cx - mr.x()), int(cy - mr.y())), mr
        return None, 0, QPoint(), None

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.LeftButton:
            return
        target, card_idx, off, rect = self._hit_test(event.pos())
        if target is not None:
            self.dragging = (target, card_idx)
            self.drag_offset = off
            self.highlight_rect = rect
            if isinstance(target, tuple) and target[0] == "sticker":
                self.dialog.select_sticker_row(target[1])
            self.update()

    def mouseMoveEvent(self, event) -> None:
        if not self.dragging or not (event.buttons() & Qt.LeftButton):
            return
        target, card_idx = self.dragging
        cfg = self.dialog.get_cfg()
        ox, oy, _cw, _ch = self._get_card_positions(cfg)[card_idx]
        nx = int(event.pos().x() - ox - self.drag_offset.x())
        ny = int(event.pos().y() - oy - self.drag_offset.y())

        if isinstance(target, tuple) and target[0] == "sticker":
            idx = target[1]
            stickers = cfg.get("stickers", [])
            if 0 <= idx < len(stickers):
                stickers[idx]["x"] = nx
                stickers[idx]["y"] = ny
                sz = int(stickers[idx].get("size", 48))
                self.highlight_rect = QRectF(nx, ny, sz, sz)
                self.dialog.sync_sticker_sliders(nx, ny)
        elif target == "avatar":
            cfg["avatar_x"] = max(0, nx)
            cfg["avatar_y"] = max(0, ny)
            asz = int(cfg.get("avatar_size", 38))
            self.highlight_rect = QRectF(cfg["avatar_x"], cfg["avatar_y"], asz, asz)
            self.dialog.sync_layout_sliders()
        elif target == "name":
            cfg["name_x"] = max(0, nx)
            cfg["name_y"] = max(0, ny)
            self.highlight_rect = QRectF(cfg["name_x"], cfg["name_y"], 220, 24)
            self.dialog.sync_layout_sliders()
        elif target == "msg":
            cfg["msg_x"] = max(0, nx)
            cfg["msg_y"] = max(0, ny)
            self.highlight_rect = QRectF(cfg["msg_x"], cfg["msg_y"], cfg.get("msg_w", 342), 36)
            self.dialog.sync_layout_sliders()

        self.update()
        self.dialog.refresh_obs_live()

    def mouseReleaseEvent(self, event) -> None:
        if self.dragging is not None:
            self.dragging = None
            self.highlight_rect = None
            self.dialog.main_app.save_config()
            self.update()


# ==========================================
# 即時聊天室卡片式編輯工作室
# ==========================================
class LiveChatSettingsDialog(QWidget):
    def __init__(self, main_app):
        super().__init__()
        self.main_app = main_app
        self.setWindowTitle("[設定] 即時聊天室樣式與初見標記工作室")
        self.resize(1020, 740)
        self.setStyleSheet(MAIN_STYLESHEET)

        self._loading = False
        self._init_ui()
        self.refresh_style_list()

    def get_cfg(self) -> dict:
        return get_chat_cfg(self.main_app)

    def _init_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(14)

        # === 左欄：樣式清單 + 快捷測試 ===
        left_frame = QFrame()
        left_frame.setFixedWidth(220)
        left_frame.setStyleSheet(
            f"QFrame {{ background-color: {BG_MANTLE}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; }}"
            "QLabel { border: none; background: transparent; }"
        )
        left_v = QVBoxLayout(left_frame)
        left_v.setContentsMargins(12, 12, 12, 12)
        left_v.setSpacing(8)

        hdr_styles = QHBoxLayout()
        hdr_styles.setSpacing(6)
        ico_styles = QLabel()
        ico_styles.setPixmap(get_duotone_pixmap("palette", 16, "blue"))
        lbl_styles = QLabel("聊天室樣式清單")
        lbl_styles.setStyleSheet(f"color: {ACCENT_BLUE}; font-weight: bold; font-size: 14px;")
        hdr_styles.addWidget(ico_styles)
        hdr_styles.addWidget(lbl_styles)
        hdr_styles.addStretch()
        left_v.addLayout(hdr_styles)

        self.style_list = QListWidget()
        self.style_list.setItemDelegate(NoFocusItemDelegate(self.style_list))
        self.style_list.setFocusPolicy(Qt.NoFocus)
        self.style_list.currentRowChanged.connect(self.on_select_style)
        left_v.addWidget(self.style_list, 1)

        s_btn_row1 = QHBoxLayout()
        btn_add = QPushButton(" 新增")
        btn_add.setIcon(get_duotone_icon("plus", 13, "green"))
        btn_add.clicked.connect(self.add_style)
        btn_dup = QPushButton(" 複製")
        btn_dup.setIcon(get_duotone_icon("copy", 13, "blue"))
        btn_dup.clicked.connect(self.duplicate_style)
        s_btn_row1.addWidget(btn_add)
        s_btn_row1.addWidget(btn_dup)
        left_v.addLayout(s_btn_row1)

        s_btn_row2 = QHBoxLayout()
        btn_ren = QPushButton(" 改名")
        btn_ren.setIcon(get_duotone_icon("edit", 13, "amber"))
        btn_ren.clicked.connect(self.rename_style)
        btn_del = QPushButton(" 刪除")
        btn_del.setIcon(get_duotone_icon("trash", 13, "rose"))
        btn_del.setStyleSheet(DANGER_BTN_STYLE)
        btn_del.clicked.connect(self.delete_style)
        s_btn_row2.addWidget(btn_ren)
        s_btn_row2.addWidget(btn_del)
        left_v.addLayout(s_btn_row2)

        sep = QFrame()
        sep.setFrameShape(QFrame.HLine)
        sep.setStyleSheet(f"border-top: 1px solid {BORDER_SUBTLE};")
        left_v.addWidget(sep)

        hdr_test = QHBoxLayout()
        hdr_test.setSpacing(6)
        ico_test = QLabel()
        ico_test.setPixmap(get_duotone_pixmap("sparkle", 14, "cyan"))
        lbl_test = QLabel("即時送出測試訊息")
        lbl_test.setStyleSheet(f"color: {TEXT_SUB}; font-weight: bold; font-size: 12px;")
        hdr_test.addWidget(ico_test)
        hdr_test.addWidget(lbl_test)
        hdr_test.addStretch()
        left_v.addLayout(hdr_test)

        btn_test_norm = QPushButton(" 測試一般發言")
        btn_test_norm.setIcon(get_duotone_icon("chat", 13, "slate"))
        btn_test_norm.clicked.connect(lambda: self._send_test_msg(False, "YouTube"))
        btn_test_first = QPushButton(" 測試初見發言")
        btn_test_first.setIcon(get_duotone_icon("sparkle", 13, "green"))
        btn_test_first.setStyleSheet(SUCCESS_BTN_STYLE)
        btn_test_first.clicked.connect(lambda: self._send_test_msg(True, "YouTube"))
        btn_test_tw = QPushButton(" 測試 Twitch 初見")
        btn_test_tw.setIcon(get_duotone_icon("sparkle", 13, "purple"))
        btn_test_tw.clicked.connect(lambda: self._send_test_msg(True, "Twitch"))

        left_v.addWidget(btn_test_norm)
        left_v.addWidget(btn_test_first)
        left_v.addWidget(btn_test_tw)

        btn_toggle_win = QPushButton(" 開啟 / 關閉懸浮窗")
        btn_toggle_win.setIcon(get_duotone_icon("play", 14, "blue"))
        btn_toggle_win.setStyleSheet(PRIMARY_BTN_STYLE)
        btn_toggle_win.setFixedHeight(38)
        btn_toggle_win.clicked.connect(self.main_app.toggle_live_chat_obs)
        left_v.addWidget(btn_toggle_win)

        root.addWidget(left_frame)

        # === 右欄：上預覽畫布 + 下四分頁編輯器 ===
        right_v = QVBoxLayout()
        right_v.setSpacing(12)

        self.preview = LiveChatPreviewWidget(self)
        self.preview.setFixedHeight(230)
        right_v.addWidget(self.preview)

        self.preset_bar = StylePresetBar(
            self.main_app,
            "live_chat",
            self._capture_style_preset,
            self._apply_style_preset,
        )
        right_v.addWidget(self.preset_bar)

        self.tabs = QTabWidget()
        self.tabs.setIconSize(QSize(14, 14))
        self.tabs.setStyleSheet(SUB_TAB_STYLE)
        self.tabs.addTab(self._build_tab_typography(), get_duotone_icon("palette", 14, "blue"), " 字體與顏色")
        self.tabs.addTab(self._build_tab_layout(), get_duotone_icon("layers", 14, "cyan"), " 卡片與排版")
        self.tabs.addTab(self._build_tab_first_time(), get_duotone_icon("sparkle", 14, "green"), " 初見標記")
        self.tabs.addTab(self._build_tab_stickers(), get_duotone_icon("sparkle", 14, "purple"), " 貼紙管理")
        right_v.addWidget(self.tabs, 1)

        root.addLayout(right_v, 1)

    def _wrap_scroll(self, inner: QWidget) -> QScrollArea:
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        inner.setObjectName("ytsc_scroll_host")
        inner.setStyleSheet("#ytsc_scroll_host { background: transparent; }")
        sc.setWidget(inner)
        return sc

    def _make_color_btn(self, label: str, key: str, default_hex: str) -> QPushButton:
        btn = QPushButton(label)
        btn.setFixedHeight(32)
        btn.clicked.connect(lambda: self._pick_color(key, default_hex, btn))
        return btn

    def _style_color_btn(self, btn: QPushButton, hex_col: str) -> None:
        c = QColor(hex_col)
        fg = "#0b111e" if c.lightness() > 140 else "#ffffff"
        btn.setStyleSheet(
            f"background-color: {c.name()}; color: {fg}; border: 1px solid #475569; border-radius: 0px; font-weight: bold;"
        )

    def _pick_color(self, key: str, default_hex: str, btn: QPushButton) -> None:
        cfg = self.get_cfg()
        c = QColorDialog.getColor(QColor(cfg.get(key, default_hex)), self, "選擇顏色")
        if c.isValid():
            cfg[key] = c.name()
            self._style_color_btn(btn, c.name())
            self._save_and_refresh()

    # --- Tab 1: 字體與顏色 ---
    def _build_tab_typography(self) -> QScrollArea:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(14, 14, 14, 14)
        v.setSpacing(12)

        row_font = QHBoxLayout()
        row_font.addWidget(QLabel("字體:"))
        self.font_combo = QComboBox()
        self.font_combo.addItems(QFontDatabase().families())
        self.font_combo.currentTextChanged.connect(self._on_ui_changed)
        row_font.addWidget(self.font_combo, 1)
        v.addLayout(row_font)

        row_sizes = QHBoxLayout()
        row_sizes.addWidget(QLabel("名稱字體大小:"))
        self.spin_name_size = QSpinBox()
        self.spin_name_size.setRange(8, 36)
        self.spin_name_size.valueChanged.connect(self._on_ui_changed)
        row_sizes.addWidget(self.spin_name_size)

        row_sizes.addSpacing(12)
        row_sizes.addWidget(QLabel("留言字體大小:"))
        self.spin_msg_size = QSpinBox()
        self.spin_msg_size.setRange(8, 40)
        self.spin_msg_size.valueChanged.connect(self._on_ui_changed)
        row_sizes.addWidget(self.spin_msg_size)
        row_sizes.addStretch()
        v.addLayout(row_sizes)

        row_cols = QHBoxLayout()
        self.btn_col_name = self._make_color_btn("名稱顏色 (YT)", "name_color", "#7aa2f7")
        self.btn_col_tw_name = self._make_color_btn("Twitch 名稱色", "twitch_name_color", "#c084fc")
        self.btn_col_msg = self._make_color_btn("留言文字色", "msg_color", "#f1f5f9")
        self.btn_col_shadow = self._make_color_btn("陰影顏色", "shadow_color", "#000000")
        for b in (self.btn_col_name, self.btn_col_tw_name, self.btn_col_msg, self.btn_col_shadow):
            row_cols.addWidget(b, 1)
        v.addLayout(row_cols)

        row_opts = QHBoxLayout()
        self.chk_plat_name_col = QCheckBox("Twitch 使用獨立名稱色")
        self.chk_plat_name_col.stateChanged.connect(self._on_ui_changed)
        self.chk_shadow = QCheckBox("文字立體陰影")
        self.chk_shadow.stateChanged.connect(self._on_ui_changed)
        self.chk_show_platform = QCheckBox("顯示平台色點")
        self.chk_show_platform.stateChanged.connect(self._on_ui_changed)
        self.chk_show_time = QCheckBox("顯示時間 (HH:MM)")
        self.chk_show_time.stateChanged.connect(self._on_ui_changed)
        for ck in (self.chk_plat_name_col, self.chk_shadow, self.chk_show_platform, self.chk_show_time):
            row_opts.addWidget(ck)
        row_opts.addStretch()
        v.addLayout(row_opts)

        # 動態與保留
        beh_row = QHBoxLayout()
        beh_row.addWidget(QLabel("最多顯示則數:"))
        self.spin_max_msgs = QSpinBox()
        self.spin_max_msgs.setRange(3, 40)
        self.spin_max_msgs.valueChanged.connect(self._on_ui_changed)
        beh_row.addWidget(self.spin_max_msgs)

        beh_row.addSpacing(12)
        beh_row.addWidget(QLabel("自動淡出秒數 (0=常駐):"))
        self.spin_fade_sec = QSpinBox()
        self.spin_fade_sec.setRange(0, 300)
        self.spin_fade_sec.valueChanged.connect(self._on_ui_changed)
        beh_row.addWidget(self.spin_fade_sec)

        beh_row.addSpacing(12)
        self.chk_slide_anim = QCheckBox("新訊息滑入動畫")
        self.chk_slide_anim.stateChanged.connect(self._on_ui_changed)
        beh_row.addWidget(self.chk_slide_anim)
        beh_row.addStretch()
        v.addLayout(beh_row)

        v.addStretch()
        return self._wrap_scroll(w)

    # --- Tab 2: 卡片與排版 ---
    def _build_tab_layout(self) -> QScrollArea:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(14, 14, 14, 14)
        v.setSpacing(10)

        bg_row = QHBoxLayout()
        self.chk_show_bg = QCheckBox("顯示卡片底色")
        self.chk_show_bg.stateChanged.connect(self._on_ui_changed)
        self.btn_col_bg = self._make_color_btn("卡片底色", "bg_color", "#17191d")
        self.btn_col_border = self._make_color_btn("卡片邊框色", "border_color", "#2f354c")
        self.spin_border_w = QSpinBox()
        self.spin_border_w.setRange(0, 6)
        self.spin_border_w.setPrefix("框線: ")
        self.spin_border_w.valueChanged.connect(self._on_ui_changed)
        bg_row.addWidget(self.chk_show_bg)
        bg_row.addWidget(self.btn_col_bg)
        bg_row.addWidget(self.btn_col_border)
        bg_row.addWidget(self.spin_border_w)
        v.addLayout(bg_row)

        img_row = QHBoxLayout()
        self.bg_path_input = QLineEdit()
        self.bg_path_input.setPlaceholderText("可選：自訂卡片背景圖片 (.png / .jpg)...")
        self.bg_path_input.setReadOnly(True)
        btn_pick_bg = QPushButton(" 選背景圖")
        btn_pick_bg.setIcon(get_duotone_icon("upload", 14, "blue"))
        btn_pick_bg.setIconSize(QSize(14, 14))
        btn_pick_bg.clicked.connect(self._pick_bg_image)
        btn_clear_bg = QPushButton("清除")
        btn_clear_bg.clicked.connect(self._clear_bg_image)
        img_row.addWidget(self.bg_path_input, 1)
        img_row.addWidget(btn_pick_bg)
        img_row.addWidget(btn_clear_bg)
        v.addLayout(img_row)

        self.sl_bg_alpha = LabeledSliderWidget("底色不透明度 (0=全透明 / 255=實心)", 0, 255, 205)
        self.sl_card_w = LabeledSliderWidget("卡片寬度 (px)", 240, 760, 420)
        self.sl_min_h = LabeledSliderWidget("卡片最小高度 (px)", 44, 180, 64)
        self.sl_radius = LabeledSliderWidget("圓角弧度 (px)", 0, 36, 14)
        self.sl_gap = LabeledSliderWidget("訊息卡片間距 (px)", 2, 40, 10)

        row_g1 = QHBoxLayout()
        row_g1.addWidget(self.sl_card_w)
        row_g1.addWidget(self.sl_min_h)
        row_g2 = QHBoxLayout()
        row_g2.addWidget(self.sl_radius)
        row_g2.addWidget(self.sl_gap)
        v.addWidget(self.sl_bg_alpha)
        v.addLayout(row_g1)
        v.addLayout(row_g2)

        # 元素座標
        self.chk_show_avatar = QCheckBox("顯示觀眾頭像")
        self.chk_show_avatar.stateChanged.connect(self._on_ui_changed)
        v.addWidget(self.chk_show_avatar)

        self.sl_av_x = LabeledSliderWidget("頭像 X", 0, 500, 14)
        self.sl_av_y = LabeledSliderWidget("頭像 Y", 0, 140, 12)
        self.sl_av_sz = LabeledSliderWidget("頭像大小", 20, 96, 38)
        r_av = QHBoxLayout()
        r_av.addWidget(self.sl_av_x)
        r_av.addWidget(self.sl_av_y)
        r_av.addWidget(self.sl_av_sz)
        v.addLayout(r_av)

        self.sl_name_x = LabeledSliderWidget("名稱 X", 0, 500, 62)
        self.sl_name_y = LabeledSliderWidget("名稱 Y", 0, 140, 10)
        r_nm = QHBoxLayout()
        r_nm.addWidget(self.sl_name_x)
        r_nm.addWidget(self.sl_name_y)
        v.addLayout(r_nm)

        self.sl_msg_x = LabeledSliderWidget("留言 X", 0, 500, 62)
        self.sl_msg_y = LabeledSliderWidget("留言 Y", 0, 140, 33)
        self.sl_msg_w = LabeledSliderWidget("留言換行寬度", 120, 700, 342)
        r_ms = QHBoxLayout()
        r_ms.addWidget(self.sl_msg_x)
        r_ms.addWidget(self.sl_msg_y)
        r_ms.addWidget(self.sl_msg_w)
        v.addLayout(r_ms)

        for sl in (
            self.sl_bg_alpha,
            self.sl_card_w,
            self.sl_min_h,
            self.sl_radius,
            self.sl_gap,
            self.sl_av_x,
            self.sl_av_y,
            self.sl_av_sz,
            self.sl_name_x,
            self.sl_name_y,
            self.sl_msg_x,
            self.sl_msg_y,
            self.sl_msg_w,
        ):
            sl.valueChanged.connect(self._on_ui_changed)

        v.addStretch()
        return self._wrap_scroll(w)

    # --- Tab 3: 初見觀眾專屬標記 ---
    def _build_tab_first_time(self) -> QScrollArea:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(16, 16, 16, 16)
        v.setSpacing(12)

        hint = QLabel(
            "系統會自動比對「觀眾管理」資料庫：凡是歷史上第一次來台留言的觀眾，就會自動觸發下方的初見標記與專屬高亮效果！"
        )
        hint.setWordWrap(True)
        hint.setStyleSheet(
            f"background-color: {BG_CRUST}; border: 1px solid #22543d; border-radius: 0px; padding: 10px; color: {ACCENT_GREEN};"
        )
        v.addWidget(hint)

        self.chk_enable_first = QCheckBox("啟用初見觀眾專屬標記與卡片高亮")
        self.chk_enable_first.stateChanged.connect(self._on_ui_changed)
        v.addWidget(self.chk_enable_first)

        self.chk_first_whole_session = QCheckBox("該觀眾首次來台「整場直播」的留言都保持初見標記（取消勾選則僅標記第 1 句）")
        self.chk_first_whole_session.stateChanged.connect(self._on_ui_changed)
        v.addWidget(self.chk_first_whole_session)

        r_txt = QHBoxLayout()
        r_txt.addWidget(QLabel("初見標籤文字:"))
        self.first_badge_input = QLineEdit()
        self.first_badge_input.setPlaceholderText("例如：初見、NEW、初次來訪")
        self.first_badge_input.textChanged.connect(self._on_ui_changed)
        r_txt.addWidget(self.first_badge_input, 1)
        v.addLayout(r_txt)

        r_c = QHBoxLayout()
        self.btn_first_badge_bg = self._make_color_btn("標籤膠囊底色", "first_badge_bg", "#22c55e")
        self.btn_first_badge_fg = self._make_color_btn("標籤文字色", "first_badge_text_color", "#071a0e")
        self.btn_first_border = self._make_color_btn("初見卡片外框色", "first_border_color", "#4ade80")
        self.btn_first_tint = self._make_color_btn("初見卡片底色", "first_bg_tint", "#132920")
        for b in (self.btn_first_badge_bg, self.btn_first_badge_fg, self.btn_first_border, self.btn_first_tint):
            r_c.addWidget(b, 1)
        v.addLayout(r_c)

        v.addStretch()
        return self._wrap_scroll(w)

    # --- Tab 4: 貼紙管理 ---
    def _build_tab_stickers(self) -> QScrollArea:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(14, 14, 14, 14)
        v.setSpacing(10)

        top_h = QHBoxLayout()
        self.sticker_list = QListWidget()
        self.sticker_list.setItemDelegate(NoFocusItemDelegate(self.sticker_list))
        self.sticker_list.setFocusPolicy(Qt.NoFocus)
        self.sticker_list.setMaximumHeight(110)
        self.sticker_list.currentRowChanged.connect(self._on_select_sticker)
        top_h.addWidget(self.sticker_list, 1)

        btn_col = QVBoxLayout()
        btn_add_st = QPushButton(" 新增貼紙")
        btn_add_st.setIcon(get_duotone_icon("plus", 13, "green"))
        btn_add_st.clicked.connect(self._add_stickers)
        btn_del_st = QPushButton(" 刪除所選")
        btn_del_st.setIcon(get_duotone_icon("trash", 13, "rose"))
        btn_del_st.setStyleSheet(DANGER_BTN_STYLE)
        btn_del_st.clicked.connect(self._del_sticker)
        btn_col.addWidget(btn_add_st)
        btn_col.addWidget(btn_del_st)
        btn_col.addStretch()
        top_h.addLayout(btn_col)
        v.addLayout(top_h)

        self.sl_st_x = LabeledSliderWidget("貼紙 X", -60, 700, 360)
        self.sl_st_y = LabeledSliderWidget("貼紙 Y", -60, 200, 8)
        self.sl_st_sz = LabeledSliderWidget("貼紙大小 (px)", 16, 180, 48)
        st_r = QHBoxLayout()
        st_r.addWidget(self.sl_st_x)
        st_r.addWidget(self.sl_st_y)
        st_r.addWidget(self.sl_st_sz)
        v.addLayout(st_r)

        chk_r = QHBoxLayout()
        self.chk_st_front = QCheckBox("顯示於文字上層")
        self.chk_st_only_first = QCheckBox("僅初見觀眾顯示")
        self.chk_st_locked = QCheckBox("鎖定位置")
        chk_r.addWidget(self.chk_st_front)
        chk_r.addWidget(self.chk_st_only_first)
        chk_r.addWidget(self.chk_st_locked)
        chk_r.addStretch()
        v.addLayout(chk_r)

        for ctrl in (self.sl_st_x, self.sl_st_y, self.sl_st_sz):
            ctrl.valueChanged.connect(self._on_sticker_edited)
        for ck in (self.chk_st_front, self.chk_st_only_first, self.chk_st_locked):
            ck.stateChanged.connect(self._on_sticker_edited)

        v.addStretch()
        return self._wrap_scroll(w)

    # ==========================================
    # 樣式列表操作與資料載入
    # ==========================================
    def refresh_style_list(self) -> None:
        styles = get_chat_style_list(self.main_app)
        active = self.main_app.get_active_profile().get("live_chat_active_index", 0)
        self.style_list.blockSignals(True)
        self.style_list.clear()
        for i, st in enumerate(styles):
            self.style_list.addItem(f"{st.get('name', f'樣式 {i+1}')}")
        active = max(0, min(active, len(styles) - 1))
        self.style_list.setCurrentRow(active)
        self.style_list.blockSignals(False)
        self.load_cfg_to_ui()

    def on_select_style(self, row: int) -> None:
        if row < 0:
            return
        self.main_app.get_active_profile()["live_chat_active_index"] = row
        self.load_cfg_to_ui()
        self.main_app.save_config()
        self.refresh_obs_live()

    def add_style(self) -> None:
        styles = get_chat_style_list(self.main_app)
        name, ok = QInputDialog.getText(self, "新增聊天室樣式", "請輸入樣式名稱：", text=f"聊天室樣式 {len(styles)+1}")
        if ok and name.strip():
            styles.append(_default_chat_style(name.strip()))
            self.main_app.get_active_profile()["live_chat_active_index"] = len(styles) - 1
            self.refresh_style_list()
            self.main_app.save_config()

    def duplicate_style(self) -> None:
        styles = get_chat_style_list(self.main_app)
        dup = copy.deepcopy(self.get_cfg())
        dup["name"] = f"{dup.get('name', '樣式')} (複製)"
        styles.append(dup)
        self.main_app.get_active_profile()["live_chat_active_index"] = len(styles) - 1
        self.refresh_style_list()
        self.main_app.save_config()

    def rename_style(self) -> None:
        cfg = self.get_cfg()
        name, ok = QInputDialog.getText(self, "重新命名", "新樣式名稱：", text=cfg.get("name", ""))
        if ok and name.strip():
            cfg["name"] = name.strip()
            self.refresh_style_list()
            self.main_app.save_config()

    def delete_style(self) -> None:
        styles = get_chat_style_list(self.main_app)
        if len(styles) <= 1:
            self.main_app.show_toast("⚠️ 至少需要保留一組聊天室樣式！")
            return
        idx = self.main_app.get_active_profile().get("live_chat_active_index", 0)
        if 0 <= idx < len(styles):
            styles.pop(idx)
            self.main_app.get_active_profile()["live_chat_active_index"] = max(0, idx - 1)
            self.refresh_style_list()
            self.main_app.save_config()
            self.refresh_obs_live()

    _STYLE_PRESET_KEYS = (
        "frame_style", "accent_color",
        "card_width", "min_height", "corner_radius", "msg_gap", "pad_bottom",
        "show_bg", "bg_color", "bg_alpha", "bg_path", "bg_opacity",
        "border_color", "border_width", "show_avatar", "avatar_x", "avatar_y",
        "avatar_size", "show_platform", "show_time", "name_x", "name_y",
        "msg_x", "msg_y", "msg_w", "font_family", "name_size", "name_color",
        "twitch_name_color", "use_platform_name_color", "msg_size", "msg_color",
        "time_color", "enable_shadow", "shadow_color", "slide_animation",
        "enable_first_badge", "first_badge_text", "first_badge_bg",
        "first_badge_text_color", "first_border_color", "first_bg_tint", "stickers",
    )

    def _capture_style_preset(self) -> dict:
        cfg = self.get_cfg()
        return {k: copy.deepcopy(cfg.get(k)) for k in self._STYLE_PRESET_KEYS if k in cfg}

    def _apply_style_preset(self, data: dict) -> None:
        cfg = self.get_cfg()
        for k in self._STYLE_PRESET_KEYS:
            if k in data:
                cfg[k] = copy.deepcopy(data[k])
        self.load_cfg_to_ui()
        self.main_app.save_config()
        if getattr(self.main_app, "live_chat_window", None):
            self.main_app.live_chat_window.update()

    def load_cfg_to_ui(self) -> None:
        self._loading = True
        cfg = self.get_cfg()

        from preset_styles import resolve_bundled_default_font
        _lc_font = cfg.get("font_family") or resolve_bundled_default_font()
        _lc_idx = self.font_combo.findText(_lc_font)
        if _lc_idx < 0 and _lc_font in ("源樣明體月 SB", "GenYoMin2 TW SB", "GenYoMin2 TW"):
            _lc_idx = self.font_combo.findText(resolve_bundled_default_font())
        if _lc_idx >= 0:
            self.font_combo.setCurrentIndex(_lc_idx)
        else:
            self.font_combo.setCurrentText(_lc_font)
        self.spin_name_size.setValue(int(cfg.get("name_size", 12)))
        self.spin_msg_size.setValue(int(cfg.get("msg_size", 13)))
        self._style_color_btn(self.btn_col_name, cfg.get("name_color", "#7aa2f7"))
        self._style_color_btn(self.btn_col_tw_name, cfg.get("twitch_name_color", "#c084fc"))
        self._style_color_btn(self.btn_col_msg, cfg.get("msg_color", "#f1f5f9"))
        self._style_color_btn(self.btn_col_shadow, cfg.get("shadow_color", "#000000"))

        self.chk_plat_name_col.setChecked(bool(cfg.get("use_platform_name_color", True)))
        self.chk_shadow.setChecked(bool(cfg.get("enable_shadow", True)))
        self.chk_show_platform.setChecked(bool(cfg.get("show_platform", True)))
        self.chk_show_time.setChecked(bool(cfg.get("show_time", False)))
        self.spin_max_msgs.setValue(int(cfg.get("max_messages", 12)))
        self.spin_fade_sec.setValue(int(cfg.get("fade_seconds", 0)))
        self.chk_slide_anim.setChecked(bool(cfg.get("slide_animation", True)))

        self.chk_show_bg.setChecked(bool(cfg.get("show_bg", True)))
        self._style_color_btn(self.btn_col_bg, cfg.get("bg_color", "#17191d"))
        self._style_color_btn(self.btn_col_border, cfg.get("border_color", "#2f354c"))
        self.spin_border_w.setValue(int(cfg.get("border_width", 1)))
        self.bg_path_input.setText(cfg.get("bg_path", ""))

        self.sl_bg_alpha.setValue(int(cfg.get("bg_alpha", 205)))
        self.sl_card_w.setValue(int(cfg.get("card_width", 420)))
        self.sl_min_h.setValue(int(cfg.get("min_height", 64)))
        self.sl_radius.setValue(int(cfg.get("corner_radius", 14)))
        self.sl_gap.setValue(int(cfg.get("msg_gap", 10)))

        self.chk_show_avatar.setChecked(bool(cfg.get("show_avatar", True)))
        self.sync_layout_sliders()

        # 初見
        self.chk_enable_first.setChecked(bool(cfg.get("enable_first_badge", True)))
        self.chk_first_whole_session.setChecked(bool(cfg.get("first_mark_whole_session", True)))
        self.first_badge_input.setText(cfg.get("first_badge_text", "初見"))
        self._style_color_btn(self.btn_first_badge_bg, cfg.get("first_badge_bg", "#22c55e"))
        self._style_color_btn(self.btn_first_badge_fg, cfg.get("first_badge_text_color", "#071a0e"))
        self._style_color_btn(self.btn_first_border, cfg.get("first_border_color", "#4ade80"))
        self._style_color_btn(self.btn_first_tint, cfg.get("first_bg_tint", "#132920"))

        self._loading = False
        self._refresh_sticker_list()
        self.preview.update()

    def sync_layout_sliders(self) -> None:
        cfg = self.get_cfg()
        self.sl_av_x.setValue(int(cfg.get("avatar_x", 14)))
        self.sl_av_y.setValue(int(cfg.get("avatar_y", 12)))
        self.sl_av_sz.setValue(int(cfg.get("avatar_size", 38)))
        self.sl_name_x.setValue(int(cfg.get("name_x", 62)))
        self.sl_name_y.setValue(int(cfg.get("name_y", 10)))
        self.sl_msg_x.setValue(int(cfg.get("msg_x", 62)))
        self.sl_msg_y.setValue(int(cfg.get("msg_y", 33)))
        self.sl_msg_w.setValue(int(cfg.get("msg_w", 342)))

    def _on_ui_changed(self, *_args) -> None:
        if self._loading:
            return
        cfg = self.get_cfg()
        cfg["font_family"] = self.font_combo.currentText()
        cfg["name_size"] = self.spin_name_size.value()
        cfg["msg_size"] = self.spin_msg_size.value()
        cfg["use_platform_name_color"] = self.chk_plat_name_col.isChecked()
        cfg["enable_shadow"] = self.chk_shadow.isChecked()
        cfg["show_platform"] = self.chk_show_platform.isChecked()
        cfg["show_time"] = self.chk_show_time.isChecked()
        cfg["max_messages"] = self.spin_max_msgs.value()
        cfg["fade_seconds"] = self.spin_fade_sec.value()
        cfg["slide_animation"] = self.chk_slide_anim.isChecked()

        cfg["show_bg"] = self.chk_show_bg.isChecked()
        cfg["border_width"] = self.spin_border_w.value()
        cfg["bg_alpha"] = self.sl_bg_alpha.value()
        cfg["card_width"] = self.sl_card_w.value()
        cfg["min_height"] = self.sl_min_h.value()
        cfg["corner_radius"] = self.sl_radius.value()
        cfg["msg_gap"] = self.sl_gap.value()
        cfg["show_avatar"] = self.chk_show_avatar.isChecked()
        cfg["avatar_x"] = self.sl_av_x.value()
        cfg["avatar_y"] = self.sl_av_y.value()
        cfg["avatar_size"] = self.sl_av_sz.value()
        cfg["name_x"] = self.sl_name_x.value()
        cfg["name_y"] = self.sl_name_y.value()
        cfg["msg_x"] = self.sl_msg_x.value()
        cfg["msg_y"] = self.sl_msg_y.value()
        cfg["msg_w"] = self.sl_msg_w.value()

        cfg["enable_first_badge"] = self.chk_enable_first.isChecked()
        cfg["first_mark_whole_session"] = self.chk_first_whole_session.isChecked()
        cfg["first_badge_text"] = self.first_badge_input.text()

        self._save_and_refresh()

    def _pick_bg_image(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "選擇聊天室卡片背景圖", "", "Images (*.png *.jpg *.jpeg *.webp)")
        if p:
            p_std = p.replace("\\", "/")
            self.get_cfg()["bg_path"] = p_std
            self.bg_path_input.setText(p_std)
            self._save_and_refresh()

    def _clear_bg_image(self) -> None:
        self.get_cfg()["bg_path"] = ""
        self.bg_path_input.clear()
        self._save_and_refresh()

    # --- 貼紙操作 ---
    def _refresh_sticker_list(self) -> None:
        stickers = self.get_cfg().get("stickers", [])
        self.sticker_list.blockSignals(True)
        curr = self.sticker_list.currentRow()
        self.sticker_list.clear()
        for i, st in enumerate(stickers, 1):
            nm = os.path.basename(st.get("path", "貼紙"))
            tags = ""
            if st.get("only_first"):
                tags += " [初見]"
            if st.get("locked"):
                tags += " [鎖定]"
            self.sticker_list.addItem(f"#{i} {nm}{tags}")
        self.sticker_list.blockSignals(False)

        if stickers:
            target = min(curr if curr >= 0 else 0, len(stickers) - 1)
            self.sticker_list.setCurrentRow(target)
            self._on_select_sticker(target)
        else:
            for c in (self.sl_st_x, self.sl_st_y, self.sl_st_sz, self.chk_st_front, self.chk_st_only_first, self.chk_st_locked):
                c.setEnabled(False)

    def select_sticker_row(self, row: int) -> None:
        if 0 <= row < self.sticker_list.count():
            self.sticker_list.setCurrentRow(row)

    def sync_sticker_sliders(self, x: int, y: int) -> None:
        self.sl_st_x.setValue(x)
        self.sl_st_y.setValue(y)

    def _on_select_sticker(self, row: int) -> None:
        stickers = self.get_cfg().get("stickers", [])
        if not (0 <= row < len(stickers)):
            return
        st = stickers[row]
        locked = bool(st.get("locked", False))
        self.sl_st_x.setEnabled(not locked)
        self.sl_st_y.setEnabled(not locked)
        self.sl_st_sz.setEnabled(not locked)
        self.chk_st_front.setEnabled(True)
        self.chk_st_only_first.setEnabled(True)
        self.chk_st_locked.setEnabled(True)

        self.sl_st_x.setValue(int(st.get("x", 360)))
        self.sl_st_y.setValue(int(st.get("y", 8)))
        self.sl_st_sz.setValue(int(st.get("size", 48)))

        for ck, val in (
            (self.chk_st_front, bool(st.get("front", True))),
            (self.chk_st_only_first, bool(st.get("only_first", False))),
            (self.chk_st_locked, locked),
        ):
            ck.blockSignals(True)
            ck.setChecked(val)
            ck.blockSignals(False)

    def _on_sticker_edited(self, *_args) -> None:
        row = self.sticker_list.currentRow()
        stickers = self.get_cfg().get("stickers", [])
        if not (0 <= row < len(stickers)):
            return
        locked = self.chk_st_locked.isChecked()
        self.sl_st_x.setEnabled(not locked)
        self.sl_st_y.setEnabled(not locked)
        self.sl_st_sz.setEnabled(not locked)
        if not locked:
            stickers[row]["x"] = self.sl_st_x.value()
            stickers[row]["y"] = self.sl_st_y.value()
            stickers[row]["size"] = self.sl_st_sz.value()
        stickers[row]["front"] = self.chk_st_front.isChecked()
        stickers[row]["only_first"] = self.chk_st_only_first.isChecked()
        stickers[row]["locked"] = locked

        nm = os.path.basename(stickers[row].get("path", "貼紙"))
        tags = (" [初見]" if stickers[row]["only_first"] else "") + (" [鎖定]" if locked else "")
        self.sticker_list.item(row).setText(f"#{row+1} {nm}{tags}")
        self._save_and_refresh()

    def _add_stickers(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "選擇聊天室裝飾貼紙", "", "Images (*.png *.webp *.jpg)")
        if not files:
            return
        stickers = self.get_cfg().setdefault("stickers", [])
        cw = int(self.get_cfg().get("card_width", 420))
        for f in files:
            stickers.append(
                {
                    "path": f.replace("\\", "/"),
                    "x": max(10, cw - 58),
                    "y": 8,
                    "size": 48,
                    "front": True,
                    "only_first": False,
                    "locked": False,
                }
            )
        self._refresh_sticker_list()
        self._save_and_refresh()

    def _del_sticker(self) -> None:
        row = self.sticker_list.currentRow()
        stickers = self.get_cfg().get("stickers", [])
        if 0 <= row < len(stickers):
            stickers.pop(row)
            self._refresh_sticker_list()
            self._save_and_refresh()

    def _send_test_msg(self, is_first: bool, platform: str) -> None:
        if not (self.main_app.live_chat_window and self.main_app.live_chat_window.isVisible()):
            self.main_app.toggle_live_chat_obs()
        if self.main_app.live_chat_window:
            if is_first:
                name = "小美" if platform == "YouTube" else "小芸"
                msg = "初次見面，剛進來看直播。"
            else:
                name = "阿明"
                msg = "安安，今天也來報到了。"
            self.main_app.live_chat_window.add_message(
                {
                    "platform": platform,
                    "name": name,
                    "message": msg,
                    "avatar": "",
                    "is_first_time": is_first,
                    "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                }
            )

    def _save_and_refresh(self) -> None:
        self.main_app.save_config()
        self.preview.update()
        self.refresh_obs_live()

    def refresh_obs_live(self) -> None:
        if self.main_app.live_chat_window and self.main_app.live_chat_window.isVisible():
            self.main_app.live_chat_window.refresh_display()


def _render_monitor_rich_html(text: str) -> str:
    """將 [[EMOJI:url|txt]] 轉為本地 <img> 供實況主監看窗顯示"""
    out = []
    last = 0
    for m in _EMOJI_PATTERN.finditer(text or ""):
        out.append(html.escape((text or "")[last : m.start()]))
        e_url, e_txt = m.group(1), m.group(2)
        lp = get_local_emote_path(e_url)
        if lp and os.path.exists(lp):
            out.append(f"<img src='{lp}' width='20' height='20' style='vertical-align:middle;'>")
        else:
            out.append(html.escape(e_txt))
        last = m.end()
    out.append(html.escape((text or "")[last:]))
    return "".join(out)


def get_monitor_chat_style(main_app) -> dict:
    """取得實況主監看聊天室目前的藝廊風格設定（不存在則回傳 01 · 畫廊純白預設）。"""
    base = get_default_preset_data("monitor_chat")
    if not base:
        base = {
            "frame_style": "ed_gallery",
            "win_bg": "#f2f1ef",
            "feed_bg": "#ebeae7",
            "card_bg": "#faf9f7",
            "border_color": "#c2bfba",
            "accent_color": "#1f1f23",
            "text_color": "#18181b",
            "muted_color": "#7a7772",
            "is_dark": False,
            "don_accent": "#b58d52",
            "first_accent": "#4d7c63",
            "return_accent": "#9c6372",
            "member_accent": "#4e6380",
        }
    if main_app is not None and hasattr(main_app, "get_active_profile"):
        prof = main_app.get_active_profile()
        if isinstance(prof, dict):
            saved = prof.get("monitor_chat_style")
            if isinstance(saved, dict):
                merged = copy.deepcopy(base)
                merged.update(saved)
                return merged
            prof["monitor_chat_style"] = copy.deepcopy(base)
    return base


class _MonitorChatCard(QFrame):
    """實況主監看聊天室單則訊息卡片（藝廊畫冊極簡 0px 直角風格，支援淺色畫冊紙張與深色玄墨）"""

    def __init__(self, item: dict, monitor_win, parent=None):
        super().__init__(parent)
        self.item = item
        self.monitor_win = monitor_win
        self.viewer_key = item.get("viewer_key", "")

        st = monitor_win.get_style() if (monitor_win and hasattr(monitor_win, "get_style")) else get_monitor_chat_style(None)
        is_dark = bool(st.get("is_dark", False))
        fstyle = (st.get("frame_style") or "ed_gallery").strip().lower()
        card_bg = st.get("card_bg", "#faf9f7")
        border_col = st.get("border_color", "#c2bfba")
        accent_col = st.get("accent_color", "#1f1f23")
        text_col = st.get("text_color", "#18181b")
        muted_col = st.get("muted_color", "#7a7772")
        don_acc = st.get("don_accent", "#b58d52")
        first_acc = st.get("first_accent", "#4d7c63")
        ret_acc = st.get("return_accent", "#9c6372")
        mem_acc = st.get("member_accent", "#4e6380")

        is_first = bool(item.get("is_first_time", False))
        is_don = bool(item.get("is_donation", False))
        is_mem = bool(item.get("is_member", False))
        days_away = int(item.get("days_away") or 0)
        return_threshold = monitor_win.get_return_threshold_days() if monitor_win else 30
        is_returning = (not is_first) and (days_away >= return_threshold)
        tags_list = list(item.get("tags_list") or [])

        if is_don:
            left_spine = don_acc
            flash_border = don_acc
        elif is_first:
            left_spine = first_acc
            flash_border = first_acc
        elif is_returning:
            left_spine = ret_acc
            flash_border = ret_acc
        elif is_mem:
            left_spine = mem_acc
            flash_border = mem_acc
        else:
            left_spine = accent_col if fstyle == "ed_split" else border_col
            flash_border = accent_col

        self._card_bg = card_bg
        self._card_border = border_col
        self._card_left_spine = left_spine
        self._card_flash_border = flash_border

        self.setObjectName("MonCard")
        self.setStyleSheet(
            f"QFrame#MonCard {{ background-color: {card_bg}; border: 1px solid {border_col}; "
            f"border-left: 3px solid {left_spine}; border-radius: 0px; }}"
            "QLabel { border: none; background: transparent; }"
        )

        v = QVBoxLayout(self)
        v.setContentsMargins(13, 9, 13, 10)
        v.setSpacing(5)

        # Row 1: 平台 + 暱稱 + 備註 + 極簡線框徽章 + 時間 + 快速編輯
        r1 = QHBoxLayout()
        r1.setSpacing(6)

        plat = item.get("platform", "YouTube")
        ico = QLabel()
        ico.setPixmap(get_platform_icon(plat, 15).pixmap(15, 15))
        ico.setFixedSize(15, 15)
        r1.addWidget(ico)

        clean_name = format_display_name(item.get("name", "Viewer"))
        remark = (item.get("remark") or "").strip()
        if is_dark:
            name_col = "#cbbde0" if plat == "Twitch" else text_col
        else:
            name_col = "#56456e" if plat == "Twitch" else text_col
        rem_html = (
            f" <span style='color:{muted_col}; font-weight:normal; font-size:11px;'>· {html.escape(remark)}</span>"
            if remark
            else ""
        )
        self.lbl_name = QLabel(
            f"<span style='color:{name_col}; font-weight:600; font-size:13px;'>{html.escape(clean_name)}</span>{rem_html}"
        )
        self.lbl_name.setTextFormat(Qt.RichText)
        r1.addWidget(self.lbl_name)

        def _make_outline_tag(label_txt: str, stroke_col: str, filled: bool = False) -> QLabel:
            lbl = QLabel(label_txt)
            if filled:
                inv_fg = "#16171a" if is_dark else "#faf9f7"
                lbl.setStyleSheet(
                    f"color: {inv_fg}; background-color: {stroke_col}; border: 1px solid {stroke_col}; "
                    "border-radius: 0px; padding: 1px 6px; font-size: 10px; font-weight: 600;"
                )
            else:
                lbl.setStyleSheet(
                    f"color: {stroke_col}; background-color: transparent; border: 1px solid {stroke_col}; "
                    "border-radius: 0px; padding: 1px 6px; font-size: 10px; font-weight: 500;"
                )
            return lbl

        if is_first:
            r1.addWidget(_make_outline_tag("初見", first_acc))

        if is_returning:
            r1.addWidget(_make_outline_tag(f"回歸 · {days_away}天", ret_acc))

        if is_mem:
            tier = (item.get("member_tier") or "會員").strip()
            months = int(item.get("member_months") or 0)
            mem_txt = f"{tier}" + (f" · {months}m" if months > 0 else "")
            r1.addWidget(_make_outline_tag(mem_txt, mem_acc))

        # 觀眾標籤（最多 3 個；淺色紙張用細線低飽和墨字確保高對比）
        custom_tag_cols = getattr(monitor_win.main_app, "viewer_tag_colors", None) if monitor_win else None
        for tag in tags_list[:3]:
            if is_dark:
                t_bg, t_bd, t_fg = get_tag_style_colors(tag, custom_tag_cols)
                p_tag = QLabel(tag)
                p_tag.setStyleSheet(
                    f"color: {t_fg}; background-color: {t_bg}; border: 1px solid {t_bd}; "
                    "border-radius: 0px; padding: 1px 6px; font-size: 10px; font-weight: 500;"
                )
                r1.addWidget(p_tag)
            else:
                p_tag = QLabel(tag)
                p_tag.setStyleSheet(
                    f"color: {muted_col}; background-color: transparent; border: 1px solid {border_col}; "
                    "border-radius: 0px; padding: 1px 6px; font-size: 10px; font-weight: 500;"
                )
                r1.addWidget(p_tag)

        if is_don and item.get("amount_str"):
            r1.addWidget(_make_outline_tag(str(item["amount_str"]), don_acc, filled=True))

        r1.addStretch()

        ts_str = (item.get("timestamp") or "")[11:19]
        if ts_str:
            lbl_ts = QLabel(ts_str)
            lbl_ts.setStyleSheet(f"color: {muted_col}; font-size: 10px; letter-spacing: 0.4px;")
            r1.addWidget(lbl_ts)

        if self.viewer_key:
            btn_rem = QPushButton()
            btn_rem.setIcon(get_duotone_icon("edit", 13, "slate"))
            btn_rem.setIconSize(QSize(13, 13))
            btn_rem.setFixedSize(22, 22)
            btn_rem.setToolTip("快速編輯觀眾備註")
            btn_rem.setCursor(Qt.PointingHandCursor)
            hov_bg = "#2b2f36" if is_dark else "#e9e7e3"
            btn_rem.setStyleSheet(
                "QPushButton { background: transparent; border: none; border-radius: 0px; }"
                f"QPushButton:hover {{ background-color: {hov_bg}; border: 1px solid {border_col}; }}"
            )
            btn_rem.clicked.connect(lambda: self.monitor_win.quick_edit_remark(self.viewer_key, clean_name))
            r1.addWidget(btn_rem)

        v.addLayout(r1)

        # Row 2: 觀眾管理檔案摘要列（初見日期 / 30天看台率 / 歷史斗內 / 總發言）
        meta_parts = []
        fs = (item.get("first_seen") or "")[:10]
        if fs:
            meta_parts.append(f"初見 {fs}")
        rec_tot = int(item.get("recent_total") or 0)
        if rec_tot > 0:
            att_pct = int(item.get("attendance_pct") or 0)
            rec_att = int(item.get("recent_attended") or 0)
            meta_parts.append(f"看台 {att_pct}% ({rec_att}/{rec_tot})")
        tot_twd = int(item.get("total_twd") or 0)
        if tot_twd > 0:
            meta_parts.append(f"累計 NT$ {tot_twd:,}")
        msg_cnt = int(item.get("msg_count") or 0)
        if msg_cnt > 0:
            meta_parts.append(f"發言 {msg_cnt} 則")

        if meta_parts:
            meta_lbl = QLabel("  ·  ".join(meta_parts))
            meta_lbl.setStyleSheet(f"color: {muted_col}; font-size: 11px; letter-spacing: 0.2px;")
            v.addWidget(meta_lbl)

        # Row 3: 訊息內容
        msg_html = _render_monitor_rich_html(item.get("message", ""))
        lbl_msg = QLabel(msg_html if msg_html else "(無留言內容)")
        lbl_msg.setTextFormat(Qt.RichText)
        lbl_msg.setWordWrap(True)
        lbl_msg.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lbl_msg.setStyleSheet(f"color: {text_col}; font-size: 14px; line-height: 1.45;")
        v.addWidget(lbl_msg)


class StreamerMonitorChatWindow(QWidget):
    """實況主專用即時監看聊天室（藝廊畫冊極簡 6 套風格預設 ＋ 自訂風格存檔 ＋ 觀眾管理整合）"""

    def __init__(self, main_app):
        super().__init__()
        self.main_app = main_app
        self.messages: list = []
        self.max_keep = 150
        self._pinned = False
        self._style_cfg = get_monitor_chat_style(main_app)

        self.setObjectName("MonitorChatRoot")
        self.setWindowTitle("[設定] 實況主監看聊天室（觀眾資訊整合）")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.resize(560, 760)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        # 頂部藝廊導播控制列
        self.top_card = QFrame()
        self.top_card.setObjectName("MonitorTopCard")
        top_v = QVBoxLayout(self.top_card)
        top_v.setContentsMargins(13, 11, 13, 11)
        top_v.setSpacing(9)

        head_h = QHBoxLayout()
        head_h.setSpacing(8)
        self.lbl_title = QLabel("實況主監看聊天室")
        self.lbl_sub = QLabel("AUDIENCE · SYNC")
        head_h.addWidget(self.lbl_title)
        head_h.addWidget(self.lbl_sub)
        head_h.addStretch()

        self.btn_pin = QPushButton("置頂")
        self.btn_pin.setCheckable(True)
        self.btn_pin.setFixedHeight(28)
        self.btn_pin.setCursor(Qt.PointingHandCursor)
        self.btn_pin.toggled.connect(self._on_pin_toggled)
        head_h.addWidget(self.btn_pin)

        self.btn_test = QPushButton("測試")
        self.btn_test.setFixedHeight(28)
        self.btn_test.setCursor(Qt.PointingHandCursor)
        self.btn_test.clicked.connect(self._inject_test_msg)
        head_h.addWidget(self.btn_test)

        self.btn_clear = QPushButton()
        self.btn_clear.setIcon(get_duotone_icon("trash", 14, "rose"))
        self.btn_clear.setIconSize(QSize(14, 14))
        self.btn_clear.setFixedSize(28, 28)
        self.btn_clear.setToolTip("清空目前畫面")
        self.btn_clear.setCursor(Qt.PointingHandCursor)
        self.btn_clear.clicked.connect(self.clear_messages)
        head_h.addWidget(self.btn_clear)
        top_v.addLayout(head_h)

        # 風格預設集工具列（內建 6 套藝廊畫冊風格 + 自訂存檔）
        self.preset_bar = StylePresetBar(
            self.main_app,
            "monitor_chat",
            self._capture_style_preset,
            self._apply_style_preset,
        )
        top_v.addWidget(self.preset_bar)

        # 第三列：篩選器 + 回歸門檻 + 搜尋 + 透明度滑桿
        ctrl_h = QHBoxLayout()
        ctrl_h.setSpacing(6)
        self.combo_filter = QComboBox()
        self.combo_filter.addItems(["全部留言", "僅看初見", "僅看回歸老粉", "僅看會員", "僅看斗內", "僅看有備註"])
        self.combo_filter.setFixedHeight(30)
        self.combo_filter.setFixedWidth(118)
        self.combo_filter.currentIndexChanged.connect(self._rebuild_feed)

        self.combo_return_days = QComboBox()
        for d_val in (7, 14, 30, 60, 90):
            self.combo_return_days.addItem(f"回歸≥{d_val}天", d_val)
        saved_days = int(getattr(self.main_app, "return_alert_days", 30) or 30)
        r_idx = self.combo_return_days.findData(saved_days)
        self.combo_return_days.setCurrentIndex(r_idx if r_idx >= 0 else 2)
        self.combo_return_days.setFixedHeight(30)
        self.combo_return_days.setFixedWidth(96)
        self.combo_return_days.setToolTip("超過幾天未出現即視為「久違回歸老粉」")
        self.combo_return_days.currentIndexChanged.connect(self._on_return_days_changed)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("篩選暱稱、標籤或內容...")
        self.search_input.setFixedHeight(30)
        self.search_input.textChanged.connect(self._rebuild_feed)

        self.lbl_op = QLabel("透明")
        self.slider_opacity = QSlider(Qt.Horizontal)
        self.slider_opacity.setRange(45, 100)
        self.slider_opacity.setValue(100)
        self.slider_opacity.setFixedWidth(58)
        self.slider_opacity.valueChanged.connect(lambda val: self.setWindowOpacity(val / 100.0))

        ctrl_h.addWidget(self.combo_filter)
        ctrl_h.addWidget(self.combo_return_days)
        ctrl_h.addWidget(self.search_input, 1)
        ctrl_h.addWidget(self.lbl_op)
        ctrl_h.addWidget(self.slider_opacity)
        top_v.addLayout(ctrl_h)
        root.addWidget(self.top_card)

        # 訊息串流區
        self.scroll = QScrollArea()
        self.scroll.setObjectName("MonitorFeedScroll")
        self.scroll.setWidgetResizable(True)
        self.feed_container = QWidget()
        self.feed_container.setObjectName("ytsc_scroll_host")
        self.feed_container.setStyleSheet("#ytsc_scroll_host { background: transparent; }")
        self.feed_layout = QVBoxLayout(self.feed_container)
        self.feed_layout.setContentsMargins(10, 10, 10, 10)
        self.feed_layout.setSpacing(8)
        self.feed_layout.addStretch()
        self.scroll.setWidget(self.feed_container)
        root.addWidget(self.scroll, 1)

        self.lbl_empty = QLabel("等待聊天室訊息進來中...\n收到觀眾留言時會自動帶入備註、會員等級、初見日期與近 30 天看台率")
        self.lbl_empty.setAlignment(Qt.AlignCenter)
        self.lbl_empty.setWordWrap(True)
        self.feed_layout.insertWidget(0, self.lbl_empty)

        self._sync_preset_combo_to_style()
        self._apply_monitor_theme()

    def get_style(self) -> dict:
        return self._style_cfg

    def _capture_style_preset(self) -> dict:
        return copy.deepcopy(self._style_cfg)

    def _apply_style_preset(self, data: dict) -> None:
        if not isinstance(data, dict):
            return
        self._style_cfg.update(copy.deepcopy(data))
        if self.main_app is not None and hasattr(self.main_app, "get_active_profile"):
            prof = self.main_app.get_active_profile()
            if isinstance(prof, dict):
                prof["monitor_chat_style"] = copy.deepcopy(self._style_cfg)
            if hasattr(self.main_app, "save_config"):
                self.main_app.save_config()
        self._apply_monitor_theme()
        self._rebuild_feed()

    def reload_profile_style(self) -> None:
        """切換設定檔槽位時同步更新監看聊天室風格與預設選單。"""
        self._style_cfg = get_monitor_chat_style(self.main_app)
        self.preset_bar.refresh_presets()
        self._sync_preset_combo_to_style()
        self._apply_monitor_theme()
        self._rebuild_feed()

    def _sync_preset_combo_to_style(self) -> None:
        cur_fs = self._style_cfg.get("frame_style")
        cur_bg = (self._style_cfg.get("win_bg") or "").lower()
        for i, entry in enumerate(getattr(self.preset_bar, "_entries", [])):
            ed = entry.get("data") or {}
            if ed.get("frame_style") == cur_fs and (ed.get("win_bg") or "").lower() == cur_bg:
                self.preset_bar.combo.blockSignals(True)
                self.preset_bar.combo.setCurrentIndex(i)
                self.preset_bar.combo.blockSignals(False)
                self.preset_bar._update_del_btn()
                break

    def _apply_monitor_theme(self) -> None:
        st = self._style_cfg
        is_dark = bool(st.get("is_dark", False))
        win_bg = st.get("win_bg", "#f2f1ef")
        feed_bg = st.get("feed_bg", "#ebeae7")
        card_bg = st.get("card_bg", "#faf9f7")
        bd = st.get("border_color", "#c2bfba")
        acc = st.get("accent_color", "#1f1f23")
        txt = st.get("text_color", "#18181b")
        muted = st.get("muted_color", "#7a7772")
        hover_bg = "#2b2f36" if is_dark else "#e6e4e0"
        inv_fg = "#15171a" if is_dark else "#f5f4f2"
        sb_handle = "#464c56" if is_dark else "#bdb9b2"
        sb_hover = "#636b78" if is_dark else "#98938b"
        fstyle = (st.get("frame_style") or "ed_gallery").strip().lower()
        top_border_top = f"border-top: 2px solid {acc};" if fstyle in ("ed_slate", "ed_rose") else ""

        self.setStyleSheet(
            f"""
            QWidget#MonitorChatRoot {{
                background-color: {win_bg};
                color: {txt};
                font-family: "Microsoft JhengHei UI", "Segoe UI", sans-serif;
            }}
            QFrame#MonitorTopCard {{
                background-color: {card_bg};
                border: 1px solid {bd};
                {top_border_top}
                border-radius: 0px;
            }}
            QFrame#MonitorTopCard QLabel {{
                border: none;
                background: transparent;
            }}
            QScrollArea#MonitorFeedScroll {{
                background-color: {feed_bg};
                border: 1px solid {bd};
                border-radius: 0px;
            }}
            QComboBox, QLineEdit {{
                background-color: {win_bg};
                color: {txt};
                border: 1px solid {bd};
                border-radius: 0px;
                padding: 3px 8px;
                font-size: 12px;
            }}
            QComboBox:hover, QLineEdit:hover, QLineEdit:focus {{
                border-color: {acc};
            }}
            QComboBox::drop-down {{
                border: none;
                width: 20px;
            }}
            QComboBox QAbstractItemView {{
                background-color: {card_bg};
                color: {txt};
                border: 1px solid {bd};
                selection-background-color: {hover_bg};
                selection-color: {txt};
                outline: 0;
            }}
            QPushButton {{
                background-color: {win_bg};
                color: {txt};
                border: 1px solid {bd};
                border-radius: 0px;
                font-size: 12px;
                font-weight: 500;
                padding: 2px 10px;
            }}
            QPushButton:hover {{
                background-color: {hover_bg};
                border-color: {acc};
            }}
            QSlider::groove:horizontal {{
                background: {bd};
                height: 2px;
                border-radius: 0px;
            }}
            QSlider::handle:horizontal {{
                background: {acc};
                border: none;
                width: 7px;
                height: 13px;
                margin: -6px 0;
                border-radius: 0px;
            }}
            QScrollBar:vertical {{
                background: transparent;
                width: 6px;
                margin: 2px 0;
            }}
            QScrollBar::handle:vertical {{
                background: {sb_handle};
                min-height: 28px;
                border-radius: 0px;
            }}
            QScrollBar::handle:vertical:hover {{
                background: {sb_hover};
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
                height: 0px;
                background: transparent;
            }}
            """
        )

        self.lbl_title.setStyleSheet(f"font-size: 14px; font-weight: 600; letter-spacing: 0.6px; color: {txt};")
        self.lbl_sub.setStyleSheet(
            f"font-size: 10px; font-weight: 500; letter-spacing: 1.1px; color: {muted}; "
            f"background-color: {win_bg}; border: 1px solid {bd}; border-radius: 0px; padding: 2px 7px;"
        )
        self.lbl_op.setStyleSheet(f"color: {muted}; font-size: 11px;")
        self.lbl_empty.setStyleSheet(f"color: {muted}; font-size: 12px; padding: 32px;")

        if self._pinned:
            self.btn_pin.setStyleSheet(
                f"QPushButton {{ background-color: {acc}; color: {inv_fg}; border: 1px solid {acc}; "
                "border-radius: 0px; font-size: 12px; font-weight: 500; padding: 2px 10px; }"
            )
        else:
            self.btn_pin.setStyleSheet("")

        self.preset_bar.apply_surface_theme(
            is_dark=is_dark,
            bar_bg=win_bg,
            ctrl_bg=card_bg,
            border_color=bd,
            text_color=txt,
            accent_color=acc,
            muted_color=muted,
        )

    def _on_pin_toggled(self, checked: bool) -> None:
        self._pinned = checked
        was_vis = self.isVisible()
        self.setWindowFlag(Qt.WindowStaysOnTopHint, checked)
        if was_vis:
            self.show()
        self._apply_monitor_theme()

    def get_return_threshold_days(self) -> int:
        val = self.combo_return_days.currentData() if hasattr(self, "combo_return_days") else 30
        return int(val or 30)

    def _on_return_days_changed(self) -> None:
        days = self.get_return_threshold_days()
        self.main_app.return_alert_days = days
        if hasattr(self.main_app, "save_config"):
            self.main_app.save_config()
        self._rebuild_feed()

    def _matches_filter(self, item: dict) -> bool:
        mode = self.combo_filter.currentIndex()
        th = self.get_return_threshold_days()
        is_ret = (not item.get("is_first_time")) and int(item.get("days_away") or 0) >= th
        if mode == 1 and not item.get("is_first_time"):
            return False
        if mode == 2 and not is_ret:
            return False
        if mode == 3 and not item.get("is_member"):
            return False
        if mode == 4 and not item.get("is_donation"):
            return False
        if mode == 5 and not (item.get("remark") or "").strip():
            return False
        kw = self.search_input.text().strip().lower()
        if kw:
            hay = " ".join(
                [
                    str(item.get("name", "")),
                    str(item.get("remark", "")),
                    str(item.get("message", "")),
                    str(item.get("member_tier", "")),
                    " ".join(item.get("tags_list") or []),
                ]
            ).lower()
            if kw not in hay:
                return False
        return True

    def _is_near_bottom(self) -> bool:
        sb = self.scroll.verticalScrollBar()
        return sb.maximum() - sb.value() <= 60

    def _scroll_to_bottom(self) -> None:
        sb = self.scroll.verticalScrollBar()
        sb.setValue(sb.maximum())

    def add_message(self, data: dict) -> None:
        platform = data.get("platform", "YouTube")
        viewer_id = str(data.get("viewer_id") or "").strip()
        vkey = f"{platform}_{viewer_id}" if viewer_id else ""

        item = {
            "platform": platform,
            "viewer_id": viewer_id,
            "viewer_key": vkey,
            "name": data.get("name", "Viewer"),
            "message": data.get("message", ""),
            "timestamp": data.get("timestamp") or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "is_first_time": bool(data.get("is_first_time", False)),
            "days_away": int(data.get("days_away") or 0),
            "tags_list": list(data.get("tags_list") or []),
            "is_donation": bool(data.get("is_donation", False)),
            "amount_str": data.get("amount_str", ""),
            "is_member": bool(data.get("is_member", False)),
            "member_tier": data.get("member_tier", ""),
            "member_months": int(data.get("member_months") or 0),
            "remark": data.get("remark", ""),
            "first_seen": data.get("first_seen", ""),
            "total_twd": int(data.get("total_twd") or 0),
            "msg_count": int(data.get("msg_count") or 0),
            "recent_attended": int(data.get("recent_attended") or 0),
            "recent_total": int(data.get("recent_total") or 0),
            "attendance_pct": int(data.get("attendance_pct") or 0),
        }

        # 自動從觀眾管理資料庫匯入最新資訊
        db = getattr(self.main_app, "audience_db", None)
        if db and vkey:
            info = db.get_viewer_chat_card_info(vkey, days=30)
            if info:
                item["remark"] = (info.get("remark") or "").strip()
                item["tags_list"] = list(info.get("tags_list") or [])
                item["is_member"] = bool(info.get("is_member", 0) or item["is_member"])
                item["member_tier"] = (info.get("member_tier") or item["member_tier"] or "").strip()
                item["member_months"] = max(int(info.get("member_months") or 0), item["member_months"])
                item["first_seen"] = info.get("first_seen") or ""
                item["total_twd"] = int(info.get("total_twd") or 0)
                item["msg_count"] = int(info.get("msg_count") or 0)
                item["recent_attended"] = int(info.get("recent_attended") or 0)
                item["recent_total"] = int(info.get("recent_total") or 0)
                item["attendance_pct"] = int(info.get("attendance_pct") or 0)

        at_bottom = self._is_near_bottom()
        self.messages.append(item)
        if len(self.messages) > self.max_keep:
            self.messages = self.messages[-self.max_keep :]
            self._rebuild_feed()
            if at_bottom:
                QTimer.singleShot(15, self._scroll_to_bottom)
            return

        if self._matches_filter(item):
            self.lbl_empty.setVisible(False)
            card = _MonitorChatCard(item, self, self.feed_container)
            self.feed_layout.insertWidget(self.feed_layout.count() - 1, card)
            animate_page_fade(card, duration_ms=170)
            animate_card_border_flash(
                card,
                "MonCard",
                card._card_bg,
                card._card_border,
                card._card_flash_border,
                duration_ms=720,
                left_border_hex=card._card_left_spine,
                radius=0,
            )
            if at_bottom:
                QTimer.singleShot(15, self._scroll_to_bottom)

    def _rebuild_feed(self) -> None:
        while self.feed_layout.count() > 1:
            it = self.feed_layout.takeAt(0)
            w = it.widget()
            if w is not None and w is not self.lbl_empty:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        matched = [m for m in self.messages if self._matches_filter(m)]
        if not matched:
            self.lbl_empty.setVisible(True)
            self.feed_layout.insertWidget(0, self.lbl_empty)
        else:
            self.lbl_empty.setVisible(False)
            for m in matched:
                self.feed_layout.insertWidget(self.feed_layout.count() - 1, _MonitorChatCard(m, self, self.feed_container))
            QTimer.singleShot(15, self._scroll_to_bottom)

    def quick_edit_remark(self, viewer_key: str, display_name: str) -> None:
        db = getattr(self.main_app, "audience_db", None)
        if not db or not viewer_key:
            return
        info = db.get_viewer_chat_card_info(viewer_key) or {}
        old_rem = (info.get("remark") or "").strip()
        text, ok = QInputDialog.getText(self, "快速編輯觀眾備註", f"設定「{display_name}」的備註：", text=old_rem)
        if ok:
            new_rem = text.strip()
            db.update_viewer_remark(viewer_key, new_rem)
            for m in self.messages:
                if m.get("viewer_key") == viewer_key:
                    m["remark"] = new_rem
            self._rebuild_feed()
            if hasattr(self.main_app, "refresh_audience_list"):
                self.main_app.refresh_audience_list()
            if getattr(self.main_app, "selected_viewer_key", None) == viewer_key:
                self.main_app.render_viewer_detail(viewer_key)

    def clear_messages(self) -> None:
        self.messages.clear()
        self._rebuild_feed()

    def _inject_test_msg(self) -> None:
        samples = [
            {
                "platform": "YouTube",
                "viewer_id": "",
                "name": "小美",
                "message": "初次見面，剛進來看台。",
                "is_first_time": True,
                "first_seen": datetime.now().strftime("%Y-%m-%d"),
                "msg_count": 1,
            },
            {
                "platform": "YouTube",
                "viewer_id": "",
                "name": "阿明",
                "remark": "合作繪師",
                "tags_list": ["繪師", "常客"],
                "message": "直播辛苦了，買杯飲料支持一下。",
                "is_member": True,
                "member_tier": "一般會員",
                "member_months": 8,
                "is_donation": True,
                "amount_str": "NT$ 150",
                "first_seen": "2026-03-15",
                "total_twd": 3250,
                "msg_count": 148,
                "recent_attended": 9,
                "recent_total": 10,
                "attendance_pct": 90,
            },
            {
                "platform": "Twitch",
                "viewer_id": "",
                "name": "小光",
                "remark": "期中考完回來",
                "tags_list": ["VIP"],
                "message": "好久沒來看台了，最近終於比較有空。",
                "is_first_time": False,
                "days_away": 46,
                "first_seen": "2025-11-02",
                "total_twd": 600,
                "msg_count": 64,
                "recent_attended": 0,
                "recent_total": 10,
                "attendance_pct": 0,
            },
        ]
        # 若資料庫裡已經有真實觀眾，也抽一位進來演示匯入效果
        db = getattr(self.main_app, "audience_db", None)
        if db and len(self.messages) % 4 == 3:
            viewers = db.get_all_viewers(days=30, sort_by="msg_count")
            if viewers:
                v = viewers[0]
                self.add_message(
                    {
                        "platform": v["platform"],
                        "viewer_id": v["viewer_id"],
                        "name": v["latest_name"],
                        "message": "（測試訊息）成功同步觀眾管理檔案！",
                        "is_first_time": False,
                    }
                )
                return
        self.add_message(samples[len(self.messages) % len(samples)])

    def closeEvent(self, event) -> None:
        if hasattr(self.main_app, "on_monitor_chat_window_closed"):
            self.main_app.on_monitor_chat_window_closed()
        event.accept()
