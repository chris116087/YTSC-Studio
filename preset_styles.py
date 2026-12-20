"""
YTSC Studio v0.8 — 藝廊畫冊極簡 UI 風格系統（Editorial Gallery Minimalism）＋ 自訂風格存檔
設計語彙：俐落 0px 直角紙張感、0.9px 極細內框線、微幅留白與寬字距細體微標、
極淡有機水墨／石紋渲染、性冷淡低飽和灰白墨色調（畫廊純白、枯玫瑰灰、深林墨頁、
建築水泥、留白對分、霧藍畫冊）。
"""
import copy
import os
import sys
import time
from typing import Callable, Dict, List, Optional, Tuple

from PyQt5.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, QSize, Qt, QTimer
from PyQt5.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PyQt5.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from icons import get_duotone_icon, get_duotone_pixmap
from theme import (
    ACCENT_CYAN,
    BG_CRUST,
    BORDER_SUBTLE,
    DANGER_BTN_STYLE,
    PRIMARY_BTN_STYLE,
)


def resolve_preset_path(path: str) -> str:
    """驗證貼紙檔案路徑；若為舊版已移除的 preset_assets 路徑則安全回傳空字串。"""
    if not path:
        return ""
    norm = str(path).replace("\\", "/")
    if "preset_assets/" in norm and not os.path.exists(norm):
        return ""
    return norm

FRAME_STYLE_OPTIONS = [
    ("ed_gallery", "畫廊純白・極細內框（預設）"),
    ("ed_rose", "枯玫瑰灰・霧墨暈染"),
    ("ed_dark", "深林墨頁・低調深炭"),
    ("ed_stone", "建築水泥・微石紋理"),
    ("ed_split", "留白對分・黑白雜誌"),
    ("ed_slate", "霧藍畫冊・雙線標題"),
    ("classic", "純淨圓角"),
]


def _draw_gallery_shadow(painter: QPainter, rect: QRectF, is_dark: bool = False, corner_radius: float = 0.0) -> None:
    """極克制、高級的平面畫冊紙張投影（如實體展板微微浮起；同步跟隨使用者設定的圓角）"""
    painter.save()
    painter.setPen(Qt.NoPen)
    base_a = 48 if is_dark else 30
    r = max(0.0, float(corner_radius or 0.0))
    for dx, dy, spread, a in ((1.0, 2.5, 0.5, base_a), (2.0, 5.0, 1.0, int(base_a * 0.55))):
        painter.setBrush(QColor(12, 13, 16, a))
        sh_rect = rect.translated(dx, dy).adjusted(-spread, 0, spread, spread)
        if r > 0.1:
            painter.drawRoundedRect(sh_rect, r, r)
        else:
            painter.drawRect(sh_rect)
    painter.restore()


def _draw_organic_mist_wash(painter: QPainter, rect: QRectF, tint: QColor, right_biased: bool = True) -> None:
    """極低對比度的水墨／石材有機暈染（呼應參考圖的微霧紙紋與暗葉層次，絕不雜亂）"""
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    painter.save()
    painter.setPen(Qt.NoPen)
    if right_biased:
        blobs = (
            (x + w * 0.84, y + h * 0.45, max(w, h) * 0.34, 1.0),
            (x + w * 0.72, y + h * 0.78, max(w, h) * 0.24, 0.65),
            (x + w * 0.94, y + h * 0.18, max(w, h) * 0.20, 0.75),
        )
    else:
        blobs = (
            (x + w * 0.22, y + h * 0.35, max(w, h) * 0.36, 0.9),
            (x + w * 0.78, y + h * 0.70, max(w, h) * 0.30, 0.8),
            (x + w * 0.52, y + h * 0.15, max(w, h) * 0.22, 0.55),
        )
    for cx, cy, rad, mul in blobs:
        rg = QRadialGradient(QPointF(cx, cy), max(12.0, rad))
        c0 = QColor(tint.red(), tint.green(), tint.blue(), int(tint.alpha() * mul))
        c1 = QColor(tint.red(), tint.green(), tint.blue(), 0)
        rg.setColorAt(0.0, c0)
        rg.setColorAt(0.65, QColor(tint.red(), tint.green(), tint.blue(), int(tint.alpha() * mul * 0.35)))
        rg.setColorAt(1.0, c1)
        painter.setBrush(QBrush(rg))
        painter.drawEllipse(QPointF(cx, cy), rad, rad * 0.78)
    painter.restore()


def draw_jp_card_frame(
    painter: QPainter,
    rect: QRectF,
    frame_style: str,
    bg_color: str,
    bg_alpha: int,
    border_color: str,
    border_width: float = 0.9,
    corner_radius: float = 0.0,
    accent_color: str = "#1c1d20",
    title_tag: str = "",
    compact: bool = False,
) -> QPainterPath:
    """
    繪製藝廊畫冊極簡風格卡片（0px 俐落直角紙卡＋0.9px 極細內框線＋細微墨霧層次）。
    """
    style = (frame_style or "ed_gallery").strip().lower()
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    bg_c = QColor(bg_color or "#f2f1ef")
    bg_c.setAlpha(max(0, min(255, int(bg_alpha))))
    bd_c = QColor(border_color or "#c2bfba")
    ac_c = QColor(accent_color or "#1c1d20")
    is_dark = (bg_c.red() * 0.299 + bg_c.green() * 0.587 + bg_c.blue() * 0.114) < 115

    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)

    if style == "classic":
        outer = QPainterPath()
        outer.addRoundedRect(rect, corner_radius, corner_radius)
        if bg_alpha > 0:
            painter.fillPath(outer, bg_c)
        if border_width > 0:
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(bd_c, border_width))
            painter.drawPath(outer)
        painter.restore()
        return outer

    # 藝廊風格預設 0px 直角紙張；當使用者拖動圓角拉桿 (>0) 時完整跟隨圓角半徑
    r = max(0.0, min(float(corner_radius or 0.0), min(w, h) * 0.5))
    outer = QPainterPath()
    if r > 0.1:
        outer.addRoundedRect(rect, r, r)
    else:
        outer.addRect(rect)

    if bg_alpha > 40:
        _draw_gallery_shadow(painter, rect, is_dark=is_dark, corner_radius=r)

    if bg_alpha > 0:
        painter.fillPath(outer, bg_c)

    # 裁切在紙卡內部繪製細緻平面語彙
    painter.save()
    painter.setClipPath(outer)

    inset = 6.0 if compact else 10.0
    inner = rect.adjusted(inset, inset, -inset, -inset)
    inner_r = max(0.0, min(r - inset * 0.65, min(inner.width(), inner.height()) * 0.5)) if r > 0.1 else 0.0
    ac_luma = ac_c.red() * 0.299 + ac_c.green() * 0.587 + ac_c.blue() * 0.114
    if is_dark and ac_luma < 115:
        tag_c = QColor("#c8c6c0")
    elif (not is_dark) and ac_luma > 175:
        tag_c = QColor("#585652")
    else:
        tag_c = ac_c

    # ----------------------------------------------------------
    # 1. ed_gallery — 畫廊純白（呼應 PART TWO / PACKAGING：0.9px 極細內框＋切口細微標）
    # ----------------------------------------------------------
    if style == "ed_gallery":
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(bd_c.red(), bd_c.green(), bd_c.blue(), 190), 0.9))
        if inner_r > 0.1:
            painter.drawRoundedRect(inner, inner_r, inner_r)
        else:
            painter.drawRect(inner)
        if title_tag:
            tf = QFont("Arial", 6 if compact else 7, QFont.Normal)
            tf.setLetterSpacing(QFont.AbsoluteSpacing, 1.8)
            painter.setFont(tf)
            fm = QFontMetrics(tf)
            tw = fm.horizontalAdvance(title_tag) + 10
            # 用紙底色乾淨切開左上內框線，讓微標像排版印刷般自然嵌在細線上
            painter.fillRect(QRectF(inner.left() + 10, inner.top() - 5, tw, 10), bg_c)
            painter.setPen(QColor(tag_c.red(), tag_c.green(), tag_c.blue(), 190))
            painter.drawText(QRectF(inner.left() + 15, inner.top() - 7, tw, 14), Qt.AlignLeft | Qt.AlignVCenter, title_tag)

    # ----------------------------------------------------------
    # 2. ed_rose — 枯玫瑰灰（呼應 PROJECTS 主圖：極淡灰墨暈染＋右側一筆枯玫瑰細霧）
    # ----------------------------------------------------------
    elif style == "ed_rose":
        _draw_organic_mist_wash(painter, rect, QColor(88, 94, 104, 24), right_biased=True)
        _draw_organic_mist_wash(painter, QRectF(x + w * 0.55, y, w * 0.45, h), QColor(156, 113, 122, 34), right_biased=False)
        # 左側一筆極克制的枯玫瑰細豎線
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(ac_c.red(), ac_c.green(), ac_c.blue(), 215))
        painter.drawRect(QRectF(x, y, 2.5 if compact else 3.5, h))
        # 右上角極細頁碼微標
        if title_tag:
            tf = QFont("Arial", 6 if compact else 7, QFont.Normal)
            tf.setLetterSpacing(QFont.AbsoluteSpacing, 1.6)
            painter.setFont(tf)
            painter.setPen(QColor(tag_c.red(), tag_c.green(), tag_c.blue(), 190))
            painter.drawText(QRectF(x + 12, y + 4, w - 22, 13), Qt.AlignRight | Qt.AlignVCenter, title_tag)

    # ----------------------------------------------------------
    # 3. ed_dark — 深林墨頁（呼應中左暗色植物頁：深炭底＋極淡冷霧層次＋銀灰極細內框）
    # ----------------------------------------------------------
    elif style == "ed_dark":
        _draw_organic_mist_wash(painter, rect, QColor(142, 154, 166, 22), right_biased=True)
        _draw_organic_mist_wash(painter, rect, QColor(196, 180, 162, 14), right_biased=False)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(bd_c.red(), bd_c.green(), bd_c.blue(), 125), 0.9))
        if inner_r > 0.1:
            painter.drawRoundedRect(inner, inner_r, inner_r)
        else:
            painter.drawRect(inner)
        if title_tag:
            tf = QFont("Arial", 6 if compact else 7, QFont.Normal)
            tf.setLetterSpacing(QFont.AbsoluteSpacing, 1.8)
            painter.setFont(tf)
            fm = QFontMetrics(tf)
            tw = fm.horizontalAdvance(title_tag) + 10
            painter.fillRect(QRectF(inner.left() + 10, inner.top() - 5, tw, 10), bg_c)
            painter.setPen(QColor(tag_c.red(), tag_c.green(), tag_c.blue(), 205))
            painter.drawText(QRectF(inner.left() + 15, inner.top() - 7, tw, 14), Qt.AlignLeft | Qt.AlignVCenter, title_tag)

    # ----------------------------------------------------------
    # 4. ed_stone — 建築水泥（呼應右下 RESEARCH：暖灰水泥底＋淺石膏霧紋＋雙邊細線）
    # ----------------------------------------------------------
    elif style == "ed_stone":
        _draw_organic_mist_wash(painter, rect, QColor(250, 249, 246, 85), right_biased=False)
        _draw_organic_mist_wash(painter, rect, QColor(125, 120, 114, 18), right_biased=True)
        # 頂部與底部極細建築水平線
        painter.setPen(QPen(QColor(bd_c.red(), bd_c.green(), bd_c.blue(), 170), 0.9))
        painter.drawLine(QPointF(x + inset, y + inset), QPointF(x + w - inset, y + inset))
        painter.drawLine(QPointF(x + inset, y + h - inset), QPointF(x + w - inset, y + h - inset))
        if title_tag:
            tf = QFont("Arial", 6 if compact else 7, QFont.Normal)
            tf.setLetterSpacing(QFont.AbsoluteSpacing, 1.6)
            painter.setFont(tf)
            painter.setPen(QColor(tag_c.red(), tag_c.green(), tag_c.blue(), 190))
            painter.drawText(QRectF(x + inset, y + inset + 2, w - inset * 2, 12), Qt.AlignRight | Qt.AlignVCenter, title_tag)

    # ----------------------------------------------------------
    # 5. ed_split — 留白對分（呼應左下 CONCEPTS：高反差墨黑側帶＋純白留白區）
    # ----------------------------------------------------------
    elif style == "ed_split":
        band_w = 10.0 if compact else 16.0
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#e8e7e4") if is_dark else ac_c)
        painter.drawRect(QRectF(x, y, band_w, h))
        # 右側極簡單線底線
        painter.setPen(QPen(QColor(bd_c.red(), bd_c.green(), bd_c.blue(), 165), 0.9))
        painter.drawLine(QPointF(x + band_w + 10, y + h - inset), QPointF(x + w - inset, y + h - inset))
        if title_tag:
            tf = QFont("Arial", 6 if compact else 7, QFont.Normal)
            tf.setLetterSpacing(QFont.AbsoluteSpacing, 1.6)
            painter.setFont(tf)
            painter.setPen(QColor(tag_c.red(), tag_c.green(), tag_c.blue(), 180))
            painter.drawText(QRectF(x + band_w + 10, y + 4, w - band_w - 20, 13), Qt.AlignRight | Qt.AlignVCenter, title_tag)

    # ----------------------------------------------------------
    # 6. ed_slate — 霧藍畫冊（北歐×日系靜謐冷灰藍＋細雙線頁眉）
    # ----------------------------------------------------------
    elif style == "ed_slate":
        _draw_organic_mist_wash(painter, rect, QColor(68, 86, 110, 18), right_biased=True)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(bd_c.red(), bd_c.green(), bd_c.blue(), 175), 0.9))
        if inner_r > 0.1:
            painter.drawRoundedRect(inner, inner_r, inner_r)
        else:
            painter.drawRect(inner)
        # 頂部細色條（極薄 2px）
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#b8c4d4") if is_dark else ac_c)
        painter.drawRect(QRectF(x, y, w, 2.5))
        if title_tag:
            tf = QFont("Arial", 6 if compact else 7, QFont.Normal)
            tf.setLetterSpacing(QFont.AbsoluteSpacing, 1.8)
            painter.setFont(tf)
            painter.setPen(QColor(tag_c.red(), tag_c.green(), tag_c.blue(), 190))
            painter.drawText(QRectF(inner.left() + 8, inner.top() + 2, inner.width() - 16, 12), Qt.AlignRight | Qt.AlignVCenter, title_tag)

    painter.restore()

    # 最外圍邊緣收口：尊重使用者設定的 border_width 與 corner_radius
    if border_width > 0:
        painter.setBrush(Qt.NoBrush)
        bw_draw = max(0.8, float(border_width))
        bd_alpha = 150 if bw_draw <= 1.2 else 225
        painter.setPen(QPen(QColor(bd_c.red(), bd_c.green(), bd_c.blue(), bd_alpha), bw_draw))
        if r > 0.1:
            painter.drawRoundedRect(rect, r, r)
        else:
            painter.drawRect(rect)

    painter.restore()
    return outer


def draw_jp_progress_bar_chrome(
    painter: QPainter,
    rect: QRectF,
    ratio: float,
    pb: dict,
    shimmer_phase: float = -1.0,
) -> None:
    """
    繪製藝廊畫冊極簡進度條：
    若為 ed_* 風格 → 俐落 0px 直角紙卡外框 ＋ 底部極細 4px 建築感精密進度線（文字留白排於上方不重疊）。
    """
    style = (pb.get("frame_style") or "ed_gallery").strip().lower()
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    stops = pb.get("grad_stops", [[0.0, "#1f1f23"], [1.0, "#4a4a52"]])
    ratio_clamped = max(0.0, min(1.0, float(ratio)))

    if style.startswith("ed_"):
        bg_hex = pb.get("bg_color", "#f2f1ef")
        bd_hex = pb.get("border_color", "#c5c2bc")
        ac_hex = stops[0][1] if stops else "#1f1f23"
        pb_rad = max(0.0, float(pb.get("corner_radius", 0.0) or 0.0))
        draw_jp_card_frame(
            painter,
            rect,
            frame_style=style,
            bg_color=bg_hex,
            bg_alpha=246,
            border_color=bd_hex,
            border_width=0.9,
            corner_radius=pb_rad,
            accent_color=ac_hex,
            title_tag="01. GOAL",
            compact=True,
        )
        # 底部極細 4px 精密進度軌道與填充線
        pad_x = 22.0 if style == "ed_split" else 16.0
        bar_h = 4.0
        bar_y = y + h - 13.0
        bar_w = max(20.0, w - pad_x - 16.0)
        bg_c = QColor(bg_hex)
        is_dark = (bg_c.red() * 0.299 + bg_c.green() * 0.587 + bg_c.blue() * 0.114) < 115
        track_col = QColor(255, 255, 255, 36) if is_dark else QColor(24, 24, 27, 26)

        painter.save()
        painter.setPen(Qt.NoPen)
        painter.setBrush(track_col)
        painter.drawRect(QRectF(x + pad_x, bar_y, bar_w, bar_h))

        fill_w = bar_w * ratio_clamped
        if fill_w > 0.5:
            grad = QLinearGradient(x + pad_x, bar_y, x + pad_x + bar_w, bar_y)
            for pos, col in stops:
                grad.setColorAt(max(0.0, min(1.0, float(pos))), QColor(col))
            painter.setBrush(QBrush(grad))
            painter.drawRect(QRectF(x + pad_x, bar_y, fill_w, bar_h))
            # 進度前端極細垂直刻度針
            painter.setBrush(QColor(stops[-1][1]))
            painter.drawRect(QRectF(x + pad_x + fill_w - 1.0, bar_y - 2.0, 1.5, bar_h + 4.0))
        painter.restore()
        return

    # Classic fallback
    rad = min(float(pb.get("corner_radius", 16)), h * 0.5)
    bg_col = QColor(pb.get("bg_color", "#1f1f23"))
    outer = QPainterPath()
    outer.addRoundedRect(rect, rad, rad)
    painter.save()
    painter.fillPath(outer, bg_col)
    fill_w = w * ratio_clamped
    if fill_w > 0:
        painter.setClipPath(outer)
        grad = QLinearGradient(x, y, x + w, y)
        for pos, col in stops:
            grad.setColorAt(max(0.0, min(1.0, float(pos))), QColor(col))
        painter.fillRect(QRectF(x, y, fill_w, h), QBrush(grad))
    painter.restore()


def _make_swatch_icon(hex_color: str, is_custom: bool = False) -> QIcon:
    pix = QPixmap(14, 14)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing, True)
    col = QColor(hex_color or "#f2f1ef")
    p.setPen(QColor(150, 150, 155, 200))
    p.setBrush(col)
    if is_custom:
        p.drawRoundedRect(2, 2, 10, 10, 2, 2)
    else:
        p.drawRect(2, 2, 10, 10)
    p.end()
    return QIcon(pix)


# =====================================================================
# 6 套藝廊畫冊莫蘭迪中性色票（高質感性冷淡・零花俏雜訊）
# =====================================================================
_GALLERY_PALETTES = [
    # (名稱, frame_style, 紙底 bg, 細框線 border, 主點綴 accent, 內文主色 ink, 輔助灰字 muted, 反轉暗卡 inv_bg, 反轉字色 inv_fg)
    ("01 · 畫廊純白（預設）", "ed_gallery", "#f2f1ef", "#c2bfba", "#1f1f23", "#18181b", "#7a7772", "#222428", "#f2f1ef"),
    ("02 · 枯玫瑰灰", "ed_rose", "#f0eff0", "#c9c4c6", "#9c717a", "#1e1d20", "#7d7678", "#2b2528", "#f4eff1"),
    ("03 · 深林墨頁", "ed_dark", "#23272c", "#586069", "#c4b5a5", "#ecebe8", "#9aa1a9", "#f0efec", "#1d1f22"),
    ("04 · 建築水泥", "ed_stone", "#e6e3de", "#aba69e", "#4d4a45", "#1c1b19", "#6e6a64", "#292826", "#eeeae4"),
    ("05 · 留白對分", "ed_split", "#f5f5f3", "#c4c4c0", "#222428", "#141517", "#747578", "#1f2124", "#f5f5f3"),
    ("06 · 霧藍畫冊", "ed_slate", "#eff1f3", "#b8c1cc", "#3b4a5e", "#1b222c", "#6c7888", "#242e3b", "#eff2f6"),
]


def _build_builtin_presets() -> Dict[str, List[dict]]:
    pb_list, kw_list, chat_list, inter_list, kara_list, sc_list, mon_list, chk_list = [], [], [], [], [], [], [], []

    for idx, (name, fstyle, bg, bd, acc, ink, muted, inv_bg, inv_fg) in enumerate(_GALLERY_PALETTES):
        # 1. 目標進度條（俐落 0px 畫冊紙卡＋上方細字排版＋底部 4px 精密進度線）
        pb_list.append({
            "name": name,
            "swatch": acc if fstyle != "ed_gallery" else bg,
            "data": {
                "frame_style": fstyle,
                "w": 540,
                "h": 58,
                "corner_radius": 0,
                "bg_color": bg,
                "border_color": bd,
                "grad_stops": [[0.0, acc], [1.0, acc]],
                "font": "源樣明體月 SB",
                "font_size": 16,
                "text_color": ink,
                "enable_shadow": False,
                "anim_style": "roll",
                "sticker_path": "",
                "st_x": -20,
                "st_y": -10,
                "st_size": 56,
                "st_front": True,
            },
        })

        # 2. 關鍵字計數器（俐落畫冊紙卡＋大量留白＋底部計數目的空間）
        kw_list.append({
            "name": name,
            "swatch": acc if fstyle != "ed_gallery" else bg,
            "data": {
                "frame_style": fstyle,
                "anim_style": "roll",
                "width": 328,
                "height": 106,
                "corner_radius": 0,
                "bg_color": bg,
                "bg_alpha": 246,
                "border_color": bd,
                "border_width": 0.9,
                "accent_color": acc,
                "bg_path": "",
                "bg_opacity": 100,
                "font_family": "源樣明體月 SB",
                "font_size": 26,
                "text_color": ink,
                "enable_shadow": False,
                "text_x": 22 if fstyle != "ed_split" else 30,
                "text_y": 20,
                "stickers": [],
            },
        })

        # 3. OBS 即時聊天室（一般發言＝主紙卡；初見發言＝反轉深墨／純白高對比畫冊卡＋細框標籤）
        x_shift = 8 if fstyle == "ed_split" else 0
        chat_list.append({
            "name": name,
            "swatch": acc if fstyle != "ed_gallery" else bg,
            "data": {
                "frame_style": fstyle,
                "accent_color": acc,
                "card_width": 410,
                "min_height": 74,
                "corner_radius": 0,
                "msg_gap": 10,
                "pad_bottom": 14,
                "show_bg": True,
                "bg_color": bg,
                "bg_alpha": 244,
                "bg_path": "",
                "bg_opacity": 100,
                "border_color": bd,
                "border_width": 1,
                "show_avatar": True,
                "avatar_x": 18 + x_shift,
                "avatar_y": 17,
                "avatar_size": 36,
                "show_platform": True,
                "show_time": False,
                "name_x": 66 + x_shift,
                "name_y": 15,
                "msg_x": 66 + x_shift,
                "msg_y": 37,
                "msg_w": 318 - x_shift,
                "font_family": "源樣明體月 SB",
                "name_size": 11,
                "name_color": acc if fstyle != "ed_gallery" else "#52525b",
                "twitch_name_color": muted,
                "use_platform_name_color": False,
                "msg_size": 12,
                "msg_color": ink,
                "time_color": muted,
                "enable_shadow": False,
                "shadow_color": "#000000",
                "slide_animation": True,
                "enable_first_badge": True,
                "first_badge_text": "FIRST",
                "first_badge_bg": inv_fg if fstyle in ("ed_gallery", "ed_split", "ed_dark") else acc,
                "first_badge_text_color": inv_bg if fstyle in ("ed_gallery", "ed_split", "ed_dark") else "#ffffff",
                "first_border_color": acc,
                "first_bg_tint": inv_bg,
                "stickers": [],
            },
        })

        # 4. 互動工具（俐落 0px 展板＋極細內框＋極細 4px 單色／雙色精密投票線）
        c_acc = QColor(acc)
        c_bd = QColor(bd)
        tonal_bars = [
            [acc, acc],
            [muted, muted],
            [bd, bd],
            [ink, ink],
            [acc, muted],
            [muted, bd],
        ]
        inter_list.append({
            "name": name,
            "swatch": acc if fstyle != "ed_gallery" else bg,
            "data": {
                "frame_style": fstyle,
                "bg_color": bg,
                "bg_alpha": 248,
                "border_color": bd,
                "rolling_border_color": acc,
                "stage_bg_color": inv_bg if fstyle == "ed_gallery" else ("#1a1d21" if fstyle == "ed_dark" else "#faf9f7"),
                "stage_border_color": bd,
                "winner_border_color": acc,
                "title_color": ink,
                "sub_color": muted,
                "accent_color": acc,
                "pill_bg_color": acc,
                "pill_fg_color": "#ffffff" if fstyle != "ed_dark" else "#1c1e22",
                "corner_radius": 0,
                "font_family": "源樣明體月 SB",
                "poll_bar_colors": tonal_bars,
                "sticker_path": "",
                "sticker_size": 36,
            },
        })

        # 5. 歌回歌詞與歌單（第 1 組預設為橫式三行聚焦流＋隨機進場＋Glitch 退場＋純白無描邊；其餘 5 組維持藝廊多風格）
        orients = ("horizontal", "horizontal", "vertical", "horizontal", "vertical", "horizontal")
        if idx == 0:
            kara_data = {
                "lyrics_orientation": "horizontal",
                "lyrics_style": "focus_3line",
                "lyrics_anim": "random",
                "lyrics_exit_anim": "glitch_noise",
                "lyrics_font": "源樣明體月 SB",
                "lyrics_anim_speed": 97,
                "lyrics_size": 25,
                "lyrics_outline_width": 0,
                "lyrics_letter_spacing": 0,
                "lyrics_align": "center",
                "lyrics_accent": "#ffffff",
                "lyrics_text_color": "#ffffff",
                "lyrics_show_sub": True,
                "lyrics_show_intro_info": True,
                "lyrics_hide_idle": False,
                "setlist_frame_style": fstyle,
                "setlist_font": "源樣明體月 SB",
                "setlist_bg_color": bg,
                "setlist_border_color": bd,
                "setlist_text_color": ink,
                "setlist_muted_color": muted,
                "setlist_accent": acc,
            }
        else:
            kara_data = {
                "lyrics_orientation": orients[idx],
                "lyrics_style": "minimal_dual",
                "lyrics_anim": "float_up",
                "lyrics_exit_anim": "fade_drift",
                "lyrics_anim_speed": 100,
                "lyrics_size": 36,
                "lyrics_outline_width": 0,
                "lyrics_letter_spacing": 5,
                "lyrics_accent": acc if fstyle != "ed_gallery" else "#d4d2cd",
                "lyrics_text_color": "#f4f3f0",
                "setlist_frame_style": fstyle,
                "setlist_font": "源樣明體月 SB",
                "setlist_bg_color": bg,
                "setlist_border_color": bd,
                "setlist_text_color": ink,
                "setlist_muted_color": muted,
                "setlist_accent": acc,
            }
        kara_list.append({
            "name": name,
            "swatch": acc if fstyle != "ed_gallery" else bg,
            "data": kara_data,
        })

        # 6. SC 瀑布流卡片（高級性冷淡畫冊排版：切換時完整換上藝廊紙卡並清空舊背景與舊貼紙）
        sc_list.append({
            "name": name,
            "swatch": acc if fstyle != "ed_gallery" else bg,
            "data": {
                "frame_style": fstyle,
                "font_family": "源樣明體月 SB",
                "bg_color": bg,
                "border_color": bd,
                "accent_color": acc,
                "enable_gradient": False,
                "title_color": acc if fstyle != "ed_gallery" else "#18181b",
                "body_color": ink,
                "title_gradient_stops": [[0.0, acc], [1.0, muted]],
                "body_gradient_stops": [[0.0, ink], [1.0, muted]],
                "enable_shadow": False,
                "shadow_color": "#000000",
                "shadow_alpha": 90,
                "shadow_offset_x": 0,
                "shadow_offset_y": 1,
                "corner_radius": 0,
                "card_gap": 14,
                "white_bg_opacity": 0,
                "bg_opacity": 100,
                "bg_list": [],
                "high_bg_path": "",
                "stickers": [],
                "high_enable_gradient": False,
                "high_title_gradient_stops": [[0.0, acc], [1.0, acc]],
                "high_body_gradient_stops": [[0.0, ink], [1.0, ink]],
                "sticker_path": "",
            },
        })

        # 7. 實況主監看聊天室（完整支援 6 套藝廊畫冊明暗主題）
        is_dark_gal = fstyle == "ed_dark"
        mon_win_bg = "#16181c" if is_dark_gal else (bg if fstyle != "ed_split" else "#eeedea")
        mon_feed_bg = "#121417" if is_dark_gal else ("#e8e6e2" if fstyle in ("ed_gallery", "ed_split") else "#e3e0dc")
        mon_card_bg = "#1f2228" if is_dark_gal else ("#faf9f7" if fstyle != "ed_stone" else "#efede8")
        mon_list.append({
            "name": name,
            "swatch": acc if fstyle != "ed_gallery" else bg,
            "data": {
                "frame_style": fstyle,
                "win_bg": mon_win_bg,
                "feed_bg": mon_feed_bg,
                "card_bg": mon_card_bg,
                "border_color": bd,
                "accent_color": acc,
                "text_color": ink,
                "muted_color": muted,
                "is_dark": is_dark_gal,
                "don_accent": "#b58d52" if not is_dark_gal else "#cbb899",
                "first_accent": "#4d7c63" if not is_dark_gal else "#90b09b",
                "return_accent": "#9c6372" if not is_dark_gal else "#c4959e",
                "member_accent": "#4e6380" if not is_dark_gal else "#9fb0c4",
            },
        })

        # 8. 直播簽到通知／簽到板懸浮窗（同步 6 套藝廊畫冊主題）
        chk_list.append({
            "name": name,
            "swatch": acc if fstyle != "ed_gallery" else bg,
            "data": {
                "frame_style": fstyle,
                "bg_color": bg,
                "border_color": bd,
                "accent_color": acc,
                "text_color": ink,
                "muted_color": muted,
                "milestone_color": "#b58d52" if not is_dark_gal else "#d4c2a3",
                "bg_opacity": 94,
                "corner_radius": 0,
                "border_width": 1,
                "font_family": "源樣明體月 SB",
                "font_size": 15,
            },
        })

    return {
        "progress_bar": pb_list,
        "keyword_counter": kw_list,
        "live_chat": chat_list,
        "interactive_tool": inter_list,
        "karaoke_overlay": kara_list,
        "sc_card": sc_list,
        "monitor_chat": mon_list,
        "checkin_overlay": chk_list,
    }


BUILTIN_PRESETS = _build_builtin_presets()

_BUNDLED_FONT_ALIASES = ("源樣明體月 SB", "GenYoMin2 TW SB", "GenYoMin2 TW")
_PRESET_FONT_KEYS = ("font", "font_family", "lyrics_font", "setlist_font")


def resolve_bundled_default_font() -> str:
    """回傳內建隨附字體（源樣明體月 SB；未裝於系統的電腦自動對應私有載入的 GenYoMin2 TW）。"""
    try:
        from karaoke_overlays import resolve_default_lyrics_font
        fam = resolve_default_lyrics_font()
        if fam in _BUNDLED_FONT_ALIASES:
            return fam
    except Exception:
        pass
    return "源樣明體月 SB"


def _normalize_preset_fonts(data: dict) -> dict:
    if not isinstance(data, dict):
        return data
    resolved = None
    for k in _PRESET_FONT_KEYS:
        if data.get(k) in _BUNDLED_FONT_ALIASES:
            if resolved is None:
                resolved = resolve_bundled_default_font()
            data[k] = resolved
    return data


def get_default_preset_data(tool_key: str) -> dict:
    """取得該小工具的第一組內建預設風格資料深拷貝（並將隨附字體名稱對應至本機可用別名）。"""
    return get_preset_data_by_index(tool_key, 0)


def get_global_theme_metas() -> List[dict]:
    """回傳 6 套全域藝廊主題的摘要資訊（供首頁與 SC 頁「全工具一鍵切換主題」按鈕使用）。"""
    out: List[dict] = []
    for idx, (name, fstyle, bg, bd, acc, ink, muted, inv_bg, inv_fg) in enumerate(_GALLERY_PALETTES):
        short_name = name.replace("（預設）", "")
        out.append({
            "index": idx,
            "name": name,
            "short_name": short_name,
            "frame_style": fstyle,
            "bg": bg,
            "border": bd,
            "accent": acc,
            "ink": ink,
            "muted": muted,
        })
    return out


def get_preset_data_by_index(tool_key: str, theme_idx: int) -> dict:
    """依全域主題編號 (0..5) 取得指定小工具的內建風格資料深拷貝（含隨附字體自動對應）。"""
    items = BUILTIN_PRESETS.get(tool_key, [])
    if not items:
        return {}
    safe_idx = max(0, min(int(theme_idx), len(items) - 1))
    return _normalize_preset_fonts(copy.deepcopy(items[safe_idx]["data"]))


def _get_custom_store(main_app, tool_key: str) -> List[dict]:
    if main_app is None or not hasattr(main_app, "get_active_profile"):
        return []
    prof = main_app.get_active_profile()
    if not isinstance(prof, dict):
        return []
    root = prof.setdefault("widget_style_presets", {})
    if not isinstance(root, dict):
        root = {}
        prof["widget_style_presets"] = root
    items = root.setdefault(tool_key, [])
    if not isinstance(items, list):
        items = []
        root[tool_key] = items
    return items


def get_all_presets(main_app, tool_key: str) -> List[dict]:
    """回傳該小工具的完整風格清單（內建預設 + 使用者自訂存檔）。"""
    out: List[dict] = []
    for item in BUILTIN_PRESETS.get(tool_key, []):
        out.append(
            {
                "name": item["name"],
                "builtin": True,
                "swatch": item.get("swatch", "#f2f1ef"),
                "data": _normalize_preset_fonts(copy.deepcopy(item["data"])),
            }
        )
    for item in _get_custom_store(main_app, tool_key):
        if isinstance(item, dict) and item.get("name") and isinstance(item.get("data"), dict):
            out.append(
                {
                    "name": str(item["name"]),
                    "builtin": False,
                    "swatch": str(item.get("swatch") or "#9c717a"),
                    "data": copy.deepcopy(item["data"]),
                }
            )
    return out


def save_custom_preset(main_app, tool_key: str, name: str, data: dict, swatch: str = "#9c717a") -> bool:
    """將使用者自訂風格寫入 profile 並存檔（同名自訂風格自動覆寫）。"""
    clean_name = (name or "").strip()
    if not clean_name:
        return False
    store = _get_custom_store(main_app, tool_key)
    entry = {"name": clean_name, "swatch": swatch, "data": copy.deepcopy(data)}
    for i, existing in enumerate(store):
        if isinstance(existing, dict) and existing.get("name") == clean_name:
            store[i] = entry
            break
    else:
        store.append(entry)
    if main_app is not None and hasattr(main_app, "save_config"):
        main_app.save_config()
    return True


def delete_custom_preset(main_app, tool_key: str, name: str) -> bool:
    """刪除使用者自訂風格（內建風格不會受影響）。"""
    store = _get_custom_store(main_app, tool_key)
    before = len(store)
    store[:] = [x for x in store if not (isinstance(x, dict) and x.get("name") == name)]
    changed = len(store) < before
    if changed and main_app is not None and hasattr(main_app, "save_config"):
        main_app.save_config()
    return changed


class StylePresetBar(QFrame):
    """
    共用「風格預設集 ＋ 自訂風格存檔」工具列。
    可一鍵套用內建預設風格或自訂存檔，也能將目前調整好的風格另存成自訂風格。
    """

    def __init__(
        self,
        main_app,
        tool_key: str,
        capture_fn: Callable[[], dict],
        apply_fn: Callable[[dict], None],
        compact: bool = False,
        parent=None,
    ):
        super().__init__(parent)
        self.main_app = main_app
        self.tool_key = tool_key
        self.capture_fn = capture_fn
        self.apply_fn = apply_fn
        self._entries: List[dict] = []

        self.setObjectName("StylePresetBarFrame")
        self.setStyleSheet(
            f"QFrame#StylePresetBarFrame {{ background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; }}"
            "QLabel { border: none; background: transparent; }"
        )

        self.combo = QComboBox()
        self.combo.setFixedHeight(28)
        self.combo.setIconSize(QSize(13, 13))
        self.combo.setToolTip("滑鼠停在下拉選單或展開選項上即可即時預覽各風格配色與展框")
        self.combo.wheelEvent = lambda e: e.ignore()
        self.combo.currentIndexChanged.connect(self._update_del_btn)
        attach_combo_hover_preview(
            self.combo,
            render_fn=self._render_preset_hover_preview,
            size=(276, 122),
            animate_fps=0,
        )

        self.btn_apply = QPushButton(" 套用風格")
        self.btn_apply.setIcon(get_duotone_icon("sparkle", 13, "blue"))
        self.btn_apply.setIconSize(QSize(13, 13))
        self.btn_apply.setFixedHeight(28)
        self.btn_apply.setCursor(Qt.PointingHandCursor)
        self.btn_apply.setStyleSheet(PRIMARY_BTN_STYLE + " QPushButton { font-size: 11px; padding: 0 10px; }")
        self.btn_apply.clicked.connect(self.apply_selected)

        self.btn_save = QPushButton(" 另存風格")
        self.btn_save.setIcon(get_duotone_icon("download", 13, "amber"))
        self.btn_save.setIconSize(QSize(13, 13))
        self.btn_save.setFixedHeight(28)
        self.btn_save.setCursor(Qt.PointingHandCursor)
        self.btn_save.setToolTip("將目前的配色、框架結構與字體另存為自訂風格")
        self.btn_save.setStyleSheet("font-size: 11px; padding: 0 9px;")
        self.btn_save.clicked.connect(self.save_current_as_preset)

        self.btn_del = QPushButton()
        self.btn_del.setIcon(get_duotone_icon("trash", 13, "rose"))
        self.btn_del.setIconSize(QSize(13, 13))
        self.btn_del.setFixedSize(28, 28)
        self.btn_del.setCursor(Qt.PointingHandCursor)
        self.btn_del.setToolTip("刪除此自訂風格（內建風格無法刪除）")
        self.btn_del.setStyleSheet(DANGER_BTN_STYLE + " QPushButton { padding: 0; }")
        self.btn_del.clicked.connect(self.delete_selected)

        ico = QLabel()
        ico.setPixmap(get_duotone_pixmap("palette", 15, "cyan"))
        self._lbl_title = QLabel("風格預設")
        self._lbl_title.setStyleSheet(f"font-size: 12px; font-weight: 500; color: {ACCENT_CYAN};")
        lbl = self._lbl_title

        if compact:
            root = QVBoxLayout(self)
            root.setContentsMargins(9, 8, 9, 8)
            root.setSpacing(6)
            r1 = QHBoxLayout()
            r1.setSpacing(6)
            r1.addWidget(ico)
            r1.addWidget(lbl)
            r1.addWidget(self.combo, 1)
            r2 = QHBoxLayout()
            r2.setSpacing(5)
            r2.addWidget(self.btn_apply, 1)
            r2.addWidget(self.btn_save, 1)
            r2.addWidget(self.btn_del)
            root.addLayout(r1)
            root.addLayout(r2)
        else:
            root = QHBoxLayout(self)
            root.setContentsMargins(10, 7, 10, 7)
            root.setSpacing(7)
            root.addWidget(ico)
            root.addWidget(lbl)
            root.addWidget(self.combo, 1)
            root.addWidget(self.btn_apply)
            root.addWidget(self.btn_save)
            root.addWidget(self.btn_del)

        self.refresh_presets()

    def apply_surface_theme(
        self,
        is_dark: bool,
        bar_bg: str,
        ctrl_bg: str,
        border_color: str,
        text_color: str,
        accent_color: str,
        muted_color: str,
    ) -> None:
        """讓風格預設列隨宿主視窗切換淺色畫冊紙張或深色玄墨質感。"""
        hover_bg = "#2b2f36" if is_dark else "#e9e7e3"
        inv_fg = "#15171a" if is_dark else "#f5f4f2"
        self.setStyleSheet(
            f"QFrame#StylePresetBarFrame {{ background-color: {bar_bg}; border: 1px solid {border_color}; border-radius: 0px; }}"
            "QLabel { border: none; background: transparent; }"
        )
        self._lbl_title.setStyleSheet(f"font-size: 11px; font-weight: 500; letter-spacing: 0.6px; color: {muted_color};")
        self.combo.setStyleSheet(
            f"QComboBox {{ background-color: {ctrl_bg}; color: {text_color}; border: 1px solid {border_color}; "
            f"border-radius: 0px; padding: 2px 8px; font-size: 12px; }}"
            f"QComboBox:hover {{ border-color: {accent_color}; }}"
            f"QComboBox::drop-down {{ border: none; width: 20px; }}"
            f"QComboBox QAbstractItemView {{ background-color: {ctrl_bg}; color: {text_color}; "
            f"border: 1px solid {border_color}; selection-background-color: {hover_bg}; selection-color: {text_color}; outline: 0; }}"
        )
        self.btn_apply.setStyleSheet(
            f"QPushButton {{ background-color: {accent_color}; color: {inv_fg}; border: 1px solid {accent_color}; "
            f"border-radius: 0px; font-size: 11px; font-weight: 500; padding: 0 10px; }}"
            f"QPushButton:hover {{ background-color: {text_color}; color: {inv_fg}; border-color: {text_color}; }}"
        )
        self.btn_save.setStyleSheet(
            f"QPushButton {{ background-color: {ctrl_bg}; color: {text_color}; border: 1px solid {border_color}; "
            f"border-radius: 0px; font-size: 11px; font-weight: 500; padding: 0 9px; }}"
            f"QPushButton:hover {{ background-color: {hover_bg}; border-color: {accent_color}; }}"
        )
        self.btn_del.setStyleSheet(
            f"QPushButton {{ background-color: {ctrl_bg}; color: {muted_color}; border: 1px solid {border_color}; "
            f"border-radius: 0px; padding: 0; }}"
            f"QPushButton:hover {{ border-color: #9c6372; background-color: {hover_bg}; }}"
            f"QPushButton:disabled {{ opacity: 0.4; }}"
        )

    def refresh_presets(self, select_name: Optional[str] = None) -> None:
        prev_name = select_name
        if prev_name is None and 0 <= self.combo.currentIndex() < len(self._entries):
            prev_name = self._entries[self.combo.currentIndex()]["name"]

        self._entries = get_all_presets(self.main_app, self.tool_key)
        self.combo.blockSignals(True)
        self.combo.clear()
        sel_idx = 0
        for i, entry in enumerate(self._entries):
            is_custom = not entry["builtin"]
            tag = "[自訂] " if is_custom else ""
            self.combo.addItem(_make_swatch_icon(entry.get("swatch", "#f2f1ef"), is_custom), f"{tag}{entry['name']}")
            if prev_name and entry["name"] == prev_name:
                sel_idx = i
        if self._entries:
            self.combo.setCurrentIndex(sel_idx)
        self.combo.blockSignals(False)
        self._update_del_btn()

    def _render_preset_hover_preview(self, p: QPainter, rect: QRectF, idx: int, _elapsed: float) -> None:
        if not (0 <= idx < len(self._entries)):
            return
        entry = self._entries[idx]
        data = entry.get("data") if isinstance(entry.get("data"), dict) else {}
        bg = str(data.get("bg_color") or data.get("lyrics_bg") or entry.get("swatch") or "#f2f1ef")
        bd = str(data.get("border_color") or "#c2bfba")
        acc = str(data.get("accent_color") or data.get("lyrics_accent") or "#1c1d20")
        ink = str(data.get("text_color") or data.get("lyrics_color") or ("#f2efe8" if QColor(bg).lightness() < 128 else "#18181b"))
        mut = str(data.get("muted_color") or ("#9e9b93" if QColor(bg).lightness() < 128 else "#7a7772"))
        fstyle = str(data.get("frame_style") or "ed_gallery")
        cr = float(data.get("corner_radius", 0) or 0)
        bw = float(data.get("border_width", 1.0) or 1.0)

        fam = resolve_bundled_default_font()
        p.fillRect(rect, QColor(20, 22, 28, 240))
        p.setPen(QPen(QColor(186, 178, 166, 145), 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 4.0, 4.0)

        p.setFont(QFont(fam, 8, QFont.Bold))
        p.setPen(QColor("#b8b2a6"))
        p.drawText(QRectF(rect.x() + 10, rect.y() + 5, rect.width() - 20, 16), Qt.AlignLeft | Qt.AlignVCenter, f"風格預覽 · {entry['name']}")

        card_r = QRectF(rect.x() + 12, rect.y() + 26, rect.width() - 24, rect.height() - 36)
        draw_jp_card_frame(
            p,
            card_r,
            frame_style=fstyle,
            bg_color=bg,
            bg_alpha=248,
            border_color=bd,
            border_width=max(1.0, bw),
            corner_radius=min(12.0, cr),
            accent_color=acc,
            title_tag="PREVIEW",
            compact=True,
        )
        p.setFont(QFont(fam, 11, QFont.Bold))
        p.setPen(QColor(ink))
        p.drawText(QRectF(card_r.x() + 16, card_r.y() + 18, card_r.width() - 32, 22), Qt.AlignLeft | Qt.AlignVCenter, "YTSC Studio 風格示例")
        p.setFont(QFont(fam, 8))
        p.setPen(QColor(mut))
        p.drawText(QRectF(card_r.x() + 16, card_r.y() + 42, card_r.width() - 78, 18), Qt.AlignLeft | Qt.AlignVCenter, "紙感底色 · 框線與字色搭配")

        # 右下角 3 顆配色小色票（底色／邊框／強調色）
        for si, hex_c in enumerate((bg, bd, acc)):
            sx = card_r.right() - 48 + si * 13
            sy = card_r.bottom() - 16
            p.setPen(QPen(QColor(ink), 0.7))
            p.setBrush(QColor(hex_c))
            p.drawEllipse(QPointF(sx, sy), 4.2, 4.2)

    def _update_del_btn(self) -> None:
        idx = self.combo.currentIndex()
        is_custom = 0 <= idx < len(self._entries) and not self._entries[idx]["builtin"]
        self.btn_del.setEnabled(is_custom)

    def apply_selected(self) -> None:
        idx = self.combo.currentIndex()
        if not (0 <= idx < len(self._entries)):
            return
        entry = self._entries[idx]
        self.apply_fn(copy.deepcopy(entry["data"]))
        if self.main_app is not None and hasattr(self.main_app, "show_toast"):
            self.main_app.show_toast(f"已套用風格「{entry['name']}」")

    def save_current_as_preset(self) -> None:
        data = self.capture_fn()
        if not isinstance(data, dict) or not data:
            return
        name, ok = QInputDialog.getText(self, "另存自訂風格", "請輸入自訂風格名稱（例如：我的畫冊主題）：")
        if not ok or not name.strip():
            return
        clean = name.strip()
        if any(e["builtin"] and e["name"] == clean for e in self._entries):
            clean = f"{clean} (自訂)"
        swatch = (
            data.get("accent_color")
            or data.get("bg_color")
            or data.get("lyrics_accent")
            or (data.get("grad_stops")[0][1] if isinstance(data.get("grad_stops"), list) and data["grad_stops"] else None)
            or "#9c717a"
        )
        if save_custom_preset(self.main_app, self.tool_key, clean, data, swatch=str(swatch)):
            self.refresh_presets(select_name=clean)
            if self.main_app is not None and hasattr(self.main_app, "show_toast"):
                self.main_app.show_toast(f"已儲存自訂風格「{clean}」")

    def delete_selected(self) -> None:
        idx = self.combo.currentIndex()
        if not (0 <= idx < len(self._entries)):
            return
        entry = self._entries[idx]
        if entry["builtin"]:
            return
        reply = QMessageBox.question(
            self,
            "刪除自訂風格",
            f"確定要刪除自訂風格「{entry['name']}」嗎？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply == QMessageBox.Yes:
            if delete_custom_preset(self.main_app, self.tool_key, entry["name"]):
                self.refresh_presets()
                if self.main_app is not None and hasattr(self.main_app, "show_toast"):
                    self.main_app.show_toast(f"已刪除風格「{entry['name']}」")


# ==========================================================
# 共用下拉選單「滑鼠懸停即時預覽浮窗」（風格預設／展框版型／活動方式／配色方案通用）
# ==========================================================
class ComboHoverPreviewPopup(QWidget):
    """通用無焦點懸停預覽浮窗（支援靜態視覺預覽與 60 FPS 即時動畫預覽）。"""

    def __init__(
        self,
        render_fn: Callable[[QPainter, QRectF, int, float], None],
        size: Tuple[int, int] = (272, 118),
        animate_fps: int = 0,
    ):
        super().__init__(None)
        self._render_fn = render_fn
        self._animate_fps = max(0, int(animate_fps or 0))
        self._current_index: int = -1
        self._started_mono: float = time.monotonic()

        self.setProperty("_ytsc_skip_theme", True)
        self.setWindowFlags(Qt.ToolTip | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.resize(int(size[0]), int(size[1]))

        self._timer: Optional[QTimer] = None
        if self._animate_fps > 0:
            self._timer = QTimer(self)
            self._timer.timeout.connect(self._on_tick)

    def show_for_index(self, index: int, anchor: QWidget) -> None:
        if index < 0:
            return
        if index != self._current_index:
            self._current_index = index
            self._started_mono = time.monotonic()
        self._position_near(anchor)
        self.show()
        self.raise_()
        if self._timer is not None and not self._timer.isActive():
            self._timer.start(max(16, int(1000 / self._animate_fps)))
        self.update()

    def _position_near(self, anchor: QWidget) -> None:
        if anchor is None:
            return
        try:
            g_tl = anchor.mapToGlobal(QPoint(0, 0))
            aw, ah = anchor.width(), anchor.height()
        except RuntimeError:
            return
        pw, ph = self.width(), self.height()
        x = g_tl.x() + aw + 10
        y = g_tl.y() + (ah - ph) // 2

        scr = QApplication.screenAt(g_tl) or QApplication.primaryScreen()
        if scr is not None:
            sg = scr.availableGeometry()
            if x + pw > sg.right() - 8:
                x = g_tl.x() - pw - 10
            if x < sg.left() + 8:
                x = max(sg.left() + 8, min(sg.right() - pw - 8, g_tl.x()))
                y = g_tl.y() - ph - 8
            y = max(sg.top() + 8, min(sg.bottom() - ph - 8, y))
        self.move(int(x), int(y))

    def hide_preview(self) -> None:
        if self._timer is not None:
            self._timer.stop()
        if self.isVisible():
            self.hide()

    def _on_tick(self) -> None:
        if not self.isVisible():
            if self._timer is not None:
                self._timer.stop()
            return
        self.update()

    def paintEvent(self, _event) -> None:
        if self._current_index < 0:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        elapsed = max(0.0, time.monotonic() - self._started_mono)
        try:
            self._render_fn(p, QRectF(3.0, 3.0, self.width() - 6.0, self.height() - 6.0), self._current_index, elapsed)
        except Exception:
            pass
        p.end()


class _ComboHoverPreviewFilter(QObject):
    """監聽 QComboBox 懸停與展開選項高亮事件，移到選項上即刻浮出預覽。"""

    def __init__(
        self,
        combo: QComboBox,
        render_fn: Callable[[QPainter, QRectF, int, float], None],
        size: Tuple[int, int] = (272, 118),
        animate_fps: int = 0,
    ):
        super().__init__(combo)
        self._combo = combo
        self._popup = ComboHoverPreviewPopup(render_fn=render_fn, size=size, animate_fps=animate_fps)
        self._pending: Optional[Tuple[int, QWidget]] = None
        self._delay_timer = QTimer(self)
        self._delay_timer.setSingleShot(True)
        self._delay_timer.timeout.connect(self._show_pending)

        combo.installEventFilter(self)
        view = combo.view()
        if view is not None:
            view.installEventFilter(self)
            vp = view.viewport()
            if vp is not None:
                vp.installEventFilter(self)
        combo.highlighted.connect(self._on_highlighted)
        combo.destroyed.connect(self._cleanup)

    def _schedule(self, idx: int, anchor: QWidget, delay_ms: int) -> None:
        if idx < 0:
            return
        self._pending = (idx, anchor)
        if self._popup.isVisible() or delay_ms <= 0:
            self._delay_timer.stop()
            self._popup.show_for_index(idx, anchor)
        else:
            self._delay_timer.start(delay_ms)

    def _show_pending(self) -> None:
        if not self._pending:
            return
        idx, anchor = self._pending
        try:
            view = self._combo.view()
            if not (self._combo.underMouse() or (view is not None and view.isVisible())):
                self._pending = None
                return
            self._popup.show_for_index(idx, anchor)
        except RuntimeError:
            self._pending = None

    def _cancel(self) -> None:
        self._delay_timer.stop()
        self._pending = None
        try:
            self._popup.hide_preview()
        except RuntimeError:
            pass

    def _cleanup(self) -> None:
        self._cancel()
        try:
            self._popup.close()
        except RuntimeError:
            pass

    def _on_highlighted(self, index: int) -> None:
        if index < 0:
            return
        view = self._combo.view()
        anchor = view if (view is not None and view.isVisible()) else self._combo
        self._schedule(index, anchor, delay_ms=110)

    def eventFilter(self, obj, event) -> bool:
        et = event.type()
        if obj is self._combo:
            if et == QEvent.Enter:
                idx = self._combo.currentIndex()
                if idx >= 0:
                    self._schedule(idx, self._combo, delay_ms=420)
            elif et == QEvent.Leave:
                view = self._combo.view()
                if view is None or not view.isVisible():
                    self._cancel()
            elif et in (QEvent.Hide, QEvent.Close):
                self._cancel()
        else:
            if et in (QEvent.Hide, QEvent.Close):
                self._cancel()
            elif et == QEvent.Leave:
                if not self._combo.underMouse():
                    self._cancel()
        return False


def attach_combo_hover_preview(
    combo: QComboBox,
    render_fn: Callable[[QPainter, QRectF, int, float], None],
    size: Tuple[int, int] = (272, 118),
    animate_fps: int = 0,
) -> _ComboHoverPreviewFilter:
    """為任意 QComboBox 掛載滑鼠懸停／展開選項即時預覽浮窗。"""
    helper = _ComboHoverPreviewFilter(combo, render_fn=render_fn, size=size, animate_fps=animate_fps)
    combo._ytsc_hover_preview = helper
    return helper


def attach_frame_style_hover_preview(
    combo: QComboBox,
    get_colors_fn: Optional[Callable[[], dict]] = None,
) -> _ComboHoverPreviewFilter:
    """為展框版型 (FRAME_STYLE_OPTIONS) 下拉選單掛載即時展框樣式預覽浮窗。"""
    if not (combo.toolTip() or "").strip():
        combo.setToolTip("滑鼠停在此處或展開選項上即可即時預覽各展框版型外觀")

    def _render(p: QPainter, rect: QRectF, idx: int, _elapsed: float) -> None:
        code = str(combo.itemData(idx) or "ed_gallery")
        label = str(combo.itemText(idx) or code)
        cols = get_colors_fn() if callable(get_colors_fn) else {}
        bg = str(cols.get("bg_color") or "#f2f1ef")
        bd = str(cols.get("border_color") or "#c2bfba")
        acc = str(cols.get("accent_color") or "#34597d")
        ink = str(cols.get("text_color") or ("#f2efe8" if QColor(bg).lightness() < 128 else "#18181b"))
        mut = str(cols.get("muted_color") or ("#9e9b93" if QColor(bg).lightness() < 128 else "#7a7772"))
        fam = resolve_bundled_default_font()

        p.fillRect(rect, QColor(20, 22, 28, 240))
        p.setPen(QPen(QColor(186, 178, 166, 145), 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 4.0, 4.0)

        p.setFont(QFont(fam, 8, QFont.Bold))
        p.setPen(QColor("#b8b2a6"))
        p.drawText(QRectF(rect.x() + 10, rect.y() + 5, rect.width() - 20, 16), Qt.AlignLeft | Qt.AlignVCenter, f"展框預覽 · {label}")

        card_r = QRectF(rect.x() + 14, rect.y() + 26, rect.width() - 28, rect.height() - 36)
        draw_jp_card_frame(
            p,
            card_r,
            frame_style=code,
            bg_color=bg,
            bg_alpha=248,
            border_color=bd,
            border_width=1.2,
            corner_radius=8.0 if code == "classic" else 0.0,
            accent_color=acc,
            title_tag="EXHIBITION",
            compact=True,
        )
        p.setFont(QFont(fam, 11, QFont.Bold))
        p.setPen(QColor(ink))
        p.drawText(QRectF(card_r.x() + 18, card_r.y() + 18, card_r.width() - 36, 22), Qt.AlignLeft | Qt.AlignVCenter, "展框外框與排版預覽")
        p.setFont(QFont(fam, 8))
        p.setPen(QColor(mut))
        p.drawText(QRectF(card_r.x() + 18, card_r.y() + 42, card_r.width() - 36, 18), Qt.AlignLeft | Qt.AlignVCenter, "點選即可立即套用至 OBS 浮窗")

    return attach_combo_hover_preview(combo, render_fn=_render, size=(276, 122), animate_fps=0)
