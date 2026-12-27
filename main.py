import copy
import csv
from datetime import datetime
import html
import os
import random
import re
import sys
import threading
import urllib.parse

# 打包為可攜版 exe 時：優先註冊隨附 bin/（ffmpeg/ffprobe）至 PATH 並固定工作目錄為 exe 所在資料夾
if getattr(sys, "frozen", False):
    _exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    _meipass = getattr(sys, "_MEIPASS", "")
    _prepend = [p for p in (os.path.join(_exe_dir, "bin"), _exe_dir, _meipass) if p and os.path.isdir(p)]
    if _prepend:
        os.environ["PATH"] = os.pathsep.join(_prepend) + os.pathsep + os.environ.get("PATH", "")
    if "--self-check" not in sys.argv:
        try:
            os.chdir(_exe_dir)
        except OSError:
            pass

# 必須在 PyQt5 載入前先預載系統現代版 VC++ Runtime（僅 ~0.5 MB），
# 避免 Windows 上 PyQt5 內附舊版 msvcp140.dll 造成後續懶載入 onnxruntime 時發生 DLL 衝突；
# 同時避免啟動時就預先載入 360 MB 的 onnxruntime，加速啟動並降低防毒掃描誤鎖機率。
if os.name == "nt":
    try:
        import ctypes as _ctypes
        _sys32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
        for _dll_name in ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll", "msvcp140_1.dll"):
            _dll_path = os.path.join(_sys32, _dll_name)
            if os.path.isfile(_dll_path):
                _ctypes.WinDLL(_dll_path)
    except Exception:
        pass

from PyQt5.QtCore import QMimeData, QPoint, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QCursor, QDrag, QIcon, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from auto_updater import (
    UpdateCheckWorker,
    UpdateManagerDialog,
    get_update_cfg,
    has_configured_update_source,
)
from backup_manager import BackupManager, BackupManagerDialog
from bgm_player import BgmAudioEngine, BgmManagerDialog, SidebarBgmMiniCard
from checkin_system import CheckinEngine, CheckinManagerDialog, OBSCheckinOverlayWindow, get_checkin_cfg
from stream_newspaper import StreamNewspaperDialog
from terrarium_wall import OBSTerrariumWindow, TerrariumEngine, TerrariumManagerDialog
from vibe_seismograph import OBSVibeSeismographWindow, VibeSeismographDialog, VibeSeismographEngine
from wheel_system import OBSWheelOverlayWindow, WheelEngine, WheelManagerDialog
from config import (
    APP_VERSION,
    AUDIENCE_DB_FILE,
    CONFIG_FILE,
    DATA_FILE,
    DEFAULT_UPDATE_CONFIG,
    EVENT_TEMPLATE_SPECS,
    ICON_FILE,
    REVENUE_FILE,
    TEMPLATE_KEYS,
    TRANSLATIONS,
    get_default_profile,
)
from card_renderer import CardRenderer
from database import AudienceDatabase, DEFAULT_TAG_PALETTE, get_tag_style_colors
from icons import get_duotone_icon, get_duotone_pixmap
from interactive_tool import InteractiveEngine, InteractiveToolDialog, OBSInteractiveOverlayWindow, get_interactive_style
from karaoke_overlays import get_karaoke_cfg
from karaoke_panel import KaraokeStudioPage
from keyword_counter import KeywordCounterSettingsDialog, OBSKeywordCounterWindow, get_kw_cfg, get_kw_list
from live_chat import (
    LiveChatSettingsDialog,
    OBSLiveChatWindow,
    StreamerMonitorChatWindow,
    get_chat_cfg,
    get_chat_style_list,
)
from number_animator import AnimatedMetricLabel
from obs_windows import OBSAlertWindow, OBSWaterfallWindow
from preset_styles import get_global_theme_metas, get_preset_data_by_index
from progress_bar import OBSProgressBarWindow, ProgressBarSettingsDialog
from revenue_dialog import ChannelScanDialog, MembershipTiersDialog, ModernDatePickerDialog, RevenueReportDialog
from settings_dialogs import AppearanceSettingsDialog
from summary_card import StreamSummaryDialog
from storage import AtomicJsonStorage, load_json_file
from theme import (
    ACCENT_BLUE,
    ACCENT_CYAN,
    ACCENT_GREEN,
    ACCENT_PURPLE,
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
    SIDEBAR_STYLE,
    STOP_BTN_STYLE,
    SUB_TAB_STYLE,
    SUCCESS_BTN_STYLE,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SUB,
    apply_theme_to_widget,
    apply_ui_theme,
    get_ui_theme,
    make_card_frame,
    remap_html_for_theme,
    remap_stylesheet_for_theme,
    remap_tag_colors_for_theme,
    theme_hex,
)
from ui_animations import (
    BreathingStatusDot,
    SidebarNavIndicator,
    animate_accordion_toggle,
    animate_metric_text,
    animate_page_fade,
    animate_progress_value,
    flash_button_success,
    install_hover_glow,
    is_animations_enabled,
    set_animations_enabled,
)
from utils import (
    clean_author_name,
    extract_ecpay_token,
    fetch_youtube_channel_info,
    fetch_youtube_video_title,
    format_display_name,
    get_http_session,
    get_local_emote_path,
    get_platform_icon,
    get_pretty_test_avatar,
    parse_and_format_amount,
    refresh_exchange_rates_async,
)
from widgets_common import (
    AsyncThumbnailLabel,
    CardPreviewCanvasWidget,
    InfoHelpButton,
    LabeledSliderWidget,
    NoFocusItemDelegate,
    ToastNotification,
    ViewerNameDelegate,
)
from workers import (
    BMACWorker,
    ChannelScanWorker,
    ChatWorker,
    ECPayWorker,
    HiveBeeWorker,
    TwitchWorker,
    VODRecoveryWorker,
)
from lightstick_sea import LightstickSeaDialog, LightstickSeaEngine, OBSLightstickSeaWindow
from time_capsule import OBSTimeCapsuleWindow, TimeCapsuleDialog, TimeCapsuleEngine
from postcard_mailbox import OBSPostcardWindow, PostcardMailboxDialog, PostcardMailboxEngine
from fortune_shrine import FortuneShrineDialog, FortuneShrineEngine, OBSFortuneWindow


def _format_soft_status_text(raw_text: str) -> str:
    """移除高飽和亮色圓點表情，統一改為隨低飽和文字色變化的極簡圓點 ●"""
    cleaned = re.sub(r"^[🟢🟡🔴⚪⚠️🔍✅]+\s*", "", (raw_text or "").strip())
    return f"● {cleaned}" if cleaned else ""


def _soften_status_color(color: str) -> str:
    """將任何高飽和狀態色統一柔和化為低飽和莫蘭迪色"""
    mapping = {
        "#55dd55": "#7eb898",
        "#55ff55": "#7eb898",
        "#a970ff": "#a491c9",
        "#9146ff": "#9882c2",
        "#e6b800": "#c9b37d",
        "#ffcc00": "#c9b37d",
        "#ff9900": "#c9a679",
        "#ff5555": "#c98590",
        "#aaaaaa": "#7d8ba8",
    }
    return mapping.get((color or "").lower(), color or "#7d8ba8")


def _format_msg_with_emotes(text: str, size: int = 22) -> str:
    """將 [[EMOJI:url|txt]] 轉為本地 <img> 貼圖，其餘文字安全做 HTML 跳脫"""
    out = []
    last_end = 0
    px = max(14, int(size))
    for match in re.finditer(r"\[\[EMOJI:(.*?)\|(.*?)\]\]", text or ""):
        out.append(html.escape((text or "")[last_end : match.start()]))
        e_url, e_txt = match.group(1), match.group(2)
        local_p = get_local_emote_path(e_url)
        if local_p:
            out.append(f"<img src='{local_p}' width='{px}' height='{px}' style='vertical-align:middle;'>")
        else:
            out.append(html.escape(e_txt))
        last_end = match.end()
    out.append(html.escape((text or "")[last_end:]))
    return "".join(out)


class ViewerTagEditorDialog(QDialog):
    """觀眾彩色標籤快速編輯視窗（支援預設色盤勾選 + 自訂標籤與顏色）"""

    def __init__(self, display_name: str, current_tags: list, all_db_tags: list, custom_colors: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"[設定] 編輯觀眾標籤 — {display_name}")
        self.resize(460, 360)
        self.setProperty("_ytsc_dark_qss", MAIN_STYLESHEET)
        self.setStyleSheet(remap_stylesheet_for_theme(MAIN_STYLESHEET))

        self.selected_tags = list(dict.fromkeys(current_tags or []))
        self.custom_colors = dict(custom_colors or {})
        self._chips: dict = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 16)
        root.setSpacing(12)

        lbl_h = QLabel(f"替「{display_name}」選擇或新增彩色標籤（點擊切換）：")
        lbl_h.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {TEXT_PRIMARY};")
        root.addWidget(lbl_h)

        # 標籤網格卡
        card = make_card_frame()
        cv = QVBoxLayout(card)
        cv.setContentsMargins(12, 12, 12, 12)
        self.grid = QGridLayout()
        self.grid.setSpacing(8)
        cv.addLayout(self.grid)
        root.addWidget(card, 1)

        # 新增自訂標籤列
        add_h = QHBoxLayout()
        add_h.setSpacing(8)
        self.inp_custom = QLineEdit()
        self.inp_custom.setPlaceholderText("輸入新標籤名稱（如：剪輯、親友、MOD）...")
        self.inp_custom.setFixedHeight(32)
        self.inp_custom.returnPressed.connect(self._add_custom_tag)

        self._pending_color = ""
        self.btn_pick_col = QPushButton("色票")
        self.btn_pick_col.setFixedSize(56, 32)
        self.btn_pick_col.clicked.connect(self._pick_custom_color)

        btn_add = QPushButton(" 新增")
        btn_add.setIcon(get_duotone_icon("plus", 14, "green"))
        btn_add.setFixedHeight(32)
        btn_add.clicked.connect(self._add_custom_tag)

        add_h.addWidget(self.inp_custom, 1)
        add_h.addWidget(self.btn_pick_col)
        add_h.addWidget(btn_add)
        root.addLayout(add_h)

        # 底部確認列
        foot = QHBoxLayout()
        foot.addStretch()
        btn_cancel = QPushButton("取消")
        btn_cancel.setFixedHeight(34)
        btn_cancel.clicked.connect(self.reject)
        btn_ok = QPushButton(" 儲存標籤")
        btn_ok.setIcon(get_duotone_icon("edit", 14, "green"))
        btn_ok.setFixedHeight(34)
        btn_ok.setStyleSheet(SUCCESS_BTN_STYLE)
        btn_ok.clicked.connect(self.accept)
        foot.addWidget(btn_cancel)
        foot.addWidget(btn_ok)
        root.addLayout(foot)

        self._candidate_tags = list(dict.fromkeys(list(DEFAULT_TAG_PALETTE.keys()) + list(all_db_tags or []) + self.selected_tags))
        self._rebuild_chips()

    def _pick_custom_color(self) -> None:
        c = QColorDialog.getColor(QColor("#9cb8f0"), self, "選擇標籤主色")
        if c.isValid():
            self._pending_color = c.name()
            self.btn_pick_col.setStyleSheet(
                f"background-color: {c.name()}; color: #14161a; font-weight: bold; border-radius: 0px;"
            )

    def _add_custom_tag(self) -> None:
        txt = self.inp_custom.text().strip()
        if not txt:
            return
        if self._pending_color:
            self.custom_colors[txt] = self._pending_color
        if txt not in self._candidate_tags:
            self._candidate_tags.append(txt)
        if txt not in self.selected_tags:
            self.selected_tags.append(txt)
        self.inp_custom.clear()
        self._pending_color = ""
        self.btn_pick_col.setStyleSheet("")
        self._rebuild_chips()

    def _toggle_tag(self, tag: str) -> None:
        if tag in self.selected_tags:
            self.selected_tags.remove(tag)
        else:
            self.selected_tags.append(tag)
        self._rebuild_chips()

    def _rebuild_chips(self) -> None:
        while self.grid.count():
            it = self.grid.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        for idx, tag in enumerate(self._candidate_tags):
            active = tag in self.selected_tags
            bg, bd, fg = get_tag_style_colors(tag, self.custom_colors)
            btn = QPushButton(f"✓ {tag}" if active else tag)
            btn.setFixedHeight(32)
            btn.setCursor(Qt.PointingHandCursor)
            if active:
                btn.setStyleSheet(
                    f"QPushButton {{ background-color: {bg}; color: {fg}; border: 2px solid {fg}; "
                    "border-radius: 0px; font-weight: bold; font-size: 12px; padding: 2px 10px; }"
                )
            else:
                btn.setStyleSheet(
                    f"QPushButton {{ background-color: {BG_CRUST}; color: {TEXT_SUB}; border: 1px solid {BORDER_SUBTLE}; "
                    f"border-radius: 0px; font-size: 12px; padding: 2px 10px; }}"
                    f"QPushButton:hover {{ border-color: {bd}; color: {fg}; }}"
                )
            btn.clicked.connect(lambda _c=False, t=tag: self._toggle_tag(t))
            self.grid.addWidget(btn, idx // 4, idx % 4)


class LaunchPresetDialog(QDialog):
    """開台『一鍵起飛』預設組合設定對話框"""

    def __init__(self, preset: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("[設定] 開台「一鍵起飛」組合設定")
        self.resize(440, 420)
        self.setProperty("_ytsc_dark_qss", MAIN_STYLESHEET)
        self.setStyleSheet(remap_stylesheet_for_theme(MAIN_STYLESHEET))
        self.preset = dict(preset or {})

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 16)
        root.setSpacing(12)

        lbl = QLabel("勾選點擊「一鍵開台起飛」時要自動啟動的項目：")
        lbl.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {TEXT_PRIMARY};")
        root.addWidget(lbl)

        card = make_card_frame()
        cv = QVBoxLayout(card)
        cv.setContentsMargins(14, 12, 14, 12)
        cv.setSpacing(9)

        items = [
            ("connect_yt", "自動連線 YouTube 直播串流"),
            ("connect_tw", "自動連線 Twitch 直播串流"),
            ("open_waterfall", "開啟 SC 瀑布流 (OBS)"),
            ("open_obs_chat", "開啟即時聊天室 (OBS)"),
            ("open_monitor_chat", "開啟實況主監看聊天室（含觀眾資訊）"),
            ("open_pb", "開啟目標進度條 (OBS)"),
            ("open_kw", "開啟關鍵字計數器 (OBS)"),
            ("open_interactive", "開啟聊天室抽獎與投票 (OBS)"),
            ("open_checkin", "開啟直播簽到通知 (OBS)"),
            ("open_wheel", "開啟幸運轉盤與扭蛋 (OBS)"),
            ("open_vibe", "開啟直播情緒心電圖 (OBS)"),
            ("open_terrarium", "開啟觀眾共創生態瓶 (OBS)"),
            ("open_lightstick", "開啟歌回應援手燈海 (OBS)"),
            ("open_time_capsule", "開啟觀眾時光膠囊 (OBS)"),
            ("open_postcard", "開啟觀眾明信片信箱 (OBS)"),
            ("open_fortune", "開啟今日命運籤詩亭 (OBS)"),
            ("start_bgm", "自動漸入播放開台 BGM（需先匯入曲目）"),
            ("remember_positions", "記住並自動還原各懸浮視窗上次螢幕位置"),
        ]
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        scroll.setWidget(card)
        self.checks = {}
        for key, label in items:
            chk = QCheckBox(label)
            chk.setChecked(bool(self.preset.get(key, False)))
            self.checks[key] = chk
            cv.addWidget(chk)
        root.addWidget(scroll, 1)

        foot = QHBoxLayout()
        foot.addStretch()
        btn_cancel = QPushButton("取消")
        btn_cancel.setFixedHeight(34)
        btn_cancel.clicked.connect(self.reject)
        btn_ok = QPushButton(" 儲存組合")
        btn_ok.setIcon(get_duotone_icon("sparkle", 14, "green"))
        btn_ok.setFixedHeight(34)
        btn_ok.setStyleSheet(SUCCESS_BTN_STYLE)
        btn_ok.clicked.connect(self._on_save)
        foot.addWidget(btn_cancel)
        foot.addWidget(btn_ok)
        root.addLayout(foot)

    def _on_save(self) -> None:
        for k, chk in self.checks.items():
            self.preset[k] = chk.isChecked()
        self.accept()


DEFAULT_TOOLS_ORDER = [
    "live_chat",
    "progress_bar",
    "keyword_counter",
    "bgm",
    "vibe",
    "wheel",
    "interactive",
    "fortune_shrine",
    "lightstick_sea",
    "checkin",
    "terrarium",
    "time_capsule",
    "postcard_mailbox",
    "newspaper",
    "backup",
]

TOOLS_CATEGORY_TABS = [
    ("custom", "我的工具箱"),
    ("core", "常用畫面"),
    ("interactive", "互動企劃"),
    ("community", "社群紀念"),
]

TOOL_CATEGORY_MAP = {
    "live_chat": "core",
    "progress_bar": "core",
    "keyword_counter": "core",
    "bgm": "core",
    "vibe": "core",
    "wheel": "interactive",
    "interactive": "interactive",
    "fortune_shrine": "interactive",
    "lightstick_sea": "interactive",
    "checkin": "community",
    "terrarium": "community",
    "time_capsule": "community",
    "postcard_mailbox": "community",
    "newspaper": "community",
    "backup": "community",
}


class _DragGripWidget(QWidget):
    """卡片右上 6 點拖曳握把（純 QPainter 繪製，深淺模式皆清晰不破字）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(22, 26)
        self.setCursor(Qt.OpenHandCursor)
        self.setToolTip("按住卡片拖曳可自由調整小工具排列順序")
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        self.setStyleSheet("background: transparent; border: none;")

    def paintEvent(self, _ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        dot_c = QColor(theme_hex(TEXT_MUTED))
        dot_c.setAlpha(185)
        p.setPen(Qt.NoPen)
        p.setBrush(dot_c)
        for col in (7, 13):
            for row in (7, 13, 19):
                p.drawEllipse(col - 1, row - 1, 3, 3)
        p.end()


class DraggableToolCard(QFrame):
    """支援拖曳排序與放置高亮預覽的實況小工具卡片。"""

    MIME_TYPE = "application/x-ytsc-tool-id"

    def __init__(self, tool_id: str, on_drop_cb, parent=None):
        super().__init__(parent)
        self.tool_id = str(tool_id)
        self._on_drop_cb = on_drop_cb
        self._drag_start_pos = None
        self._is_drop_hover = False
        self.setAcceptDrops(True)
        self.setObjectName("CardFrame")
        self.setStyleSheet(
            f"QFrame#CardFrame {{ background-color: {BG_MANTLE}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; }}"
        )

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._drag_start_pos = event.pos()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if not (event.buttons() & Qt.LeftButton) or self._drag_start_pos is None:
            return super().mouseMoveEvent(event)
        if (event.pos() - self._drag_start_pos).manhattanLength() < QApplication.startDragDistance():
            return super().mouseMoveEvent(event)

        self._drag_start_pos = None
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(self.MIME_TYPE, self.tool_id.encode("utf-8"))
        drag.setMimeData(mime)

        # 繪製半透明卡片拖曳幽靈預覽
        src_pix = self.grab()
        ghost = QPixmap(src_pix.size())
        ghost.fill(Qt.transparent)
        gp = QPainter(ghost)
        gp.setOpacity(0.84)
        gp.drawPixmap(0, 0, src_pix)
        gp.setOpacity(1.0)
        gp.setPen(QPen(QColor(theme_hex(ACCENT_BLUE)), 2.0))
        gp.drawRect(ghost.rect().adjusted(1, 1, -2, -2))
        gp.end()

        drag.setPixmap(ghost)
        drag.setHotSpot(event.pos())
        drag.exec_(Qt.MoveAction)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_start_pos = None
        super().mouseReleaseEvent(event)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasFormat(self.MIME_TYPE):
            src_id = bytes(event.mimeData().data(self.MIME_TYPE)).decode("utf-8", errors="ignore")
            if src_id and src_id != self.tool_id:
                self._is_drop_hover = True
                self.update()
                event.acceptProposedAction()
                return
        event.ignore()

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasFormat(self.MIME_TYPE):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, _event) -> None:
        if self._is_drop_hover:
            self._is_drop_hover = False
            self.update()

    def dropEvent(self, event) -> None:
        self._is_drop_hover = False
        self.update()
        if event.mimeData().hasFormat(self.MIME_TYPE):
            src_id = bytes(event.mimeData().data(self.MIME_TYPE)).decode("utf-8", errors="ignore")
            if src_id and src_id != self.tool_id and callable(self._on_drop_cb):
                self._on_drop_cb(src_id, self.tool_id)
                event.acceptProposedAction()
                return
        event.ignore()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self._is_drop_hover:
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            ac = QColor(theme_hex(ACCENT_BLUE))
            fill_c = QColor(ac)
            fill_c.setAlpha(28)
            p.fillRect(self.rect().adjusted(2, 2, -2, -2), fill_c)
            pen = QPen(ac, 2.0, Qt.DashLine)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawRect(self.rect().adjusted(2, 2, -3, -3))
            p.end()


class ToolsCustomizeDialog(QDialog):
    """自訂「實況小工具」要顯示的工具與排序管理視窗（即時同步主畫面）。"""

    def __init__(self, main_app, parent=None):
        super().__init__(parent)
        self.main_app = main_app
        self.setWindowTitle("[設定] 自訂「我的工具箱」與順序")
        self.setMinimumSize(460, 560)
        self.resize(480, 600)
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.setProperty("_ytsc_dark_qss", MAIN_STYLESHEET)
        self.setStyleSheet(remap_stylesheet_for_theme(MAIN_STYLESHEET))

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        ic = QLabel()
        ic.setPixmap(get_duotone_pixmap("tools", 20, "amber"))
        t = QLabel("自訂「我的工具箱」與排列順序")
        t.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {TEXT_PRIMARY};")
        hdr.addWidget(ic)
        hdr.addWidget(t)
        hdr.addStretch()
        root.addLayout(hdr)

        hint = QLabel("勾選要放進「我的工具箱」分頁的工具卡片；可在此用上下鍵調整順序，或直接在「我的工具箱」拖曳卡片自由擺放。")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"font-size: 12px; color: {TEXT_SUB};")
        root.addWidget(hint)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setStyleSheet(f"QScrollArea {{ border: 1px solid {BORDER_SUBTLE}; background: transparent; }}")
        self.list_host = QWidget()
        self.list_host.setObjectName("ytsc_scroll_host")
        self.list_host.setStyleSheet("#ytsc_scroll_host { background: transparent; }")
        self.list_v = QVBoxLayout(self.list_host)
        self.list_v.setContentsMargins(10, 10, 10, 10)
        self.list_v.setSpacing(6)
        self.scroll.setWidget(self.list_host)
        root.addWidget(self.scroll, 1)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        btn_show_all = QPushButton(" 全部放入")
        btn_show_all.setIcon(get_duotone_icon("check", 14, "green"))
        btn_show_all.setFixedHeight(34)
        btn_show_all.setCursor(Qt.PointingHandCursor)
        btn_show_all.clicked.connect(self._on_show_all)

        btn_reset = QPushButton(" 恢復預設")
        btn_reset.setIcon(get_duotone_icon("refresh", 14, "slate"))
        btn_reset.setFixedHeight(34)
        btn_reset.setCursor(Qt.PointingHandCursor)
        btn_reset.clicked.connect(self._on_reset)

        btn_done = QPushButton("完成")
        btn_done.setFixedHeight(34)
        btn_done.setMinimumWidth(84)
        btn_done.setCursor(Qt.PointingHandCursor)
        btn_done.setStyleSheet(PRIMARY_BTN_STYLE)
        btn_done.clicked.connect(self.accept)

        foot.addWidget(btn_show_all)
        foot.addWidget(btn_reset)
        foot.addStretch()
        foot.addWidget(btn_done)
        root.addLayout(foot)

        self._rebuild_rows()
        apply_theme_to_widget(self)

    def _rebuild_rows(self) -> None:
        while self.list_v.count():
            item = self.list_v.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        order = list(self.main_app.tools_order)
        hidden_set = set(self.main_app.tools_hidden)
        total = len(order)

        for idx, tid in enumerate(order):
            meta = self.main_app._tool_meta.get(tid, {})
            row = QFrame()
            row.setObjectName("CardFrame")
            row.setStyleSheet(
                f"QFrame#CardFrame {{ background-color: {BG_MANTLE}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; }}"
            )
            rh = QHBoxLayout(row)
            rh.setContentsMargins(10, 7, 10, 7)
            rh.setSpacing(8)

            chk = QCheckBox()
            chk.setChecked(tid not in hidden_set)
            chk.toggled.connect(lambda checked, _tid=tid: self.main_app.set_tool_hidden(_tid, not checked))
            rh.addWidget(chk)

            ic = QLabel()
            ic.setFixedSize(22, 22)
            ic.setAlignment(Qt.AlignCenter)
            ic.setPixmap(get_duotone_pixmap(meta.get("icon", "tools"), 16, meta.get("tone", "blue")))
            ic.setStyleSheet("background: transparent; border: none;")
            rh.addWidget(ic)

            lbl = QLabel(meta.get("title", tid))
            lbl.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {TEXT_PRIMARY}; background: transparent;")
            rh.addWidget(lbl, 1)

            btn_up = QPushButton()
            btn_up.setIcon(get_duotone_icon("chevron_up", 13, "slate"))
            btn_up.setFixedSize(28, 26)
            btn_up.setEnabled(idx > 0)
            btn_up.setToolTip("上移一格")
            btn_up.clicked.connect(lambda _c=False, _tid=tid: self._move(_tid, -1))
            rh.addWidget(btn_up)

            btn_dn = QPushButton()
            btn_dn.setIcon(get_duotone_icon("chevron_down", 13, "slate"))
            btn_dn.setFixedSize(28, 26)
            btn_dn.setEnabled(idx < total - 1)
            btn_dn.setToolTip("下移一格")
            btn_dn.clicked.connect(lambda _c=False, _tid=tid: self._move(_tid, 1))
            rh.addWidget(btn_dn)

            self.list_v.addWidget(row)

        self.list_v.addStretch()
        apply_theme_to_widget(self.list_host)

    def _move(self, tid: str, delta: int) -> None:
        self.main_app.move_tool_step(tid, delta)
        self._rebuild_rows()

    def _on_show_all(self) -> None:
        self.main_app.reset_tools_layout(unhide_only=True)
        self._rebuild_rows()

    def _on_reset(self) -> None:
        self.main_app.reset_tools_layout(unhide_only=False)
        self._rebuild_rows()


class SCApp(QWidget):
    channel_info_loaded = pyqtSignal(dict)
    yt_title_resolved = pyqtSignal(str, str)
    tw_meta_resolved = pyqtSignal(str, str, str)
    old_titles_repaired = pyqtSignal(dict)

    def __init__(self):
        super().__init__()
        self.storage = AtomicJsonStorage()

        self.alert_queue = []
        self.is_alert_playing = False
        self.is_refreshing_ui = False
        self.member_tiers_cache = {}
        self.kw_counted_viewers = set()
        self.first_time_viewers_session = set()
        self.returning_viewers_session = {}
        self.return_alert_days = 30
        self.viewer_tag_colors = {}
        self.window_positions = {}
        self.launch_preset = {
            "connect_yt": True,
            "connect_tw": False,
            "open_waterfall": True,
            "open_obs_chat": True,
            "open_monitor_chat": True,
            "open_pb": False,
            "open_kw": False,
            "open_interactive": False,
            "open_checkin": False,
            "open_wheel": False,
            "start_bgm": False,
            "remember_positions": True,
        }
        self.backup_settings = {
            "enabled": True,
            "interval_minutes": 60,
            "backup_on_exit": True,
            "max_keep": 10,
            "last_backup_ts": "",
        }

        # 背景執行緒與 Worker
        self.chat_thread = None
        self.chat_worker = None
        self.ecpay_thread = None
        self.ecpay_worker = None
        self.hivebee_thread = None
        self.hivebee_worker = None
        self.bmac_thread = None
        self.bmac_worker = None
        self.twitch_thread = None
        self.twitch_worker = None
        self.vod_thread = None
        self.vod_worker = None
        self.scan_thread = None
        self.scan_worker = None
        self.batch_vod_queue = []
        self.batch_vod_import_chat = True

        # 子視窗參考
        self.appearance_window = None
        self.obs_window = None
        self.obs_alert_window = None
        self.revenue_window = None
        self.pb_window = None
        self.pb_settings_window = None
        self.kw_window = None
        self.kw_settings_window = None
        self.live_chat_window = None
        self.live_chat_settings_window = None
        self.monitor_chat_window = None
        self.interactive_window = None
        self.interactive_obs_window = None
        self.checkin_window = None
        self.checkin_obs_window = None
        self.wheel_window = None
        self.wheel_obs_window = None
        self.newspaper_window = None
        self.vibe_window = None
        self.vibe_obs_window = None
        self.terrarium_window = None
        self.terrarium_obs_window = None
        self.lightstick_window = None
        self.lightstick_obs_window = None
        self.time_capsule_window = None
        self.time_capsule_obs_window = None
        self.postcard_window = None
        self.postcard_obs_window = None
        self.fortune_window = None
        self.fortune_obs_window = None
        self.bgm_manager_window = None
        self.dialog_preview_canvas = None
        self.interactive_engine = InteractiveEngine(self)
        self.checkin_engine = CheckinEngine(self)
        self.wheel_engine = WheelEngine(self)
        self.vibe_engine = VibeSeismographEngine(self)
        self.terrarium_engine = TerrariumEngine(self)
        self.lightstick_engine = LightstickSeaEngine(self)
        self.time_capsule_engine = TimeCapsuleEngine(self)
        self.postcard_engine = PostcardMailboxEngine(self)
        self.fortune_engine = FortuneShrineEngine(self)
        self.checkin_engine.checked_in.connect(self.terrarium_engine.handle_checkin_event)
        self.bgm_engine = BgmAudioEngine(self)
        self._loading_bgm_cfg = False

        # 直播場次狀態
        self.is_live_now = False
        self.live_video_id = ""
        self.current_session_id = datetime.now().strftime("%Y-%m-%d")
        self.current_session_title = "未分類收益 / 本機紀錄"
        self.current_session_thumb = ""

        # 設定與資料
        self.current_lang = "zh"
        self.ui_theme = "dark"
        self.active_slot = 0
        self.active_global_theme_idx = 0
        self.onboarding_done = os.path.exists(CONFIG_FILE)
        self.tools_order = list(DEFAULT_TOOLS_ORDER)
        self.tools_hidden = []
        self._tool_cards = {}
        self._tool_meta = {}
        self._tools_customize_dialog = None
        self.app_update_settings = dict(DEFAULT_UPDATE_CONFIG)
        self._latest_update_info = None
        self._startup_update_worker = None
        self._global_theme_btn_groups = []
        self.profiles = [
            get_default_profile("存檔一", self.current_lang),
        ]
        self.cards = []
        self.revenue_records = []
        self._preview_template_mode = False

        self.saved_yt_input = ""
        self.saved_yt_cookies_path = ""
        self.saved_ecpay_url = ""
        self.saved_hivebee_url = ""
        self.saved_bmac_token = ""
        self.saved_twitch_input = ""

        # 訊號綁定（跨執行緒安全回主執行緒更新）
        self.channel_info_loaded.connect(self._apply_channel_info)
        self.yt_title_resolved.connect(self._apply_yt_real_title)
        self.tw_meta_resolved.connect(self._apply_tw_meta)
        self.old_titles_repaired.connect(self._apply_repaired_titles)

        self.setWindowTitle(f"YouTube & ECPay SC Studio v{APP_VERSION}")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.resize(1180, 920)

        self.load_config()
        try:
            from icons import set_icon_theme_mode
            set_icon_theme_mode(self.ui_theme)
        except Exception:
            pass
        self.bgm_engine.settings_changed.connect(self._on_bgm_settings_changed)
        self.bgm_engine.state_changed.connect(self._sync_tools_bgm_btn)
        self.bgm_engine.toast_requested.connect(self.show_toast)
        self.load_cards()
        self.load_revenue()
        self.audience_db = AudienceDatabase(AUDIENCE_DB_FILE)
        self.audience_db.backfill_members_from_revenue(self.revenue_records)
        self.selected_viewer_key = None

        self.audience_refresh_timer = QTimer(self)
        self.audience_refresh_timer.setSingleShot(True)
        self.audience_refresh_timer.timeout.connect(self._flush_audience_ui)

        self.backup_manager = BackupManager(self)
        self.backup_timer = QTimer(self)
        self.backup_timer.timeout.connect(self._on_scheduled_backup_tick)
        self.backup_timer.start(300000)  # 每 5 分鐘檢查是否到達定時備份間隔
        QTimer.singleShot(4000, self._maybe_auto_check_updates)

        self.init_main_ui()
        # 樣式表掛載於 SCApp 本體（避開 QApplication 全域重建瓶頸，深淺切換 6~8x 加速）
        base_win_qss = MAIN_STYLESHEET + SIDEBAR_STYLE
        self.setProperty("_ytsc_main_window", True)
        self.setProperty("_ytsc_dark_qss", base_win_qss)
        self.setStyleSheet(remap_stylesheet_for_theme(base_win_qss, self.ui_theme))
        apply_ui_theme(self.ui_theme, QApplication.instance())
        self._refresh_theme_toggle_btn()
        self._refresh_nav_indicator_color()

        QTimer.singleShot(500, self.auto_start_platforms_on_boot)
        QTimer.singleShot(2500, self._on_scheduled_backup_tick)
        if not self.onboarding_done:
            QTimer.singleShot(550, self._maybe_open_first_run_wizard)
        refresh_exchange_rates_async(force=False)

    # ==========================================
    # 基礎工具與語系
    # ==========================================
    def get_text(self, key: str) -> str:
        lang_dict = TRANSLATIONS.get(self.current_lang, TRANSLATIONS["zh"])
        return lang_dict.get(key, key)

    def get_active_profile(self) -> dict:
        if 0 <= self.active_slot < len(self.profiles):
            return self.profiles[self.active_slot]
        self.active_slot = 0
        return self.profiles[0]

    def show_toast(self, message: str, duration_ms: int = 2200) -> None:
        ToastNotification(message, self, duration_ms=duration_ms, replace=True)

    def _refresh_theme_toggle_btn(self) -> None:
        if not hasattr(self, "btn_theme_toggle"):
            return
        is_light = self.ui_theme == "light"
        is_zh = self.current_lang == "zh"
        if is_light:
            self.btn_theme_toggle.setText(" 淺色" if is_zh else " Light")
            self.btn_theme_toggle.setIcon(get_duotone_icon("sun", 14, "amber"))
            self.btn_theme_toggle.setToolTip("點擊切換為深色炭墨介面" if is_zh else "Switch to Dark theme")
        else:
            self.btn_theme_toggle.setText(" 深色" if is_zh else " Dark")
            self.btn_theme_toggle.setIcon(get_duotone_icon("moon", 14, "blue"))
            self.btn_theme_toggle.setToolTip("點擊切換為淺色畫冊介面" if is_zh else "Switch to Light theme")

    def _refresh_system_menu_btn(self) -> None:
        if not hasattr(self, "btn_system_menu"):
            return
        is_zh = self.current_lang == "zh"
        res = getattr(self, "_latest_update_info", None)
        has_upd = isinstance(res, dict) and bool(res.get("ok") and res.get("has_update") and res.get("download_url"))
        if has_upd:
            latest = str(res.get("latest_version") or "")
            self.btn_system_menu.setText(f" 新版 v{latest}" if is_zh else f" v{latest}")
            self.btn_system_menu.setIcon(get_duotone_icon("sparkle", 14, "amber"))
            self.btn_system_menu.setProperty("_ytsc_dark_qss", AMBER_BTN_STYLE)
            self.btn_system_menu.setStyleSheet(remap_stylesheet_for_theme(AMBER_BTN_STYLE))
        else:
            self.btn_system_menu.setText(" 系統" if is_zh else " Menu")
            self.btn_system_menu.setIcon(get_duotone_icon("settings", 14, "slate"))
            qss = "font-size: 12px; padding: 0 8px;"
            self.btn_system_menu.setProperty("_ytsc_dark_qss", qss)
            self.btn_system_menu.setStyleSheet(remap_stylesheet_for_theme(qss))

    def _open_sidebar_system_menu(self) -> None:
        is_zh = self.current_lang == "zh"
        menu = QMenu(self)
        res = getattr(self, "_latest_update_info", None)
        has_upd = isinstance(res, dict) and bool(res.get("ok") and res.get("has_update") and res.get("download_url"))
        if has_upd:
            latest = str(res.get("latest_version") or "")
            act_upd = menu.addAction(
                get_duotone_icon("sparkle", 14, "amber"),
                f"發現新版 v{latest}！立即更新" if is_zh else f"Update Available (v{latest})",
            )
        else:
            act_upd = menu.addAction(
                get_duotone_icon("download", 14, "blue"),
                f"檢查更新（目前 v{APP_VERSION}）" if is_zh else f"Check Updates (v{APP_VERSION})",
            )
        act_guide = menu.addAction(
            get_duotone_icon("sparkle", 14, "amber"),
            "新手導覽 · OBS 小抄" if is_zh else "Setup Guide · OBS Tips",
        )
        menu.addSeparator()
        act_lang = menu.addAction(
            get_duotone_icon("globe", 14, "slate"),
            "語言：繁體中文（切換英文）" if is_zh else "Language: English (Switch to ZH)",
        )
        anim_on = is_animations_enabled()
        act_anim = menu.addAction(
            get_duotone_icon("sparkle", 14, "cyan" if anim_on else "slate"),
            ("介面微動畫：開啟" if anim_on else "介面微動畫：關閉")
            if is_zh
            else ("UI Motion: On" if anim_on else "UI Motion: Off"),
        )

        btn = getattr(self, "btn_system_menu", None)
        pos = btn.mapToGlobal(QPoint(0, -menu.sizeHint().height() - 4)) if btn is not None else QCursor.pos()
        chosen = menu.exec_(pos)
        if chosen == act_upd:
            self.open_update_manager()
        elif chosen == act_guide:
            self.open_quick_start_wizard(first_run=False)
        elif chosen == act_lang:
            self.toggle_language()
        elif chosen == act_anim:
            self.toggle_ui_animations()

    def _get_nav_indicator_color(self, idx: int) -> str:
        if self.ui_theme == "light":
            palette = ["#3b5d8a", "#2b6470", "#2e6b48", "#993e4e", "#855814", "#694d7a"]
        else:
            palette = getattr(self, "_nav_indicator_colors", ["#8fb2d9", "#7db8c4", "#90b09b", "#c98b96", "#d4be98", "#b39fc4"])
        return palette[idx] if 0 <= idx < len(palette) else palette[0]

    def _refresh_nav_indicator_color(self) -> None:
        if not hasattr(self, "nav_indicator") or not hasattr(self, "nav_buttons"):
            return
        cur_idx = self.content_stack.currentIndex() if hasattr(self, "content_stack") else 0
        if 0 <= cur_idx < len(self.nav_buttons):
            self.nav_indicator.move_to_button(
                self.nav_buttons[cur_idx],
                self._get_nav_indicator_color(cur_idx),
                animate=False,
            )

    def toggle_ui_theme(self) -> None:
        self.ui_theme = "light" if self.ui_theme != "light" else "dark"
        apply_ui_theme(self.ui_theme, QApplication.instance())
        self._refresh_theme_toggle_btn()
        self._refresh_anim_toggle_btn()
        self._refresh_system_menu_btn()
        self._refresh_nav_indicator_color()
        self._refresh_tools_category_pills()
        self._refresh_global_theme_buttons()
        self.save_config()
        is_zh = self.current_lang == "zh"
        if self.ui_theme == "light":
            self.show_toast("已切換為淺色畫冊介面" if is_zh else "Switched to Light Gallery theme")
        else:
            self.show_toast("已切換為深色炭墨介面" if is_zh else "Switched to Dark Obsidian theme")

    def _refresh_anim_toggle_btn(self) -> None:
        if not hasattr(self, "btn_anim_toggle"):
            return
        on = is_animations_enabled()
        is_zh = self.current_lang == "zh"
        if on:
            self.btn_anim_toggle.setText(" 介面動畫：開啟" if is_zh else " Motion: On")
            self.btn_anim_toggle.setIcon(get_duotone_icon("sparkle", 15, "cyan"))
        else:
            self.btn_anim_toggle.setText(" 介面動畫：關閉" if is_zh else " Motion: Off")
            self.btn_anim_toggle.setIcon(get_duotone_icon("sparkle", 15, "slate"))

    def toggle_ui_animations(self) -> None:
        new_val = not is_animations_enabled()
        set_animations_enabled(new_val)
        self._refresh_anim_toggle_btn()
        self._refresh_theme_toggle_btn()
        self.save_config()
        self.show_toast("已開啟介面動畫" if new_val else "已關閉介面動畫")

    # ==========================================
    # 主介面架構（現代左側邊欄工作室設計）
    # ==========================================
    def init_main_ui(self) -> None:
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)

        self.stack = QStackedWidget()

        # 外層殼層：左側導覽列 + 右側內容區
        self.shell_page = QWidget()
        shell_h = QHBoxLayout(self.shell_page)
        shell_h.setContentsMargins(0, 0, 0, 0)
        shell_h.setSpacing(0)

        # === 左側導覽側邊欄 ===
        sidebar = QFrame()
        sidebar.setObjectName("AppSidebar")
        sidebar.setFixedWidth(206)
        sb_v = QVBoxLayout(sidebar)
        sb_v.setContentsMargins(14, 18, 14, 16)
        sb_v.setSpacing(6)

        # 品牌標頭（藝廊畫冊極簡排版）
        brand_row = QHBoxLayout()
        brand_row.setSpacing(6)
        lbl_brand = QLabel("YTSC STUDIO")
        lbl_brand.setStyleSheet(
            f"font-size: 13px; font-weight: 600; letter-spacing: 1.0px; color: {TEXT_PRIMARY}; background: transparent;"
        )
        lbl_ver = QLabel(f"v{APP_VERSION}")
        lbl_ver.setStyleSheet(
            f"font-size: 10px; font-weight: 500; letter-spacing: 0.4px; color: {TEXT_MUTED}; "
            f"background-color: transparent; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; padding: 1px 5px;"
        )
        brand_row.addWidget(lbl_brand)
        brand_row.addWidget(lbl_ver)
        brand_row.addStretch()
        sb_v.addLayout(brand_row)

        lbl_sub_brand = QLabel("實況互動與圖層控制台")
        lbl_sub_brand.setStyleSheet(
            f"font-size: 11px; letter-spacing: 0.4px; color: {TEXT_MUTED}; margin-bottom: 12px; background: transparent;"
        )
        sb_v.addWidget(lbl_sub_brand)

        # 導覽按鈕清單（藝廊低飽和向量圖示 + 單一彩色垂直左線指示器）
        self.nav_buttons = []
        self._nav_indicator_colors = ["#8fb2d9", "#7db8c4", "#90b09b", "#c98b96", "#d4be98", "#b39fc4"]
        nav_defs = [
            (" 控制台", "home", "blue", 0),
            (" SC 瀑布流", "waterfall", "cyan", 1),
            (" 收益統計", "revenue", "green", 2),
            (" 歌回控制台", "music", "rose", 3),
            (" 實況小工具", "tools", "amber", 4),
            (" 觀眾管理", "audience", "purple", 5),
        ]
        for label_txt, icon_name, tone, idx in nav_defs:
            btn = QPushButton(label_txt)
            btn.setIcon(get_duotone_icon(icon_name, 18, tone))
            btn.setIconSize(QSize(18, 18))
            btn.setProperty("nav", "true")
            btn.setProperty("active", "true" if idx == 0 else "false")
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFixedHeight(42)
            btn.clicked.connect(lambda _checked=False, i=idx: self.switch_nav_page(i))
            self.nav_buttons.append(btn)
            sb_v.addWidget(btn)

        self.nav_indicator = SidebarNavIndicator(sidebar, self._nav_indicator_colors[0])

        sb_v.addStretch()

        # 側邊欄全域常駐迷你 BGM 控制器（任一分頁皆可一秒控音／切歌／開關）
        self.sidebar_bgm_card = SidebarBgmMiniCard(self.bgm_engine, self.open_bgm_manager, parent=sidebar)
        sb_v.addWidget(self.sidebar_bgm_card)
        sb_v.addSpacing(6)

        # 側邊欄底部：即時連線狀態卡片（0px 藝廊細線方框）
        status_box = QFrame()
        status_box.setStyleSheet(
            f"QFrame {{ background-color: {BG_BASE}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; }}"
            "QLabel { border: none; background: transparent; }"
        )
        st_v = QVBoxLayout(status_box)
        st_v.setContentsMargins(10, 10, 10, 10)
        st_v.setSpacing(6)
        lbl_st_title = QLabel("STATUS · 連線狀態")
        lbl_st_title.setStyleSheet(f"font-size: 10px; font-weight: 500; letter-spacing: 0.9px; color: {TEXT_MUTED};")

        yt_st_row = QHBoxLayout()
        yt_st_row.setContentsMargins(0, 0, 0, 0)
        yt_st_row.setSpacing(7)
        self.sb_yt_pulse = BreathingStatusDot("#5e6a85", active=False, size=14)
        self.sb_yt_dot = QLabel("YouTube 待機中")
        self.sb_yt_dot.setStyleSheet(f"font-size: 12px; color: {TEXT_SUB};")
        yt_st_row.addWidget(self.sb_yt_pulse)
        yt_st_row.addWidget(self.sb_yt_dot, 1)

        tw_st_row = QHBoxLayout()
        tw_st_row.setContentsMargins(0, 0, 0, 0)
        tw_st_row.setSpacing(7)
        self.sb_tw_pulse = BreathingStatusDot("#5e6a85", active=False, size=14)
        self.sb_tw_dot = QLabel("Twitch 待機中")
        self.sb_tw_dot.setStyleSheet(f"font-size: 12px; color: {TEXT_SUB};")
        tw_st_row.addWidget(self.sb_tw_pulse)
        tw_st_row.addWidget(self.sb_tw_dot, 1)

        st_v.addWidget(lbl_st_title)
        st_v.addLayout(yt_st_row)
        st_v.addLayout(tw_st_row)
        sb_v.addWidget(status_box)
        sb_v.addSpacing(8)

        # 全域快捷區：一鍵測試 ＋ 極簡雙膠囊工具列（深淺主題 / 系統與更新選單）
        self.btn_test = QPushButton(" 一鍵測試")
        self.btn_test.setIcon(get_duotone_icon("sparkle", 15, "blue"))
        self.btn_test.setIconSize(QSize(15, 15))
        self.btn_test.setFixedHeight(36)
        self.btn_test.setStyleSheet(PRIMARY_BTN_STYLE)
        self.btn_test.setCursor(Qt.PointingHandCursor)
        self.btn_test.clicked.connect(self.run_one_click_test)
        sb_v.addWidget(self.btn_test)

        util_row = QHBoxLayout()
        util_row.setSpacing(6)

        self.btn_theme_toggle = QPushButton()
        self.btn_theme_toggle.setIconSize(QSize(14, 14))
        self.btn_theme_toggle.setFixedHeight(32)
        self.btn_theme_toggle.setCursor(Qt.PointingHandCursor)
        self.btn_theme_toggle.setStyleSheet("font-size: 12px; padding: 0 8px;")
        self.btn_theme_toggle.clicked.connect(self.toggle_ui_theme)
        self._refresh_theme_toggle_btn()

        self.btn_system_menu = QPushButton()
        self.btn_system_menu.setIconSize(QSize(14, 14))
        self.btn_system_menu.setFixedHeight(32)
        self.btn_system_menu.setCursor(Qt.PointingHandCursor)
        self.btn_system_menu.setToolTip("檢查更新、OBS 新手小抄、切換語言與介面微動畫")
        self.btn_system_menu.clicked.connect(self._open_sidebar_system_menu)
        self._refresh_system_menu_btn()

        util_row.addWidget(self.btn_theme_toggle, 1)
        util_row.addWidget(self.btn_system_menu, 1)
        sb_v.addLayout(util_row)

        # === 右側主分頁內容堆疊 ===
        self.content_stack = QStackedWidget()
        self.page_home = self.create_home_page()
        self.page_sc = self.create_sc_page()
        self.page_revenue = RevenueReportDialog(self, embedded=True)
        self.revenue_window = self.page_revenue
        self.page_karaoke = KaraokeStudioPage(self)
        self.page_karaoke.audio.state_changed.connect(self.bgm_engine.on_karaoke_state_changed)
        self.page_tools = self.create_tools_page()
        self.page_audience = self.create_audience_page()

        self.content_stack.addWidget(self.page_home)
        self.content_stack.addWidget(self.page_sc)
        self.content_stack.addWidget(self.page_revenue)
        self.content_stack.addWidget(self.page_karaoke)
        self.content_stack.addWidget(self.page_tools)
        self.content_stack.addWidget(self.page_audience)

        shell_h.addWidget(sidebar)
        shell_h.addWidget(self.content_stack, 1)

        self.page_editor = self.create_editor_page()

        self.stack.addWidget(self.shell_page)
        self.stack.addWidget(self.page_editor)
        main_layout.addWidget(self.stack)

        # 恢復歷史輸入框（阻斷訊號防止互相覆寫）
        for widget, val in (
            (self.yt_input, self.saved_yt_input),
            (self.twitch_input, self.saved_twitch_input),
            (self.ecpay_input, self.saved_ecpay_url),
            (self.hivebee_input, self.saved_hivebee_url),
            (self.bmac_input, self.saved_bmac_token),
        ):
            if val:
                widget.blockSignals(True)
                widget.setText(val)
                widget.blockSignals(False)

        self.apply_language_texts()
        QTimer.singleShot(0, self._refresh_nav_indicator_color)

    def switch_nav_page(self, idx: int) -> None:
        prev_idx = self.content_stack.currentIndex()
        self.content_stack.setCurrentIndex(idx)
        for i, btn in enumerate(self.nav_buttons):
            btn.setProperty("active", "true" if i == idx else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        if hasattr(self, "nav_indicator") and 0 <= idx < len(self.nav_buttons):
            col = self._get_nav_indicator_color(idx)
            self.nav_indicator.move_to_button(self.nav_buttons[idx], col, animate=(prev_idx != idx))
        if prev_idx != idx:
            animate_page_fade(self.content_stack.currentWidget(), duration_ms=185)
        if idx == 0:
            for lbl in (getattr(self, "ch_subs_val", None), getattr(self, "ch_videos_val", None), getattr(self, "ch_views_val", None)):
                if lbl is not None and hasattr(lbl, "replay"):
                    lbl.replay()
        elif idx == 2:
            if getattr(self, "page_revenue", None) is not None:
                self.page_revenue.refresh_stats()
                if hasattr(self.page_revenue, "seg_pill"):
                    mode_btn = {
                        "day": self.page_revenue.btn_day,
                        "month": self.page_revenue.btn_month,
                        "year": self.page_revenue.btn_year,
                    }.get(self.page_revenue.filter_mode, self.page_revenue.btn_day)
                    QTimer.singleShot(0, lambda b=mode_btn: self.page_revenue.seg_pill.move_to_button(b, animate=False))
        elif idx == 3:
            if getattr(self, "page_karaoke", None) is not None:
                self.page_karaoke._sync_overlay_style_controls()
        elif idx == 5:
            self.refresh_audience_list()
            if self.selected_viewer_key:
                self.render_viewer_detail(self.selected_viewer_key)

    def _make_page_header(self, title: str, subtitle: str, icon_name: str = "", icon_tone: str = "blue") -> QHBoxLayout:
        h = QHBoxLayout()
        h.setSpacing(12)
        if icon_name:
            badge = QLabel()
            badge.setFixedSize(40, 40)
            badge.setAlignment(Qt.AlignCenter)
            badge.setPixmap(get_duotone_pixmap(icon_name, 22, icon_tone))
            badge.setStyleSheet(
                f"background-color: {BG_MANTLE}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px;"
            )
            h.addWidget(badge)
        v = QVBoxLayout()
        v.setSpacing(2)
        lt = QLabel(title)
        lt.setStyleSheet(f"font-size: 20px; font-weight: bold; color: {TEXT_PRIMARY}; background: transparent;")
        ls = QLabel(subtitle)
        ls.setStyleSheet(f"font-size: 12px; color: {TEXT_SUB}; background: transparent;")
        v.addWidget(lt)
        v.addWidget(ls)
        h.addLayout(v, 1)
        return h

    # ==========================================
    # Page 1: 控制台 (平台連線 + YT 頻道儀表板)
    # ==========================================
    def create_home_page(self) -> QWidget:
        page = QWidget()
        outer_v = QVBoxLayout(page)
        outer_v.setContentsMargins(24, 20, 24, 20)
        outer_v.setSpacing(16)

        home_hdr = self._make_page_header("實況控制台", "快速管理 YouTube、Twitch 與第三方贊助連線狀態", "home", "blue")
        self.btn_one_click_launch = QPushButton(" 一鍵開台")
        self.btn_one_click_launch.setIcon(get_duotone_icon("sparkle", 16, "green"))
        self.btn_one_click_launch.setIconSize(QSize(16, 16))
        self.btn_one_click_launch.setFixedHeight(36)
        self.btn_one_click_launch.setStyleSheet(SUCCESS_BTN_STYLE)
        self.btn_one_click_launch.setCursor(Qt.PointingHandCursor)
        self.btn_one_click_launch.setToolTip("依自訂組合一鍵啟動常用連線與懸浮視窗")
        self.btn_one_click_launch.clicked.connect(self.run_one_click_launch)

        self.btn_launch_preset = QPushButton(" 組合設定")
        self.btn_launch_preset.setIcon(get_duotone_icon("settings", 15, "slate"))
        self.btn_launch_preset.setIconSize(QSize(15, 15))
        self.btn_launch_preset.setFixedHeight(36)
        self.btn_launch_preset.setCursor(Qt.PointingHandCursor)
        self.btn_launch_preset.clicked.connect(self.open_launch_preset_dialog)

        home_hdr.addWidget(self.btn_one_click_launch)
        home_hdr.addWidget(self.btn_launch_preset)
        outer_v.addLayout(home_hdr)

        main_h = QHBoxLayout()
        main_h.setSpacing(18)

        left_layout = QVBoxLayout()
        left_layout.setSpacing(12)

        # 1. YouTube 連線卡片
        yt_card = make_card_frame()
        yt_v = QVBoxLayout(yt_card)
        yt_v.setContentsMargins(16, 14, 16, 14)
        yt_v.setSpacing(10)

        yt_head_row = QHBoxLayout()
        yt_head_row.setSpacing(8)
        yt_icon_lbl = QLabel()
        yt_icon_lbl.setPixmap(get_platform_icon("YouTube", 20).pixmap(20, 20))
        self.lbl_yt_header = QLabel("YouTube 直播串流")
        self.lbl_yt_header.setStyleSheet(f"color: {TEXT_PRIMARY}; font-weight: bold; font-size: 15px;")
        self.btn_member_tiers = QPushButton(" 會員價格")
        self.btn_member_tiers.setIcon(get_duotone_icon("crown", 15, "amber"))
        self.btn_member_tiers.setIconSize(QSize(15, 15))
        self.btn_member_tiers.setFixedHeight(28)
        self.btn_member_tiers.setStyleSheet("font-size: 12px; padding: 2px 10px;")
        self.btn_member_tiers.setToolTip("自動抓取或設定 YouTube 各階會員名稱與價格")
        self.btn_member_tiers.clicked.connect(self.open_membership_tiers_dialog)
        yt_head_row.addWidget(yt_icon_lbl)
        yt_head_row.addWidget(self.lbl_yt_header)
        yt_head_row.addStretch()
        yt_head_row.addWidget(self.btn_member_tiers)
        yt_v.addLayout(yt_head_row)

        yt_row = QHBoxLayout()
        yt_row.setSpacing(8)
        self.yt_input = QLineEdit()
        self.yt_input.setPlaceholderText("輸入頻道網址（例如 @handle）或直播連結...")
        self.yt_input.setFixedHeight(34)
        self.yt_input.textChanged.connect(self.on_yt_input_changed)

        self.btn_capture = QPushButton(" 連線 YT")
        self.btn_capture.setIcon(get_duotone_icon("play", 15, "blue"))
        self.btn_capture.setIconSize(QSize(15, 15))
        self.btn_capture.setFixedHeight(34)
        self.btn_capture.setStyleSheet(PRIMARY_BTN_STYLE)
        self.btn_capture.clicked.connect(self.toggle_capture)

        self.btn_vod = QPushButton(" VOD 補漏")
        self.btn_vod.setIcon(get_duotone_icon("download", 15, "slate"))
        self.btn_vod.setIconSize(QSize(15, 15))
        self.btn_vod.setFixedHeight(34)
        self.btn_vod.clicked.connect(self.manual_vod_recovery)

        yt_row.addWidget(self.yt_input, 1)
        yt_row.addWidget(self.btn_capture)
        yt_row.addWidget(self.btn_vod)
        yt_v.addLayout(yt_row)

        self.status_label = QLabel("● 待機中 — 支援自動偵測開播與 VOD 補檔")
        self.status_label.setStyleSheet(f"color: {TEXT_SUB}; font-size: 12px;")
        yt_v.addWidget(self.status_label)
        left_layout.addWidget(yt_card)

        # 2. Twitch 連線卡片
        tw_card = make_card_frame()
        tw_v = QVBoxLayout(tw_card)
        tw_v.setContentsMargins(16, 14, 16, 14)
        tw_v.setSpacing(10)

        tw_head_row = QHBoxLayout()
        tw_head_row.setSpacing(8)
        tw_icon_lbl = QLabel()
        tw_icon_lbl.setPixmap(get_platform_icon("Twitch", 20).pixmap(20, 20))
        self.lbl_tw_header = QLabel("Twitch 直播串流")
        self.lbl_tw_header.setStyleSheet(f"color: {TEXT_PRIMARY}; font-weight: bold; font-size: 15px;")
        tw_head_row.addWidget(tw_icon_lbl)
        tw_head_row.addWidget(self.lbl_tw_header)
        tw_head_row.addStretch()
        tw_v.addLayout(tw_head_row)

        tw_row = QHBoxLayout()
        tw_row.setSpacing(8)
        self.twitch_input = QLineEdit()
        self.twitch_input.setPlaceholderText("輸入 Twitch 網址或頻道 ID（免登入直連）...")
        self.twitch_input.setFixedHeight(34)
        self.twitch_input.textChanged.connect(self.on_twitch_input_changed)

        self.btn_twitch = QPushButton(" 連線 Twitch")
        self.btn_twitch.setIcon(get_duotone_icon("play", 15, "purple"))
        self.btn_twitch.setIconSize(QSize(15, 15))
        self.btn_twitch.setFixedHeight(34)
        self.btn_twitch.setStyleSheet(PURPLE_BTN_STYLE)
        self.btn_twitch.clicked.connect(self.toggle_twitch_listener)

        tw_row.addWidget(self.twitch_input, 1)
        tw_row.addWidget(self.btn_twitch)
        tw_v.addLayout(tw_row)

        self.twitch_status_label = QLabel("● 待機中 — 免登入即時監聽互動與贊助")
        self.twitch_status_label.setStyleSheet(f"color: {TEXT_SUB}; font-size: 12px;")
        tw_v.addWidget(self.twitch_status_label)
        left_layout.addWidget(tw_card)

        # 3. 第三方贊助管道 (可摺疊)
        third_card = make_card_frame()
        third_v = QVBoxLayout(third_card)
        third_v.setContentsMargins(16, 14, 16, 14)
        third_v.setSpacing(8)

        third_head = QHBoxLayout()
        third_head.setSpacing(8)
        third_ico = QLabel()
        third_ico.setPixmap(get_duotone_pixmap("layers", 18, "cyan"))
        self.lbl_third_header = QLabel("第三方贊助管道綁定")
        self.lbl_third_header.setStyleSheet(f"color: {TEXT_PRIMARY}; font-weight: bold; font-size: 14px;")

        self.btn_toggle_third = QPushButton(" 展開詳細設定")
        self.btn_toggle_third.setIcon(get_duotone_icon("chevron_down", 15, "cyan"))
        self.btn_toggle_third.setIconSize(QSize(15, 15))
        self.btn_toggle_third.setFixedHeight(28)
        self.btn_toggle_third.setCursor(Qt.PointingHandCursor)
        self.btn_toggle_third.setStyleSheet("font-size: 12px; padding: 2px 10px;")

        third_head.addWidget(third_ico)
        third_head.addWidget(self.lbl_third_header)
        third_head.addStretch()
        third_head.addWidget(self.btn_toggle_third)
        third_v.addLayout(third_head)

        self.third_party_box = QWidget()
        self.third_party_box.setVisible(False)
        tp_v = QVBoxLayout(self.third_party_box)
        tp_v.setContentsMargins(0, 6, 0, 0)
        tp_v.setSpacing(6)

        # 綠界 ECPay
        ec_row = QHBoxLayout()
        self.ecpay_input = QLineEdit()
        self.ecpay_input.setPlaceholderText("貼上綠界播報網址或 32 碼 Token...")
        self.ecpay_input.textChanged.connect(self.on_ecpay_input_changed)
        self.btn_ecpay = QPushButton("連線綠界")
        self.btn_ecpay.clicked.connect(self.toggle_ecpay_listener)
        ec_row.addWidget(self.ecpay_input, 1)
        ec_row.addWidget(self.btn_ecpay)
        tp_v.addLayout(ec_row)
        self.home_lbl_ecpay_status = QLabel("● 綠界待機中")
        self.home_lbl_ecpay_status.setStyleSheet(f"color: {TEXT_SUB}; font-size: 11px;")
        tp_v.addWidget(self.home_lbl_ecpay_status)

        # 蜂巢 HiveBee
        hb_row = QHBoxLayout()
        self.hivebee_input = QLineEdit()
        self.hivebee_input.setPlaceholderText("貼上 HiveBee 贊助通知網址...")
        self.hivebee_input.textChanged.connect(self.on_hivebee_input_changed)
        self.btn_hivebee = QPushButton("連線蜂巢")
        self.btn_hivebee.clicked.connect(self.toggle_hivebee_listener)
        hb_row.addWidget(self.hivebee_input, 1)
        hb_row.addWidget(self.btn_hivebee)
        tp_v.addLayout(hb_row)
        self.home_lbl_hivebee_status = QLabel("● HiveBee 待機中")
        self.home_lbl_hivebee_status.setStyleSheet(f"color: {TEXT_SUB}; font-size: 11px;")
        tp_v.addWidget(self.home_lbl_hivebee_status)

        # BMAC
        bm_row = QHBoxLayout()
        self.bmac_input = QLineEdit()
        self.bmac_input.setPlaceholderText("貼上 Buy Me a Coffee Token...")
        self.bmac_input.textChanged.connect(self.on_bmac_input_changed)
        self.btn_bmac = QPushButton("連線 BMAC")
        self.btn_bmac.clicked.connect(self.toggle_bmac_listener)
        bm_row.addWidget(self.bmac_input, 1)
        bm_row.addWidget(self.btn_bmac)
        tp_v.addLayout(bm_row)
        self.home_lbl_bmac_status = QLabel("● BMAC 待機中")
        self.home_lbl_bmac_status.setStyleSheet(f"color: {TEXT_SUB}; font-size: 11px;")
        tp_v.addWidget(self.home_lbl_bmac_status)

        def _toggle_tp():
            vis = not self.third_party_box.isVisible()
            animate_accordion_toggle(self.third_party_box, vis, duration_ms=210)
            is_zh = self.current_lang == "zh"
            self.btn_toggle_third.setText(
                (" 收合詳細設定" if vis else " 展開詳細設定")
                if is_zh
                else (" Hide Settings" if vis else " Show Settings")
            )
            self.btn_toggle_third.setIcon(get_duotone_icon("chevron_up" if vis else "chevron_down", 15, "cyan"))

        self.btn_toggle_third.clicked.connect(_toggle_tp)
        third_v.addWidget(self.third_party_box)
        left_layout.addWidget(third_card)
        left_layout.addStretch()

        # 右欄：YouTube 頻道儀表板
        right_layout = QVBoxLayout()
        right_layout.setSpacing(12)

        ch_card = make_card_frame()
        ch_v = QVBoxLayout(ch_card)
        ch_v.setContentsMargins(18, 18, 18, 18)
        ch_v.setSpacing(16)

        self.ch_banner_lbl = AsyncThumbnailLabel(560, 140, radius=10)
        self.ch_banner_lbl.setMinimumHeight(140)
        self.ch_banner_lbl.setAlignment(Qt.AlignCenter)
        self.ch_banner_lbl.setText("尚未載入頻道橫幅")
        self.ch_banner_lbl.setStyleSheet(
            f"background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; color: {TEXT_MUTED};"
        )
        ch_v.addWidget(self.ch_banner_lbl, 0, Qt.AlignCenter)

        ch_head_h = QHBoxLayout()
        ch_head_h.setSpacing(16)
        self.ch_avatar_lbl = AsyncThumbnailLabel(76, 76, radius=38)
        self.ch_avatar_lbl.setFixedSize(80, 80)
        self.ch_avatar_lbl.setAlignment(Qt.AlignCenter)
        self.ch_avatar_lbl.setStyleSheet(
            f"background-color: {BG_ELEVATED}; border: 2px solid {ACCENT_BLUE}; border-radius: 40px; padding: 0px;"
        )

        ch_title_v = QVBoxLayout()
        ch_title_v.setSpacing(4)
        self.ch_name_lbl = QLabel("尚未連線 YouTube 頻道")
        self.ch_name_lbl.setStyleSheet(f"font-size: 20px; font-weight: bold; color: {TEXT_PRIMARY};")
        self.ch_sub_hint_lbl = QLabel("於左側輸入頻道首頁連結並點擊連線，即可自動載入頻道資訊")
        self.ch_sub_hint_lbl.setStyleSheet(f"font-size: 12px; color: {TEXT_SUB};")
        ch_title_v.addWidget(self.ch_name_lbl)
        ch_title_v.addWidget(self.ch_sub_hint_lbl)

        btn_refresh_ch = QPushButton(" 更新資訊")
        btn_refresh_ch.setIcon(get_duotone_icon("refresh", 15, "blue"))
        btn_refresh_ch.setIconSize(QSize(15, 15))
        btn_refresh_ch.setFixedHeight(34)
        btn_refresh_ch.clicked.connect(self.refresh_channel_dashboard)

        ch_head_h.addWidget(self.ch_avatar_lbl)
        ch_head_h.addLayout(ch_title_v, 1)
        ch_head_h.addWidget(btn_refresh_ch)
        ch_v.addLayout(ch_head_h)

        stats_h = QHBoxLayout()
        stats_h.setSpacing(12)

        def _make_stat_box(icon_name: str, tone: str, title: str, color: str):
            box = QFrame()
            box.setStyleSheet(
                f"QFrame {{ background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; }} "
                "QLabel { border: none; background: transparent; }"
            )
            bv = QVBoxLayout(box)
            bv.setContentsMargins(14, 16, 14, 16)
            bv.setSpacing(6)
            title_row = QHBoxLayout()
            title_row.setSpacing(6)
            title_row.setAlignment(Qt.AlignCenter)
            ico_l = QLabel()
            ico_l.setPixmap(get_duotone_pixmap(icon_name, 15, tone))
            lbl_t = QLabel(title)
            lbl_t.setStyleSheet(f"font-size: 12px; color: {TEXT_SUB}; font-weight: bold;")
            title_row.addWidget(ico_l)
            title_row.addWidget(lbl_t)
            lbl_v = AnimatedMetricLabel("-")
            lbl_v.setAlignment(Qt.AlignCenter)
            lbl_v.setStyleSheet(f"font-size: 22px; color: {color}; font-weight: bold;")
            bv.addLayout(title_row)
            bv.addWidget(lbl_v)
            return box, lbl_v

        box_sub, self.ch_subs_val = _make_stat_box("audience", "rose", "訂閱數", "#e89ca3")
        box_vid, self.ch_videos_val = _make_stat_box("play", "blue", "影片數", ACCENT_BLUE)
        box_view, self.ch_views_val = _make_stat_box("sparkle", "green", "總觀看人數", ACCENT_GREEN)
        stats_h.addWidget(box_sub, 1)
        stats_h.addWidget(box_vid, 1)
        stats_h.addWidget(box_view, 1)
        ch_v.addLayout(stats_h)
        ch_v.addStretch()

        right_layout.addWidget(ch_card, 1)
        main_h.addLayout(left_layout, 5)
        main_h.addLayout(right_layout, 6)
        outer_v.addLayout(main_h, 1)
        return page

    # ==========================================
    # Page 2: SC 瀑布流 (風格存檔 + 雙預覽)
    # ==========================================
    def create_sc_page(self) -> QWidget:
        page = QWidget()
        outer_v = QVBoxLayout(page)
        outer_v.setContentsMargins(24, 20, 24, 20)
        outer_v.setSpacing(16)
        outer_v.addLayout(
            self._make_page_header(
                "SC 瀑布流與全域主題",
                "管理贊助卡片外觀、一般與大額預覽，並一鍵同步所有 OBS 工具主題",
                "waterfall",
                "cyan",
            )
        )

        main_h = QHBoxLayout()
        main_h.setSpacing(18)

        sc_left = QVBoxLayout()
        sc_left.setSpacing(12)

        # 取代原本「風格存檔管理」：改為「全工具一鍵切換主題」
        sc_left.addWidget(self._build_global_theme_card(compact=False))

        ctrl_card = make_card_frame()
        cv = QVBoxLayout(ctrl_card)
        cv.setContentsMargins(16, 16, 16, 16)
        cv.setSpacing(10)

        ctrl_head = QHBoxLayout()
        ctrl_head.setSpacing(8)
        ctrl_ico = QLabel()
        ctrl_ico.setPixmap(get_duotone_pixmap("settings", 17, "amber"))
        lbl_ctrl = QLabel("外觀與懸浮視窗控制")
        lbl_ctrl.setStyleSheet(f"color: {ACCENT_YELLOW}; font-weight: bold; font-size: 14px;")
        ctrl_head.addWidget(ctrl_ico)
        ctrl_head.addWidget(lbl_ctrl)
        ctrl_head.addStretch()
        cv.addLayout(ctrl_head)

        act_row = QHBoxLayout()
        act_row.setSpacing(8)
        self.btn_edit_appearance = QPushButton(" 編輯外觀")
        self.btn_edit_appearance.setIcon(get_duotone_icon("palette", 15, "blue"))
        self.btn_edit_appearance.setIconSize(QSize(15, 15))
        self.btn_edit_appearance.setFixedHeight(38)
        self.btn_edit_appearance.setCursor(Qt.PointingHandCursor)
        self.btn_edit_appearance.setStyleSheet(PRIMARY_BTN_STYLE)
        self.btn_edit_appearance.clicked.connect(self.go_to_editor_page)

        self.btn_toggle_mode = QPushButton(self.get_mode_button_text())
        self.btn_toggle_mode.setIcon(get_duotone_icon("layers", 15, "slate"))
        self.btn_toggle_mode.setIconSize(QSize(15, 15))
        self.btn_toggle_mode.setFixedHeight(38)
        self.btn_toggle_mode.setCursor(Qt.PointingHandCursor)
        self.btn_toggle_mode.clicked.connect(self.toggle_scroll_mode)

        act_row.addWidget(self.btn_edit_appearance, 1)
        act_row.addWidget(self.btn_toggle_mode, 1)
        cv.addLayout(act_row)

        self.btn_toggle_overlay = QPushButton(" 開啟 SC 瀑布懸浮視窗")
        self.btn_toggle_overlay.setIcon(get_duotone_icon("play", 16, "green"))
        self.btn_toggle_overlay.setIconSize(QSize(16, 16))
        self.btn_toggle_overlay.setFixedHeight(42)
        self.btn_toggle_overlay.setCursor(Qt.PointingHandCursor)
        self.btn_toggle_overlay.setStyleSheet(SUCCESS_BTN_STYLE)
        self.btn_toggle_overlay.clicked.connect(self.toggle_obs_window)
        cv.addWidget(self.btn_toggle_overlay)

        sc_left.addWidget(ctrl_card)
        sc_left.addStretch()

        # 右欄：雙預覽畫布
        sc_right = QVBoxLayout()
        sc_right.setSpacing(12)
        prev_card = make_card_frame()
        prev_card_outer = QVBoxLayout(prev_card)
        prev_card_outer.setContentsMargins(12, 12, 12, 12)

        prev_scroll = QScrollArea()
        prev_scroll.setWidgetResizable(True)
        prev_inner = QWidget()
        prev_inner.setObjectName("ytsc_scroll_host")
        prev_inner.setStyleSheet("#ytsc_scroll_host { background: transparent; }")
        prev_v = QVBoxLayout(prev_inner)
        prev_v.setContentsMargins(12, 10, 12, 10)
        prev_v.setSpacing(14)

        norm_h = QHBoxLayout()
        norm_h.setSpacing(7)
        norm_ico = QLabel()
        norm_ico.setPixmap(get_duotone_pixmap("layers", 16, "blue"))
        lbl_prev_norm = QLabel("一般 SC 樣式預覽")
        lbl_prev_norm.setStyleSheet(f"color: {TEXT_PRIMARY}; font-weight: bold; font-size: 13px;")
        norm_h.addWidget(norm_ico)
        norm_h.addWidget(lbl_prev_norm)
        norm_h.addStretch()
        prev_v.addLayout(norm_h)
        self.home_preview_std = CardPreviewCanvasWidget(self, is_high_tier_preview=False, compact=True)
        prev_v.addWidget(self.home_preview_std, 0, Qt.AlignCenter)

        big_h = QHBoxLayout()
        big_h.setSpacing(7)
        big_ico = QLabel()
        big_ico.setPixmap(get_duotone_pixmap("crown", 16, "amber"))
        lbl_prev_big = QLabel("大額 SC 樣式預覽")
        lbl_prev_big.setStyleSheet(f"color: {ACCENT_YELLOW}; font-weight: bold; font-size: 13px;")
        big_h.addWidget(big_ico)
        big_h.addWidget(lbl_prev_big)
        big_h.addStretch()
        prev_v.addLayout(big_h)
        self.home_preview_high = CardPreviewCanvasWidget(self, is_high_tier_preview=True, compact=True)
        prev_v.addWidget(self.home_preview_high, 0, Qt.AlignCenter)
        prev_v.addStretch()

        prev_scroll.setWidget(prev_inner)
        prev_card_outer.addWidget(prev_scroll)
        sc_right.addWidget(prev_card, 1)

        main_h.addLayout(sc_left, 3)
        main_h.addLayout(sc_right, 7)
        outer_v.addLayout(main_h, 1)
        return page

    # ==========================================
    # Page 3: 實況小工具 (第一頁「我的工具箱」完全自訂 ＋ 3 大分類 ＋ 原始大卡片尺寸)
    # ==========================================
    def create_tools_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        tools_hdr = self._make_page_header(
            "實況小工具",
            "第一頁「我的工具箱」可自由挑選並拖曳擺放常用工具 · 其餘分頁隨時瀏覽全部功能",
            "tools",
            "amber",
        )
        self.btn_tools_customize = QPushButton(" 自訂工具箱 (15/15)")
        self.btn_tools_customize.setIcon(get_duotone_icon("settings", 15, "amber"))
        self.btn_tools_customize.setIconSize(QSize(15, 15))
        self.btn_tools_customize.setFixedHeight(36)
        self.btn_tools_customize.setCursor(Qt.PointingHandCursor)
        self.btn_tools_customize.setStyleSheet(AMBER_BTN_STYLE)
        self.btn_tools_customize.setToolTip("勾選要放進「我的工具箱」的卡片，並調整排列順序")
        self.btn_tools_customize.clicked.connect(self.open_tools_customize_dialog)
        tools_hdr.addWidget(self.btn_tools_customize)
        layout.addLayout(tools_hdr)

        # 分頁列：我的工具箱（使用者自訂） / 常用畫面 / 互動企劃 / 社群紀念
        self._active_tools_category = "custom"
        self._tools_cat_btns = {}
        cat_row = QHBoxLayout()
        cat_row.setSpacing(8)
        for cat_key, cat_label in TOOLS_CATEGORY_TABS:
            btn = QPushButton(cat_label)
            btn.setFixedHeight(32)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, ck=cat_key: self._set_tools_category(ck))
            self._tools_cat_btns[cat_key] = btn
            cat_row.addWidget(btn)
        cat_row.addStretch()
        layout.addLayout(cat_row)

        self.tools_grid = QGridLayout()
        self.tools_grid.setSpacing(16)
        self._tool_cards = {}
        self._tool_meta = {}
        self._tool_pin_btns = {}

        def _make_tool_card(tool_id: str, icon_name: str, tone: str, title: str, _title_color: str, desc: str):
            card = DraggableToolCard(tool_id, self._reorder_tool_card)
            card.setMinimumHeight(185)
            install_hover_glow(
                card,
                "ToolStudioCard",
                base_bg=BG_MANTLE,
                hover_bg="#212536",
                base_border=BORDER_SUBTLE,
                hover_border="#424f73",
                radius=0,
            )
            v = QVBoxLayout(card)
            v.setContentsMargins(20, 18, 20, 18)
            v.setSpacing(10)

            head = QHBoxLayout()
            head.setSpacing(12)
            ic = QLabel()
            ic.setFixedSize(40, 40)
            ic.setAlignment(Qt.AlignCenter)
            ic.setPixmap(get_duotone_pixmap(icon_name, 22, tone))
            ic.setStyleSheet(
                f"background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px;"
            )

            lt = QLabel(title)
            lt.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {TEXT_PRIMARY};")

            btn_pin = QPushButton("已放入")
            btn_pin.setFixedHeight(26)
            btn_pin.setCursor(Qt.PointingHandCursor)
            btn_pin.setToolTip("點擊將此工具加入或移出「我的工具箱」")
            btn_pin.clicked.connect(lambda _c=False, tid=tool_id: self._toggle_tool_in_custom_box(tid))
            self._tool_pin_btns[tool_id] = btn_pin

            grip = _DragGripWidget(card)
            head.addWidget(ic)
            head.addWidget(lt)
            head.addStretch()
            head.addWidget(btn_pin)
            head.addWidget(grip)

            ld = QLabel(desc)
            ld.setWordWrap(True)
            ld.setStyleSheet(f"font-size: 12px; color: {TEXT_SUB}; line-height: 1.4;")

            v.addLayout(head)
            v.addWidget(ld)
            v.addStretch()

            self._tool_cards[tool_id] = card
            self._tool_meta[tool_id] = {"title": title, "icon": icon_name, "tone": tone}
            return card, v

        def _cfg_btn(text: str, handler, icon_name: str = "settings", tone: str = "slate") -> QPushButton:
            b = QPushButton(f" {text}")
            b.setIcon(get_duotone_icon(icon_name, 15, tone))
            b.setIconSize(QSize(15, 15))
            b.setFixedHeight(38)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(handler)
            return b

        def _act_btn(text: str, handler, style: str = PRIMARY_BTN_STYLE, icon_name: str = "play", tone: str = "blue") -> QPushButton:
            b = QPushButton(f" {text}")
            b.setIcon(get_duotone_icon(icon_name, 15, tone))
            b.setIconSize(QSize(15, 15))
            b.setFixedHeight(38)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(style)
            b.clicked.connect(handler)
            return b

        # === 常用畫面 (5) ===
        card_chat, chv = _make_tool_card(
            "live_chat", "chat", "purple", "即時聊天室（雙模式）", TEXT_PRIMARY,
            "「OBS 畫面版」可拖曳自訂美觀樣式與貼紙；「實況主監看版」即時帶入觀眾管理備註、會員與看台率。",
        )
        chat_row = QHBoxLayout()
        chat_row.setSpacing(8)
        self.btn_chat_settings = _cfg_btn("設定", self.open_live_chat_settings)
        self.btn_monitor_chat = _cfg_btn("監看", self.toggle_monitor_chat_window, "audience", "blue")
        self.btn_chat_obs = _act_btn("開啟浮窗", self.toggle_live_chat_obs, PURPLE_BTN_STYLE, "play", "purple")
        chat_row.addWidget(self.btn_chat_settings, 1)
        chat_row.addWidget(self.btn_monitor_chat, 1)
        chat_row.addWidget(self.btn_chat_obs, 2)
        chv.addLayout(chat_row)

        card_prog, pv = _make_tool_card(
            "progress_bar", "goal", "amber", "目標進度條管理", TEXT_PRIMARY,
            "設定直播斗內目標金額、動畫風格與外觀樣式，一鍵開啟 OBS 透明進度條。",
        )
        prog_row = QHBoxLayout()
        prog_row.setSpacing(10)
        self.btn_prog_settings = _cfg_btn("設定", self.open_pb_settings)
        self.btn_pb_obs = _act_btn("開啟進度條", self.toggle_pb_obs, AMBER_BTN_STYLE, "play", "amber")
        prog_row.addWidget(self.btn_prog_settings, 1)
        prog_row.addWidget(self.btn_pb_obs, 1)
        pv.addLayout(prog_row)

        card_kw, kv = _make_tool_card(
            "keyword_counter", "counter", "cyan", "關鍵字計數器", TEXT_PRIMARY,
            "偵測聊天室指定關鍵字自動 +1（如早安台），透明背景與貼紙自由排版。",
        )
        kw_row = QHBoxLayout()
        kw_row.setSpacing(10)
        self.btn_kw_settings = _cfg_btn("設定", self.open_kw_settings)
        self.btn_kw_obs = _act_btn("開啟計數器", self.toggle_kw_obs, CYAN_BTN_STYLE, "play", "cyan")
        kw_row.addWidget(self.btn_kw_settings, 1)
        kw_row.addWidget(self.btn_kw_obs, 1)
        kv.addLayout(kw_row)

        card_bgm, bgmv = _make_tool_card(
            "bgm", "volume", "cyan", "開台 BGM 播放器", TEXT_PRIMARY,
            "支援多首 BGM 匯入與漸入漸出切換、獨立音量與漸變秒數設定，歌回播放伴奏時自動淡出並恢復。",
        )
        bgm_row = QHBoxLayout()
        bgm_row.setSpacing(10)
        self.btn_bgm_mgr = _cfg_btn("管理與設定", self.open_bgm_manager)
        self.btn_bgm_toggle = _act_btn("漸入播放 BGM", self.bgm_engine.toggle_play_pause, CYAN_BTN_STYLE, "play", "cyan")
        bgm_row.addWidget(self.btn_bgm_mgr, 1)
        bgm_row.addWidget(self.btn_bgm_toggle, 1)
        bgmv.addLayout(bgm_row)

        card_vibe, vbv = _make_tool_card(
            "vibe", "revenue", "cyan", "直播情緒心電圖", TEXT_PRIMARY,
            "即時偵測聊天室熱度與爆笑／神回天氣，繪製墨線心電圖浮窗並自動記錄 VOD 精華時間軸。",
        )
        vb_row = QHBoxLayout()
        vb_row.setSpacing(10)
        self.btn_vibe_mgr = _cfg_btn("精華書籤與設定", self.open_vibe_manager)
        self.btn_vibe_obs = _act_btn("開啟心電圖 (OBS)", self.toggle_vibe_obs, CYAN_BTN_STYLE, "play", "cyan")
        vb_row.addWidget(self.btn_vibe_mgr, 1)
        vb_row.addWidget(self.btn_vibe_obs, 1)
        vbv.addLayout(vb_row)

        # === 互動企劃 (4) ===
        card_wheel, whv = _make_tool_card(
            "wheel", "sparkle", "purple", "幸運轉盤與 SC 扭蛋", TEXT_PRIMARY,
            "自訂選項佔比與扇形配色、多組方案、十連抽揭曉，並支援斗內動畫播畢自動淡入開轉。",
        )
        wh_row = QHBoxLayout()
        wh_row.setSpacing(10)
        self.btn_wheel_mgr = _cfg_btn("管理與轉盤設定", self.open_wheel_manager)
        self.btn_wheel_obs = _act_btn("開啟轉盤浮窗 (OBS)", self.toggle_wheel_obs, PURPLE_BTN_STYLE, "play", "purple")
        wh_row.addWidget(self.btn_wheel_mgr, 1)
        wh_row.addWidget(self.btn_wheel_obs, 1)
        whv.addLayout(wh_row)

        card_inter, iv = _make_tool_card(
            "interactive", "sparkle", "amber", "聊天室抽獎與投票", TEXT_PRIMARY,
            "抓聊天室關鍵字抽獎或即時投票，支援會員加權、30 天看台率門檻與 OBS 透明互動視窗。",
        )
        inter_row = QHBoxLayout()
        inter_row.setSpacing(10)
        self.btn_inter_settings = _cfg_btn("控制面板", self.open_interactive_window)
        self.btn_inter_obs = _act_btn("開啟互動視窗", self.toggle_interactive_obs, AMBER_BTN_STYLE, "play", "amber")
        inter_row.addWidget(self.btn_inter_settings, 1)
        inter_row.addWidget(self.btn_inter_obs, 1)
        iv.addLayout(inter_row)

        card_ft, ftv = _make_tool_card(
            "fortune_shrine", "sparkle", "purple", "今日命運籤詩亭", TEXT_PRIMARY,
            "輸入 !抽籤 翻牌抽出結合觀眾陪伴場次與連簽的專屬運勢與宜忌，SC 自動贈金箔特等籤並支援自訂籤庫。",
        )
        ft_row = QHBoxLayout()
        ft_row.setSpacing(10)
        self.btn_fortune_mgr = _cfg_btn("籤庫與設定", self.open_fortune_manager)
        self.btn_fortune_obs = _act_btn("開啟籤詩亭 (OBS)", self.toggle_fortune_obs, PURPLE_BTN_STYLE, "play", "purple")
        ft_row.addWidget(self.btn_fortune_mgr, 1)
        ft_row.addWidget(self.btn_fortune_obs, 1)
        ftv.addLayout(ft_row)

        card_ls, lsv = _make_tool_card(
            "lightstick_sea", "music", "cyan", "歌回應援手燈海", TEXT_PRIMARY,
            "自訂聊天室應援偵測詞與低飽和莫蘭迪燈色；觀眾刷詞或貼圖即點亮手燈，隨歌回伴奏節拍一起揮舞。",
        )
        ls_row = QHBoxLayout()
        ls_row.setSpacing(10)
        self.btn_lightstick_mgr = _cfg_btn("偵測詞與舞台設定", self.open_lightstick_manager)
        self.btn_lightstick_obs = _act_btn("開啟手燈海 (OBS)", self.toggle_lightstick_obs, CYAN_BTN_STYLE, "play", "cyan")
        ls_row.addWidget(self.btn_lightstick_mgr, 1)
        ls_row.addWidget(self.btn_lightstick_obs, 1)
        lsv.addLayout(ls_row)

        # === 社群紀念 (6) ===
        card_checkin, chkv = _make_tool_card(
            "checkin", "check", "green", "直播自動簽到與排行榜", TEXT_PRIMARY,
            "觀眾本場首次發言自動簽到，記錄累積與連簽 (Streak)、漸進里程碑稱號並同步觀眾管理紀錄。",
        )
        chk_row = QHBoxLayout()
        chk_row.setSpacing(10)
        self.btn_checkin_mgr = _cfg_btn("管理與排行榜", self.open_checkin_manager, "crown", "amber")
        self.btn_checkin_obs = _act_btn("開啟簽到浮窗 (OBS)", self.toggle_checkin_obs, SUCCESS_BTN_STYLE, "play", "green")
        chk_row.addWidget(self.btn_checkin_mgr, 1)
        chk_row.addWidget(self.btn_checkin_obs, 1)
        chkv.addLayout(chk_row)

        card_terra, trv = _make_tool_card(
            "terrarium", "palette", "green", "觀眾共創生態瓶與畫作", TEXT_PRIMARY,
            "支援自訂貼圖、14 種地面／空中／垂掛動作與高度％微調，下播可一鍵匯出 1200×840 典藏紀念畫作。",
        )
        tr_row = QHBoxLayout()
        tr_row.setSpacing(10)
        self.btn_terrarium_mgr = _cfg_btn("管理與匯出畫作", self.open_terrarium_manager)
        self.btn_terrarium_obs = _act_btn("開啟生態瓶 (OBS)", self.toggle_terrarium_obs, SUCCESS_BTN_STYLE, "play", "green")
        tr_row.addWidget(self.btn_terrarium_mgr, 1)
        tr_row.addWidget(self.btn_terrarium_obs, 1)
        trv.addLayout(tr_row)

        card_tc, tcv = _make_tool_card(
            "time_capsule", "calendar", "amber", "觀眾時光膠囊（火漆信封）", TEXT_PRIMARY,
            "觀眾輸入 !膠囊 內容即可封存，由主播統一鎖定解封日期或天數；到期後觀眾再次發言即自動拆封火漆信封。",
        )
        tc_row = QHBoxLayout()
        tc_row.setSpacing(10)
        self.btn_time_capsule_mgr = _cfg_btn("膠囊檔案室與設定", self.open_time_capsule_manager)
        self.btn_time_capsule_obs = _act_btn("開啟時光膠囊 (OBS)", self.toggle_time_capsule_obs, AMBER_BTN_STYLE, "play", "amber")
        tc_row.addWidget(self.btn_time_capsule_mgr, 1)
        tc_row.addWidget(self.btn_time_capsule_obs, 1)
        tcv.addLayout(tc_row)

        card_pc, pcv = _make_tool_card(
            "postcard_mailbox", "chat", "blue", "深夜電台觀眾明信片信箱", TEXT_PRIMARY,
            "審核制投稿信箱：!投稿 或 SC 先進後台待審，主播挑選抽出展示（附齒孔郵票與郵戳），唸完一鍵蓋章「已回復」。",
        )
        pc_row = QHBoxLayout()
        pc_row.setSpacing(10)
        self.btn_postcard_mgr = _cfg_btn("開啟審核信箱", self.open_postcard_manager)
        self.btn_postcard_obs = _act_btn("開啟明信片 (OBS)", self.toggle_postcard_obs, PRIMARY_BTN_STYLE, "play", "blue")
        pc_row.addWidget(self.btn_postcard_mgr, 1)
        pc_row.addWidget(self.btn_postcard_obs, 1)
        pcv.addLayout(pc_row)

        card_news, nsv = _make_tool_card(
            "newspaper", "edit", "amber", "《實況日報》頭版產生器", TEXT_PRIMARY,
            "自動彙整本場發言峰值、流行關鍵字、洗版表情包、簽到與金句，一鍵排版成和紙／純白／深夜報紙頭版。",
        )
        ns_row = QHBoxLayout()
        ns_row.setSpacing(10)
        self.btn_newspaper_demo = _cfg_btn("快速示範號", lambda: self.open_stream_newspaper(demo=True), "sparkle", "slate")
        self.btn_newspaper_open = _act_btn("開啟頭版產生器", lambda: self.open_stream_newspaper(demo=False), AMBER_BTN_STYLE, "play", "amber")
        ns_row.addWidget(self.btn_newspaper_demo, 1)
        ns_row.addWidget(self.btn_newspaper_open, 1)
        nsv.addLayout(ns_row)

        card_bak, bv = _make_tool_card(
            "backup", "download", "blue", "自動定時備份與還原", TEXT_PRIMARY,
            "定時安全備份觀眾備註、標籤、歷史留言、歌庫與收益資料成壓縮檔，支援一鍵安心還原。",
        )
        bak_row = QHBoxLayout()
        bak_row.setSpacing(10)
        self.btn_bak_now = _cfg_btn("立即備份", self.run_manual_backup, "download", "green")
        self.btn_bak_mgr = _act_btn("備份管理", self.open_backup_manager_dialog, PRIMARY_BTN_STYLE, "settings", "blue")
        bak_row.addWidget(self.btn_bak_now, 1)
        bak_row.addWidget(self.btn_bak_mgr, 1)
        bv.addLayout(bak_row)

        self.tools_grid.setColumnStretch(0, 1)
        self.tools_grid.setColumnStretch(1, 1)

        self.tools_empty_hint = make_card_frame()
        eh_v = QVBoxLayout(self.tools_empty_hint)
        eh_v.setContentsMargins(24, 38, 24, 38)
        eh_lbl = QLabel("「我的工具箱」目前還沒有工具，請到右方分類點擊卡片右上角「+ 工具箱」，或點右上角「自訂工具箱」勾選常用工具。")
        eh_lbl.setAlignment(Qt.AlignCenter)
        eh_lbl.setWordWrap(True)
        eh_lbl.setStyleSheet(f"font-size: 13px; color: {TEXT_SUB};")
        eh_v.addWidget(eh_lbl)
        self.tools_empty_hint.hide()

        tools_scroll = QScrollArea()
        tools_scroll.setWidgetResizable(True)
        tools_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        tools_scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        tools_inner = QWidget()
        tools_inner.setObjectName("ytsc_scroll_host")
        tools_inner.setStyleSheet("#ytsc_scroll_host { background: transparent; }")
        ti_v = QVBoxLayout(tools_inner)
        ti_v.setContentsMargins(0, 0, 4, 0)
        ti_v.addLayout(self.tools_grid)
        ti_v.addWidget(self.tools_empty_hint)
        ti_v.addStretch()
        tools_scroll.setWidget(tools_inner)
        layout.addWidget(tools_scroll, 1)

        self._normalize_tools_layout()
        self._rebuild_tools_grid()
        return page

    def _toggle_tool_in_custom_box(self, tool_id: str) -> None:
        hidden_set = set(self.tools_hidden)
        is_in_box = tool_id not in hidden_set
        self.set_tool_hidden(tool_id, is_in_box)
        title = self._tool_meta.get(tool_id, {}).get("title", tool_id)
        if is_in_box:
            self.show_toast(f"已將「{title}」移出我的工具箱（仍可於分類分頁找到）")
        else:
            self.show_toast(f"已將「{title}」放入我的工具箱")

    def _set_tools_category(self, cat_key: str) -> None:
        self._active_tools_category = cat_key if cat_key in ("custom", "core", "interactive", "community") else "custom"
        self._rebuild_tools_grid()

    def _refresh_tools_category_pills(self) -> None:
        if not hasattr(self, "_tools_cat_btns"):
            return
        hidden_set = set(self.tools_hidden)
        custom_ids = [tid for tid in self.tools_order if tid in self._tool_cards and tid not in hidden_set]
        for cat_key, cat_label in TOOLS_CATEGORY_TABS:
            btn = self._tools_cat_btns.get(cat_key)
            if btn is None:
                continue
            if cat_key == "custom":
                cnt = len(custom_ids)
            else:
                cnt = sum(1 for tid in self._tool_cards if TOOL_CATEGORY_MAP.get(tid) == cat_key)
            btn.setText(f"{cat_label} ({cnt})")
            is_sel = (cat_key == getattr(self, "_active_tools_category", "custom"))
            if is_sel:
                qss = (
                    f"QPushButton {{ background-color: {BG_ELEVATED}; color: {TEXT_PRIMARY}; "
                    f"border: 1px solid {ACCENT_BLUE}; border-radius: 0px; font-weight: bold; "
                    "padding: 0px 14px; font-size: 12px; }"
                )
            else:
                qss = (
                    f"QPushButton {{ background-color: {BG_CRUST}; color: {TEXT_SUB}; "
                    f"border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; "
                    "padding: 0px 14px; font-size: 12px; } "
                    f"QPushButton:hover {{ border-color: {ACCENT_BLUE}; color: {TEXT_PRIMARY}; }}"
                )
            btn.setProperty("_ytsc_dark_qss", qss)
            btn.setStyleSheet(remap_stylesheet_for_theme(qss))

        # 同步每張卡片右上角的「放入／已放入工具箱」小按鈕狀態
        for tid, pbtn in getattr(self, "_tool_pin_btns", {}).items():
            in_box = tid not in hidden_set
            if in_box:
                pbtn.setText("已放入")
                pqss = (
                    f"QPushButton {{ background-color: {BG_ELEVATED}; color: {ACCENT_BLUE}; "
                    f"border: 1px solid {ACCENT_BLUE}; border-radius: 0px; padding: 0px 8px; font-size: 11px; font-weight: bold; }} "
                    f"QPushButton:hover {{ border-color: #c98b96; color: #c98b96; }}"
                )
            else:
                pbtn.setText("+ 工具箱")
                pqss = (
                    f"QPushButton {{ background-color: {BG_CRUST}; color: {TEXT_MUTED}; "
                    f"border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; padding: 0px 8px; font-size: 11px; }} "
                    f"QPushButton:hover {{ border-color: {ACCENT_BLUE}; color: {TEXT_PRIMARY}; }}"
                )
            pbtn.setProperty("_ytsc_dark_qss", pqss)
            pbtn.setStyleSheet(remap_stylesheet_for_theme(pqss))

    def _normalize_tools_layout(self) -> None:
        valid = set(DEFAULT_TOOLS_ORDER)
        cleaned = []
        for tid in (self.tools_order or []):
            if tid in valid and tid not in cleaned:
                cleaned.append(tid)
        for tid in DEFAULT_TOOLS_ORDER:
            if tid not in cleaned:
                cleaned.append(tid)
        self.tools_order = cleaned
        self.tools_hidden = [tid for tid in (self.tools_hidden or []) if tid in valid]

    def _rebuild_tools_grid(self) -> None:
        if not hasattr(self, "tools_grid") or not self._tool_cards:
            return
        self._normalize_tools_layout()
        while self.tools_grid.count():
            self.tools_grid.takeAt(0)

        hidden_set = set(self.tools_hidden)
        custom_ids = [tid for tid in self.tools_order if tid in self._tool_cards and tid not in hidden_set]
        active_cat = getattr(self, "_active_tools_category", "custom")
        if active_cat == "custom":
            shown_ids = custom_ids
        else:
            # 各分類分頁一律顯示該分類所有工具，方便隨時挑選並按「+ 工具箱」加入「我的工具箱」
            shown_ids = [tid for tid in self.tools_order if tid in self._tool_cards and TOOL_CATEGORY_MAP.get(tid) == active_cat]

        shown_set = set(shown_ids)
        for tid, card in self._tool_cards.items():
            if tid not in shown_set:
                card.hide()

        for idx, tid in enumerate(shown_ids):
            card = self._tool_cards[tid]
            self.tools_grid.addWidget(card, idx // 2, idx % 2)
            card.show()

        if hasattr(self, "tools_empty_hint"):
            self.tools_empty_hint.setVisible(len(shown_ids) == 0)
        if hasattr(self, "btn_tools_customize"):
            self.btn_tools_customize.setText(f" 自訂工具箱 ({len(custom_ids)}/{len(self._tool_cards)})")
        self._refresh_tools_category_pills()

    def _reorder_tool_card(self, src_id: str, dst_id: str) -> None:
        self._normalize_tools_layout()
        if src_id not in self.tools_order or dst_id not in self.tools_order or src_id == dst_id:
            return
        src_idx = self.tools_order.index(src_id)
        dst_idx = self.tools_order.index(dst_id)
        item = self.tools_order.pop(src_idx)
        self.tools_order.insert(dst_idx, item)
        self._rebuild_tools_grid()
        self.save_config()
        title = self._tool_meta.get(src_id, {}).get("title", src_id)
        self.show_toast(f"已調整「{title}」排列順序")

    def set_tool_hidden(self, tool_id: str, hidden: bool) -> None:
        self._normalize_tools_layout()
        if hidden:
            if tool_id not in self.tools_hidden:
                self.tools_hidden.append(tool_id)
        else:
            self.tools_hidden = [t for t in self.tools_hidden if t != tool_id]
        self._rebuild_tools_grid()
        self.save_config()

    def move_tool_step(self, tool_id: str, delta: int) -> None:
        self._normalize_tools_layout()
        if tool_id not in self.tools_order:
            return
        idx = self.tools_order.index(tool_id)
        new_idx = max(0, min(len(self.tools_order) - 1, idx + int(delta)))
        if new_idx == idx:
            return
        item = self.tools_order.pop(idx)
        self.tools_order.insert(new_idx, item)
        self._rebuild_tools_grid()
        self.save_config()

    def reset_tools_layout(self, unhide_only: bool = False) -> None:
        self.tools_hidden = []
        if not unhide_only:
            self.tools_order = list(DEFAULT_TOOLS_ORDER)
        self._rebuild_tools_grid()
        self.save_config()
        self.show_toast("已顯示全部實況小工具" if unhide_only else "已恢復實況小工具預設順序與顯示")

    def open_tools_customize_dialog(self) -> None:
        dlg = ToolsCustomizeDialog(self, parent=self)
        dlg.exec_()

    def open_update_manager(self) -> None:
        # 若先前已偵測到新版本，直接彈出極簡「立即更新」提示窗
        cached = self._latest_update_info
        if isinstance(cached, dict) and cached.get("ok") and cached.get("has_update") and cached.get("download_url"):
            dlg = UpdateManagerDialog(self, cached_result=cached, parent=self)
            dlg.exec_()
            return

        # 否則點一下直接背景檢查並以輕量通知回報（無新版不彈大視窗）
        cfg = get_update_cfg(self)
        if not has_configured_update_source(cfg):
            self.show_toast(f"目前已是最新版本（v{APP_VERSION}）")
            return
        if self._startup_update_worker is not None and self._startup_update_worker.isRunning():
            self.show_toast("正在檢查最新版本中，請稍候...")
            return
        if hasattr(self, "btn_check_update"):
            self.btn_check_update.setText(" 檢查更新中...")
            self.btn_check_update.setEnabled(False)
        self.show_toast("正在檢查最新版本...")
        self._startup_update_worker = UpdateCheckWorker(cfg, APP_VERSION, self)
        self._startup_update_worker.finished_result.connect(
            lambda res: self._on_update_check_result(res, manual=True)
        )
        self._startup_update_worker.start()

    def _maybe_auto_check_updates(self) -> None:
        cfg = get_update_cfg(self)
        if not cfg.get("auto_check", True) or not has_configured_update_source(cfg):
            return
        if self._startup_update_worker is not None and self._startup_update_worker.isRunning():
            return
        self._startup_update_worker = UpdateCheckWorker(cfg, APP_VERSION, self)
        self._startup_update_worker.finished_result.connect(
            lambda res: self._on_update_check_result(res, manual=False)
        )
        self._startup_update_worker.start()

    def _on_update_check_result(self, res: dict, manual: bool = False, from_dialog: bool = False) -> None:
        self._latest_update_info = res
        self._refresh_system_menu_btn()
        if not isinstance(res, dict) or not res.get("ok"):
            if manual:
                self.show_toast("目前無法連線檢查更新，請稍後再試")
            return

        if res.get("has_update") and res.get("download_url"):
            latest = str(res.get("latest_version") or "")
            if manual:
                dlg = UpdateManagerDialog(self, cached_result=res, parent=self)
                dlg.exec_()
            elif not from_dialog:
                self.show_toast(f"發現新版本 v{latest}！點左下「新版 v{latest}」即可一鍵更新")
        else:
            if manual:
                self.show_toast(f"目前已是最新版本（v{APP_VERSION}）")

    # ==========================================
    # Page 4: 觀眾管理（極簡減法設計：工具收斂 + 三層檔案卡）
    # ==========================================
    def create_audience_page(self) -> QWidget:
        page = QWidget()
        outer_layout = QVBoxLayout(page)
        outer_layout.setContentsMargins(22, 18, 22, 18)
        outer_layout.setSpacing(14)

        outer_layout.addLayout(
            self._make_page_header("觀眾管理與看台分析", "檢視觀眾備註、彩色標籤、近 30 天看台率與各場歷史留言", "audience", "purple")
        )

        splitter = QSplitter(Qt.Horizontal)
        splitter.setHandleWidth(10)

        # === 左側：極簡篩選列 + 寬鬆名單表格 ===
        left_panel = QWidget()
        left_v = QVBoxLayout(left_panel)
        left_v.setContentsMargins(0, 0, 4, 0)
        left_v.setSpacing(10)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(6)
        self.audience_search_input = QLineEdit()
        self.audience_search_input.setPlaceholderText("搜尋觀眾、備註或標籤...")
        self.audience_search_input.setFixedHeight(34)
        self.audience_search_input.textChanged.connect(self.refresh_audience_list)

        self.audience_platform_filter = QComboBox()
        self.audience_platform_filter.addItems(["全部平台", "YouTube", "Twitch"])
        self.audience_platform_filter.setFixedSize(102, 34)
        self.audience_platform_filter.currentIndexChanged.connect(self.refresh_audience_list)

        self.audience_tag_filter = QComboBox()
        self.audience_tag_filter.addItem("全部標籤", "")
        self.audience_tag_filter.setFixedSize(102, 34)
        self.audience_tag_filter.currentIndexChanged.connect(self.refresh_audience_list)

        self.audience_sort_combo = QComboBox()
        self.audience_sort_combo.addItem("最近發言", "last_seen")
        self.audience_sort_combo.addItem("看台率高→低", "attendance")
        self.audience_sort_combo.addItem("斗內高→低", "total_twd")
        self.audience_sort_combo.addItem("發言高→低", "msg_count")
        self.audience_sort_combo.setFixedSize(114, 34)
        self.audience_sort_combo.currentIndexChanged.connect(self.refresh_audience_list)

        filter_row.addWidget(self.audience_search_input, 1)
        filter_row.addWidget(self.audience_platform_filter)
        filter_row.addWidget(self.audience_tag_filter)
        filter_row.addWidget(self.audience_sort_combo)
        left_v.addLayout(filter_row)

        # 第二排：乾淨的資訊摘要 + 只看會員 + 收斂成一顆「管理工具 ▾」下拉選單
        info_row = QHBoxLayout()
        info_row.setSpacing(10)
        self.lbl_audience_count = QLabel("0 位觀眾")
        self.lbl_audience_count.setStyleSheet(f"color: {TEXT_SUB}; font-size: 12px; font-weight: bold;")

        self.audience_members_only_chk = QCheckBox("只看會員")
        self.audience_members_only_chk.setStyleSheet(f"color: {ACCENT_GREEN}; font-weight: bold; font-size: 12px;")
        self.audience_members_only_chk.stateChanged.connect(self.refresh_audience_list)

        btn_aud_tools = QPushButton(" 管理工具")
        btn_aud_tools.setIcon(get_duotone_icon("settings", 14, "slate"))
        btn_aud_tools.setIconSize(QSize(14, 14))
        btn_aud_tools.setFixedHeight(28)
        btn_aud_tools.setCursor(Qt.PointingHandCursor)
        btn_aud_tools.setStyleSheet(
            "QPushButton { font-size: 12px; padding: 2px 10px; } QPushButton::menu-indicator { image: none; width: 0px; }"
        )

        aud_tools_menu = QMenu(btn_aud_tools)
        aud_tools_menu.setStyleSheet(MAIN_STYLESHEET)
        act_recalc_all = aud_tools_menu.addAction(get_duotone_icon("refresh", 14, "cyan"), "自動回調全部觀眾初見日期")
        act_recalc_all.triggered.connect(self.recalc_all_viewers_first_seen)
        act_export_csv = aud_tools_menu.addAction(get_duotone_icon("download", 14, "green"), "匯出觀眾名單 (CSV)")
        act_export_csv.triggered.connect(self.export_viewers_csv)
        aud_tools_menu.addSeparator()
        act_del_sel = aud_tools_menu.addAction(get_duotone_icon("trash", 14, "rose"), "刪除目前所選觀眾")
        act_del_sel.triggered.connect(self.delete_selected_viewer)
        btn_aud_tools.setMenu(aud_tools_menu)

        info_row.addWidget(self.lbl_audience_count)
        info_row.addStretch()
        info_row.addWidget(self.audience_members_only_chk)
        info_row.addWidget(btn_aud_tools)
        left_v.addLayout(info_row)

        self.audience_table = QTableWidget(0, 3)
        self.audience_table.setHorizontalHeaderLabels(["", "觀眾名稱 / 備註", "30天看台率"])
        self.audience_table.setColumnWidth(0, 36)
        self.audience_table.setIconSize(QSize(16, 16))
        self.audience_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.audience_table.setColumnWidth(2, 84)
        self.audience_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.audience_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.audience_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.audience_table.setAlternatingRowColors(False)
        self.audience_table.setFocusPolicy(Qt.NoFocus)
        self.audience_table.verticalHeader().setVisible(False)
        self.audience_table.verticalHeader().setDefaultSectionSize(38)
        self.audience_table.setShowGrid(False)
        self.audience_table.setStyleSheet(
            f"""
            QTableWidget {{
                background-color: {BG_MANTLE};
                border: 1px solid {BORDER_SUBTLE};
                border-radius: 0px;
                padding: 4px;
            }}
            QTableWidget::item {{
                border-bottom: 1px solid #1d2130;
                padding: 2px 4px;
            }}
            QTableWidget::item:selected {{
                background-color: #252d44;
                border-bottom: 1px solid #252d44;
            }}
            """
        )
        self.audience_table.setItemDelegate(NoFocusItemDelegate(self.audience_table))
        self.audience_table.setItemDelegateForColumn(1, ViewerNameDelegate(self.audience_table))
        self.audience_table.itemSelectionChanged.connect(self.on_audience_row_selected)
        left_v.addWidget(self.audience_table, 1)

        # === 右側：三層結構觀眾檔案卡 + 乾淨場次對話軸 ===
        right_panel = QFrame()
        right_panel.setObjectName("AudienceDetailFrame")
        right_panel.setStyleSheet(
            f"QFrame#AudienceDetailFrame {{ background-color: {BG_MANTLE}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; }}"
        )
        right_v = QVBoxLayout(right_panel)
        right_v.setContentsMargins(16, 16, 16, 16)
        right_v.setSpacing(14)

        self.viewer_header_card = QFrame()
        self.viewer_header_card.setObjectName("ViewerProfileCard")
        self.viewer_header_card.setStyleSheet(
            f"QFrame#ViewerProfileCard {{ background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; }} "
            "QLabel { border: none; background: transparent; }"
        )
        card_v = QVBoxLayout(self.viewer_header_card)
        card_v.setContentsMargins(16, 14, 16, 14)
        card_v.setSpacing(12)

        # Layer 1: 頭像 + 暱稱/標籤/初見日期 + 右上精簡雙按鈕 (標籤 / ⋯)
        id_h = QHBoxLayout()
        id_h.setSpacing(14)

        self.detail_avatar_lbl = AsyncThumbnailLabel(56, 56, radius=28)
        self.detail_avatar_lbl.setFixedSize(60, 60)
        self.detail_avatar_lbl.setAlignment(Qt.AlignCenter)
        self.detail_avatar_lbl.setStyleSheet(
            f"background-color: {BG_ELEVATED}; border: 2px solid #3c424d; border-radius: 30px; padding: 0px;"
        )

        id_text_v = QVBoxLayout()
        id_text_v.setSpacing(4)
        self.detail_name_lbl = QLabel("請從左側點選一位觀眾")
        self.detail_name_lbl.setStyleSheet(f"font-size: 17px; font-weight: bold; color: {TEXT_PRIMARY};")
        self.detail_name_lbl.setWordWrap(True)
        self.detail_meta_lbl = QLabel("點選觀眾後即可檢視互動統計與各場歷史留言")
        self.detail_meta_lbl.setStyleSheet(f"font-size: 12px; color: {TEXT_MUTED};")
        id_text_v.addWidget(self.detail_name_lbl)
        id_text_v.addWidget(self.detail_meta_lbl)

        self.btn_edit_tags = QPushButton(" 標籤")
        self.btn_edit_tags.setIcon(get_duotone_icon("palette", 14, "purple"))
        self.btn_edit_tags.setIconSize(QSize(14, 14))
        self.btn_edit_tags.setFixedHeight(30)
        self.btn_edit_tags.setCursor(Qt.PointingHandCursor)
        self.btn_edit_tags.setStyleSheet("font-size: 12px; padding: 2px 10px;")
        self.btn_edit_tags.setToolTip("編輯此觀眾的彩色分類標籤")
        self.btn_edit_tags.clicked.connect(self.edit_selected_viewer_tags)

        self.btn_viewer_more = QPushButton(" 更多")
        self.btn_viewer_more.setIcon(get_duotone_icon("settings", 14, "slate"))
        self.btn_viewer_more.setIconSize(QSize(14, 14))
        self.btn_viewer_more.setFixedHeight(30)
        self.btn_viewer_more.setCursor(Qt.PointingHandCursor)
        self.btn_viewer_more.setStyleSheet(
            "QPushButton { font-size: 12px; padding: 2px 10px; } QPushButton::menu-indicator { image: none; width: 0px; }"
        )

        viewer_more_menu = QMenu(self.btn_viewer_more)
        viewer_more_menu.setStyleSheet(MAIN_STYLESHEET)
        act_recalc_one = viewer_more_menu.addAction(get_duotone_icon("refresh", 14, "cyan"), "自動回調初見（依最早留言）")
        act_recalc_one.triggered.connect(self.recalc_selected_viewer_first_seen)
        act_edit_fs = viewer_more_menu.addAction(get_duotone_icon("calendar", 14, "blue"), "手動修改初見日期...")
        act_edit_fs.triggered.connect(self.edit_selected_viewer_first_seen)
        self.act_toggle_member = viewer_more_menu.addAction(get_duotone_icon("crown", 14, "amber"), "標記 / 取消會員標籤")
        self.act_toggle_member.triggered.connect(self.toggle_selected_viewer_member)
        viewer_more_menu.addSeparator()
        act_del_one = viewer_more_menu.addAction(get_duotone_icon("trash", 14, "rose"), "刪除此觀眾紀錄")
        act_del_one.triggered.connect(self.delete_selected_viewer)
        self.btn_viewer_more.setMenu(viewer_more_menu)

        id_h.addWidget(self.detail_avatar_lbl, 0, Qt.AlignTop)
        id_h.addLayout(id_text_v, 1)
        id_h.addWidget(self.btn_edit_tags, 0, Qt.AlignTop)
        id_h.addWidget(self.btn_viewer_more, 0, Qt.AlignTop)
        card_v.addLayout(id_h)

        # Layer 2: 三格極簡水平數據條（歷史斗內 ｜ 累積發言 ｜ 30天看台率 + 細進度條）
        kpi_strip = QFrame()
        kpi_strip.setObjectName("ViewerKpiStrip")
        kpi_strip.setStyleSheet(
            f"QFrame#ViewerKpiStrip {{ background-color: {BG_BASE}; border: 1px solid #262930; border-radius: 0px; }}"
        )
        kpi_h = QHBoxLayout(kpi_strip)
        kpi_h.setContentsMargins(14, 10, 14, 10)
        kpi_h.setSpacing(16)

        def _make_kpi_col(label_txt: str, init_val: str):
            cv = QVBoxLayout()
            cv.setSpacing(2)
            lt = QLabel(label_txt)
            lt.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED}; font-weight: bold;")
            lv = QLabel(init_val)
            lv.setStyleSheet(f"font-size: 15px; font-weight: bold; color: {TEXT_PRIMARY};")
            cv.addWidget(lt)
            cv.addWidget(lv)
            return cv, lv

        col_twd, self.detail_kpi_twd = _make_kpi_col("歷史斗內", "NT$ 0")
        col_msg, self.detail_kpi_msgs = _make_kpi_col("累積發言", "0 則")

        col_chk = QVBoxLayout()
        col_chk.setSpacing(2)
        lbl_chk_t = QLabel("簽到與連簽")
        lbl_chk_t.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED}; font-weight: bold;")
        self.detail_kpi_checkin = QLabel("0 場")
        self.detail_kpi_checkin.setStyleSheet(f"font-size: 15px; font-weight: bold; color: {ACCENT_GREEN};")
        self.detail_kpi_checkin_sub = QLabel("尚無簽到紀錄")
        self.detail_kpi_checkin_sub.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
        col_chk.addWidget(lbl_chk_t)
        col_chk.addWidget(self.detail_kpi_checkin)
        col_chk.addWidget(self.detail_kpi_checkin_sub)

        col_att = QVBoxLayout()
        col_att.setSpacing(3)
        att_top_h = QHBoxLayout()
        att_top_h.setSpacing(6)
        lbl_att_t = QLabel("近 30 天看台率")
        lbl_att_t.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED}; font-weight: bold;")
        self.detail_kpi_att_sub = QLabel("")
        self.detail_kpi_att_sub.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
        att_top_h.addWidget(lbl_att_t)
        att_top_h.addStretch()
        att_top_h.addWidget(self.detail_kpi_att_sub)

        self.detail_kpi_att = QLabel("-")
        self.detail_kpi_att.setStyleSheet(f"font-size: 15px; font-weight: bold; color: {ACCENT_BLUE};")
        self.detail_attendance_bar = QProgressBar()
        self.detail_attendance_bar.setRange(0, 100)
        self.detail_attendance_bar.setValue(0)
        self.detail_attendance_bar.setTextVisible(False)
        self.detail_attendance_bar.setFixedHeight(4)
        self.detail_attendance_bar.setStyleSheet(
            f"QProgressBar {{ background-color: {BG_ELEVATED}; border: none; border-radius: 0px; }}"
            f"QProgressBar::chunk {{ background-color: {ACCENT_BLUE}; border-radius: 0px; }}"
        )
        col_att.addLayout(att_top_h)
        col_att.addWidget(self.detail_kpi_att)
        col_att.addWidget(self.detail_attendance_bar)

        def _v_sep():
            sep = QFrame()
            sep.setFrameShape(QFrame.VLine)
            sep.setStyleSheet("color: #242a3d;")
            return sep

        kpi_h.addLayout(col_twd, 1)
        kpi_h.addWidget(_v_sep())
        kpi_h.addLayout(col_msg, 1)
        kpi_h.addWidget(_v_sep())
        kpi_h.addLayout(col_chk, 1)
        kpi_h.addWidget(_v_sep())
        kpi_h.addLayout(col_att, 2)
        self.viewer_kpi_strip = kpi_strip
        card_v.addWidget(kpi_strip)

        # Layer 3: 單行極簡備註欄（按 Enter 直接存檔 + 小巧低調儲存鍵）
        remark_h = QHBoxLayout()
        remark_h.setSpacing(8)
        self.detail_remark_input = QLineEdit()
        self.detail_remark_input.setPlaceholderText("輸入觀眾備註（按 Enter 自動儲存）...")
        self.detail_remark_input.setFixedHeight(32)
        self.detail_remark_input.returnPressed.connect(self.save_viewer_remark)

        self.btn_save_remark = QPushButton(" 儲存")
        self.btn_save_remark.setIcon(get_duotone_icon("edit", 14, "blue"))
        self.btn_save_remark.setIconSize(QSize(14, 14))
        self.btn_save_remark.setFixedHeight(32)
        self.btn_save_remark.setCursor(Qt.PointingHandCursor)
        self.btn_save_remark.setStyleSheet("font-size: 12px; padding: 2px 12px;")
        self.btn_save_remark.clicked.connect(self.save_viewer_remark)

        remark_h.addWidget(self.detail_remark_input, 1)
        remark_h.addWidget(self.btn_save_remark)
        card_v.addLayout(remark_h)

        right_v.addWidget(self.viewer_header_card)

        self.detail_scroll = QScrollArea()
        self.detail_scroll.setWidgetResizable(True)
        self.detail_scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        self.detail_sessions_container = QWidget()
        self.detail_sessions_container.setObjectName("ytsc_scroll_host")
        self.detail_sessions_container.setStyleSheet("#ytsc_scroll_host { background: transparent; }")
        self.detail_sessions_layout = QVBoxLayout(self.detail_sessions_container)
        self.detail_sessions_layout.setContentsMargins(0, 0, 6, 0)
        self.detail_sessions_layout.setSpacing(10)
        self.detail_sessions_layout.setAlignment(Qt.AlignTop)
        self.detail_scroll.setWidget(self.detail_sessions_container)
        right_v.addWidget(self.detail_scroll, 1)

        splitter.addWidget(left_panel)
        splitter.addWidget(right_panel)
        splitter.setSizes([470, 640])
        outer_layout.addWidget(splitter, 1)

        self.refresh_audience_list()
        return page

    # ==========================================
    # 編輯頁面（現代工作室版：頂部工具列 + 雙欄設計）
    # ==========================================
    def create_editor_page(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        page_layout.setSpacing(0)

        # === 1. 頂部工作室工具列 ===
        header_bar = QFrame()
        header_bar.setObjectName("EditorTopBar")
        header_bar.setFixedHeight(58)
        header_bar.setStyleSheet(
            f"QFrame#EditorTopBar {{ background-color: {BG_CRUST}; border-bottom: 1px solid {BORDER_SUBTLE}; }}"
            "QLabel { border: none; background: transparent; }"
        )
        top_bar = QHBoxLayout(header_bar)
        top_bar.setContentsMargins(16, 10, 16, 10)
        top_bar.setSpacing(10)

        self.btn_back_home = QPushButton(" 返回")
        self.btn_back_home.setIcon(get_duotone_icon("back", 16, "slate"))
        self.btn_back_home.setIconSize(QSize(16, 16))
        self.btn_back_home.setFixedHeight(34)
        self.btn_back_home.setCursor(Qt.PointingHandCursor)
        self.btn_back_home.clicked.connect(self.go_to_home_page)

        self.lbl_editing_slot = QLabel()
        self.lbl_editing_slot.setStyleSheet(
            f"font-size: 13px; font-weight: bold; color: {ACCENT_BLUE}; "
            f"background-color: {BG_ELEVATED}; border: 1px solid {BORDER_SUBTLE}; "
            "border-radius: 0px; padding: 5px 12px;"
        )

        self.btn_open_appearance = QPushButton(" 外觀與座標")
        self.btn_open_appearance.setIcon(get_duotone_icon("palette", 15, "blue"))
        self.btn_open_appearance.setIconSize(QSize(15, 15))
        self.btn_open_appearance.setFixedHeight(34)
        self.btn_open_appearance.setStyleSheet(PRIMARY_BTN_STYLE)
        self.btn_open_appearance.setCursor(Qt.PointingHandCursor)
        self.btn_open_appearance.clicked.connect(lambda: self.open_appearance_window(0))

        self.btn_open_high_tier = QPushButton(" 大額與貼紙")
        self.btn_open_high_tier.setIcon(get_duotone_icon("crown", 15, "amber"))
        self.btn_open_high_tier.setIconSize(QSize(15, 15))
        self.btn_open_high_tier.setFixedHeight(34)
        self.btn_open_high_tier.setStyleSheet(AMBER_BTN_STYLE)
        self.btn_open_high_tier.setCursor(Qt.PointingHandCursor)
        self.btn_open_high_tier.clicked.connect(self.open_high_tier_window)

        self.btn_refresh_all_cards = QPushButton(" 套用至全部卡片")
        self.btn_refresh_all_cards.setIcon(get_duotone_icon("refresh", 15, "green"))
        self.btn_refresh_all_cards.setIconSize(QSize(15, 15))
        self.btn_refresh_all_cards.setFixedHeight(34)
        self.btn_refresh_all_cards.setCursor(Qt.PointingHandCursor)
        self.btn_refresh_all_cards.clicked.connect(lambda: self.reapply_settings_to_all_cards(interactive=True))

        top_bar.addWidget(self.btn_back_home)
        top_bar.addWidget(self.lbl_editing_slot)
        top_bar.addStretch()
        top_bar.addWidget(self.btn_open_appearance)
        top_bar.addWidget(self.btn_open_high_tier)
        top_bar.addWidget(self.btn_refresh_all_cards)
        page_layout.addWidget(header_bar)

        # === 2. 主工作區 ===
        workspace = QWidget()
        ws_layout = QVBoxLayout(workspace)
        ws_layout.setContentsMargins(16, 14, 16, 14)
        ws_layout.setSpacing(12)

        splitter = QSplitter(Qt.Horizontal)
        splitter.setHandleWidth(10)

        self.editor_tabs = QTabWidget()
        self.editor_tabs.setMinimumWidth(410)
        self.editor_tabs.setStyleSheet(SUB_TAB_STYLE)
        self.editor_tabs.setIconSize(QSize(15, 15))

        def _create_tab():
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
            container = QWidget()
            container.setObjectName("ytsc_scroll_host")
            container.setStyleSheet("#ytsc_scroll_host { background: transparent; }")
            layout = QVBoxLayout(container)
            layout.setContentsMargins(4, 10, 6, 10)
            layout.setSpacing(12)
            layout.setAlignment(Qt.AlignTop)
            scroll.setWidget(container)
            return scroll, layout

        def _make_editor_card(icon_name: str, tone: str, title_text: str, title_color: str = TEXT_PRIMARY):
            card = make_card_frame()
            v = QVBoxLayout(card)
            v.setContentsMargins(16, 14, 16, 14)
            v.setSpacing(10)
            hdr = QHBoxLayout()
            hdr.setSpacing(8)
            ico = QLabel()
            ico.setPixmap(get_duotone_pixmap(icon_name, 16, tone))
            lbl = QLabel(title_text)
            lbl.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {title_color};")
            hdr.addWidget(ico)
            hdr.addWidget(lbl)
            hdr.addStretch()
            v.addLayout(hdr)
            return card, v, hdr, lbl

        tab1_scroll, tab1_layout = _create_tab()
        tab2_scroll, tab2_layout = _create_tab()

        # --- Tab 1: 測試與範本（單一事件選單：文案編輯、標題與測試注入整合防呆） ---
        tpl_card, template_v, tpl_hdr, self.lbl_editor_tpl_title = _make_editor_card(
            "edit", "cyan", "事件文案與測試", ACCENT_CYAN
        )
        self.lbl_editor_inject_title = self.lbl_editor_tpl_title
        self.help_btn = InfoHelpButton(self)
        tpl_hdr.addWidget(self.help_btn)

        event_pick_h = QHBoxLayout()
        event_pick_h.setSpacing(8)
        self.tpl_type_combo = QComboBox()
        self.tpl_type_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.tpl_type_combo.setMinimumContentsLength(10)
        self.tpl_type_combo.setFixedHeight(34)
        self.tpl_type_combo.addItems([spec["label_zh"] for spec in EVENT_TEMPLATE_SPECS])
        self.tpl_type_combo.currentIndexChanged.connect(self.on_tpl_type_changed)
        # 保留 inject_type_combo 別名，與新手導覽及一鍵測試 100% 相容
        self.inject_type_combo = self.tpl_type_combo

        self.btn_fake = QPushButton(" 注入測試")
        self.btn_fake.setIcon(get_duotone_icon("play", 14, "blue"))
        self.btn_fake.setIconSize(QSize(14, 14))
        self.btn_fake.setFixedHeight(34)
        self.btn_fake.setStyleSheet(PRIMARY_BTN_STYLE)
        self.btn_fake.setToolTip("立即注入一張目前所選事件類型的測試卡片")
        self.btn_fake.clicked.connect(self.inject_selected_test_event)

        event_pick_h.addWidget(self.tpl_type_combo, 3)
        event_pick_h.addWidget(self.btn_fake, 1)
        template_v.addLayout(event_pick_h)

        self.lbl_tpl_scope_badge = QLabel()
        self.lbl_tpl_scope_badge.setWordWrap(True)
        self.lbl_tpl_scope_badge.setStyleSheet(
            f"font-size: 11px; font-weight: bold; color: {ACCENT_CYAN}; "
            f"background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; padding: 4px 8px;"
        )
        template_v.addWidget(self.lbl_tpl_scope_badge)

        tpl_title_row = QHBoxLayout()
        tpl_title_row.setSpacing(8)
        self.lbl_tpl_title_field = QLabel("卡片標題")
        self.lbl_tpl_title_field.setStyleSheet(f"font-size: 12px; color: {TEXT_SUB}; font-weight: bold;")
        self.tpl_title_input = QLineEdit()
        self.tpl_title_input.setFixedHeight(32)
        self.tpl_title_input.setPlaceholderText("輸入此事件的預設標題...")
        self.tpl_title_input.textChanged.connect(self.on_tpl_title_edited)
        tpl_title_row.addWidget(self.lbl_tpl_title_field)
        tpl_title_row.addWidget(self.tpl_title_input, 1)
        template_v.addLayout(tpl_title_row)

        self.lbl_tpl_body_field = QLabel("內文範本")
        self.lbl_tpl_body_field.setStyleSheet(f"font-size: 12px; color: {TEXT_SUB}; font-weight: bold;")
        template_v.addWidget(self.lbl_tpl_body_field)

        self.tpl_input = QTextEdit()
        self.tpl_input.setFixedHeight(86)
        self.tpl_input.setStyleSheet(
            f"QTextEdit {{ background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; "
            f"border-radius: 0px; padding: 8px; font-size: 13px; color: {TEXT_PRIMARY}; }}"
        )
        self.tpl_input.textChanged.connect(self.on_tpl_text_edited)
        template_v.addWidget(self.tpl_input)

        # 點擊式莫蘭迪變數膠囊（依所選事件動態顯示可用變數，避免插入無效欄位）
        var_row = QHBoxLayout()
        var_row.setSpacing(6)
        self.tpl_var_buttons = {}
        var_defs = [
            ("{name}", "暱稱", "#212b40", "#3a4d73", "#9cb8f0"),
            ("{amount}", "金額", "#302819", "#5c4a2b", "#e8cf94"),
            ("{msg}", "留言", "#192d25", "#2f5747", "#8fd4ae"),
            ("{time}", "時長", "#292138", "#4d3d6b", "#c7b3eb"),
        ]
        for token, zh_lbl, v_bg, v_bd, v_fg in var_defs:
            v_btn = QPushButton(f"+ {zh_lbl}")
            v_btn.setToolTip(f"插入變數 {token}")
            v_btn.setFixedHeight(24)
            v_btn.setCursor(Qt.PointingHandCursor)
            v_btn.setStyleSheet(
                f"QPushButton {{ background-color: {v_bg}; color: {v_fg}; border: 1px solid {v_bd}; "
                f"border-radius: 0px; padding: 1px 8px; font-size: 11px; font-weight: bold; }}"
                f"QPushButton:hover {{ border-color: {v_fg}; }}"
            )
            v_btn.clicked.connect(lambda _c=False, tk=token: self._insert_tpl_var(tk))
            self.tpl_var_buttons[token] = v_btn
            var_row.addWidget(v_btn)
        var_row.addStretch()
        template_v.addLayout(var_row)

        self.lbl_sub_hint = QLabel()
        self.lbl_sub_hint.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px;")
        self.lbl_sub_hint.setWordWrap(True)
        template_v.addWidget(self.lbl_sub_hint)
        tab1_layout.addWidget(tpl_card)

        tip_card, tip_v, _tip_hdr, _tip_lbl = _make_editor_card("layers", "slate", "排版操作提示", TEXT_SUB)
        lbl_tip = QLabel(
            "• 先從上方「事件文案與測試」選取事件（如「頻道揪團降落」），即可獨立修改標題與內文，右側畫布會即時預覽。\n"
            "• 修改範本會自動儲存並套用於新進事件；點擊上方「套用至全部卡片」可同步更新既有卡片（會保護手動改過的單卡）。\n"
            "• 直接在右側畫布拖曳頭像、標題、內文或貼紙即可微調座標。"
        )
        lbl_tip.setWordWrap(True)
        lbl_tip.setStyleSheet(f"font-size: 12px; color: {TEXT_SUB}; line-height: 1.5;")
        tip_v.addWidget(lbl_tip)
        tab1_layout.addWidget(tip_card)
        tab1_layout.addStretch()

        # --- Tab 2: 動畫與音效 (GIF 透明彈窗) ---
        alert_card, alert_layout, al_hdr, _al_lbl = _make_editor_card(
            "alert", "amber", "贊助動畫清單", ACCENT_YELLOW
        )
        self.lbl_alert_count = QLabel("0 組")
        self.lbl_alert_count.setStyleSheet(
            f"font-size: 11px; color: {TEXT_MUTED}; background-color: {BG_CRUST}; "
            f"border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; padding: 2px 8px;"
        )
        al_hdr.addWidget(self.lbl_alert_count)

        self.btn_add_alert = QPushButton(" 新增 GIF")
        self.btn_add_alert.setIcon(get_duotone_icon("plus", 13, "green"))
        self.btn_add_alert.setIconSize(QSize(13, 13))
        self.btn_add_alert.setFixedHeight(28)
        self.btn_add_alert.setCursor(Qt.PointingHandCursor)
        self.btn_add_alert.setStyleSheet("font-size: 12px; padding: 2px 10px;")
        self.btn_add_alert.clicked.connect(self.add_alert_dialog)
        al_hdr.addWidget(self.btn_add_alert)

        self.alert_list_widget = QListWidget()
        self.alert_list_widget.setFixedHeight(112)
        self.alert_list_widget.setItemDelegate(NoFocusItemDelegate(self.alert_list_widget))
        self.alert_list_widget.setFocusPolicy(Qt.NoFocus)
        self.alert_list_widget.setStyleSheet(
            f"QListWidget {{ background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; "
            f"border-radius: 0px; padding: 4px; color: {TEXT_PRIMARY}; font-size: 12px; }}"
            f"QListWidget::item {{ padding: 6px 8px; border-radius: 0px; }}"
            f"QListWidget::item:selected {{ background-color: rgba(122, 162, 247, 36); color: {TEXT_PRIMARY}; }}"
            f"QListWidget::item:hover {{ background-color: rgba(255, 255, 255, 10); }}"
        )
        self.alert_list_widget.currentRowChanged.connect(self.on_select_alert)
        alert_layout.addWidget(self.alert_list_widget)

        alert_action_row = QHBoxLayout()
        alert_action_row.setSpacing(6)

        self.btn_obs_setup = QPushButton(" 開啟動畫視窗")
        self.btn_obs_setup.setIcon(get_duotone_icon("alert", 14, "amber"))
        self.btn_obs_setup.setIconSize(QSize(14, 14))
        self.btn_obs_setup.setFixedHeight(34)
        self.btn_obs_setup.setCursor(Qt.PointingHandCursor)
        self.btn_obs_setup.setStyleSheet(AMBER_BTN_STYLE)
        self.btn_obs_setup.clicked.connect(self.toggle_obs_alert_window)

        self.btn_preview_alert = QPushButton(" 試播")
        self.btn_preview_alert.setIcon(get_duotone_icon("play", 14, "green"))
        self.btn_preview_alert.setIconSize(QSize(14, 14))
        self.btn_preview_alert.setFixedHeight(34)
        self.btn_preview_alert.setCursor(Qt.PointingHandCursor)
        self.btn_preview_alert.setStyleSheet(SUCCESS_BTN_STYLE)
        self.btn_preview_alert.clicked.connect(self.preview_selected_alert)

        self.btn_del_alert = QPushButton(" 刪除")
        self.btn_del_alert.setIcon(get_duotone_icon("trash", 14, "rose"))
        self.btn_del_alert.setIconSize(QSize(14, 14))
        self.btn_del_alert.setFixedHeight(34)
        self.btn_del_alert.setCursor(Qt.PointingHandCursor)
        self.btn_del_alert.setStyleSheet(DANGER_BTN_STYLE)
        self.btn_del_alert.clicked.connect(self.delete_selected_alert)

        alert_action_row.addWidget(self.btn_obs_setup, 5)
        alert_action_row.addWidget(self.btn_preview_alert, 3)
        alert_action_row.addWidget(self.btn_del_alert, 2)
        alert_layout.addLayout(alert_action_row)
        tab2_layout.addWidget(alert_card)

        # Card 2: 單項觸發與音效配對
        item_cfg_card, item_cfg_layout, _ic_hdr, _ic_lbl = _make_editor_card(
            "sparkle", "cyan", "選取項目音效與條件", ACCENT_CYAN
        )
        lbl_audio_cap = QLabel("搭配音效檔案")
        lbl_audio_cap.setStyleSheet(f"font-size: 11px; font-weight: bold; color: {TEXT_MUTED};")
        item_cfg_layout.addWidget(lbl_audio_cap)

        alert_audio_h = QHBoxLayout()
        alert_audio_h.setSpacing(6)
        self.alert_audio_input = QLineEdit()
        self.alert_audio_input.setPlaceholderText("尚未指定音效 (.mp3 / .wav / .ogg)")
        self.alert_audio_input.setReadOnly(True)
        self.alert_audio_input.setFixedHeight(32)
        self.btn_choose_alert_audio = QPushButton("選擇音效")
        self.btn_choose_alert_audio.setFixedHeight(32)
        self.btn_choose_alert_audio.setCursor(Qt.PointingHandCursor)
        self.btn_choose_alert_audio.clicked.connect(self.choose_alert_audio)
        self.btn_clear_alert_audio = QPushButton("清除")
        self.btn_clear_alert_audio.setFixedHeight(32)
        self.btn_clear_alert_audio.setCursor(Qt.PointingHandCursor)
        self.btn_clear_alert_audio.clicked.connect(self._clear_alert_audio)
        alert_audio_h.addWidget(self.alert_audio_input, 1)
        alert_audio_h.addWidget(self.btn_choose_alert_audio)
        alert_audio_h.addWidget(self.btn_clear_alert_audio)
        item_cfg_layout.addLayout(alert_audio_h)

        self.alert_only_high_check = QCheckBox("僅於大額贊助時觸發此動畫")
        self.alert_only_high_check.setStyleSheet(f"font-size: 12px; color: {TEXT_PRIMARY}; margin-top: 2px;")
        self.alert_only_high_check.stateChanged.connect(self.on_current_alert_changed)
        item_cfg_layout.addWidget(self.alert_only_high_check)
        tab2_layout.addWidget(item_cfg_card)

        # Card 3: 播放節奏、音量與字幕外觀
        style_card, style_layout, _st_hdr, _st_lbl = _make_editor_card(
            "palette", "blue", "播放節奏與字幕外觀", ACCENT_BLUE
        )

        lbl_timing_cap = QLabel("播放節奏與音量")
        lbl_timing_cap.setStyleSheet(f"font-size: 11px; font-weight: bold; color: {TEXT_MUTED};")
        style_layout.addWidget(lbl_timing_cap)

        self.alert_duration_ctrl = LabeledSliderWidget("停留秒數", 1, 30, 4)
        self.alert_fade_in_ctrl = LabeledSliderWidget("淡入時間 (ms)", 0, 5000, 500)
        self.alert_fade_out_ctrl = LabeledSliderWidget("淡出時間 (ms)", 0, 5000, 500)
        self.alert_volume_ctrl = LabeledSliderWidget("音效音量 (%)", 0, 100, 100)
        self.alert_font_size_ctrl = LabeledSliderWidget("字幕大小", 10, 120, 36)
        for ctrl in (
            self.alert_duration_ctrl,
            self.alert_fade_in_ctrl,
            self.alert_fade_out_ctrl,
            self.alert_volume_ctrl,
            self.alert_font_size_ctrl,
        ):
            ctrl.valueChanged.connect(self.update_settings)

        for ctrl in (
            self.alert_duration_ctrl,
            self.alert_fade_in_ctrl,
            self.alert_fade_out_ctrl,
            self.alert_volume_ctrl,
        ):
            style_layout.addWidget(ctrl)

        style_div = QFrame()
        style_div.setFixedHeight(1)
        style_div.setStyleSheet(f"background-color: {BORDER_SUBTLE}; border: none; margin: 4px 0;")
        style_layout.addWidget(style_div)

        lbl_typo_cap = QLabel("字幕樣式與陰影")
        lbl_typo_cap.setStyleSheet(f"font-size: 11px; font-weight: bold; color: {TEXT_MUTED};")
        style_layout.addWidget(lbl_typo_cap)
        style_layout.addWidget(self.alert_font_size_ctrl)

        swatch_row = QHBoxLayout()
        swatch_row.setSpacing(6)
        self.btn_alert_name_color = QPushButton(" 暱稱色")
        self.btn_alert_name_color.setFixedHeight(32)
        self.btn_alert_name_color.setCursor(Qt.PointingHandCursor)
        self.btn_alert_name_color.clicked.connect(self.pick_alert_name_color)

        self.btn_alert_font_color = QPushButton(" 內文色")
        self.btn_alert_font_color.setFixedHeight(32)
        self.btn_alert_font_color.setCursor(Qt.PointingHandCursor)
        self.btn_alert_font_color.clicked.connect(self.pick_alert_font_color)

        self.btn_alert_shadow_color = QPushButton(" 陰影色")
        self.btn_alert_shadow_color.setFixedHeight(32)
        self.btn_alert_shadow_color.setCursor(Qt.PointingHandCursor)
        self.btn_alert_shadow_color.clicked.connect(self.pick_alert_shadow_color)

        self._apply_color_swatch_btn(self.btn_alert_name_color, "#ffeb3b")
        self._apply_color_swatch_btn(self.btn_alert_font_color, "#ffffff")
        self._apply_color_swatch_btn(self.btn_alert_shadow_color, "#000000")

        swatch_row.addWidget(self.btn_alert_name_color, 1)
        swatch_row.addWidget(self.btn_alert_font_color, 1)
        swatch_row.addWidget(self.btn_alert_shadow_color, 1)
        style_layout.addLayout(swatch_row)

        alert_shadow_h = QHBoxLayout()
        alert_shadow_h.setSpacing(8)
        self.alert_shadow_check = QCheckBox("啟用文字陰影")
        self.alert_shadow_check.setStyleSheet(f"font-size: 12px; color: {TEXT_PRIMARY};")
        self.alert_shadow_check.setChecked(True)
        self.alert_shadow_check.stateChanged.connect(self.update_settings)

        self.alert_shadow_x_spin = QSpinBox()
        self.alert_shadow_x_spin.setRange(-20, 20)
        self.alert_shadow_x_spin.setValue(2)
        self.alert_shadow_x_spin.setPrefix("X ")
        self.alert_shadow_x_spin.setFixedWidth(74)
        self.alert_shadow_x_spin.setFixedHeight(30)
        self.alert_shadow_x_spin.valueChanged.connect(self.update_settings)

        self.alert_shadow_y_spin = QSpinBox()
        self.alert_shadow_y_spin.setRange(-20, 20)
        self.alert_shadow_y_spin.setValue(2)
        self.alert_shadow_y_spin.setPrefix("Y ")
        self.alert_shadow_y_spin.setFixedWidth(74)
        self.alert_shadow_y_spin.setFixedHeight(30)
        self.alert_shadow_y_spin.valueChanged.connect(self.update_settings)

        alert_shadow_h.addWidget(self.alert_shadow_check)
        alert_shadow_h.addStretch()
        alert_shadow_h.addWidget(self.alert_shadow_x_spin)
        alert_shadow_h.addWidget(self.alert_shadow_y_spin)
        style_layout.addLayout(alert_shadow_h)

        tab2_layout.addWidget(style_card)
        tab2_layout.addStretch()

        self.editor_tabs.addTab(tab1_scroll, get_duotone_icon("sparkle", 15, "blue"), " 測試與範本")
        self.editor_tabs.addTab(tab2_scroll, get_duotone_icon("alert", 15, "amber"), " 動畫與音效")

        # === 右欄：即時預覽舞台 + 卡片清單與微調 ===
        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(12)

        # 右上：即時互動預覽舞台
        prev_card, prev_v, prev_hdr, self.lbl_editor_prev_title = _make_editor_card(
            "layers", "blue", "即時預覽畫布", ACCENT_BLUE
        )
        self.lbl_drag_hint = QLabel("拖曳調整座標 · 雙擊重設")
        self.lbl_drag_hint.setStyleSheet(
            f"font-size: 11px; color: {TEXT_MUTED}; background-color: {BG_CRUST}; "
            f"border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; padding: 2px 8px;"
        )
        prev_hdr.addWidget(self.lbl_drag_hint)

        stage_well = QFrame()
        stage_well.setStyleSheet(
            f"QFrame {{ background-color: {BG_CRUST}; border: 1px dashed {BORDER_SUBTLE}; border-radius: 0px; }}"
        )
        stage_v = QVBoxLayout(stage_well)
        stage_v.setContentsMargins(8, 8, 8, 8)
        prev_scroll = QScrollArea()
        prev_scroll.setWidgetResizable(True)
        prev_scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        prev_container = QWidget()
        prev_container.setObjectName("ytsc_scroll_host")
        prev_container.setStyleSheet("#ytsc_scroll_host { background: transparent; }")
        prev_container_layout = QHBoxLayout(prev_container)
        prev_container_layout.setContentsMargins(8, 8, 8, 8)
        self.preview_canvas = CardPreviewCanvasWidget(self, is_high_tier_preview=False)
        prev_container_layout.addWidget(self.preview_canvas, 0, Qt.AlignCenter)
        prev_scroll.setWidget(prev_container)
        stage_v.addWidget(prev_scroll)
        prev_v.addWidget(stage_well, 1)
        right_layout.addWidget(prev_card, 5)

        # 右下：卡片清單與單卡微調
        queue_card, edit_layout, queue_hdr, self.lbl_editor_card_list_title = _make_editor_card(
            "waterfall", "cyan", "目前畫面卡片清單", TEXT_PRIMARY
        )

        self.btn_add_card = QPushButton(" 新增")
        self.btn_add_card.setIcon(get_duotone_icon("plus", 14, "green"))
        self.btn_add_card.setIconSize(QSize(14, 14))
        self.btn_add_card.setFixedHeight(28)
        self.btn_add_card.setStyleSheet("font-size: 12px; padding: 2px 10px;")
        self.btn_add_card.clicked.connect(self.add_blank_card)

        self.btn_del_card = QPushButton(" 刪除")
        self.btn_del_card.setIcon(get_duotone_icon("trash", 14, "rose"))
        self.btn_del_card.setIconSize(QSize(14, 14))
        self.btn_del_card.setFixedHeight(28)
        self.btn_del_card.setStyleSheet(DANGER_BTN_STYLE)
        self.btn_del_card.clicked.connect(self.delete_selected_card)

        self.btn_clear_all = QPushButton(" 清空")
        self.btn_clear_all.setIcon(get_duotone_icon("stop", 14, "slate"))
        self.btn_clear_all.setIconSize(QSize(14, 14))
        self.btn_clear_all.setFixedHeight(28)
        self.btn_clear_all.setStyleSheet("font-size: 12px; padding: 2px 10px;")
        self.btn_clear_all.clicked.connect(self.clear_all_cards)

        queue_hdr.addWidget(self.btn_add_card)
        queue_hdr.addWidget(self.btn_del_card)
        queue_hdr.addWidget(self.btn_clear_all)

        split_card = QHBoxLayout()
        split_card.setSpacing(14)

        self.card_list_widget = QListWidget()
        self.card_list_widget.setStyleSheet("font-size: 13px;")
        self.card_list_widget.setItemDelegate(NoFocusItemDelegate(self.card_list_widget))
        self.card_list_widget.setFocusPolicy(Qt.NoFocus)
        self.card_list_widget.currentRowChanged.connect(self.on_select_card)
        split_card.addWidget(self.card_list_widget, 5)

        fields_v = QVBoxLayout()
        fields_v.setSpacing(8)

        meta_row = QHBoxLayout()
        meta_row.setSpacing(8)
        t_col = QVBoxLayout()
        t_col.setSpacing(3)
        lt_lbl = QLabel("標題 / Title")
        lt_lbl.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED}; font-weight: bold;")
        self.edit_card_title = QLineEdit()
        self.edit_card_title.setFixedHeight(32)
        self.edit_card_title.textChanged.connect(self.save_current_edit)
        t_col.addWidget(lt_lbl)
        t_col.addWidget(self.edit_card_title)

        n_col = QVBoxLayout()
        n_col.setSpacing(3)
        ln_lbl = QLabel("暱稱 / Name")
        ln_lbl.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED}; font-weight: bold;")
        self.edit_name = QLineEdit()
        self.edit_name.setFixedHeight(32)
        self.edit_name.textChanged.connect(self.save_current_edit)
        n_col.addWidget(ln_lbl)
        n_col.addWidget(self.edit_name)

        meta_row.addLayout(t_col, 1)
        meta_row.addLayout(n_col, 1)
        fields_v.addLayout(meta_row)

        lm_lbl = QLabel("內文 / Message")
        lm_lbl.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED}; font-weight: bold;")
        fields_v.addWidget(lm_lbl)
        self.edit_text = QTextEdit()
        self.edit_text.setFixedHeight(78)
        self.edit_text.setStyleSheet(
            f"QTextEdit {{ background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; "
            f"border-radius: 0px; padding: 6px; font-size: 13px; color: {TEXT_PRIMARY}; }}"
        )
        self.edit_text.textChanged.connect(self.save_current_edit)
        fields_v.addWidget(self.edit_text)

        self.btn_change_avatar = QPushButton(" 更換此卡片頭像")
        self.btn_change_avatar.setIcon(get_duotone_icon("upload", 14, "blue"))
        self.btn_change_avatar.setIconSize(QSize(14, 14))
        self.btn_change_avatar.setFixedHeight(32)
        self.btn_change_avatar.clicked.connect(self.choose_custom_avatar)
        fields_v.addWidget(self.btn_change_avatar)

        split_card.addLayout(fields_v, 7)
        edit_layout.addLayout(split_card, 1)
        right_layout.addWidget(queue_card, 4)

        splitter.addWidget(self.editor_tabs)
        splitter.addWidget(right_panel)
        splitter.setSizes([420, 760])
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 6)
        ws_layout.addWidget(splitter, 1)
        page_layout.addWidget(workspace, 1)
        return page

    # ==========================================
    # 頻道儀表板 & 觀眾管理
    # ==========================================
    def refresh_channel_dashboard(self) -> None:
        raw_yt = self.yt_input.text().strip()
        if not raw_yt:
            self.show_toast("⚠️ 請先在左側輸入 YouTube 頻道連結")
            return
        self.ch_name_lbl.setText("讀取頻道資訊中...")

        def _task():
            info = fetch_youtube_channel_info(raw_yt)
            self.channel_info_loaded.emit(info)

        threading.Thread(target=_task, daemon=True).start()

    def _apply_channel_info(self, info: dict) -> None:
        self.ch_name_lbl.setText(info.get("name", "未知頻道"))
        self.ch_sub_hint_lbl.setText("YouTube 頻道即時概況")
        self.ch_subs_val.set_animated_text(info.get("subs", "-"))
        self.ch_videos_val.set_animated_text(info.get("videos", "-"))
        self.ch_views_val.set_animated_text(info.get("views", "-"))
        if info.get("avatar"):
            self.ch_avatar_lbl.load_image(info["avatar"])
        if info.get("banner"):
            self.ch_banner_lbl.setText("")
            self.ch_banner_lbl.load_image(info["banner"])

    def on_chat_message_received(self, data: dict) -> None:
        """接收 YT / Twitch 每一則聊天與斗內：寫入 SQLite、偵測初見與久違回歸、推播聊天室與互動抽獎/投票、觸發關鍵字計數"""
        platform = data.get("platform", "")
        viewer_id = data.get("viewer_id", "")
        vkey = f"{platform}_{viewer_id}"
        msg_ts = data.get("timestamp", "")

        # 在寫入新留言更新 last_seen 前，先判斷是否為「久違回歸老粉」
        if vkey not in self.returning_viewers_session and viewer_id:
            gap = self.audience_db.peek_viewer_gap_days(vkey, msg_ts)
            if gap is not None and gap >= 7:
                self.returning_viewers_session[vkey] = gap

        is_new = self.audience_db.record_message(
            platform=platform,
            viewer_id=viewer_id,
            name=data.get("name", ""),
            avatar_url=data.get("avatar", ""),
            session_id=self.current_session_id,
            session_title=self.current_session_title,
            session_thumb=self.current_session_thumb,
            timestamp=msg_ts,
            message=data.get("message", ""),
            is_donation=data.get("is_donation", False),
            event_type=data.get("event_type", "chat"),
            amount_str=data.get("amount_str", ""),
            est_twd=data.get("est_twd", 0),
            is_member=bool(data.get("is_member", False)),
            member_tier=data.get("member_tier", ""),
            member_months=int(data.get("member_months", 0) or 0),
        )
        if is_new:
            self.first_time_viewers_session.add(vkey)

        # 即時聊天室雙模式推播（OBS 畫面美美版 + 實況主監看導播版）
        chat_cfg = get_chat_cfg(self)
        mark_whole = bool(chat_cfg.get("first_mark_whole_session", True))
        is_first_flag = bool(is_new or (mark_whole and vkey in self.first_time_viewers_session))
        chat_payload = dict(data)
        chat_payload["is_first_time"] = is_first_flag
        chat_payload["days_away"] = 0 if is_first_flag else int(self.returning_viewers_session.get(vkey, 0))
        if self.live_chat_window and self.live_chat_window.isVisible():
            self.live_chat_window.add_message(chat_payload)
        if self.monitor_chat_window and self.monitor_chat_window.isVisible():
            self.monitor_chat_window.add_message(chat_payload)

        # 餵入聊天室抽獎 / 即時投票引擎
        if hasattr(self, "interactive_engine"):
            self.interactive_engine.process_chat_message(data)

        # 餵入直播自動簽到系統（本場首次發言自動簽到、累積／連簽與里程碑稱號）
        if hasattr(self, "checkin_engine"):
            self.checkin_engine.process_chat_message(data)

        # 餵入 v1.0 互動引擎：情緒心電圖、觀眾共創生態瓶
        _chat_txt = str(data.get("message", "") or "")
        _chat_disp = format_display_name(str(data.get("name", "") or "觀眾"))
        _chat_mem = bool(data.get("is_member", False))
        if getattr(self, "vibe_engine", None) is not None:
            self.vibe_engine.record_chat(_chat_txt, is_donation=False, est_twd=0)
        if getattr(self, "terrarium_engine", None) is not None:
            self.terrarium_engine.handle_chat_message(vkey, _chat_disp, _chat_txt, is_member=_chat_mem)

        # 餵入 v1.1 四大創意互動引擎：歌回應援手燈海、觀眾時光膠囊、深夜明信片信箱、今日命運籤詩亭
        _chat_plat = str(data.get("platform", "YouTube") or "YouTube")
        _chat_avatar = str(data.get("avatar") or data.get("avatar_url") or "")
        _has_emote = bool("[[EMOJI:" in _chat_txt or data.get("emotes"))
        if getattr(self, "lightstick_engine", None) is not None:
            self.lightstick_engine.handle_chat_message(vkey, _chat_disp, _chat_txt, is_member=_chat_mem, has_emote=_has_emote)
        if getattr(self, "time_capsule_engine", None) is not None:
            self.time_capsule_engine.handle_chat_message(vkey, _chat_disp, _chat_txt, platform=_chat_plat, avatar_url=_chat_avatar)
        if getattr(self, "postcard_engine", None) is not None:
            self.postcard_engine.handle_chat_message(vkey, _chat_disp, _chat_txt)
        if getattr(self, "fortune_engine", None) is not None:
            self.fortune_engine.handle_chat_message(vkey, _chat_disp, _chat_txt, is_member=_chat_mem, avatar_url=_chat_avatar)

        # 修復 v0.6 嚴重 Bug：無論停留在哪個分頁，每一則訊息都正確觸發關鍵字計數！
        self.check_keyword_counter(data)

        # 餵入歌回控制台聊天室點歌審核池 (!點歌 歌名)
        if getattr(self, "page_karaoke", None) is not None:
            self.page_karaoke.process_chat_message(data)

        if self.content_stack.currentIndex() == 5 and not self.audience_refresh_timer.isActive():
            self.audience_refresh_timer.start(1000)

    def on_viewer_avatar_ready(self, platform: str, viewer_id: str, avatar_url: str) -> None:
        self.audience_db.update_viewer_avatar(platform, viewer_id, avatar_url)
        if self.selected_viewer_key == f"{platform}_{viewer_id}":
            self.detail_avatar_lbl.load_image(avatar_url)

    def _flush_audience_ui(self) -> None:
        self.refresh_audience_list()
        if self.selected_viewer_key:
            self.render_viewer_detail(self.selected_viewer_key)

    def _refresh_audience_tag_filter_items(self) -> None:
        if not hasattr(self, "audience_tag_filter"):
            return
        cur_tag = self.audience_tag_filter.currentData() or ""
        db_tags = self.audience_db.get_all_distinct_tags()
        all_tags = list(dict.fromkeys(list(db_tags)))
        self.audience_tag_filter.blockSignals(True)
        self.audience_tag_filter.clear()
        self.audience_tag_filter.addItem("全部標籤", "")
        for t in all_tags:
            self.audience_tag_filter.addItem(t, t)
        idx = self.audience_tag_filter.findData(cur_tag)
        self.audience_tag_filter.setCurrentIndex(idx if idx >= 0 else 0)
        self.audience_tag_filter.blockSignals(False)

    def refresh_audience_list(self) -> None:
        if not hasattr(self, "audience_table"):
            return
        self._refresh_audience_tag_filter_items()
        kw = self.audience_search_input.text().strip()
        plat = self.audience_platform_filter.currentText()
        tag_filter = self.audience_tag_filter.currentData() if hasattr(self, "audience_tag_filter") else ""
        sort_by = self.audience_sort_combo.currentData() if hasattr(self, "audience_sort_combo") else "last_seen"
        members_only = (
            self.audience_members_only_chk.isChecked() if hasattr(self, "audience_members_only_chk") else False
        )
        viewers = self.audience_db.get_all_viewers(
            platform_filter=plat,
            keyword=kw,
            days=30,
            sort_by=sort_by or "last_seen",
            members_only=members_only,
            tag_filter=tag_filter or "",
        )

        self.audience_table.blockSignals(True)
        self.audience_table.setRowCount(len(viewers))
        restore_row = -1

        for i, v in enumerate(viewers):
            vkey = v["viewer_key"]
            if vkey == self.selected_viewer_key:
                restore_row = i

            it_plat = QTableWidgetItem()
            it_plat.setIcon(get_platform_icon(v["platform"], 16))
            it_plat.setToolTip(v["platform"])
            it_plat.setTextAlignment(Qt.AlignCenter)

            remark = (v.get("remark") or "").strip()
            clean_name = format_display_name(v["latest_name"])
            is_mem = bool(v.get("is_member", 0))
            mem_tier = (v.get("member_tier") or "").strip()
            mem_months = int(v.get("member_months") or 0)
            tags_list = list(v.get("tags_list") or [])
            styled_tags = [
                (t, *get_tag_style_colors(t, self.viewer_tag_colors))
                for t in tags_list
            ]
            it_name = QTableWidgetItem(clean_name)
            it_name.setData(Qt.UserRole, vkey)
            it_name.setData(ViewerNameDelegate.REMARK_ROLE, remark)
            it_name.setData(ViewerNameDelegate.MEMBER_ROLE, is_mem)
            it_name.setData(ViewerNameDelegate.MEMBER_TIER_ROLE, mem_tier)
            it_name.setData(ViewerNameDelegate.TAGS_ROLE, styled_tags)
            tip_parts = [clean_name]
            if is_mem:
                t_lbl = f"{mem_tier or '會員'}" + (f" ({mem_months} 個月)" if mem_months > 0 else "")
                tip_parts.append(t_lbl)
            if tags_list:
                tip_parts.append(f"標籤：{', '.join(tags_list)}")
            if remark:
                tip_parts.append(f"備註：{remark}")
            it_name.setToolTip(" ｜ ".join(tip_parts))

            pct = int(v.get("attendance_pct", 0))
            rec_att = int(v.get("recent_attended", 0))
            rec_tot = int(v.get("recent_total_sessions", 0))
            att_text = f"{pct}%" if rec_tot > 0 else "-"
            it_att = QTableWidgetItem(att_text)
            it_att.setTextAlignment(Qt.AlignCenter)
            if rec_tot == 0 or pct == 0:
                att_raw_hex = "#7d8ba8"
            elif pct >= 70:
                att_raw_hex = "#8fd4ae"
            elif pct >= 30:
                att_raw_hex = "#9cb8f0"
            else:
                att_raw_hex = "#e8cf94"
            it_att.setData(Qt.UserRole + 99, att_raw_hex)
            it_att.setForeground(QColor(theme_hex(att_raw_hex)))
            it_att.setToolTip(f"近 30 天出席 {rec_att} / {rec_tot} 場（歷史總出席 {v.get('total_attended', 0)} 場）")

            self.audience_table.setItem(i, 0, it_plat)
            self.audience_table.setItem(i, 1, it_name)
            self.audience_table.setItem(i, 2, it_att)

        if restore_row >= 0:
            self.audience_table.selectRow(restore_row)
        self.audience_table.blockSignals(False)
        recent_sessions_cnt = viewers[0]["recent_total_sessions"] if viewers else len(self.audience_db.get_recent_sessions(30))
        mem_cnt = sum(1 for v in viewers if v.get("is_member", 0))
        self.lbl_audience_count.setText(f"{len(viewers)} 位觀眾 · {mem_cnt} 會員 · 近30天 {recent_sessions_cnt} 場")

    def on_audience_row_selected(self) -> None:
        row = self.audience_table.currentRow()
        if row < 0:
            return
        item = self.audience_table.item(row, 1)
        if not item:
            return
        self.selected_viewer_key = item.data(Qt.UserRole)
        self.render_viewer_detail(self.selected_viewer_key)

    def render_viewer_detail(self, viewer_key: str) -> None:
        while self.detail_sessions_layout.count():
            it = self.detail_sessions_layout.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        detail = self.audience_db.get_viewer_detail(viewer_key)
        if not detail:
            return

        v = detail["viewer"]
        sessions = detail["sessions"]

        self.detail_avatar_lbl.clear()
        if v.get("avatar_url"):
            self.detail_avatar_lbl.load_image(v["avatar_url"])

        is_tw = v["platform"] == "Twitch"
        plat_pill = (
            "<span style='background-color:#262038; color:#c7b3eb; border:1px solid #433763; "
            "border-radius: 0px; padding:1px 6px; font-size:11px; font-weight:bold;'>Twitch</span>"
            if is_tw
            else "<span style='background-color:#2a1e25; color:#e3a3b1; border:1px solid #4a303d; "
            "border-radius: 0px; padding:1px 6px; font-size:11px; font-weight:bold;'>YouTube</span>"
        )
        remark = (v.get("remark") or "").strip()
        clean_name = format_display_name(v["latest_name"])
        is_mem = bool(v.get("is_member", 0))
        mem_tier = (v.get("member_tier") or "").strip()
        mem_months = int(v.get("member_months") or 0)

        mem_badge_html = ""
        if is_mem:
            tier_txt = mem_tier if (mem_tier and mem_tier not in ("會員", "Member")) else "頻道會員"
            mo_txt = f" · {mem_months}m" if mem_months > 0 else ""
            mem_badge_html = (
                f" <span style='background-color:#172b23; color:#8fd4ae; border:1px solid #2c5443; "
                f"border-radius: 0px; padding:1px 7px; font-size:11px; font-weight:bold;'>"
                f"{html.escape(tier_txt)}{mo_txt}</span>"
            )
        tags_html = ""
        for tag in list(v.get("tags_list") or []):
            t_bg, t_bd, t_fg = get_tag_style_colors(tag, self.viewer_tag_colors)
            t_bg, t_bd, t_fg = remap_tag_colors_for_theme(t_bg, t_bd, t_fg)
            tags_html += (
                f" <span style='background-color:{t_bg}; color:{t_fg}; border:1px solid {t_bd}; "
                f"border-radius: 0px; padding:1px 7px; font-size:11px; font-weight:bold;'>"
                f"{html.escape(tag)}</span>"
            )
        if hasattr(self, "checkin_engine") and not getattr(self.checkin_engine, "_auto_history_synced", False):
            self.checkin_engine._ensure_session_sync()
        chk_cfg = get_checkin_cfg(self)
        chk_stats = self.audience_db.get_viewer_checkin_stats(viewer_key, milestones=chk_cfg.get("milestones"))
        chk_badge = str(chk_stats.get("title_badge") or "").strip()
        chk_lv = int(chk_stats.get("milestone_level", 0) or 0)
        chk_lv_prefix = f"Lv.{chk_lv} " if chk_lv > 0 else ""
        chk_badge_html = (
            f" <span style='background-color:#2b2721; color:#e8cf94; border:1px solid #5c5040; "
            f"border-radius: 0px; padding:1px 7px; font-size:11px; font-weight:bold;'>"
            f"✦ {chk_lv_prefix}{html.escape(chk_badge)}</span>"
            if chk_badge
            else ""
        )
        rem_html = (
            f" <span style='color:#8a98b5; font-size:13px; font-weight:normal;'>{html.escape(remark)}</span>"
            if remark
            else ""
        )
        raw_name_html = f"{html.escape(clean_name)} {plat_pill}{mem_badge_html}{chk_badge_html}{tags_html}{rem_html}"
        self.detail_name_lbl.setProperty("_ytsc_dark_html", raw_name_html)
        self.detail_name_lbl.setText(remap_html_for_theme(raw_name_html))
        if hasattr(self, "act_toggle_member"):
            self.act_toggle_member.setText("取消會員標籤" if is_mem else "標記為頻道會員")

        fs_short = (v.get("first_seen") or "-")[:10]
        ls_short = (v.get("last_seen") or "-")[:16]
        self.detail_meta_lbl.setText(f"初見 {fs_short}   ·   最後出現 {ls_short}")

        twd_val = int(v.get("total_twd") or 0)
        self.detail_kpi_twd.setStyleSheet(
            f"font-size: 15px; font-weight: bold; color: {ACCENT_YELLOW if twd_val > 0 else TEXT_PRIMARY};"
        )
        animate_metric_text(self.detail_kpi_twd, f"NT$ {twd_val:,}", duration_ms=420, from_zero=True)
        animate_metric_text(self.detail_kpi_msgs, f"{int(v.get('msg_count') or 0):,} 則", duration_ms=420, from_zero=True)

        chk_tot = int(chk_stats.get("total_checkins", 0) or 0)
        chk_cur = int(chk_stats.get("current_streak", 0) or 0)
        chk_max = int(chk_stats.get("max_streak", 0) or 0)
        chk_nxt = int(chk_stats.get("next_threshold", 0) or 0)
        self.detail_kpi_checkin.setText(f"{chk_tot} 場" if chk_tot > 0 else "0 場")
        if chk_tot > 0:
            nxt_hint = f" · 下階 {chk_tot}/{chk_nxt}" if chk_nxt > 0 else " · ★滿階"
            self.detail_kpi_checkin_sub.setText(f"連 {chk_cur} · 最高 {chk_max}{nxt_hint}")
        else:
            self.detail_kpi_checkin_sub.setText("尚無簽到紀錄")

        att = detail.get("attendance", {})
        rec_att = att.get("recent_attended", 0)
        rec_tot = att.get("recent_total", 0)
        rec_pct = att.get("recent_pct", 0)
        tot_att = att.get("total_attended", 0)
        all_tot = att.get("all_total_sessions", 0)

        bar_col = "#8fd4ae" if rec_pct >= 70 else ("#9cb8f0" if rec_pct >= 30 else ("#e8cf94" if rec_pct > 0 else "#7d8ba8"))
        self.detail_kpi_att.setStyleSheet(f"font-size: 15px; font-weight: bold; color: {bar_col};")
        animate_metric_text(self.detail_kpi_att, f"{rec_pct}%", duration_ms=440, from_zero=True)
        self.detail_kpi_att_sub.setText(f"近30天 {rec_att}/{rec_tot} · 歷史 {tot_att}/{all_tot} 場")
        self.detail_attendance_bar.setStyleSheet(
            f"QProgressBar {{ background-color: {BG_ELEVATED}; border: none; border-radius: 0px; }}"
            f"QProgressBar::chunk {{ background-color: {bar_col}; border-radius: 0px; }}"
        )
        animate_progress_value(self.detail_attendance_bar, rec_pct, start_val=0, duration_ms=460)

        # 將逐場打卡紀錄收納進懸停 Tooltip，視覺徹底清爽
        breakdown = att.get("recent_breakdown", [])[:15]
        if breakdown:
            tip_lines = [
                f"{'● 出席' if b['attended'] else '○ 未出席'}  {b['start_time'][:10]}  {b['title']}"
                for b in breakdown
            ]
            self.viewer_kpi_strip.setToolTip("近 30 天場次出席明細（新 → 舊）：\n" + "\n".join(tip_lines))
        else:
            self.viewer_kpi_strip.setToolTip("")

        self.detail_remark_input.setText(remark)

        if not sessions:
            empty = QLabel("目前尚無發言紀錄")
            empty.setAlignment(Qt.AlignCenter)
            empty.setStyleSheet(f"color: {TEXT_MUTED}; padding: 28px; font-size: 13px;")
            self.detail_sessions_layout.addWidget(empty)
            return

        for s in sessions:
            card = QFrame()
            install_hover_glow(
                card,
                "ViewerSessCard",
                base_bg=BG_CRUST,
                hover_bg="#161a27",
                base_border="#262930",
                hover_border="#3a4566",
                radius=10,
            )
            card_v = QVBoxLayout(card)
            card_v.setContentsMargins(14, 12, 14, 12)
            card_v.setSpacing(10)

            s_head = QHBoxLayout()
            s_head.setSpacing(12)
            thumb = AsyncThumbnailLabel(88, 50, radius=7)
            if s.get("thumb_url"):
                thumb.load_image(s["thumb_url"])

            s_info_v = QVBoxLayout()
            s_info_v.setSpacing(4)
            lbl_stitle = QLabel(s["title"])
            lbl_stitle.setWordWrap(True)
            lbl_stitle.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {TEXT_PRIMARY};")
            meta_parts = [s["start_time"][:16], f"{len(s['messages'])} 則發言"]
            if s["session_twd"] > 0:
                meta_parts.append(f"斗內 NT$ {s['session_twd']:,}")
            lbl_ssub = QLabel("   ·   ".join(meta_parts))
            lbl_ssub.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
            s_info_v.addWidget(lbl_stitle)
            s_info_v.addWidget(lbl_ssub)

            s_head.addWidget(thumb)
            s_head.addLayout(s_info_v, 1)
            card_v.addLayout(s_head)

            line = QFrame()
            line.setFrameShape(QFrame.HLine)
            line.setStyleSheet("border: none; border-top: 1px solid #262930;")
            card_v.addWidget(line)

            def _build_msgs_html(msgs_subset: list) -> str:
                lines = []
                for m in msgs_subset:
                    t_short = m["timestamp"][11:19] if len(m["timestamp"]) >= 19 else m["timestamp"]
                    safe_msg = _format_msg_with_emotes(m["message"] or "")
                    if m["is_donation"] or m["est_twd"] > 0:
                        amt_badge = html.escape(m["amount_str"] or f"NT$ {m['est_twd']:,}")
                        twd_hint = (
                            f" (約 NT$ {m['est_twd']:,})"
                            if m["est_twd"] > 0 and "TWD" not in amt_badge and "NT$" not in amt_badge
                            else ""
                        )
                        lines.append(
                            f"<div style='background-color:#221d14; padding:5px 8px; margin:3px 0; "
                            f"border-left:3px solid #c9a25e; border-radius: 0px;'>"
                            f"<span style='color:#7c88a3; font-size:12px;'>{t_short}</span>&nbsp;&nbsp;"
                            f"<span style='color:#e8cf94; font-weight:bold;'>{amt_badge}{twd_hint}</span>&nbsp;&nbsp;"
                            f"<span style='color:#e5ebf7;'>{safe_msg}</span></div>"
                        )
                    else:
                        lines.append(
                            f"<div style='margin:3px 0;'>"
                            f"<span style='color:#66738e; font-size:12px;'>{t_short}</span>&nbsp;&nbsp;"
                            f"<span style='color:#cfd8e8;'>{safe_msg}</span></div>"
                        )
                return "".join(lines)

            PREVIEW_LIMIT = 5
            all_msgs = s["messages"]
            has_more = len(all_msgs) > PREVIEW_LIMIT
            preview_html = _build_msgs_html(all_msgs[:PREVIEW_LIMIT] if has_more else all_msgs)

            lbl_timeline = QLabel(remap_html_for_theme(preview_html))
            lbl_timeline.setProperty("_ytsc_dark_html", preview_html)
            lbl_timeline.setWordWrap(True)
            lbl_timeline.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lbl_timeline.setStyleSheet("font-size: 13px; line-height: 1.5;")
            card_v.addWidget(lbl_timeline)

            if has_more:
                hidden_cnt = len(all_msgs) - PREVIEW_LIMIT
                extra_lbl = QLabel("")
                extra_lbl.setWordWrap(True)
                extra_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
                extra_lbl.setStyleSheet("font-size: 13px; line-height: 1.5;")
                extra_lbl.setVisible(False)
                card_v.addWidget(extra_lbl)

                btn_more = QPushButton(f" 顯示全部留言（還有 {hidden_cnt} 則）")
                btn_more.setIcon(get_duotone_icon("chevron_down", 14, "blue"))
                btn_more.setIconSize(QSize(14, 14))
                btn_more.setFixedHeight(28)
                btn_more.setCursor(Qt.PointingHandCursor)
                btn_more.setStyleSheet(
                    f"QPushButton {{ background-color: {BG_BASE}; color: {ACCENT_BLUE}; "
                    f"border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; font-size: 12px; font-weight: bold; }}"
                    f"QPushButton:hover {{ background-color: {BG_ELEVATED}; border-color: #44557a; }}"
                )
                state = {"expanded": False, "extra_html": None}

                def _toggle_sess_msgs(_c=False, st=state, e_lbl=extra_lbl, btn=btn_more, msgs=all_msgs, h_cnt=hidden_cnt, lim=PREVIEW_LIMIT):
                    st["expanded"] = not st["expanded"]
                    if st["expanded"]:
                        if st["extra_html"] is None:
                            raw_extra = _build_msgs_html(msgs[lim:])
                            st["extra_html"] = raw_extra
                            e_lbl.setProperty("_ytsc_dark_html", raw_extra)
                            e_lbl.setText(remap_html_for_theme(raw_extra))
                        animate_accordion_toggle(e_lbl, True, duration_ms=210)
                        btn.setText(" 收合留言")
                        btn.setIcon(get_duotone_icon("chevron_up", 14, "slate"))
                    else:
                        animate_accordion_toggle(e_lbl, False, duration_ms=190)
                        btn.setText(f" 顯示全部留言（還有 {h_cnt} 則）")
                        btn.setIcon(get_duotone_icon("chevron_down", 14, "blue"))

                btn_more.clicked.connect(_toggle_sess_msgs)
                card_v.addWidget(btn_more)

            self.detail_sessions_layout.addWidget(card)
            if get_ui_theme() == "light":
                apply_theme_to_widget(card, "light")

    def save_viewer_remark(self) -> None:
        if not self.selected_viewer_key:
            return
        remark = self.detail_remark_input.text().strip()
        self.audience_db.update_viewer_remark(self.selected_viewer_key, remark)
        self.refresh_audience_list()
        self.render_viewer_detail(self.selected_viewer_key)
        if hasattr(self, "btn_save_remark"):
            flash_button_success(self.btn_save_remark, " 已儲存" if remark else " 已清除", duration_ms=1200, icon_size=14)

    def edit_selected_viewer_tags(self) -> None:
        if not self.selected_viewer_key:
            self.show_toast("請先從左側點選一位觀眾")
            return
        detail = self.audience_db.get_viewer_detail(self.selected_viewer_key)
        if not detail:
            return
        v = detail["viewer"]
        clean_name = format_display_name(v["latest_name"])
        dlg = ViewerTagEditorDialog(
            display_name=clean_name,
            current_tags=list(v.get("tags_list") or []),
            all_db_tags=self.audience_db.get_all_distinct_tags(),
            custom_colors=self.viewer_tag_colors,
            parent=self,
        )
        if dlg.exec_() == QDialog.Accepted:
            self.viewer_tag_colors = dict(dlg.custom_colors)
            self.audience_db.update_viewer_tags(self.selected_viewer_key, dlg.selected_tags)
            self.save_config()
            self.refresh_audience_list()
            self.render_viewer_detail(self.selected_viewer_key)
            self.show_toast(f"已更新「{clean_name}」的彩色標籤")

    def toggle_selected_viewer_member(self) -> None:
        if not self.selected_viewer_key:
            return
        detail = self.audience_db.get_viewer_detail(self.selected_viewer_key)
        if not detail:
            return
        v = detail["viewer"]
        currently_mem = bool(v.get("is_member", 0))
        if currently_mem:
            self.audience_db.update_viewer_member(self.selected_viewer_key, False, "", 0)
            self.show_toast("已取消該觀眾的會員標籤")
        else:
            default_tier = next(iter(self.member_tiers_cache.keys()), "會員") if self.member_tiers_cache else "會員"
            tier, ok = QInputDialog.getText(
                self,
                "標記為會員",
                "請輸入會員等級名稱（留空則顯示「會員」）：",
                text="" if default_tier == "Member" else default_tier,
            )
            if not ok:
                return
            self.audience_db.update_viewer_member(self.selected_viewer_key, True, tier.strip() or "會員", 1)
            self.show_toast("👑 已替該觀眾加上會員標籤！")
        self.refresh_audience_list()
        self.render_viewer_detail(self.selected_viewer_key)

    def recalc_selected_viewer_first_seen(self) -> None:
        """自動尋找目前選取觀眾歷史最早的一則留言並回調初見時間"""
        if not self.selected_viewer_key:
            self.show_toast("請先從左側點選一位觀眾")
            return
        min_ts = self.audience_db.recalc_viewer_first_seen(self.selected_viewer_key)
        if not min_ts:
            self.show_toast("找不到該觀眾的歷史留言紀錄，無法自動回調")
            return
        self.refresh_audience_list()
        self.render_viewer_detail(self.selected_viewer_key)
        self.show_toast(f"已自動回調初次見面時間：{min_ts[:10]}")

    def edit_selected_viewer_first_seen(self) -> None:
        """使用新版深色月曆手動更改目前選取觀眾的初次見面日期"""
        if not self.selected_viewer_key:
            self.show_toast("請先從左側點選一位觀眾")
            return
        detail = self.audience_db.get_viewer_detail(self.selected_viewer_key)
        if not detail:
            return
        v = detail["viewer"]
        cur_fs = (v.get("first_seen") or "")[:10]
        try:
            init_dt = datetime.strptime(cur_fs, "%Y-%m-%d")
        except ValueError:
            init_dt = datetime.now()

        # 標出該觀眾曾經出現過的直播日期，方便參考
        active_dates = set()
        for sess in detail.get("sessions", []):
            st = (sess.get("start_time") or "")[:10]
            if len(st) == 10:
                active_dates.add(st)

        dlg = ModernDatePickerDialog(
            init_dt,
            active_dates=active_dates,
            parent=self,
            popup_mode=False,
            title="手動修改初次見面日期",
        )
        if dlg.exec_() == QDialog.Accepted:
            chosen = dlg.selected_date.strftime("%Y-%m-%d")
            # 若與原本同日就保留原時分秒，否則寫為 YYYY-MM-DD 00:00:00
            new_ts = v["first_seen"] if cur_fs == chosen else f"{chosen} 00:00:00"
            if self.audience_db.update_viewer_first_seen(self.selected_viewer_key, new_ts):
                self.refresh_audience_list()
                self.render_viewer_detail(self.selected_viewer_key)
                self.show_toast(f"已手動更新初次見面日期：{chosen}")

    def recalc_all_viewers_first_seen(self) -> None:
        """批次掃描所有觀眾的最早一則留言並回調初次見面時間"""
        updated = self.audience_db.recalc_all_first_seen()
        self.refresh_audience_list()
        if self.selected_viewer_key:
            self.render_viewer_detail(self.selected_viewer_key)
        if updated > 0:
            self.show_toast(f"已完成回調！共自動修正 {updated} 位觀眾的初次見面時間")
        else:
            self.show_toast("所有觀眾的初次見面時間皆已與最早留言一致")

    def open_membership_tiers_dialog(self) -> None:
        dlg = MembershipTiersDialog(self, parent=self)
        dlg.exec_()

    def delete_selected_viewer(self) -> None:
        if not self.selected_viewer_key:
            return
        reply = QMessageBox.question(
            self,
            "刪除觀眾紀錄",
            "確定要刪除此觀眾的所有發言與歷史紀錄嗎？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply == QMessageBox.Yes:
            self.audience_db.delete_viewer(self.selected_viewer_key)
            self.selected_viewer_key = None
            self.detail_name_lbl.setText("請從左側點選一位觀眾")
            self.detail_meta_lbl.setText("點選觀眾後即可檢視互動統計與各場歷史留言")
            self.detail_kpi_twd.setText("NT$ 0")
            self.detail_kpi_msgs.setText("0 則")
            self.detail_kpi_att.setText("-")
            self.detail_kpi_att_sub.setText("")
            self.detail_attendance_bar.setValue(0)
            self.detail_remark_input.clear()
            self.detail_avatar_lbl.clear()
            while self.detail_sessions_layout.count():
                it = self.detail_sessions_layout.takeAt(0)
                if it.widget():
                    it.widget().deleteLater()
            self.refresh_audience_list()
            self.show_toast("🗑️ 已刪除該觀眾的歷史紀錄")

    def export_viewers_csv(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "匯出觀眾名單 CSV",
            f"Audience_List_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
            "CSV Files (*.csv)",
        )
        if not path:
            return
        try:
            viewers = self.audience_db.get_all_viewers(days=30)
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(
                    [
                        "Platform",
                        "Viewer ID",
                        "Name",
                        "Remark",
                        "Is Member",
                        "Member Tier",
                        "Member Months",
                        "30d Attendance %",
                        "30d Attended",
                        "30d Total Sessions",
                        "Total Attended Sessions",
                        "First Seen",
                        "Last Seen",
                        "Total TWD",
                        "Msg Count",
                    ]
                )
                for v in viewers:
                    writer.writerow(
                        [
                            v.get("platform", ""),
                            v.get("viewer_id", ""),
                            v.get("latest_name", ""),
                            v.get("remark", ""),
                            "Yes" if v.get("is_member", 0) else "No",
                            v.get("member_tier", ""),
                            v.get("member_months", 0),
                            f"{v.get('attendance_pct', 0)}%",
                            v.get("recent_attended", 0),
                            v.get("recent_total_sessions", 0),
                            v.get("total_attended", 0),
                            v.get("first_seen", ""),
                            v.get("last_seen", ""),
                            v.get("total_twd", 0),
                            v.get("msg_count", 0),
                        ]
                    )
            self.show_toast(f"✅ 已匯出 {len(viewers)} 位觀眾至 CSV！")
        except Exception as e:
            self.show_toast(f"❌ 匯出失敗：{e}")

    # ==========================================
    # 工具視窗控制 (進度條 / 關鍵字計數器)
    # ==========================================
    def open_pb_settings(self) -> None:
        if self.pb_settings_window is None or not self.pb_settings_window.isVisible():
            self.pb_settings_window = ProgressBarSettingsDialog(self)
            self.pb_settings_window.show()
        else:
            self.pb_settings_window.raise_()
            self.pb_settings_window.activateWindow()

    def _save_window_pos(self, key: str, win) -> None:
        if win is None or not self.launch_preset.get("remember_positions", True):
            return
        try:
            pos = win.pos()
            self.window_positions[key] = [int(pos.x()), int(pos.y())]
        except RuntimeError:
            pass

    def _restore_window_pos(self, key: str, win) -> None:
        if win is None or not self.launch_preset.get("remember_positions", True):
            return
        coords = self.window_positions.get(key)
        if not (isinstance(coords, (list, tuple)) and len(coords) == 2):
            return
        x, y = int(coords[0]), int(coords[1])
        # 安全邊界檢查：避免外接螢幕移除後視窗跑到螢幕外
        screens = QApplication.screens()
        if screens:
            valid = any(sc.availableGeometry().adjusted(-80, -40, 80, 40).contains(x, y) for sc in screens)
            if not valid:
                return
        win.move(x, y)

    def _present_obs_overlay(self, key: str, win) -> None:
        """顯示 OBS 浮窗並確保立即置頂可見（若尚無記憶座標則自動置於主視窗中央）"""
        if win is None:
            return
        coords = self.window_positions.get(key) if self.launch_preset.get("remember_positions", True) else None
        if isinstance(coords, (list, tuple)) and len(coords) == 2:
            self._restore_window_pos(key, win)
        else:
            scr = QApplication.screenAt(self.frameGeometry().center()) or QApplication.primaryScreen()
            avail = scr.availableGeometry() if scr else None
            g = self.frameGeometry()
            cx = g.center().x() - win.width() // 2
            cy = g.center().y() - win.height() // 2
            if avail is not None:
                cx = max(avail.left() + 16, min(cx, avail.right() - win.width() - 16))
                cy = max(avail.top() + 16, min(cy, avail.bottom() - win.height() - 16))
            win.move(int(cx), int(cy))
        win.show()
        win.raise_()
        win.activateWindow()

    def open_launch_preset_dialog(self) -> None:
        dlg = LaunchPresetDialog(self.launch_preset, parent=self)
        if dlg.exec_() == QDialog.Accepted:
            self.launch_preset.update(dlg.preset)
            self.save_config()
            self.show_toast("已儲存開台「一鍵起飛」組合設定！")

    def run_one_click_launch(self) -> None:
        p = self.launch_preset
        launched = []
        if p.get("connect_yt") and self.yt_input.text().strip() and not (self.chat_worker and self.chat_worker.is_running):
            self.toggle_capture()
            launched.append("YouTube")
        if p.get("connect_tw") and self.twitch_input.text().strip() and not (self.twitch_worker and self.twitch_worker.is_running):
            self.toggle_twitch_listener()
            launched.append("Twitch")
        if p.get("open_waterfall") and not (self.obs_window and self.obs_window.isVisible()):
            self.toggle_obs_window()
            launched.append("SC瀑布流")
        if p.get("open_obs_chat") and not (self.live_chat_window and self.live_chat_window.isVisible()):
            self.toggle_live_chat_obs()
            launched.append("OBS聊天室")
        if p.get("open_monitor_chat") and not (self.monitor_chat_window and self.monitor_chat_window.isVisible()):
            self.toggle_monitor_chat_window()
            launched.append("實況主監看窗")
        if p.get("open_pb") and not (self.pb_window and self.pb_window.isVisible()):
            self.toggle_pb_obs()
            launched.append("目標進度條")
        if p.get("open_kw") and not (self.kw_window and self.kw_window.isVisible()):
            self.toggle_kw_obs()
            launched.append("關鍵字計數器")
        if p.get("open_interactive") and not (self.interactive_obs_window and self.interactive_obs_window.isVisible()):
            self.toggle_interactive_obs()
            launched.append("抽獎/投票視窗")
        if p.get("open_checkin") and not (self.checkin_obs_window and self.checkin_obs_window.isVisible()):
            self.toggle_checkin_obs()
            launched.append("直播簽到浮窗")
        if p.get("open_wheel") and not (self.wheel_obs_window and self.wheel_obs_window.isVisible()):
            self.toggle_wheel_obs()
            launched.append("幸運轉盤浮窗")
        if p.get("open_vibe") and not (self.vibe_obs_window and self.vibe_obs_window.isVisible()):
            self.toggle_vibe_obs()
            launched.append("情緒心電圖")
        if p.get("open_terrarium") and not (self.terrarium_obs_window and self.terrarium_obs_window.isVisible()):
            self.toggle_terrarium_obs()
            launched.append("共創生態瓶")
        if p.get("open_lightstick") and not (self.lightstick_obs_window and self.lightstick_obs_window.isVisible()):
            self.toggle_lightstick_obs()
            launched.append("應援手燈海")
        if p.get("open_time_capsule") and not (self.time_capsule_obs_window and self.time_capsule_obs_window.isVisible()):
            self.toggle_time_capsule_obs()
            launched.append("時光膠囊")
        if p.get("open_postcard") and not (self.postcard_obs_window and self.postcard_obs_window.isVisible()):
            self.toggle_postcard_obs()
            launched.append("明信片信箱")
        if p.get("open_fortune") and not (self.fortune_obs_window and self.fortune_obs_window.isVisible()):
            self.toggle_fortune_obs()
            launched.append("命運籤詩亭")
        if p.get("start_bgm") and self.bgm_engine.tracks and not self.bgm_engine.is_active:
            if self.bgm_engine.play(resume_pos=True):
                launched.append("開台 BGM")

        if launched:
            self.show_toast(f"一鍵開台完成，已啟動：{'、'.join(launched)}")
        else:
            self.show_toast("預設組合中的項目皆已就緒。")

    def toggle_pb_obs(self) -> None:
        if self.pb_window and self.pb_window.isVisible():
            self._save_window_pos("obs_pb", self.pb_window)
            self.pb_window.close()
        else:
            self.pb_window = OBSProgressBarWindow(self)
            self._restore_window_pos("obs_pb", self.pb_window)
            self.pb_window.show()
            is_zh = self.current_lang == "zh"
            self.btn_pb_obs.setText(" 關閉進度條" if is_zh else " Close Goal Bar")
            self.btn_pb_obs.setIcon(get_duotone_icon("stop", 15, "rose"))
            self.btn_pb_obs.setStyleSheet(STOP_BTN_STYLE)
            self.show_toast(f"已開啟浮窗｜OBS 視窗擷取請選：{self.pb_window.windowTitle()}")

    def on_pb_window_closed(self) -> None:
        self._save_window_pos("obs_pb", self.pb_window)
        self.pb_window = None
        is_zh = self.current_lang == "zh"
        self.btn_pb_obs.setText(" 開啟進度條" if is_zh else " Open Goal Bar")
        self.btn_pb_obs.setIcon(get_duotone_icon("play", 15, "amber"))
        self.btn_pb_obs.setStyleSheet(AMBER_BTN_STYLE)

    def open_kw_settings(self) -> None:
        if self.kw_settings_window is None or not self.kw_settings_window.isVisible():
            self.kw_settings_window = KeywordCounterSettingsDialog(self)
            self.kw_settings_window.show()
        else:
            self.kw_settings_window.raise_()
            self.kw_settings_window.activateWindow()

    def toggle_kw_obs(self) -> None:
        if self.kw_window and self.kw_window.isVisible():
            self._save_window_pos("obs_kw", self.kw_window)
            self.kw_window.close()
        else:
            self.kw_window = OBSKeywordCounterWindow(self)
            self._restore_window_pos("obs_kw", self.kw_window)
            self.kw_window.show()
            is_zh = self.current_lang == "zh"
            self.btn_kw_obs.setText(" 關閉計數器" if is_zh else " Close Counter")
            self.btn_kw_obs.setIcon(get_duotone_icon("stop", 15, "rose"))
            self.btn_kw_obs.setStyleSheet(STOP_BTN_STYLE)
            self.show_toast(f"已開啟浮窗｜OBS 視窗擷取請選：{self.kw_window.windowTitle()}")

    def on_kw_window_closed(self) -> None:
        self._save_window_pos("obs_kw", self.kw_window)
        self.kw_window = None
        is_zh = self.current_lang == "zh"
        self.btn_kw_obs.setText(" 開啟計數器" if is_zh else " Open Counter")
        self.btn_kw_obs.setIcon(get_duotone_icon("play", 15, "cyan"))
        self.btn_kw_obs.setStyleSheet(CYAN_BTN_STYLE)

    def open_live_chat_settings(self) -> None:
        if self.live_chat_settings_window is None or not self.live_chat_settings_window.isVisible():
            self.live_chat_settings_window = LiveChatSettingsDialog(self)
            self.live_chat_settings_window.show()
        else:
            self.live_chat_settings_window.raise_()
            self.live_chat_settings_window.activateWindow()

    def toggle_live_chat_obs(self) -> None:
        if self.live_chat_window and self.live_chat_window.isVisible():
            self._save_window_pos("obs_chat", self.live_chat_window)
            self.live_chat_window.close()
        else:
            self.live_chat_window = OBSLiveChatWindow(self)
            self._restore_window_pos("obs_chat", self.live_chat_window)
            self.live_chat_window.show()
            is_zh = self.current_lang == "zh"
            self.btn_chat_obs.setText(" 關閉浮窗" if is_zh else " Close OBS")
            self.btn_chat_obs.setIcon(get_duotone_icon("stop", 14, "rose"))
            self.btn_chat_obs.setStyleSheet(STOP_BTN_STYLE)
            self.show_toast(f"已開啟浮窗｜OBS 視窗擷取請選：{self.live_chat_window.windowTitle()}")

    def on_live_chat_window_closed(self) -> None:
        self._save_window_pos("obs_chat", self.live_chat_window)
        self.live_chat_window = None
        is_zh = self.current_lang == "zh"
        self.btn_chat_obs.setText(" 開啟浮窗" if is_zh else " Open OBS")
        self.btn_chat_obs.setIcon(get_duotone_icon("play", 14, "purple"))
        self.btn_chat_obs.setStyleSheet(PURPLE_BTN_STYLE)

    def toggle_monitor_chat_window(self) -> None:
        if self.monitor_chat_window and self.monitor_chat_window.isVisible():
            self._save_window_pos("monitor_chat", self.monitor_chat_window)
            self.monitor_chat_window.close()
        else:
            self.monitor_chat_window = StreamerMonitorChatWindow(self)
            self._restore_window_pos("monitor_chat", self.monitor_chat_window)
            self.monitor_chat_window.show()
            is_zh = self.current_lang == "zh"
            self.btn_monitor_chat.setText(" 關監看" if is_zh else " Close")
            self.btn_monitor_chat.setIcon(get_duotone_icon("stop", 14, "rose"))
            self.btn_monitor_chat.setStyleSheet(STOP_BTN_STYLE)
            self.show_toast("已開啟監看聊天室")

    def on_monitor_chat_window_closed(self) -> None:
        self._save_window_pos("monitor_chat", self.monitor_chat_window)
        self.monitor_chat_window = None
        is_zh = self.current_lang == "zh"
        self.btn_monitor_chat.setText(" 監看" if is_zh else " Monitor")
        self.btn_monitor_chat.setIcon(get_duotone_icon("audience", 14, "blue"))
        self.btn_monitor_chat.setStyleSheet("")

    def open_wheel_manager(self) -> None:
        if self.wheel_window is None or not self.wheel_window.isVisible():
            self.wheel_window = WheelManagerDialog(self, self.wheel_engine, parent=self)
            self.wheel_window.update_obs_btn_state(
                bool(self.wheel_obs_window and self.wheel_obs_window.isVisible())
            )
            self.wheel_window.show()
        else:
            self.wheel_window.raise_()
            self.wheel_window.activateWindow()

    def ensure_wheel_obs_open(self) -> None:
        if not (self.wheel_obs_window and self.wheel_obs_window.isVisible()):
            self.toggle_wheel_obs()

    def toggle_wheel_obs(self) -> None:
        if self.wheel_obs_window and self.wheel_obs_window.isVisible():
            self._save_window_pos("obs_wheel", self.wheel_obs_window)
            self.wheel_obs_window.close()
        else:
            self.wheel_obs_window = OBSWheelOverlayWindow(self, self.wheel_engine)
            self._restore_window_pos("obs_wheel", self.wheel_obs_window)
            self.wheel_obs_window.show()
            is_zh = self.current_lang == "zh"
            if hasattr(self, "btn_wheel_obs"):
                self.btn_wheel_obs.setText(" 關閉轉盤浮窗" if is_zh else " Close Wheel")
                self.btn_wheel_obs.setIcon(get_duotone_icon("stop", 15, "rose"))
                self.btn_wheel_obs.setStyleSheet(STOP_BTN_STYLE)
            if self.wheel_window and self.wheel_window.isVisible():
                self.wheel_window.update_obs_btn_state(True)
            self.show_toast(f"已開啟浮窗｜OBS 視窗擷取請選：{self.wheel_obs_window.windowTitle()}")

    def on_wheel_obs_closed(self) -> None:
        self._save_window_pos("obs_wheel", self.wheel_obs_window)
        self.wheel_obs_window = None
        is_zh = self.current_lang == "zh"
        if hasattr(self, "btn_wheel_obs"):
            self.btn_wheel_obs.setText(" 開啟轉盤浮窗 (OBS)" if is_zh else " Open Wheel (OBS)")
            self.btn_wheel_obs.setIcon(get_duotone_icon("play", 15, "purple"))
            self.btn_wheel_obs.setStyleSheet(PURPLE_BTN_STYLE)
        if self.wheel_window and self.wheel_window.isVisible():
            self.wheel_window.update_obs_btn_state(False)

    def open_checkin_manager(self) -> None:
        if self.checkin_window is None or not self.checkin_window.isVisible():
            self.checkin_window = CheckinManagerDialog(self, self.checkin_engine, parent=self)
            self.checkin_window.update_obs_btn_state(
                bool(self.checkin_obs_window and self.checkin_obs_window.isVisible())
            )
            self.checkin_window.show()
        else:
            self.checkin_window.raise_()
            self.checkin_window.activateWindow()

    def toggle_checkin_obs(self) -> None:
        if self.checkin_obs_window and self.checkin_obs_window.isVisible():
            self._save_window_pos("obs_checkin", self.checkin_obs_window)
            self.checkin_obs_window.close()
        else:
            self.checkin_obs_window = OBSCheckinOverlayWindow(self, self.checkin_engine)
            self._restore_window_pos("obs_checkin", self.checkin_obs_window)
            self.checkin_obs_window.show()
            is_zh = self.current_lang == "zh"
            if hasattr(self, "btn_checkin_obs"):
                self.btn_checkin_obs.setText(" 關閉簽到浮窗" if is_zh else " Close Check-In")
                self.btn_checkin_obs.setIcon(get_duotone_icon("stop", 15, "rose"))
                self.btn_checkin_obs.setStyleSheet(STOP_BTN_STYLE)
            if self.checkin_window and self.checkin_window.isVisible():
                self.checkin_window.update_obs_btn_state(True)
            self.show_toast(f"已開啟浮窗｜OBS 視窗擷取請選：{self.checkin_obs_window.windowTitle()}")

    def on_checkin_obs_closed(self) -> None:
        self._save_window_pos("obs_checkin", self.checkin_obs_window)
        self.checkin_obs_window = None
        is_zh = self.current_lang == "zh"
        if hasattr(self, "btn_checkin_obs"):
            self.btn_checkin_obs.setText(" 開啟簽到浮窗 (OBS)" if is_zh else " Open Check-In (OBS)")
            self.btn_checkin_obs.setIcon(get_duotone_icon("play", 15, "green"))
            self.btn_checkin_obs.setStyleSheet(SUCCESS_BTN_STYLE)
        if self.checkin_window and self.checkin_window.isVisible():
            self.checkin_window.update_obs_btn_state(False)

    # ==========================================
    # v1.0 四大創意新工具：實況日報 / 情緒心電圖 / 生態瓶 / 共鬥魔王與競標
    # ==========================================
    def open_stream_newspaper(self, demo: bool = False) -> None:
        if self.newspaper_window is None or not self.newspaper_window.isVisible():
            self.newspaper_window = StreamNewspaperDialog(self, session_id=self.current_session_id, parent=self)
            if demo:
                self.newspaper_window._load_demo()
            self.newspaper_window.show()
        else:
            if demo:
                self.newspaper_window._load_demo()
            self.newspaper_window.raise_()
            self.newspaper_window.activateWindow()

    def open_vibe_manager(self) -> None:
        if self.vibe_window is None or not self.vibe_window.isVisible():
            self.vibe_window = VibeSeismographDialog(self, self.vibe_engine, parent=self)
            self.vibe_window.update_obs_btn_state(bool(self.vibe_obs_window and self.vibe_obs_window.isVisible()))
            self.vibe_window.show()
        else:
            self.vibe_window.raise_()
            self.vibe_window.activateWindow()

    def toggle_vibe_obs(self) -> None:
        if self.vibe_obs_window and self.vibe_obs_window.isVisible():
            self._save_window_pos("obs_vibe", self.vibe_obs_window)
            self.vibe_obs_window.close()
        else:
            self.vibe_obs_window = OBSVibeSeismographWindow(self, self.vibe_engine)
            self._present_obs_overlay("obs_vibe", self.vibe_obs_window)
            is_zh = self.current_lang == "zh"
            if hasattr(self, "btn_vibe_obs"):
                self.btn_vibe_obs.setText(" 關閉情緒浮窗" if is_zh else " Close Vibe OBS")
                self.btn_vibe_obs.setIcon(get_duotone_icon("stop", 15, "rose"))
                self.btn_vibe_obs.setStyleSheet(STOP_BTN_STYLE)
            if self.vibe_window and self.vibe_window.isVisible():
                self.vibe_window.update_obs_btn_state(True)
            self.show_toast(f"已開啟浮窗｜OBS 視窗擷取請選：{self.vibe_obs_window.windowTitle()}")

    def on_vibe_obs_closed(self) -> None:
        self._save_window_pos("obs_vibe", self.vibe_obs_window)
        self.vibe_obs_window = None
        is_zh = self.current_lang == "zh"
        if hasattr(self, "btn_vibe_obs"):
            self.btn_vibe_obs.setText(" 開啟情緒浮窗 (OBS)" if is_zh else " Open Vibe OBS")
            self.btn_vibe_obs.setIcon(get_duotone_icon("play", 15, "cyan"))
            self.btn_vibe_obs.setStyleSheet(CYAN_BTN_STYLE)
        if self.vibe_window and self.vibe_window.isVisible():
            self.vibe_window.update_obs_btn_state(False)

    def open_terrarium_manager(self) -> None:
        if self.terrarium_window is None or not self.terrarium_window.isVisible():
            self.terrarium_window = TerrariumManagerDialog(self, self.terrarium_engine, parent=self)
            self.terrarium_window.update_obs_btn_state(
                bool(self.terrarium_obs_window and self.terrarium_obs_window.isVisible())
            )
            self.terrarium_window.show()
        else:
            self.terrarium_window.raise_()
            self.terrarium_window.activateWindow()

    def toggle_terrarium_obs(self) -> None:
        if self.terrarium_obs_window and self.terrarium_obs_window.isVisible():
            self._save_window_pos("obs_terrarium", self.terrarium_obs_window)
            self.terrarium_obs_window.close()
        else:
            self.terrarium_obs_window = OBSTerrariumWindow(self, self.terrarium_engine)
            self._present_obs_overlay("obs_terrarium", self.terrarium_obs_window)
            is_zh = self.current_lang == "zh"
            if hasattr(self, "btn_terrarium_obs"):
                self.btn_terrarium_obs.setText(" 關閉生態瓶" if is_zh else " Close Terrarium")
                self.btn_terrarium_obs.setIcon(get_duotone_icon("stop", 15, "rose"))
                self.btn_terrarium_obs.setStyleSheet(STOP_BTN_STYLE)
            if self.terrarium_window and self.terrarium_window.isVisible():
                self.terrarium_window.update_obs_btn_state(True)
            self.show_toast(f"已開啟浮窗｜OBS 視窗擷取請選：{self.terrarium_obs_window.windowTitle()}")

    def on_terrarium_obs_closed(self) -> None:
        self._save_window_pos("obs_terrarium", self.terrarium_obs_window)
        self.terrarium_obs_window = None
        is_zh = self.current_lang == "zh"
        if hasattr(self, "btn_terrarium_obs"):
            self.btn_terrarium_obs.setText(" 開啟生態瓶 (OBS)" if is_zh else " Open Terrarium (OBS)")
            self.btn_terrarium_obs.setIcon(get_duotone_icon("play", 15, "green"))
            self.btn_terrarium_obs.setStyleSheet(SUCCESS_BTN_STYLE)
        if self.terrarium_window and self.terrarium_window.isVisible():
            self.terrarium_window.update_obs_btn_state(False)

    # ==========================================
    # v1.1 四大創意互動工具：應援手燈海 / 時光膠囊 / 明信片信箱 / 命運籤詩亭
    # ==========================================
    def open_lightstick_manager(self) -> None:
        if self.lightstick_window is None or not self.lightstick_window.isVisible():
            self.lightstick_window = LightstickSeaDialog(self, self.lightstick_engine, parent=self)
            self.lightstick_window.update_obs_btn_state(
                bool(self.lightstick_obs_window and self.lightstick_obs_window.isVisible())
            )
            self.lightstick_window.show()
        else:
            self.lightstick_window.raise_()
            self.lightstick_window.activateWindow()

    def toggle_lightstick_obs(self) -> None:
        if self.lightstick_obs_window and self.lightstick_obs_window.isVisible():
            self._save_window_pos("obs_lightstick", self.lightstick_obs_window)
            self.lightstick_obs_window.close()
        else:
            self.lightstick_obs_window = OBSLightstickSeaWindow(self, self.lightstick_engine)
            self._present_obs_overlay("obs_lightstick", self.lightstick_obs_window)
            if hasattr(self, "btn_lightstick_obs"):
                self.btn_lightstick_obs.setText(" 關閉手燈海")
                self.btn_lightstick_obs.setIcon(get_duotone_icon("stop", 15, "rose"))
                self.btn_lightstick_obs.setStyleSheet(STOP_BTN_STYLE)
            if self.lightstick_window and self.lightstick_window.isVisible():
                self.lightstick_window.update_obs_btn_state(True)
            self.show_toast(f"已開啟浮窗｜OBS 視窗擷取請選：{self.lightstick_obs_window.windowTitle()}")

    def on_lightstick_obs_closed(self) -> None:
        self._save_window_pos("obs_lightstick", self.lightstick_obs_window)
        self.lightstick_obs_window = None
        if hasattr(self, "btn_lightstick_obs"):
            self.btn_lightstick_obs.setText(" 開啟手燈海 (OBS)")
            self.btn_lightstick_obs.setIcon(get_duotone_icon("play", 15, "cyan"))
            self.btn_lightstick_obs.setStyleSheet(CYAN_BTN_STYLE)
        if self.lightstick_window and self.lightstick_window.isVisible():
            self.lightstick_window.update_obs_btn_state(False)

    def open_time_capsule_manager(self) -> None:
        if self.time_capsule_window is None or not self.time_capsule_window.isVisible():
            self.time_capsule_window = TimeCapsuleDialog(self, self.time_capsule_engine, parent=self)
            self.time_capsule_window.update_obs_btn_state(
                bool(self.time_capsule_obs_window and self.time_capsule_obs_window.isVisible())
            )
            self.time_capsule_window.show()
        else:
            self.time_capsule_window.refresh_table()
            self.time_capsule_window.raise_()
            self.time_capsule_window.activateWindow()

    def toggle_time_capsule_obs(self) -> None:
        if self.time_capsule_obs_window and self.time_capsule_obs_window.isVisible():
            self._save_window_pos("obs_time_capsule", self.time_capsule_obs_window)
            self.time_capsule_obs_window.close()
        else:
            self.time_capsule_obs_window = OBSTimeCapsuleWindow(self, self.time_capsule_engine)
            self._present_obs_overlay("obs_time_capsule", self.time_capsule_obs_window)
            if hasattr(self, "btn_time_capsule_obs"):
                self.btn_time_capsule_obs.setText(" 關閉時光膠囊")
                self.btn_time_capsule_obs.setIcon(get_duotone_icon("stop", 15, "rose"))
                self.btn_time_capsule_obs.setStyleSheet(STOP_BTN_STYLE)
            if self.time_capsule_window and self.time_capsule_window.isVisible():
                self.time_capsule_window.update_obs_btn_state(True)
            self.show_toast(f"已開啟浮窗｜OBS 視窗擷取請選：{self.time_capsule_obs_window.windowTitle()}")

    def on_time_capsule_obs_closed(self) -> None:
        self._save_window_pos("obs_time_capsule", self.time_capsule_obs_window)
        self.time_capsule_obs_window = None
        if hasattr(self, "btn_time_capsule_obs"):
            self.btn_time_capsule_obs.setText(" 開啟時光膠囊 (OBS)")
            self.btn_time_capsule_obs.setIcon(get_duotone_icon("play", 15, "amber"))
            self.btn_time_capsule_obs.setStyleSheet(AMBER_BTN_STYLE)
        if self.time_capsule_window and self.time_capsule_window.isVisible():
            self.time_capsule_window.update_obs_btn_state(False)

    def open_postcard_manager(self) -> None:
        if self.postcard_window is None or not self.postcard_window.isVisible():
            self.postcard_window = PostcardMailboxDialog(self, self.postcard_engine, parent=self)
            self.postcard_window.update_obs_btn_state(
                bool(self.postcard_obs_window and self.postcard_obs_window.isVisible())
            )
            self.postcard_window.show()
        else:
            self.postcard_window.refresh_inbox()
            self.postcard_window.raise_()
            self.postcard_window.activateWindow()

    def toggle_postcard_obs(self) -> None:
        if self.postcard_obs_window and self.postcard_obs_window.isVisible():
            self._save_window_pos("obs_postcard", self.postcard_obs_window)
            self.postcard_obs_window.close()
        else:
            self.postcard_obs_window = OBSPostcardWindow(self, self.postcard_engine)
            self._present_obs_overlay("obs_postcard", self.postcard_obs_window)
            if hasattr(self, "btn_postcard_obs"):
                self.btn_postcard_obs.setText(" 關閉明信片")
                self.btn_postcard_obs.setIcon(get_duotone_icon("stop", 15, "rose"))
                self.btn_postcard_obs.setStyleSheet(STOP_BTN_STYLE)
            if self.postcard_window and self.postcard_window.isVisible():
                self.postcard_window.update_obs_btn_state(True)
            self.show_toast(f"已開啟浮窗｜OBS 視窗擷取請選：{self.postcard_obs_window.windowTitle()}")

    def on_postcard_obs_closed(self) -> None:
        self._save_window_pos("obs_postcard", self.postcard_obs_window)
        self.postcard_obs_window = None
        if hasattr(self, "btn_postcard_obs"):
            self.btn_postcard_obs.setText(" 開啟明信片 (OBS)")
            self.btn_postcard_obs.setIcon(get_duotone_icon("play", 15, "blue"))
            self.btn_postcard_obs.setStyleSheet(PRIMARY_BTN_STYLE)
        if self.postcard_window and self.postcard_window.isVisible():
            self.postcard_window.update_obs_btn_state(False)

    def open_fortune_manager(self) -> None:
        if self.fortune_window is None or not self.fortune_window.isVisible():
            self.fortune_window = FortuneShrineDialog(self, self.fortune_engine, parent=self)
            self.fortune_window.update_obs_btn_state(
                bool(self.fortune_obs_window and self.fortune_obs_window.isVisible())
            )
            self.fortune_window.show()
        else:
            self.fortune_window.raise_()
            self.fortune_window.activateWindow()

    def toggle_fortune_obs(self) -> None:
        if self.fortune_obs_window and self.fortune_obs_window.isVisible():
            self._save_window_pos("obs_fortune", self.fortune_obs_window)
            self.fortune_obs_window.close()
        else:
            self.fortune_obs_window = OBSFortuneWindow(self, self.fortune_engine)
            self._present_obs_overlay("obs_fortune", self.fortune_obs_window)
            if hasattr(self, "btn_fortune_obs"):
                self.btn_fortune_obs.setText(" 關閉籤詩亭")
                self.btn_fortune_obs.setIcon(get_duotone_icon("stop", 15, "rose"))
                self.btn_fortune_obs.setStyleSheet(STOP_BTN_STYLE)
            if self.fortune_window and self.fortune_window.isVisible():
                self.fortune_window.update_obs_btn_state(True)
            self.show_toast(f"已開啟浮窗｜OBS 視窗擷取請選：{self.fortune_obs_window.windowTitle()}")

    def on_fortune_obs_closed(self) -> None:
        self._save_window_pos("obs_fortune", self.fortune_obs_window)
        self.fortune_obs_window = None
        if hasattr(self, "btn_fortune_obs"):
            self.btn_fortune_obs.setText(" 開啟籤詩亭 (OBS)")
            self.btn_fortune_obs.setIcon(get_duotone_icon("play", 15, "purple"))
            self.btn_fortune_obs.setStyleSheet(PURPLE_BTN_STYLE)
        if self.fortune_window and self.fortune_window.isVisible():
            self.fortune_window.update_obs_btn_state(False)

    def open_bgm_manager(self) -> None:
        if self.bgm_manager_window is None or not self.bgm_manager_window.isVisible():
            self.bgm_manager_window = BgmManagerDialog(self, self.bgm_engine, parent=self)
            self.bgm_manager_window.show()
        else:
            self.bgm_manager_window.raise_()
            self.bgm_manager_window.activateWindow()

    def _on_bgm_settings_changed(self) -> None:
        if not getattr(self, "_loading_bgm_cfg", False):
            self.save_config()

    def _sync_tools_bgm_btn(self) -> None:
        if not hasattr(self, "btn_bgm_toggle"):
            return
        is_zh = self.current_lang == "zh"
        if self.bgm_engine.is_active:
            self.btn_bgm_toggle.setText(" 漸出停止 BGM" if is_zh else " Fade Out BGM")
            self.btn_bgm_toggle.setIcon(get_duotone_icon("stop", 15, "rose"))
            self.btn_bgm_toggle.setStyleSheet(STOP_BTN_STYLE)
        else:
            self.btn_bgm_toggle.setText(" 漸入播放 BGM" if is_zh else " Fade In BGM")
            self.btn_bgm_toggle.setIcon(get_duotone_icon("play", 15, "cyan"))
            self.btn_bgm_toggle.setStyleSheet(CYAN_BTN_STYLE)

    def open_interactive_window(self) -> None:
        if self.interactive_window is None or not self.interactive_window.isVisible():
            self.interactive_window = InteractiveToolDialog(self, self.interactive_engine)
            self.interactive_window.update_obs_btn_state(
                bool(self.interactive_obs_window and self.interactive_obs_window.isVisible())
            )
            self.interactive_window.show()
        else:
            self.interactive_window.raise_()
            self.interactive_window.activateWindow()

    def toggle_interactive_obs(self) -> None:
        if self.interactive_obs_window and self.interactive_obs_window.isVisible():
            self._save_window_pos("obs_interactive", self.interactive_obs_window)
            self.interactive_obs_window.close()
        else:
            self.interactive_obs_window = OBSInteractiveOverlayWindow(self, self.interactive_engine)
            self._restore_window_pos("obs_interactive", self.interactive_obs_window)
            self.interactive_obs_window.show()
            self.btn_inter_obs.setText(" 關閉互動視窗")
            self.btn_inter_obs.setIcon(get_duotone_icon("stop", 15, "rose"))
            self.btn_inter_obs.setStyleSheet(STOP_BTN_STYLE)
            if self.interactive_window and self.interactive_window.isVisible():
                self.interactive_window.update_obs_btn_state(True)
            self.show_toast(f"已開啟浮窗｜OBS 視窗擷取請選：{self.interactive_obs_window.windowTitle()}")

    def on_interactive_obs_closed(self) -> None:
        self._save_window_pos("obs_interactive", self.interactive_obs_window)
        self.interactive_obs_window = None
        self.btn_inter_obs.setText(" 開啟互動視窗")
        self.btn_inter_obs.setIcon(get_duotone_icon("play", 15, "amber"))
        self.btn_inter_obs.setStyleSheet(AMBER_BTN_STYLE)
        if self.interactive_window and self.interactive_window.isVisible():
            self.interactive_window.update_obs_btn_state(False)

    def open_latest_stream_recap(self) -> None:
        """一鍵開啟最近一場直播的下播戰報卡生成器"""
        recent = self.audience_db.get_recent_sessions(365)
        sid = recent[0]["session_id"] if recent else self.current_session_id
        stats = self.audience_db.get_session_summary_stats(sid) if sid else {}
        if not stats:
            stats = {
                "session_id": sid or "",
                "title": self.current_session_title,
                "thumb_url": self.current_session_thumb,
                "start_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "duration_mins": 0,
                "total_msgs": 0,
                "unique_viewers": 0,
                "new_viewers": 0,
                "member_viewers": 0,
                "minute_series": [],
                "peak_minute": "",
                "peak_count": 0,
                "top_chatters": [],
            }
        sess_recs = [
            c for c in self.revenue_records
            if c.get("session_id") == sid and not c.get("is_test", False) and c.get("event_type") not in ("system", "raid")
        ]
        tot_twd = sum(int(c.get("est_twd", 0) or 0) for c in sess_recs)
        dlg = StreamSummaryDialog(stats, total_twd=tot_twd, don_count=len(sess_recs), parent=self)
        dlg.exec_()

    def run_manual_backup(self) -> None:
        path = self.backup_manager.create_backup(tag="manual")
        self.save_config()
        if hasattr(self, "btn_bak_now"):
            flash_button_success(self.btn_bak_now, " 已備份", duration_ms=1300, icon_size=15)
        self.show_toast(f"已完成備份：{os.path.basename(path)}")

    def open_backup_manager_dialog(self) -> None:
        dlg = BackupManagerDialog(self.backup_manager, parent=self)
        dlg.exec_()

    def _on_scheduled_backup_tick(self) -> None:
        try:
            res = self.backup_manager.maybe_run_scheduled_backup(tag="auto")
            if res:
                self.save_config()
        except Exception as e:
            print(f"[Backup] scheduled backup error: {e}")

    def check_keyword_counter(self, data: dict) -> None:
        kw = get_kw_cfg(self)
        if not kw.get("enabled", True):
            return
        words = kw.get("keywords", [])
        msg = (data.get("message") or "").lower()
        if not words or not msg:
            return
        if any(w.lower() in msg for w in words if w):
            if kw.get("unique_per_viewer", False):
                vkey = f"{data.get('platform', '')}_{data.get('viewer_id', '')}"
                if vkey in self.kw_counted_viewers:
                    return
                self.kw_counted_viewers.add(vkey)
            kw["count"] = kw.get("count", 0) + 1
            self.save_config()
            if self.kw_window and self.kw_window.isVisible():
                self.kw_window.refresh_display()
            if self.kw_settings_window and self.kw_settings_window.isVisible():
                self.kw_settings_window.sync_count_from_chat(kw["count"])

    # ==========================================
    # 語系切換 (保留使用者自訂範本不被覆寫)
    # ==========================================
    def toggle_language(self) -> None:
        old_lang = self.current_lang
        new_lang = "en" if old_lang == "zh" else "zh"
        old_t = TRANSLATIONS[old_lang]
        new_t = TRANSLATIONS[new_lang]
        self.current_lang = new_lang

        cfg = self.get_active_profile()
        swap_pairs = [
            ("template", "default_tpl"),
            ("high_template", "default_high_tpl"),
            ("title", "default_title"),
            ("high_title", "default_high_title"),
            ("milestone_title", "default_ms_title"),
            ("milestone_template", "default_ms_tpl"),
            ("gift_title", "default_gift_title"),
            ("gift_template", "default_gift_tpl"),
            ("raid_title", "default_raid_title"),
            ("raid_template", "default_raid_tpl"),
        ]
        # 只在使用者未自訂（仍等於舊語系預設值）時才替換，保護客製化文案
        for cfg_key, t_key in swap_pairs:
            if cfg.get(cfg_key) == old_t.get(t_key):
                cfg[cfg_key] = new_t[t_key]

        self.apply_language_texts()
        self.load_profile_into_editor_ui()
        self.refresh_all_previews()
        if getattr(self, "interactive_window", None) and self.interactive_window.isVisible():
            self.interactive_window.preset_bar.refresh_presets()
            self.interactive_window._load_style_to_ui()
        if getattr(self, "interactive_obs_window", None) and self.interactive_obs_window.isVisible():
            self.interactive_obs_window.update()
        if getattr(self, "monitor_chat_window", None) and self.monitor_chat_window.isVisible():
            self.monitor_chat_window.reload_profile_style()
        self.save_config()
        self.show_toast("已切換語言：繁體中文" if new_lang == "zh" else "Switched to English")

    def apply_language_texts(self) -> None:
        is_zh = self.current_lang == "zh"
        t = TRANSLATIONS.get(self.current_lang, TRANSLATIONS["zh"])

        self.setWindowTitle(t["app_title"])
        nav_labels = (
            [" 控制台", " SC 瀑布流", " 收益統計", " 歌回控制台", " 實況小工具", " 觀眾管理"]
            if is_zh
            else [" Console", " SC Waterfall", " Revenue", " Karaoke", " Tools", " Audience"]
        )
        for btn, txt in zip(self.nav_buttons, nav_labels):
            btn.setText(txt)
        self._refresh_anim_toggle_btn()
        self._refresh_theme_toggle_btn()

        self.lbl_yt_header.setText("YouTube 直播串流" if is_zh else "YouTube Live Stream")
        self.yt_input.setPlaceholderText(
            "輸入頻道網址（例如 @handle）或直播連結..." if is_zh else "Enter channel URL (@handle) or stream link..."
        )
        if not (self.chat_worker and self.chat_worker.is_running):
            self.btn_capture.setText(" 連線 YT" if is_zh else " Connect YT")
        self.btn_vod.setText(" VOD 補漏" if is_zh else " VOD Recovery")

        self.lbl_tw_header.setText("Twitch 直播串流" if is_zh else "Twitch Live Stream")
        self.twitch_input.setPlaceholderText(
            "輸入 Twitch 網址或頻道 ID（免登入直連）..." if is_zh else "Enter Twitch URL or channel ID..."
        )
        if not (self.twitch_worker and self.twitch_worker.is_running):
            self.btn_twitch.setText(" 連線 Twitch" if is_zh else " Connect Twitch")

        self.lbl_third_header.setText("第三方贊助管道綁定" if is_zh else "3rd-Party Donation Links")
        vis = self.third_party_box.isVisible()
        self.btn_toggle_third.setText(
            (" 收合詳細設定" if vis else " 展開詳細設定")
            if is_zh
            else (" Hide Settings" if vis else " Show Settings")
        )
        self.btn_toggle_third.setIcon(get_duotone_icon("chevron_up" if vis else "chevron_down", 15, "cyan"))
        if hasattr(self, "btn_lang"):
            self.btn_lang.setText(" 語言: 繁體中文" if is_zh else " Lang: English")
        self.btn_test.setText(" 一鍵測試" if is_zh else " Test Alert")
        self._refresh_theme_toggle_btn()
        self._refresh_system_menu_btn()

        if hasattr(self, "btn_onboarding"):
            self.btn_onboarding.setText(" 新手導覽 · OBS 小抄" if is_zh else " Setup Guide · OBS")
        if hasattr(self, "btn_home_wizard"):
            self.btn_home_wizard.setText(" OBS 小抄" if is_zh else " OBS Guide")
        self.btn_edit_appearance.setText(" 編輯外觀" if is_zh else " Edit Style")
        if hasattr(self, "btn_apply_overlay"):
            self.btn_apply_overlay.setText(" 套用設定至懸浮視窗" if is_zh else " Apply to Overlay")
        self.btn_toggle_mode.setText(self.get_mode_button_text())
        self.update_obs_button_state(bool(self.obs_window and self.obs_window.isVisible()))

        self.btn_one_click_launch.setText(" 一鍵開台" if is_zh else " Quick Launch")
        self.btn_launch_preset.setText(" 組合設定" if is_zh else " Preset")
        self.btn_prog_settings.setText(" 設定" if is_zh else " Settings")
        if not (self.pb_window and self.pb_window.isVisible()):
            self.btn_pb_obs.setText(" 開啟進度條" if is_zh else " Open Goal Bar")
        self.btn_kw_settings.setText(" 設定" if is_zh else " Settings")
        if not (self.kw_window and self.kw_window.isVisible()):
            self.btn_kw_obs.setText(" 開啟計數器" if is_zh else " Open Counter")
        if hasattr(self, "btn_bgm_mgr"):
            self.btn_bgm_mgr.setText(" 管理與設定" if is_zh else " Manage & Fade")
            self._sync_tools_bgm_btn()
        if hasattr(self, "btn_checkin_mgr"):
            self.btn_checkin_mgr.setText(" 管理與排行榜" if is_zh else " Manage & Ranks")
            if not (self.checkin_obs_window and self.checkin_obs_window.isVisible()):
                self.btn_checkin_obs.setText(" 開啟簽到浮窗 (OBS)" if is_zh else " Open Check-In (OBS)")
        if hasattr(self, "btn_wheel_mgr"):
            self.btn_wheel_mgr.setText(" 管理與轉盤設定" if is_zh else " Manage Wheel")
            if not (self.wheel_obs_window and self.wheel_obs_window.isVisible()):
                self.btn_wheel_obs.setText(" 開啟轉盤浮窗 (OBS)" if is_zh else " Open Wheel (OBS)")
        self.btn_chat_settings.setText(" 設定" if is_zh else " Settings")
        if not (self.live_chat_window and self.live_chat_window.isVisible()):
            self.btn_chat_obs.setText(" 開啟浮窗" if is_zh else " Open OBS")
        if not (self.monitor_chat_window and self.monitor_chat_window.isVisible()):
            self.btn_monitor_chat.setText(" 監看" if is_zh else " Monitor")

        self.audience_search_input.setPlaceholderText(
            "搜尋觀眾名稱或備註..." if is_zh else "Search viewer name or remark..."
        )
        self.audience_table.setHorizontalHeaderLabels(
            ["", "觀眾名稱 / 備註", "30天看台率", "初次見面"]
            if is_zh
            else ["", "Viewer / Remark", "30d Rate", "First Seen"]
        )

        self.btn_back_home.setText(" 返回" if is_zh else " Back")
        slot_name = self.get_active_profile().get("name", "")
        self.lbl_editing_slot.setText(f"編輯中存檔：{slot_name}" if is_zh else f"Editing: {slot_name}")
        self.btn_fake.setText(" 注入測試" if is_zh else " Inject Test")
        self.lbl_editor_tpl_title.setText("事件文案與測試" if is_zh else "Event Templates & Test")
        if hasattr(self, "lbl_tpl_title_field"):
            self.lbl_tpl_title_field.setText("卡片標題" if is_zh else "Card Title")
        if hasattr(self, "lbl_tpl_body_field"):
            self.lbl_tpl_body_field.setText("內文範本" if is_zh else "Message Template")
        if hasattr(self, "tpl_type_combo"):
            self.tpl_type_combo.blockSignals(True)
            for i, spec in enumerate(EVENT_TEMPLATE_SPECS):
                if i < self.tpl_type_combo.count():
                    self.tpl_type_combo.setItemText(i, spec["label_zh"] if is_zh else spec["label_en"])
            self.tpl_type_combo.blockSignals(False)
            self._refresh_tpl_scope_ui()
        self.lbl_sub_hint.setText(t["tpl_hint"])
        self.btn_open_appearance.setText(" 外觀與座標" if is_zh else " Appearance")
        self.btn_open_high_tier.setText(" 大額與貼紙" if is_zh else " High-Tier")
        self.btn_refresh_all_cards.setText(" 套用至全部卡片" if is_zh else " Apply to All Cards")
        self.lbl_editor_prev_title.setText("即時預覽畫布" if is_zh else "Live Preview Stage")
        self.lbl_editor_card_list_title.setText("目前畫面卡片清單" if is_zh else "Active Card Queue")
        self.edit_card_title.setPlaceholderText(t["card_title_placeholder"])
        self.btn_change_avatar.setText(" 更換此卡片頭像" if is_zh else " Change Card Avatar")
        self.btn_add_card.setText(" 新增" if is_zh else " Add")
        self.btn_del_card.setText(" 刪除" if is_zh else " Delete")
        self.btn_clear_all.setText(" 清空" if is_zh else " Clear")
        self.editor_tabs.setTabText(0, " 測試與範本" if is_zh else " Test & Templates")
        self.editor_tabs.setTabText(1, " 動畫與音效" if is_zh else " Alerts & Audio")

    # ==========================================
    # 輸入框記憶回調
    # ==========================================
    def on_yt_input_changed(self) -> None:
        raw_text = self.yt_input.text()
        decoded_text = urllib.parse.unquote(raw_text)
        if raw_text != decoded_text:
            self.yt_input.blockSignals(True)
            self.yt_input.setText(decoded_text)
            self.yt_input.blockSignals(False)
        self.saved_yt_input = decoded_text.strip()
        self.save_config()

    def on_twitch_input_changed(self) -> None:
        self.saved_twitch_input = self.twitch_input.text().strip()
        self.save_config()

    def on_ecpay_input_changed(self) -> None:
        self.saved_ecpay_url = self.ecpay_input.text().strip()
        self.save_config()

    def on_hivebee_input_changed(self) -> None:
        self.saved_hivebee_url = self.hivebee_input.text().strip()
        self.save_config()

    def on_bmac_input_changed(self) -> None:
        self.saved_bmac_token = self.bmac_input.text().strip()
        self.save_config()

    # ==========================================
    # 全工具一鍵切換主題（同步套用 7 大 OBS 工具）與新手導覽精靈
    # ==========================================
    @staticmethod
    def _make_theme_swatch_icon(bg_hex: str, acc_hex: str, bd_hex: str) -> QIcon:
        pix = QPixmap(18, 18)
        pix.fill(Qt.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(QPen(QColor(bd_hex), 1.2))
        p.setBrush(QColor(bg_hex))
        p.drawRect(1, 1, 15, 15)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(acc_hex))
        p.drawRect(10, 10, 6, 6)
        p.end()
        return QIcon(pix)

    def _build_global_theme_card(self, compact: bool = False) -> QFrame:
        card = make_card_frame()
        cv = QVBoxLayout(card)
        pad = 14 if compact else 16
        cv.setContentsMargins(pad, pad, pad, pad)
        cv.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(8)
        ico = QLabel()
        ico.setPixmap(get_duotone_pixmap("palette", 17, "blue"))
        lbl_t = QLabel("全工具一鍵切換主題")
        lbl_t.setStyleSheet(f"color: {TEXT_PRIMARY}; font-weight: bold; font-size: 14px;")
        lbl_tag = QLabel("全域同步")
        lbl_tag.setStyleSheet(
            f"color: {ACCENT_CYAN}; background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; "
            "border-radius: 0px; padding: 1px 7px; font-size: 11px; font-weight: bold;"
        )
        head.addWidget(ico)
        head.addWidget(lbl_t)
        head.addWidget(lbl_tag)
        head.addStretch()
        cv.addLayout(head)

        grid = QGridLayout()
        grid.setSpacing(8)
        metas = get_global_theme_metas()
        btn_group = []
        for i, meta in enumerate(metas):
            btn = QPushButton(" " + meta["short_name"])
            btn.setIcon(self._make_theme_swatch_icon(meta["bg"], meta["accent"], meta["border"]))
            btn.setIconSize(QSize(16, 16))
            btn.setFixedHeight(34 if compact else 36)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setProperty("theme_idx", meta["index"])
            btn.clicked.connect(lambda _checked=False, ti=meta["index"]: self.apply_global_theme(ti))
            grid.addWidget(btn, i // 2, i % 2)
            btn_group.append(btn)
        self._global_theme_btn_groups.append(btn_group)
        cv.addLayout(grid)

        hint = QLabel("點擊立即套用至 SC 卡片、聊天室、進度條、關鍵字、互動、簽到、轉盤、監看室與歌單（保留歌回字幕設定）")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px;")
        cv.addWidget(hint)

        self._refresh_global_theme_buttons()
        return card

    def _refresh_global_theme_buttons(self) -> None:
        cur = int(getattr(self, "active_global_theme_idx", 0))
        for group in getattr(self, "_global_theme_btn_groups", []):
            for btn in group:
                try:
                    is_sel = int(btn.property("theme_idx")) == cur
                    if is_sel:
                        qss = (
                            f"QPushButton {{ background-color: {BG_ELEVATED}; color: {TEXT_PRIMARY}; "
                            f"border: 1.5px solid {ACCENT_BLUE}; border-radius: 0px; font-weight: bold; "
                            "text-align: left; padding: 4px 10px; font-size: 12px; }"
                        )
                    else:
                        qss = (
                            f"QPushButton {{ background-color: {BG_CRUST}; color: {TEXT_SUB}; "
                            f"border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; "
                            "text-align: left; padding: 4px 10px; font-size: 12px; } "
                            f"QPushButton:hover {{ border-color: {ACCENT_BLUE}; color: {TEXT_PRIMARY}; }}"
                        )
                    btn.setProperty("_ytsc_dark_qss", qss)
                    btn.setStyleSheet(remap_stylesheet_for_theme(qss))
                except RuntimeError:
                    pass

    def apply_global_theme(self, theme_idx: int, show_toast: bool = True) -> None:
        """一鍵將 6 套藝廊畫冊主題同步套用至全部 7 大 OBS 工具，並即時更新已開啟的懸浮視窗。"""
        metas = get_global_theme_metas()
        if not metas:
            return
        safe_idx = max(0, min(int(theme_idx), len(metas) - 1))
        meta = metas[safe_idx]
        self.active_global_theme_idx = safe_idx
        prof = self.get_active_profile()

        # 1. SC 瀑布流卡片
        sc_data = get_preset_data_by_index("sc_card", safe_idx)
        for k, v in sc_data.items():
            if k == "sticker_path":
                continue
            prof[k] = copy.deepcopy(v)
        if "accent_color" in sc_data:
            prof["high_title_color"] = sc_data["accent_color"]
        if "body_color" in sc_data:
            prof["high_body_color"] = sc_data["body_color"]
        CardRenderer.clear_card_cache()
        if hasattr(self, "_sync_cards_backgrounds"):
            self._sync_cards_backgrounds()
        if self.appearance_window is not None:
            try:
                self.appearance_window._apply_style_preset(sc_data)
            except Exception:
                pass

        # 2. 目標進度條
        pb_data = get_preset_data_by_index("progress_bar", safe_idx)
        pbs = prof.get("progress_bars")
        if isinstance(pbs, list):
            for pb in pbs:
                if isinstance(pb, dict):
                    pb.update(copy.deepcopy(pb_data))
        if self.pb_window is not None:
            try:
                self.pb_window.update()
            except Exception:
                pass
        if self.pb_settings_window is not None:
            try:
                self.pb_settings_window.refresh_list()
            except Exception:
                pass

        # 3. 關鍵字計數
        kw_data = get_preset_data_by_index("keyword_counter", safe_idx)
        for kw in get_kw_list(self):
            if isinstance(kw, dict):
                kw.update(copy.deepcopy(kw_data))
        if self.kw_window is not None:
            try:
                self.kw_window.refresh_display()
            except Exception:
                pass
        if self.kw_settings_window is not None:
            try:
                self.kw_settings_window.load_kw_into_ui()
            except Exception:
                pass

        # 4. OBS 即時聊天室
        chat_data = get_preset_data_by_index("live_chat", safe_idx)
        for st_item in get_chat_style_list(self):
            if isinstance(st_item, dict):
                st_item.update(copy.deepcopy(chat_data))
        if self.live_chat_window is not None:
            try:
                self.live_chat_window.update()
            except Exception:
                pass
        if self.live_chat_settings_window is not None:
            try:
                self.live_chat_settings_window.load_cfg_to_ui()
            except Exception:
                pass

        # 5. 實況主監看聊天室
        mon_data = get_preset_data_by_index("monitor_chat", safe_idx)
        prof["monitor_chat_style"] = copy.deepcopy(mon_data)
        if self.monitor_chat_window is not None:
            try:
                self.monitor_chat_window._apply_style_preset(mon_data)
            except Exception:
                pass

        # 6. 互動工具（抽獎 / 即時投票）
        inter_data = get_preset_data_by_index("interactive_tool", safe_idx)
        ist = get_interactive_style(self)
        if isinstance(ist, dict):
            ist.update(copy.deepcopy(inter_data))
        if self.interactive_obs_window is not None:
            try:
                self.interactive_obs_window.update()
            except Exception:
                pass

        # 7. 歌回歌單視窗（同步藝廊紙卡配色與字體，同時保留使用者客製好的透明歌詞設定）
        kara_data = get_preset_data_by_index("karaoke_overlay", safe_idx)
        kcfg = get_karaoke_cfg(self)
        for k, v in kara_data.items():
            if k.startswith("setlist_"):
                kcfg[k] = copy.deepcopy(v)
        if getattr(self, "page_karaoke", None) is not None:
            try:
                self.page_karaoke._sync_overlay_style_controls()
                if self.page_karaoke.obs_setlist_win:
                    self.page_karaoke.obs_setlist_win.update()
            except Exception:
                pass

        # 8. 直播簽到通知／簽到板懸浮窗
        chk_data = get_preset_data_by_index("checkin_overlay", safe_idx)
        chk_cfg = get_checkin_cfg(self)
        if isinstance(chk_cfg, dict) and chk_data:
            chk_cfg.update(copy.deepcopy(chk_data))
            if getattr(self, "checkin_engine", None) is not None:
                self.checkin_engine.config_changed.emit()

        # 9. 幸運轉盤與連抽懸浮窗（完整同步藝廊紙面底色、細框、文字、強調色與版型，保留使用者自訂獎項與配色）
        if getattr(self, "wheel_engine", None) is not None and isinstance(chk_data, dict):
            wcfg = self.wheel_engine.cfg()
            for k in ("frame_style", "bg_color", "border_color", "accent_color", "text_color", "muted_color", "font_family"):
                if chk_data.get(k):
                    wcfg[k] = chk_data[k]
            if chk_data.get("border_color"):
                wcfg["rim_color"] = chk_data["border_color"]
            if chk_data.get("milestone_color"):
                wcfg["pointer_color"] = chk_data["milestone_color"]
            self.wheel_engine.config_changed.emit()

        # 10~15. 互動 OBS 工具同步藝廊紙卡配色與字體
        if isinstance(chk_data, dict):
            _sync_keys = ("frame_style", "bg_color", "border_color", "accent_color", "text_color", "muted_color", "font_family")
            for _eng_attr in (
                "vibe_engine",
                "terrarium_engine",
                "lightstick_engine",
                "time_capsule_engine",
                "postcard_engine",
                "fortune_engine",
            ):
                _eng = getattr(self, _eng_attr, None)
                if _eng is not None:
                    _ecfg = _eng.cfg()
                    for k in _sync_keys:
                        if chk_data.get(k):
                            _ecfg[k] = chk_data[k]
                    _eng.config_changed.emit()

        self._refresh_global_theme_buttons()
        self.save_config()
        self.refresh_all_previews()
        if self.obs_window is not None:
            try:
                self.obs_window.update()
            except Exception:
                pass
        if show_toast:
            self.show_toast(f"✨ 全工具主題已同步切換為：{meta['short_name']}")

    def _maybe_open_first_run_wizard(self) -> None:
        if not self.onboarding_done and self.isVisible():
            self.open_quick_start_wizard(first_run=True)

    def open_quick_start_wizard(self, first_run: bool = False) -> None:
        """以非獨佔模式開啟快速設定精靈與 OBS 小抄（避免與置頂 OBS 透明懸浮視窗產生滑鼠互鎖）。"""
        from onboarding_dialog import QuickStartWizardDialog
        existing = getattr(self, "_wizard_dialog", None)
        if existing is not None:
            try:
                if existing.isVisible():
                    existing.raise_()
                    existing.activateWindow()
                    return
            except RuntimeError:
                self._wizard_dialog = None
        dlg = QuickStartWizardDialog(self, first_run=first_run)
        dlg.setModal(False)
        dlg.setWindowModality(Qt.NonModal)
        dlg.setAttribute(Qt.WA_DeleteOnClose, True)

        def _on_wizard_closed(*_args):
            self._wizard_dialog = None
            if not self.onboarding_done:
                self.onboarding_done = True
                self.save_config()

        dlg.finished.connect(_on_wizard_closed)
        self._wizard_dialog = dlg
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    # ==========================================
    # 頁面切換、預覽與滾動模式
    # ==========================================
    def get_mode_button_text(self) -> str:
        mode = self.get_active_profile().get("scroll_mode", "horizontal")
        t = TRANSLATIONS[self.current_lang]
        return t["scroll_vertical"] if mode == "vertical" else t["scroll_horizontal"]

    def toggle_scroll_mode(self) -> None:
        cfg = self.get_active_profile()
        cfg["scroll_mode"] = "horizontal" if cfg.get("scroll_mode", "horizontal") == "vertical" else "vertical"
        self.btn_toggle_mode.setText(self.get_mode_button_text())
        self.save_config()
        self.refresh_all_previews()
        self.show_toast(self.get_text("mode_switched_toast").format(mode=self.btn_toggle_mode.text()))

    def on_mode_changed(self, idx: int) -> None:
        self.get_active_profile()["scroll_mode"] = "vertical" if idx == 0 else "horizontal"
        self.btn_toggle_mode.setText(self.get_mode_button_text())
        self.save_config()
        self.refresh_all_previews()

    def go_to_home_page(self) -> None:
        self.stack.setCurrentIndex(0)
        self.refresh_all_previews()

    def go_to_editor_page(self) -> None:
        self.stack.setCurrentIndex(1)
        self.load_profile_into_editor_ui()
        self.refresh_all_previews()

    def apply_current_profile_to_obs(self) -> None:
        self.reapply_settings_to_all_cards()
        if self.obs_window:
            cfg = self.get_active_profile()
            self.obs_window.resize(cfg.get("out_width", 480), cfg.get("out_height", 700))
            self.obs_window.update()
        self.show_toast(self.get_text("applied_toast").format(name=self.get_active_profile()["name"]))

    def toggle_obs_window(self) -> None:
        if self.obs_window and self.obs_window.isVisible():
            self._save_window_pos("obs_waterfall", self.obs_window)
            self.obs_window.close()
        else:
            self.obs_window = OBSWaterfallWindow(self)
            self._restore_window_pos("obs_waterfall", self.obs_window)
            self.obs_window.show()
            self.update_obs_button_state(True)
            self.show_toast(f"已開啟浮窗｜OBS 視窗擷取請選：{self.obs_window.windowTitle()}")

    def update_obs_button_state(self, is_open: bool) -> None:
        is_zh = self.current_lang == "zh"
        if is_open:
            self.btn_toggle_overlay.setText(" 關閉 SC 瀑布懸浮視窗" if is_zh else " Close SC Waterfall")
            self.btn_toggle_overlay.setIcon(get_duotone_icon("stop", 16, "rose"))
        else:
            self.btn_toggle_overlay.setText(" 開啟 SC 瀑布懸浮視窗" if is_zh else " Open SC Waterfall")
            self.btn_toggle_overlay.setIcon(get_duotone_icon("play", 16, "green"))
        self.btn_toggle_overlay.setStyleSheet(STOP_BTN_STYLE if is_open else SUCCESS_BTN_STYLE)

    def refresh_all_previews(self) -> None:
        from card_renderer import CardRenderer

        CardRenderer.clear_card_cache()
        for canvas in (
            getattr(self, "home_preview_std", None),
            getattr(self, "home_preview_high", None),
            getattr(self, "preview_canvas", None),
            self.dialog_preview_canvas,
        ):
            if canvas is not None:
                try:
                    canvas.update_size()
                    canvas.update()
                except RuntimeError:
                    pass
        if self.obs_window:
            self.obs_window.update()

    # ==========================================
    # 外觀設定工作室 & 設定連動（無懸空參考）
    # ==========================================
    def open_appearance_window(self, tab_idx: int = 0) -> None:
        if self.appearance_window is None or not self.appearance_window.isVisible():
            self.appearance_window = AppearanceSettingsDialog(self, initial_tab=tab_idx)
            self.refresh_bg_list_widget()
            self.refresh_sticker_list()
            self.appearance_window.show()
        else:
            self.appearance_window.tabs.setCurrentIndex(tab_idx)
            self.appearance_window.raise_()
            self.appearance_window.activateWindow()

    def open_high_tier_window(self) -> None:
        self.open_appearance_window(tab_idx=3)

    def _get_current_tpl_spec(self) -> dict:
        idx = self.tpl_type_combo.currentIndex() if hasattr(self, "tpl_type_combo") else 0
        return EVENT_TEMPLATE_SPECS[idx] if 0 <= idx < len(EVENT_TEMPLATE_SPECS) else EVENT_TEMPLATE_SPECS[0]

    def _get_current_tpl_key(self) -> str:
        return self._get_current_tpl_spec()["key"]

    def _refresh_tpl_scope_ui(self) -> None:
        spec = self._get_current_tpl_spec()
        is_zh = self.current_lang == "zh"
        if hasattr(self, "lbl_tpl_scope_badge"):
            scope_txt = spec["scope_zh"] if is_zh else spec["scope_en"]
            if spec.get("event_type") == "raid":
                accent, bg = "#8fd4ae", "rgba(143, 212, 174, 24)"
            elif spec.get("isolated"):
                accent, bg = ACCENT_CYAN, "rgba(137, 220, 235, 22)"
            elif spec.get("is_high"):
                accent, bg = ACCENT_YELLOW, "rgba(249, 226, 175, 22)"
            else:
                accent, bg = ACCENT_BLUE, "rgba(122, 162, 247, 22)"
            self.lbl_tpl_scope_badge.setText(f"● {scope_txt}")
            self.lbl_tpl_scope_badge.setStyleSheet(
                f"font-size: 11px; font-weight: bold; color: {accent}; "
                f"background-color: {bg}; border: 1px solid {BORDER_SUBTLE}; padding: 4px 8px;"
            )
        if hasattr(self, "tpl_var_buttons"):
            allowed = set(spec.get("vars", ()))
            for tok, btn in self.tpl_var_buttons.items():
                btn.setVisible(tok in allowed)
        self._update_preview_stage_hint()

    def _update_preview_stage_hint(self) -> None:
        if not hasattr(self, "lbl_drag_hint"):
            return
        is_zh = self.current_lang == "zh"
        if getattr(self, "_preview_template_mode", False):
            spec = self._get_current_tpl_spec()
            lbl = spec["label_zh"] if is_zh else spec["label_en"]
            self.lbl_drag_hint.setText(
                f"範本即時預覽：{lbl}" if is_zh else f"Live Template Preview: {lbl}"
            )
            self.lbl_drag_hint.setStyleSheet(
                f"font-size: 11px; font-weight: bold; color: {ACCENT_CYAN}; background-color: {BG_CRUST}; "
                f"border: 1px solid {ACCENT_CYAN}; border-radius: 0px; padding: 2px 8px;"
            )
        else:
            self.lbl_drag_hint.setText(
                "拖曳調整座標 · 雙擊重設" if is_zh else "Drag to reposition · Double-click reset"
            )
            self.lbl_drag_hint.setStyleSheet(
                f"font-size: 11px; color: {TEXT_MUTED}; background-color: {BG_CRUST}; "
                f"border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; padding: 2px 8px;"
            )

    def build_preview_card_for_current_template(self, avatar_to_use: str) -> dict:
        """依據目前「事件文案與測試」選取的事件類型，即時組出所見即所得預覽卡片。"""
        cfg = self.get_active_profile()
        spec = self._get_current_tpl_spec()
        is_zh = self.current_lang == "zh"
        key = spec["key"]
        ev_type = spec["event_type"]
        is_high = bool(spec.get("is_high", False))
        bg_list = cfg.get("bg_list", [])
        std_bg = bg_list[0] if bg_list else ""
        bg_path = (cfg.get("high_bg_path", "") or std_bg) if is_high else std_bg
        default_tpl = cfg.get("template", self.get_text("default_tpl"))
        tpl = cfg.get(key, default_tpl)

        if ev_type == "raid":
            name = "友台實況主" if is_zh else "Friendly Streamer"
            msg = f"「{name}」帶著 128 位觀眾降落直播間！" if is_zh else f"{name} raided with 128 viewers!"
            text = tpl.replace("{name}", name).replace("{msg}", msg)
        elif ev_type == "milestone":
            name = "老粉觀眾" if is_zh else "Loyal Member"
            t_txt = ("已訂閱 6 個月" if spec["source"] == "Twitch" else "已成為會員 12 個月") if is_zh else "Member for 12 months"
            msg = "繼續支持頻道！" if is_zh else "Happy to support the channel!"
            text = tpl.replace("{name}", name).replace("{time}", t_txt).replace("{msg}", msg)
        elif ev_type == "gift":
            name = "熱情觀眾" if is_zh else "Generous Viewer"
            cnt = "10" if spec["source"] == "Twitch" else "5"
            text = tpl.replace("{name}", name).replace("{amount}", cnt)
        else:
            name = "觀眾名稱" if is_zh else "Sponsor Name"
            amt_map = {
                "high_template": "5,000 TWD",
                "twitch_template": "500 小奇點" if is_zh else "500 Bits",
                "ecpay_template": "300 TWD",
                "hivebee_template": "500 TWD",
                "bmac_template": "15 USD",
            }
            amt = amt_map.get(key, "150 TWD")
            msg = "感謝今天的直播，辛苦了！" if is_zh else "Thank you for the great stream!"
            text = tpl.replace("{name}", name).replace("{amount}", amt).replace("{msg}", msg)

        return {
            "title": cfg.get(spec["title_key"], spec["default_title"]),
            "name": name,
            "text": text,
            "avatar": avatar_to_use,
            "bg_path": bg_path,
            "is_high_tier": is_high,
            "event_type": ev_type,
        }

    def on_tpl_type_changed(self, _idx: int, activate_preview: bool = True) -> None:
        cfg = self.get_active_profile()
        spec = self._get_current_tpl_spec()
        key = spec["key"]
        title_key = spec["title_key"]
        default_val = cfg.get("template", self.get_text("default_tpl"))
        if hasattr(self, "tpl_title_input"):
            self.tpl_title_input.blockSignals(True)
            self.tpl_title_input.setText(cfg.get(title_key, spec["default_title"]))
            self.tpl_title_input.blockSignals(False)
        self.tpl_input.blockSignals(True)
        self.tpl_input.setPlainText(cfg.get(key, default_val))
        self.tpl_input.blockSignals(False)
        if activate_preview:
            self._preview_template_mode = True
        self._refresh_tpl_scope_ui()
        if activate_preview:
            self.refresh_all_previews()

    def _insert_tpl_var(self, token: str) -> None:
        if not hasattr(self, "tpl_input"):
            return
        cursor = self.tpl_input.textCursor()
        cursor.insertText(token)
        self.tpl_input.setTextCursor(cursor)
        self.tpl_input.setFocus()

    def on_tpl_title_edited(self) -> None:
        cfg = self.get_active_profile()
        spec = self._get_current_tpl_spec()
        title_key = spec["title_key"]
        cfg[title_key] = self.tpl_title_input.text()

        dlg = self.appearance_window
        if dlg and dlg.isVisible():
            title_map = {
                "title": getattr(dlg, "title_input", None),
                "high_title": getattr(dlg, "high_title_input", None),
                "raid_title": getattr(dlg, "raid_title_input", None),
            }
            target_edit = title_map.get(title_key)
            if target_edit is not None:
                target_edit.blockSignals(True)
                target_edit.setText(cfg[title_key])
                target_edit.blockSignals(False)

        self._preview_template_mode = True
        self._update_preview_stage_hint()
        self.save_config()
        self.refresh_all_previews()

    def on_tpl_text_edited(self) -> None:
        cfg = self.get_active_profile()
        key = self._get_current_tpl_key()
        cfg[key] = self.tpl_input.toPlainText()

        dlg = self.appearance_window
        if dlg and dlg.isVisible():
            mapping = {
                "high_template": getattr(dlg, "high_tpl_input", None),
                "milestone_template": getattr(dlg, "ms_tpl_input", None),
                "gift_template": getattr(dlg, "gift_tpl_input", None),
                "raid_template": getattr(dlg, "raid_tpl_input", None),
            }
            target_edit = mapping.get(key)
            if target_edit is not None:
                target_edit.blockSignals(True)
                target_edit.setPlainText(cfg[key])
                target_edit.blockSignals(False)

        self._preview_template_mode = True
        self._update_preview_stage_hint()
        self.save_config()
        self.refresh_all_previews()

    def load_profile_into_editor_ui(self) -> None:
        cfg = self.get_active_profile()
        self.on_tpl_type_changed(self.tpl_type_combo.currentIndex(), activate_preview=False)
        self.refresh_bg_list_widget()
        self.refresh_sticker_list()
        self.refresh_list_widget()

        raw_dur = cfg.get("alert_duration", 4000)
        dur_sec = max(1, int(raw_dur // 1000)) if raw_dur >= 100 else max(1, int(raw_dur))
        self.alert_duration_ctrl.setValue(dur_sec)
        self.alert_fade_in_ctrl.setValue(cfg.get("alert_fade_in", 500))
        self.alert_fade_out_ctrl.setValue(cfg.get("alert_fade_out", 500))
        self.alert_font_size_ctrl.setValue(cfg.get("alert_font_size", 36))
        self.alert_volume_ctrl.setValue(cfg.get("alert_volume", 100))

        self._apply_color_swatch_btn(self.btn_alert_name_color, cfg.get("alert_name_color", "#ffeb3b"))
        self._apply_color_swatch_btn(self.btn_alert_font_color, cfg.get("alert_font_color", "#ffffff"))
        self._apply_color_swatch_btn(self.btn_alert_shadow_color, cfg.get("alert_shadow_color", "#000000"))

        for w, val in (
            (self.alert_shadow_check, cfg.get("alert_enable_shadow", True)),
            (self.alert_shadow_x_spin, cfg.get("alert_shadow_x", 2)),
            (self.alert_shadow_y_spin, cfg.get("alert_shadow_y", 2)),
        ):
            w.blockSignals(True)
            if isinstance(w, QCheckBox):
                w.setChecked(val)
            else:
                w.setValue(val)
            w.blockSignals(False)

        self.refresh_alert_list()

    def update_settings(self) -> None:
        cfg = self.get_active_profile()

        # 動畫設定（位於編輯頁）
        cfg["alert_duration"] = self.alert_duration_ctrl.value() * 1000
        cfg["alert_fade_in"] = self.alert_fade_in_ctrl.value()
        cfg["alert_fade_out"] = self.alert_fade_out_ctrl.value()
        cfg["alert_font_size"] = self.alert_font_size_ctrl.value()
        cfg["alert_volume"] = self.alert_volume_ctrl.value()
        cfg["alert_enable_shadow"] = self.alert_shadow_check.isChecked()
        cfg["alert_shadow_x"] = self.alert_shadow_x_spin.value()
        cfg["alert_shadow_y"] = self.alert_shadow_y_spin.value()

        # 外觀設定視窗（只在開啟時讀取）
        dlg = self.appearance_window
        if dlg and dlg.isVisible():
            cfg["title"] = dlg.title_input.text()
            cfg["font_family"] = dlg.font_combo.currentText()
            cfg["title_size"] = dlg.title_size_spin.value()
            cfg["body_size"] = dlg.body_size_spin.value()
            cfg["enable_gradient"] = dlg.gradient_check.isChecked()
            cfg["enable_shadow"] = dlg.shadow_check.isChecked()
            cfg["shadow_alpha"] = dlg.shadow_alpha_spin.value()
            cfg["shadow_offset_x"] = dlg.shadow_x_spin.value()
            cfg["shadow_offset_y"] = dlg.shadow_y_spin.value()
            cfg["auto_wrap"] = dlg.wrap_check.isChecked()
            cfg["white_bg_opacity"] = dlg.white_opacity_ctrl.value()
            cfg["bg_opacity"] = dlg.img_opacity_ctrl.value()

            cfg["title_x"] = dlg.title_x_ctrl.value()
            cfg["title_y"] = dlg.title_y_ctrl.value()
            cfg["title_center"] = dlg.title_center_check.isChecked()
            cfg["body_x"] = dlg.body_x_ctrl.value()
            cfg["body_y"] = dlg.body_y_ctrl.value()
            cfg["body_w"] = dlg.body_w_ctrl.value()
            cfg["body_h"] = dlg.body_h_ctrl.value()
            cfg["avatar_x"] = dlg.avatar_x_ctrl.value()
            cfg["avatar_y"] = dlg.avatar_y_ctrl.value()
            cfg["avatar_size"] = dlg.avatar_size_ctrl.value()

            cfg["card_width"] = dlg.card_w_ctrl.value()
            cfg["card_height"] = dlg.card_height_ctrl.value()
            cfg["corner_radius"] = dlg.corner_radius_ctrl.value()
            cfg["card_gap"] = dlg.card_gap_ctrl.value()
            cfg["sticky_latest"] = dlg.sticky_check.isChecked()
            cfg["scroll_trigger"] = dlg.trigger_ctrl.value()
            cfg["scroll_speed"] = dlg.speed_ctrl.value()

            cfg["use_default_avatar"] = dlg.use_default_avatar_check.isChecked()
            cfg["default_avatar_path"] = dlg.default_avatar_input.text().strip()

            cfg["high_threshold"] = dlg.high_threshold_spin.value()
            cfg["high_title"] = dlg.high_title_input.text()
            cfg["high_title_size"] = dlg.high_title_size_spin.value()
            cfg["high_body_size"] = dlg.high_body_size_spin.value()
            cfg["high_bg_path"] = dlg.high_bg_input.text().strip()
            cfg["high_enable_gradient"] = dlg.high_gradient_check.isChecked()
            cfg["high_template"] = dlg.high_tpl_input.toPlainText()
            cfg["milestone_template"] = dlg.ms_tpl_input.toPlainText()
            cfg["gift_template"] = dlg.gift_tpl_input.toPlainText()
            if hasattr(dlg, "raid_title_input"):
                cfg["raid_title"] = dlg.raid_title_input.text()
            if hasattr(dlg, "raid_tpl_input"):
                cfg["raid_template"] = dlg.raid_tpl_input.toPlainText()

            # 若編輯頁正好選中相同範本或標題，順便同步顯示
            cur_spec = self._get_current_tpl_spec()
            cur_key = cur_spec["key"]
            cur_title_key = cur_spec["title_key"]
            if hasattr(self, "tpl_title_input") and cur_title_key in ("title", "high_title", "raid_title"):
                self.tpl_title_input.blockSignals(True)
                self.tpl_title_input.setText(cfg.get(cur_title_key, cur_spec["default_title"]))
                self.tpl_title_input.blockSignals(False)
            if cur_key in ("high_template", "milestone_template", "gift_template", "raid_template"):
                self.tpl_input.blockSignals(True)
                self.tpl_input.setPlainText(cfg[cur_key])
                self.tpl_input.blockSignals(False)

        self.save_config()
        self.refresh_all_previews()

    def sync_sliders_from_config(self) -> None:
        dlg = self.appearance_window
        if not (dlg and dlg.isVisible()):
            return
        cfg = self.get_active_profile()
        dlg.title_x_ctrl.setValue(cfg.get("title_x", 169))
        dlg.title_y_ctrl.setValue(cfg.get("title_y", 11))
        dlg.body_x_ctrl.setValue(cfg.get("body_x", 140))
        dlg.body_y_ctrl.setValue(cfg.get("body_y", 54))
        dlg.body_h_ctrl.setValue(cfg.get("body_h", 99))
        dlg.avatar_x_ctrl.setValue(cfg.get("avatar_x", 33))
        dlg.avatar_y_ctrl.setValue(cfg.get("avatar_y", 53))

    def select_sticker_row_safe(self, row: int) -> None:
        dlg = self.appearance_window
        if dlg and dlg.isVisible():
            dlg.sticker_list_widget.setCurrentRow(row)

    def sync_sticker_sliders_safe(self, x: int, y: int) -> None:
        dlg = self.appearance_window
        if dlg and dlg.isVisible():
            dlg.st_x_ctrl.setValue(x)
            dlg.st_y_ctrl.setValue(y)

    def _pick_profile_color(self, key: str, default_hex: str, dialog_title: str, btn_attr: str) -> None:
        cfg = self.get_active_profile()
        c = QColorDialog.getColor(QColor(cfg.get(key, default_hex)), self, dialog_title)
        if c.isValid():
            cfg[key] = c.name()
            dlg = self.appearance_window
            if dlg and dlg.isVisible() and hasattr(dlg, btn_attr):
                getattr(dlg, btn_attr).setStyleSheet(f"background-color: {c.name()};")
            self.update_settings()

    def pick_title_color(self) -> None:
        self._pick_profile_color("title_color", "#99e5ff", "選擇標題單色", "btn_title_color")

    def pick_body_color(self) -> None:
        self._pick_profile_color("body_color", "#7c68ee", "選擇內文單色", "btn_body_color")

    def pick_shadow_color(self) -> None:
        self._pick_profile_color("shadow_color", "#000000", "選擇文字陰影顏色", "btn_shadow_color")

    def pick_high_title_color(self) -> None:
        self._pick_profile_color("high_title_color", "#ffd23f", "選擇大額標題色", "btn_high_title_color")

    def pick_high_body_color(self) -> None:
        self._pick_profile_color("high_body_color", "#ff5376", "選擇大額內文色", "btn_high_body_color")

    def on_title_gradient_changed(self, stops: list) -> None:
        self.get_active_profile()["title_gradient_stops"] = stops
        self.update_settings()

    def on_body_gradient_changed(self, stops: list) -> None:
        self.get_active_profile()["body_gradient_stops"] = stops
        self.update_settings()

    def on_high_title_gradient_changed(self, stops: list) -> None:
        self.get_active_profile()["high_title_gradient_stops"] = stops
        self.update_settings()

    def on_high_body_gradient_changed(self, stops: list) -> None:
        self.get_active_profile()["high_body_gradient_stops"] = stops
        self.update_settings()

    # ==========================================
    # 背景 / 頭像 / 貼紙管理 (位於 AppearanceSettingsDialog)
    # ==========================================
    def choose_default_avatar_file(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "選擇預設頭像圖檔", "", "Images (*.png *.jpg *.jpeg *.webp)")
        if p and self.appearance_window and self.appearance_window.isVisible():
            self.appearance_window.default_avatar_input.setText(p.replace("\\", "/"))
            self.update_settings()

    def refresh_bg_list_widget(self) -> None:
        dlg = self.appearance_window
        if not (dlg and dlg.isVisible()):
            return
        dlg.bg_list_widget.clear()
        for p in self.get_active_profile().get("bg_list", []):
            dlg.bg_list_widget.addItem(os.path.basename(p))

    def _sync_cards_backgrounds(self) -> None:
        """同步現有瀑布流卡片的 bg_path，避免移除／清空背景後舊背景仍殘留在畫面上。"""
        cfg = self.get_active_profile()
        bg_list = list(cfg.get("bg_list") or [])
        bg_set = set(bg_list)
        high_bg = (cfg.get("high_bg_path") or "").strip()
        for c in getattr(self, "cards", []):
            is_high = bool(c.get("is_high_tier", False)) or c.get("event_type") == "raid"
            cur_bg = (c.get("bg_path") or "").strip()
            if is_high:
                if high_bg:
                    c["bg_path"] = high_bg
                elif cur_bg not in bg_set:
                    c["bg_path"] = random.choice(bg_list) if bg_list else ""
            else:
                if cur_bg not in bg_set:
                    c["bg_path"] = random.choice(bg_list) if bg_list else ""

    def add_multiple_bgs(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "選擇背景圖片 (可多選)", "", "Images (*.png *.jpg *.jpeg *.webp)")
        if files:
            bgs = self.get_active_profile().setdefault("bg_list", [])
            for f in files:
                f_std = f.replace("\\", "/")
                if f_std not in bgs:
                    bgs.append(f_std)
            self._sync_cards_backgrounds()
            self.refresh_bg_list_widget()
            self.save_config()
            self.refresh_all_previews()

    def remove_selected_bg(self) -> None:
        dlg = self.appearance_window
        if not (dlg and dlg.isVisible()):
            return
        row = dlg.bg_list_widget.currentRow()
        bgs = self.get_active_profile().get("bg_list", [])
        if 0 <= row < len(bgs):
            bgs.pop(row)
            self._sync_cards_backgrounds()
            self.refresh_bg_list_widget()
            self.save_config()
            self.refresh_all_previews()

    def clear_all_bgs(self) -> None:
        cfg = self.get_active_profile()
        cfg["bg_list"] = []
        cfg["white_bg_opacity"] = 0
        cfg["frame_style"] = ""
        dlg = self.appearance_window
        if dlg and dlg.isVisible() and hasattr(dlg, "white_opacity_ctrl"):
            was_ref = getattr(self, "is_refreshing_ui", False)
            self.is_refreshing_ui = True
            try:
                dlg.white_opacity_ctrl.setValue(0)
            finally:
                self.is_refreshing_ui = was_ref
        self._sync_cards_backgrounds()
        self.refresh_bg_list_widget()
        self.save_config()
        self.refresh_all_previews()

    def refresh_sticker_list(self) -> None:
        dlg = self.appearance_window
        if not (dlg and dlg.isVisible()):
            return
        dlg.sticker_list_widget.blockSignals(True)
        curr = dlg.sticker_list_widget.currentRow()
        dlg.sticker_list_widget.clear()
        stickers = self.get_active_profile().get("stickers", [])
        for i, st in enumerate(stickers, 1):
            name = os.path.basename(st.get("path", "貼紙"))
            high_tag = " [High-Tier]" if st.get("only_high") else ""
            lock_tag = " [鎖定]" if st.get("locked") else ""
            dlg.sticker_list_widget.addItem(f"#{i} {name}{high_tag}{lock_tag}")
        dlg.sticker_list_widget.blockSignals(False)

        if stickers:
            target = min(curr if curr >= 0 else 0, len(stickers) - 1)
            dlg.sticker_list_widget.setCurrentRow(target)
            self.on_select_sticker(target)
        else:
            for ctrl in (dlg.st_x_ctrl, dlg.st_y_ctrl, dlg.st_size_ctrl, dlg.st_only_high_check, dlg.st_locked_check):
                ctrl.setEnabled(False)

    def on_select_sticker(self, row: int) -> None:
        dlg = self.appearance_window
        if not (dlg and dlg.isVisible()):
            return
        stickers = self.get_active_profile().get("stickers", [])
        if 0 <= row < len(stickers):
            st = stickers[row]
            is_locked = st.get("locked", False)
            dlg.st_x_ctrl.setEnabled(not is_locked)
            dlg.st_y_ctrl.setEnabled(not is_locked)
            dlg.st_size_ctrl.setEnabled(not is_locked)
            dlg.st_only_high_check.setEnabled(True)
            dlg.st_locked_check.setEnabled(True)

            dlg.st_x_ctrl.setValue(st.get("x", 320))
            dlg.st_y_ctrl.setValue(st.get("y", 10))
            dlg.st_size_ctrl.setValue(st.get("size", 96))
            dlg.st_only_high_check.blockSignals(True)
            dlg.st_only_high_check.setChecked(st.get("only_high", False))
            dlg.st_only_high_check.blockSignals(False)
            dlg.st_locked_check.blockSignals(True)
            dlg.st_locked_check.setChecked(is_locked)
            dlg.st_locked_check.blockSignals(False)

    def on_current_sticker_changed(self) -> None:
        dlg = self.appearance_window
        if not (dlg and dlg.isVisible()):
            return
        row = dlg.sticker_list_widget.currentRow()
        stickers = self.get_active_profile().get("stickers", [])
        if 0 <= row < len(stickers):
            is_locked = dlg.st_locked_check.isChecked()
            dlg.st_x_ctrl.setEnabled(not is_locked)
            dlg.st_y_ctrl.setEnabled(not is_locked)
            dlg.st_size_ctrl.setEnabled(not is_locked)
            if not is_locked:
                stickers[row]["x"] = dlg.st_x_ctrl.value()
                stickers[row]["y"] = dlg.st_y_ctrl.value()
                stickers[row]["size"] = dlg.st_size_ctrl.value()
            stickers[row]["only_high"] = dlg.st_only_high_check.isChecked()
            stickers[row]["locked"] = is_locked

            name = os.path.basename(stickers[row].get("path", "貼紙"))
            high_tag = " [High-Tier]" if stickers[row]["only_high"] else ""
            lock_tag = " [鎖定]" if is_locked else ""
            dlg.sticker_list_widget.item(row).setText(f"#{row+1} {name}{high_tag}{lock_tag}")
            self.save_config()
            self.refresh_all_previews()

    def add_sticker_dialog(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "選擇裝飾貼紙/貼圖 (可多選)", "", "Images (*.png *.webp)")
        if files:
            stickers = self.get_active_profile().setdefault("stickers", [])
            for f in files:
                stickers.append({"path": f.replace("\\", "/"), "x": 320, "y": 10, "size": 96, "only_high": False, "locked": False})
            self.save_config()
            self.refresh_sticker_list()
            self.refresh_all_previews()

    def delete_selected_sticker(self) -> None:
        dlg = self.appearance_window
        if not (dlg and dlg.isVisible()):
            return
        row = dlg.sticker_list_widget.currentRow()
        stickers = self.get_active_profile().get("stickers", [])
        if 0 <= row < len(stickers):
            stickers.pop(row)
            self.save_config()
            self.refresh_sticker_list()
            self.refresh_all_previews()

    def clear_all_stickers(self) -> None:
        self.get_active_profile()["stickers"] = []
        self.save_config()
        self.refresh_sticker_list()
        self.refresh_all_previews()

    # ==========================================
    # 透明動畫彈窗 (GIF + Alerts)
    # ==========================================
    def _apply_color_swatch_btn(self, btn: QPushButton, hex_color: str) -> None:
        """套用深色質感色票膠囊按鈕（左側圓角色點 + 乾淨文字，取代刺眼亮底）"""
        pix = QPixmap(14, 14)
        pix.fill(Qt.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(QPen(QColor(255, 255, 255, 70), 1.0))
        p.setBrush(QColor(hex_color))
        p.drawRoundedRect(1, 1, 12, 12, 4, 4)
        p.end()
        btn.setIcon(QIcon(pix))
        btn.setIconSize(QSize(14, 14))
        btn.setToolTip(f"目前色碼：{hex_color.upper()}")
        btn.setStyleSheet(
            f"QPushButton {{ background-color: {BG_CRUST}; color: {TEXT_PRIMARY}; "
            f"border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; font-size: 12px; font-weight: bold; padding: 0 8px; }}"
            f"QPushButton:hover {{ border-color: {ACCENT_BLUE}; background-color: {BG_MANTLE}; }}"
        )

    def _clear_alert_audio(self) -> None:
        self.alert_audio_input.clear()
        self.on_current_alert_changed()

    def _format_alert_item_text(self, idx: int, alert_item: dict) -> str:
        name = os.path.basename(alert_item.get("path", "未命名動畫"))
        tags = []
        if alert_item.get("audio"):
            tags.append("含音效")
        tags.append("僅大額" if alert_item.get("only_high") else "全域")
        return f"{idx:02d}  {name}   ·  {' · '.join(tags)}"

    def refresh_alert_list(self) -> None:
        self.alert_list_widget.blockSignals(True)
        curr = self.alert_list_widget.currentRow()
        self.alert_list_widget.clear()
        alerts = self.get_active_profile().get("alerts", [])
        for i, a in enumerate(alerts, 1):
            self.alert_list_widget.addItem(self._format_alert_item_text(i, a))
        self.alert_list_widget.blockSignals(False)

        if hasattr(self, "lbl_alert_count"):
            self.lbl_alert_count.setText(f"{len(alerts)} 組" if alerts else "尚未新增")

        if alerts:
            target = min(curr if curr >= 0 else 0, len(alerts) - 1)
            self.alert_list_widget.setCurrentRow(target)
            self.on_select_alert(target)
        else:
            self.alert_only_high_check.setEnabled(False)
            self.alert_audio_input.clear()
            self.btn_choose_alert_audio.setEnabled(False)
            self.btn_clear_alert_audio.setEnabled(False)

    def on_select_alert(self, row: int) -> None:
        alerts = self.get_active_profile().get("alerts", [])
        if 0 <= row < len(alerts):
            self.alert_only_high_check.setEnabled(True)
            self.btn_choose_alert_audio.setEnabled(True)
            self.btn_clear_alert_audio.setEnabled(True)
            self.alert_only_high_check.blockSignals(True)
            self.alert_only_high_check.setChecked(alerts[row].get("only_high", False))
            self.alert_only_high_check.blockSignals(False)
            audio_p = alerts[row].get("audio", "")
            self.alert_audio_input.setText(audio_p)
            self.alert_audio_input.setToolTip(audio_p)

    def on_current_alert_changed(self) -> None:
        row = self.alert_list_widget.currentRow()
        alerts = self.get_active_profile().get("alerts", [])
        if 0 <= row < len(alerts):
            alerts[row]["only_high"] = self.alert_only_high_check.isChecked()
            alerts[row]["audio"] = self.alert_audio_input.text()
            self.save_config()
            self.alert_list_widget.blockSignals(True)
            self.alert_list_widget.item(row).setText(self._format_alert_item_text(row + 1, alerts[row]))
            self.alert_list_widget.blockSignals(False)

    def add_alert_dialog(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "選擇 GIF 動畫（可多選）", "", "GIF 動畫 (*.gif)")
        if files:
            alerts = self.get_active_profile().setdefault("alerts", [])
            for f in files:
                alerts.append({"path": f.replace("\\", "/"), "only_high": False, "audio": ""})
            self.save_config()
            self.refresh_alert_list()

    def delete_selected_alert(self) -> None:
        row = self.alert_list_widget.currentRow()
        alerts = self.get_active_profile().get("alerts", [])
        if 0 <= row < len(alerts):
            alerts.pop(row)
            self.save_config()
            self.refresh_alert_list()

    def choose_alert_audio(self) -> None:
        file_p, _ = QFileDialog.getOpenFileName(self, "選擇對應音效", "", "音效檔案 (*.mp3 *.wav *.ogg)")
        if file_p:
            norm = file_p.replace("\\", "/")
            self.alert_audio_input.setText(norm)
            self.alert_audio_input.setToolTip(norm)
            self.on_current_alert_changed()

    def pick_alert_name_color(self) -> None:
        cfg = self.get_active_profile()
        c = QColorDialog.getColor(QColor(cfg.get("alert_name_color", "#ffeb3b")), self, "選擇暱稱文字顏色")
        if c.isValid():
            cfg["alert_name_color"] = c.name()
            self._apply_color_swatch_btn(self.btn_alert_name_color, c.name())
            self.save_config()

    def pick_alert_font_color(self) -> None:
        cfg = self.get_active_profile()
        c = QColorDialog.getColor(QColor(cfg.get("alert_font_color", "#ffffff")), self, "選擇內文文字顏色")
        if c.isValid():
            cfg["alert_font_color"] = c.name()
            self._apply_color_swatch_btn(self.btn_alert_font_color, c.name())
            self.save_config()

    def pick_alert_shadow_color(self) -> None:
        cfg = self.get_active_profile()
        c = QColorDialog.getColor(QColor(cfg.get("alert_shadow_color", "#000000")), self, "選擇文字陰影顏色")
        if c.isValid():
            cfg["alert_shadow_color"] = c.name()
            self._apply_color_swatch_btn(self.btn_alert_shadow_color, c.name())
            self.save_config()

    def toggle_obs_alert_window(self) -> None:
        if self.obs_alert_window and self.obs_alert_window.isVisible():
            self.obs_alert_window.close()
        else:
            self.obs_alert_window = OBSAlertWindow(self)
            self.obs_alert_window.alert_finished.connect(self.on_alert_finished)
            self.obs_alert_window.show()
            self.btn_obs_setup.setText(" 關閉動畫視窗")
            self.btn_obs_setup.setIcon(get_duotone_icon("stop", 14, "rose"))
            self.btn_obs_setup.setStyleSheet(STOP_BTN_STYLE)
            self.show_toast(f"已開啟浮窗｜OBS 視窗擷取請選：{self.obs_alert_window.windowTitle()}")

    def on_obs_alert_window_closed(self) -> None:
        self.obs_alert_window = None
        self.is_alert_playing = False
        self.alert_queue.clear()
        self.btn_obs_setup.setText(" 開啟動畫視窗")
        self.btn_obs_setup.setIcon(get_duotone_icon("alert", 14, "amber"))
        self.btn_obs_setup.setStyleSheet(AMBER_BTN_STYLE)

    def _enqueue_alert(
        self,
        gif_file: str,
        audio_file: str,
        name: str,
        amt: str,
        msg: str,
        event_type: str = "sc",
    ) -> None:
        cfg = self.get_active_profile()
        n_color = cfg.get("alert_name_color", "#ffeb3b")
        t_color = cfg.get("alert_font_color", "#ffffff")
        font_size = int(cfg.get("alert_font_size", 36) or 36)
        safe_name = html.escape(name)
        safe_amt = html.escape(amt)
        emote_px = max(20, int(font_size * 1.05))
        safe_msg = _format_msg_with_emotes(msg, size=emote_px)

        if event_type == "raid":
            raid_title = html.escape((cfg.get("raid_title") or "揪團降落").strip() or "揪團降落")
            suffix = f"{raid_title} · {safe_amt}" if (safe_amt and safe_amt != raid_title) else raid_title
            alert_text = f"<span style='color: {n_color};'>{safe_name}</span> <span style='color: {t_color};'>{suffix}</span>"
        elif event_type == "gift":
            gift_lbl = safe_amt or html.escape(cfg.get("gift_title", "贈送會員"))
            alert_text = f"<span style='color: {n_color};'>{safe_name}</span> <span style='color: {t_color};'>{gift_lbl}</span>"
        elif event_type == "milestone":
            ms_lbl = safe_amt or html.escape(cfg.get("milestone_title", "會員續訂"))
            alert_text = f"<span style='color: {n_color};'>{safe_name}</span> <span style='color: {t_color};'>{ms_lbl}</span>"
        else:
            alert_text = f"<span style='color: {n_color};'>{safe_name}</span> <span style='color: {t_color};'>贊助了 {safe_amt}</span>"
        if safe_msg:
            alert_text += f"<br><span style='color: {t_color};'>{safe_msg}</span>"

        raw_dur = cfg.get("alert_duration", 4000)
        duration = raw_dur * 1000 if raw_dur < 100 else raw_dur
        self.alert_queue.append(
            {
                "gif_file": gif_file,
                "audio_file": audio_file,
                "text": alert_text,
                "font_family": cfg.get("font_family", "微軟正黑體"),
                "font_size": cfg.get("alert_font_size", 36),
                "font_color": t_color,
                "fade_in": cfg.get("alert_fade_in", 500),
                "fade_out": cfg.get("alert_fade_out", 500),
                "duration": duration,
                "volume": cfg.get("alert_volume", 100),
                "enable_shadow": cfg.get("alert_enable_shadow", True),
                "shadow_color": cfg.get("alert_shadow_color", "#000000"),
                "shadow_x": cfg.get("alert_shadow_x", 2),
                "shadow_y": cfg.get("alert_shadow_y", 2),
            }
        )
        self.process_alert_queue()

    def preview_selected_alert(self) -> None:
        if self.is_refreshing_ui:
            return
        row = self.alert_list_widget.currentRow()
        alerts = self.get_active_profile().get("alerts", [])
        if not (0 <= row < len(alerts)):
            self.show_toast("請先在清單中選取一組動畫")
            return
        gif_file = alerts[row].get("path", "")
        audio_file = alerts[row].get("audio", "")
        if not os.path.exists(gif_file):
            self.show_toast("找不到該 GIF 檔案，請確認路徑")
            return
        if not self.obs_alert_window or not self.obs_alert_window.isVisible():
            self.toggle_obs_alert_window()
        self._enqueue_alert(gif_file, audio_file, "觀眾名稱", "1,000 TWD", "感謝今天的直播，辛苦了！")

    def process_alert_queue(self) -> None:
        if self.is_alert_playing or not self.alert_queue:
            return
        if not self.obs_alert_window or not self.obs_alert_window.isVisible():
            self.alert_queue.clear()
            return

        self.is_alert_playing = True
        d = self.alert_queue.pop(0)
        self.obs_alert_window.play_alert(
            d["gif_file"],
            d["audio_file"],
            d["text"],
            d["font_family"],
            d["font_size"],
            d["font_color"],
            d["fade_in"],
            d["fade_out"],
            d["duration"],
            d["volume"],
            d["enable_shadow"],
            d["shadow_color"],
            d["shadow_x"],
            d["shadow_y"],
        )

    def on_alert_finished(self) -> None:
        self.is_alert_playing = False
        self.process_alert_queue()
        if not self.is_alert_playing and not self.alert_queue:
            if getattr(self, "wheel_engine", None) is not None:
                self.wheel_engine.notify_alerts_finished()

    # ==========================================
    # 多平台連線控制
    # ==========================================
    def auto_start_platforms_on_boot(self) -> None:
        if self.yt_input.text().strip() and not (self.chat_worker and self.chat_worker.is_running):
            self.toggle_capture()
        if self.twitch_input.text().strip() and not (self.twitch_worker and self.twitch_worker.is_running):
            self.toggle_twitch_listener()
        if self.ecpay_input.text().strip() and not (self.ecpay_worker and self.ecpay_worker.is_running):
            self.toggle_ecpay_listener()
        if self.hivebee_input.text().strip() and not (self.hivebee_worker and self.hivebee_worker.is_running):
            self.toggle_hivebee_listener()
        if self.bmac_input.text().strip() and not (self.bmac_worker and self.bmac_worker.is_running):
            self.toggle_bmac_listener()

    def toggle_capture(self) -> None:
        t = TRANSLATIONS[self.current_lang]
        if self.chat_worker and self.chat_worker.is_running:
            self.chat_worker.stop()
            self.btn_capture.setText(t["yt_connect"])
            self.status_label.setText(_format_soft_status_text(t["yt_stopped"]))
            self.status_label.setStyleSheet("color: #7d8ba8; font-weight: bold;")
            if hasattr(self, "sb_yt_dot"):
                self.sb_yt_dot.setText("YouTube 待機中")
                self.sb_yt_dot.setStyleSheet(f"font-size: 12px; color: {TEXT_SUB};")
            if hasattr(self, "sb_yt_pulse"):
                self.sb_yt_pulse.set_state("#5e6a85", active=False)
            self.chat_worker = None
        else:
            raw_input = self.yt_input.text().strip()
            if not raw_input:
                self.status_label.setText(_format_soft_status_text(t["yt_empty_warn"]))
                self.status_label.setStyleSheet("color: #c9a679; font-weight: bold;")
                return
            self.btn_capture.setText(t["yt_disconnect"])
            self.refresh_channel_dashboard()
            self.chat_worker = ChatWorker(
                raw_input,
                self.get_active_profile,
                lambda: self.member_tiers_cache,
                get_cookies_path_func=lambda: self.saved_yt_cookies_path,
            )
            self.chat_worker.status_changed.connect(self.on_chat_status)
            self.chat_worker.sc_received.connect(self.on_sc_received)
            self.chat_worker.chat_message_received.connect(self.on_chat_message_received)
            self.chat_worker.member_price_detected.connect(self.on_member_price_detected)
            self.chat_thread = threading.Thread(target=self.chat_worker.run, daemon=True)
            self.chat_thread.start()

    def on_member_price_detected(self, tiers_dict: dict) -> None:
        if not isinstance(tiers_dict, dict) or not tiers_dict:
            return
        # 智慧合併：保留使用者手動調整好的價位，只補上新偵測到的等級，並移除預設佔位 "Member"
        merged = dict(self.member_tiers_cache or {})
        has_real_named = any(k != "Member" for k in tiers_dict.keys())
        if has_real_named and "Member" in merged:
            merged.pop("Member", None)
        changed = False
        for k, v in tiers_dict.items():
            if k not in merged or (k != "Member" and merged.get(k) != v):
                merged[k] = int(v)
                changed = True
        if changed:
            self.member_tiers_cache = merged
            self.save_config()
            t_list = [f"{k}(${v})" for k, v in merged.items()]
            self.show_toast(f"👑 偵測並更新頻道會員等級: {', '.join(t_list)}")

    def _safe_refresh_revenue_ui(self) -> None:
        if self.revenue_window and self.revenue_window.isVisible():
            self.revenue_window.refresh_stats()

    def _apply_yt_real_title(self, target_vid: str, real_title: str) -> None:
        if self.current_session_id == target_vid:
            self.current_session_title = real_title
        for rec in self.revenue_records:
            if rec.get("session_id") == target_vid:
                rec["session_title"] = real_title
        for c in self.cards:
            if c.get("session_id") == target_vid:
                c["session_title"] = real_title
        self.save_revenue()
        self.audience_db.upsert_session(target_vid, real_title, f"https://img.youtube.com/vi/{target_vid}/mqdefault.jpg")
        self._safe_refresh_revenue_ui()

    def on_chat_status(self, text: str, color: str) -> None:
        soft_col = _soften_status_color(color)
        self.status_label.setText(_format_soft_status_text(text))
        self.status_label.setStyleSheet(f"color: {soft_col}; font-weight: bold;")
        if hasattr(self, "sb_yt_dot"):
            if "🟢" in text:
                short_yt, dot_col, pulse = "YouTube 已連線", "#7eb898", True
            elif "🟡" in text:
                short_yt, dot_col, pulse = "YouTube 連線中", "#c9b37d", True
            elif "🔴" in text:
                short_yt, dot_col, pulse = "YouTube 異常", "#c98590", False
            else:
                short_yt, dot_col, pulse = "YouTube 待機中", "#5e6a85", False
            self.sb_yt_dot.setText(short_yt)
            self.sb_yt_dot.setStyleSheet(
                f"font-size: 12px; color: {dot_col if pulse or '🔴' in text else TEXT_SUB}; font-weight: {'bold' if pulse else 'normal'};"
            )
            if hasattr(self, "sb_yt_pulse"):
                self.sb_yt_pulse.set_state(dot_col, active=pulse)

        if "🟢" in text and "(ID:" in text:
            match = re.search(r"\(ID:\s*([\w-]+)\)", text)
            if match:
                vid = match.group(1)
                is_new_session = self.current_session_id != vid
                default_placeholder = f"YouTube 直播 ({vid})"
                if (
                    not is_new_session
                    and self.current_session_title
                    and not self.current_session_title.startswith("YouTube 直播 (")
                    and self.current_session_title != "未分類收益 / 本機紀錄"
                ):
                    yt_init_title = self.current_session_title
                else:
                    yt_init_title = default_placeholder

                self.current_session_id = vid
                self.current_session_title = yt_init_title
                self.current_session_thumb = f"https://img.youtube.com/vi/{vid}/mqdefault.jpg"
                self.is_live_now = True
                self.live_video_id = vid
                # 連線成功即寫入 sessions 表，確保每場開台都計入 30 天看台率分母
                self.audience_db.upsert_session(vid, yt_init_title, self.current_session_thumb)

                if hasattr(self, "vod_timer") and self.vod_timer.isActive():
                    self.vod_timer.stop()

                # 雙開智慧收編：若 Twitch 先建立今日場次，整併進 YT 場次
                today_str = datetime.now().strftime("%Y-%m-%d")
                merged_from_twitch = False
                for rec in list(self.revenue_records):
                    s_id = str(rec.get("session_id", ""))
                    if s_id.startswith("twitch_") and today_str in s_id:
                        if rec.get("event_type") == "system":
                            self.revenue_records.remove(rec)
                        else:
                            rec["session_id"] = vid
                            rec["session_title"] = self.current_session_title
                            rec["session_thumb"] = self.current_session_thumb
                        merged_from_twitch = True

                already_has_vid = any(r.get("session_id") == vid for r in self.revenue_records)
                if is_new_session and not already_has_vid:
                    self.revenue_records.append(
                        {
                            "title": "系統通知",
                            "name": "System",
                            "text": "直播連線成功",
                            "avatar": "",
                            "bg_path": "",
                            "is_high_tier": False,
                            "raw_amount_str": "0 TWD",
                            "raw_msg": "開播打卡",
                            "event_type": "system",
                            "source": "YouTube",
                            "est_twd": 0,
                            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                            "session_id": self.current_session_id,
                            "session_title": self.current_session_title,
                            "session_thumb": self.current_session_thumb,
                            "is_test": False,
                        }
                    )

                if is_new_session or merged_from_twitch:
                    self.save_revenue()
                    self._safe_refresh_revenue_ui()

                def _fetch_yt_real_title(target_vid: str):
                    real_title = fetch_youtube_video_title(target_vid)
                    if real_title:
                        self.yt_title_resolved.emit(target_vid, real_title)

                threading.Thread(target=_fetch_yt_real_title, args=(vid,), daemon=True).start()

        elif "⚪" in text:
            if self.is_live_now:
                self.is_live_now = False
                self.start_vod_recovery_timer()
            if not (self.twitch_worker and self.twitch_worker.is_running):
                self.current_session_id = datetime.now().strftime("%Y-%m-%d")
                self.current_session_title = "未分類收益 / 本機紀錄"
                self.current_session_thumb = ""
        elif "🔴" in text or "🟡" in text:
            if not (self.twitch_worker and self.twitch_worker.is_running):
                self.current_session_id = datetime.now().strftime("%Y-%m-%d")
                self.current_session_title = "未分類收益 / 本機紀錄"
                self.current_session_thumb = ""

    def toggle_ecpay_listener(self) -> None:
        t = TRANSLATIONS[self.current_lang]
        if self.ecpay_worker and self.ecpay_worker.is_running:
            self.ecpay_worker.stop()
            self.btn_ecpay.setText(t["ecpay_connect"])
            self.home_lbl_ecpay_status.setText(t["ecpay_stopped"])
            self.home_lbl_ecpay_status.setStyleSheet("color: #aaaaaa; font-weight: bold;")
            self.ecpay_worker = None
        else:
            raw_input = self.ecpay_input.text().strip()
            if not raw_input:
                self.home_lbl_ecpay_status.setText(t["ecpay_empty_warn"])
                self.home_lbl_ecpay_status.setStyleSheet("color: #c9a679; font-weight: bold;")
                return
            token = extract_ecpay_token(raw_input)
            self.btn_ecpay.setText(t["ecpay_disconnect"])
            self.ecpay_worker = ECPayWorker(token, self.get_active_profile)
            self.ecpay_worker.status_changed.connect(self.on_ecpay_status)
            self.ecpay_worker.sc_received.connect(self.on_sc_received)
            self.ecpay_thread = threading.Thread(target=self.ecpay_worker.run, daemon=True)
            self.ecpay_thread.start()

    def on_ecpay_status(self, text: str, color: str) -> None:
        self.home_lbl_ecpay_status.setText(_format_soft_status_text(text))
        self.home_lbl_ecpay_status.setStyleSheet(f"color: {_soften_status_color(color)}; font-weight: bold;")
        if any(k in text for k in ("無效", "中斷", "失敗", "Invalid")):
            self.btn_ecpay.setText(self.get_text("ecpay_connect"))
            if self.ecpay_worker:
                self.ecpay_worker.stop()

    def toggle_hivebee_listener(self) -> None:
        t = TRANSLATIONS[self.current_lang]
        if self.hivebee_worker and self.hivebee_worker.is_running:
            self.hivebee_worker.stop()
            self.btn_hivebee.setText(t["hivebee_connect"])
            self.home_lbl_hivebee_status.setText(_format_soft_status_text(t["hivebee_stopped"]))
            self.home_lbl_hivebee_status.setStyleSheet("color: #7d8ba8; font-weight: bold;")
            self.hivebee_worker = None
        else:
            raw_input = self.hivebee_input.text().strip()
            if not raw_input:
                self.home_lbl_hivebee_status.setText(_format_soft_status_text(t["hivebee_empty_warn"]))
                self.home_lbl_hivebee_status.setStyleSheet("color: #c9a679; font-weight: bold;")
                return
            match = re.search(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})", raw_input)
            if match:
                self.btn_hivebee.setText(t["hivebee_disconnect"])
                self.hivebee_worker = HiveBeeWorker(match.group(1), self.get_active_profile)
                self.hivebee_worker.status_changed.connect(self.on_hivebee_status)
                self.hivebee_worker.sc_received.connect(self.on_sc_received)
                self.hivebee_thread = threading.Thread(target=self.hivebee_worker.run, daemon=True)
                self.hivebee_thread.start()
            else:
                self.home_lbl_hivebee_status.setText("● 無效的 HiveBee 網址 (找不到金鑰)")
                self.home_lbl_hivebee_status.setStyleSheet("color: #c98590; font-weight: bold;")

    def on_hivebee_status(self, text: str, color: str) -> None:
        self.home_lbl_hivebee_status.setText(_format_soft_status_text(text))
        self.home_lbl_hivebee_status.setStyleSheet(f"color: {_soften_status_color(color)}; font-weight: bold;")
        if any(k in text for k in ("無效", "中斷", "失敗", "Invalid")):
            self.btn_hivebee.setText(self.get_text("hivebee_connect"))
            if self.hivebee_worker:
                self.hivebee_worker.stop()

    def toggle_bmac_listener(self) -> None:
        if self.bmac_worker and self.bmac_worker.is_running:
            self.bmac_worker.stop()
            self.btn_bmac.setText("連線 BMAC" if self.current_lang == "zh" else "Connect")
            self.home_lbl_bmac_status.setText("● BMAC 待機中" if self.current_lang == "zh" else "● BMAC Idle")
            self.home_lbl_bmac_status.setStyleSheet("color: #7d8ba8; font-weight: bold;")
            self.bmac_worker = None
        else:
            raw_input = self.bmac_input.text().strip()
            if not raw_input:
                self.home_lbl_bmac_status.setText("● 請輸入 BMAC Token" if self.current_lang == "zh" else "● Token required")
                self.home_lbl_bmac_status.setStyleSheet("color: #c9a679; font-weight: bold;")
                return
            self.btn_bmac.setText("中斷連線" if self.current_lang == "zh" else "Disconnect")
            self.bmac_worker = BMACWorker(raw_input, self.get_active_profile)
            self.bmac_worker.status_changed.connect(self.on_bmac_status)
            self.bmac_worker.sc_received.connect(self.on_sc_received)
            self.bmac_thread = threading.Thread(target=self.bmac_worker.run, daemon=True)
            self.bmac_thread.start()

    def on_bmac_status(self, text: str, color: str) -> None:
        self.home_lbl_bmac_status.setText(_format_soft_status_text(text))
        self.home_lbl_bmac_status.setStyleSheet(f"color: {_soften_status_color(color)}; font-weight: bold;")
        if any(k in text for k in ("無效", "失敗")):
            self.btn_bmac.setText("連線 BMAC" if self.current_lang == "zh" else "Connect")
            if self.bmac_worker:
                self.bmac_worker.stop()

    def toggle_twitch_listener(self) -> None:
        if self.twitch_worker and self.twitch_worker.is_running:
            self.twitch_worker.stop()
            self.btn_twitch.setText("連線 Twitch" if self.current_lang == "zh" else "Connect Twitch")
            self.twitch_status_label.setText("● Twitch 已停止連線" if self.current_lang == "zh" else "● Twitch Stopped")
            self.twitch_status_label.setStyleSheet("color: #7d8ba8; font-weight: bold;")
            if hasattr(self, "sb_tw_dot"):
                self.sb_tw_dot.setText("Twitch 待機中")
                self.sb_tw_dot.setStyleSheet(f"font-size: 12px; color: {TEXT_SUB};")
            if hasattr(self, "sb_tw_pulse"):
                self.sb_tw_pulse.set_state("#5e6a85", active=False)
            self.twitch_worker = None
        else:
            raw_input = self.twitch_input.text().strip()
            if not raw_input:
                self.twitch_status_label.setText("● 請輸入 Twitch 頻道網址或 ID" if self.current_lang == "zh" else "● Channel ID required")
                self.twitch_status_label.setStyleSheet("color: #c9a679; font-weight: bold;")
                return
            self.saved_twitch_input = raw_input
            self.save_config(sync=True)
            self.btn_twitch.setText("停止" if self.current_lang == "zh" else "Stop")
            self.twitch_worker = TwitchWorker(raw_input, self.get_active_profile)
            self.twitch_worker.status_changed.connect(self.on_twitch_status)
            self.twitch_worker.sc_received.connect(self.on_sc_received)
            self.twitch_worker.chat_message_received.connect(self.on_chat_message_received)
            self.twitch_worker.viewer_avatar_ready.connect(self.on_viewer_avatar_ready)
            self.twitch_thread = threading.Thread(target=self.twitch_worker.run, daemon=True)
            self.twitch_thread.start()

    def _apply_tw_meta(self, sid: str, tw_title: str, tw_thumb: str) -> None:
        if self.current_session_id == sid and not self.is_live_now:
            self.current_session_title = tw_title
            self.current_session_thumb = tw_thumb
        for rec in self.revenue_records:
            if rec.get("session_id") == sid:
                rec["session_title"] = tw_title
                rec["session_thumb"] = tw_thumb
        self.save_revenue()
        self.audience_db.upsert_session(sid, tw_title, tw_thumb)
        self._safe_refresh_revenue_ui()

    def on_twitch_status(self, text: str, color: str) -> None:
        soft_col = _soften_status_color(color)
        self.twitch_status_label.setText(_format_soft_status_text(text))
        self.twitch_status_label.setStyleSheet(f"color: {soft_col}; font-weight: bold;")
        if hasattr(self, "sb_tw_dot"):
            if "🟢" in text:
                short_tw, dot_col, pulse = "Twitch 已連線", "#a491c9", True
            elif "🟡" in text:
                short_tw, dot_col, pulse = "Twitch 連線中", "#c9b37d", True
            elif "🔴" in text:
                short_tw, dot_col, pulse = "Twitch 異常", "#c98590", False
            else:
                short_tw, dot_col, pulse = "Twitch 待機中", "#5e6a85", False
            self.sb_tw_dot.setText(short_tw)
            self.sb_tw_dot.setStyleSheet(
                f"font-size: 12px; color: {dot_col if pulse or '🔴' in text else TEXT_SUB}; font-weight: {'bold' if pulse else 'normal'};"
            )
            if hasattr(self, "sb_tw_pulse"):
                self.sb_tw_pulse.set_state(dot_col, active=pulse)

        if "請輸入有效" in text:
            self.btn_twitch.setText("連線 Twitch" if self.current_lang == "zh" else "Connect Twitch")
            if self.twitch_worker:
                self.twitch_worker.stop()
        elif "🟢" in text and "(ID:" in text:
            match = re.search(r"\(ID:\s*([a-zA-Z0-9_]+)\)", text)
            if not match:
                return
            channel_id = match.group(1).lower()

            def _init_twitch_session_if_needed():
                if not (self.twitch_worker and self.twitch_worker.is_running) or self.is_live_now:
                    return
                today_str = datetime.now().strftime("%Y-%m-%d")
                for rec in reversed(self.revenue_records):
                    sid = str(rec.get("session_id", ""))
                    if len(sid) == 11 and rec.get("timestamp", "").startswith(today_str):
                        self.current_session_id = sid
                        self.current_session_title = rec.get("session_title", f"YouTube 直播 ({sid})")
                        self.current_session_thumb = rec.get("session_thumb", f"https://img.youtube.com/vi/{sid}/mqdefault.jpg")
                        return

                tw_session_id = f"twitch_{channel_id}_{today_str}"
                already_exists = any(r.get("session_id") == tw_session_id for r in self.revenue_records)
                self.current_session_id = tw_session_id
                self.current_session_title = f"Twitch 直播 ({channel_id})"
                self.current_session_thumb = f"https://static-cdn.jtvnw.net/previews-ttv/live_user_{channel_id}-480x270.jpg"
                self.audience_db.upsert_session(tw_session_id, self.current_session_title, self.current_session_thumb)

                if not already_exists:
                    self.revenue_records.append(
                        {
                            "title": "系統通知",
                            "name": "System",
                            "text": "Twitch 連線成功",
                            "avatar": "",
                            "bg_path": "",
                            "is_high_tier": False,
                            "raw_amount_str": "0 TWD",
                            "raw_msg": "Twitch 開播打卡",
                            "event_type": "system",
                            "source": "Twitch",
                            "est_twd": 0,
                            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                            "session_id": self.current_session_id,
                            "session_title": self.current_session_title,
                            "session_thumb": self.current_session_thumb,
                            "is_test": False,
                        }
                    )
                    self.save_revenue()

                def _fetch_tw_meta(cid: str, sid: str):
                    session = get_http_session()
                    tw_title = f"Twitch 直播 ({cid})"
                    tw_thumb = f"https://static-cdn.jtvnw.net/previews-ttv/live_user_{cid}-480x270.jpg"
                    try:
                        r_title = session.get(f"https://decapi.me/twitch/title/{cid}", timeout=4)
                        if r_title.status_code == 200 and r_title.text.strip() and "offline" not in r_title.text.lower():
                            tw_title = f"Twitch · {r_title.text.strip()}"
                        r_up = session.get(f"https://decapi.me/twitch/uptime/{cid}", timeout=4)
                        if r_up.status_code == 200 and "offline" in r_up.text.lower():
                            r_av = session.get(f"https://decapi.me/twitch/avatar/{cid}", timeout=4)
                            if r_av.status_code == 200 and r_av.text.startswith("http"):
                                tw_thumb = r_av.text.strip()
                    except Exception:
                        pass
                    self.tw_meta_resolved.emit(sid, tw_title, tw_thumb)

                threading.Thread(target=_fetch_tw_meta, args=(channel_id, tw_session_id), daemon=True).start()

            QTimer.singleShot(3500, _init_twitch_session_if_needed)

    # ==========================================
    # 卡片接收、編輯與重新套用設定
    # ==========================================
    def on_sc_received(self, card: dict) -> None:
        card.setdefault("is_test", False)
        if "session_id" not in card:
            card["session_id"] = self.current_session_id
            card["session_title"] = self.current_session_title
            card["session_thumb"] = self.current_session_thumb

        self.cards.append(card)
        if len(self.cards) > 50:
            self.cards.pop(0)

        if not card.get("is_test", False):
            self.revenue_records.append(card)
            self.save_revenue()

        # 觸發透明 GIF 動畫
        cfg = self.get_active_profile()
        is_high = card.get("is_high_tier", False)
        valid_alerts = [
            a
            for a in cfg.get("alerts", [])
            if (not a.get("only_high", False) or is_high) and os.path.exists(a.get("path", ""))
        ]
        if valid_alerts:
            chosen = random.choice(valid_alerts)
            self._enqueue_alert(
                chosen.get("path", ""),
                chosen.get("audio", ""),
                card.get("name", "Anonymous"),
                card.get("raw_amount_str", ""),
                card.get("raw_msg", "").strip(),
                event_type=card.get("event_type", "sc"),
            )

        # 連動幸運轉盤：若已設定斗內額度，確定斗內動畫播畢後才平滑淡入開轉
        if getattr(self, "wheel_engine", None) is not None:
            has_pending_alert = bool(self.is_alert_playing or self.alert_queue)
            self.wheel_engine.handle_donation_card(card, wait_for_alert=has_pending_alert)

        # 連動 v1.0 / v1.1 互動引擎：情緒心電圖、共創生態瓶（綻放金箔紙鶴）、應援手燈海、明信片、命運籤
        _don_name = format_display_name(str(card.get("name", "") or "觀眾"))
        _don_twd = int(card.get("est_twd", 0) or 0)
        _don_msg = str(card.get("raw_msg", "") or "").strip()
        if getattr(self, "vibe_engine", None) is not None:
            self.vibe_engine.record_chat(_don_msg or "SC 斗內", is_donation=True, est_twd=_don_twd)
        if getattr(self, "terrarium_engine", None) is not None:
            self.terrarium_engine.handle_donation(_don_name, est_twd=_don_twd)
        if getattr(self, "lightstick_engine", None) is not None:
            self.lightstick_engine.handle_donation(_don_name, est_twd=_don_twd)
        if getattr(self, "postcard_engine", None) is not None:
            self.postcard_engine.handle_donation(_don_name, _don_msg, raw_amount_str=str(card.get("raw_amount_str", "") or ""))
        if getattr(self, "fortune_engine", None) is not None:
            _don_avatar = str(card.get("avatar") or card.get("avatar_url") or "")
            self.fortune_engine.handle_donation(_don_name, avatar_url=_don_avatar)

        self.is_refreshing_ui = True
        self.refresh_list_widget()
        self.save_cards()
        if self.pb_window and self.pb_window.isVisible():
            self.pb_window.update_progress()
        self._safe_refresh_revenue_ui()
        self.refresh_all_previews()
        self.is_refreshing_ui = False

    def reapply_settings_to_all_cards(self, interactive: bool = False) -> None:
        if not self.cards:
            return
        cfg = self.get_active_profile()
        use_default = cfg.get("use_default_avatar", False)
        default_avatar = cfg.get("default_avatar_path", "")
        bg_list = cfg.get("bg_list", [])
        default_tpl = cfg.get("template", self.get_text("default_tpl"))

        manual_count = sum(1 for c in self.cards if c.get("manual_edited", False))
        overwrite_manual = False
        if interactive and manual_count > 0:
            box = QMessageBox(self)
            box.setWindowTitle("套用至全部卡片")
            box.setIcon(QMessageBox.Question)
            box.setText(f"目前清單中有 {manual_count} 張您手動修改過的卡片。")
            box.setInformativeText("請問要保留這些卡片的手動文字，還是全部重套為最新範本？")
            btn_keep = box.addButton("保留手動修改（推薦）", QMessageBox.AcceptRole)
            btn_overwrite = box.addButton("全部覆蓋為最新範本", QMessageBox.DestructiveRole)
            btn_cancel = box.addButton("取消", QMessageBox.RejectRole)
            box.setDefaultButton(btn_keep)
            box.exec_()
            clicked = box.clickedButton()
            if clicked == btn_cancel:
                return
            overwrite_manual = clicked == btn_overwrite

        preserved = 0
        for c in self.cards:
            name = c.get("name", "Viewer")
            is_high = c.get("is_high_tier", False)
            ev_type = c.get("event_type", "sc")

            if use_default and default_avatar:
                c["avatar"] = default_avatar

            if ev_type == "raid" or is_high:
                c["bg_path"] = cfg.get("high_bg_path", "") or (random.choice(bg_list) if bg_list else "")
            else:
                c["bg_path"] = random.choice(bg_list) if bg_list else ""

            if c.get("manual_edited", False) and not overwrite_manual:
                preserved += 1
                continue
            if overwrite_manual:
                c.pop("manual_edited", None)

            if ev_type == "raid":
                # 舊版寫死的「揪團降落／頻道降落」標題清空，改由 raid_title 動態套用
                if c.get("title") in ("揪團降落", "頻道降落") or overwrite_manual:
                    c["title"] = ""
                tpl = cfg.get("raid_template", "感謝 {name} 帶隊前來\n{msg}")
                c["text"] = tpl.replace("{name}", name).replace("{msg}", c.get("raw_msg", ""))
            elif is_high:
                if overwrite_manual:
                    c["title"] = ""
                tpl = cfg.get("high_template", "感謝 {name} 大額贊助 {amount}\n{msg}")
                c["text"] = (
                    tpl.replace("{name}", name)
                    .replace("{amount}", c.get("raw_amount_str", "1,000 TWD"))
                    .replace("{msg}", c.get("raw_msg", ""))
                )
            elif ev_type == "milestone":
                if overwrite_manual:
                    c["title"] = ""
                tpl = (
                    cfg.get("twitch_sub_template", cfg.get("milestone_template", "感謝 {name} {time}\n{msg}"))
                    if c.get("source") == "Twitch"
                    else cfg.get("milestone_template", "感謝 {name} {time}\n{msg}")
                )
                c["text"] = (
                    tpl.replace("{name}", name)
                    .replace("{time}", c.get("raw_time", "已加入會員 6 個月"))
                    .replace("{msg}", c.get("raw_msg", ""))
                )
            elif ev_type == "gift":
                if overwrite_manual:
                    c["title"] = ""
                tpl = (
                    cfg.get("twitch_gift_template", cfg.get("gift_template", "感謝 {name} 贈送 {amount} 份會員"))
                    if c.get("source") == "Twitch"
                    else cfg.get("gift_template", "感謝 {name} 贈送 {amount} 份會員")
                )
                c["text"] = tpl.replace("{name}", name).replace("{amount}", str(c.get("gift_count", "1")))
            else:
                if overwrite_manual:
                    c["title"] = ""
                tpl_key = {
                    "ecpay": "ecpay_template",
                    "hivebee": "hivebee_template",
                    "bmac": "bmac_template",
                    "twitch_bits": "twitch_template",
                }.get(ev_type, "template")
                tpl = cfg.get(tpl_key, default_tpl)
                c["text"] = (
                    tpl.replace("{name}", name)
                    .replace("{amount}", c.get("raw_amount_str", "150 TWD"))
                    .replace("{msg}", c.get("raw_msg", ""))
                )

        self.save_cards()
        self.refresh_list_widget()
        self.refresh_all_previews()
        if interactive:
            if preserved > 0:
                self.show_toast(f"已更新卡片範本（已保留 {preserved} 張手動編輯卡片）")
            else:
                self.show_toast(f"已將最新範本套用至全部 {len(self.cards)} 張卡片")

    def _format_card_list_label(self, idx_1based: int, card: dict) -> str:
        test_mark = " (測試)" if card.get("is_test", False) else ""
        manual_mark = " [自訂]" if card.get("manual_edited", False) else ""
        return f"#{idx_1based} {card.get('name', 'Viewer')}{test_mark}{manual_mark}"

    def refresh_list_widget(self) -> None:
        curr_row = self.card_list_widget.currentRow()
        self.card_list_widget.blockSignals(True)
        self.card_list_widget.clear()
        for i, card in enumerate(self.cards, 1):
            self.card_list_widget.addItem(self._format_card_list_label(i, card))
        self.card_list_widget.blockSignals(False)

        if self.cards:
            target = min(curr_row if curr_row >= 0 else 0, len(self.cards) - 1)
            self.card_list_widget.setCurrentRow(target)
            self.on_select_card(target)

    def on_select_card(self, row: int) -> None:
        if 0 <= row < len(self.cards):
            self._preview_template_mode = False
            self._update_preview_stage_hint()
            c = self.cards[row]
            for w in (self.edit_card_title, self.edit_name, self.edit_text):
                w.blockSignals(True)
            self.edit_card_title.setText(c.get("title", ""))
            self.edit_name.setText(c.get("name", "Viewer"))
            self.edit_text.setPlainText(c.get("text", ""))
            for w in (self.edit_card_title, self.edit_name, self.edit_text):
                w.blockSignals(False)
            self.refresh_all_previews()

    def save_current_edit(self) -> None:
        row = self.card_list_widget.currentRow()
        if 0 <= row < len(self.cards):
            self._preview_template_mode = False
            self._update_preview_stage_hint()
            self.cards[row]["title"] = self.edit_card_title.text()
            self.cards[row]["name"] = clean_author_name(self.edit_name.text())
            self.cards[row]["text"] = self.edit_text.toPlainText()
            self.cards[row]["manual_edited"] = True
            self.card_list_widget.item(row).setText(self._format_card_list_label(row + 1, self.cards[row]))
            self.save_cards()
            self.refresh_all_previews()

    def choose_custom_avatar(self) -> None:
        row = self.card_list_widget.currentRow()
        if 0 <= row < len(self.cards):
            p, _ = QFileDialog.getOpenFileName(self, "選擇頭像圖檔", "", "Images (*.png *.jpg *.jpeg *.webp)")
            if p:
                self.cards[row]["avatar"] = p.replace("\\", "/")
                self.save_cards()
                self.refresh_all_previews()

    def add_blank_card(self) -> None:
        cfg = self.get_active_profile()
        bg_list = cfg.get("bg_list", [])
        use_default = cfg.get("use_default_avatar", False)
        default_avatar = cfg.get("default_avatar_path", "")
        default_name = "觀眾" if self.current_lang == "zh" else "Viewer"
        default_text = (
            "感謝 觀眾 贊助 150 TWD\n辛苦了，加油！"
            if self.current_lang == "zh"
            else "Thank you Viewer for donating 150 TWD\nKeep up the great work!"
        )
        self.on_sc_received(
            {
                "title": "",
                "name": default_name,
                "text": default_text,
                "avatar": default_avatar if (use_default and default_avatar) else get_pretty_test_avatar(len(self.cards)),
                "bg_path": random.choice(bg_list) if bg_list else "",
                "is_high_tier": False,
                "raw_amount_str": "150 TWD",
                "raw_msg": "辛苦了，加油！" if self.current_lang == "zh" else "Keep up the great work!",
                "event_type": "sc",
                "source": "YouTube",
                "est_twd": 150,
                "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "is_test": True,
            }
        )
        if self.cards:
            self.card_list_widget.setCurrentRow(len(self.cards) - 1)

    def delete_selected_card(self) -> None:
        row = self.card_list_widget.currentRow()
        if 0 <= row < len(self.cards):
            self.cards.pop(row)
            self.refresh_list_widget()
            self.save_cards()
            self.refresh_all_previews()

    def clear_all_cards(self) -> None:
        self.cards.clear()
        self.refresh_list_widget()
        self.edit_card_title.clear()
        self.edit_name.clear()
        self.edit_text.clear()
        self.save_cards()
        self.refresh_all_previews()

    # ==========================================
    # 一鍵測試與測試卡片注入
    # ==========================================
    def run_one_click_test(self) -> None:
        if not self.obs_window or not self.obs_window.isVisible():
            self.toggle_obs_window()
        if not self.obs_alert_window or not self.obs_alert_window.isVisible():
            self.toggle_obs_alert_window()
        if not self.pb_window or not self.pb_window.isVisible():
            self.toggle_pb_obs()

        self.show_toast("已開啟測試視窗，將陸續送出測試卡片。")

        def _fire(idx: int):
            self.inject_type_combo.setCurrentIndex(idx)
            self.inject_selected_test_event()

        QTimer.singleShot(1000, lambda: _fire(0))
        QTimer.singleShot(4500, lambda: _fire(1))
        QTimer.singleShot(9500, lambda: _fire(3))

    def inject_selected_test_event(self) -> None:
        idx = self.tpl_type_combo.currentIndex()
        names = ["小明", "阿華", "小美", "測試觀眾"] if self.current_lang == "zh" else ["Alex", "Chris", "Sam", "TestViewer"]
        name = random.choice(names)
        cfg = self.get_active_profile()
        default_avatar = cfg.get("default_avatar_path", "")
        avatar = (
            default_avatar
            if (cfg.get("use_default_avatar", False) and default_avatar)
            else get_pretty_test_avatar(random.randint(0, 9999))
        )
        bg_list = cfg.get("bg_list", [])
        std_bg = random.choice(bg_list) if bg_list else ""
        now_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        default_tpl = cfg.get("template", self.get_text("default_tpl"))

        def _base_card(**overrides):
            c = {
                "title": "",
                "name": name,
                "avatar": avatar,
                "bg_path": std_bg,
                "is_high_tier": False,
                "raw_amount_str": "",
                "raw_msg": "",
                "event_type": "sc",
                "source": "YouTube",
                "est_twd": 0,
                "timestamp": now_ts,
                "is_test": True,
            }
            c.update(overrides)
            return c

        # 順序與 EVENT_TEMPLATE_SPECS / TEMPLATE_KEYS 100% 一致
        if idx == 0:
            amt, msg = "150 TWD", "這是一則一般 SuperChat 測試留言。"
            card = _base_card(text=default_tpl.replace("{name}", name).replace("{amount}", amt).replace("{msg}", msg), raw_amount_str=amt, raw_msg=msg, est_twd=150)
        elif idx == 1:
            amt, msg = "5,000 TWD", "今天的直播很精彩，辛苦了，記得多喝水休息。"
            tpl = cfg.get("high_template", "感謝 {name} 大額贊助 {amount}\n{msg}")
            card = _base_card(title="", text=tpl.replace("{name}", name).replace("{amount}", amt).replace("{msg}", msg), bg_path=cfg.get("high_bg_path") or std_bg, is_high_tier=True, raw_amount_str=amt, raw_msg=msg, est_twd=5000)
        elif idx == 2:
            amt, msg = "500 小奇點", "這是一則 Twitch 小奇點測試留言。"
            tpl = cfg.get("twitch_template", default_tpl)
            card = _base_card(text=tpl.replace("{name}", name).replace("{amount}", amt).replace("{msg}", msg), raw_amount_str=amt, raw_msg=msg, event_type="twitch_bits", source="Twitch", est_twd=225)
        elif idx == 3:
            amt, msg = "300 TWD", "這是一則綠界贊助測試留言。"
            tpl = cfg.get("ecpay_template", default_tpl)
            card = _base_card(text=tpl.replace("{name}", name).replace("{amount}", amt).replace("{msg}", msg), avatar=default_avatar, raw_amount_str=amt, raw_msg=msg, event_type="ecpay", source="ECPay", est_twd=300)
        elif idx == 4:
            amt, msg = "500 TWD", "這是一則 HiveBee 贊助測試留言。"
            tpl = cfg.get("hivebee_template", default_tpl)
            card = _base_card(text=tpl.replace("{name}", name).replace("{amount}", amt).replace("{msg}", msg), raw_amount_str=amt, raw_msg=msg, event_type="hivebee", source="HiveBee", est_twd=500)
        elif idx == 5:
            amt, msg = "15 USD", "Thanks for the great stream!"
            tpl = cfg.get("bmac_template", default_tpl)
            card = _base_card(text=tpl.replace("{name}", name).replace("{amount}", amt).replace("{msg}", msg), avatar=default_avatar, raw_amount_str=amt, raw_msg=msg, event_type="bmac", source="BMAC", est_twd=480)
        elif idx == 6:
            t_txt, msg = "已成為會員 12 個月", "加入會員滿一年了，之後也會繼續支持。"
            tpl = cfg.get("milestone_template", "感謝 {name}\n{time}\n{msg}")
            card = _base_card(text=tpl.replace("{name}", name).replace("{time}", t_txt).replace("{msg}", msg), milestone_months=12, raw_time=t_txt, raw_msg=msg, event_type="milestone")
        elif idx == 7:
            cnt = "5"
            tpl = cfg.get("gift_template", "感謝 {name} 贈送了 {amount} 份會員")
            unit_price = min(self.member_tiers_cache.values()) if self.member_tiers_cache else 75
            card = _base_card(text=tpl.replace("{name}", name).replace("{amount}", cnt), gift_count=cnt, event_type="gift", est_twd=int(cnt) * unit_price)
        elif idx == 8:
            t_txt, msg = "已訂閱 6 個月", "訂閱滿 6 個月了，繼續支持頻道。"
            tpl = cfg.get("twitch_sub_template", cfg.get("milestone_template", "感謝 {name}\n{time}\n{msg}"))
            card = _base_card(text=tpl.replace("{name}", name).replace("{time}", t_txt).replace("{msg}", msg), milestone_months=6, raw_time=t_txt, raw_msg=msg, event_type="milestone", source="Twitch", est_twd=77)
        elif idx == 9:
            cnt = "10"
            tpl = cfg.get("twitch_gift_template", cfg.get("gift_template", "感謝 {name} 贈送了 {amount} 份訂閱"))
            card = _base_card(text=tpl.replace("{name}", name).replace("{amount}", cnt), gift_count=cnt, event_type="gift", source="Twitch", est_twd=int(cnt) * 77)
        else:
            raider = "友台實況主"
            msg = f"「{raider}」帶領了 128 位觀眾來到直播間，歡迎大家。"
            tpl = cfg.get("raid_template", "感謝 {name} 帶隊前來\n{msg}")
            card = _base_card(title="", name=raider, text=tpl.replace("{name}", raider).replace("{msg}", msg), bg_path=cfg.get("high_bg_path") or std_bg, is_high_tier=True, raw_amount_str="128 人降落", raw_msg=msg, event_type="raid")

        self.on_sc_received(card)
        if self.cards:
            self.card_list_widget.setCurrentRow(len(self.cards) - 1)

    # ==========================================
    # 設定檔與歷史資料讀寫 (原子寫入 + 安全背景巡檢)
    # ==========================================
    def save_config(self, sync: bool = False) -> None:
        yt_text = self.yt_input.text().strip() if hasattr(self, "yt_input") else self.saved_yt_input
        twitch_text = self.twitch_input.text().strip() if hasattr(self, "twitch_input") else self.saved_twitch_input
        ecpay_text = self.ecpay_input.text().strip() if hasattr(self, "ecpay_input") else self.saved_ecpay_url
        hb_text = self.hivebee_input.text().strip() if hasattr(self, "hivebee_input") else self.saved_hivebee_url
        bmac_text = self.bmac_input.text().strip() if hasattr(self, "bmac_input") else self.saved_bmac_token

        self.saved_yt_input = yt_text
        self.saved_twitch_input = twitch_text
        self.saved_ecpay_url = ecpay_text
        self.saved_hivebee_url = hb_text
        self.saved_bmac_token = bmac_text

        data = {
            "lang": self.current_lang,
            "active_slot": self.active_slot,
            "profiles": self.profiles,
            "yt_input": yt_text,
            "yt_cookies_path": self.saved_yt_cookies_path,
            "twitch_input": twitch_text,
            "ecpay_url": ecpay_text,
            "hivebee_url": hb_text,
            "bmac_token": bmac_text,
            "member_tiers_cache": self.member_tiers_cache,
            "return_alert_days": self.return_alert_days,
            "viewer_tag_colors": self.viewer_tag_colors,
            "window_positions": self.window_positions,
            "launch_preset": self.launch_preset,
            "backup_settings": self.backup_settings,
            "bgm_settings": self.bgm_engine.export_settings(),
            "ui_theme": self.ui_theme,
            "ui_animations_enabled": is_animations_enabled(),
            "active_global_theme_idx": self.active_global_theme_idx,
            "onboarding_done": self.onboarding_done,
            "tools_order": list(self.tools_order),
            "tools_hidden": list(self.tools_hidden),
            "update_settings": dict(get_update_cfg(self)),
        }
        if sync:
            if hasattr(self, "_save_cfg_timer"):
                self._save_cfg_timer.stop()
            self.storage.save_sync(CONFIG_FILE, data)
        else:
            self._pending_cfg_payload = data
            if not hasattr(self, "_save_cfg_timer"):
                self._save_cfg_timer = QTimer(self)
                self._save_cfg_timer.setSingleShot(True)
                self._save_cfg_timer.timeout.connect(self._flush_debounced_config)
            self._save_cfg_timer.start(220)

    def _flush_debounced_config(self) -> None:
        payload = getattr(self, "_pending_cfg_payload", None)
        if payload is not None:
            self._pending_cfg_payload = None
            self.storage.save_async(CONFIG_FILE, payload)

    def load_config(self) -> None:
        loaded = load_json_file(CONFIG_FILE)
        if not isinstance(loaded, dict):
            return
        self.current_lang = loaded.get("lang", "zh")
        if "profiles" in loaded and isinstance(loaded["profiles"], list):
            self.active_slot = loaded.get("active_slot", 0)
            self.profiles = []
            prefix = "存檔" if self.current_lang == "zh" else "Slot "
            for i, prof_data in enumerate(loaded["profiles"]):
                base = get_default_profile(f"{prefix}{i+1}", self.current_lang)
                if isinstance(prof_data, dict):
                    base.update(prof_data)
                self.profiles.append(base)
            if not self.profiles:
                self.profiles = [get_default_profile("存檔一", self.current_lang)]
            if not (0 <= self.active_slot < len(self.profiles)):
                self.active_slot = 0
        else:
            base = get_default_profile("存檔一", self.current_lang)
            base.update(loaded)
            self.profiles = [base]

        self.saved_yt_input = loaded.get("yt_input", "")
        self.saved_yt_cookies_path = loaded.get("yt_cookies_path", "")
        self.saved_ecpay_url = loaded.get("ecpay_url", "")
        self.saved_hivebee_url = loaded.get("hivebee_url", "")
        self.saved_bmac_token = loaded.get("bmac_token", "")
        self.saved_twitch_input = loaded.get("twitch_input", "")
        if isinstance(loaded.get("member_tiers_cache"), dict):
            self.member_tiers_cache.update(loaded["member_tiers_cache"])
        if isinstance(loaded.get("return_alert_days"), int):
            self.return_alert_days = max(1, loaded["return_alert_days"])
        if isinstance(loaded.get("viewer_tag_colors"), dict):
            self.viewer_tag_colors.update(loaded["viewer_tag_colors"])
        if isinstance(loaded.get("window_positions"), dict):
            self.window_positions.update(loaded["window_positions"])
        if isinstance(loaded.get("launch_preset"), dict):
            self.launch_preset.update(loaded["launch_preset"])
        if isinstance(loaded.get("backup_settings"), dict):
            self.backup_settings.update(loaded["backup_settings"])
        if isinstance(loaded.get("bgm_settings"), dict):
            self._loading_bgm_cfg = True
            try:
                self.bgm_engine.load_settings(loaded["bgm_settings"])
            finally:
                self._loading_bgm_cfg = False
        if isinstance(loaded.get("ui_theme"), str) and loaded["ui_theme"] in ("dark", "light"):
            self.ui_theme = loaded["ui_theme"]
        if isinstance(loaded.get("ui_animations_enabled"), bool):
            set_animations_enabled(loaded["ui_animations_enabled"])
        if isinstance(loaded.get("active_global_theme_idx"), int):
            self.active_global_theme_idx = max(0, min(5, int(loaded["active_global_theme_idx"])))
        if isinstance(loaded.get("onboarding_done"), bool):
            self.onboarding_done = loaded["onboarding_done"]
        else:
            # 舊版已有 config.json 視為已完成初次設定，不主動打擾老用戶
            self.onboarding_done = True
        if isinstance(loaded.get("tools_order"), list):
            self.tools_order = [str(x) for x in loaded["tools_order"]]
        if isinstance(loaded.get("tools_hidden"), list):
            self.tools_hidden = [str(x) for x in loaded["tools_hidden"]]
        self._normalize_tools_layout()
        if isinstance(loaded.get("update_settings"), dict):
            self.app_update_settings.update(loaded["update_settings"])

    def save_cards(self) -> None:
        self.storage.save_async(DATA_FILE, self.cards)
        self.refresh_all_previews()

    def save_revenue(self) -> None:
        self.storage.save_async(REVENUE_FILE, self.revenue_records)

    def load_cards(self) -> None:
        loaded = load_json_file(DATA_FILE)
        if not isinstance(loaded, list):
            return
        self.cards = loaded
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        for idx, c in enumerate(self.cards):
            c.pop("_cache_key", None)
            c.pop("_cached_lines", None)
            av_low = str(c.get("avatar") or "").lower()
            if "dicebear.com" in av_low or "cute_avatar_v1_" in av_low:
                c["avatar"] = get_pretty_test_avatar(idx)
            if not c.get("timestamp"):
                c["timestamp"] = now_str
            if "est_twd" not in c:
                if c.get("event_type") == "gift":
                    c["est_twd"] = int(c.get("gift_count", 1)) * 75
                else:
                    _, twd_val = parse_and_format_amount(c.get("raw_amount_str", ""))
                    c["est_twd"] = twd_val

    def _apply_repaired_titles(self, fixed_map: dict) -> None:
        changed = False
        for r in self.revenue_records:
            sid = r.get("session_id")
            if sid in fixed_map:
                r["session_title"] = fixed_map[sid]
                changed = True
        if changed:
            self.save_revenue()
            self._safe_refresh_revenue_ui()

    def load_revenue(self) -> None:
        loaded = load_json_file(REVENUE_FILE)
        if isinstance(loaded, list):
            self.revenue_records = loaded
        else:
            self.revenue_records = [c for c in self.cards if not c.get("is_test", False)]
            self.save_revenue()

        need_fix_vids = {
            str(r.get("session_id", ""))
            for r in self.revenue_records
            if len(str(r.get("session_id", ""))) == 11
            and (str(r.get("session_title", "")).startswith("YouTube 直播 (") or not r.get("session_title"))
        }
        if need_fix_vids:
            def _auto_repair():
                fixed = {}
                for vid in need_fix_vids:
                    real_t = fetch_youtube_video_title(vid)
                    if real_t:
                        fixed[vid] = real_t
                if fixed:
                    self.old_titles_repaired.emit(fixed)

            threading.Thread(target=_auto_repair, daemon=True).start()

    # ==========================================
    # VOD 批次與單部自動對帳系統（精簡單軌提示，不洗版）
    # ==========================================
    def _set_vod_inline_status(self, text: str) -> None:
        if hasattr(self, "home_lbl_yt_status") and self.chat_worker is None:
            self.home_lbl_yt_status.setText(text)
            self.home_lbl_yt_status.setStyleSheet(f"color: {ACCENT_BLUE}; font-size: 12px;")

    def start_vod_recovery_timer(self) -> None:
        self.show_toast("直播已結束，將於 30 分鐘後自動同步紀錄")
        self.vod_timer = QTimer(self)
        self.vod_timer.setSingleShot(True)
        self.vod_timer.timeout.connect(self.manual_vod_recovery)
        self.vod_timer.start(30 * 60 * 1000)

    def manual_vod_recovery(self) -> None:
        raw_input = self.yt_input.text().strip() or self.saved_yt_input
        if not raw_input:
            self.show_toast("❌ 請先輸入 YouTube 直播或頻道網址")
            return

        is_channel = any(x in raw_input for x in ["@", "/channel/", "/c/", "/user/"])
        is_video = any(x in raw_input for x in ["v=", "youtu.be/", "/live/"])

        if is_channel and not is_video:
            max_res, ok = QInputDialog.getInt(
                self,
                "頻道掃描設定",
                "請輸入要往回掃描的 VOD 數量：\n(建議 30~50，數字越大掃描越久)",
                30,
                1,
                500,
                1,
            )
            if not ok:
                return
            self.show_toast(f"正在掃描頻道紀錄（最多 {max_res} 部）...")
            self._set_vod_inline_status("掃描頻道歷史直播中...")
            self.scan_worker = ChannelScanWorker(raw_input, max_results=max_res)
            self.scan_worker.status_changed.connect(lambda txt, _col: self._set_vod_inline_status(txt))
            self.scan_worker.finished.connect(self.on_channel_scan_finished)
            self.scan_thread = threading.Thread(target=self.scan_worker.run, daemon=True)
            self.scan_thread.start()
            return

        match = re.search(r"(?:v=|youtu\.be/|/live/)([\w-]{11})", raw_input)
        vid = match.group(1) if match else (raw_input if len(raw_input) == 11 else None)
        if not vid:
            self.show_toast("❌ 找不到有效的影片 ID")
            return
        reply = QMessageBox.question(
            self,
            "VOD 補檔選項",
            "是否同時將本場 VOD 的所有聊天室留言、看台率與會員標籤\n一併統整寫入「觀眾管理」？（已存在的留言會自動去重）",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        self.batch_vod_import_chat = reply == QMessageBox.Yes
        self._batch_vod_total = 0
        self._batch_vod_done = 0
        self._batch_vod_cards = 0
        self._batch_vod_msgs = 0
        self._batch_vod_viewers = 0
        self.show_toast("正在匯入直播紀錄...")
        self.start_single_vod_recovery(vid, include_chat=self.batch_vod_import_chat)

    def on_channel_scan_finished(self, results: list) -> None:
        self._set_vod_inline_status("YouTube 待機中")
        if not results:
            self.show_toast("❌ 找不到歷史直播影片")
            return
        dialog = ChannelScanDialog(results, self)
        if dialog.exec_() == QDialog.Accepted:
            selected = dialog.selected_videos
            if not selected:
                return
            self.batch_vod_import_chat = bool(getattr(dialog, "import_chat_enabled", True))
            self.batch_vod_queue = [v["id"] for v in selected]
            self._batch_vod_total = len(self.batch_vod_queue)
            self._batch_vod_done = 0
            self._batch_vod_cards = 0
            self._batch_vod_msgs = 0
            self._batch_vod_viewers = 0
            self.show_toast(f"開始匯入 {self._batch_vod_total} 場直播紀錄...")
            self.process_next_batch_vod()

    def process_next_batch_vod(self) -> None:
        if self.batch_vod_queue:
            cur_idx = getattr(self, "_batch_vod_done", 0) + 1
            tot = getattr(self, "_batch_vod_total", len(self.batch_vod_queue))
            self._set_vod_inline_status(f"正在匯入直播紀錄 ({cur_idx}/{tot})...")
            self.start_single_vod_recovery(self.batch_vod_queue.pop(0), include_chat=self.batch_vod_import_chat)
        else:
            self._set_vod_inline_status("YouTube 待機中")
            tot = getattr(self, "_batch_vod_total", 0)
            cards_n = getattr(self, "_batch_vod_cards", 0)
            msgs_n = getattr(self, "_batch_vod_msgs", 0)
            parts = []
            if cards_n > 0:
                parts.append(f"贊助 {cards_n} 筆")
            if msgs_n > 0:
                parts.append(f"留言 {msgs_n:,} 則")
            summary = f"（{'、'.join(parts)}）" if parts else ""
            self.show_toast(f"✅ 已完成 {tot} 場直播紀錄匯入{summary}")
            self._batch_vod_total = 0

    def start_single_vod_recovery(self, vid: str, include_chat: bool = True) -> None:
        if self.vod_worker is not None:
            self.vod_worker.stop()
        self.vod_worker = VODRecoveryWorker(
            vid,
            self.get_active_profile,
            lambda: self.member_tiers_cache,
            include_chat=include_chat,
        )
        self.vod_worker.status_changed.connect(lambda txt, _col: self._set_vod_inline_status(txt))
        self.vod_worker.finished.connect(self.on_vod_finished)
        self.vod_thread = threading.Thread(target=self.vod_worker.run, daemon=True)
        self.vod_thread.start()

    def on_vod_finished(self, vid: str, title: str, recovered_cards: list, recovered_chats: list = None) -> None:
        thumb_url = f"https://img.youtube.com/vi/{vid}/mqdefault.jpg"
        added_count = 0
        if recovered_cards:
            existing_ids = {c["msg_id"] for c in self.revenue_records if c.get("msg_id")}
            for card in recovered_cards:
                mid = card.get("msg_id")
                if mid and mid not in existing_ids:
                    existing_ids.add(mid)
                    card["session_id"] = vid
                    card["session_title"] = title
                    card["session_thumb"] = thumb_url
                    self.revenue_records.append(card)
                    self.cards.append(card)
                    added_count += 1

            if added_count > 0:
                if len(self.cards) > 50:
                    self.cards = self.cards[-50:]
                self.save_revenue()
                self.save_cards()
                self.refresh_list_widget()
                self._safe_refresh_revenue_ui()

        imported_msgs = 0
        new_viewers = 0
        if recovered_chats:
            imported_msgs, new_viewers = self.audience_db.import_vod_messages_batch(
                session_id=vid,
                session_title=title,
                session_thumb=thumb_url,
                messages_list=recovered_chats,
            )
            if imported_msgs > 0:
                self._flush_audience_ui()

        if getattr(self, "_batch_vod_total", 0) > 0:
            self._batch_vod_done = getattr(self, "_batch_vod_done", 0) + 1
            self._batch_vod_cards = getattr(self, "_batch_vod_cards", 0) + added_count
            self._batch_vod_msgs = getattr(self, "_batch_vod_msgs", 0) + imported_msgs
            self._batch_vod_viewers = getattr(self, "_batch_vod_viewers", 0) + new_viewers
            self.process_next_batch_vod()
            return

        self._set_vod_inline_status("YouTube 待機中")
        parts = []
        if added_count > 0:
            parts.append(f"贊助 {added_count} 筆")
        if imported_msgs > 0:
            parts.append(f"留言 {imported_msgs:,} 則")

        if parts:
            self.show_toast(f"✅ 匯入完成（{'、'.join(parts)}）")
        else:
            self.show_toast("✅ 紀錄同步完成，無新增項目")

    # ==========================================
    # 完整資源清理與安全關閉
    # ==========================================
    def closeEvent(self, event) -> None:
        # 1. 停止所有背景 Worker
        for worker in (
            self.chat_worker,
            self.twitch_worker,
            self.ecpay_worker,
            self.hivebee_worker,
            self.bmac_worker,
            self.vod_worker,
        ):
            if worker is not None:
                worker.stop()

        # 2. 記憶開啟中懸浮視窗位置並關閉所有子視窗
        for key, w in (
            ("obs_waterfall", self.obs_window),
            ("obs_pb", self.pb_window),
            ("obs_kw", self.kw_window),
            ("obs_chat", self.live_chat_window),
            ("monitor_chat", self.monitor_chat_window),
            ("obs_interactive", self.interactive_obs_window),
            ("obs_checkin", self.checkin_obs_window),
            ("obs_wheel", self.wheel_obs_window),
            ("obs_vibe", self.vibe_obs_window),
            ("obs_terrarium", self.terrarium_obs_window),
            ("obs_lightstick", self.lightstick_obs_window),
            ("obs_time_capsule", self.time_capsule_obs_window),
            ("obs_postcard", self.postcard_obs_window),
            ("obs_fortune", self.fortune_obs_window),
        ):
            if w is not None and w.isVisible():
                self._save_window_pos(key, w)

        for win in (
            self.obs_window,
            self.obs_alert_window,
            self.pb_window,
            self.pb_settings_window,
            self.kw_window,
            self.kw_settings_window,
            self.live_chat_window,
            self.live_chat_settings_window,
            self.monitor_chat_window,
            self.interactive_window,
            self.interactive_obs_window,
            self.checkin_window,
            self.checkin_obs_window,
            self.wheel_window,
            self.wheel_obs_window,
            self.newspaper_window,
            self.vibe_window,
            self.vibe_obs_window,
            self.terrarium_window,
            self.terrarium_obs_window,
            self.lightstick_window,
            self.lightstick_obs_window,
            self.time_capsule_window,
            self.time_capsule_obs_window,
            self.postcard_window,
            self.postcard_obs_window,
            self.fortune_window,
            self.fortune_obs_window,
            self.bgm_manager_window,
            self.appearance_window,
        ):
            if win is not None:
                try:
                    win.close()
                except RuntimeError:
                    pass

        # 2.4. 關閉開台 BGM、轉盤與 v1.0 互動計時引擎
        if getattr(self, "bgm_engine", None) is not None:
            try:
                self.bgm_engine.shutdown()
            except Exception:
                pass
        if getattr(self, "wheel_engine", None) is not None:
            try:
                self.wheel_engine.shutdown()
            except Exception:
                pass
        for _eng_attr in ("vibe_engine",):
            _eng = getattr(self, _eng_attr, None)
            if _eng is not None:
                try:
                    _eng.shutdown()
                except Exception:
                    pass

        # 2.5. 關閉歌回控制台音訊引擎、獨立 OBS 視窗並保存視窗座標
        if getattr(self, "page_karaoke", None) is not None:
            try:
                self.page_karaoke.shutdown()
            except Exception:
                pass

        # 2.6. 強制關閉所有可能仍開啟中的子對話框（如收益報表、備份、觀眾管理、歌單海報、AI 視窗等）
        app_inst = QApplication.instance()
        if app_inst is not None:
            for top_w in list(app_inst.topLevelWidgets()):
                if top_w is self:
                    continue
                try:
                    top_w.close()
                except Exception:
                    pass

        # 3. 同步保存設定並等待所有原子背景寫入完成
        self.save_config(sync=True)
        self.storage.wait_all(timeout=3.0)

        # 3.5. 關閉前自動備份（若已啟用）
        try:
            if getattr(self, "backup_manager", None) and self.backup_settings.get("backup_on_exit", True):
                self.backup_manager.create_backup(tag="exit")
                self.save_config(sync=True)
        except Exception as e:
            print(f"[Backup] exit backup error: {e}")

        # 4. 關閉 SQLite 資料庫（先做 WAL checkpoint 清乾淨 -wal / -shm 暫存檔）
        if self.audience_db:
            try:
                self.audience_db.close()
            except Exception:
                pass

        event.accept()
        if app_inst is not None:
            QTimer.singleShot(0, app_inst.quit)


def _run_frozen_self_check(report_path: str) -> int:
    """獨立環境自檢（--self-check <json>）：驗證打包版內建 AI、GPU、音訊與隨附 ffmpeg/rubberband 全數可用。"""
    import json as _json
    import shutil as _shutil
    import subprocess as _sp

    report = {"ok": True, "errors": [], "checks": {}}
    # 先驗證啟動階段尚未預載 onnxruntime（延後載入優化生效）
    report["checks"]["ort_lazy_at_startup"] = "onnxruntime" not in sys.modules
    if "onnxruntime" in sys.modules:
        report["errors"].append("onnxruntime was eagerly loaded at startup instead of lazy-loaded")

    try:
        import onnxruntime as _ort

        providers = list(_ort.get_available_providers())
        report["checks"]["onnxruntime"] = {"version": _ort.__version__, "providers": providers}
        if "DmlExecutionProvider" not in providers and "CPUExecutionProvider" not in providers:
            report["errors"].append(f"onnxruntime has no usable providers: {providers}")
    except Exception as e:
        report["errors"].append(f"onnxruntime import failed: {e}")

    try:
        from karaoke_ai_lrc import _install_lightweight_fw_audio_shim

        _install_lightweight_fw_audio_shim()
        import ctranslate2 as _ct2
        import faster_whisper as _fw

        vad_path = os.path.join(os.path.dirname(_fw.__file__), "assets", "silero_vad_v6.onnx")
        report["checks"]["whisper"] = {
            "ct2": _ct2.__version__,
            "cuda_devices": int(_ct2.get_cuda_device_count()),
            "silero_vad_exists": os.path.isfile(vad_path),
        }
        if not os.path.isfile(vad_path):
            report["errors"].append(f"Missing silero_vad_v6.onnx at {vad_path}")
    except Exception as e:
        report["errors"].append(f"faster_whisper/ctranslate2 failed: {e}")

    for mod_name in ("numpy", "soundfile", "sounddevice", "yt_dlp", "requests"):
        try:
            __import__(mod_name)
            report["checks"][mod_name] = True
        except Exception as e:
            report["checks"][mod_name] = False
            report["errors"].append(f"Module {mod_name} failed: {e}")

    ff = _shutil.which("ffmpeg")
    fp = _shutil.which("ffprobe")
    report["checks"]["ffmpeg"] = ff or ""
    report["checks"]["ffprobe"] = fp or ""
    if not ff:
        report["errors"].append("ffmpeg not found in PATH")
    else:
        try:
            p = _sp.run([ff, "-version"], capture_output=True, text=True, creationflags=_sp.CREATE_NO_WINDOW if os.name == "nt" else 0, timeout=10)
            if p.returncode != 0:
                report["errors"].append(f"ffmpeg -version exited with {p.returncode}")
            p2 = _sp.run([ff, "-filters"], capture_output=True, text=True, creationflags=_sp.CREATE_NO_WINDOW if os.name == "nt" else 0, timeout=10)
            report["checks"]["ffmpeg_rubberband"] = "rubberband" in (p2.stdout or "")
        except Exception as e:
            report["errors"].append(f"ffmpeg execution failed: {e}")

    try:
        import karaoke_ai_lrc as _lrc
        import karaoke_ai_vocal as _voc
        import karaoke_db as _kdb
        from karaoke_panel import AILrcGeneratorDialog as _AILrcDlg

        report["checks"]["karaoke_base_dir"] = _kdb.BASE_DIR
        report["checks"]["ai_vocal_available"] = bool(_voc.is_ai_vocal_available())
        report["checks"]["ai_lrc_available"] = bool(_lrc.is_ai_lrc_available())
        report["checks"]["cuda_runtime_ready"] = bool(_lrc.is_cuda_runtime_ready())
        if not _voc.is_ai_vocal_available():
            report["errors"].append("is_ai_vocal_available() returned False")
        if not _lrc.is_ai_lrc_available():
            report["errors"].append("is_ai_lrc_available() returned False")

        # 實際建構 AI 對拍對話框驗證 UI 與所有引用符號無 NameError / AttributeError，並確認隨附字體已鎖定載入
        _qapp = QApplication.instance() or QApplication([])
        from karaoke_overlays import register_bundled_fonts as _reg_fonts, resolve_default_lyrics_font as _res_font
        _reg_fonts()
        _resolved_font = _res_font()
        report["checks"]["bundled_lyrics_font"] = _resolved_font
        if _resolved_font not in ("源樣明體月 SB", "GenYoMin2 TW SB", "GenYoMin2 TW"):
            report["errors"].append(f"Bundled GenYoMin2-SB font failed to load: resolved={_resolved_font}")
        _dlg = _AILrcDlg({"id": 0, "title": "self-check", "audio_path": "", "lrc_text": "", "tags": []})
        _dlg.close()
        _dlg.deleteLater()
        report["checks"]["ai_lrc_dialog_ok"] = True
    except Exception as e:
        report["errors"].append(f"karaoke modules failed: {e}")

    report["ok"] = len(report["errors"]) == 0
    if report_path:
        with open(report_path, "w", encoding="utf-8") as f:
            _json.dump(report, f, ensure_ascii=False, indent=2)
    return 0 if report["ok"] else 1


def _install_global_excepthook() -> None:
    """攔截 PyQt5 slot 未捕捉異常，寫入 crash.log 並顯示錯誤對話框，避免 Qt5Core.dll 直接強制閃退。"""
    import traceback as _tb

    def _hook(exc_type, exc_value, exc_tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        tb_txt = "".join(_tb.format_exception(exc_type, exc_value, exc_tb))
        try:
            with open("crash.log", "a", encoding="utf-8") as f:
                f.write(f"\n=== {datetime.now().isoformat()} ===\n{tb_txt}\n")
        except Exception:
            pass
        try:
            app_inst = QApplication.instance()
            if app_inst is not None:
                QMessageBox.critical(
                    None,
                    "發生未預期錯誤",
                    f"操作過程中發生例外（已寫入 crash.log）：\n\n{exc_type.__name__}: {exc_value}",
                )
        except Exception:
            pass

    sys.excepthook = _hook


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        idx = sys.argv.index("--self-check")
        rep = sys.argv[idx + 1] if idx + 1 < len(sys.argv) else ""
        sys.exit(_run_frozen_self_check(rep))
    _install_global_excepthook()
    app = QApplication(sys.argv)
    try:
        from karaoke_overlays import register_bundled_fonts as _reg_bundled_fonts
        _reg_bundled_fonts()
    except Exception:
        pass
    if os.path.exists(ICON_FILE):
        app.setWindowIcon(QIcon(ICON_FILE))
    win = SCApp()
    win.show()
    sys.exit(app.exec_())
