"""
歌回與歌詞控制台（嵌入 YTSC Studio 左側邊欄「歌回控制台」分頁）。
整合：內建歌曲庫、YouTube 伴奏連結一鍵匯入、本機拖放匯入、即時 ±6 半音升降 Key、
毫秒級歌詞對拍微調、手動打拍錄製 LRC、待唱排程、本場歌單與 YT 時間軸一鍵複製、
以及兩組獨立 OBS 透明視窗控制與外觀設定。
"""
import os
import random
import re
import threading
import time
import weakref
from typing import Dict, List, Optional

from PyQt5.QtCore import QEvent, QObject, QPoint, QRectF, QSize, Qt, QTimer, QUrl, pyqtSignal
from PyQt5.QtGui import (
    QColor,
    QCursor,
    QDesktopServices,
    QFont,
    QFontDatabase,
    QFontMetrics,
    QIcon,
    QPainter,
    QPen,
    QPixmap,
    QTextCursor,
)
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QStyle,
    QStyledItemDelegate,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from icons import get_duotone_icon, get_duotone_pixmap
from preset_styles import StylePresetBar
from karaoke_ai_lrc import (
    AILrcGenerateWorker,
    CudaRuntimeInstallWorker,
    is_ai_lrc_available,
    is_cuda_gpu_present,
    is_cuda_runtime_ready,
    strip_lrc_timestamps_to_plain,
)
from karaoke_ai_vocal import (
    AIVocalSeparationWorker,
    find_cached_instrumental,
    is_ai_vocal_available,
    is_model_downloaded,
)
from karaoke_audio import KaraokeAudioEngine, list_output_devices
from karaoke_db import (
    AutoLyricsFetchWorker,
    DEFAULT_SONG_TAGS,
    KARAOKE_AUDIO_DIR,
    KaraokeDatabase,
    YouTubeBackingImportWorker,
    convert_lrc_to_ab_ranges,
    export_lrc,
    format_ms_clock,
    format_ms_range_tag,
    format_ms_to_lrc_tag,
    format_songbook_html,
    format_songbook_text,
    format_youtube_setlist_timestamps,
    parse_lrc,
    parse_lrc_for_recording,
)
from karaoke_overlays import (
    DEFAULT_KARAOKE_OVERLAY_CFG,
    INLINE_WORD_FX_ATMO_SPECS,
    INLINE_WORD_FX_CODES,
    INLINE_WORD_FX_TYPO_SPECS,
    LYRICS_ANIM_MODES,
    LYRICS_ENTER_ANIM_LABELS,
    LYRICS_EXIT_ANIM_LABELS,
    LYRICS_EXIT_ANIM_MODES,
    LyricsAnimPreviewPopup,
    OBSLyricsWindow,
    OBSSetlistWindow,
    get_karaoke_cfg,
    has_inline_fx,
    register_custom_font,
    resolve_fx_codes,
    strip_inline_fx,
)
from karaoke_poster import KaraokeSetlistPosterDialog
from theme import (
    ACCENT_BLUE,
    ACCENT_CYAN,
    ACCENT_GREEN,
    ACCENT_PURPLE,
    ACCENT_RED,
    ACCENT_YELLOW,
    AMBER_BTN_STYLE,
    BG_BASE,
    BG_CRUST,
    BG_ELEVATED,
    BG_MANTLE,
    BORDER_SUBTLE,
    CYAN_BTN_STYLE,
    DANGER_BTN_STYLE,
    MAIN_STYLESHEET,
    PRIMARY_BTN_STYLE,
    PURPLE_BTN_STYLE,
    STOP_BTN_STYLE,
    SUCCESS_BTN_STYLE,
    TEXT_MUTED,
    TEXT_PRIMARY,
)

BG_SURFACE = BG_MANTLE
from ui_animations import flash_button_success
from widgets_common import LabeledSliderWidget, NoFocusItemDelegate


def _make_swatch_icon(hex_color: str) -> QIcon:
    pix = QPixmap(14, 14)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(QPen(QColor(255, 255, 255, 75), 1.0))
    p.setBrush(QColor(hex_color))
    p.drawRoundedRect(1, 1, 12, 12, 4, 4)
    p.end()
    return QIcon(pix)


def _style_swatch_btn(btn: QPushButton, hex_color: str) -> None:
    btn.setIcon(_make_swatch_icon(hex_color))
    btn.setIconSize(QSize(14, 14))
    btn.setToolTip(f"目前色碼：{hex_color.upper()}")
    btn.setStyleSheet(
        f"QPushButton {{ background-color: {BG_CRUST}; color: {TEXT_PRIMARY}; "
        f"border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; font-size: 12px; font-weight: bold; padding: 0 8px; }}"
        f"QPushButton:hover {{ border-color: {ACCENT_BLUE}; background-color: {BG_MANTLE}; }}"
    )


def _make_card_box(icon_name: str, tone: str, title: str, accent_hex: str):
    card = QFrame()
    card.setStyleSheet(
        f"QFrame {{ background-color: {BG_SURFACE}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; }}"
        "QLabel { border: none; background: transparent; }"
        "QCheckBox { border: none; background: transparent; }"
    )
    v = QVBoxLayout(card)
    v.setContentsMargins(14, 12, 14, 12)
    v.setSpacing(8)
    hdr = QHBoxLayout()
    hdr.setSpacing(7)
    ic = QLabel()
    ic.setPixmap(get_duotone_pixmap(icon_name, 16, tone))
    lbl = QLabel(title)
    lbl.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {accent_hex};")
    hdr.addWidget(ic)
    hdr.addWidget(lbl)
    hdr.addStretch()
    v.addLayout(hdr)
    return card, v, hdr


# ==========================================
# 匯入歌曲極簡對話框（YouTube 伴奏連結 / 本機檔）
# ==========================================
class ImportSongDialog(QDialog):
    """兩分頁極簡匯入：1) 貼 YouTube 伴奏連結一鍵抓進曲庫  2) 選本機伴奏＋歌詞檔"""

    song_imported = pyqtSignal(int)

    def __init__(self, db: KaraokeDatabase, parent=None):
        super().__init__(parent)
        self.db = db
        self._yt_worker: Optional[YouTubeBackingImportWorker] = None
        self._lyrics_worker: Optional[AutoLyricsFetchWorker] = None
        self.setWindowTitle("[設定] 匯入歌曲至內建曲庫")
        self.setMinimumWidth(520)
        self.setStyleSheet(
            f"QDialog {{ background-color: {BG_BASE}; color: {TEXT_PRIMARY}; }}"
            "QLabel { background: transparent; }"
        )
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        tabs = QTabWidget()
        tabs.setStyleSheet(
            f"QTabWidget::pane {{ border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; "
            f"background-color: {BG_SURFACE}; padding: 12px; }}"
            f"QTabBar::tab {{ background-color: {BG_MANTLE}; color: {TEXT_MUTED}; padding: 8px 16px; "
            f"border-top-left-radius: 8px; border-top-right-radius: 8px; margin-right: 4px; font-weight: bold; }}"
            f"QTabBar::tab:selected {{ background-color: {BG_SURFACE}; color: {TEXT_PRIMARY}; "
            f"border-top: 2px solid {ACCENT_PURPLE}; }}"
        )

        # --- Tab 1: YouTube 伴奏連結一鍵匯入 ---
        yt_page = QWidget()
        yt_v = QVBoxLayout(yt_page)
        yt_v.setSpacing(10)

        lbl_yt_desc = QLabel("貼上 YouTube 伴奏（Off Vocal / Karaoke）連結，系統會自動下載轉檔進本機曲庫並從網頁爬取純文字歌詞。")
        lbl_yt_desc.setWordWrap(True)
        lbl_yt_desc.setStyleSheet(f"font-size: 12px; color: {TEXT_MUTED};")
        yt_v.addWidget(lbl_yt_desc)

        self.yt_url_input = QLineEdit()
        self.yt_url_input.setPlaceholderText("https://www.youtube.com/watch?v=... 或 youtu.be/...")
        self.yt_url_input.setFixedHeight(36)
        yt_v.addWidget(self.yt_url_input)

        meta_row = QHBoxLayout()
        meta_row.setSpacing(8)
        self.yt_title_input = QLineEdit()
        self.yt_title_input.setPlaceholderText("歌名（留空自動從影片標題辨識）")
        self.yt_title_input.setFixedHeight(34)
        self.yt_artist_input = QLineEdit()
        self.yt_artist_input.setPlaceholderText("原唱（選填，有助精準找歌詞）")
        self.yt_artist_input.setFixedHeight(34)
        meta_row.addWidget(self.yt_title_input, 3)
        meta_row.addWidget(self.yt_artist_input, 2)
        yt_v.addLayout(meta_row)

        tag_row = QHBoxLayout()
        tag_row.setSpacing(8)
        lbl_tag = QLabel("分類標籤：")
        lbl_tag.setStyleSheet(f"font-size: 12px; color: {TEXT_MUTED};")
        self.yt_tag_combo = QComboBox()
        self.yt_tag_combo.setEditable(True)
        self.yt_tag_combo.addItems(["（不分類）"] + DEFAULT_SONG_TAGS)
        self.yt_tag_combo.setFixedHeight(32)
        self.yt_auto_lrc_check = QCheckBox("匯入後自動從網頁爬取歌詞文字")
        self.yt_auto_lrc_check.setChecked(True)
        tag_row.addWidget(lbl_tag)
        tag_row.addWidget(self.yt_tag_combo, 1)
        tag_row.addWidget(self.yt_auto_lrc_check)
        yt_v.addLayout(tag_row)

        self.lbl_yt_status = QLabel("")
        self.lbl_yt_status.setWordWrap(True)
        self.lbl_yt_status.setStyleSheet(f"font-size: 12px; color: {ACCENT_CYAN};")
        yt_v.addWidget(self.lbl_yt_status)

        self.btn_yt_import = QPushButton(" 下載伴奏並加入曲庫")
        self.btn_yt_import.setIcon(get_duotone_icon("download", 15, "blue"))
        self.btn_yt_import.setFixedHeight(38)
        self.btn_yt_import.setCursor(Qt.PointingHandCursor)
        self.btn_yt_import.setStyleSheet(PRIMARY_BTN_STYLE)
        self.btn_yt_import.clicked.connect(self._start_yt_import)
        yt_v.addWidget(self.btn_yt_import)
        yt_v.addStretch()

        # --- Tab 2: 本機伴奏＋歌詞檔匯入 ---
        loc_page = QWidget()
        loc_v = QVBoxLayout(loc_page)
        loc_v.setSpacing(10)

        aud_row = QHBoxLayout()
        aud_row.setSpacing(6)
        self.loc_audio_input = QLineEdit()
        self.loc_audio_input.setPlaceholderText("選擇本機伴奏檔 (.mp3 / .wav / .flac / .m4a)")
        self.loc_audio_input.setReadOnly(True)
        self.loc_audio_input.setFixedHeight(34)
        btn_pick_aud = QPushButton("選伴奏")
        btn_pick_aud.setFixedHeight(34)
        btn_pick_aud.clicked.connect(self._pick_local_audio)
        aud_row.addWidget(self.loc_audio_input, 1)
        aud_row.addWidget(btn_pick_aud)
        loc_v.addLayout(aud_row)

        lrc_row = QHBoxLayout()
        lrc_row.setSpacing(6)
        self.loc_lrc_input = QLineEdit()
        self.loc_lrc_input.setPlaceholderText("選擇歌詞檔 (.lrc / .txt，選填)")
        self.loc_lrc_input.setReadOnly(True)
        self.loc_lrc_input.setFixedHeight(34)
        btn_pick_lrc = QPushButton("選歌詞")
        btn_pick_lrc.setFixedHeight(34)
        btn_pick_lrc.clicked.connect(self._pick_local_lrc)
        lrc_row.addWidget(self.loc_lrc_input, 1)
        lrc_row.addWidget(btn_pick_lrc)
        loc_v.addLayout(lrc_row)

        l_meta = QHBoxLayout()
        l_meta.setSpacing(8)
        self.loc_title_input = QLineEdit()
        self.loc_title_input.setPlaceholderText("歌名（必填）")
        self.loc_title_input.setFixedHeight(34)
        self.loc_artist_input = QLineEdit()
        self.loc_artist_input.setPlaceholderText("原唱（選填）")
        self.loc_artist_input.setFixedHeight(34)
        l_meta.addWidget(self.loc_title_input, 3)
        l_meta.addWidget(self.loc_artist_input, 2)
        loc_v.addLayout(l_meta)

        l_tag_row = QHBoxLayout()
        l_tag_row.setSpacing(8)
        self.loc_tag_combo = QComboBox()
        self.loc_tag_combo.setEditable(True)
        self.loc_tag_combo.addItems(["（不分類）"] + DEFAULT_SONG_TAGS)
        self.loc_tag_combo.setFixedHeight(32)
        self.btn_loc_auto_lrc = QPushButton(" 自動抓時間軸歌詞")
        self.btn_loc_auto_lrc.setIcon(get_duotone_icon("sparkle", 14, "cyan"))
        self.btn_loc_auto_lrc.setFixedHeight(32)
        self.btn_loc_auto_lrc.clicked.connect(self._fetch_local_lyrics)
        l_tag_row.addWidget(QLabel("標籤："))
        l_tag_row.addWidget(self.loc_tag_combo, 1)
        l_tag_row.addWidget(self.btn_loc_auto_lrc)
        loc_v.addLayout(l_tag_row)

        self.loc_lrc_preview = QTextEdit()
        self.loc_lrc_preview.setPlaceholderText("可直接貼上 .lrc 時間軸歌詞或純文字歌詞（雙語可用 || 分隔主副行）...")
        self.loc_lrc_preview.setFixedHeight(110)
        loc_v.addWidget(self.loc_lrc_preview)

        self.btn_loc_save = QPushButton(" 儲存至內建曲庫")
        self.btn_loc_save.setIcon(get_duotone_icon("check", 15, "green"))
        self.btn_loc_save.setFixedHeight(36)
        self.btn_loc_save.setCursor(Qt.PointingHandCursor)
        self.btn_loc_save.setStyleSheet(SUCCESS_BTN_STYLE)
        self.btn_loc_save.clicked.connect(self._save_local_song)
        loc_v.addWidget(self.btn_loc_save)

        tabs.addTab(yt_page, get_duotone_icon("download", 14, "blue"), " YouTube 伴奏連結")
        tabs.addTab(loc_page, get_duotone_icon("music", 14, "purple"), " 本機伴奏 / 歌詞")
        root.addWidget(tabs)

    def _start_yt_import(self) -> None:
        url = self.yt_url_input.text().strip()
        if not url:
            self.lbl_yt_status.setText("請先貼上 YouTube 伴奏網址")
            return
        self.btn_yt_import.setEnabled(False)
        self.btn_yt_import.setText(" 正在匯入伴奏...")
        self.lbl_yt_status.setText("連線取得影片資訊中...")

        tag_txt = self.yt_tag_combo.currentText().strip()
        tags = [tag_txt] if (tag_txt and tag_txt != "（不分類）") else []

        self._yt_worker = YouTubeBackingImportWorker(
            url=url,
            custom_title=self.yt_title_input.text().strip(),
            custom_artist=self.yt_artist_input.text().strip(),
            tags=tags,
            auto_fetch_lyrics=self.yt_auto_lrc_check.isChecked(),
            audio_dir=KARAOKE_AUDIO_DIR,
        )
        self._yt_worker.progress.connect(self.lbl_yt_status.setText)
        self._yt_worker.finished.connect(self._on_yt_finished)
        threading.Thread(target=self._yt_worker.run, daemon=True).start()

    def _on_yt_finished(self, ok: bool, info: dict, msg: str) -> None:
        if not self.isVisible():
            return
        self.btn_yt_import.setEnabled(True)
        self.btn_yt_import.setText(" 下載伴奏並加入曲庫")
        self.lbl_yt_status.setText(msg)
        if ok and info:
            song_id = self.db.add_song(**info)
            self.song_imported.emit(song_id)
            self.accept()

    def _pick_local_audio(self) -> None:
        fp, _ = QFileDialog.getOpenFileName(
            self, "選擇伴奏音檔", "", "Audio Files (*.mp3 *.wav *.flac *.ogg *.m4a *.aac)"
        )
        if not fp:
            return
        norm = fp.replace("\\", "/")
        self.loc_audio_input.setText(norm)
        stem = os.path.splitext(os.path.basename(norm))[0]
        if not self.loc_title_input.text().strip():
            self.loc_title_input.setText(stem)
        # 自動尋找同資料夾同名 .lrc / .txt
        base_no_ext = os.path.splitext(norm)[0]
        for ext in (".lrc", ".txt"):
            cand = base_no_ext + ext
            if os.path.exists(cand):
                self._load_lrc_file(cand)
                break

    def _pick_local_lrc(self) -> None:
        fp, _ = QFileDialog.getOpenFileName(self, "選擇歌詞檔", "", "Lyrics Files (*.lrc *.txt)")
        if fp:
            self._load_lrc_file(fp.replace("\\", "/"))

    def _load_lrc_file(self, path: str) -> None:
        self.loc_lrc_input.setText(path)
        for enc in ("utf-8-sig", "utf-8", "cp950", "shift_jis", "gbk"):
            try:
                with open(path, "r", encoding=enc) as f:
                    self.loc_lrc_preview.setPlainText(f.read())
                return
            except Exception:
                continue

    def _fetch_local_lyrics(self) -> None:
        title = self.loc_title_input.text().strip()
        if not title:
            return
        self.btn_loc_auto_lrc.setEnabled(False)
        self.btn_loc_auto_lrc.setText(" 搜尋中...")
        self._lyrics_worker = AutoLyricsFetchWorker(title, self.loc_artist_input.text().strip())
        self._lyrics_worker.finished.connect(self._on_local_lrc_fetched)
        threading.Thread(target=self._lyrics_worker.run, daemon=True).start()

    def _on_local_lrc_fetched(self, ok: bool, lrc_text: str, msg: str) -> None:
        if not self.isVisible():
            return
        self.btn_loc_auto_lrc.setEnabled(True)
        self.btn_loc_auto_lrc.setText(" 自動抓時間軸歌詞")
        if ok and lrc_text:
            self.loc_lrc_preview.setPlainText(lrc_text)
        else:
            QMessageBox.information(self, "歌詞搜尋結果", msg)

    def _save_local_song(self) -> None:
        title = self.loc_title_input.text().strip()
        audio_p = self.loc_audio_input.text().strip()
        if not title:
            QMessageBox.warning(self, "欄位未填", "請填寫歌名")
            return
        if not audio_p:
            QMessageBox.warning(self, "未選擇伴奏", "請先選擇伴奏音檔")
            return
        tag_txt = self.loc_tag_combo.currentText().strip()
        tags = [tag_txt] if (tag_txt and tag_txt != "（不分類）") else []
        song_id = self.db.add_song(
            title=title,
            artist=self.loc_artist_input.text().strip(),
            tags=tags,
            audio_path=audio_p,
            lrc_text=self.loc_lrc_preview.toPlainText(),
        )
        self.song_imported.emit(song_id)
        self.accept()


SONG_CARD_DATA_ROLE = Qt.UserRole + 1


class SongLibraryItemDelegate(QStyledItemDelegate):
    """高效自繪歌曲庫卡片：第 1 行顯示歌名＋原唱（自動省略過長文字），第 2 行以膠囊標籤顯示歌詞狀態、升降 Key 與分類。"""

    def sizeHint(self, option, index) -> QSize:
        return QSize(option.rect.width(), 58)

    def paint(self, painter: QPainter, option, index) -> None:
        meta = index.data(SONG_CARD_DATA_ROLE)
        if not isinstance(meta, dict):
            super().paint(painter, option, index)
            return

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        rect = QRectF(option.rect).adjusted(2.0, 2.0, -2.0, -2.0)
        is_selected = bool(option.state & QStyle.State_Selected)
        is_hover = bool(option.state & QStyle.State_MouseOver)
        is_current = bool(meta.get("is_current"))
        try:
            from theme import is_light_theme
            light = is_light_theme()
        except Exception:
            light = False

        # 卡片底板（深色炭墨／淺色象牙畫冊雙自適應）
        if light:
            if is_selected:
                bg_col = QColor("#dde7f2")
                bd_col = QColor("#6b8db3")
            elif is_hover:
                bg_col = QColor("#f5f2ea")
                bd_col = QColor("#bdb7aa")
            elif is_current:
                bg_col = QColor("#e4f0f2")
                bd_col = QColor("#6da1ad")
            else:
                bg_col = QColor("#ffffff")
                bd_col = QColor("#dcd8ce")
        else:
            if is_selected:
                bg_col = QColor(122, 162, 247, 42)
                bd_col = QColor(122, 162, 247, 155)
            elif is_hover:
                bg_col = QColor(255, 255, 255, 16)
                bd_col = QColor(255, 255, 255, 30)
            elif is_current:
                bg_col = QColor(115, 218, 202, 14)
                bd_col = QColor(115, 218, 202, 85)
            else:
                bg_col = QColor(255, 255, 255, 7)
                bd_col = QColor(255, 255, 255, 12)

        painter.setPen(QPen(bd_col, 1.0))
        painter.setBrush(bg_col)
        painter.drawRoundedRect(rect, 8.0, 8.0)

        # 第一行：播放指示點 + 歌名 + 原唱
        pad_x = 10.0
        x = rect.left() + pad_x
        right_lim = rect.right() - pad_x
        top_y = rect.top() + 6.0
        line1_h = 20.0

        cur_accent = "#1d5e6b" if light else ACCENT_CYAN
        if is_current:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(cur_accent))
            painter.drawEllipse(QRectF(x, top_y + 7.0, 6.0, 6.0))
            x += 11.0

        base_family = option.font.family() or "Microsoft JhengHei UI"
        title_font = QFont(base_family, 9)
        title_font.setPixelSize(12)
        title_font.setBold(True)
        artist_font = QFont(base_family, 8)
        artist_font.setPixelSize(11)

        title_txt = str(meta.get("title") or "未命名")
        artist_txt = str(meta.get("artist") or "").strip()

        fm_title = QFontMetrics(title_font)
        fm_artist = QFontMetrics(artist_font)
        avail_w = max(20, int(right_lim - x))

        if artist_txt:
            artist_full = f" — {artist_txt}"
            artist_need = fm_artist.horizontalAdvance(artist_full)
            title_need = fm_title.horizontalAdvance(title_txt)
            if title_need + artist_need <= avail_w:
                t_draw = title_txt
                a_draw = artist_full
            else:
                # 至少留空間給歌名（最多佔 72%），剩餘空間給原唱
                t_max = max(60, int(avail_w * 0.72))
                t_draw = fm_title.elidedText(title_txt, Qt.ElideRight, min(avail_w, max(t_max, avail_w - min(artist_need, 90))))
                rem_w = avail_w - fm_title.horizontalAdvance(t_draw)
                a_draw = fm_artist.elidedText(artist_full, Qt.ElideRight, rem_w) if rem_w > 28 else ""
        else:
            t_draw = fm_title.elidedText(title_txt, Qt.ElideRight, avail_w)
            a_draw = ""

        painter.setFont(title_font)
        title_col = cur_accent if is_current else ("#1b1d22" if light else TEXT_PRIMARY)
        painter.setPen(QColor(title_col))
        painter.drawText(QRectF(x, top_y, avail_w, line1_h), Qt.AlignLeft | Qt.AlignVCenter, t_draw)

        if a_draw:
            ax = x + fm_title.horizontalAdvance(t_draw)
            painter.setFont(artist_font)
            painter.setPen(QColor("#625f58" if light else TEXT_MUTED))
            painter.drawText(QRectF(ax, top_y, max(0.0, right_lim - ax), line1_h), Qt.AlignLeft | Qt.AlignVCenter, a_draw)

        # 第二行：膠囊標籤（歌詞狀態 + 自動記錄 Key + 分類標籤 + 專屬風格）
        pills = []
        lrc_kind = meta.get("lrc_kind", "none")
        if light:
            if lrc_kind == "sync":
                pills.append(("時間軸歌詞", "#e3f0e8", "#1e5938", "#9bc4ac"))
            elif lrc_kind == "plain":
                pills.append(("純文字歌詞", "#e3ebf5", "#26528a", "#a3bddb"))
            else:
                pills.append(("無歌詞", "#f4e6e9", "#8a3546", "#d6a6b0"))

            pitch = int(meta.get("pitch", 0) or 0)
            if pitch != 0:
                pills.append((f"{pitch:+d} Key", "#ede7f5", "#573b7d", "#beadd6"))

            for tg in (meta.get("tags") or []):
                pills.append((str(tg), "#efede7", "#484b54", "#cfc9bd"))

            if meta.get("has_style"):
                pills.append(("專屬風格", "#e2eff2", "#1f5863", "#9bc2cc"))
        else:
            if lrc_kind == "sync":
                pills.append(("時間軸歌詞", "#1d362d", "#8bd4ad", "#2e5446"))
            elif lrc_kind == "plain":
                pills.append(("純文字歌詞", "#203048", "#9bb8f0", "#344d73"))
            else:
                pills.append(("無歌詞", "#2d2128", "#c78f9a", "#47313d"))

            pitch = int(meta.get("pitch", 0) or 0)
            if pitch != 0:
                pills.append((f"{pitch:+d} Key", "#2d2542", "#c9b3ee", "#4a3d6b"))

            for tg in (meta.get("tags") or []):
                pills.append((str(tg), "#222736", "#a9b6d0", "#353e56"))

            if meta.get("has_style"):
                pills.append(("專屬風格", "#1c313b", "#83d0dc", "#2c4e5e"))

        pill_font = QFont(base_family, 8)
        pill_font.setPixelSize(10)
        pill_font.setBold(True)
        fm_pill = QFontMetrics(pill_font)
        painter.setFont(pill_font)

        px = rect.left() + pad_x
        py = rect.top() + 30.0
        ph = 18.0
        gap = 5.0

        for idx_p, (text, bg_h, fg_h, bd_h) in enumerate(pills):
            tw = fm_pill.horizontalAdvance(text)
            pw = tw + 14.0
            remaining = len(pills) - idx_p
            # 若塞不下且後面還有標籤，顯示 +N 膠囊
            if px + pw > right_lim:
                if remaining > 0 and px + 28.0 <= right_lim:
                    more_txt = f"+{remaining}"
                    mw = fm_pill.horizontalAdvance(more_txt) + 12.0
                    if px + mw <= right_lim:
                        pr = QRectF(px, py, mw, ph)
                        painter.setPen(QPen(QColor("#cfc9bd" if light else "#30384e"), 1.0))
                        painter.setBrush(QColor("#efede7" if light else "#1d2230"))
                        painter.drawRoundedRect(pr, 9.0, 9.0)
                        painter.setPen(QColor("#5e5b54" if light else TEXT_MUTED))
                        painter.drawText(pr, Qt.AlignCenter, more_txt)
                break
            pr = QRectF(px, py, pw, ph)
            painter.setPen(QPen(QColor(bd_h), 1.0))
            painter.setBrush(QColor(bg_h))
            painter.drawRoundedRect(pr, 9.0, 9.0)
            painter.setPen(QColor(fg_h))
            painter.drawText(pr, Qt.AlignCenter, text)
            px += pw + gap

        painter.restore()


class _WordFxBtnHoverFilter(QObject):
    """監聽局部字詞特效按鈕的滑鼠懸停／離開事件，實現停留 1 秒即時預覽。"""

    def __init__(self, dialog: "SongEditorDialog", fx_code: str, btn: QPushButton):
        super().__init__(btn)
        self._dlg_ref = weakref.ref(dialog)
        self._fx_code = fx_code
        self._btn = btn
        self._active = True

    def detach(self) -> None:
        self._active = False
        try:
            self._btn.removeEventFilter(self)
        except Exception:
            pass

    def eventFilter(self, obj, event) -> bool:
        if not self._active:
            return False
        dlg = self._dlg_ref()
        if dlg is None:
            return False
        etype = event.type()
        if etype == QEvent.Enter:
            dlg._schedule_word_fx_preview(self._fx_code, self._btn)
        elif etype in (QEvent.Leave, QEvent.Hide):
            dlg._cancel_word_fx_preview()
        return False


# ==========================================
# 歌曲資訊與歌詞編輯對話框
# ==========================================
class SongEditorDialog(QDialog):
    _FX_PREFIX_RE = re.compile(r"\{([a-zA-Z_+]+):$")
    _FX_WHOLE_RE = re.compile(r"^\{([a-zA-Z_+]+):([^{}]+)\}$")
    _TS_PREFIX_RE = re.compile(r"^(\s*(?:\[\d{1,2}:\d{2}(?:[.:]\d{1,3})?(?:\s*(?:->|→|~|-)\s*\d{1,2}:\d{2}(?:[.:]\d{1,3})?)?\]\s*)+)")

    def __init__(self, db: KaraokeDatabase, song: dict, parent=None, get_cfg_fn=None):
        super().__init__(parent)
        self.db = db
        self.song = dict(song)
        self._lrc_worker: Optional[AutoLyricsFetchWorker] = None
        self._preset_tag_btns: dict = {}
        self._get_cfg_fn = get_cfg_fn or (lambda: dict(DEFAULT_KARAOKE_OVERLAY_CFG))
        self._fx_preview_popup: Optional[LyricsAnimPreviewPopup] = None
        self._fx_preview_timer = QTimer(self)
        self._fx_preview_timer.setSingleShot(True)
        self._fx_preview_timer.timeout.connect(self._show_pending_word_fx_preview)
        self._fx_hover_pending: Optional[tuple] = None
        self._fx_hover_filters: List[_WordFxBtnHoverFilter] = []
        self._word_fx_btns: dict = {}
        self.setWindowTitle(f"[設定] 編輯歌曲 — {song.get('title', '')}")
        self.resize(690, 650)
        self.setStyleSheet(f"QDialog {{ background-color: {BG_BASE}; color: {TEXT_PRIMARY}; }}")
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        r1 = QHBoxLayout()
        r1.setSpacing(8)
        self.title_in = QLineEdit(self.song.get("title", ""))
        self.title_in.setPlaceholderText("歌名")
        self.title_in.setFixedHeight(34)
        self.artist_in = QLineEdit(self.song.get("artist", ""))
        self.artist_in.setPlaceholderText("原唱")
        self.artist_in.setFixedHeight(34)
        r1.addWidget(self.title_in, 3)
        r1.addWidget(self.artist_in, 2)
        root.addLayout(r1)

        r2 = QHBoxLayout()
        r2.setSpacing(8)
        self.tags_in = QLineEdit(", ".join(self.song.get("tags") or []))
        self.tags_in.setPlaceholderText("標籤（逗號分隔，或直接點選下方預設標籤）")
        self.tags_in.setFixedHeight(32)
        self.tags_in.textChanged.connect(self._sync_preset_chips_from_text)
        r2.addWidget(QLabel("標籤："))
        r2.addWidget(self.tags_in, 1)

        lbl_pitch = QLabel("預設 Key：")
        lbl_pitch.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        self.pitch_spin = QSpinBox()
        self.pitch_spin.setRange(-6, 6)
        self.pitch_spin.setValue(int(self.song.get("pitch_semitones", 0) or 0))
        self.pitch_spin.setFixedSize(112, 32)
        self.pitch_spin.valueChanged.connect(self._update_pitch_spin_prefix)
        self._update_pitch_spin_prefix(self.pitch_spin.value())
        r2.addWidget(lbl_pitch)
        r2.addWidget(self.pitch_spin)
        root.addLayout(r2)

        # 預設標籤快速點選列（中文 / 日文 / 英文 置頂）
        preset_row = QHBoxLayout()
        preset_row.setSpacing(6)
        lbl_preset = QLabel("預設標籤：")
        lbl_preset.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
        preset_row.addWidget(lbl_preset)
        chip_qss = (
            f"QPushButton {{ background-color: {BG_CRUST}; color: {TEXT_MUTED}; "
            f"border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; padding: 2px 10px; "
            f"font-size: 11px; font-weight: bold; }}"
            f"QPushButton:hover {{ border-color: {ACCENT_BLUE}; color: {TEXT_PRIMARY}; }}"
            f"QPushButton:checked {{ background-color: rgba(122, 162, 247, 45); color: #c4d8ff; "
            f"border: 1px solid {ACCENT_BLUE}; }}"
        )
        for tag_name in DEFAULT_SONG_TAGS:
            btn = QPushButton(tag_name)
            btn.setCheckable(True)
            btn.setFixedHeight(24)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet(chip_qss)
            btn.clicked.connect(lambda checked, t=tag_name: self._toggle_preset_tag(t, checked))
            preset_row.addWidget(btn)
            self._preset_tag_btns[tag_name] = btn
        preset_row.addStretch(1)
        root.addLayout(preset_row)
        self._sync_preset_chips_from_text()

        r3 = QHBoxLayout()
        r3.setSpacing(6)
        self.audio_in = QLineEdit(self.song.get("audio_path", ""))
        self.audio_in.setReadOnly(True)
        self.audio_in.setFixedHeight(32)
        btn_chg_aud = QPushButton("更換伴奏")
        btn_chg_aud.setFixedHeight(32)
        btn_chg_aud.clicked.connect(self._pick_audio)
        r3.addWidget(QLabel("伴奏："))
        r3.addWidget(self.audio_in, 1)
        r3.addWidget(btn_chg_aud)
        root.addLayout(r3)

        lrc_bar = QHBoxLayout()
        lrc_bar.setSpacing(6)
        lbl_lrc = QLabel("歌詞時間軸（支援 [開始 -> 結束] 如 [00:02.00 -> 00:06.00]歌詞，亦相容標準 .lrc）")
        lbl_lrc.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
        btn_to_ab = QPushButton("轉為 A→B 格式")
        btn_to_ab.setFixedHeight(28)
        btn_to_ab.setCursor(Qt.PointingHandCursor)
        btn_to_ab.setToolTip("將單點 .lrc 快速轉為每句皆帶 [開始 -> 結束] 區間的格式，方便直接修改每句進出時間")
        btn_to_ab.clicked.connect(self._convert_lrc_to_ab)
        self.btn_auto_lrc = QPushButton(" 網頁爬歌詞")
        self.btn_auto_lrc.setIcon(get_duotone_icon("globe", 13, "cyan"))
        self.btn_auto_lrc.setFixedHeight(28)
        self.btn_auto_lrc.setToolTip("直接從網頁（Genius / Uta-Net / LRCLIB / 網易雲）爬取乾淨純文字歌詞")
        self.btn_auto_lrc.clicked.connect(self._auto_fetch_lrc)
        btn_imp_lrc = QPushButton("匯入 .lrc")
        btn_imp_lrc.setFixedHeight(28)
        btn_imp_lrc.clicked.connect(self._import_lrc_file)
        lrc_bar.addWidget(lbl_lrc, 1)
        lrc_bar.addWidget(btn_to_ab)
        lrc_bar.addWidget(self.btn_auto_lrc)
        lrc_bar.addWidget(btn_imp_lrc)
        root.addLayout(lrc_bar)

        # 局部字詞特效雙排分類工具列（字形排版 / 動態氛圍 ＋ 自由疊加開關，滑鼠停留 1 秒即時預覽）
        fx_box = QFrame()
        fx_box.setStyleSheet(
            f"QFrame {{ background-color: {BG_MANTLE}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; }}"
        )
        fx_vbox = QVBoxLayout(fx_box)
        fx_vbox.setContentsMargins(10, 7, 10, 7)
        fx_vbox.setSpacing(6)

        def _make_fx_btn(fx_code: str, short_name: str, full_desc: str, accent_hex: str) -> QPushButton:
            btn = QPushButton(short_name)
            btn.setFixedHeight(24)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFocusPolicy(Qt.NoFocus)
            btn.setToolTip(
                f"{full_desc}\n語法：{{{fx_code}:文字}}（支援疊加如 {{big+{fx_code}:文字}}，停留 1 秒預覽）"
            )
            btn.setStyleSheet(
                f"QPushButton {{ background-color: {BG_CRUST}; color: {accent_hex}; "
                f"border: 1px solid rgba(255, 255, 255, 20); border-radius: 0px; "
                f"padding: 1px 8px; font-size: 11px; font-weight: bold; }}"
                f"QPushButton:hover {{ background-color: rgba(255, 255, 255, 16); "
                f"border-color: {accent_hex}; color: #ffffff; }}"
                f"QPushButton:pressed {{ background-color: rgba(255, 255, 255, 28); }}"
            )
            btn.clicked.connect(lambda _checked=False, c=fx_code: self._apply_word_fx(c))
            flt = _WordFxBtnHoverFilter(self, fx_code, btn)
            btn.installEventFilter(flt)
            self._fx_hover_filters.append(flt)
            self._word_fx_btns[fx_code] = btn
            return btn

        # 第一排：字形排版（10 種）
        row_typo = QHBoxLayout()
        row_typo.setSpacing(5)
        lbl_typo = QLabel("字形排版：")
        lbl_typo.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED}; border: none; background: transparent;")
        lbl_typo.setFixedWidth(58)
        row_typo.addWidget(lbl_typo)
        for fx_code, short_name, full_desc, accent_hex in INLINE_WORD_FX_TYPO_SPECS:
            row_typo.addWidget(_make_fx_btn(fx_code, short_name, full_desc, accent_hex))
        row_typo.addStretch(1)
        fx_vbox.addLayout(row_typo)

        # 第二排：動態氛圍（8 種）＋ 疊加模式開關 ＋ 清除
        row_atmo = QHBoxLayout()
        row_atmo.setSpacing(5)
        lbl_atmo = QLabel("動態氛圍：")
        lbl_atmo.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED}; border: none; background: transparent;")
        lbl_atmo.setFixedWidth(58)
        row_atmo.addWidget(lbl_atmo)
        for fx_code, short_name, full_desc, accent_hex in INLINE_WORD_FX_ATMO_SPECS:
            row_atmo.addWidget(_make_fx_btn(fx_code, short_name, full_desc, accent_hex))

        row_atmo.addStretch(1)

        self.btn_fx_stack = QPushButton("疊加")
        self.btn_fx_stack.setCheckable(True)
        self.btn_fx_stack.setChecked(True)
        self.btn_fx_stack.setFixedHeight(24)
        self.btn_fx_stack.setCursor(Qt.PointingHandCursor)
        self.btn_fx_stack.setFocusPolicy(Qt.NoFocus)
        self.btn_fx_stack.setToolTip(
            "開啟疊加：連續點選不同特效會自動組合成 {a+b:字}（再點一次同特效則移除該層）\n關閉疊加：點選新特效直接替換原特效"
        )
        self.btn_fx_stack.setStyleSheet(
            f"QPushButton {{ background-color: transparent; color: {TEXT_MUTED}; "
            f"border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; padding: 1px 9px; font-size: 11px; font-weight: bold; }}"
            f"QPushButton:hover {{ border-color: {ACCENT_BLUE}; color: {TEXT_PRIMARY}; }}"
            f"QPushButton:checked {{ background-color: rgba(122, 162, 247, 45); color: #c4d8ff; border: 1px solid {ACCENT_BLUE}; }}"
        )
        row_atmo.addWidget(self.btn_fx_stack)

        btn_clear_fx = QPushButton("清除")
        btn_clear_fx.setFixedHeight(24)
        btn_clear_fx.setCursor(Qt.PointingHandCursor)
        btn_clear_fx.setFocusPolicy(Qt.NoFocus)
        btn_clear_fx.setToolTip("移除選取文字（或游標所在整行）的所有局部特效語法")
        btn_clear_fx.setStyleSheet(
            f"QPushButton {{ background-color: transparent; color: {TEXT_MUTED}; "
            f"border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; "
            f"padding: 1px 9px; font-size: 11px; }}"
            f"QPushButton:hover {{ border-color: {ACCENT_RED}; color: {ACCENT_RED}; }}"
        )
        btn_clear_fx.clicked.connect(self._clear_word_fx)
        row_atmo.addWidget(btn_clear_fx)
        fx_vbox.addLayout(row_atmo)
        root.addWidget(fx_box)

        self.lrc_edit = QTextEdit()
        self.lrc_edit.setPlainText(self.song.get("lrc_text", ""))
        self.lrc_edit.setStyleSheet(
            f"QTextEdit {{ background-color: {BG_CRUST}; color: {TEXT_PRIMARY}; "
            f"border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; padding: 8px; font-family: 'Consolas', 'Microsoft JhengHei UI'; }}"
        )
        root.addWidget(self.lrc_edit, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_cancel = QPushButton("取消")
        btn_cancel.setFixedHeight(34)
        btn_cancel.clicked.connect(self.reject)
        btn_save = QPushButton(" 儲存變更")
        btn_save.setIcon(get_duotone_icon("check", 14, "green"))
        btn_save.setFixedHeight(34)
        btn_save.setStyleSheet(SUCCESS_BTN_STYLE)
        btn_save.clicked.connect(self._save)
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_save)
        root.addLayout(btn_row)

    def _update_pitch_spin_prefix(self, val: int) -> None:
        if val == 0:
            self.pitch_spin.setPrefix("原 Key (")
            self.pitch_spin.setSuffix(")")
        elif val > 0:
            self.pitch_spin.setPrefix("+")
            self.pitch_spin.setSuffix(" Key")
        else:
            self.pitch_spin.setPrefix("")
            self.pitch_spin.setSuffix(" Key")

    def _parse_tags_text(self) -> List[str]:
        seen = set()
        out = []
        for raw in self.tags_in.text().replace("、", ",").replace("，", ",").split(","):
            t = raw.strip()
            if t and t not in seen:
                seen.add(t)
                out.append(t)
        return out

    def _sync_preset_chips_from_text(self) -> None:
        active = set(self._parse_tags_text())
        for tag_name, btn in self._preset_tag_btns.items():
            btn.blockSignals(True)
            btn.setChecked(tag_name in active)
            btn.blockSignals(False)

    def _toggle_preset_tag(self, tag_name: str, checked: bool) -> None:
        tags = self._parse_tags_text()
        if checked:
            if tag_name not in tags:
                tags.append(tag_name)
        else:
            tags = [t for t in tags if t != tag_name]
        self.tags_in.blockSignals(True)
        self.tags_in.setText(", ".join(tags))
        self.tags_in.blockSignals(False)

    def _convert_lrc_to_ab(self) -> None:
        """將編輯框內的單點 .lrc 轉為每句都帶 [開始 -> 結束] 區間的格式，方便微調。"""
        raw = self.lrc_edit.toPlainText()
        if not raw.strip():
            return
        converted = convert_lrc_to_ab_ranges(raw)
        if converted != raw:
            self.lrc_edit.setPlainText(converted)

    def _expand_cursor_to_enclosing_fx(self, cursor: QTextCursor) -> QTextCursor:
        """若選取區剛好位於 {fx:...} 內側，自動擴展到包含外層標籤，避免重複嵌套。"""
        if not cursor.hasSelection():
            return cursor
        start = cursor.selectionStart()
        end = cursor.selectionEnd()
        doc = self.lrc_edit.document()
        block_start = doc.findBlock(start)
        block_end = doc.findBlock(end)
        if block_start != block_end:
            return cursor
        bpos = block_start.position()
        btxt = block_start.text()
        rel_s = start - bpos
        rel_e = end - bpos
        m = self._FX_PREFIX_RE.search(btxt[:rel_s])
        if m and has_inline_fx(f"{{{m.group(1)}:x}}") and rel_e < len(btxt) and btxt[rel_e] == "}":
            expanded = QTextCursor(cursor)
            expanded.setPosition(bpos + m.start())
            expanded.setPosition(bpos + rel_e + 1, QTextCursor.KeepAnchor)
            return expanded
        return cursor

    def _merge_fx_segment(self, raw_body: str, fx_code: str, stack_mode: bool) -> str:
        """對單一段落套用或疊加／切換指定特效（支援 {a+b:字} 自由疊加與再次點擊取消該層）。"""
        if not raw_body:
            return raw_body
        m_whole = self._FX_WHOLE_RE.match(raw_body)
        if m_whole and stack_mode:
            existing = list(resolve_fx_codes(m_whole.group(1)))
            inner = m_whole.group(2)
            if existing:
                if fx_code in existing:
                    existing = [c for c in existing if c != fx_code]
                    return f"{{{'+'.join(existing)}:{inner}}}" if existing else inner
                # 互斥縮放智慧切換（big / small 不會同時存在）
                if fx_code == "big":
                    existing = [c for c in existing if c != "small"]
                elif fx_code == "small":
                    existing = [c for c in existing if c != "big"]
                existing.append(fx_code)
                return f"{{{'+'.join(existing)}:{inner}}}"
        clean = strip_inline_fx(raw_body)
        return f"{{{fx_code}:{clean}}}" if clean else raw_body

    def _apply_word_fx(self, fx_code: str) -> None:
        """對歌詞編輯框內選取的字詞套用或疊加 {fx:文字} 局部特效；未選取時插入可立即覆寫的範例字詞。"""
        if fx_code not in INLINE_WORD_FX_CODES:
            return
        self._cancel_word_fx_preview()
        cursor = self._expand_cursor_to_enclosing_fx(self.lrc_edit.textCursor())
        if not cursor.hasSelection():
            placeholder = "特效字"
            tag = f"{{{fx_code}:{placeholder}}}"
            ins_pos = cursor.position()
            cursor.beginEditBlock()
            cursor.insertText(tag)
            cursor.endEditBlock()
            inner_start = ins_pos + len(fx_code) + 2
            cursor.setPosition(inner_start)
            cursor.setPosition(inner_start + len(placeholder), QTextCursor.KeepAnchor)
            self.lrc_edit.setTextCursor(cursor)
            self.lrc_edit.setFocus()
            return

        stack_mode = bool(getattr(self, "btn_fx_stack", None) and self.btn_fx_stack.isChecked())
        sel_raw = cursor.selectedText()
        start_pos = cursor.selectionStart()
        if "\u2029" in sel_raw:
            out_lines = []
            for seg in sel_raw.split("\u2029"):
                if not seg.strip():
                    out_lines.append(seg)
                    continue
                m_ts = self._TS_PREFIX_RE.match(seg)
                ts_prefix = m_ts.group(1) if m_ts else ""
                out_lines.append(ts_prefix + self._merge_fx_segment(seg[len(ts_prefix):], fx_code, stack_mode))
            replacement = "\n".join(out_lines)
        else:
            m_ts = self._TS_PREFIX_RE.match(sel_raw)
            ts_prefix = m_ts.group(1) if m_ts else ""
            body_part = sel_raw[len(ts_prefix):]
            if not strip_inline_fx(body_part):
                return
            replacement = ts_prefix + self._merge_fx_segment(body_part, fx_code, stack_mode)

        cursor.beginEditBlock()
        cursor.insertText(replacement)
        cursor.endEditBlock()
        cursor.setPosition(start_pos)
        cursor.setPosition(start_pos + len(replacement), QTextCursor.KeepAnchor)
        self.lrc_edit.setTextCursor(cursor)
        self.lrc_edit.setFocus()

    def _clear_word_fx(self) -> None:
        """移除選取文字或游標所在整行的局部特效標記。"""
        self._cancel_word_fx_preview()
        cursor = self.lrc_edit.textCursor()
        if cursor.hasSelection():
            cursor = self._expand_cursor_to_enclosing_fx(cursor)
            raw = cursor.selectedText().replace("\u2029", "\n")
            cleaned = strip_inline_fx(raw)
            if cleaned != raw:
                start_pos = cursor.selectionStart()
                cursor.beginEditBlock()
                cursor.insertText(cleaned)
                cursor.endEditBlock()
                cursor.setPosition(start_pos)
                cursor.setPosition(start_pos + len(cleaned), QTextCursor.KeepAnchor)
                self.lrc_edit.setTextCursor(cursor)
        else:
            line_cur = QTextCursor(cursor)
            line_cur.movePosition(QTextCursor.StartOfBlock)
            line_cur.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
            raw = line_cur.selectedText()
            cleaned = strip_inline_fx(raw)
            if cleaned != raw:
                line_cur.beginEditBlock()
                line_cur.insertText(cleaned)
                line_cur.endEditBlock()
        self.lrc_edit.setFocus()

    def _schedule_word_fx_preview(self, fx_code: str, btn: QPushButton) -> None:
        self._fx_hover_pending = (fx_code, btn)
        if self._fx_preview_popup is not None and self._fx_preview_popup.isVisible():
            self._fx_preview_timer.stop()
            self._show_pending_word_fx_preview()
        else:
            self._fx_preview_timer.start(1000)

    def _show_pending_word_fx_preview(self) -> None:
        if not self._fx_hover_pending or not self.isVisible():
            return
        fx_code, btn = self._fx_hover_pending
        if btn is None or not btn.isVisible() or not btn.underMouse():
            return
        if self._fx_preview_popup is None:
            self._fx_preview_popup = LyricsAnimPreviewPopup(self._get_cfg_fn)
        self._fx_preview_popup.show_preview("word_fx", fx_code, btn)

    def _cancel_word_fx_preview(self) -> None:
        self._fx_preview_timer.stop()
        self._fx_hover_pending = None
        if self._fx_preview_popup is not None:
            self._fx_preview_popup.hide_preview()

    def _cleanup_word_fx_preview(self) -> None:
        self._cancel_word_fx_preview()
        for flt in self._fx_hover_filters:
            flt.detach()
        self._fx_hover_filters.clear()
        if self._fx_preview_popup is not None:
            try:
                self._fx_preview_popup.close()
            except Exception:
                pass
            self._fx_preview_popup = None

    def done(self, r: int) -> None:
        self._cleanup_word_fx_preview()
        super().done(r)

    def closeEvent(self, event) -> None:
        self._cleanup_word_fx_preview()
        super().closeEvent(event)

    def _pick_audio(self) -> None:
        fp, _ = QFileDialog.getOpenFileName(
            self, "更換伴奏音檔", "", "Audio Files (*.mp3 *.wav *.flac *.ogg *.m4a *.aac)"
        )
        if fp:
            self.audio_in.setText(fp.replace("\\", "/"))

    def _import_lrc_file(self) -> None:
        fp, _ = QFileDialog.getOpenFileName(self, "匯入歌詞檔", "", "Lyrics Files (*.lrc *.txt)")
        if not fp:
            return
        for enc in ("utf-8-sig", "utf-8", "cp950", "shift_jis", "gbk"):
            try:
                with open(fp, "r", encoding=enc) as f:
                    self.lrc_edit.setPlainText(f.read())
                return
            except Exception:
                continue

    def _auto_fetch_lrc(self) -> None:
        self.btn_auto_lrc.setEnabled(False)
        self.btn_auto_lrc.setText(" 搜尋中...")
        self._lrc_worker = AutoLyricsFetchWorker(self.title_in.text().strip(), self.artist_in.text().strip())
        self._lrc_worker.finished.connect(self._on_fetched)
        threading.Thread(target=self._lrc_worker.run, daemon=True).start()

    def _on_fetched(self, ok: bool, txt: str, msg: str) -> None:
        if not self.isVisible():
            return
        self.btn_auto_lrc.setEnabled(True)
        self.btn_auto_lrc.setText(" 網頁爬歌詞")
        if ok and txt:
            self.lrc_edit.setPlainText(txt)
        else:
            QMessageBox.information(self, "網頁歌詞爬蟲", msg)

    def _save(self) -> None:
        tags = self._parse_tags_text()
        self.db.update_song(
            self.song["id"],
            title=self.title_in.text().strip() or "未命名歌曲",
            artist=self.artist_in.text().strip(),
            tags=tags,
            pitch_semitones=int(self.pitch_spin.value()),
            audio_path=self.audio_in.text().strip(),
            lrc_text=self.lrc_edit.toPlainText(),
        )
        self.accept()


# ==========================================
# 支援拖放匯入的歌曲庫清單
# ==========================================
class DroppableLibraryList(QListWidget):
    files_dropped = pyqtSignal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
            if paths:
                self.files_dropped.emit(paths)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)


class _AnimComboHoverFilter(QObject):
    """監聽動畫下拉選單與展開清單的滑鼠懸停／離開事件，實現停留 1 秒即時預覽。"""

    def __init__(self, page: "KaraokeStudioPage", kind: str, combo: QComboBox):
        super().__init__(combo)
        self._page_ref = weakref.ref(page)
        self._kind = kind
        self._combo = combo
        self._view = combo.view()
        self._active = True

    def detach(self) -> None:
        self._active = False
        try:
            self._combo.removeEventFilter(self)
        except Exception:
            pass
        try:
            self._view.removeEventFilter(self)
        except Exception:
            pass

    def eventFilter(self, obj, event) -> bool:
        if not self._active:
            return False
        page = self._page_ref()
        if page is None:
            return False
        etype = event.type()
        if etype not in (QEvent.Enter, QEvent.Leave, QEvent.Hide):
            return False
        try:
            if obj is self._combo:
                if etype == QEvent.Enter:
                    mode = str(self._combo.currentData() or "")
                    page._schedule_anim_preview(self._kind, mode, self._combo)
                elif etype == QEvent.Leave:
                    if not self._view.isVisible():
                        page._cancel_anim_preview()
            elif obj is self._view:
                if etype in (QEvent.Hide, QEvent.Leave):
                    if not self._combo.underMouse():
                        page._cancel_anim_preview()
        except RuntimeError:
            self._active = False
        return False


# ==========================================
# 主分頁：歌回與歌詞控制台
# ==========================================
class AILrcGeneratorDialog(QDialog):
    """整合「多站點網頁爬歌詞」與「高準度 AI (small) 自動對拍」的一站式 LRC 製作視窗"""

    def __init__(self, song: dict, parent=None):
        super().__init__(parent)
        self.song = song
        self._worker: Optional[AILrcGenerateWorker] = None
        self._web_worker: Optional[AutoLyricsFetchWorker] = None
        self._web_candidates: List[dict] = []
        self._auto_align_after_web: bool = False
        self.generated_lrc: str = ""

        self.setWindowTitle(f"[設定] 網頁抓歌詞與 AI 對拍 — {song.get('title', '')}")
        self.resize(720, 680)
        self.setStyleSheet(MAIN_STYLESHEET)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        # 頂部標題與語言／高準度模型標示（已移除低階 base 模型）
        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        ico = QLabel()
        ico.setPixmap(get_duotone_pixmap("mic", 18, "cyan"))
        lbl_t = QLabel(f"網頁抓歌詞 ＋ 高準度 AI 對拍 · 《{song.get('title', '未命名')}》")
        lbl_t.setStyleSheet(f"font-size: 14px; font-weight: 600; color: {TEXT_PRIMARY};")
        hdr.addWidget(ico)
        hdr.addWidget(lbl_t, 1)

        lbl_lang = QLabel("語言：")
        lbl_lang.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        self.cmb_lang = QComboBox()
        self.cmb_lang.setFixedHeight(28)
        self.cmb_lang.setFixedWidth(122)
        self.cmb_lang.addItem("自動偵測", "auto")
        self.cmb_lang.addItem("中文 (zh)", "zh")
        self.cmb_lang.addItem("日文 (ja)", "ja")
        self.cmb_lang.addItem("英文 (en)", "en")
        self.cmb_lang.addItem("韓文 (ko)", "ko")
        tags = song.get("tags") or []
        if "日文" in tags:
            self.cmb_lang.setCurrentIndex(2)
        elif "英文" in tags:
            self.cmb_lang.setCurrentIndex(3)
        elif "韓文" in tags:
            self.cmb_lang.setCurrentIndex(4)
        elif "中文" in tags:
            self.cmb_lang.setCurrentIndex(1)
        hdr.addWidget(lbl_lang)
        hdr.addWidget(self.cmb_lang)

        self.lbl_model_badge = QLabel("高準度 AI · small")
        self.lbl_model_badge.setFixedHeight(28)
        self.lbl_model_badge.setAlignment(Qt.AlignCenter)
        self.lbl_model_badge.setStyleSheet(
            f"font-size: 11px; font-weight: bold; color: {ACCENT_CYAN}; background-color: {BG_CRUST}; "
            f"border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; padding: 0 9px;"
        )
        self.lbl_model_badge.setToolTip("已鎖定高準度 Whisper small (INT8) 模型，確保歌聲對拍精準度")
        hdr.addWidget(self.lbl_model_badge)

        self._cuda_worker: Optional[CudaRuntimeInstallWorker] = None
        self.btn_cuda_boost = QPushButton(" 啟用 RTX 4秒加速")
        self.btn_cuda_boost.setIcon(get_duotone_icon("sparkle", 12, "amber"))
        self.btn_cuda_boost.setFixedHeight(28)
        self.btn_cuda_boost.setCursor(Qt.PointingHandCursor)
        self.btn_cuda_boost.setStyleSheet(
            f"QPushButton {{ background-color: {BG_ELEVATED}; color: {ACCENT_YELLOW}; "
            f"border: 1px solid {ACCENT_YELLOW}; border-radius: 0px; padding: 0 8px; font-size: 11px; font-weight: bold; }}"
            f"QPushButton:hover {{ background-color: {BG_SURFACE}; }}"
        )
        self.btn_cuda_boost.setToolTip(
            "偵測到你的電腦有 NVIDIA 顯示卡！點此一次下載輕量 CUDA 12 加速元件（約 858 MB，免裝 PyTorch），即可讓高準度 AI 對拍加速至 ~4 秒"
        )
        self.btn_cuda_boost.clicked.connect(self._on_cuda_install_clicked)
        self.btn_cuda_boost.setVisible(is_cuda_gpu_present() and not is_cuda_runtime_ready())
        hdr.addWidget(self.btn_cuda_boost)
        root.addLayout(hdr)

        # === 步驟 1：網頁直接爬取乾淨歌詞（可改關鍵字重搜、多來源切換、或手動貼上） ===
        step1_lbl = QLabel("步驟 1｜網頁爬取乾淨歌詞文字（無誤差時間軸，爬完可直接微調或貼上）")
        step1_lbl.setStyleSheet(f"font-size: 12px; font-weight: bold; color: {ACCENT_CYAN};")
        root.addWidget(step1_lbl)

        crawl_row = QHBoxLayout()
        crawl_row.setSpacing(6)
        self.edit_web_title = QLineEdit(str(song.get("title") or "").strip())
        self.edit_web_title.setPlaceholderText("歌名關鍵字...")
        self.edit_web_title.setFixedHeight(30)
        self.edit_web_artist = QLineEdit(str(song.get("artist") or "").strip())
        self.edit_web_artist.setPlaceholderText("原唱（選填，更精準）")
        self.edit_web_artist.setFixedHeight(30)

        self.btn_web_fetch = QPushButton(" 網頁爬歌詞")
        self.btn_web_fetch.setIcon(get_duotone_icon("globe", 14, "cyan"))
        self.btn_web_fetch.setFixedHeight(30)
        self.btn_web_fetch.setCursor(Qt.PointingHandCursor)
        self.btn_web_fetch.setStyleSheet(CYAN_BTN_STYLE + " QPushButton { font-size: 12px; padding: 0 12px; }")
        self.btn_web_fetch.setToolTip("直接從 Genius / Uta-Net / LRCLIB / 網易雲 爬取乾淨純文字歌詞")
        self.btn_web_fetch.clicked.connect(lambda: self._start_web_crawl(auto_align=False))

        btn_clear_in = QPushButton("清空")
        btn_clear_in.setFixedHeight(30)
        btn_clear_in.setStyleSheet("font-size: 11px; padding: 0 9px;")
        btn_clear_in.setCursor(Qt.PointingHandCursor)
        btn_clear_in.clicked.connect(self._clear_plain_lyrics)

        crawl_row.addWidget(self.edit_web_title, 3)
        crawl_row.addWidget(self.edit_web_artist, 2)
        crawl_row.addWidget(self.btn_web_fetch)
        crawl_row.addWidget(btn_clear_in)
        root.addLayout(crawl_row)

        # 多網頁候選來源切換列（爬到結果時自動顯示）
        self.cand_bar = QWidget()
        cand_h = QHBoxLayout(self.cand_bar)
        cand_h.setContentsMargins(0, 0, 0, 0)
        cand_h.setSpacing(6)
        lbl_cand = QLabel("切換網頁版本：")
        lbl_cand.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
        self.cmb_web_candidates = QComboBox()
        self.cmb_web_candidates.setFixedHeight(26)
        self.cmb_web_candidates.currentIndexChanged.connect(self._on_web_candidate_selected)
        cand_h.addWidget(lbl_cand)
        cand_h.addWidget(self.cmb_web_candidates, 1)
        self.cand_bar.setVisible(False)
        root.addWidget(self.cand_bar)

        self.txt_plain = QTextEdit()
        self.txt_plain.setPlaceholderText(
            "點上方「網頁爬歌詞」自動抓乾淨文字，或直接在此貼上歌詞（每行一句，不需時間軸）...\n"
            "• 也可以直接點最下方「一鍵網頁抓詞 ＋ AI 對拍」，自動爬詞並用高準度 AI 對齊這首伴奏！"
        )
        self.txt_plain.setPlainText(strip_lrc_timestamps_to_plain(song.get("lrc_text") or ""))
        self.txt_plain.textChanged.connect(self._refresh_run_btn_label)
        self.txt_plain.setStyleSheet(
            f"QTextEdit {{ background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; "
            f"padding: 8px; color: {TEXT_PRIMARY}; font-size: 12px; }}"
        )
        root.addWidget(self.txt_plain, 3)

        # === 步驟 2：高準度 AI 對齊時間軸進度與結果 ===
        step2_lbl = QLabel("步驟 2｜高準度 AI 對齊原檔時間軸（[開始 -> 結束]，套用前可直接微調）")
        step2_lbl.setStyleSheet(f"font-size: 12px; font-weight: bold; color: {ACCENT_GREEN};")
        root.addWidget(step2_lbl)

        prog_box = QFrame()
        prog_box.setStyleSheet(
            f"QFrame {{ background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; }}"
            "QLabel { border: none; background: transparent; }"
        )
        pv = QVBoxLayout(prog_box)
        pv.setContentsMargins(10, 8, 10, 8)
        pv.setSpacing(6)
        cuda_ok = is_cuda_runtime_ready()
        ready_msg = (
            "就緒：已鎖定高準度 AI (small) ＋ RTX GPU CUDA 4 秒加速，先分離純人聲再精準對齊每句歌詞"
            if cuda_ok
            else "就緒：已鎖定高準度 AI (small)，先分離純人聲再將上方正確歌詞精準對齊至時間軸"
        )
        self.lbl_status = QLabel(ready_msg)
        self.lbl_status.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(6)
        self.progress_bar.setStyleSheet(
            f"QProgressBar {{ background-color: {BG_ELEVATED}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; }}"
            f"QProgressBar::chunk {{ background-color: {ACCENT_CYAN}; }}"
        )
        pv.addWidget(self.lbl_status)
        pv.addWidget(self.progress_bar)
        root.addWidget(prog_box)

        self.txt_result = QTextEdit()
        self.txt_result.setPlaceholderText("完成對拍後，原生 [mm:ss.xx -> mm:ss.xx] 時間軸歌詞會顯示於此...")
        self.txt_result.setStyleSheet(
            f"QTextEdit {{ background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; "
            f"padding: 8px; color: {TEXT_PRIMARY}; font-family: 'Consolas', 'Microsoft JhengHei UI'; font-size: 12px; }}"
        )
        root.addWidget(self.txt_result, 3)

        # 底部操作列
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.btn_run = QPushButton()
        self.btn_run.setIcon(get_duotone_icon("sparkle", 14, "cyan"))
        self.btn_run.setFixedHeight(36)
        self.btn_run.setCursor(Qt.PointingHandCursor)
        self.btn_run.setStyleSheet(PRIMARY_BTN_STYLE)
        self.btn_run.clicked.connect(self._on_run_clicked)

        self.btn_apply = QPushButton(" 套用並儲存 LRC")
        self.btn_apply.setIcon(get_duotone_icon("check", 14, "green"))
        self.btn_apply.setFixedHeight(36)
        self.btn_apply.setCursor(Qt.PointingHandCursor)
        self.btn_apply.setStyleSheet(SUCCESS_BTN_STYLE)
        self.btn_apply.setEnabled(False)
        self.btn_apply.clicked.connect(self._on_apply_clicked)

        btn_close = QPushButton("關閉")
        btn_close.setFixedHeight(36)
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.clicked.connect(self.reject)

        btn_row.addWidget(self.btn_run, 2)
        btn_row.addWidget(self.btn_apply, 2)
        btn_row.addWidget(btn_close, 1)
        root.addLayout(btn_row)

        self._refresh_run_btn_label()
        if not is_ai_lrc_available():
            self.btn_run.setEnabled(False)
            self.lbl_status.setText("未偵測到 faster-whisper 套件，請先安裝後重試")

    def _refresh_run_btn_label(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        if self.txt_plain.toPlainText().strip():
            self.btn_run.setText(" 開始高準度 AI 對拍")
        else:
            self.btn_run.setText(" 一鍵網頁抓詞 ＋ AI 對拍")

    def _clear_plain_lyrics(self) -> None:
        self.txt_plain.clear()
        self._web_candidates = []
        self.cand_bar.setVisible(False)
        self._refresh_run_btn_label()

    def _start_web_crawl(self, auto_align: bool = False) -> None:
        title = self.edit_web_title.text().strip()
        artist = self.edit_web_artist.text().strip()
        if not title:
            QMessageBox.information(self, "網頁爬歌詞", "請先輸入歌名關鍵字再進行網頁爬取。")
            return
        self._auto_align_after_web = bool(auto_align)
        self.btn_web_fetch.setEnabled(False)
        self.btn_web_fetch.setText(" 爬取網頁中...")
        if auto_align:
            self.btn_run.setEnabled(False)
            self.progress_bar.setValue(5)
        self.lbl_status.setText(f"正在從網頁爬取《{title}》純文字歌詞（Genius / Uta-Net / LRCLIB / 網易雲）...")
        self._web_worker = AutoLyricsFetchWorker(title, artist)
        self._web_worker.candidates_ready.connect(self._on_web_crawl_done)
        threading.Thread(target=self._web_worker.run, daemon=True).start()

    def _on_web_crawl_done(self, ok: bool, cands: list, msg: str) -> None:
        if not self.isVisible():
            return
        self.btn_web_fetch.setEnabled(True)
        self.btn_web_fetch.setText(" 網頁爬歌詞")
        auto_go = self._auto_align_after_web
        self._auto_align_after_web = False

        if ok and cands:
            self._web_candidates = list(cands)
            self.cmb_web_candidates.blockSignals(True)
            self.cmb_web_candidates.clear()
            for c in self._web_candidates:
                n_lines = len([x for x in (c.get("lyrics") or "").splitlines() if x.strip()])
                art = f" — {c['artist']}" if c.get("artist") else ""
                self.cmb_web_candidates.addItem(f"[{c.get('source', '網頁')}] {c.get('title', '')}{art}（{n_lines} 句）")
            self.cmb_web_candidates.setCurrentIndex(0)
            self.cmb_web_candidates.blockSignals(False)
            self.cand_bar.setVisible(len(self._web_candidates) > 0)
            self.txt_plain.setPlainText(self._web_candidates[0].get("lyrics", ""))
            self.lbl_status.setText(msg)
            self.btn_run.setEnabled(is_ai_lrc_available())
            if auto_go and is_ai_lrc_available():
                self._launch_ai_alignment(self.txt_plain.toPlainText().strip())
        else:
            self.progress_bar.setValue(0)
            self.lbl_status.setText(msg)
            self.btn_run.setEnabled(is_ai_lrc_available())
            self._refresh_run_btn_label()

    def _on_web_candidate_selected(self, idx: int) -> None:
        if 0 <= idx < len(self._web_candidates):
            self.txt_plain.setPlainText(self._web_candidates[idx].get("lyrics", ""))

    def _on_run_clicked(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.request_cancel()
            self.lbl_status.setText("正在取消 AI 對拍運算...")
            self.btn_run.setEnabled(False)
            return

        audio_p = self.song.get("audio_path") or ""
        if not audio_p or not os.path.exists(audio_p):
            QMessageBox.warning(self, "找不到音檔", "這首歌沒有有效的本機音訊檔案，無法進行 AI 對拍。")
            return

        plain = self.txt_plain.toPlainText().strip()
        if not plain:
            # 尚未填寫歌詞時：自動先走網頁爬詞 → 爬到後直接接高準度 AI 對齊！
            self._start_web_crawl(auto_align=True)
            return

        self._launch_ai_alignment(plain)

    def _launch_ai_alignment(self, plain: str) -> None:
        audio_p = self.song.get("audio_path") or ""
        if not audio_p or not os.path.exists(audio_p):
            QMessageBox.warning(self, "找不到音檔", "這首歌沒有有效的本機音訊檔案，無法進行 AI 對拍。")
            return

        lang = self.cmb_lang.currentData() or "auto"
        self.progress_bar.setValue(6)
        self.lbl_status.setText("正在啟動高準度 AI (small) 對拍引擎...")
        self.btn_run.setEnabled(True)
        self.btn_run.setText(" 取消運算")
        self.btn_run.setIcon(get_duotone_icon("stop", 13, "rose"))
        self.btn_run.setStyleSheet(DANGER_BTN_STYLE)
        self.btn_web_fetch.setEnabled(False)
        self.btn_apply.setEnabled(False)

        w = AILrcGenerateWorker(
            audio_p,
            plain_lyrics=plain,
            language=lang,
            model_size="small",
            song_id=int(self.song.get("id") or 0),
            parent=self,
        )
        w.progress.connect(self._on_progress)
        w.finished_result.connect(self._on_finished)
        self._worker = w
        w.start()

    def _on_progress(self, pct: int, msg: str) -> None:
        self.progress_bar.setValue(max(0, min(100, int(pct))))
        self.lbl_status.setText(msg)

    def _on_finished(self, ok: bool, lrc_text: str, err: str) -> None:
        self._worker = None
        self.btn_run.setEnabled(True)
        self.btn_web_fetch.setEnabled(True)
        self.btn_run.setIcon(get_duotone_icon("sparkle", 14, "cyan"))
        self.btn_run.setStyleSheet(PRIMARY_BTN_STYLE)
        self._refresh_run_btn_label()

        if not ok:
            self.progress_bar.setValue(0)
            self.lbl_status.setText(f"未完成：{err}")
            if "取消" not in (err or ""):
                QMessageBox.warning(self, "AI 對拍失敗", err or "未知錯誤")
            return

        self.progress_bar.setValue(100)
        self.txt_result.setPlainText(lrc_text)
        line_cnt = len([x for x in lrc_text.splitlines() if x.strip()])
        self.lbl_status.setText(f"高準度對拍完成！共 {line_cnt} 行時間軸（點擊「套用並儲存 LRC」立即同步至歌回字幕）")
        self.btn_apply.setEnabled(True)

    def _on_apply_clicked(self) -> None:
        txt = self.txt_result.toPlainText().strip()
        if not txt:
            return
        self.generated_lrc = txt
        self.accept()

    def _on_cuda_install_clicked(self) -> None:
        if self._cuda_worker is not None and self._cuda_worker.isRunning():
            self._cuda_worker.request_cancel()
            self.btn_cuda_boost.setEnabled(False)
            self.lbl_status.setText("正在取消下載 RTX GPU 加速包...")
            return
        if self._worker is not None and self._worker.isRunning():
            return
        ans = QMessageBox.question(
            self,
            "啟用 RTX GPU 4 秒加速",
            "將從官方 PyPI 下載輕量 NVIDIA CUDA 12 加速元件（約 858 MB，僅解壓核心 DLL 至程式資料夾，免裝 Python／PyTorch）。\n\n"
            "下載一次後，高準度 AI 對拍（small）即可從 60 秒加速至約 4 秒。\n是否現在開始下載？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if ans != QMessageBox.Yes:
            return
        self.btn_run.setEnabled(False)
        self.btn_cuda_boost.setText(" 取消下載")
        self.progress_bar.setValue(2)
        self.lbl_status.setText("正在準備下載 RTX GPU CUDA 12 加速包...")
        cw = CudaRuntimeInstallWorker(self)
        cw.progress.connect(self._on_progress)
        cw.finished_result.connect(self._on_cuda_install_finished)
        self._cuda_worker = cw
        cw.start()

    def _on_cuda_install_finished(self, ok: bool, msg: str) -> None:
        self._cuda_worker = None
        self.btn_run.setEnabled(is_ai_lrc_available())
        self.btn_cuda_boost.setEnabled(True)
        if ok:
            self.progress_bar.setValue(100)
            self.btn_cuda_boost.setVisible(False)
            self.lbl_status.setText("RTX GPU CUDA 4 秒加速已啟用！現在可以直接進行高準度快速對拍。")
            QMessageBox.information(self, "安裝完成", "RTX GPU CUDA 12 加速已啟用！現在可以直接進行高速 AI 對拍。")
        else:
            self.progress_bar.setValue(0)
            self.btn_cuda_boost.setText(" 啟用 RTX 4秒加速")
            self.lbl_status.setText(f"CUDA 加速包未完成：{msg}（仍可直接以 CPU 模式對拍）")

    def closeEvent(self, event) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.request_cancel()
            self._worker.wait(1500)
        if self._cuda_worker is not None and self._cuda_worker.isRunning():
            self._cuda_worker.request_cancel()
            self._cuda_worker.wait(1500)
        super().closeEvent(event)


class SongbookExportDialog(QDialog):
    """一鍵匯出內建曲庫為「純文字可點歌單」或「互動搜尋單檔網頁 (.html)」"""

    def __init__(self, db: KaraokeDatabase, cmd_prefix: str = "!點歌", parent=None):
        super().__init__(parent)
        self.db = db
        self.cmd_prefix = (cmd_prefix or "!點歌").strip()
        self.setWindowTitle("[設定] 匯出歌回可點歌單（純文字 / 互動網頁）")
        self.resize(640, 580)
        self.setStyleSheet(MAIN_STYLESHEET)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        # 標題列
        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        ico = QLabel()
        ico.setPixmap(get_duotone_pixmap("music", 18, "purple"))
        lbl_t = QLabel("匯出我的可點歌單給觀眾")
        lbl_t.setStyleSheet(f"font-size: 15px; font-weight: bold; color: {TEXT_PRIMARY};")
        self.lbl_count = QLabel("0 首")
        self.lbl_count.setStyleSheet(
            f"font-size: 11px; font-weight: bold; color: {ACCENT_CYAN}; background-color: {BG_CRUST}; "
            f"border: 1px solid {BORDER_SUBTLE}; padding: 2px 9px;"
        )
        hdr.addWidget(ico)
        hdr.addWidget(lbl_t, 1)
        hdr.addWidget(self.lbl_count)
        root.addLayout(hdr)

        # 基本欄位設定
        r1 = QHBoxLayout()
        r1.setSpacing(8)
        self.edit_title = QLineEdit("歌回可點歌單")
        self.edit_title.setPlaceholderText("歌單標題...")
        self.edit_title.setFixedHeight(32)
        self.edit_title.textChanged.connect(self._refresh_preview)

        self.cmb_scope = QComboBox()
        self.cmb_scope.setFixedHeight(32)
        self.cmb_scope.setFixedWidth(150)
        self.cmb_scope.addItem("全部內建曲庫", "")
        for tg in self.db.get_all_tags():
            self.cmb_scope.addItem(f"僅分類：{tg}", tg)
        self.cmb_scope.currentIndexChanged.connect(self._refresh_preview)

        r1.addWidget(QLabel("標題："))
        r1.addWidget(self.edit_title, 1)
        r1.addWidget(QLabel("範圍："))
        r1.addWidget(self.cmb_scope)
        root.addLayout(r1)

        r2 = QHBoxLayout()
        r2.setSpacing(8)
        self.edit_sub = QLineEdit(f"點擊歌曲可直接複製「{self.cmd_prefix} 歌名」貼至聊天室點歌")
        self.edit_sub.setPlaceholderText("副標題或點歌說明（選填）...")
        self.edit_sub.setFixedHeight(30)
        self.edit_sub.textChanged.connect(self._refresh_preview)
        r2.addWidget(QLabel("說明："))
        r2.addWidget(self.edit_sub, 1)
        root.addLayout(r2)

        opt_row = QHBoxLayout()
        opt_row.setSpacing(14)
        self.chk_group = QCheckBox("純文字依分類標籤分組")
        self.chk_group.setChecked(True)
        self.chk_group.stateChanged.connect(self._refresh_preview)
        self.chk_artist = QCheckBox("顯示原唱名稱")
        self.chk_artist.setChecked(True)
        self.chk_artist.stateChanged.connect(self._refresh_preview)
        opt_row.addWidget(self.chk_group)
        opt_row.addWidget(self.chk_artist)
        opt_row.addStretch()
        root.addLayout(opt_row)

        lbl_prev = QLabel("純文字歌單預覽（可直接貼於 YouTube 資訊欄、置頂留言或 Discord）")
        lbl_prev.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
        root.addWidget(lbl_prev)

        self.txt_preview = QTextEdit()
        self.txt_preview.setReadOnly(True)
        self.txt_preview.setStyleSheet(
            f"QTextEdit {{ background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; "
            f"padding: 8px; color: {TEXT_PRIMARY}; font-size: 12px; }}"
        )
        root.addWidget(self.txt_preview, 1)

        # 操作按鈕列
        btns = QHBoxLayout()
        btns.setSpacing(8)
        self.btn_copy_txt = QPushButton(" 複製純文字歌單")
        self.btn_copy_txt.setIcon(get_duotone_icon("copy", 14, "blue"))
        self.btn_copy_txt.setFixedHeight(36)
        self.btn_copy_txt.setCursor(Qt.PointingHandCursor)
        self.btn_copy_txt.setStyleSheet(PRIMARY_BTN_STYLE)
        self.btn_copy_txt.clicked.connect(self._copy_text)

        self.btn_export_html = QPushButton(" 匯出互動歌單網頁 (.html)")
        self.btn_export_html.setIcon(get_duotone_icon("globe", 14, "green"))
        self.btn_export_html.setFixedHeight(36)
        self.btn_export_html.setCursor(Qt.PointingHandCursor)
        self.btn_export_html.setStyleSheet(SUCCESS_BTN_STYLE)
        self.btn_export_html.setToolTip("產出含即時搜尋、分類篩選與「一鍵複製點歌指令」的精美單檔網頁")
        self.btn_export_html.clicked.connect(self._save_html)

        self.btn_export_txt = QPushButton(" 存成 .txt")
        self.btn_export_txt.setIcon(get_duotone_icon("download", 14, "slate"))
        self.btn_export_txt.setFixedHeight(36)
        self.btn_export_txt.setCursor(Qt.PointingHandCursor)
        self.btn_export_txt.clicked.connect(self._save_txt)

        btns.addWidget(self.btn_copy_txt, 2)
        btns.addWidget(self.btn_export_html, 2)
        btns.addWidget(self.btn_export_txt, 1)
        root.addLayout(btns)

        self._refresh_preview()

    def _filtered_songs(self) -> List[dict]:
        tag = str(self.cmb_scope.currentData() or "")
        return self.db.list_songs(search="", tag=tag or "全部")

    def _refresh_preview(self) -> None:
        songs = self._filtered_songs()
        self.lbl_count.setText(f"共 {len(songs)} 首")
        has_songs = len(songs) > 0
        self.btn_copy_txt.setEnabled(has_songs)
        self.btn_export_html.setEnabled(has_songs)
        self.btn_export_txt.setEnabled(has_songs)
        if not has_songs:
            self.txt_preview.setPlainText("目前篩選範圍內尚無歌曲，請先於歌回控制台匯入歌曲。")
            return
        txt = format_songbook_text(
            songs,
            title=self.edit_title.text().strip(),
            subtitle=self.edit_sub.text().strip(),
            cmd_prefix=self.cmd_prefix,
            group_by_tag=self.chk_group.isChecked(),
            include_artist=self.chk_artist.isChecked(),
        )
        self.txt_preview.setPlainText(txt)

    def _copy_text(self) -> None:
        txt = self.txt_preview.toPlainText().strip()
        if not txt:
            return
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(txt)
        flash_button_success(self.btn_copy_txt, " 已複製歌單！", duration_ms=1400)

    def _save_txt(self) -> None:
        txt = self.txt_preview.toPlainText().strip()
        if not txt:
            return
        default_name = f"{self.edit_title.text().strip() or '可點歌單'}.txt"
        path, _ = QFileDialog.getSaveFileName(self, "儲存純文字可點歌單", default_name, "Text Files (*.txt)")
        if not path:
            return
        with open(path, "w", encoding="utf-8") as f:
            f.write(txt)
        flash_button_success(self.btn_export_txt, " 已儲存", duration_ms=1400)

    def _save_html(self) -> None:
        songs = self._filtered_songs()
        if not songs:
            return
        default_name = f"{self.edit_title.text().strip() or '可點歌單'}.html"
        path, _ = QFileDialog.getSaveFileName(self, "匯出互動式可點歌單網頁", default_name, "HTML Webpage (*.html)")
        if not path:
            return
        html_doc = format_songbook_html(
            songs,
            title=self.edit_title.text().strip(),
            subtitle=self.edit_sub.text().strip(),
            cmd_prefix=self.cmd_prefix,
            include_artist=self.chk_artist.isChecked(),
        )
        with open(path, "w", encoding="utf-8") as f:
            f.write(html_doc)
        flash_button_success(self.btn_export_html, " 網頁已匯出！", duration_ms=1600)
        ans = QMessageBox.question(
            self,
            "歌單網頁已匯出",
            f"已成功匯出互動式歌單網頁：\n{path}\n\n（內建即時搜尋、分類篩選與「一鍵複製 {self.cmd_prefix} 歌名」功能）\n是否立刻用瀏覽器開啟預覽？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if ans == QMessageBox.Yes:
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))


class KaraokeStudioPage(QWidget):
    """嵌入 YTSC Studio 左側邊欄的歌回控制台"""

    def __init__(self, main_app, db_path: str = None):
        super().__init__()
        self.main_app = main_app
        self.db = KaraokeDatabase(db_path=db_path)
        self.audio = KaraokeAudioEngine(self)

        # 狀態
        self._songs_cache: List[dict] = []
        self._current_song: Optional[dict] = None
        self._parsed_lines: List[dict] = []
        self._is_synced_lrc: bool = False
        self._active_line_idx: int = -1
        self._manual_line_idx: int = -1
        self._song_ended: bool = False
        self._line_hidden: bool = False
        self._in_time_gap: bool = False
        self._awaiting_exit: bool = False  # False = 下一按必定進場 (A)；True = 剛進場完，下一按退場 (B)
        self._recording_tap_mode: bool = False
        self._recorded_lines: List[dict] = []
        self._lrc_meta: dict = {}

        self._queue: List[dict] = []
        self._chat_requests: List[dict] = []  # 聊天室點歌審核池
        self._viewer_last_req_ts: Dict[str, float] = {}  # 每位觀眾上次成功點歌時間（冷卻防洗版用）
        self._req_blocked_count: int = 0
        self._global_overlay_backup: Optional[dict] = None  # 切換至專屬風格歌曲前備份全域風格
        self._song_entry_cfg: Optional[dict] = None         # 載入當前歌曲當下的基準風格快照
        self._session_id: str = time.strftime("%Y%m%d_%H%M%S")
        self._stream_start_mono: float = time.monotonic()
        self._current_song_logged: bool = False
        self._current_song_play_sec: float = 0.0
        self._seeking_slider: bool = False
        self._auto_lrc_worker: Optional[AutoLyricsFetchWorker] = None

        # 獨立 OBS 透明視窗與動畫懸停預覽窗
        self.obs_lyrics_win: Optional[OBSLyricsWindow] = None
        self.obs_setlist_win: Optional[OBSSetlistWindow] = None
        self._anim_preview_popup: Optional[LyricsAnimPreviewPopup] = None
        self._anim_preview_pending: Optional[tuple] = None
        self._anim_preview_filters: List[_AnimComboHoverFilter] = []
        self._anim_preview_timer = QTimer(self)
        self._anim_preview_timer.setSingleShot(True)
        self._anim_preview_timer.timeout.connect(self._show_pending_anim_preview)

        self.audio.loaded.connect(self._on_audio_loaded)
        self.audio.state_changed.connect(self._on_audio_state_changed)
        self.audio.playback_finished.connect(self._on_audio_finished)
        self.audio.fade_out_finished.connect(self._on_fade_out_finished)

        self._build_ui()
        self._sync_req_rules_controls()
        self._sync_overlay_style_controls()
        self.refresh_library()
        self.refresh_setlist_ui()

        # 30ms (~33Hz) 同步歌詞與進度條（OBS 視窗內部 60 FPS 平滑內插）
        self._sync_timer = QTimer(self)
        self._sync_timer.timeout.connect(self._on_sync_tick)
        self._sync_timer.start(30)

        # 全域鍵盤事件過濾：支援空白鍵「按一下進、按一下出」或單按換句，避免誤觸其他按鈕
        app_inst = QApplication.instance()
        if app_inst is not None:
            app_inst.installEventFilter(self)

    def _space_mode(self) -> str:
        if hasattr(self, "cmb_space_mode"):
            return str(self.cmb_space_mode.currentData() or "in_out")
        return "in_out"

    def _refresh_space_action_btn(self) -> None:
        if not hasattr(self, "btn_manual_next"):
            return
        mode = self._space_mode()
        if mode == "in_out" and self._awaiting_exit:
            cur_num = max(1, self._manual_line_idx + 1)
            self.btn_manual_next.setText(f" 退場：結束第 {cur_num} 句 [Space]")
            self.btn_manual_next.setStyleSheet(
                f"background-color: rgba(115, 218, 202, 36); color: {ACCENT_CYAN}; "
                f"border: 1px solid {ACCENT_CYAN}; border-radius: 0px; font-size: 12px; font-weight: bold; padding: 0 8px;"
            )
        elif mode == "in_out":
            src = self._recorded_lines if self._recording_tap_mode else self._parsed_lines
            nxt_num = self._manual_line_idx + 2
            if src and 1 <= nxt_num <= len(src):
                self.btn_manual_next.setText(f" 進場：第 {nxt_num} 句 [Space]")
            else:
                self.btn_manual_next.setText(" 進場：下一句 [Space]")
            self.btn_manual_next.setStyleSheet("font-size: 12px; padding: 0 8px;")
        else:
            self.btn_manual_next.setText(" 下一句 [Space]")
            self.btn_manual_next.setStyleSheet("font-size: 12px; padding: 0 8px;")

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.KeyPress and not event.isAutoRepeat() and isinstance(obj, QWidget):
            if self.isVisible():
                win = self.window()
                if win is None or win.isActiveWindow():
                    fw = QApplication.focusWidget()
                    is_typing = isinstance(fw, (QLineEdit, QTextEdit, QSpinBox)) or (
                        isinstance(fw, QComboBox) and fw.isEditable()
                    )
                    if not is_typing:
                        key = event.key()
                        mode = self._space_mode()
                        space_active = self._recording_tap_mode or (mode != "off")
                        has_lines = bool(self._recorded_lines if self._recording_tap_mode else self._parsed_lines)
                        if key == Qt.Key_Space and space_active and has_lines:
                            self.trigger_manual_space_action()
                            return True
                        if key == Qt.Key_Backspace and space_active and has_lines:
                            self.trigger_manual_prev_line()
                            return True
        return super().eventFilter(obj, event)

    def _cfg(self) -> dict:
        return get_karaoke_cfg(self.main_app)

    def _open_bgm_manager(self) -> None:
        if self.main_app and hasattr(self.main_app, "open_bgm_manager"):
            self.main_app.open_bgm_manager()

    def _connect_bgm_quick_badge(self) -> None:
        eng = getattr(self.main_app, "bgm_engine", None) if self.main_app else None
        if eng is None:
            return
        eng.state_changed.connect(self._refresh_bgm_quick_btn)
        eng.settings_changed.connect(self._refresh_bgm_quick_btn)
        self._refresh_bgm_quick_btn()

    def _refresh_bgm_quick_btn(self) -> None:
        if not hasattr(self, "btn_bgm_quick"):
            return
        eng = getattr(self.main_app, "bgm_engine", None) if self.main_app else None
        if eng is None:
            return
        if eng.is_ducked_by_karaoke:
            self.btn_bgm_quick.setText(" BGM 已暫避")
            self.btn_bgm_quick.setIcon(get_duotone_icon("volume", 14, "amber"))
            self.btn_bgm_quick.setStyleSheet(
                f"QPushButton {{ background-color: rgba(212, 194, 163, 24); color: {ACCENT_YELLOW}; "
                f"border: 1px solid {ACCENT_YELLOW}; border-radius: 0px; font-size: 12px; font-weight: bold; padding: 0 10px; }}"
            )
        elif eng.is_active:
            suffix = "·自動關" if eng.auto_pause_on_karaoke else ""
            self.btn_bgm_quick.setText(f" BGM 播放中{suffix}")
            self.btn_bgm_quick.setIcon(get_duotone_icon("volume", 14, "green"))
            self.btn_bgm_quick.setStyleSheet(
                f"QPushButton {{ background-color: rgba(157, 184, 166, 24); color: {ACCENT_GREEN}; "
                f"border: 1px solid {ACCENT_GREEN}; border-radius: 0px; font-size: 12px; font-weight: bold; padding: 0 10px; }}"
            )
        else:
            suffix = "·連動開" if eng.auto_pause_on_karaoke else ""
            self.btn_bgm_quick.setText(f" 開台 BGM{suffix}")
            self.btn_bgm_quick.setIcon(get_duotone_icon("volume", 14, "cyan"))
            self.btn_bgm_quick.setStyleSheet("padding: 0 10px; font-size: 12px;")

    def _open_karaoke_header_menu(self) -> None:
        menu = QMenu(self)
        eng = getattr(self.main_app, "bgm_engine", None) if self.main_app else None
        bgm_label = "開台 BGM 播放器與伴奏自動避讓"
        if eng is not None:
            if eng.is_ducked_by_karaoke:
                bgm_label = "開台 BGM（目前因伴奏暫避中）"
            elif eng.is_active:
                bgm_label = "開台 BGM（播放中 · 點擊管理）"
        act_bgm = menu.addAction(get_duotone_icon("volume", 14, "cyan"), bgm_label)
        act_export = menu.addAction(get_duotone_icon("globe", 14, "blue"), "匯出可點歌單（文字 / 網頁）")
        btn = getattr(self, "btn_karaoke_more", None)
        pos = btn.mapToGlobal(QPoint(0, btn.height() + 4)) if btn is not None else QCursor.pos()
        chosen = menu.exec_(pos)
        if chosen == act_bgm:
            self._open_bgm_manager()
        elif chosen == act_export:
            self.open_songbook_export_dialog()

    def _open_lyrics_more_menu(self) -> None:
        menu = QMenu(self)
        act_fetch = menu.addAction(get_duotone_icon("globe", 14, "cyan"), "爬網頁純文字歌詞")
        act_edit = menu.addAction(get_duotone_icon("edit", 14, "amber"), "手動編輯歌詞")
        menu.addSeparator()
        tap_lbl = "停止並儲存打拍 LRC" if getattr(self, "_recording_tap_mode", False) else "手動打拍錄製時間軸 (LRC)"
        act_tap = menu.addAction(get_duotone_icon("sparkle", 14, "purple"), tap_lbl)
        btn = getattr(self, "btn_lrc_more", None)
        pos = btn.mapToGlobal(QPoint(0, btn.height() + 4)) if btn is not None else QCursor.pos()
        chosen = menu.exec_(pos)
        if chosen == act_fetch:
            self._fetch_lyrics_for_current()
        elif chosen == act_edit:
            self._edit_current_song()
        elif chosen == act_tap:
            self.toggle_tap_record_mode()

    def _open_setlist_more_menu(self) -> None:
        menu = QMenu(self)
        act_log = menu.addAction(get_duotone_icon("plus", 14, "green"), "立即將目前歌曲記一筆")
        act_del = menu.addAction(get_duotone_icon("trash", 14, "rose"), "刪除選取的已唱紀錄")
        menu.addSeparator()
        act_clr = menu.addAction(get_duotone_icon("refresh", 14, "amber"), "清空本場歌單（重開新場）")
        btn = getattr(self, "btn_setlist_more", None)
        pos = btn.mapToGlobal(QPoint(0, btn.height() + 4)) if btn is not None else QCursor.pos()
        chosen = menu.exec_(pos)
        if chosen == act_log:
            self.manual_log_current_song()
        elif chosen == act_del:
            self._delete_selected_setlist_entry()
        elif chosen == act_clr:
            self.reset_session_setlist()

    def _toast(self, msg: str) -> None:
        if self.main_app and hasattr(self.main_app, "show_toast"):
            self.main_app.show_toast(msg)

    def _save_app_cfg(self) -> None:
        if self.main_app and hasattr(self.main_app, "save_config"):
            self.main_app.save_config()

    # ------------------------------------------
    # UI 建置
    # ------------------------------------------
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 18, 24, 18)
        root.setSpacing(14)

        # === 頂部頁面標頭 ===
        hdr = QHBoxLayout()
        hdr.setSpacing(12)

        badge = QLabel()
        badge.setFixedSize(36, 36)
        badge.setAlignment(Qt.AlignCenter)
        badge.setPixmap(get_duotone_pixmap("music", 20, "rose"))
        badge.setStyleSheet(
            f"background-color: {BG_ELEVATED}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px;"
        )
        hdr.addWidget(badge)

        t_col = QVBoxLayout()
        t_col.setSpacing(2)
        lbl_t = QLabel("歌回與歌詞控制台")
        lbl_t.setStyleSheet(f"font-size: 18px; font-weight: bold; color: {TEXT_PRIMARY};")
        lbl_s = QLabel("YouTube 伴奏連結匯入 · 即時 ±6 半音升降 Key · 獨立透明歌詞與本場歌單")
        lbl_s.setStyleSheet(f"font-size: 12px; color: {TEXT_MUTED};")
        t_col.addWidget(lbl_t)
        t_col.addWidget(lbl_s)
        hdr.addLayout(t_col)
        hdr.addStretch()

        self.btn_import_song = QPushButton(" 匯入歌曲")
        self.btn_import_song.setIcon(get_duotone_icon("plus", 15, "blue"))
        self.btn_import_song.setFixedHeight(36)
        self.btn_import_song.setCursor(Qt.PointingHandCursor)
        self.btn_import_song.setStyleSheet(PRIMARY_BTN_STYLE)
        self.btn_import_song.clicked.connect(self.open_import_dialog)

        self.btn_obs_lyrics = QPushButton(" 開啟 OBS 歌詞")
        self.btn_obs_lyrics.setIcon(get_duotone_icon("play", 14, "cyan"))
        self.btn_obs_lyrics.setFixedHeight(36)
        self.btn_obs_lyrics.setCursor(Qt.PointingHandCursor)
        self.btn_obs_lyrics.setStyleSheet(SUCCESS_BTN_STYLE)
        self.btn_obs_lyrics.clicked.connect(self.toggle_obs_lyrics_window)

        self.btn_obs_setlist = QPushButton(" 開啟 OBS 歌單")
        self.btn_obs_setlist.setIcon(get_duotone_icon("music", 14, "purple"))
        self.btn_obs_setlist.setFixedHeight(36)
        self.btn_obs_setlist.setCursor(Qt.PointingHandCursor)
        self.btn_obs_setlist.setStyleSheet(PURPLE_BTN_STYLE)
        self.btn_obs_setlist.clicked.connect(self.toggle_obs_setlist_window)

        self.btn_karaoke_more = QPushButton(" 工具")
        self.btn_karaoke_more.setIcon(get_duotone_icon("settings", 14, "slate"))
        self.btn_karaoke_more.setFixedHeight(36)
        self.btn_karaoke_more.setCursor(Qt.PointingHandCursor)
        self.btn_karaoke_more.setToolTip("開台 BGM 連動管理與匯出可點歌單")
        self.btn_karaoke_more.clicked.connect(self._open_karaoke_header_menu)

        hdr.addWidget(self.btn_import_song)
        hdr.addWidget(self.btn_obs_lyrics)
        hdr.addWidget(self.btn_obs_setlist)
        hdr.addWidget(self.btn_karaoke_more)
        root.addLayout(hdr)
        self._connect_bgm_quick_badge()

        # === 三欄工作區 ===
        body = QHBoxLayout()
        body.setSpacing(14)

        # ------------------------------------------
        # 左欄：內建歌曲庫
        # ------------------------------------------
        lib_card, lib_v, lib_hdr = _make_card_box("music", "rose", "內建歌曲庫", TEXT_PRIMARY)

        self.lbl_lib_count = QLabel("0 首")
        self.lbl_lib_count.setStyleSheet(
            f"font-size: 11px; color: {TEXT_MUTED}; background-color: {BG_CRUST}; "
            f"border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; padding: 2px 8px;"
        )
        lib_hdr.addWidget(self.lbl_lib_count)

        search_row = QHBoxLayout()
        search_row.setSpacing(6)
        self.lib_search_input = QLineEdit()
        self.lib_search_input.setPlaceholderText("搜尋歌名、原唱...")
        self.lib_search_input.setFixedHeight(32)
        self.lib_search_input.textChanged.connect(self.refresh_library)

        self.lib_tag_combo = QComboBox()
        self.lib_tag_combo.setFixedWidth(92)
        self.lib_tag_combo.setFixedHeight(32)
        self.lib_tag_combo.addItem("全部")
        self.lib_tag_combo.currentTextChanged.connect(self.refresh_library)
        search_row.addWidget(self.lib_search_input, 1)
        search_row.addWidget(self.lib_tag_combo)
        lib_v.addLayout(search_row)

        self.lib_list = DroppableLibraryList()
        self.lib_list.setItemDelegate(SongLibraryItemDelegate(self.lib_list))
        self.lib_list.setFocusPolicy(Qt.NoFocus)
        self.lib_list.setMouseTracking(True)
        self.lib_list.setSpacing(2)
        self.lib_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.lib_list.setToolTip("可直接拖曳伴奏與 .lrc 歌詞檔至此清單，雙擊歌曲立即播放")
        self.lib_list.setStyleSheet(
            f"QListWidget {{ background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; "
            f"border-radius: 0px; padding: 4px; color: {TEXT_PRIMARY}; font-size: 12px; }}"
            "QListWidget::item { background: transparent; border: none; padding: 0px; }"
            "QListWidget::item:selected { background: transparent; border: none; }"
            "QListWidget::item:hover { background: transparent; border: none; }"
        )
        self.lib_list.itemDoubleClicked.connect(self._on_lib_double_click)
        self.lib_list.files_dropped.connect(self._on_files_dropped)
        lib_v.addWidget(self.lib_list, 1)

        lib_btns = QHBoxLayout()
        lib_btns.setSpacing(5)
        btn_load = QPushButton(" 播放")
        btn_load.setIcon(get_duotone_icon("play", 13, "green"))
        btn_load.setFixedHeight(30)
        btn_load.setStyleSheet("padding: 0 6px; font-size: 12px;")
        btn_load.clicked.connect(self._load_selected_from_lib)

        btn_enqueue = QPushButton(" 排隊")
        btn_enqueue.setIcon(get_duotone_icon("plus", 13, "blue"))
        btn_enqueue.setFixedHeight(30)
        btn_enqueue.setStyleSheet("padding: 0 6px; font-size: 12px;")
        btn_enqueue.clicked.connect(self._enqueue_selected_from_lib)

        btn_edit_song = QPushButton(" 編輯")
        btn_edit_song.setIcon(get_duotone_icon("edit", 13, "amber"))
        btn_edit_song.setFixedHeight(30)
        btn_edit_song.setStyleSheet("padding: 0 6px; font-size: 12px;")
        btn_edit_song.clicked.connect(self._edit_selected_song)

        btn_del_song = QPushButton(" 刪除")
        btn_del_song.setIcon(get_duotone_icon("trash", 13, "rose"))
        btn_del_song.setFixedHeight(30)
        btn_del_song.setStyleSheet(DANGER_BTN_STYLE)
        btn_del_song.clicked.connect(self._delete_selected_song)

        for b in (btn_load, btn_enqueue, btn_edit_song, btn_del_song):
            b.setCursor(Qt.PointingHandCursor)
            lib_btns.addWidget(b, 1)
        lib_v.addLayout(lib_btns)
        body.addWidget(lib_card, 28)

        # ------------------------------------------
        # 中欄：演唱主控台 + 即時歌詞同步
        # ------------------------------------------
        center_col = QVBoxLayout()
        center_col.setSpacing(12)

        # 中上：播放與音控主卡（清爽雙區對齊）
        deck_card, deck_v, deck_hdr = _make_card_box("mic", "cyan", "演唱主控台", ACCENT_CYAN)
        self.lbl_sync_badge = QLabel("待機中")
        self.lbl_sync_badge.setStyleSheet(
            f"font-size: 11px; font-weight: bold; color: {TEXT_MUTED}; background-color: {BG_CRUST}; "
            f"border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; padding: 2px 8px;"
        )
        deck_hdr.addWidget(self.lbl_sync_badge)

        title_meta = QHBoxLayout()
        title_meta.setSpacing(10)
        self.lbl_now_title = QLabel("尚未選擇歌曲")
        self.lbl_now_title.setStyleSheet(f"font-size: 17px; font-weight: bold; color: {TEXT_PRIMARY};")
        self.lbl_now_artist = QLabel("雙擊左側曲庫或匯入歌曲開始")
        self.lbl_now_artist.setStyleSheet(f"font-size: 12px; color: {TEXT_MUTED};")
        title_meta.addWidget(self.lbl_now_title)
        title_meta.addWidget(self.lbl_now_artist, 1)
        deck_v.addLayout(title_meta)

        # 進度條
        prog_row = QHBoxLayout()
        prog_row.setSpacing(8)
        self.lbl_cur_time = QLabel("00:00")
        self.lbl_cur_time.setStyleSheet(f"font-family: Consolas; font-size: 12px; color: {TEXT_MUTED};")
        self.seek_slider = QSlider(Qt.Horizontal)
        self.seek_slider.setRange(0, 1000)
        self.seek_slider.sliderPressed.connect(self._on_seek_press)
        self.seek_slider.sliderReleased.connect(self._on_seek_release)
        self.lbl_tot_time = QLabel("00:00")
        self.lbl_tot_time.setStyleSheet(f"font-family: Consolas; font-size: 12px; color: {TEXT_MUTED};")
        prog_row.addWidget(self.lbl_cur_time)
        prog_row.addWidget(self.seek_slider, 1)
        prog_row.addWidget(self.lbl_tot_time)
        deck_v.addLayout(prog_row)

        # 播放控制鍵
        trans_row = QHBoxLayout()
        trans_row.setSpacing(6)
        self.btn_restart = QPushButton(" 重唱")
        self.btn_restart.setIcon(get_duotone_icon("refresh", 14, "blue"))
        self.btn_restart.setFixedHeight(36)
        self.btn_restart.clicked.connect(self.restart_song)

        self.btn_play_pause = QPushButton(" 播放伴奏")
        self.btn_play_pause.setIcon(get_duotone_icon("play", 15, "green"))
        self.btn_play_pause.setFixedHeight(36)
        self.btn_play_pause.setStyleSheet(PRIMARY_BTN_STYLE)
        self.btn_play_pause.clicked.connect(self.toggle_play_pause)

        self.btn_fade_out = QPushButton(" 淡出收歌")
        self.btn_fade_out.setIcon(get_duotone_icon("stop", 13, "amber"))
        self.btn_fade_out.setFixedHeight(36)
        self.btn_fade_out.setStyleSheet("padding: 0 8px; font-size: 12px;")
        self.btn_fade_out.setToolTip("2 秒平滑淡出伴奏音量並柔順隱藏字幕")
        self.btn_fade_out.clicked.connect(self.fade_out_song)

        self.btn_next_song = QPushButton(" 下一首")
        self.btn_next_song.setIcon(get_duotone_icon("skip_next", 14, "purple"))
        self.btn_next_song.setFixedHeight(36)
        self.btn_next_song.clicked.connect(self.play_next_in_queue)

        for b in (self.btn_restart, self.btn_play_pause, self.btn_fade_out, self.btn_next_song):
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
        trans_row.addWidget(self.btn_restart, 2)
        trans_row.addWidget(self.btn_play_pause, 4)
        trans_row.addWidget(self.btn_fade_out, 3)
        trans_row.addWidget(self.btn_next_song, 2)
        deck_v.addLayout(trans_row)

        # 精簡雙欄音控區（左：升降 Key + 全域音量 / 右：對拍微調 + 輸出裝置 / 下：一鍵即時去人聲）
        dsp_frame = QFrame()
        dsp_frame.setStyleSheet(
            f"QFrame {{ background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; }}"
            "QLabel { border: none; background: transparent; }"
        )
        dsp_root = QVBoxLayout(dsp_frame)
        dsp_root.setContentsMargins(12, 10, 12, 10)
        dsp_root.setSpacing(9)

        dsp_h = QHBoxLayout()
        dsp_h.setContentsMargins(0, 0, 0, 0)
        dsp_h.setSpacing(14)

        # 左半：升降 Key + 全域統一伴奏音量
        dsp_left = QVBoxLayout()
        dsp_left.setSpacing(8)

        key_row = QHBoxLayout()
        key_row.setSpacing(5)
        lbl_key = QLabel("升降 Key")
        lbl_key.setFixedWidth(54)
        lbl_key.setStyleSheet(f"font-size: 11px; font-weight: bold; color: {TEXT_MUTED};")

        btn_key_down = QPushButton("−1")
        btn_key_down.setFixedSize(36, 28)
        btn_key_down.setStyleSheet("padding: 0; font-size: 12px; font-weight: bold;")
        btn_key_down.setCursor(Qt.PointingHandCursor)
        btn_key_down.clicked.connect(lambda: self.adjust_pitch(-1))

        self.btn_key_value = QPushButton("原 Key")
        self.btn_key_value.setFixedHeight(28)
        self.btn_key_value.setStyleSheet("padding: 0 6px; font-size: 11px; font-weight: bold;")
        self.btn_key_value.setCursor(Qt.PointingHandCursor)
        self.btn_key_value.setToolTip("點擊一鍵恢復原 Key (0)")
        self.btn_key_value.clicked.connect(lambda: self.set_pitch(0))

        btn_key_up = QPushButton("+1")
        btn_key_up.setFixedSize(36, 28)
        btn_key_up.setStyleSheet("padding: 0; font-size: 12px; font-weight: bold;")
        btn_key_up.setCursor(Qt.PointingHandCursor)
        btn_key_up.clicked.connect(lambda: self.adjust_pitch(1))

        key_row.addWidget(lbl_key)
        key_row.addWidget(btn_key_down)
        key_row.addWidget(self.btn_key_value, 1)
        key_row.addWidget(btn_key_up)
        dsp_left.addLayout(key_row)

        vol_row = QHBoxLayout()
        vol_row.setSpacing(6)
        lbl_vol = QLabel("全域音量")
        lbl_vol.setFixedWidth(54)
        lbl_vol.setStyleSheet(f"font-size: 11px; font-weight: bold; color: {TEXT_MUTED};")
        init_vol = int(self._cfg().get("karaoke_volume", 80))
        self.vol_slider = QSlider(Qt.Horizontal)
        self.vol_slider.setRange(0, 100)
        self.vol_slider.setValue(init_vol)
        self.vol_slider.valueChanged.connect(self._on_volume_changed)
        self.audio.set_volume(init_vol)
        self.lbl_vol_val = QLabel(f"{init_vol}%")
        self.lbl_vol_val.setFixedWidth(34)
        self.lbl_vol_val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lbl_vol_val.setStyleSheet(f"font-family: Consolas; font-size: 11px; color: {TEXT_PRIMARY};")
        vol_row.addWidget(lbl_vol)
        vol_row.addWidget(self.vol_slider, 1)
        vol_row.addWidget(self.lbl_vol_val)
        dsp_left.addLayout(vol_row)

        # 中央細分隔線
        dsp_div = QFrame()
        dsp_div.setFixedWidth(1)
        dsp_div.setStyleSheet(f"background-color: {BORDER_SUBTLE}; border: none;")

        # 右半：歌詞對拍微調 + 音訊輸出裝置
        dsp_right = QVBoxLayout()
        dsp_right.setSpacing(8)

        off_row = QHBoxLayout()
        off_row.setSpacing(5)
        lbl_off = QLabel("對拍")
        lbl_off.setFixedWidth(32)
        lbl_off.setStyleSheet(f"font-size: 11px; font-weight: bold; color: {TEXT_MUTED};")
        off_row.addWidget(lbl_off)

        def _adj_off(sign: int) -> None:
            mods = QApplication.keyboardModifiers()
            step = 500 if (mods & Qt.ShiftModifier) else 100
            self.adjust_offset(sign * step)

        btn_off_dn = QPushButton("−0.1")
        btn_off_dn.setFixedSize(42, 28)
        btn_off_dn.setStyleSheet("padding: 0; font-size: 11px; font-weight: bold;")
        btn_off_dn.setCursor(Qt.PointingHandCursor)
        btn_off_dn.setToolTip("提前 0.1 秒（按住 Shift 點擊調整 0.5 秒）")
        btn_off_dn.clicked.connect(lambda: _adj_off(-1))
        off_row.addWidget(btn_off_dn)

        self.btn_offset_value = QPushButton("0.0s")
        self.btn_offset_value.setFixedHeight(28)
        self.btn_offset_value.setStyleSheet("padding: 0 6px; font-size: 11px; font-weight: bold;")
        self.btn_offset_value.setCursor(Qt.PointingHandCursor)
        self.btn_offset_value.setToolTip("點擊重設同步偏移為 0.0s")
        self.btn_offset_value.clicked.connect(lambda: self.set_offset(0))
        off_row.addWidget(self.btn_offset_value, 1)

        btn_off_up = QPushButton("+0.1")
        btn_off_up.setFixedSize(42, 28)
        btn_off_up.setStyleSheet("padding: 0; font-size: 11px; font-weight: bold;")
        btn_off_up.setCursor(Qt.PointingHandCursor)
        btn_off_up.setToolTip("延後 0.1 秒（按住 Shift 點擊調整 0.5 秒）")
        btn_off_up.clicked.connect(lambda: _adj_off(1))
        off_row.addWidget(btn_off_up)
        dsp_right.addLayout(off_row)

        dev_row = QHBoxLayout()
        dev_row.setSpacing(6)
        lbl_dev = QLabel("輸出")
        lbl_dev.setFixedWidth(32)
        lbl_dev.setStyleSheet(f"font-size: 11px; font-weight: bold; color: {TEXT_MUTED};")
        self.device_combo = QComboBox()
        self.device_combo.setFixedHeight(28)
        self.device_combo.setMinimumWidth(80)
        self.device_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self._devices = list_output_devices()
        for dev_id, dev_name in self._devices:
            self.device_combo.addItem(dev_name, dev_id)
        self.device_combo.currentIndexChanged.connect(self._on_device_changed)
        dev_row.addWidget(lbl_dev)
        dev_row.addWidget(self.device_combo, 1)
        dsp_right.addLayout(dev_row)

        dsp_h.addLayout(dsp_left, 1)
        dsp_h.addWidget(dsp_div)
        dsp_h.addLayout(dsp_right, 1)
        dsp_root.addLayout(dsp_h)

        # 下方細線 ＋ 離線 AI 一鍵去人聲（UVR MDX-Net，分離一次永久快取、無縫原唱/伴奏熱切換）
        dsp_hdiv = QFrame()
        dsp_hdiv.setFixedHeight(1)
        dsp_hdiv.setStyleSheet(f"background-color: {BORDER_SUBTLE}; border: none;")
        dsp_root.addWidget(dsp_hdiv)

        vocal_row = QHBoxLayout()
        vocal_row.setContentsMargins(0, 0, 0, 0)
        vocal_row.setSpacing(8)

        self._using_ai_inst = False
        self._ai_vocal_worker = None
        self.audio.set_vocal_remove(False)

        self.btn_ai_vocal = QPushButton(" AI 一鍵去人聲")
        self.btn_ai_vocal.setIcon(get_duotone_icon("sparkle", 14, "cyan"))
        self.btn_ai_vocal.setIconSize(QSize(14, 14))
        self.btn_ai_vocal.setFixedHeight(28)
        self.btn_ai_vocal.setCursor(Qt.PointingHandCursor)
        self.btn_ai_vocal.setFocusPolicy(Qt.NoFocus)
        self.btn_ai_vocal.setStyleSheet(PRIMARY_BTN_STYLE + " QPushButton { padding: 0 12px; font-size: 12px; }")
        self.btn_ai_vocal.setToolTip(
            "使用本機離線 UVR MDX-Net AI 模型去除人聲並永久快取成無損伴奏（免 API、免付費；完成後可一鍵熱切換原曲／純伴奏）"
        )
        self.btn_ai_vocal.clicked.connect(self._on_ai_vocal_clicked)

        self.ai_vocal_progress = QProgressBar()
        self.ai_vocal_progress.setRange(0, 100)
        self.ai_vocal_progress.setValue(0)
        self.ai_vocal_progress.setTextVisible(False)
        self.ai_vocal_progress.setFixedHeight(6)
        self.ai_vocal_progress.setFixedWidth(110)
        self.ai_vocal_progress.setStyleSheet(
            f"QProgressBar {{ background-color: {BG_ELEVATED}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; }}"
            f"QProgressBar::chunk {{ background-color: {ACCENT_CYAN}; }}"
        )
        self.ai_vocal_progress.setVisible(False)

        self.lbl_ai_vocal_status = QLabel("本機離線 AI (UVR MDX-Net) · 分離一次永久快取")
        self.lbl_ai_vocal_status.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")

        vocal_row.addWidget(self.btn_ai_vocal)
        vocal_row.addWidget(self.ai_vocal_progress)
        vocal_row.addWidget(self.lbl_ai_vocal_status, 1)
        dsp_root.addLayout(vocal_row)
        self._refresh_ai_vocal_ui()

        deck_v.addWidget(dsp_frame)
        center_col.addWidget(deck_card)

        # 中下：即時歌詞捲動預覽與點跳／極簡工具列
        lrc_card, lrc_v, lrc_hdr = _make_card_box("layers", "blue", "歌詞與時間軸（點任一句可跳轉）", ACCENT_BLUE)

        self.btn_ai_lrc = QPushButton(" 抓歌詞 ＋ AI 對拍")
        self.btn_ai_lrc.setIcon(get_duotone_icon("sparkle", 13, "cyan"))
        self.btn_ai_lrc.setFixedHeight(26)
        self.btn_ai_lrc.setCursor(Qt.PointingHandCursor)
        self.btn_ai_lrc.setStyleSheet(PRIMARY_BTN_STYLE + " QPushButton { font-size: 11px; padding: 2px 10px; }")
        self.btn_ai_lrc.setToolTip("一鍵從網頁爬取乾淨歌詞並以高準度 AI (small) 對齊至伴奏時間軸")
        self.btn_ai_lrc.clicked.connect(self._open_ai_lrc_dialog)
        lrc_hdr.addWidget(self.btn_ai_lrc)

        self.btn_tap_record = QPushButton("儲存 LRC")
        self.btn_tap_record.setFixedHeight(26)
        self.btn_tap_record.setCursor(Qt.PointingHandCursor)
        self.btn_tap_record.setFocusPolicy(Qt.NoFocus)
        self.btn_tap_record.setVisible(False)
        self.btn_tap_record.clicked.connect(self.toggle_tap_record_mode)
        lrc_hdr.addWidget(self.btn_tap_record)

        self.btn_lrc_more = QPushButton(" 更多")
        self.btn_lrc_more.setIcon(get_duotone_icon("chevron_down", 12, "slate"))
        self.btn_lrc_more.setFixedHeight(26)
        self.btn_lrc_more.setCursor(Qt.PointingHandCursor)
        self.btn_lrc_more.setStyleSheet("font-size: 11px; padding: 2px 9px;")
        self.btn_lrc_more.setToolTip("爬網頁純文字歌詞、手動編輯歌詞、或手動打拍錄製 LRC")
        self.btn_lrc_more.clicked.connect(self._open_lyrics_more_menu)
        lrc_hdr.addWidget(self.btn_lrc_more)

        self.lyrics_preview_list = QListWidget()
        self.lyrics_preview_list.setItemDelegate(NoFocusItemDelegate(self.lyrics_preview_list))
        self.lyrics_preview_list.setFocusPolicy(Qt.NoFocus)
        self.lyrics_preview_list.setStyleSheet(
            f"QListWidget {{ background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; "
            f"border-radius: 0px; padding: 6px; color: {TEXT_MUTED}; font-size: 13px; }}"
            f"QListWidget::item {{ padding: 6px 10px; border-radius: 0px; }}"
            f"QListWidget::item:selected {{ background-color: rgba(122, 162, 247, 42); color: {TEXT_PRIMARY}; font-weight: bold; }}"
            f"QListWidget::item:hover {{ background-color: rgba(255, 255, 255, 10); }}"
        )
        self.lyrics_preview_list.itemClicked.connect(self._on_lyric_line_clicked)
        lrc_v.addWidget(self.lyrics_preview_list, 1)

        # 精簡單列手動翻句 / 一按進出打拍 / 放間奏工具列
        tap_row = QHBoxLayout()
        tap_row.setSpacing(6)
        self.btn_manual_prev = QPushButton("退回")
        self.btn_manual_prev.setFixedHeight(30)
        self.btn_manual_prev.setStyleSheet("font-size: 11px; padding: 0 8px;")
        self.btn_manual_prev.setToolTip("退回上一步 [Backspace]")
        self.btn_manual_prev.setCursor(Qt.PointingHandCursor)
        self.btn_manual_prev.setFocusPolicy(Qt.NoFocus)
        self.btn_manual_prev.clicked.connect(self.trigger_manual_prev_line)

        self.btn_manual_next = QPushButton(" 進場：下一句 [Space]")
        self.btn_manual_next.setIcon(get_duotone_icon("chevron_down", 13, "blue"))
        self.btn_manual_next.setFixedHeight(30)
        self.btn_manual_next.setStyleSheet("font-size: 12px; padding: 0 8px;")
        self.btn_manual_next.setToolTip("Space 進/出模式：第 1 下進場 (A) → 第 2 下退場 (B)（打拍錄製同步記錄每句起訖時間）")
        self.btn_manual_next.setCursor(Qt.PointingHandCursor)
        self.btn_manual_next.setFocusPolicy(Qt.NoFocus)
        self.btn_manual_next.clicked.connect(self.trigger_manual_space_action)

        self.btn_manual_exit = QPushButton("結束本句")
        self.btn_manual_exit.setFixedHeight(30)
        self.btn_manual_exit.setStyleSheet("font-size: 11px; padding: 0 8px;")
        self.btn_manual_exit.setToolTip("立即結束並平滑淡出目前這句字幕；打拍模式下會將此刻記為本句結束時間 B")
        self.btn_manual_exit.setCursor(Qt.PointingHandCursor)
        self.btn_manual_exit.setFocusPolicy(Qt.NoFocus)
        self.btn_manual_exit.clicked.connect(self.trigger_manual_exit_line)

        self.cmb_space_mode = QComboBox()
        self.cmb_space_mode.addItem("Space 進/出", "in_out")
        self.cmb_space_mode.addItem("Space 換句", "next")
        self.cmb_space_mode.addItem("關閉 Space", "off")
        self.cmb_space_mode.setFixedSize(118, 30)
        self.cmb_space_mode.setFocusPolicy(Qt.NoFocus)
        self.cmb_space_mode.setStyleSheet("font-size: 11px;")
        self.cmb_space_mode.setToolTip("切換空白鍵模式：\n• Space 進/出：按一下進場、再按一下退場\n• Space 換句：每按一下直接跳下一句\n• 關閉 Space：停用空白鍵快捷")
        self.cmb_space_mode.currentIndexChanged.connect(lambda _: self._refresh_space_action_btn())

        tap_row.addWidget(self.btn_manual_prev)
        tap_row.addWidget(self.btn_manual_next, 1)
        tap_row.addWidget(self.btn_manual_exit)
        tap_row.addWidget(self.cmb_space_mode)
        lrc_v.addLayout(tap_row)

        center_col.addWidget(lrc_card, 1)
        body.addLayout(center_col, 44)

        # ------------------------------------------
        # 右欄：待唱佇列 + 本場已唱歌單 / 聊天室點歌 / OBS 外觀
        # ------------------------------------------
        self.right_tabs = QTabWidget()
        self.right_tabs.setUsesScrollButtons(False)
        self.right_tabs.setStyleSheet(
            f"QTabWidget::pane {{ border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; "
            f"background-color: {BG_SURFACE}; padding: 10px; }}"
            f"QTabBar::tab {{ background-color: {BG_MANTLE}; color: {TEXT_MUTED}; padding: 7px 8px; "
            f"border-top-left-radius: 8px; border-top-right-radius: 8px; margin-right: 3px; font-weight: bold; font-size: 11px; }}"
            f"QTabBar::tab:selected {{ background-color: {BG_SURFACE}; color: {TEXT_PRIMARY}; "
            f"border-top: 2px solid {ACCENT_PURPLE}; }}"
        )

        # Right Tab 1: 待唱與本場歌單
        setlist_tab = QWidget()
        st_v = QVBoxLayout(setlist_tab)
        st_v.setContentsMargins(2, 4, 2, 2)
        st_v.setSpacing(8)

        # 待唱佇列
        q_hdr = QHBoxLayout()
        lbl_q = QLabel("待唱排程 (Queue)")
        lbl_q.setStyleSheet(f"font-size: 12px; font-weight: bold; color: {ACCENT_BLUE};")
        self.chk_auto_next = QCheckBox("播完自動接下一首")
        self.chk_auto_next.setChecked(False)
        self.chk_auto_next.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
        q_hdr.addWidget(lbl_q)
        q_hdr.addStretch()
        q_hdr.addWidget(self.chk_auto_next)
        st_v.addLayout(q_hdr)

        self.queue_list = QListWidget()
        self.queue_list.setFixedHeight(140)
        self.queue_list.setItemDelegate(NoFocusItemDelegate(self.queue_list))
        self.queue_list.setFocusPolicy(Qt.NoFocus)
        self.queue_list.setStyleSheet(
            f"QListWidget {{ background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; "
            f"border-radius: 0px; padding: 4px; color: {TEXT_PRIMARY}; font-size: 12px; }}"
            f"QListWidget::item {{ padding: 5px 8px; border-radius: 0px; }}"
            f"QListWidget::item:selected {{ background-color: rgba(122, 162, 247, 36); }}"
        )
        self.queue_list.itemDoubleClicked.connect(self._play_selected_queue_item)
        st_v.addWidget(self.queue_list)

        q_btns = QHBoxLayout()
        q_btns.setSpacing(5)
        btn_q_up = QPushButton("上移")
        btn_q_up.setFixedHeight(26)
        btn_q_up.clicked.connect(lambda: self._move_queue_item(-1))
        btn_q_dn = QPushButton("下移")
        btn_q_dn.setFixedHeight(26)
        btn_q_dn.clicked.connect(lambda: self._move_queue_item(1))
        btn_q_rm = QPushButton("移除")
        btn_q_rm.setFixedHeight(26)
        btn_q_rm.clicked.connect(self._remove_queue_item)
        for b in (btn_q_up, btn_q_dn, btn_q_rm):
            b.setCursor(Qt.PointingHandCursor)
            q_btns.addWidget(b, 1)
        st_v.addLayout(q_btns)

        div_r = QFrame()
        div_r.setFixedHeight(1)
        div_r.setStyleSheet(f"background-color: {BORDER_SUBTLE}; border: none; margin: 2px 0;")
        st_v.addWidget(div_r)

        # 本場已唱歌單
        s_hdr = QHBoxLayout()
        lbl_s = QLabel("本場已唱歌單")
        lbl_s.setStyleSheet(f"font-size: 12px; font-weight: bold; color: {ACCENT_PURPLE};")
        self.lbl_sung_count = QLabel("0 首")
        self.lbl_sung_count.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
        self.btn_setlist_more = QPushButton("⋯")
        self.btn_setlist_more.setFixedSize(26, 22)
        self.btn_setlist_more.setCursor(Qt.PointingHandCursor)
        self.btn_setlist_more.setStyleSheet("padding: 0; font-size: 12px;")
        self.btn_setlist_more.setToolTip("記一筆、刪除選取或重開新場")
        self.btn_setlist_more.clicked.connect(self._open_setlist_more_menu)
        s_hdr.addWidget(lbl_s)
        s_hdr.addStretch()
        s_hdr.addWidget(self.lbl_sung_count)
        s_hdr.addWidget(self.btn_setlist_more)
        st_v.addLayout(s_hdr)

        self.setlist_widget = QListWidget()
        self.setlist_widget.setItemDelegate(NoFocusItemDelegate(self.setlist_widget))
        self.setlist_widget.setFocusPolicy(Qt.NoFocus)
        self.setlist_widget.setStyleSheet(
            f"QListWidget {{ background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; "
            f"border-radius: 0px; padding: 4px; color: {TEXT_PRIMARY}; font-size: 12px; }}"
            f"QListWidget::item {{ padding: 5px 8px; border-radius: 0px; }}"
            f"QListWidget::item:selected {{ background-color: rgba(200, 162, 232, 36); }}"
        )
        st_v.addWidget(self.setlist_widget, 1)

        export_row = QHBoxLayout()
        export_row.setSpacing(6)
        self.btn_copy_yt_ts = QPushButton(" 複製時間軸")
        self.btn_copy_yt_ts.setIcon(get_duotone_icon("copy", 13, "purple"))
        self.btn_copy_yt_ts.setFixedHeight(32)
        self.btn_copy_yt_ts.setCursor(Qt.PointingHandCursor)
        self.btn_copy_yt_ts.setStyleSheet(PURPLE_BTN_STYLE)
        self.btn_copy_yt_ts.clicked.connect(self.copy_youtube_setlist)

        self.btn_setlist_poster = QPushButton(" 歌單海報")
        self.btn_setlist_poster.setIcon(get_duotone_icon("sparkle", 13, "amber"))
        self.btn_setlist_poster.setFixedHeight(32)
        self.btn_setlist_poster.setCursor(Qt.PointingHandCursor)
        self.btn_setlist_poster.setStyleSheet(AMBER_BTN_STYLE)
        self.btn_setlist_poster.setToolTip("一鍵生成本場歌回歌單海報圖（可發 X / 社群貼文）")
        self.btn_setlist_poster.clicked.connect(self.open_setlist_poster_dialog)

        export_row.addWidget(self.btn_copy_yt_ts, 1)
        export_row.addWidget(self.btn_setlist_poster, 1)
        st_v.addLayout(export_row)

        # Right Tab 1.5: 聊天室點歌審核池 (!點歌 歌名)
        req_tab = QWidget()
        req_v = QVBoxLayout(req_tab)
        req_v.setContentsMargins(2, 4, 2, 2)
        req_v.setSpacing(8)

        req_top = QHBoxLayout()
        req_top.setSpacing(6)
        self.chk_req_enabled = QCheckBox("接收聊天室點歌")
        self.chk_req_enabled.setChecked(True)
        self.chk_req_enabled.setStyleSheet(f"font-size: 12px; font-weight: bold; color: {ACCENT_GREEN};")
        self.chk_req_enabled.stateChanged.connect(self._on_req_rules_changed)
        self.req_cmd_input = QLineEdit("!點歌")
        self.req_cmd_input.setFixedSize(72, 26)
        self.req_cmd_input.setPlaceholderText("!點歌")
        self.req_cmd_input.setToolTip("聊天室點歌指令前綴（例如 !點歌 歌名）")
        self.req_cmd_input.textChanged.connect(self._on_req_rules_changed)
        req_top.addWidget(self.chk_req_enabled, 1)
        req_top.addWidget(self.req_cmd_input)
        req_v.addLayout(req_top)

        self.chk_req_vip_only = QCheckBox("僅限會員或贊助 (SC) 觀眾點歌")
        self.chk_req_vip_only.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
        self.chk_req_vip_only.stateChanged.connect(self._on_req_rules_changed)
        self.chk_req_lib_only = QCheckBox("只接收內建曲庫裡有的歌曲")
        self.chk_req_lib_only.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
        self.chk_req_lib_only.stateChanged.connect(self._on_req_rules_changed)
        req_v.addWidget(self.chk_req_vip_only)
        req_v.addWidget(self.chk_req_lib_only)

        # 點歌防洗版與會員加額規則微卡
        rules_box = QFrame()
        rules_box.setStyleSheet(
            f"QFrame {{ background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; }}"
            "QLabel { border: none; background: transparent; }"
            "QCheckBox { border: none; background: transparent; }"
        )
        rv = QVBoxLayout(rules_box)
        rv.setContentsMargins(8, 6, 8, 6)
        rv.setSpacing(5)

        r_lim = QHBoxLayout()
        r_lim.setSpacing(4)
        lbl_max = QLabel("上限")
        lbl_max.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
        self.spn_req_max = QSpinBox()
        self.spn_req_max.setRange(0, 20)
        self.spn_req_max.setValue(2)
        self.spn_req_max.setSpecialValueText("不限")
        self.spn_req_max.setSuffix(" 首")
        self.spn_req_max.setFixedHeight(24)
        self.spn_req_max.setToolTip("每位一般觀眾同時在「審核池＋待唱佇列」中最多可點的歌數（0＝不限；SC 不受限）")
        self.spn_req_max.valueChanged.connect(self._on_req_rules_changed)

        lbl_bonus = QLabel("會員")
        lbl_bonus.setStyleSheet(f"font-size: 11px; color: {ACCENT_PURPLE};")
        self.spn_req_member_bonus = QSpinBox()
        self.spn_req_member_bonus.setRange(0, 20)
        self.spn_req_member_bonus.setValue(2)
        self.spn_req_member_bonus.setPrefix("+")
        self.spn_req_member_bonus.setSuffix(" 首")
        self.spn_req_member_bonus.setFixedHeight(24)
        self.spn_req_member_bonus.setToolTip("頻道會員在一般上限之外，額外增加的可點歌數")
        self.spn_req_member_bonus.valueChanged.connect(self._on_req_rules_changed)

        r_lim.addWidget(lbl_max)
        r_lim.addWidget(self.spn_req_max, 1)
        r_lim.addWidget(lbl_bonus)
        r_lim.addWidget(self.spn_req_member_bonus, 1)
        rv.addLayout(r_lim)

        r_cd = QHBoxLayout()
        r_cd.setSpacing(6)
        lbl_cd = QLabel("冷卻")
        lbl_cd.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
        self.spn_req_cooldown = QSpinBox()
        self.spn_req_cooldown.setRange(0, 600)
        self.spn_req_cooldown.setSingleStep(15)
        self.spn_req_cooldown.setValue(60)
        self.spn_req_cooldown.setSpecialValueText("無")
        self.spn_req_cooldown.setSuffix(" 秒")
        self.spn_req_cooldown.setFixedHeight(24)
        self.spn_req_cooldown.setToolTip("同一位觀眾兩次點歌的最短間隔秒數（0＝不冷卻；SC 不受限）")
        self.spn_req_cooldown.valueChanged.connect(self._on_req_rules_changed)

        self.chk_req_block_sung = QCheckBox("擋本場已唱")
        self.chk_req_block_sung.setChecked(True)
        self.chk_req_block_sung.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
        self.chk_req_block_sung.setToolTip("自動過濾本場已經唱過的歌曲（SC 贊助不受限）")
        self.chk_req_block_sung.stateChanged.connect(self._on_req_rules_changed)

        r_cd.addWidget(lbl_cd)
        r_cd.addWidget(self.spn_req_cooldown, 1)
        r_cd.addWidget(self.chk_req_block_sung)
        rv.addLayout(r_cd)
        req_v.addWidget(rules_box)

        self.lbl_req_hint = QLabel("SC 自動置頂且不受上限／冷卻限制，允許後加入待唱")
        self.lbl_req_hint.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
        self.lbl_req_hint.setWordWrap(True)
        req_v.addWidget(self.lbl_req_hint)

        self.request_list = QListWidget()
        self.request_list.setItemDelegate(NoFocusItemDelegate(self.request_list))
        self.request_list.setFocusPolicy(Qt.NoFocus)
        self.request_list.setStyleSheet(
            f"QListWidget {{ background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; "
            f"border-radius: 0px; padding: 4px; color: {TEXT_PRIMARY}; font-size: 12px; }}"
            f"QListWidget::item {{ padding: 6px 8px; border-radius: 0px; }}"
            f"QListWidget::item:selected {{ background-color: rgba(143, 212, 174, 36); color: {TEXT_PRIMARY}; }}"
        )
        self.request_list.itemDoubleClicked.connect(lambda _it: self.approve_selected_request())
        req_v.addWidget(self.request_list, 1)

        req_act1 = QHBoxLayout()
        req_act1.setSpacing(6)
        btn_req_ok = QPushButton(" 允許排隊")
        btn_req_ok.setIcon(get_duotone_icon("check", 13, "green"))
        btn_req_ok.setFixedHeight(30)
        btn_req_ok.setStyleSheet(SUCCESS_BTN_STYLE)
        btn_req_ok.clicked.connect(self.approve_selected_request)

        btn_req_play = QPushButton(" 立即播")
        btn_req_play.setIcon(get_duotone_icon("play", 13, "blue"))
        btn_req_play.setFixedHeight(30)
        btn_req_play.setStyleSheet(PRIMARY_BTN_STYLE)
        btn_req_play.clicked.connect(self.play_selected_request)
        req_act1.addWidget(btn_req_ok, 1)
        req_act1.addWidget(btn_req_play, 1)
        req_v.addLayout(req_act1)

        req_act2 = QHBoxLayout()
        req_act2.setSpacing(6)
        btn_req_del = QPushButton("婉拒移除")
        btn_req_del.setFixedHeight(26)
        btn_req_del.clicked.connect(self.reject_selected_request)
        btn_req_clr = QPushButton("清空全部")
        btn_req_clr.setFixedHeight(26)
        btn_req_clr.clicked.connect(self.clear_all_requests)
        btn_req_export = QPushButton("匯出歌單")
        btn_req_export.setFixedHeight(26)
        btn_req_export.setToolTip("一鍵匯出可點歌單（純文字 / 互動搜尋網頁）給觀眾看")
        btn_req_export.clicked.connect(self.open_songbook_export_dialog)
        for b in (btn_req_ok, btn_req_play, btn_req_del, btn_req_clr, btn_req_export):
            b.setCursor(Qt.PointingHandCursor)
        req_act2.addWidget(btn_req_del, 1)
        req_act2.addWidget(btn_req_clr, 1)
        req_act2.addWidget(btn_req_export, 1)
        req_v.addLayout(req_act2)

        # Right Tab 2: OBS 視窗外觀設定
        style_scroll = QScrollArea()
        style_scroll.setWidgetResizable(True)
        style_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        style_scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        style_inner = QWidget()
        style_inner.setObjectName("ytsc_scroll_host")
        style_inner.setStyleSheet("#ytsc_scroll_host { background: transparent; }")
        sty_v = QVBoxLayout(style_inner)
        sty_v.setContentsMargins(2, 4, 6, 4)
        sty_v.setSpacing(10)

        # 統一預設風格選單 ＋ 自訂風格存檔
        self.preset_bar = StylePresetBar(
            self.main_app,
            "karaoke_overlay",
            self._capture_overlay_preset,
            self._apply_overlay_preset,
            compact=True,
        )
        sty_v.addWidget(self.preset_bar)

        # 每首歌專屬字幕風格記憶區
        song_sty_box = QFrame()
        song_sty_box.setStyleSheet(
            f"QFrame {{ background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; }}"
            "QLabel, QCheckBox { border: none; background: transparent; }"
        )
        ss_v = QVBoxLayout(song_sty_box)
        ss_v.setContentsMargins(9, 8, 9, 8)
        ss_v.setSpacing(6)
        self.lbl_song_style_state = QLabel("專屬風格：目前歌曲使用全域預設")
        self.lbl_song_style_state.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
        ss_v.addWidget(self.lbl_song_style_state)

        ss_btns = QHBoxLayout()
        ss_btns.setSpacing(5)
        self.btn_save_song_style = QPushButton("記為此歌專屬")
        self.btn_save_song_style.setFixedHeight(26)
        self.btn_save_song_style.setStyleSheet("font-size: 11px; padding: 0 6px;")
        self.btn_save_song_style.setCursor(Qt.PointingHandCursor)
        self.btn_save_song_style.clicked.connect(self.save_current_song_style_preset)

        self.btn_clear_song_style = QPushButton("清除專屬")
        self.btn_clear_song_style.setFixedHeight(26)
        self.btn_clear_song_style.setStyleSheet("font-size: 11px; padding: 0 6px;")
        self.btn_clear_song_style.setCursor(Qt.PointingHandCursor)
        self.btn_clear_song_style.clicked.connect(self.clear_current_song_style_preset)
        ss_btns.addWidget(self.btn_save_song_style, 3)
        ss_btns.addWidget(self.btn_clear_song_style, 2)
        ss_v.addLayout(ss_btns)

        self.chk_auto_song_style = QCheckBox("切歌時自動套用該曲專屬風格")
        self.chk_auto_song_style.setChecked(True)
        self.chk_auto_song_style.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
        ss_v.addWidget(self.chk_auto_song_style)
        sty_v.addWidget(song_sty_box)

        lrc_sec_row = QHBoxLayout()
        lbl_l_sec = QLabel("OBS 透明歌詞視窗")
        lbl_l_sec.setStyleSheet(f"font-size: 12px; font-weight: bold; color: {ACCENT_CYAN};")
        self.btn_random_style = QPushButton(" 隨機外觀")
        self.btn_random_style.setIcon(get_duotone_icon("sparkle", 13, "amber"))
        self.btn_random_style.setFixedHeight(26)
        self.btn_random_style.setStyleSheet("font-size: 11px; padding: 2px 8px;")
        self.btn_random_style.setCursor(Qt.PointingHandCursor)
        self.btn_random_style.setToolTip("懶人一鍵隨機搭配方向、特效、動畫與配色")
        self.btn_random_style.clicked.connect(self.randomize_overlay_style)
        lrc_sec_row.addWidget(lbl_l_sec)
        lrc_sec_row.addStretch()
        lrc_sec_row.addWidget(self.btn_random_style)
        sty_v.addLayout(lrc_sec_row)

        # 排版方向（橫式 / 直式 / 隨機）
        orient_row = QHBoxLayout()
        orient_row.setSpacing(6)
        orient_row.addWidget(QLabel("方向："))
        self.cmb_lyrics_orient = QComboBox()
        self.cmb_lyrics_orient.addItem("橫式字幕", "horizontal")
        self.cmb_lyrics_orient.addItem("直式字幕（日系 MV）", "vertical")
        self.cmb_lyrics_orient.addItem("隨機直橫切換", "random")
        self.cmb_lyrics_orient.setFixedHeight(28)
        self.cmb_lyrics_orient.currentIndexChanged.connect(self._on_orient_changed)
        orient_row.addWidget(self.cmb_lyrics_orient, 1)
        sty_v.addLayout(orient_row)

        # 進場動畫（支援懶人每句隨機＋懸停 1 秒即時預覽）
        anim_row = QHBoxLayout()
        anim_row.setSpacing(6)
        anim_row.addWidget(QLabel("進場："))
        self.cmb_lyrics_anim = QComboBox()
        for code, label in LYRICS_ENTER_ANIM_LABELS.items():
            self.cmb_lyrics_anim.addItem(label, code)
        self.cmb_lyrics_anim.setFixedHeight(28)
        self.cmb_lyrics_anim.setToolTip("滑鼠停在此處或展開選項上 1 秒，即時預覽進場動畫")
        self.cmb_lyrics_anim.currentIndexChanged.connect(self._on_overlay_cfg_changed)
        self.cmb_lyrics_anim.highlighted[int].connect(
            lambda idx: self._on_anim_combo_highlighted("enter", self.cmb_lyrics_anim, idx)
        )
        anim_row.addWidget(self.cmb_lyrics_anim, 1)
        sty_v.addLayout(anim_row)

        # 退場動畫（獨立選擇，支援雜訊消散、錯落彈散等＋懸停 1 秒即時預覽）
        exit_anim_row = QHBoxLayout()
        exit_anim_row.setSpacing(6)
        exit_anim_row.addWidget(QLabel("退場："))
        self.cmb_lyrics_exit_anim = QComboBox()
        for code, label in LYRICS_EXIT_ANIM_LABELS.items():
            self.cmb_lyrics_exit_anim.addItem(label, code)
        self.cmb_lyrics_exit_anim.setFixedHeight(28)
        self.cmb_lyrics_exit_anim.setToolTip("滑鼠停在此處或展開選項上 1 秒，即時預覽退場動畫")
        self.cmb_lyrics_exit_anim.currentIndexChanged.connect(self._on_overlay_cfg_changed)
        self.cmb_lyrics_exit_anim.highlighted[int].connect(
            lambda idx: self._on_anim_combo_highlighted("exit", self.cmb_lyrics_exit_anim, idx)
        )
        exit_anim_row.addWidget(self.cmb_lyrics_exit_anim, 1)
        sty_v.addLayout(exit_anim_row)

        for _kind, _cmb_anim in (("enter", self.cmb_lyrics_anim), ("exit", self.cmb_lyrics_exit_anim)):
            _hf = _AnimComboHoverFilter(self, _kind, _cmb_anim)
            _cmb_anim.installEventFilter(_hf)
            _cmb_anim.view().installEventFilter(_hf)
            self._anim_preview_filters.append(_hf)

        # 呈現版型
        style_row = QHBoxLayout()
        style_row.setSpacing(6)
        style_row.addWidget(QLabel("版型："))
        self.cmb_lyrics_style = QComboBox()
        self.cmb_lyrics_style.addItem("三行聚焦流（推薦）", "focus_3line")
        self.cmb_lyrics_style.addItem("卡拉 OK 進度掃色", "karaoke_sweep")
        self.cmb_lyrics_style.addItem("簡約單雙行浮現", "minimal_dual")
        self.cmb_lyrics_style.setFixedHeight(28)
        self.cmb_lyrics_style.currentIndexChanged.connect(self._on_overlay_cfg_changed)
        style_row.addWidget(self.cmb_lyrics_style, 1)
        sty_v.addLayout(style_row)

        # 歌詞字體選擇（完整系統字體下拉選單 + 載入 .ttf/.otf）
        lfont_row = QHBoxLayout()
        lfont_row.setSpacing(5)
        lfont_row.addWidget(QLabel("字體："))
        self.cmb_lyrics_font = QComboBox()
        self.cmb_lyrics_font.setFixedHeight(30)
        self.cmb_lyrics_font.setMinimumWidth(80)
        self.cmb_lyrics_font.setMaxVisibleItems(16)
        self.cmb_lyrics_font.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self._populate_font_combo(self.cmb_lyrics_font)
        self.cmb_lyrics_font.currentIndexChanged.connect(self._on_overlay_cfg_changed)
        btn_load_lfont = QPushButton("字體檔")
        btn_load_lfont.setFixedSize(56, 30)
        btn_load_lfont.setStyleSheet("font-size: 11px; padding: 0 6px;")
        btn_load_lfont.setCursor(Qt.PointingHandCursor)
        btn_load_lfont.setToolTip("載入本機 .ttf / .otf 自訂字體檔")
        btn_load_lfont.clicked.connect(lambda: self._pick_custom_font_file("lyrics"))
        lfont_row.addWidget(self.cmb_lyrics_font, 1)
        lfont_row.addWidget(btn_load_lfont)
        sty_v.addLayout(lfont_row)

        self.sld_lyrics_size = LabeledSliderWidget("歌詞字體大小", 18, 64, 34)
        self.sld_lyrics_size.valueChanged.connect(self._on_overlay_cfg_changed)
        sty_v.addWidget(self.sld_lyrics_size)

        self.sld_lyrics_spacing = LabeledSliderWidget("字距微調 (px)", -4, 24, 0)
        self.sld_lyrics_spacing.valueChanged.connect(self._on_overlay_cfg_changed)
        sty_v.addWidget(self.sld_lyrics_spacing)

        self.sld_lyrics_speed = LabeledSliderWidget("動畫速度 (%)", 30, 250, 100)
        self.sld_lyrics_speed.valueChanged.connect(self._on_overlay_cfg_changed)
        sty_v.addWidget(self.sld_lyrics_speed)

        self.sld_lyrics_outline = LabeledSliderWidget("描邊粗細", 0, 12, 5)
        self.sld_lyrics_outline.valueChanged.connect(self._on_overlay_cfg_changed)
        sty_v.addWidget(self.sld_lyrics_outline)

        align_row = QHBoxLayout()
        align_row.setSpacing(6)
        align_row.addWidget(QLabel("對齊："))
        self.cmb_lyrics_align = QComboBox()
        self.cmb_lyrics_align.addItem("置中", "center")
        self.cmb_lyrics_align.addItem("靠左", "left")
        self.cmb_lyrics_align.addItem("靠右", "right")
        self.cmb_lyrics_align.setFixedHeight(28)
        self.cmb_lyrics_align.currentIndexChanged.connect(self._on_overlay_cfg_changed)
        align_row.addWidget(self.cmb_lyrics_align, 1)
        sty_v.addLayout(align_row)

        color_row = QHBoxLayout()
        color_row.setSpacing(6)
        self.btn_lrc_accent = QPushButton(" 柔光主色")
        self.btn_lrc_accent.setFixedHeight(30)
        self.btn_lrc_accent.setCursor(Qt.PointingHandCursor)
        self.btn_lrc_accent.clicked.connect(lambda: self._pick_overlay_color("lyrics_accent", self.btn_lrc_accent))
        self.btn_lrc_text = QPushButton(" 文字色")
        self.btn_lrc_text.setFixedHeight(30)
        self.btn_lrc_text.setCursor(Qt.PointingHandCursor)
        self.btn_lrc_text.clicked.connect(lambda: self._pick_overlay_color("lyrics_text_color", self.btn_lrc_text))
        color_row.addWidget(self.btn_lrc_accent, 1)
        color_row.addWidget(self.btn_lrc_text, 1)
        sty_v.addLayout(color_row)

        self.chk_show_sub = QCheckBox("顯示雙語／羅馬拼音副行")
        self.chk_show_sub.stateChanged.connect(self._on_overlay_cfg_changed)
        self.chk_show_intro_info = QCheckBox("前奏自動顯示歌名與演唱資訊")
        self.chk_show_intro_info.setToolTip("在每首歌第一句開唱前，於 OBS 歌詞視窗以 MV 片頭風格顯示歌名、原唱與升降 Key，接近開唱自動淡出")
        self.chk_show_intro_info.stateChanged.connect(self._on_overlay_cfg_changed)
        self.chk_hide_idle = QCheckBox("未播歌時隱藏歌詞框")
        self.chk_hide_idle.stateChanged.connect(self._on_overlay_cfg_changed)
        sty_v.addWidget(self.chk_show_sub)
        sty_v.addWidget(self.chk_show_intro_info)
        sty_v.addWidget(self.chk_hide_idle)

        div_s = QFrame()
        div_s.setFixedHeight(1)
        div_s.setStyleSheet(f"background-color: {BORDER_SUBTLE}; border: none; margin: 4px 0;")
        sty_v.addWidget(div_s)

        lbl_sl_sec = QLabel("OBS 歌名與歌單視窗")
        lbl_sl_sec.setStyleSheet(f"font-size: 12px; font-weight: bold; color: {ACCENT_PURPLE};")
        sty_v.addWidget(lbl_sl_sec)

        self.cmb_setlist_mode = QComboBox()
        self.cmb_setlist_mode.addItem("歌名 ＋ 本場已唱歌單", "both")
        self.cmb_setlist_mode.addItem("僅顯示正在播放歌名", "now_only")
        self.cmb_setlist_mode.addItem("完整（歌名＋已唱＋待唱）", "full")
        self.cmb_setlist_mode.setFixedHeight(30)
        self.cmb_setlist_mode.currentIndexChanged.connect(self._on_overlay_cfg_changed)
        sty_v.addWidget(self.cmb_setlist_mode)

        sfont_row = QHBoxLayout()
        sfont_row.setSpacing(5)
        sfont_row.addWidget(QLabel("字體："))
        self.cmb_setlist_font = QComboBox()
        self.cmb_setlist_font.setFixedHeight(30)
        self.cmb_setlist_font.setMinimumWidth(80)
        self.cmb_setlist_font.setMaxVisibleItems(16)
        self.cmb_setlist_font.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self._populate_font_combo(self.cmb_setlist_font)
        self.cmb_setlist_font.currentIndexChanged.connect(self._on_overlay_cfg_changed)
        btn_load_sfont = QPushButton("字體檔")
        btn_load_sfont.setFixedSize(56, 30)
        btn_load_sfont.setStyleSheet("font-size: 11px; padding: 0 6px;")
        btn_load_sfont.setCursor(Qt.PointingHandCursor)
        btn_load_sfont.setToolTip("載入本機 .ttf / .otf 自訂字體檔給歌單視窗")
        btn_load_sfont.clicked.connect(lambda: self._pick_custom_font_file("setlist"))
        sfont_row.addWidget(self.cmb_setlist_font, 1)
        sfont_row.addWidget(btn_load_sfont)
        sty_v.addLayout(sfont_row)

        for _cmb in (
            self.cmb_lyrics_orient,
            self.cmb_lyrics_anim,
            self.cmb_lyrics_exit_anim,
            self.cmb_lyrics_style,
            self.cmb_lyrics_align,
            self.cmb_setlist_mode,
        ):
            _cmb.setMinimumWidth(80)
            _cmb.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)

        self.btn_setlist_accent = QPushButton(" 歌單主題色")
        self.btn_setlist_accent.setFixedHeight(30)
        self.btn_setlist_accent.setCursor(Qt.PointingHandCursor)
        self.btn_setlist_accent.clicked.connect(lambda: self._pick_overlay_color("setlist_accent", self.btn_setlist_accent))
        sty_v.addWidget(self.btn_setlist_accent)

        self.chk_show_key_badge = QCheckBox("歌名膠囊顯示升降 Key 標籤")
        self.chk_show_key_badge.stateChanged.connect(self._on_overlay_cfg_changed)
        sty_v.addWidget(self.chk_show_key_badge)

        sty_v.addStretch()
        style_scroll.setWidget(style_inner)

        self.right_tabs.addTab(setlist_tab, get_duotone_icon("music", 13, "purple"), " 歌單")
        self.right_tabs.addTab(req_tab, get_duotone_icon("chat", 13, "green"), " 點歌")
        self.right_tabs.addTab(style_scroll, get_duotone_icon("palette", 13, "cyan"), " 外觀")
        body.addWidget(self.right_tabs, 29)

        root.addLayout(body, 1)

    # ------------------------------------------
    # 歌曲庫 CRUD 與拖放匯入
    # ------------------------------------------
    def refresh_library(self) -> None:
        selected_sid = self._selected_lib_song_id()
        scroll_val = self.lib_list.verticalScrollBar().value() if hasattr(self, "lib_list") else 0

        cur_tag = self.lib_tag_combo.currentText() if hasattr(self, "lib_tag_combo") else "全部"
        all_tags = ["全部"] + self.db.get_all_tags()
        self.lib_tag_combo.blockSignals(True)
        self.lib_tag_combo.clear()
        self.lib_tag_combo.addItems(all_tags)
        idx = self.lib_tag_combo.findText(cur_tag)
        self.lib_tag_combo.setCurrentIndex(max(0, idx))
        self.lib_tag_combo.blockSignals(False)

        songs = self.db.list_songs(
            search=self.lib_search_input.text().strip(),
            tag=self.lib_tag_combo.currentText(),
        )
        self._songs_cache = songs
        self.lbl_lib_count.setText(f"{len(songs)} 首")

        playing_sid = self._current_song["id"] if self._current_song else None
        self.lib_list.setUpdatesEnabled(False)
        self.lib_list.clear()
        restore_row = -1
        for row_idx, s in enumerate(songs):
            sid = s["id"]
            title = (s.get("title") or "未命名").strip()
            artist = (s.get("artist") or "").strip()
            raw_lrc = (s.get("lrc_text") or "").strip()
            _, is_sync = parse_lrc(raw_lrc) if raw_lrc else ([], False)
            lrc_kind = "sync" if (raw_lrc and is_sync) else ("plain" if raw_lrc else "none")
            lrc_tip = "時間軸歌詞" if lrc_kind == "sync" else ("純文字歌詞" if lrc_kind == "plain" else "無歌詞")
            pitch = int(s.get("pitch_semitones", 0) or 0)
            pitch_tip = f"{pitch:+d} Key" if pitch != 0 else "原 Key"
            song_tags = [str(t).strip() for t in (s.get("tags") or []) if str(t).strip()]
            tags_tip = "、".join(song_tags) or "無分類"

            item = QListWidgetItem()
            item.setData(Qt.UserRole, sid)
            item.setData(
                SONG_CARD_DATA_ROLE,
                {
                    "id": sid,
                    "title": title,
                    "artist": artist,
                    "lrc_kind": lrc_kind,
                    "pitch": pitch,
                    "tags": song_tags,
                    "has_style": bool(s.get("style_preset")),
                    "is_current": (sid == playing_sid),
                },
            )
            item.setSizeHint(QSize(0, 58))
            item.setToolTip(
                f"{title}" + (f" — {artist}" if artist else "")
                + f"\n歌詞：{lrc_tip} ｜ 預設升降：{pitch_tip}\n標籤：{tags_tip}"
            )
            self.lib_list.addItem(item)
            if selected_sid is not None and sid == selected_sid:
                restore_row = row_idx

        if restore_row >= 0:
            self.lib_list.setCurrentRow(restore_row)
        self.lib_list.verticalScrollBar().setValue(scroll_val)
        self.lib_list.setUpdatesEnabled(True)

    def open_import_dialog(self) -> None:
        dlg = ImportSongDialog(self.db, self)
        dlg.song_imported.connect(self._on_song_imported)
        dlg.exec_()

    def _on_song_imported(self, song_id: int) -> None:
        self.refresh_library()
        song = self.db.get_song(song_id)
        if song:
            self._toast(f"已新增歌曲《{song['title']}》至曲庫")
            if self._current_song is None:
                self.load_song(song_id, auto_play=False)

    def _on_files_dropped(self, paths: List[str]) -> None:
        audio_exts = {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac"}
        lrc_exts = {".lrc", ".txt"}
        audios = {}
        lyrics = {}
        for p in paths:
            ext = os.path.splitext(p)[1].lower()
            stem = os.path.splitext(os.path.basename(p))[0]
            if ext in audio_exts:
                audios[stem] = p.replace("\\", "/")
            elif ext in lrc_exts:
                lyrics[stem] = p.replace("\\", "/")

        added = 0
        for stem, ap in audios.items():
            lrc_txt = ""
            lp = lyrics.get(stem)
            if not lp:
                base_no_ext = os.path.splitext(ap)[0]
                for ext in (".lrc", ".txt"):
                    if os.path.exists(base_no_ext + ext):
                        lp = base_no_ext + ext
                        break
            if lp:
                for enc in ("utf-8-sig", "utf-8", "cp950", "shift_jis", "gbk"):
                    try:
                        with open(lp, "r", encoding=enc) as f:
                            lrc_txt = f.read()
                        break
                    except Exception:
                        continue
            self.db.add_song(title=stem, audio_path=ap, lrc_text=lrc_txt)
            added += 1

        # 若只拖進 .lrc 檔且目前正選中一首歌，直接套用歌詞給該首歌！
        if added == 0 and lyrics and self._current_song is not None:
            first_lp = next(iter(lyrics.values()))
            for enc in ("utf-8-sig", "utf-8", "cp950", "shift_jis", "gbk"):
                try:
                    with open(first_lp, "r", encoding=enc) as f:
                        txt = f.read()
                    self.db.update_song(self._current_song["id"], lrc_text=txt)
                    self._current_song["lrc_text"] = txt
                    self._reload_current_lyrics()
                    self.refresh_library()
                    self._toast(f"已套用歌詞檔至《{self._current_song['title']}》")
                    return
                except Exception:
                    continue

        if added > 0:
            self.refresh_library()
            self._toast(f"已拖放匯入 {added} 首伴奏至歌曲庫")

    def _selected_lib_song_id(self) -> Optional[int]:
        item = self.lib_list.currentItem()
        if not item:
            return None
        return int(item.data(Qt.UserRole))

    def _on_lib_double_click(self, item: QListWidgetItem) -> None:
        sid = int(item.data(Qt.UserRole))
        self.load_song(sid, auto_play=True)

    def _load_selected_from_lib(self) -> None:
        sid = self._selected_lib_song_id()
        if sid is not None:
            self.load_song(sid, auto_play=True)

    def _enqueue_selected_from_lib(self) -> None:
        sid = self._selected_lib_song_id()
        if sid is None:
            return
        song = self.db.get_song(sid)
        if song:
            self._queue.append(song)
            self._refresh_queue_ui()
            self._push_setlist_overlay()
            self._toast(f"已將《{song['title']}》加入待唱排程")

    def _edit_selected_song(self) -> None:
        sid = self._selected_lib_song_id()
        if sid is None:
            return
        self._open_song_editor(sid)

    def _edit_current_song(self) -> None:
        if self._current_song:
            self._open_song_editor(self._current_song["id"])

    def _open_ai_lrc_dialog(self) -> None:
        if not self._current_song:
            self._toast("請先選擇一首歌曲")
            return
        sid = self._current_song["id"]
        song = self.db.get_song(sid) or self._current_song
        dlg = AILrcGeneratorDialog(song, self)
        if dlg.exec_() == QDialog.Accepted and dlg.generated_lrc.strip():
            self.db.update_song(sid, lrc_text=dlg.generated_lrc.strip())
            updated = self.db.get_song(sid)
            if updated:
                self._current_song = updated
            self._reload_current_lyrics()
            self.refresh_library()
            self._refresh_ai_vocal_ui()
            self._push_overlays_now()
            self._toast("已套用 AI 自動對拍 LRC 歌詞並存檔！")
        else:
            self._refresh_ai_vocal_ui()

    def _open_song_editor(self, song_id: int) -> None:
        song = self.db.get_song(song_id)
        if not song:
            return
        dlg = SongEditorDialog(self.db, song, self, get_cfg_fn=self._cfg)
        if dlg.exec_() == QDialog.Accepted:
            self.refresh_library()
            if self._current_song and self._current_song["id"] == song_id:
                updated = self.db.get_song(song_id)
                if updated:
                    old_audio = self._current_song.get("audio_path")
                    self._current_song = updated
                    self.lbl_now_title.setText(updated["title"])
                    self.lbl_now_artist.setText(updated.get("artist") or "未知原唱")
                    new_pitch = int(updated.get("pitch_semitones", 0) or 0)
                    self.audio.set_pitch(new_pitch)
                    self._update_pitch_label(new_pitch)
                    self._reload_current_lyrics()
                    if updated.get("audio_path") != old_audio:
                        self.audio.load_audio_async(updated.get("audio_path", ""), auto_play=False)
                    self._push_setlist_overlay()

    def _delete_selected_song(self) -> None:
        sid = self._selected_lib_song_id()
        if sid is None:
            return
        song = self.db.get_song(sid)
        if not song:
            return
        reply = QMessageBox.question(
            self,
            "刪除歌曲",
            f"確定要從曲庫刪除《{song['title']}》嗎？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply == QMessageBox.Yes:
            if self._current_song and self._current_song["id"] == sid:
                self.audio.stop(reset_pos=True)
                self._current_song = None
                self._parsed_lines = []
                self.lbl_now_title.setText("尚未選擇歌曲")
                self.lbl_now_artist.setText("")
                self.lyrics_preview_list.clear()
            self.db.delete_song(sid, delete_cached_audio=True)
            self.refresh_library()
            self._push_overlays_now()

    # ------------------------------------------
    # 歌曲載入、播放、即時升降 Key 與對拍微調
    # ------------------------------------------
    def load_song(self, song_id: int, auto_play: bool = True) -> None:
        song = self.db.get_song(song_id)
        if not song:
            return
        self._recording_tap_mode = False
        self.btn_tap_record.setText("儲存 LRC")
        self.btn_tap_record.setVisible(False)
        self._current_song = song
        self._current_song_logged = False
        self._current_song_play_sec = 0.0
        self._active_line_idx = -1
        self._manual_line_idx = -1
        self._song_ended = False
        self._line_hidden = False
        self._in_time_gap = False
        self._awaiting_exit = False
        self._refresh_space_action_btn()

        self.lbl_now_title.setText(song.get("title", "未命名"))
        self.lbl_now_artist.setText(song.get("artist") or "—")

        # 還原這首歌記住的 Key 與對拍 Offset（伴奏音量維持全域統一設定，切歌不跳動）
        pitch = int(song.get("pitch_semitones", 0) or 0)
        off = int(song.get("offset_ms", 0) or 0)
        global_vol = int(self._cfg().get("karaoke_volume", self.vol_slider.value()))

        self.audio.set_pitch(pitch)
        self.audio.set_volume(global_vol)
        self._update_pitch_label(pitch)
        self._update_offset_label(off)

        # 自動套用／還原每首歌專屬字幕風格
        self._apply_song_style_if_needed(song)

        self._reload_current_lyrics()
        self.refresh_library()

        audio_p = song.get("audio_path") or ""
        cached_inst = find_cached_instrumental(audio_p) if audio_p else None
        if audio_p and os.path.exists(audio_p):
            if auto_play and self.main_app and getattr(self.main_app, "bgm_engine", None) is not None:
                self.main_app.bgm_engine.on_karaoke_loading()
            if cached_inst:
                self._using_ai_inst = True
                self.lbl_sync_badge.setText("載入 AI 純伴奏中...")
                self.audio.load_audio_async(cached_inst, auto_play=auto_play)
            else:
                self._using_ai_inst = False
                self.lbl_sync_badge.setText("載入伴奏中...")
                self.audio.load_audio_async(audio_p, auto_play=auto_play)
        else:
            self._using_ai_inst = False
            self.audio.stop(reset_pos=True)
            self.lbl_sync_badge.setText("找不到伴奏檔")
            self._toast("找不到這首歌的伴奏檔案，請點「編輯」重新指定")
        self._refresh_ai_vocal_ui()
        self._push_overlays_now()

    def _on_audio_loaded(self, ok: bool, duration_ms: int, err: str) -> None:
        if not ok:
            self.lbl_sync_badge.setText("載入失敗")
            self._toast(f"伴奏載入失敗：{err}")
            return
        self.lbl_tot_time.setText(format_ms_clock(duration_ms))
        cur_ms = self.audio.position_ms()
        self.lbl_cur_time.setText(format_ms_clock(cur_ms))
        if duration_ms > 0:
            self.seek_slider.blockSignals(True)
            self.seek_slider.setValue(int(min(1000, max(0, cur_ms * 1000 // duration_ms))))
            self.seek_slider.blockSignals(False)
        else:
            self.seek_slider.setValue(0)
        if self._current_song and duration_ms > 0 and self._current_song.get("duration_ms") != duration_ms:
            self._current_song["duration_ms"] = duration_ms
            self.db.update_song(self._current_song["id"], duration_ms=duration_ms)
        self._refresh_sync_badge()
        self._refresh_ai_vocal_ui()

    def _on_audio_state_changed(self, playing: bool) -> None:
        if playing:
            self.btn_play_pause.setText(" 暫停")
            self.btn_play_pause.setIcon(get_duotone_icon("pause", 15, "amber"))
            self.btn_play_pause.setStyleSheet(AMBER_BTN_STYLE)
        else:
            self.btn_play_pause.setText(" 播放伴奏")
            self.btn_play_pause.setIcon(get_duotone_icon("play", 15, "green"))
            self.btn_play_pause.setStyleSheet(PRIMARY_BTN_STYLE)
        self._push_overlays_now()

    def _on_audio_finished(self) -> None:
        if self._current_song and not self._current_song_logged:
            self._log_current_song_to_setlist()
        if self.chk_auto_next.isChecked() and self._queue:
            self.play_next_in_queue()
        else:
            # 歌曲播畢後自動淡出並清除透明歌詞視窗，不讓最後一句停留在畫面上
            self._song_ended = True
            self._active_line_idx = -1
            self._manual_line_idx = -1
            self._push_overlays_now()

    def _on_fade_out_finished(self) -> None:
        if self._current_song and not self._current_song_logged and self._current_song_play_sec >= 5.0:
            self._log_current_song_to_setlist()
        self._song_ended = True
        self._active_line_idx = -1
        self._manual_line_idx = -1
        self._push_overlays_now()
        self._toast("伴奏已平滑淡出收歌")

    def fade_out_song(self) -> None:
        """一鍵 2 秒平滑淡出停止伴奏並隱藏字幕"""
        if not self.audio.is_playing:
            # 若伴奏未播放但字幕仍顯示，直接淡出關閉字幕
            if not self._song_ended and self._active_line_idx >= 0:
                self._song_ended = True
                self._active_line_idx = -1
                self._manual_line_idx = -1
                self._push_overlays_now()
                self._toast("已淡出隱藏字幕")
            return
        self.audio.fade_out_and_stop(duration_ms=2000)
        self._song_ended = True
        self._push_lyrics_overlay()
        self._toast("正在平滑淡出收歌 (2 秒)...")

    def toggle_play_pause(self) -> None:
        if self.audio.is_playing:
            self.audio.pause()
        else:
            was_ended = self._song_ended
            self._song_ended = False
            self._line_hidden = False
            self._in_time_gap = False
            if was_ended:
                self._active_line_idx = -1
                self._manual_line_idx = -1
                self._awaiting_exit = False
                self._current_song_logged = False
                self._current_song_play_sec = 0.0
                self._refresh_space_action_btn()
            if not self.audio.has_audio() and self._current_song:
                self.load_song(self._current_song["id"], auto_play=True)
                return
            self.audio.play()

    def restart_song(self) -> None:
        if not self.audio.has_audio():
            return
        self._active_line_idx = -1
        self._manual_line_idx = -1
        self._song_ended = False
        self._line_hidden = False
        self._in_time_gap = False
        self._awaiting_exit = False
        self._refresh_space_action_btn()
        self.audio.seek_ms(0)
        if not self.audio.is_playing:
            self.audio.play()
        self._push_overlays_now()

    def set_pitch(self, semitones: int) -> None:
        clamped = max(-6, min(6, int(semitones)))
        self.audio.set_pitch(clamped)
        self._update_pitch_label(clamped)
        if self._current_song:
            self._current_song["pitch_semitones"] = clamped
            self.db.update_song(self._current_song["id"], pitch_semitones=clamped)
            self.refresh_library()
        self._push_setlist_overlay()

    def adjust_pitch(self, delta: int) -> None:
        self.set_pitch(self.audio.pitch_semitones + delta)

    def _refresh_ai_vocal_ui(self) -> None:
        if not hasattr(self, "btn_ai_vocal"):
            return
        worker = getattr(self, "_ai_vocal_worker", None)
        if worker is not None and worker.isRunning():
            self.btn_ai_vocal.setEnabled(True)
            self.btn_ai_vocal.setText(" 取消 AI 分離")
            self.btn_ai_vocal.setIcon(get_duotone_icon("stop", 13, "rose"))
            self.btn_ai_vocal.setStyleSheet(DANGER_BTN_STYLE + " QPushButton { padding: 0 11px; font-size: 12px; }")
            self.ai_vocal_progress.setVisible(True)
            return

        self.ai_vocal_progress.setVisible(False)
        if not is_ai_vocal_available():
            self.btn_ai_vocal.setEnabled(False)
            self.btn_ai_vocal.setText(" AI 去人聲（缺少 onnxruntime）")
            self.lbl_ai_vocal_status.setText("未偵測到 onnxruntime，無法啟用離線 AI 人聲分離")
            return

        song = self._current_song
        audio_p = (song.get("audio_path") or "") if song else ""
        if not song or not audio_p or not os.path.exists(audio_p):
            self.btn_ai_vocal.setEnabled(False)
            self.btn_ai_vocal.setText(" AI 一鍵去人聲")
            self.btn_ai_vocal.setIcon(get_duotone_icon("sparkle", 14, "slate"))
            self.btn_ai_vocal.setStyleSheet("padding: 0 12px; font-size: 12px;")
            ready_hint = "模型已就緒" if is_model_downloaded() else "首次使用自動下載 56 MB 離線模型"
            self.lbl_ai_vocal_status.setText(f"離線 AI (UVR MDX-Net · {ready_hint}) · 選歌後即可一鍵去人聲")
            return

        self.btn_ai_vocal.setEnabled(True)
        cached_inst = find_cached_instrumental(audio_p)
        if cached_inst:
            if self._using_ai_inst:
                self.btn_ai_vocal.setText(" AI 純伴奏：使用中（切回原曲）")
                self.btn_ai_vocal.setIcon(get_duotone_icon("check", 14, "green"))
                self.btn_ai_vocal.setStyleSheet(SUCCESS_BTN_STYLE + " QPushButton { padding: 0 12px; font-size: 12px; }")
                self.lbl_ai_vocal_status.setText("已套用離線 AI 去人聲純伴奏 · 點擊可無縫切回原曲")
            else:
                self.btn_ai_vocal.setText(" 切換至 AI 純伴奏（已快取）")
                self.btn_ai_vocal.setIcon(get_duotone_icon("sparkle", 14, "cyan"))
                self.btn_ai_vocal.setStyleSheet(CYAN_BTN_STYLE + " QPushButton { padding: 0 12px; font-size: 12px; }")
                self.lbl_ai_vocal_status.setText("此曲已快取 AI 純伴奏 · 點擊零等待無縫切換")
        else:
            self.btn_ai_vocal.setText(" AI 一鍵去人聲（離線）")
            self.btn_ai_vocal.setIcon(get_duotone_icon("sparkle", 14, "cyan"))
            self.btn_ai_vocal.setStyleSheet(PRIMARY_BTN_STYLE + " QPushButton { padding: 0 12px; font-size: 12px; }")
            ready_hint = "離線模型已就緒" if is_model_downloaded() else "首次點擊自動下載 56 MB 模型"
            self.lbl_ai_vocal_status.setText(f"UVR MDX-Net（{ready_hint}）· 分離一次永久快取")

    def _hot_swap_audio_track(self, target_path: str, using_ai: bool) -> None:
        if not target_path or not os.path.exists(target_path):
            return
        was_playing = self.audio.is_playing
        cur_ms = self.audio.position_ms()
        self._using_ai_inst = bool(using_ai)
        self.audio.set_vocal_remove(False)
        self.audio.load_audio_async(target_path, auto_play=was_playing, start_ms=cur_ms)
        self._refresh_ai_vocal_ui()

    def _on_ai_vocal_clicked(self) -> None:
        worker = getattr(self, "_ai_vocal_worker", None)
        if worker is not None and worker.isRunning():
            worker.request_cancel()
            self.lbl_ai_vocal_status.setText("正在取消 AI 人聲分離...")
            self.btn_ai_vocal.setEnabled(False)
            return

        song = self._current_song
        if not song:
            self._toast("請先選擇一首歌曲")
            return
        audio_p = song.get("audio_path") or ""
        if not audio_p or not os.path.exists(audio_p):
            self._toast("找不到歌曲音檔，無法進行 AI 去人聲")
            return

        cached_inst = find_cached_instrumental(audio_p)
        if cached_inst:
            if self._using_ai_inst:
                self._hot_swap_audio_track(audio_p, using_ai=False)
                self._toast("已切回原曲人聲（保持目前播放進度）")
            else:
                self._hot_swap_audio_track(cached_inst, using_ai=True)
                self._toast("已切換至 AI 純伴奏（保持目前播放進度）")
            return

        # 啟動背景離線 AI 人聲分離（不中斷目前介面與直播）
        self.ai_vocal_progress.setValue(0)
        self.ai_vocal_progress.setVisible(True)
        self.lbl_ai_vocal_status.setText("正在準備離線 AI 人聲分離...")

        w = AIVocalSeparationWorker(audio_p, song_id=int(song.get("id") or 0), parent=self)
        w.progress.connect(self._on_ai_vocal_progress)
        w.finished_result.connect(self._on_ai_vocal_done)
        self._ai_vocal_worker = w
        self._refresh_ai_vocal_ui()
        w.start()

    def _on_ai_vocal_progress(self, pct: int, msg: str) -> None:
        self.ai_vocal_progress.setValue(max(0, min(100, int(pct))))
        self.lbl_ai_vocal_status.setText(msg)

    def _on_ai_vocal_done(self, ok: bool, inst_path: str, err: str) -> None:
        worker = self._ai_vocal_worker
        target_sid = worker.song_id if worker is not None else 0
        self._ai_vocal_worker = None
        self.ai_vocal_progress.setVisible(False)

        if not ok:
            if "取消" in (err or ""):
                self._toast("已取消 AI 人聲分離")
            else:
                self._toast(f"AI 去人聲失敗：{err}")
            self._refresh_ai_vocal_ui()
            return

        # 若使用者仍停留在同一首歌，自動無縫切換成剛剛生成的 AI 純伴奏！
        if self._current_song and int(self._current_song.get("id") or 0) == target_sid and os.path.exists(inst_path):
            self._hot_swap_audio_track(inst_path, using_ai=True)
            self._toast("AI 去人聲完成！已自動切換為純伴奏並永久快取")
        else:
            self._toast("AI 去人聲完成並已永久快取（切回該歌曲將自動載入純伴奏）")
            self._refresh_ai_vocal_ui()

    def _update_pitch_label(self, pitch: int) -> None:
        if pitch == 0:
            self.btn_key_value.setText("原 Key")
            self.btn_key_value.setStyleSheet("padding: 0 6px; font-size: 11px; font-weight: bold;")
        else:
            self.btn_key_value.setText(f"{pitch:+d} Key")
            self.btn_key_value.setStyleSheet(
                f"background-color: rgba(200, 162, 232, 32); color: {ACCENT_PURPLE}; "
                f"border: 1px solid {ACCENT_PURPLE}; border-radius: 0px; font-size: 11px; font-weight: bold; padding: 0 6px;"
            )

    def set_offset(self, offset_ms: int) -> None:
        clamped = max(-15000, min(15000, int(offset_ms)))
        self._update_offset_label(clamped)
        if self._current_song:
            self._current_song["offset_ms"] = clamped
            self.db.update_song(self._current_song["id"], offset_ms=clamped)
        self._on_sync_tick()

    def adjust_offset(self, delta_ms: int) -> None:
        cur = int(self._current_song.get("offset_ms", 0) or 0) if self._current_song else 0
        self.set_offset(cur + delta_ms)

    def _update_offset_label(self, offset_ms: int) -> None:
        sec = offset_ms / 1000.0
        self.btn_offset_value.setText(f"{sec:+.1f}s" if offset_ms != 0 else "0.0s")

    def _on_volume_changed(self, val: int) -> None:
        self.lbl_vol_val.setText(f"{val}%")
        self.audio.set_volume(val)
        self._cfg()["karaoke_volume"] = int(val)
        self._save_app_cfg()

    def _on_device_changed(self, idx: int) -> None:
        dev_id = self.device_combo.itemData(idx)
        self.audio.set_output_device(dev_id)

    def _on_seek_press(self) -> None:
        self._seeking_slider = True

    def _on_seek_release(self) -> None:
        self._seeking_slider = False
        dur = self.audio.duration_ms
        if dur > 0:
            self._song_ended = False
            self._line_hidden = False
            self._in_time_gap = False
            target = int(self.seek_slider.value() / 1000.0 * dur)
            self.audio.seek_ms(target)
            self._on_sync_tick()

    # ------------------------------------------
    # 歌詞同步、點跳與手動打拍錄製 LRC
    # ------------------------------------------
    @staticmethod
    def _extract_lrc_meta(raw_lrc: str) -> dict:
        meta = {}
        for ln in (raw_lrc or "").splitlines():
            m = re.match(r"^\[\s*(ti|ar|al|by)\s*:\s*([^\]]+)\]\s*$", ln.strip(), re.IGNORECASE)
            if m:
                k = m.group(1).lower()
                v = m.group(2).strip()
                if v and k not in meta:
                    meta[k] = v
        return meta

    def _reload_current_lyrics(self) -> None:
        raw = (self._current_song.get("lrc_text") or "") if self._current_song else ""
        lines, is_sync = parse_lrc(raw)
        self._lrc_meta = self._extract_lrc_meta(raw)
        self._parsed_lines = lines
        self._is_synced_lrc = is_sync
        self._active_line_idx = -1
        self._manual_line_idx = -1
        self._song_ended = False
        self._line_hidden = False
        self._in_time_gap = False
        self._awaiting_exit = False

        self.lyrics_preview_list.clear()
        for it in lines:
            self.lyrics_preview_list.addItem(self._format_record_preview_line(it))

        self._refresh_sync_badge()
        self._refresh_space_action_btn()
        self._push_lyrics_overlay()

    def _refresh_sync_badge(self) -> None:
        if not self._current_song:
            self.lbl_sync_badge.setText("待機中")
        elif self._recording_tap_mode:
            self.lbl_sync_badge.setText("打拍錄製中")
        elif self._parsed_lines and self._is_synced_lrc:
            self.lbl_sync_badge.setText(f"時間軸同步 · {len(self._parsed_lines)} 句")
        elif self._parsed_lines:
            self.lbl_sync_badge.setText(f"純文字模式 · {len(self._parsed_lines)} 句")
        else:
            self.lbl_sync_badge.setText("尚無歌詞")

    def _format_record_preview_line(self, item: dict) -> str:
        t_ms = int(item.get("time_ms", -1))
        end_ms = int(item.get("end_ms", -1) or -1)
        raw_txt = (item.get("text") or "").strip()
        txt = strip_inline_fx(raw_txt)
        fx_mark = "✦ " if has_inline_fx(raw_txt) else ""
        sub = strip_inline_fx((item.get("sub_text") or "").strip())
        if t_ms >= 0 and end_ms > t_ms:
            prefix = f"{format_ms_range_tag(t_ms, end_ms)}  "
        elif t_ms >= 0:
            prefix = f"{format_ms_to_lrc_tag(t_ms)}  "
        else:
            prefix = "   "
        return f"{prefix}{fx_mark}{txt}" + (f"   /  {sub}" if sub else "")

    def _on_lyric_line_clicked(self, item: QListWidgetItem) -> None:
        row = self.lyrics_preview_list.row(item)
        active_src = self._recorded_lines if self._recording_tap_mode else self._parsed_lines
        if not (0 <= row < len(active_src)):
            return
        self._song_ended = False
        if self._recording_tap_mode:
            # 打拍模式點選任一句＝準備從這一句開始打拍（下一按必定是這句的「進場 A」）
            self._manual_line_idx = row - 1
            self._active_line_idx = -1
            self._line_hidden = True
            self._awaiting_exit = False
            self._highlight_preview_row(row)
            self._refresh_space_action_btn()
            self._push_lyrics_overlay()
            return

        self._line_hidden = False
        self._in_time_gap = False
        if self._is_synced_lrc:
            t_ms = int(self._parsed_lines[row].get("time_ms", -1))
            off = int(self._current_song.get("offset_ms", 0) or 0) if self._current_song else 0
            if t_ms >= 0 and self.audio.has_audio():
                self.audio.seek_ms(max(0, t_ms - off))
                self._active_line_idx = row
                self._awaiting_exit = False
                self._refresh_space_action_btn()
                self._push_lyrics_overlay()
        else:
            # 純文字手動模式點選任一句直接顯示該句；在進/出模式下下一按可收掉本句
            self._manual_line_idx = row
            self._active_line_idx = row
            self._awaiting_exit = (self._space_mode() == "in_out")
            self._refresh_space_action_btn()
            self._push_lyrics_overlay()

    def trigger_manual_space_action(self) -> None:
        """
        空白鍵統一動作：
        • Space 進/出 模式：第一下必定「進場 (A)」，第二下「退場 (B)」，如此交替。
        • Space 換句 模式：每按一下直接切換到下一句。
        """
        if self._space_mode() == "in_out":
            if self._awaiting_exit:
                self.trigger_manual_exit_line()
            else:
                self.trigger_manual_next_line()
        else:
            self.trigger_manual_next_line()

    def trigger_manual_next_line(self) -> None:
        active_src = self._recorded_lines if self._recording_tap_mode else self._parsed_lines
        if not active_src:
            return
        cand = self._manual_line_idx + 1
        if not self._recording_tap_mode:
            while cand < len(active_src) and not (active_src[cand].get("text") or "").strip():
                cand += 1
        if cand >= len(active_src):
            self._toast("已經是最後一句歌詞")
            self._awaiting_exit = False
            self._refresh_space_action_btn()
            return

        self._song_ended = False
        self._line_hidden = False
        self._in_time_gap = False
        next_idx = cand
        self._manual_line_idx = next_idx
        self._active_line_idx = next_idx
        self._awaiting_exit = (self._space_mode() == "in_out")

        if self._recording_tap_mode:
            cur_ms = self.audio.position_ms()
            it = self._recorded_lines[next_idx]
            it["time_ms"] = cur_ms
            it["end_ms"] = -1
            if 0 <= next_idx < self.lyrics_preview_list.count():
                self.lyrics_preview_list.item(next_idx).setText(self._format_record_preview_line(it))

        self._highlight_preview_row(next_idx)
        self._refresh_space_action_btn()
        self._push_lyrics_overlay()

    def trigger_manual_exit_line(self) -> None:
        """退場／結束本句：立即讓目前字幕平滑淡出隱藏；打拍模式下同步記錄這句的結束時間 B。"""
        active_src = self._recorded_lines if self._recording_tap_mode else self._parsed_lines
        self._awaiting_exit = False
        if not active_src or self._active_line_idx < 0:
            self._refresh_space_action_btn()
            return
        self._line_hidden = True

        if self._recording_tap_mode and 0 <= self._manual_line_idx < len(self._recorded_lines):
            it = self._recorded_lines[self._manual_line_idx]
            t_in = int(it.get("time_ms", -1))
            cur_ms = self.audio.position_ms()
            if t_in >= 0:
                end_ms = max(t_in + 120, cur_ms)
                it["end_ms"] = end_ms
                if 0 <= self._manual_line_idx < self.lyrics_preview_list.count():
                    self.lyrics_preview_list.item(self._manual_line_idx).setText(self._format_record_preview_line(it))

        self._refresh_space_action_btn()
        self._push_lyrics_overlay()

    def trigger_manual_prev_line(self) -> None:
        active_src = self._recorded_lines if self._recording_tap_mode else self._parsed_lines
        if not active_src:
            return
        # 1) 若剛按完「進場 A」（正等退場 B），按退回先撤銷這句進場，回到準備重新打這句進場
        if self._space_mode() == "in_out" and self._awaiting_exit and 0 <= self._manual_line_idx < len(active_src):
            cur_idx = self._manual_line_idx
            self._awaiting_exit = False
            self._line_hidden = True
            self._active_line_idx = -1
            self._manual_line_idx = cur_idx - 1
            if self._recording_tap_mode and 0 <= cur_idx < len(self._recorded_lines):
                self._recorded_lines[cur_idx]["time_ms"] = -1
                self._recorded_lines[cur_idx]["end_ms"] = -1
                if 0 <= cur_idx < self.lyrics_preview_list.count():
                    self.lyrics_preview_list.item(cur_idx).setText(
                        self._format_record_preview_line(self._recorded_lines[cur_idx])
                    )
            self._highlight_preview_row(cur_idx)
            self._refresh_space_action_btn()
            self._push_lyrics_overlay()
            return

        # 2) 若剛按完「退場 B」（已隱藏），按退回先撤銷退場 B、恢復顯示這句，方便重打退場 B
        if self._line_hidden and 0 <= self._manual_line_idx < len(active_src):
            self._line_hidden = False
            self._active_line_idx = self._manual_line_idx
            self._awaiting_exit = (self._space_mode() == "in_out")
            if self._recording_tap_mode and 0 <= self._manual_line_idx < len(self._recorded_lines):
                self._recorded_lines[self._manual_line_idx]["end_ms"] = -1
                if 0 <= self._manual_line_idx < self.lyrics_preview_list.count():
                    self.lyrics_preview_list.item(self._manual_line_idx).setText(
                        self._format_record_preview_line(self._recorded_lines[self._manual_line_idx])
                    )
            self._highlight_preview_row(self._manual_line_idx)
            self._refresh_space_action_btn()
            self._push_lyrics_overlay()
            return

        self._line_hidden = False
        prev_idx = max(0, self._manual_line_idx - 1)
        if not self._recording_tap_mode:
            while prev_idx > 0 and not (active_src[prev_idx].get("text") or "").strip():
                prev_idx -= 1
        self._manual_line_idx = prev_idx
        self._active_line_idx = prev_idx
        self._awaiting_exit = (self._space_mode() == "in_out")
        if self._recording_tap_mode and 0 <= prev_idx < len(self._recorded_lines):
            self._recorded_lines[prev_idx]["end_ms"] = -1
            if 0 <= prev_idx < self.lyrics_preview_list.count():
                self.lyrics_preview_list.item(prev_idx).setText(
                    self._format_record_preview_line(self._recorded_lines[prev_idx])
                )
        self._highlight_preview_row(prev_idx)
        self._refresh_space_action_btn()
        self._push_lyrics_overlay()

    def toggle_tap_record_mode(self) -> None:
        if not self._current_song or not self._parsed_lines:
            self._toast("請先載入含文字歌詞的歌曲")
            return
        if not self._recording_tap_mode:
            self._recording_tap_mode = True
            self._line_hidden = False
            self._in_time_gap = False
            self._awaiting_exit = False
            raw_text = (self._current_song.get("lrc_text") or "") if self._current_song else ""
            rec_src = parse_lrc_for_recording(raw_text) or self._parsed_lines
            self._recorded_lines = [
                {
                    "time_ms": int(ln.get("time_ms", -1)),
                    "end_ms": int(ln.get("end_ms", -1) or -1),
                    "text": (ln.get("text") or "").strip(),
                    "sub_text": (ln.get("sub_text") or "").strip(),
                }
                for ln in rec_src
                if (ln.get("text") or "").strip() or (ln.get("sub_text") or "").strip()
            ]
            self._manual_line_idx = -1
            self._active_line_idx = -1
            self.lyrics_preview_list.clear()
            for it in self._recorded_lines:
                self.lyrics_preview_list.addItem(self._format_record_preview_line(it))
            if hasattr(self, "cmb_space_mode") and self.cmb_space_mode.currentData() == "off":
                self.cmb_space_mode.setCurrentIndex(0)
            self.btn_tap_record.setText(" 儲存打拍 LRC")
            self.btn_tap_record.setVisible(True)
            self.btn_tap_record.setStyleSheet(
                SUCCESS_BTN_STYLE + " QPushButton { padding: 0 10px; font-size: 11px; }"
            )
            self._refresh_sync_badge()
            self._refresh_space_action_btn()
            self._push_lyrics_overlay()
            if self._space_mode() == "in_out":
                self._toast("打拍錄製啟動：第 1 下 Space＝進場 A，第 2 下 Space＝退場 B（點任一句可從該句開始）")
            else:
                self._toast("打拍錄製啟動：按 Space 記下一句開始時間，點「結束本句」記結束時間 B")
        else:
            self._recording_tap_mode = False
            self._line_hidden = False
            self._in_time_gap = False
            self._awaiting_exit = False
            self.btn_tap_record.setText("儲存 LRC")
            self.btn_tap_record.setVisible(False)
            stamped = [x for x in self._recorded_lines if int(x.get("time_ms", -1)) >= 0]
            if stamped:
                ab_cnt = sum(1 for x in stamped if int(x.get("end_ms", -1)) > int(x.get("time_ms", -1)))
                # 保留完整全部歌詞（含尚未打拍的剩餘句），絕不因中途儲存而刪除未打完的歌詞！
                new_lrc = export_lrc(self._recorded_lines)
                self._current_song["lrc_text"] = new_lrc
                self.db.update_song(self._current_song["id"], lrc_text=new_lrc)
                self._reload_current_lyrics()
                self.refresh_library()
                extra = f"（含 {ab_cnt} 句 A→B 區間）" if ab_cnt > 0 else ""
                if len(stamped) < len(self._recorded_lines):
                    rem = len(self._recorded_lines) - len(stamped)
                    self._toast(f"已儲存 {len(stamped)} 句時間軸{extra}，其餘 {rem} 句已完整保留")
                else:
                    self._toast(f"已儲存 {len(stamped)} 句時間軸{extra}！")
            else:
                self._reload_current_lyrics()
            self._refresh_space_action_btn()

    def _fetch_lyrics_for_current(self) -> None:
        if not self._current_song:
            self._toast("請先選擇一首歌曲")
            return
        target_song_id = int(self._current_song["id"])
        if hasattr(self, "btn_fetch_cur_lrc"):
            self.btn_fetch_cur_lrc.setEnabled(False)
            self.btn_fetch_cur_lrc.setText(" 搜尋中...")
        elif hasattr(self, "btn_lrc_more"):
            self.btn_lrc_more.setEnabled(False)
            self.btn_lrc_more.setText(" 爬詞中...")
        self._auto_lrc_worker = AutoLyricsFetchWorker(
            self._current_song.get("title", ""),
            self._current_song.get("artist", ""),
        )
        self._auto_lrc_worker.finished.connect(
            lambda ok, txt, msg, sid=target_song_id: self._on_current_lrc_fetched(ok, txt, msg, sid)
        )
        threading.Thread(target=self._auto_lrc_worker.run, daemon=True).start()

    def _on_current_lrc_fetched(self, ok: bool, lrc_text: str, msg: str, target_song_id: Optional[int] = None) -> None:
        if hasattr(self, "btn_fetch_cur_lrc"):
            self.btn_fetch_cur_lrc.setEnabled(True)
            self.btn_fetch_cur_lrc.setText(" 爬網頁歌詞")
        if hasattr(self, "btn_lrc_more"):
            self.btn_lrc_more.setEnabled(True)
            self.btn_lrc_more.setText(" 更多")
        if ok and lrc_text:
            sid = target_song_id if target_song_id is not None else (self._current_song["id"] if self._current_song else None)
            if sid is not None:
                self.db.update_song(sid, lrc_text=lrc_text)
                if self._current_song and self._current_song["id"] == sid:
                    self._current_song["lrc_text"] = lrc_text
                    self._reload_current_lyrics()
                self.refresh_library()
            self._toast(f"{msg}（點「抓歌詞 ＋ AI 對拍」可自動對齊時間軸）")
            return
        self._toast(msg)

    def _highlight_preview_row(self, row: int) -> None:
        if 0 <= row < self.lyrics_preview_list.count():
            self.lyrics_preview_list.blockSignals(True)
            self.lyrics_preview_list.setCurrentRow(row)
            self.lyrics_preview_list.scrollToItem(
                self.lyrics_preview_list.item(row),
                QListWidget.PositionAtCenter,
            )
            self.lyrics_preview_list.blockSignals(False)

    def _on_sync_tick(self) -> None:
        playing_or_rec = bool(self.audio.is_playing or self._recording_tap_mode)
        want_iv = 30 if playing_or_rec else 220
        if self._sync_timer.interval() != want_iv:
            self._sync_timer.setInterval(want_iv)

        dur = self.audio.duration_ms
        pos = self.audio.position_ms()
        if not playing_or_rec:
            idle_sig = (dur, pos, self._active_line_idx, self._line_hidden, self._song_ended)
            if getattr(self, "_last_idle_sync_sig", None) == idle_sig:
                return
            self._last_idle_sync_sig = idle_sig
        else:
            self._last_idle_sync_sig = None

        if dur > 0:
            self.lbl_cur_time.setText(format_ms_clock(pos))
            if not self._seeking_slider:
                self.seek_slider.blockSignals(True)
                self.seek_slider.setValue(int(min(1000, max(0, pos * 1000 // dur))))
                self.seek_slider.blockSignals(False)

        # 自動將實唱超過 12 秒的歌記錄進本場已唱歌單
        if self.audio.is_playing and self._current_song and not self._current_song_logged:
            self._current_song_play_sec += 0.03
            if self._current_song_play_sec >= 12.0:
                self._log_current_song_to_setlist()

        # 計算當前同步歌詞行（原生支援每句 [A -> B] 進退場時間區間與掃色進度）
        line_progress = 0.0
        next_wait_ms = -1
        in_gap = False
        if self._parsed_lines and self._is_synced_lrc and not self._recording_tap_mode and not self._song_ended:
            off = int(self._current_song.get("offset_ms", 0) or 0) if self._current_song else 0
            eff_ms = pos + off
            found = -1
            for i, it in enumerate(self._parsed_lines):
                if eff_ms >= int(it["time_ms"]):
                    found = i
                else:
                    break

            if found != self._active_line_idx:
                self._active_line_idx = found
                self._line_hidden = False
                self._in_time_gap = False
                self._refresh_space_action_btn()
                if found >= 0:
                    self._highlight_preview_row(found)

            # 嚴格依每句 [A, B) 區間顯示（絕不提早截斷進場動畫）；超過 B 才退場，無 B 則播至下一句 A 交接退場
            if 0 <= found < len(self._parsed_lines):
                cur_ln = self._parsed_lines[found]
                t0 = int(cur_ln["time_ms"])
                end_ms = int(cur_ln.get("end_ms", -1) or -1)
                has_explicit_b = end_ms > t0
                if has_explicit_b:
                    t_end = end_ms
                elif found + 1 < len(self._parsed_lines):
                    t_end = int(self._parsed_lines[found + 1]["time_ms"])
                else:
                    t_end = max(t0 + 4000, dur + off)

                if has_explicit_b and eff_ms >= t_end:
                    in_gap = True
                    line_progress = 1.0
                else:
                    span = max(300, t_end - t0)
                    line_progress = max(0.0, min(1.0, (eff_ms - t0) / float(span)))

            self._in_time_gap = in_gap
            is_long_gap = False

            # 進拍倒數圓點與三行模式淡出僅在「前奏 (>= 4.5s)」、「最後一句結束後」或「長間奏 (>= 5.0s)」觸發
            if found < 0:
                is_long_gap = True
                if self._parsed_lines and int(self._parsed_lines[0]["time_ms"]) >= 4500:
                    next_wait_ms = int(self._parsed_lines[0]["time_ms"]) - eff_ms
            elif in_gap or self._line_hidden:
                if found + 1 < len(self._parsed_lines):
                    next_a = int(self._parsed_lines[found + 1]["time_ms"])
                    cur_b = int(self._parsed_lines[found].get("end_ms", -1) or -1)
                    gap_total = (next_a - cur_b) if cur_b > 0 else (next_a - eff_ms)
                    if gap_total >= 5000:
                        is_long_gap = True
                        next_wait_ms = next_a - eff_ms
                else:
                    is_long_gap = True
        else:
            self._in_time_gap = False
            is_long_gap = False

        self._push_lyrics_overlay(line_progress=line_progress, next_wait_ms=next_wait_ms, is_long_gap=is_long_gap)
        if self.obs_setlist_win and self.obs_setlist_win.isVisible():
            self._push_setlist_overlay()

    # ------------------------------------------
    # 待唱排程 (Queue) 與本場已唱歌單 (Setlist)
    # ------------------------------------------
    def _refresh_queue_ui(self) -> None:
        self.queue_list.clear()
        for i, s in enumerate(self._queue, 1):
            art = (s.get("artist") or "").strip()
            txt = f"{i:02d}  {s['title']} — {art}" if art else f"{i:02d}  {s['title']}"
            self.queue_list.addItem(txt)

    def _play_selected_queue_item(self, item: QListWidgetItem) -> None:
        row = self.queue_list.row(item)
        if 0 <= row < len(self._queue):
            song = self._queue.pop(row)
            self._refresh_queue_ui()
            self.load_song(song["id"], auto_play=True)

    def play_next_in_queue(self) -> None:
        if not self._queue:
            self._toast("待唱排程目前為空")
            return
        song = self._queue.pop(0)
        self._refresh_queue_ui()
        self.load_song(song["id"], auto_play=True)

    def _move_queue_item(self, delta: int) -> None:
        row = self.queue_list.currentRow()
        target = row + delta
        if 0 <= row < len(self._queue) and 0 <= target < len(self._queue):
            self._queue[row], self._queue[target] = self._queue[target], self._queue[row]
            self._refresh_queue_ui()
            self.queue_list.setCurrentRow(target)
            self._push_setlist_overlay()

    def _remove_queue_item(self) -> None:
        row = self.queue_list.currentRow()
        if 0 <= row < len(self._queue):
            self._queue.pop(row)
            self._refresh_queue_ui()
            self._push_setlist_overlay()

    def _log_current_song_to_setlist(self) -> None:
        if not self._current_song:
            return
        self._current_song_logged = True
        offset_sec = int(max(0.0, time.monotonic() - self._stream_start_mono))
        self.db.record_play(self._current_song["id"])
        self.db.add_setlist_entry(
            session_id=self._session_id,
            song_id=self._current_song["id"],
            title=self._current_song.get("title", "未命名"),
            artist=self._current_song.get("artist", ""),
            pitch_semitones=self.audio.pitch_semitones,
            stream_offset_sec=offset_sec,
        )
        self.refresh_setlist_ui()
        self._push_setlist_overlay()

    def manual_log_current_song(self) -> None:
        if not self._current_song:
            self._toast("尚未選擇歌曲")
            return
        self._log_current_song_to_setlist()
        self._toast(f"已記錄《{self._current_song['title']}》至本場歌單")

    def refresh_setlist_ui(self) -> None:
        entries = self.db.get_session_setlist(self._session_id)
        self.lbl_sung_count.setText(f"{len(entries)} 首")
        self.setlist_widget.clear()
        for i, e in enumerate(entries, 1):
            art = (e.get("artist") or "").strip()
            txt = f"{i:02d}  {e['title']} — {art}" if art else f"{i:02d}  {e['title']}"
            it = QListWidgetItem(txt)
            it.setData(Qt.UserRole, e["id"])
            self.setlist_widget.addItem(it)

    def _delete_selected_setlist_entry(self) -> None:
        item = self.setlist_widget.currentItem()
        if not item:
            return
        eid = int(item.data(Qt.UserRole))
        self.db.delete_setlist_entry(eid)
        self.refresh_setlist_ui()
        self._push_setlist_overlay()

    def reset_session_setlist(self) -> None:
        self._session_id = time.strftime("%Y%m%d_%H%M%S")
        self._stream_start_mono = time.monotonic()
        self._current_song_logged = False
        self._viewer_last_req_ts.clear()
        self._req_blocked_count = 0
        self._refresh_req_hint_label()
        self.refresh_setlist_ui()
        self._push_setlist_overlay()
        self._toast("已重設為新的一場歌單計時")

    def open_songbook_export_dialog(self) -> None:
        cmd = (self.req_cmd_input.text() or "!點歌").strip() if hasattr(self, "req_cmd_input") else "!點歌"
        dlg = SongbookExportDialog(self.db, cmd_prefix=cmd, parent=self)
        dlg.exec_()

    def copy_youtube_setlist(self) -> None:
        entries = self.db.get_session_setlist(self._session_id)
        if not entries:
            self._toast("本場尚未有演唱紀錄可複製")
            return
        txt = format_youtube_setlist_timestamps(entries)
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(txt)
        flash_button_success(self.btn_copy_yt_ts, " 已複製", duration_ms=1400)
        self._toast("已複製 YouTube 時間軸歌單至剪貼簿")

    def open_setlist_poster_dialog(self) -> None:
        entries = self.db.get_session_setlist(self._session_id)
        if not entries:
            self._toast("本場尚未有演唱紀錄，唱完或點「記一筆」後即可生成歌單海報")
            return
        live_title = ""
        live_thumb = ""
        if self.main_app is not None:
            live_title = getattr(self.main_app, "current_session_title", "") or ""
            live_thumb = getattr(self.main_app, "current_session_thumb", "") or ""
        dlg = KaraokeSetlistPosterDialog(
            entries=entries,
            stream_title=live_title,
            thumb_path=live_thumb,
            parent=self,
        )
        dlg.exec_()

    # ------------------------------------------
    # 聊天室點歌審核池 (!點歌 歌名) 與防洗版規則
    # ------------------------------------------
    def _sync_req_rules_controls(self) -> None:
        if not hasattr(self, "chk_req_enabled"):
            return
        cfg = self._cfg()
        widgets = (
            self.chk_req_enabled,
            self.req_cmd_input,
            self.chk_req_vip_only,
            self.chk_req_lib_only,
            self.spn_req_max,
            self.spn_req_member_bonus,
            self.spn_req_cooldown,
            self.chk_req_block_sung,
        )
        for w in widgets:
            w.blockSignals(True)
        self.chk_req_enabled.setChecked(bool(cfg.get("req_enabled", True)))
        self.req_cmd_input.setText(str(cfg.get("req_cmd", "!點歌") or "!點歌"))
        self.chk_req_vip_only.setChecked(bool(cfg.get("req_vip_only", False)))
        self.chk_req_lib_only.setChecked(bool(cfg.get("req_lib_only", False)))
        self.spn_req_max.setValue(max(0, min(20, int(cfg.get("req_max_per_viewer", 2) or 0))))
        self.spn_req_member_bonus.setValue(max(0, min(20, int(cfg.get("req_member_bonus", 2) or 0))))
        self.spn_req_cooldown.setValue(max(0, min(600, int(cfg.get("req_cooldown_sec", 60) or 0))))
        self.chk_req_block_sung.setChecked(bool(cfg.get("req_block_sung", True)))
        for w in widgets:
            w.blockSignals(False)
        self._refresh_req_hint_label()

    def _on_req_rules_changed(self, *_args) -> None:
        cfg = self._cfg()
        cfg["req_enabled"] = bool(self.chk_req_enabled.isChecked())
        cfg["req_cmd"] = (self.req_cmd_input.text() or "!點歌").strip() or "!點歌"
        cfg["req_vip_only"] = bool(self.chk_req_vip_only.isChecked())
        cfg["req_lib_only"] = bool(self.chk_req_lib_only.isChecked())
        cfg["req_max_per_viewer"] = int(self.spn_req_max.value())
        cfg["req_member_bonus"] = int(self.spn_req_member_bonus.value())
        cfg["req_cooldown_sec"] = int(self.spn_req_cooldown.value())
        cfg["req_block_sung"] = bool(self.chk_req_block_sung.isChecked())
        self._save_app_cfg()

    def _refresh_req_hint_label(self) -> None:
        if not hasattr(self, "lbl_req_hint"):
            return
        base = "SC 自動置頂且不受上限／冷卻限制"
        if self._req_blocked_count > 0:
            self.lbl_req_hint.setText(f"{base} · 已自動攔截洗版 {self._req_blocked_count} 次")
        else:
            self.lbl_req_hint.setText(f"{base}，允許後加入待唱")

    def _count_viewer_active_requests(self, viewer: str) -> int:
        v_key = viewer.strip().lower()
        pending = sum(1 for r in self._chat_requests if (r.get("viewer") or "").strip().lower() == v_key)
        queued = sum(1 for q in self._queue if (q.get("_requested_by") or "").strip().lower() == v_key)
        return pending + queued

    def _is_song_sung_this_session(self, matched: Optional[dict], query: str) -> bool:
        entries = self.db.get_session_setlist(self._session_id)
        if not entries:
            return False
        q_low = (query or "").strip().lower()
        mid = int(matched["id"]) if matched and matched.get("id") is not None else None
        for e in entries:
            if mid is not None and e.get("song_id") is not None and int(e["song_id"]) == mid:
                return True
            e_title = (e.get("title") or "").strip().lower()
            if e_title and (e_title == q_low or (matched and e_title == (matched.get("title") or "").strip().lower())):
                return True
        return False

    def process_chat_message(self, data: dict) -> None:
        """接收 YT / Twitch 即時聊天室與 SC 訊息，解析點歌指令、套用防洗版規則並進入審核池"""
        if not hasattr(self, "chk_req_enabled") or not self.chk_req_enabled.isChecked():
            return
        msg = (data.get("message") or "").strip()
        if not msg:
            return

        prefix = (self.req_cmd_input.text() or "!點歌").strip()
        prefixes = [prefix, prefix.replace("!", "！"), "/點歌", "!sr", "!request"]
        query = ""
        low_msg = msg.lower()
        for pf in prefixes:
            if pf and low_msg.startswith(pf.lower()):
                query = msg[len(pf):].strip(" :：")
                break
        if not query:
            return

        is_sc = bool(data.get("is_donation", False)) or float(data.get("est_twd", 0) or 0) > 0
        is_member = bool(data.get("is_member", False))
        if self.chk_req_vip_only.isChecked() and not (is_sc or is_member):
            return

        matched = self.db.find_matching_song(query)
        if self.chk_req_lib_only.isChecked() and matched is None:
            return

        viewer = (data.get("name") or "觀眾").strip()
        viewer_key = viewer.lower()
        platform = (data.get("platform") or "").strip()
        amount_str = (data.get("amount_str") or "").strip()
        priority = 2 if is_sc else (1 if is_member else 0)
        now_m = time.monotonic()

        # 規則 1：擋掉本場已唱過的歌曲（SC 不受限）
        if not is_sc and hasattr(self, "chk_req_block_sung") and self.chk_req_block_sung.isChecked():
            if self._is_song_sung_this_session(matched, query):
                self._req_blocked_count += 1
                self._refresh_req_hint_label()
                return

        # 規則 2：避免同一位觀眾重複洗同一首歌（若是 SC / 會員補贊助則升級優先度）
        dedup_key = matched["id"] if matched else query.lower()
        for existing in self._chat_requests:
            ex_key = existing["song"]["id"] if existing.get("song") else existing["query"].lower()
            if existing["viewer"].strip().lower() == viewer_key and ex_key == dedup_key:
                if priority > existing["priority"]:
                    existing["priority"] = priority
                    existing["amount_str"] = amount_str
                    self._chat_requests.sort(key=lambda r: (-r["priority"], r["ts"]))
                    self._refresh_request_list_ui()
                else:
                    self._req_blocked_count += 1
                    self._refresh_req_hint_label()
                return

        # 規則 3：同觀眾點歌冷卻秒數防洗版（SC 不受限）
        cooldown_sec = int(self.spn_req_cooldown.value()) if hasattr(self, "spn_req_cooldown") else 0
        if not is_sc and cooldown_sec > 0:
            last_ts = self._viewer_last_req_ts.get(viewer_key)
            if last_ts is not None and (now_m - last_ts) < float(cooldown_sec):
                self._req_blocked_count += 1
                self._refresh_req_hint_label()
                return

        # 規則 4：每人最多排隊／審核中幾首 ＋ 會員加碼額度（SC 不受限）
        base_max = int(self.spn_req_max.value()) if hasattr(self, "spn_req_max") else 0
        if not is_sc and base_max > 0:
            bonus = int(self.spn_req_member_bonus.value()) if (is_member and hasattr(self, "spn_req_member_bonus")) else 0
            limit = base_max + bonus
            if self._count_viewer_active_requests(viewer) >= limit:
                self._req_blocked_count += 1
                self._refresh_req_hint_label()
                return

        self._viewer_last_req_ts[viewer_key] = now_m
        self._chat_requests.append(
            {
                "viewer": viewer,
                "platform": platform,
                "query": query,
                "song": matched,
                "priority": priority,
                "amount_str": amount_str,
                "ts": now_m,
            }
        )
        # SC 優先 -> 會員次之 -> 一般觀眾；同層級依先來後到
        self._chat_requests.sort(key=lambda r: (-r["priority"], r["ts"]))
        self._refresh_request_list_ui()

    def _refresh_request_list_ui(self) -> None:
        self.request_list.clear()
        for r in self._chat_requests:
            tier_tag = f"[SC {r['amount_str']}] " if r["priority"] == 2 else ("[會員] " if r["priority"] == 1 else "")
            if r.get("song"):
                s = r["song"]
                song_part = f"✓ {s['title']}"
            else:
                song_part = f"許願：{r['query']}"
            self.request_list.addItem(f"{tier_tag}{song_part}  — {r['viewer']}")

        cnt = len(self._chat_requests)
        self.right_tabs.setTabText(1, f" 點歌 ({cnt})" if cnt > 0 else " 點歌")

    def approve_selected_request(self) -> None:
        row = self.request_list.currentRow()
        if not (0 <= row < len(self._chat_requests)):
            return
        req = self._chat_requests[row]
        if not req.get("song"):
            self._toast(f"《{req['query']}》尚未收錄於曲庫，請先點右上角「匯入歌曲」")
            return
        song = dict(req["song"])
        song["_requested_by"] = req["viewer"]
        self._queue.append(song)
        self._chat_requests.pop(row)
        self._refresh_request_list_ui()
        self._refresh_queue_ui()
        self._push_setlist_overlay()
        self._toast(f"已核准 {req['viewer']} 點歌：《{song['title']}》加入待唱")

    def play_selected_request(self) -> None:
        row = self.request_list.currentRow()
        if not (0 <= row < len(self._chat_requests)):
            return
        req = self._chat_requests[row]
        if not req.get("song"):
            self._toast(f"《{req['query']}》尚未收錄於曲庫")
            return
        song = req["song"]
        self._chat_requests.pop(row)
        self._refresh_request_list_ui()
        self.load_song(song["id"], auto_play=True)
        self._toast(f"立即播放 {req['viewer']} 點歌：《{song['title']}》")

    def reject_selected_request(self) -> None:
        row = self.request_list.currentRow()
        if 0 <= row < len(self._chat_requests):
            self._chat_requests.pop(row)
            self._refresh_request_list_ui()

    def clear_all_requests(self) -> None:
        self._chat_requests.clear()
        self._viewer_last_req_ts.clear()
        self._req_blocked_count = 0
        self._refresh_req_hint_label()
        self._refresh_request_list_ui()

    # ------------------------------------------
    # 每首歌專屬字幕風格記憶
    # ------------------------------------------
    _SONG_STYLE_KEYS = (
        "lyrics_orientation",
        "lyrics_anim",
        "lyrics_exit_anim",
        "lyrics_style",
        "lyrics_anim_speed",
        "lyrics_letter_spacing",
        "lyrics_size",
        "lyrics_outline_width",
        "lyrics_accent",
        "lyrics_text_color",
        "lyrics_font",
        "lyrics_custom_font_path",
    )

    def _capture_current_style_preset(self) -> dict:
        cfg = self._cfg()
        return {k: cfg.get(k) for k in self._SONG_STYLE_KEYS if k in cfg}

    def _apply_song_style_if_needed(self, song: dict) -> None:
        if not hasattr(self, "chk_auto_song_style"):
            return
        preset = song.get("style_preset")
        cfg = self._cfg()
        if self.chk_auto_song_style.isChecked() and isinstance(preset, dict) and preset:
            if self._global_overlay_backup is None:
                self._global_overlay_backup = self._capture_current_style_preset()
            for k, v in preset.items():
                if k in self._SONG_STYLE_KEYS:
                    cfg[k] = v
            if preset.get("lyrics_custom_font_path"):
                register_custom_font(preset["lyrics_custom_font_path"])
            self._sync_overlay_style_controls()
            if self.obs_lyrics_win:
                self.obs_lyrics_win.adapt_window_for_orientation(cfg.get("lyrics_orientation", "horizontal"))
                self.obs_lyrics_win.update()
            self.lbl_song_style_state.setText(f"專屬風格：已套用《{song['title']}》專屬外觀")
            self.lbl_song_style_state.setStyleSheet(f"font-size: 11px; font-weight: bold; color: {ACCENT_CYAN};")
        else:
            if self._global_overlay_backup is not None:
                for k, v in self._global_overlay_backup.items():
                    cfg[k] = v
                self._global_overlay_backup = None
                self._sync_overlay_style_controls()
                if self.obs_lyrics_win:
                    self.obs_lyrics_win.adapt_window_for_orientation(cfg.get("lyrics_orientation", "horizontal"))
                    self.obs_lyrics_win.update()
            self._song_entry_cfg = self._capture_current_style_preset()
            if preset:
                self.lbl_song_style_state.setText(f"專屬風格：《{song['title']}》已存有專屬風格（未自動套用）")
            else:
                self.lbl_song_style_state.setText("專屬風格：目前歌曲使用全域預設")
            self.lbl_song_style_state.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")

    def save_current_song_style_preset(self) -> None:
        if not self._current_song:
            self._toast("請先選擇一首歌曲")
            return
        if self._global_overlay_backup is None and self._song_entry_cfg is not None:
            self._global_overlay_backup = dict(self._song_entry_cfg)
        preset = self._capture_current_style_preset()
        self._current_song["style_preset"] = preset
        self.db.update_song(self._current_song["id"], style_preset=preset)
        self.lbl_song_style_state.setText(f"專屬風格：已記憶《{self._current_song['title']}》專屬外觀")
        self.lbl_song_style_state.setStyleSheet(f"font-size: 11px; font-weight: bold; color: {ACCENT_CYAN};")
        self.refresh_library()
        flash_button_success(self.btn_save_song_style, "已記憶", duration_ms=1200)
        self._toast(f"已將目前字幕外觀記為《{self._current_song['title']}》專屬風格")

    def clear_current_song_style_preset(self) -> None:
        if not self._current_song:
            return
        self._current_song["style_preset"] = None
        self.db.update_song(self._current_song["id"], style_preset="")
        self._apply_song_style_if_needed(self._current_song)
        self.refresh_library()
        self._toast(f"已清除《{self._current_song['title']}》的專屬風格")

    # ------------------------------------------
    # 獨立 OBS 視窗開關與外觀即時同步
    # ------------------------------------------
    def toggle_obs_lyrics_window(self) -> None:
        if self.obs_lyrics_win and self.obs_lyrics_win.isVisible():
            self._save_overlay_pos("obs_karaoke_lyrics", self.obs_lyrics_win)
            self.obs_lyrics_win.close()
        else:
            self.obs_lyrics_win = OBSLyricsWindow(self._cfg)
            self.obs_lyrics_win.closed_signal.connect(self._on_obs_lyrics_closed)
            self._restore_overlay_pos("obs_karaoke_lyrics", self.obs_lyrics_win)
            self.obs_lyrics_win.show()
            self.btn_obs_lyrics.setText(" 關閉 OBS 歌詞")
            self.btn_obs_lyrics.setIcon(get_duotone_icon("stop", 14, "rose"))
            self.btn_obs_lyrics.setStyleSheet(STOP_BTN_STYLE)
            self._push_lyrics_overlay()
            self._toast(f"已開啟浮窗｜OBS 視窗擷取請選：{self.obs_lyrics_win.windowTitle()}")

    def _on_obs_lyrics_closed(self) -> None:
        if self.obs_lyrics_win:
            self._save_overlay_pos("obs_karaoke_lyrics", self.obs_lyrics_win)
        self.obs_lyrics_win = None
        self.btn_obs_lyrics.setText(" 開啟 OBS 歌詞")
        self.btn_obs_lyrics.setIcon(get_duotone_icon("play", 14, "cyan"))
        self.btn_obs_lyrics.setStyleSheet(SUCCESS_BTN_STYLE)

    def toggle_obs_setlist_window(self) -> None:
        if self.obs_setlist_win and self.obs_setlist_win.isVisible():
            self._save_overlay_pos("obs_karaoke_setlist", self.obs_setlist_win)
            self.obs_setlist_win.close()
        else:
            self.obs_setlist_win = OBSSetlistWindow(self._cfg, self.audio.get_spectrum_bars)
            self.obs_setlist_win.closed_signal.connect(self._on_obs_setlist_closed)
            self._restore_overlay_pos("obs_karaoke_setlist", self.obs_setlist_win)
            self.obs_setlist_win.show()
            self.btn_obs_setlist.setText(" 關閉 OBS 歌名歌單")
            self.btn_obs_setlist.setIcon(get_duotone_icon("stop", 14, "rose"))
            self.btn_obs_setlist.setStyleSheet(STOP_BTN_STYLE)
            self._push_setlist_overlay()
            self._toast(f"已開啟浮窗｜OBS 視窗擷取請選：{self.obs_setlist_win.windowTitle()}")

    def _on_obs_setlist_closed(self) -> None:
        if self.obs_setlist_win:
            self._save_overlay_pos("obs_karaoke_setlist", self.obs_setlist_win)
        self.obs_setlist_win = None
        self.btn_obs_setlist.setText(" 開啟 OBS 歌名歌單")
        self.btn_obs_setlist.setIcon(get_duotone_icon("music", 14, "purple"))
        self.btn_obs_setlist.setStyleSheet(PURPLE_BTN_STYLE)

    def _save_overlay_pos(self, key: str, win: QWidget) -> None:
        if self.main_app and hasattr(self.main_app, "_save_window_pos"):
            self.main_app._save_window_pos(key, win)

    def _restore_overlay_pos(self, key: str, win: QWidget) -> None:
        if self.main_app and hasattr(self.main_app, "_restore_window_pos"):
            self.main_app._restore_window_pos(key, win)

    def _push_lyrics_overlay(self, line_progress: float = 0.0, next_wait_ms: int = -1, is_long_gap: bool = False) -> None:
        if self.obs_lyrics_win and self.obs_lyrics_win.isVisible():
            src_lines = self._recorded_lines if self._recording_tap_mode else self._parsed_lines
            first_lyric_ms = -1
            if self._is_synced_lrc and not self._recording_tap_mode and src_lines:
                t0 = int(src_lines[0].get("time_ms", -1))
                if t0 >= 0:
                    first_lyric_ms = t0
            off = int(self._current_song.get("offset_ms", 0) or 0) if self._current_song else 0
            eff_pos_ms = max(0, int(self.audio.position_ms()) + off)
            self.obs_lyrics_win.set_lyrics_state(
                lines=src_lines,
                active_idx=self._active_line_idx,
                line_progress=line_progress,
                next_wait_ms=next_wait_ms,
                is_playing=self.audio.is_playing,
                song_title=(self._current_song.get("title", "") if self._current_song else ""),
                song_ended=self._song_ended,
                line_hidden=(self._line_hidden or self._in_time_gap),
                is_long_gap=is_long_gap,
                song_artist=(self._current_song.get("artist", "") if self._current_song else ""),
                song_pitch=self.audio.pitch_semitones,
                song_meta=self._lrc_meta,
                song_pos_ms=eff_pos_ms,
                first_lyric_ms=first_lyric_ms,
            )

    def _push_setlist_overlay(self) -> None:
        if self.obs_setlist_win and self.obs_setlist_win.isVisible():
            dur = self.audio.duration_ms
            pos = self.audio.position_ms()
            prog = (pos / float(dur)) if dur > 0 else 0.0
            self.obs_setlist_win.set_setlist_state(
                now_title=(self._current_song.get("title", "") if self._current_song else ""),
                now_artist=(self._current_song.get("artist", "") if self._current_song else ""),
                now_pitch=self.audio.pitch_semitones,
                progress=prog,
                is_playing=self.audio.is_playing,
                sung_list=self.db.get_session_setlist(self._session_id),
                queue_list=self._queue,
            )

    def _push_overlays_now(self) -> None:
        self._push_lyrics_overlay()
        self._push_setlist_overlay()

    def _populate_font_combo(self, cmb: QComboBox) -> None:
        """填入完整系統字體清單（將內建隨附的源樣明體月 SB 與常用中／日文字體排於最上方方便挑選）"""
        from karaoke_overlays import register_bundled_fonts
        register_bundled_fonts()
        all_fams = QFontDatabase().families()
        preferred = [
            "源樣明體月 SB",
            "GenYoMin2 TW SB",
            "GenYoMin2 TW",
            "Microsoft JhengHei UI",
            "Microsoft JhengHei",
            "微軟正黑體",
            "Yu Gothic UI",
            "Yu Mincho",
            "Meiryo",
            "Meiryo UI",
            "Noto Sans TC",
            "Noto Serif TC",
            "Noto Sans JP",
            "GenSenRounded TW",
            "源樣明體丹 H",
        ]
        fams_set = set(all_fams)
        ordered = [f for f in preferred if f in fams_set]
        seen = set(ordered)
        for f in all_fams:
            if f not in seen:
                ordered.append(f)
                seen.add(f)
        cmb.clear()
        cmb.addItems(ordered)

    def _select_font_in_combo(self, cmb: QComboBox, family: str) -> None:
        if not family:
            return
        idx = cmb.findText(family)
        if idx < 0:
            cmb.insertItem(0, family)
            idx = 0
        cmb.setCurrentIndex(idx)

    def _sync_overlay_style_controls(self) -> None:
        cfg = self._cfg()
        ctrls = (
            self.cmb_lyrics_orient,
            self.cmb_lyrics_anim,
            self.cmb_lyrics_exit_anim,
            self.cmb_lyrics_style,
            self.cmb_lyrics_font,
            self.sld_lyrics_size,
            self.sld_lyrics_spacing,
            self.sld_lyrics_speed,
            self.sld_lyrics_outline,
            self.cmb_lyrics_align,
            self.chk_show_sub,
            self.chk_show_intro_info,
            self.chk_hide_idle,
            self.cmb_setlist_mode,
            self.cmb_setlist_font,
            self.chk_show_key_badge,
        )
        for w in ctrls:
            w.blockSignals(True)

        idx_o = self.cmb_lyrics_orient.findData(cfg.get("lyrics_orientation", "horizontal"))
        self.cmb_lyrics_orient.setCurrentIndex(max(0, idx_o))
        idx_an = self.cmb_lyrics_anim.findData(cfg.get("lyrics_anim", "random"))
        self.cmb_lyrics_anim.setCurrentIndex(max(0, idx_an))
        idx_ex = self.cmb_lyrics_exit_anim.findData(cfg.get("lyrics_exit_anim", "glitch_noise"))
        self.cmb_lyrics_exit_anim.setCurrentIndex(max(0, idx_ex))
        idx = self.cmb_lyrics_style.findData(cfg.get("lyrics_style", "focus_3line"))
        self.cmb_lyrics_style.setCurrentIndex(max(0, idx))
        self._select_font_in_combo(self.cmb_lyrics_font, cfg.get("lyrics_font", "Microsoft JhengHei UI"))
        self.sld_lyrics_size.setValue(int(cfg.get("lyrics_size", 34)))
        self.sld_lyrics_spacing.setValue(int(cfg.get("lyrics_letter_spacing", 0)))
        self.sld_lyrics_speed.setValue(int(cfg.get("lyrics_anim_speed", 100)))
        self.sld_lyrics_outline.setValue(int(cfg.get("lyrics_outline_width", 5)))
        idx_a = self.cmb_lyrics_align.findData(cfg.get("lyrics_align", "center"))
        self.cmb_lyrics_align.setCurrentIndex(max(0, idx_a))
        self.chk_show_sub.setChecked(bool(cfg.get("lyrics_show_sub", True)))
        self.chk_show_intro_info.setChecked(bool(cfg.get("lyrics_show_intro_info", True)))
        self.chk_hide_idle.setChecked(bool(cfg.get("lyrics_hide_idle", False)))
        idx_m = self.cmb_setlist_mode.findData(cfg.get("setlist_mode", "both"))
        self.cmb_setlist_mode.setCurrentIndex(max(0, idx_m))
        self._select_font_in_combo(self.cmb_setlist_font, cfg.get("setlist_font", "Microsoft JhengHei UI"))
        self.chk_show_key_badge.setChecked(bool(cfg.get("setlist_show_key_badge", True)))

        _style_swatch_btn(self.btn_lrc_accent, cfg.get("lyrics_accent", "#9bb7f7"))
        _style_swatch_btn(self.btn_lrc_text, cfg.get("lyrics_text_color", "#f2f6ff"))
        _style_swatch_btn(self.btn_setlist_accent, cfg.get("setlist_accent", "#c8a2e8"))

        for w in ctrls:
            w.blockSignals(False)

    def _on_orient_changed(self, *_args) -> None:
        self._on_overlay_cfg_changed()
        orient = self.cmb_lyrics_orient.currentData() or "horizontal"
        if self.obs_lyrics_win and self.obs_lyrics_win.isVisible():
            self.obs_lyrics_win.adapt_window_for_orientation(orient)

    _OVERLAY_PRESET_KEYS = (
        "lyrics_orientation",
        "lyrics_style",
        "lyrics_anim",
        "lyrics_exit_anim",
        "lyrics_font",
        "lyrics_anim_speed",
        "lyrics_size",
        "lyrics_outline_width",
        "lyrics_letter_spacing",
        "lyrics_align",
        "lyrics_accent",
        "lyrics_text_color",
        "lyrics_show_sub",
        "lyrics_show_intro_info",
        "lyrics_hide_idle",
        "setlist_frame_style",
        "setlist_font",
        "setlist_bg_color",
        "setlist_border_color",
        "setlist_text_color",
        "setlist_muted_color",
        "setlist_accent",
    )

    def _capture_overlay_preset(self) -> dict:
        cfg = self._cfg()
        return {k: cfg.get(k) for k in self._OVERLAY_PRESET_KEYS if k in cfg}

    def _apply_overlay_preset(self, data: dict) -> None:
        cfg = self._cfg()
        for k in self._OVERLAY_PRESET_KEYS:
            if k in data:
                val = data[k]
                if k in ("lyrics_font", "setlist_font") and val:
                    try:
                        from karaoke_overlays import resolve_default_lyrics_font
                        if val in ("源樣明體月 SB", "GenYoMin2 TW SB", "GenYoMin2 TW"):
                            val = resolve_default_lyrics_font()
                        elif val not in set(QFontDatabase().families()):
                            val = "Microsoft JhengHei UI"
                    except Exception:
                        pass
                cfg[k] = val
        self._sync_overlay_style_controls()
        self._save_app_cfg()
        if self.obs_lyrics_win:
            self.obs_lyrics_win.adapt_window_for_orientation(cfg.get("lyrics_orientation", "horizontal"))
            self.obs_lyrics_win._roll_line_motion(cfg)
            self.obs_lyrics_win._line_enter_t = time.monotonic()
            self.obs_lyrics_win.update()
        if self.obs_setlist_win:
            self.obs_setlist_win.update()

    def randomize_overlay_style(self) -> None:
        """懶人一鍵隨機生成一組協調的歌詞方向、版型、動態動畫與柔光配色"""
        cfg = self._cfg()
        orient = random.choice(("horizontal", "vertical"))
        style = random.choice(("focus_3line", "karaoke_sweep", "minimal_dual"))
        anim = random.choice(("random",) + LYRICS_ANIM_MODES)
        exit_anim = random.choice(("random",) + LYRICS_EXIT_ANIM_MODES)
        palettes = [
            ("#9bb7f7", "#c8a2e8"),  # 星夜藍紫
            ("#92cde6", "#8fd4ae"),  # 清泉青綠
            ("#e8a8bc", "#d8b4e2"),  # 櫻花粉紫
            ("#e8cf94", "#e5a988"),  # 暖陽香檳
            ("#b4c6f8", "#9ad0ec"),  # 晴空霧藍
        ]
        lrc_acc, sl_acc = random.choice(palettes)
        cfg["lyrics_orientation"] = orient
        cfg["lyrics_style"] = style
        cfg["lyrics_anim"] = anim
        cfg["lyrics_exit_anim"] = exit_anim
        cfg["lyrics_accent"] = lrc_acc
        cfg["setlist_accent"] = sl_acc
        self._sync_overlay_style_controls()
        self._save_app_cfg()
        if self.obs_lyrics_win:
            self.obs_lyrics_win.adapt_window_for_orientation(orient)
            self.obs_lyrics_win._roll_line_motion(cfg)
            self.obs_lyrics_win._line_enter_t = time.monotonic()
            self.obs_lyrics_win.update()
        if self.obs_setlist_win:
            self.obs_setlist_win.update()
        orient_zh = "直式" if orient == "vertical" else "橫式"
        self._toast(f"已隨機切換為「{orient_zh}」字幕外觀與動態動畫")

    def _pick_custom_font_file(self, target: str) -> None:
        fp, _ = QFileDialog.getOpenFileName(
            self, "載入外部字體檔 (.ttf / .otf)", "", "Font Files (*.ttf *.otf *.ttc)"
        )
        if not fp:
            return
        fam = register_custom_font(fp)
        if not fam:
            self._toast("無法載入此字體檔案，請確認格式")
            return
        cfg = self._cfg()
        norm = fp.replace("\\", "/")
        if target == "setlist":
            cfg["setlist_font"] = fam
            cfg["setlist_custom_font_path"] = norm
            self.cmb_setlist_font.blockSignals(True)
            self._select_font_in_combo(self.cmb_setlist_font, fam)
            self.cmb_setlist_font.blockSignals(False)
        else:
            cfg["lyrics_font"] = fam
            cfg["lyrics_custom_font_path"] = norm
            self.cmb_lyrics_font.blockSignals(True)
            self._select_font_in_combo(self.cmb_lyrics_font, fam)
            self.cmb_lyrics_font.blockSignals(False)
        self._save_app_cfg()
        if self.obs_lyrics_win:
            self.obs_lyrics_win.update()
        if self.obs_setlist_win:
            self.obs_setlist_win.update()
        self._toast(f"已套用字體：{fam}")

    def _on_overlay_cfg_changed(self, *_args) -> None:
        cfg = self._cfg()
        cfg["lyrics_orientation"] = self.cmb_lyrics_orient.currentData()
        cfg["lyrics_anim"] = self.cmb_lyrics_anim.currentData()
        cfg["lyrics_exit_anim"] = self.cmb_lyrics_exit_anim.currentData()
        cfg["lyrics_style"] = self.cmb_lyrics_style.currentData()
        cfg["lyrics_font"] = self.cmb_lyrics_font.currentText() or "Microsoft JhengHei UI"
        cfg["lyrics_size"] = self.sld_lyrics_size.value()
        cfg["lyrics_letter_spacing"] = self.sld_lyrics_spacing.value()
        cfg["lyrics_anim_speed"] = self.sld_lyrics_speed.value()
        cfg["lyrics_outline_width"] = self.sld_lyrics_outline.value()
        cfg["lyrics_align"] = self.cmb_lyrics_align.currentData()
        cfg["lyrics_show_sub"] = self.chk_show_sub.isChecked()
        cfg["lyrics_show_intro_info"] = self.chk_show_intro_info.isChecked()
        cfg["lyrics_hide_idle"] = self.chk_hide_idle.isChecked()
        cfg["setlist_mode"] = self.cmb_setlist_mode.currentData()
        cfg["setlist_font"] = self.cmb_setlist_font.currentText() or "Microsoft JhengHei UI"
        cfg["setlist_show_key_badge"] = self.chk_show_key_badge.isChecked()
        self._save_app_cfg()
        if self.obs_lyrics_win:
            self.obs_lyrics_win._roll_line_motion(cfg)
            self.obs_lyrics_win._line_enter_t = time.monotonic()
            self.obs_lyrics_win.update()
        if self.obs_setlist_win:
            self.obs_setlist_win.update()

    def _pick_overlay_color(self, cfg_key: str, btn: QPushButton) -> None:
        cfg = self._cfg()
        c = QColorDialog.getColor(QColor(cfg.get(cfg_key, "#9bb7f7")), self, "選擇顏色")
        if c.isValid():
            cfg[cfg_key] = c.name()
            _style_swatch_btn(btn, c.name())
            self._save_app_cfg()
            if self.obs_lyrics_win:
                self.obs_lyrics_win.update()
            if self.obs_setlist_win:
                self.obs_setlist_win.update()

    # ------------------------------------------
    # 進／退場動畫懸停 1 秒即時預覽控制
    # ------------------------------------------
    def _on_anim_combo_highlighted(self, kind: str, combo: QComboBox, index: int) -> None:
        if index < 0:
            return
        mode = str(combo.itemData(index) or "")
        anchor = combo.view() if combo.view().isVisible() else combo
        self._schedule_anim_preview(kind, mode, anchor)

    def _schedule_anim_preview(self, kind: str, anim_mode: str, anchor: QWidget) -> None:
        self._anim_preview_pending = (kind, anim_mode, anchor)
        if self._anim_preview_popup is not None and self._anim_preview_popup.isVisible():
            self._anim_preview_timer.stop()
            self._anim_preview_popup.show_preview(kind, anim_mode, anchor)
        else:
            self._anim_preview_timer.start(1000)

    def _show_pending_anim_preview(self) -> None:
        if not self._anim_preview_pending or not self.isVisible():
            return
        kind, anim_mode, anchor = self._anim_preview_pending
        combo = self.cmb_lyrics_exit_anim if kind == "exit" else self.cmb_lyrics_anim
        if not (combo.underMouse() or combo.view().isVisible()):
            self._anim_preview_pending = None
            return
        if self._anim_preview_popup is None:
            self._anim_preview_popup = LyricsAnimPreviewPopup(self._cfg)
        self._anim_preview_popup.show_preview(kind, anim_mode, anchor)

    def _cancel_anim_preview(self) -> None:
        self._anim_preview_timer.stop()
        self._anim_preview_pending = None
        if self._anim_preview_popup is not None:
            self._anim_preview_popup.hide_preview()

    def hideEvent(self, event) -> None:
        self._cancel_anim_preview()
        super().hideEvent(event)

    # ------------------------------------------
    # 關閉與資源清理
    # ------------------------------------------
    def shutdown(self) -> None:
        self._cancel_anim_preview()
        for hf in self._anim_preview_filters:
            hf.detach()
        self._anim_preview_filters.clear()
        if self._anim_preview_popup is not None:
            try:
                self._anim_preview_popup.close()
            except RuntimeError:
                pass
            self._anim_preview_popup = None
        app_inst = QApplication.instance()
        if app_inst is not None:
            try:
                app_inst.removeEventFilter(self)
            except Exception:
                pass
        self._sync_timer.stop()
        worker = getattr(self, "_ai_vocal_worker", None)
        if worker is not None and worker.isRunning():
            worker.request_cancel()
            worker.wait(1500)
        self.audio.shutdown()
        try:
            from karaoke_ai_vocal import release_onnx_session
            release_onnx_session()
        except Exception:
            pass
        for key, win in (("obs_karaoke_lyrics", self.obs_lyrics_win), ("obs_karaoke_setlist", self.obs_setlist_win)):
            if win is not None:
                try:
                    if win.isVisible():
                        self._save_overlay_pos(key, win)
                    win.close()
                except RuntimeError:
                    pass
        self.db.close()
