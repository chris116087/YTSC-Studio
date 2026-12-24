"""
歌回下播「本場歌單海報圖」生成引擎與預覽匯出視窗。
專為 X (Twitter) / YouTube 社群貼文設計：支援單欄／多曲雙欄自動排布、
可即時修改標題與結語、多款低飽和莫蘭迪演唱會色系、一鍵複製圖片與儲存 PNG。
"""
from datetime import datetime
import math
from typing import Dict, List, Optional

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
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
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
)

from icons import get_duotone_icon, get_duotone_pixmap
from theme import (
    BG_BASE,
    BG_CRUST,
    BORDER_SUBTLE,
    PURPLE_BTN_STYLE,
    SUCCESS_BTN_STYLE,
    TEXT_PRIMARY,
)
from ui_animations import flash_button_success
from utils import get_cached_bg


POSTER_THEMES: Dict[str, dict] = {
    "starlight": {
        "label": "星夜藍紫",
        "accent": "#b5a0e8",
        "accent2": "#8eb3f2",
        "glow1": QColor(145, 130, 220, 44),
        "glow2": QColor(115, 160, 235, 34),
        "icon_tone": "purple",
    },
    "sakura": {
        "label": "暮色櫻粉",
        "accent": "#e5a3b8",
        "accent2": "#c9a7e6",
        "glow1": QColor(225, 145, 175, 42),
        "glow2": QColor(180, 140, 215, 32),
        "icon_tone": "rose",
    },
    "mint": {
        "label": "清泉翠霧",
        "accent": "#8fd4ae",
        "accent2": "#8dc8e6",
        "glow1": QColor(125, 200, 165, 40),
        "glow2": QColor(115, 185, 220, 32),
        "icon_tone": "green",
    },
    "champagne": {
        "label": "暖陽香檳",
        "accent": "#e8cf94",
        "accent2": "#e2a98b",
        "glow1": QColor(225, 195, 130, 40),
        "glow2": QColor(215, 155, 125, 30),
        "icon_tone": "amber",
    },
}


def _fmt_offset_clock(sec: int) -> str:
    sec = max(0, int(sec or 0))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"


def render_karaoke_setlist_poster(
    entries: List[dict],
    stream_title: str = "",
    date_str: str = "",
    footer_note: str = "感謝今天一起聽歌的大家，下次直播見。",
    thumb_path: str = "",
    theme_key: str = "starlight",
) -> QPixmap:
    """繪製高解析（寬 1080px）歌回歌單海報圖 QPixmap"""
    th = POSTER_THEMES.get(theme_key, POSTER_THEMES["starlight"])
    accent = QColor(th["accent"])
    accent2 = QColor(th["accent2"])

    entries = list(entries or [])
    n = len(entries)
    two_col = n > 12
    row_h = 54 if not two_col else 50
    rows_per_col = math.ceil(n / 2) if two_col else max(1, n)

    w = 1080
    header_h = 186
    list_pad_y = 26
    list_box_h = max(120, rows_per_col * row_h + list_pad_y * 2 + 34)
    footer_h = 68
    outer_pad = 36
    h = outer_pad * 2 + header_h + 18 + list_box_h + footer_h

    pix = QPixmap(w, h)
    pix.fill(QColor("#0e111b"))

    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)

    # 1. 背景漸層與低飽和環境柔光
    bg_grad = QLinearGradient(0, 0, w, h)
    bg_grad.setColorAt(0.0, QColor("#121624"))
    bg_grad.setColorAt(0.5, QColor("#0f121d"))
    bg_grad.setColorAt(1.0, QColor("#151929"))
    p.fillRect(0, 0, w, h, bg_grad)

    g1 = QRadialGradient(QPointF(w * 0.18, h * 0.12), w * 0.48)
    g1.setColorAt(0.0, th["glow1"])
    g1.setColorAt(1.0, QColor(0, 0, 0, 0))
    p.fillRect(0, 0, w, h, g1)

    g2 = QRadialGradient(QPointF(w * 0.85, h * 0.84), w * 0.45)
    g2.setColorAt(0.0, th["glow2"])
    g2.setColorAt(1.0, QColor(0, 0, 0, 0))
    p.fillRect(0, 0, w, h, g2)

    # 2. 外框玻璃主卡
    frame_rect = QRectF(outer_pad, outer_pad, w - outer_pad * 2, h - outer_pad * 2)
    p.setPen(QPen(QColor(255, 255, 255, 28), 1.3))
    p.setBrush(QColor(20, 24, 38, 175))
    p.drawRoundedRect(frame_rect, 22, 22)

    # 頂部細漸層高光條
    top_bar = QLinearGradient(frame_rect.left() + 36, 0, frame_rect.right() - 36, 0)
    top_bar.setColorAt(0.0, QColor(accent.red(), accent.green(), accent.blue(), 0))
    top_bar.setColorAt(0.3, accent)
    top_bar.setColorAt(0.7, accent2)
    top_bar.setColorAt(1.0, QColor(accent2.red(), accent2.green(), accent2.blue(), 0))
    p.setPen(Qt.NoPen)
    p.setBrush(top_bar)
    p.drawRoundedRect(QRectF(frame_rect.left() + 36, frame_rect.top() + 1, frame_rect.width() - 72, 3), 1.5, 1.5)

    # 3. Header 區（縮圖／音樂徽章 + 標題 + 日期與首數）
    hx = frame_rect.left() + 34
    hy = frame_rect.top() + 32

    thumb_rect = QRectF(hx, hy, 188, 110)
    thumb_pix = get_cached_bg(thumb_path, 376, 220) if thumb_path else None
    if thumb_pix and not thumb_pix.isNull():
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(thumb_rect, 14, 14)
        p.setClipPath(clip)
        p.drawPixmap(thumb_rect.toRect(), thumb_pix)
        p.restore()
        p.setPen(QPen(QColor(255, 255, 255, 42), 1.2))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(thumb_rect, 14, 14)
    else:
        p.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), 90), 1.2))
        p.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 24))
        p.drawRoundedRect(thumb_rect, 14, 14)
        ic_pix = get_duotone_pixmap("music", 42, th["icon_tone"])
        p.drawPixmap(int(thumb_rect.center().x() - 21), int(thumb_rect.center().y() - 27), ic_pix)
        p.setFont(QFont("Microsoft JhengHei UI", 10, QFont.Bold))
        p.setPen(accent)
        p.drawText(
            QRectF(thumb_rect.left(), thumb_rect.bottom() - 32, thumb_rect.width(), 22),
            Qt.AlignCenter,
            "LIVE SETLIST",
        )

    tx = thumb_rect.right() + 26
    tw = frame_rect.right() - 34 - tx

    # 小徽章
    badge_rect = QRectF(tx, hy, 252, 26)
    p.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), 110), 1.0))
    p.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 30))
    p.drawRoundedRect(badge_rect, 13, 13)
    p.setFont(QFont("Microsoft JhengHei UI", 9, QFont.Bold))
    p.setPen(QColor(accent).lighter(120))
    p.drawText(badge_rect, Qt.AlignCenter, "SINGING STREAM · 本場歌單")

    # 動態縮放雙行標題（避免長標題裁切）
    title_str = (stream_title or "").strip() or "今日歌回直播歌單"
    t_pt = 16 if len(title_str) > 26 else (19 if len(title_str) > 16 else 22)
    p.setFont(QFont("Microsoft JhengHei UI", t_pt, QFont.Bold))
    p.setPen(QColor("#f2f6ff"))
    p.drawText(QRectF(tx, hy + 34, tw, 64), Qt.AlignLeft | Qt.AlignVCenter | Qt.TextWordWrap, title_str)

    # 日期與總曲數
    d_str = (date_str or "").strip() or datetime.now().strftime("%Y-%m-%d")
    meta_str = f"{d_str}   ·   本場共演唱 {n} 首曲目"
    p.setFont(QFont("Microsoft JhengHei UI", 11))
    p.setPen(QColor("#9aa8c4"))
    p.drawText(QRectF(tx, hy + 100, tw, 24), Qt.AlignLeft | Qt.AlignVCenter, meta_str)

    # 4. 歌單主容器
    list_top = frame_rect.top() + header_h
    list_rect = QRectF(frame_rect.left() + 34, list_top, frame_rect.width() - 68, list_box_h)
    p.setPen(QPen(QColor(255, 255, 255, 20), 1.0))
    p.setBrush(QColor(13, 16, 26, 205))
    p.drawRoundedRect(list_rect, 16, 16)

    # 歌單欄標頭
    lh_y = list_rect.top() + 14
    p.setFont(QFont("Microsoft JhengHei UI", 11, QFont.Bold))
    p.setPen(QColor("#dce5f8"))
    p.drawText(QRectF(list_rect.left() + 22, lh_y, 200, 24), Qt.AlignLeft | Qt.AlignVCenter, "TRACKLIST")
    p.setFont(QFont("Consolas", 10, QFont.Bold))
    p.setPen(accent)
    p.drawText(QRectF(list_rect.right() - 180, lh_y, 158, 24), Qt.AlignRight | Qt.AlignVCenter, f"{n:02d} SONGS")

    div_y = lh_y + 30
    p.setPen(QPen(QColor(255, 255, 255, 20), 1.0))
    p.drawLine(QPointF(list_rect.left() + 20, div_y), QPointF(list_rect.right() - 20, div_y))

    if not entries:
        p.setFont(QFont("Microsoft JhengHei UI", 13))
        p.setPen(QColor("#7886a3"))
        p.drawText(QRectF(list_rect.left(), div_y + 10, list_rect.width(), list_rect.bottom() - div_y - 20), Qt.AlignCenter, "本場尚未記錄演唱曲目")
    else:
        col_gap = 20.0
        inner_l = list_rect.left() + 18
        inner_w = list_rect.width() - 36
        col_w = (inner_w - col_gap) * 0.5 if two_col else inner_w
        start_y = div_y + 14

        f_num = QFont("Consolas", 11 if not two_col else 10, QFont.Bold)
        f_song = QFont("Microsoft JhengHei UI", 12 if not two_col else 11, QFont.Bold)
        f_art = QFont("Microsoft JhengHei UI", 10 if not two_col else 9)
        f_ts = QFont("Consolas", 10 if not two_col else 9)
        f_key = QFont("Microsoft JhengHei UI", 8, QFont.Bold)

        for idx, e in enumerate(entries):
            num = idx + 1
            if two_col:
                c_idx = 0 if idx < rows_per_col else 1
                r_idx = idx if idx < rows_per_col else (idx - rows_per_col)
            else:
                c_idx = 0
                r_idx = idx

            rx = inner_l + c_idx * (col_w + col_gap)
            ry = start_y + r_idx * row_h
            rr = QRectF(rx, ry, col_w, row_h - 6)

            # 偶數行淡色條紋，視覺節奏舒服不雜亂
            if r_idx % 2 == 0:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(255, 255, 255, 9))
                p.drawRoundedRect(rr, 9, 9)

            # 編號
            p.setFont(f_num)
            p.setPen(accent)
            p.drawText(QRectF(rx + 14, ry, 34, row_h - 6), Qt.AlignLeft | Qt.AlignVCenter, f"{num:02d}")

            # 右側時間戳與 Key 標籤
            ts_str = _fmt_offset_clock(e.get("stream_offset_sec", 0))
            p.setFont(f_ts)
            p.setPen(QColor("#7e8dab"))
            ts_w = 62.0
            p.drawText(QRectF(rx + col_w - ts_w - 14, ry, ts_w, row_h - 6), Qt.AlignRight | Qt.AlignVCenter, ts_str)

            right_reserved = ts_w + 22.0
            pitch = int(e.get("pitch_semitones", 0) or 0)
            if pitch != 0:
                k_txt = f"{pitch:+d}K"
                k_w = 38.0
                k_rect = QRectF(rx + col_w - right_reserved - k_w, ry + (row_h - 6 - 20) * 0.5, k_w, 20)
                p.setPen(QPen(QColor(accent2.red(), accent2.green(), accent2.blue(), 110), 1.0))
                p.setBrush(QColor(accent2.red(), accent2.green(), accent2.blue(), 26))
                p.drawRoundedRect(k_rect, 6, 6)
                p.setFont(f_key)
                p.setPen(QColor("#e5eeff"))
                p.drawText(k_rect, Qt.AlignCenter, k_txt)
                right_reserved += k_w + 10.0

            # 歌名 + 原唱
            text_x = rx + 52
            text_w = max(80.0, col_w - 52 - right_reserved)
            title_val = (e.get("title") or "未命名").strip()
            art_val = (e.get("artist") or "").strip()

            p.setFont(f_song)
            sfm = QFontMetrics(f_song)
            if art_val:
                elided_t = sfm.elidedText(title_val, Qt.ElideRight, int(text_w))
                p.setPen(QColor("#eff4ff"))
                p.drawText(QRectF(text_x, ry + 4, text_w, 22), Qt.AlignLeft | Qt.AlignVCenter, elided_t)
                p.setFont(f_art)
                afm = QFontMetrics(f_art)
                elided_a = afm.elidedText(art_val, Qt.ElideRight, int(text_w))
                p.setPen(QColor("#8e9cb8"))
                p.drawText(QRectF(text_x, ry + 25, text_w, 18), Qt.AlignLeft | Qt.AlignVCenter, elided_a)
            else:
                elided_t = sfm.elidedText(title_val, Qt.ElideRight, int(text_w))
                p.setPen(QColor("#eff4ff"))
                p.drawText(QRectF(text_x, ry, text_w, row_h - 6), Qt.AlignLeft | Qt.AlignVCenter, elided_t)

    # 5. Footer 結語與品牌水印
    fy = list_rect.bottom() + 18
    p.setFont(QFont("Microsoft JhengHei UI", 11))
    p.setPen(QColor("#9aa8c4"))
    p.drawText(QRectF(frame_rect.left() + 36, fy, frame_rect.width() - 220, 28), Qt.AlignLeft | Qt.AlignVCenter, footer_note or "")

    p.setFont(QFont("Microsoft JhengHei UI", 10, QFont.Bold))
    p.setPen(QColor("#697691"))
    p.drawText(QRectF(frame_rect.right() - 180, fy, 144, 28), Qt.AlignRight | Qt.AlignVCenter, "YTSC Studio")

    p.end()
    return pix


class KaraokeSetlistPosterDialog(QDialog):
    """歌回歌單海報即時預覽、客製標題／色系與一鍵複製／儲存 PNG 對話框"""

    def __init__(
        self,
        entries: List[dict],
        stream_title: str = "",
        thumb_path: str = "",
        parent=None,
    ):
        super().__init__(parent)
        self.entries = list(entries or [])
        self.thumb_path = thumb_path or ""
        self._pixmap: Optional[QPixmap] = None

        self.setWindowTitle("[設定] 歌回歌單海報預覽與匯出")
        self.resize(780, 760)
        self.setStyleSheet(f"QDialog {{ background-color: {BG_BASE}; color: {TEXT_PRIMARY}; }}")

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        # 控制列：標題 / 結語 / 色系
        ctrl1 = QHBoxLayout()
        ctrl1.setSpacing(8)
        ctrl1.addWidget(QLabel("海報標題："))
        self.title_in = QLineEdit(stream_title or "今日歌回直播歌單")
        self.title_in.setFixedHeight(32)
        self.title_in.textChanged.connect(self.refresh_preview)
        ctrl1.addWidget(self.title_in, 1)

        ctrl1.addWidget(QLabel("色系："))
        self.theme_cmb = QComboBox()
        for k, v in POSTER_THEMES.items():
            self.theme_cmb.addItem(v["label"], k)
        self.theme_cmb.setFixedHeight(32)
        self.theme_cmb.setFixedWidth(116)
        self.theme_cmb.currentIndexChanged.connect(self.refresh_preview)
        ctrl1.addWidget(self.theme_cmb)
        root.addLayout(ctrl1)

        ctrl2 = QHBoxLayout()
        ctrl2.setSpacing(8)
        ctrl2.addWidget(QLabel("底部結語："))
        self.footer_in = QLineEdit("感謝今天一起聽歌的大家，下次直播見。")
        self.footer_in.setFixedHeight(30)
        self.footer_in.textChanged.connect(self.refresh_preview)
        ctrl2.addWidget(self.footer_in, 1)
        root.addLayout(ctrl2)

        # 海報捲動預覽區（自動貼合視窗寬度，絕無橫向拉軌）
        self._preview_scroll = QScrollArea()
        self._preview_scroll.setWidgetResizable(True)
        self._preview_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._preview_scroll.setStyleSheet(
            f"QScrollArea {{ background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; border-radius: 10px; }}"
        )
        self.preview_lbl = QLabel()
        self.preview_lbl.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.preview_lbl.setStyleSheet("background: transparent; padding: 12px;")
        self._preview_scroll.setWidget(self.preview_lbl)
        root.addWidget(self._preview_scroll, 1)

        # 底部動作列
        btns = QHBoxLayout()
        btns.setSpacing(8)
        btns.addStretch()

        self.btn_copy = QPushButton(" 複製海報到剪貼簿")
        self.btn_copy.setIcon(get_duotone_icon("copy", 14, "purple"))
        self.btn_copy.setFixedHeight(36)
        self.btn_copy.setCursor(Qt.PointingHandCursor)
        self.btn_copy.setStyleSheet(PURPLE_BTN_STYLE)
        self.btn_copy.clicked.connect(self._copy_to_clipboard)

        self.btn_save = QPushButton(" 儲存 PNG 圖檔")
        self.btn_save.setIcon(get_duotone_icon("download", 14, "green"))
        self.btn_save.setFixedHeight(36)
        self.btn_save.setCursor(Qt.PointingHandCursor)
        self.btn_save.setStyleSheet(SUCCESS_BTN_STYLE)
        self.btn_save.clicked.connect(self._save_png)

        btn_close = QPushButton("關閉")
        btn_close.setFixedHeight(36)
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.clicked.connect(self.accept)

        btns.addWidget(self.btn_copy)
        btns.addWidget(self.btn_save)
        btns.addWidget(btn_close)
        root.addLayout(btns)

        self.refresh_preview()

    def _update_preview_pixmap(self) -> None:
        if self._pixmap is None:
            return
        vp_w = self._preview_scroll.viewport().width() if hasattr(self, "_preview_scroll") else 710
        target_w = max(320, min(900, (vp_w - 32) if vp_w > 120 else 710))
        scaled = self._pixmap.scaledToWidth(target_w, Qt.SmoothTransformation)
        self.preview_lbl.setPixmap(scaled)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_preview_pixmap()

    def refresh_preview(self) -> None:
        self._pixmap = render_karaoke_setlist_poster(
            entries=self.entries,
            stream_title=self.title_in.text().strip(),
            footer_note=self.footer_in.text().strip(),
            thumb_path=self.thumb_path,
            theme_key=self.theme_cmb.currentData() or "starlight",
        )
        self._update_preview_pixmap()

    def _copy_to_clipboard(self) -> None:
        if self._pixmap is None:
            return
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setPixmap(self._pixmap)
        flash_button_success(self.btn_copy, " 已複製圖片", duration_ms=1400)

    def _save_png(self) -> None:
        if self._pixmap is None:
            return
        default_name = f"setlist_{datetime.now().strftime('%Y%m%d_%H%M')}.png"
        fp, _ = QFileDialog.getSaveFileName(self, "儲存歌回歌單海報", default_name, "PNG Image (*.png)")
        if fp:
            self._pixmap.save(fp, "PNG")
            flash_button_success(self.btn_save, " 已儲存 PNG", duration_ms=1500)
