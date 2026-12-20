import copy
import os

from PyQt5.QtCore import QPoint, QRectF, QSize, Qt, QTimer
from PyQt5.QtGui import QColor, QFont, QFontDatabase, QFontMetrics, QIcon, QPainter, QPainterPath, QPen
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
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from config import ICON_FILE
from icons import get_duotone_icon, get_duotone_pixmap
from number_animator import ANIM_STYLE_OPTIONS, AnimatedNumberState, draw_animated_number
from preset_styles import StylePresetBar, draw_jp_card_frame, get_default_preset_data, resolve_preset_path
from theme import (
    ACCENT_BLUE,
    ACCENT_CYAN,
    BG_CRUST,
    BORDER_SUBTLE,
    DANGER_BTN_STYLE,
    MAIN_STYLESHEET,
    PRIMARY_BTN_STYLE,
    SUB_TAB_STYLE,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SUB,
    make_card_frame,
)
from utils import get_cached_badge, get_cached_bg
from widgets_common import LabeledSliderWidget, NoFocusItemDelegate


def _default_kw_style(name: str = "早安台") -> dict:
    base = {
        "name": name,
        "enabled": True,
        "keywords": ["早安", "おはよう", "GM"],
        "count": 0,
        "unique_per_viewer": False,
        "anim_style": "roll",
        "width": 350,
        "height": 96,
        "corner_radius": 24,
        "bg_color": "#141827",
        "bg_alpha": 208,
        "border_color": "#7aa2f7",
        "border_width": 1.6,
        "bg_path": "",
        "bg_opacity": 100,
        "prefix": "早安：",
        "purpose": "聊天室輸入「早安」累計打卡",
        "font_family": "源樣明體月 SB",
        "font_size": 32,
        "text_color": "#eef4ff",
        "enable_shadow": True,
        "text_x": 102,
        "text_y": 24,
        "stickers": [],
    }
    base.update(get_default_preset_data("keyword_counter"))
    return base


def get_kw_list(main_app) -> list:
    cfg = main_app.get_active_profile()
    if "keyword_counters" not in cfg or not isinstance(cfg["keyword_counters"], list) or not cfg["keyword_counters"]:
        old = cfg.get("keyword_counter")
        base = _default_kw_style("早安台")
        if isinstance(old, dict):
            base.update({k: v for k, v in old.items() if k in base})
            if old.get("image_path"):
                base["stickers"].append(
                    {
                        "path": old["image_path"],
                        "x": 16,
                        "y": 18,
                        "size": old.get("image_size", 64),
                        "front": True,
                    }
                )
        cfg["keyword_counters"] = [base]
        cfg["kw_active_index"] = 0
    return cfg["keyword_counters"]


def get_kw_cfg(main_app) -> dict:
    cfg = main_app.get_active_profile()
    kw_list = get_kw_list(main_app)
    idx = cfg.get("kw_active_index", 0)
    if not (0 <= idx < len(kw_list)):
        idx = 0
        cfg["kw_active_index"] = 0
    return kw_list[idx]


def render_keyword_counter(
    painter: QPainter,
    kw: dict,
    offset_x: float = 0,
    offset_y: float = 0,
    highlight_rect=None,
    anim_state: AnimatedNumberState = None,
) -> None:
    w = kw.get("width", 360)
    h = kw.get("height", 110)
    radius = kw.get("corner_radius", 16)

    painter.save()
    painter.translate(offset_x, offset_y)

    bg_alpha = int(kw.get("bg_alpha", 0))
    frame_style = kw.get("frame_style", "classic")
    if bg_alpha > 0 or frame_style != "classic":
        outer_path = draw_jp_card_frame(
            painter,
            QRectF(0, 0, w, h),
            frame_style=frame_style,
            bg_color=kw.get("bg_color", "#16181c"),
            bg_alpha=bg_alpha,
            border_color=kw.get("border_color", "#7aa2f7"),
            border_width=float(kw.get("border_width", 0.0) or 0.0),
            corner_radius=float(radius),
            accent_color=kw.get("accent_color", "#c83e37"),
            title_tag="01. COUNTER",
            compact=True,
        )
    else:
        outer_path = QPainterPath()
        outer_path.addRoundedRect(0, 0, w, h, radius, radius)

    bg_path = kw.get("bg_path", "")
    if bg_path and os.path.exists(bg_path):
        cached_bg = get_cached_bg(bg_path, w, h)
        if cached_bg and not cached_bg.isNull():
            painter.save()
            painter.setClipPath(outer_path)
            painter.setOpacity(kw.get("bg_opacity", 100) / 100.0)
            painter.drawPixmap(0, 0, cached_bg)
            painter.restore()

    stickers = kw.get("stickers", [])

    def _draw_stickers(front_layer: bool):
        for st in stickers:
            if bool(st.get("front", True)) != front_layer:
                continue
            p = resolve_preset_path(st.get("path", ""))
            if not p or not os.path.exists(p):
                continue
            sz = int(st.get("size", 72))
            pix = get_cached_badge(p, sz, sz)
            if pix and not pix.isNull():
                painter.drawPixmap(int(st.get("x", 16)), int(st.get("y", 18)), pix)

    _draw_stickers(False)

    is_ed = str(frame_style).startswith("ed_")
    font = QFont(kw.get("font_family", "微軟正黑體"), kw.get("font_size", 26), QFont.Normal if is_ed else QFont.Bold)
    if is_ed:
        font.setLetterSpacing(QFont.AbsoluteSpacing, 2.0)
    painter.setFont(font)
    fm = QFontMetrics(font)
    prefix = kw.get("prefix", "早安：")
    count_val = int(kw.get("count", 0))
    text = f"{prefix}{count_val}"
    tx = int(kw.get("text_x", 110))
    ty = int(kw.get("text_y", 32))
    t_rect = QRectF(tx, ty, max(fm.horizontalAdvance(text) + 40, w - tx), fm.height())
    text_color = QColor(kw.get("text_color", "#ffffff"))
    enable_shadow = bool(kw.get("enable_shadow", True))

    if anim_state is not None:
        draw_animated_number(
            painter=painter,
            rect=t_rect,
            state=anim_state,
            style=kw.get("anim_style", "roll"),
            font=font,
            text_color=text_color,
            prefix=prefix,
            suffix="",
            use_commas=False,
            align_center=False,
            enable_shadow=enable_shadow,
        )
    else:
        if enable_shadow:
            painter.setPen(QColor("#000000"))
            painter.drawText(t_rect.translated(2, 2), Qt.AlignLeft | Qt.AlignVCenter, text)
        painter.setPen(text_color)
        painter.drawText(t_rect, Qt.AlignLeft | Qt.AlignVCenter, text)

    # 計數目的／副標說明（直接顯示於 OBS 懸浮視窗底部，留空則隱藏）
    purpose = str(kw.get("purpose", "") or "").strip()
    if purpose:
        pad_l = 30 if str(frame_style) == "ed_split" else (18 if is_ed else 16)
        pad_r = 18 if is_ed else 16
        div_y = float(h) - 31.0
        p_col = QColor(text_color)
        p_col.setAlpha(168)
        if div_y > 26:
            line_c = QColor(text_color)
            line_c.setAlpha(38)
            painter.setPen(QPen(line_c, 0.8))
            painter.drawLine(int(pad_l), int(div_y), int(w - pad_r), int(div_y))
        p_font = QFont(kw.get("font_family", "微軟正黑體"), 10, QFont.Normal)
        if is_ed:
            p_font.setLetterSpacing(QFont.AbsoluteSpacing, 0.9)
        p_fm = QFontMetrics(p_font)
        p_rect = QRectF(pad_l, div_y + 3.0, max(40.0, w - pad_l - pad_r), 22.0)
        elided_p = p_fm.elidedText(purpose, Qt.ElideRight, int(p_rect.width()))
        painter.setFont(p_font)
        if enable_shadow and not is_ed:
            painter.setPen(QColor(0, 0, 0, 150))
            painter.drawText(p_rect.translated(1, 1), Qt.AlignLeft | Qt.AlignVCenter, elided_p)
        painter.setPen(p_col)
        painter.drawText(p_rect, Qt.AlignLeft | Qt.AlignVCenter, elided_p)

    _draw_stickers(True)

    if highlight_rect is not None:
        painter.setPen(QPen(QColor("#89b4fa"), 1.5, Qt.DashLine))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(highlight_rect)

    painter.restore()


class OBSKeywordCounterWindow(QWidget):
    def __init__(self, main_app):
        super().__init__()
        self.main_app = main_app
        self.setWindowTitle("OBS_Keyword_Counter")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAutoFillBackground(False)
        self.drag_position = None
        self.pad = 60

        self.anim_state = AnimatedNumberState()
        self.anim_timer = QTimer(self)
        self.anim_timer.timeout.connect(self._on_anim_tick)
        self.refresh_display()

    def _on_anim_tick(self) -> None:
        if not self.anim_state.tick():
            self.anim_timer.stop()
        self.update()

    def refresh_display(self) -> None:
        kw = get_kw_cfg(self.main_app)
        self.resize(kw.get("width", 360) + self.pad * 2, kw.get("height", 110) + self.pad * 2)
        if self.anim_state.set_target(kw.get("count", 0), style=kw.get("anim_style", "roll")):
            if not self.anim_timer.isActive():
                self.anim_timer.start(16)
        self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.drag_position = event.globalPos() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if event.buttons() == Qt.LeftButton and self.drag_position:
            self.move(event.globalPos() - self.drag_position)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self.drag_position = None
        event.accept()

    def paintEvent(self, event) -> None:
        kw = get_kw_cfg(self.main_app)
        painter = QPainter(self)
        # 強制以透明清除畫布，徹底杜絕 Windows / OBS 擷取產生黑底殘影
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.fillRect(self.rect(), Qt.transparent)
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        render_keyword_counter(painter, kw, self.pad, self.pad, anim_state=self.anim_state)

    def _sync_settings_count(self, new_val: int) -> None:
        dlg = getattr(self.main_app, "kw_settings_window", None)
        if dlg is not None and hasattr(dlg, "spin_count"):
            try:
                dlg.spin_count.blockSignals(True)
                dlg.spin_count.setValue(int(new_val))
                dlg.spin_count.blockSignals(False)
                if hasattr(dlg, "preview"):
                    dlg.preview.update()
            except RuntimeError:
                pass

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        act_plus = menu.addAction("計數 +1 測試")
        act_reset = menu.addAction("歸零計數器")
        menu.addSeparator()
        act_close = menu.addAction("關閉計數器視窗")
        chosen = menu.exec_(event.globalPos())
        if chosen == act_plus:
            kw = get_kw_cfg(self.main_app)
            new_val = int(kw.get("count", 0)) + 1
            kw["count"] = new_val
            self.refresh_display()
            self._sync_settings_count(new_val)
            if hasattr(self.main_app, "save_config"):
                self.main_app.save_config()
        elif chosen == act_reset:
            kw = get_kw_cfg(self.main_app)
            kw["count"] = 0
            if hasattr(self.main_app, "kw_counted_viewers"):
                self.main_app.kw_counted_viewers.clear()
            self.refresh_display()
            self._sync_settings_count(0)
            if hasattr(self.main_app, "save_config"):
                self.main_app.save_config()
        elif chosen == act_close:
            self.close()

    def closeEvent(self, event) -> None:
        self.anim_timer.stop()
        if hasattr(self.main_app, "on_kw_window_closed"):
            self.main_app.on_kw_window_closed()
        event.accept()


class KeywordCounterPreviewWidget(QWidget):
    def __init__(self, settings_dialog):
        super().__init__()
        self.dlg = settings_dialog
        self.setMinimumSize(560, 220)
        self.setMouseTracking(True)
        self.dragging = None
        self.drag_offset = QPoint(0, 0)
        self.highlight_rect = None

        self.anim_state = AnimatedNumberState()
        self.anim_timer = QTimer(self)
        self.anim_timer.timeout.connect(self._on_anim_tick)

    def _on_anim_tick(self) -> None:
        if not self.anim_state.tick():
            self.anim_timer.stop()
        self.update()

    def trigger_count_animation(self, new_val: int, style: str, force_replay: bool = False) -> None:
        if self.anim_state.set_target(new_val, style=style, force_replay=force_replay):
            if not self.anim_timer.isActive():
                self.anim_timer.start(16)
        self.update()

    def reset_anim_snap(self, val: int) -> None:
        self.anim_timer.stop()
        self.anim_state = AnimatedNumberState()
        self.anim_state.set_target(val, style="none")
        self.update()

    def get_origin(self):
        kw = self.dlg.current_kw
        if not kw:
            return 0, 0
        return (self.width() - kw.get("width", 360)) / 2, (self.height() - kw.get("height", 110)) / 2

    def _get_text_rect(self, kw) -> QRectF:
        font = QFont(kw.get("font_family", "微軟正黑體"), kw.get("font_size", 34), QFont.Bold)
        fm = QFontMetrics(font)
        text = f"{kw.get('prefix', '早安：')}{kw.get('count', 0)}"
        return QRectF(kw.get("text_x", 110), kw.get("text_y", 32), max(60, fm.horizontalAdvance(text) + 10), fm.height())

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.LeftButton or not self.dlg.current_kw:
            return
        kw = self.dlg.current_kw
        ox, oy = self.get_origin()
        cx, cy = event.pos().x() - ox, event.pos().y() - oy

        stickers = kw.get("stickers", [])
        for i in reversed(range(len(stickers))):
            st = stickers[i]
            sz = int(st.get("size", 72))
            rect = QRectF(st.get("x", 16), st.get("y", 18), sz, sz)
            if rect.contains(cx, cy):
                self.dragging = ("sticker", i)
                self.drag_offset = QPoint(int(cx - st.get("x", 16)), int(cy - st.get("y", 18)))
                self.highlight_rect = rect
                self.dlg.sticker_list.setCurrentRow(i)
                self.update()
                return

        t_rect = self._get_text_rect(kw)
        if t_rect.contains(cx, cy):
            self.dragging = ("text", 0)
            self.drag_offset = QPoint(int(cx - kw.get("text_x", 110)), int(cy - kw.get("text_y", 32)))
            self.highlight_rect = t_rect
            self.update()

    def mouseMoveEvent(self, event) -> None:
        if not self.dragging or not (event.buttons() & Qt.LeftButton) or not self.dlg.current_kw:
            return
        kw = self.dlg.current_kw
        ox, oy = self.get_origin()
        cx, cy = event.pos().x() - ox, event.pos().y() - oy

        kind, idx = self.dragging
        if kind == "sticker":
            stickers = kw.get("stickers", [])
            if 0 <= idx < len(stickers):
                nx = int(cx - self.drag_offset.x())
                ny = int(cy - self.drag_offset.y())
                stickers[idx]["x"] = nx
                stickers[idx]["y"] = ny
                self.dlg.st_x_ctrl.setValue(nx)
                self.dlg.st_y_ctrl.setValue(ny)
                self.highlight_rect = QRectF(nx, ny, stickers[idx].get("size", 72), stickers[idx].get("size", 72))
        elif kind == "text":
            nx = int(cx - self.drag_offset.x())
            ny = int(cy - self.drag_offset.y())
            kw["text_x"] = nx
            kw["text_y"] = ny
            self.dlg.txt_x_ctrl.setValue(nx)
            self.dlg.txt_y_ctrl.setValue(ny)
            self.highlight_rect = self._get_text_rect(kw)

        self.dlg.sync_obs_and_preview()

    def mouseReleaseEvent(self, event) -> None:
        if self.dragging:
            self.dragging = None
            self.highlight_rect = None
            self.dlg.main_app.save_config()
            self.update()

    def paintEvent(self, event) -> None:
        if not self.dlg.current_kw:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        ox, oy = self.get_origin()
        render_keyword_counter(painter, self.dlg.current_kw, ox, oy, self.highlight_rect, anim_state=self.anim_state)


class KeywordCounterSettingsDialog(QWidget):
    def __init__(self, main_app):
        super().__init__()
        self.main_app = main_app
        self.setWindowTitle("關鍵字計數器工作室 (Keyword Counter Studio)")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.resize(1020, 780)
        self.setStyleSheet(MAIN_STYLESHEET + SUB_TAB_STYLE)

        self.current_kw = None
        self.is_loading = True

        main_h = QHBoxLayout(self)
        main_h.setContentsMargins(16, 16, 16, 16)
        main_h.setSpacing(14)

        def _make_sec_card(icon_name: str, tone: str, title: str, title_color: str = TEXT_PRIMARY):
            card = make_card_frame()
            v = QVBoxLayout(card)
            v.setContentsMargins(14, 12, 14, 12)
            v.setSpacing(10)
            hdr = QHBoxLayout()
            hdr.setSpacing(7)
            ico = QLabel()
            ico.setPixmap(get_duotone_pixmap(icon_name, 16, tone))
            lbl = QLabel(title)
            lbl.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {title_color};")
            hdr.addWidget(ico)
            hdr.addWidget(lbl)
            hdr.addStretch()
            v.addLayout(hdr)
            return card, v, hdr

        # === 左側：樣式存檔卡片 ===
        left_card, left_v, _lhdr = _make_sec_card("counter", "cyan", "已儲存樣式", ACCENT_CYAN)
        left_card.setFixedWidth(232)

        self.style_list = QListWidget()
        self.style_list.setItemDelegate(NoFocusItemDelegate(self.style_list))
        self.style_list.setFocusPolicy(Qt.NoFocus)
        self.style_list.currentRowChanged.connect(self.on_select_style)
        left_v.addWidget(self.style_list, 1)

        s_btn_row = QHBoxLayout()
        s_btn_row.setSpacing(6)
        btn_add_style = QPushButton(" 新增")
        btn_add_style.setIcon(get_duotone_icon("plus", 14, "green"))
        btn_add_style.setIconSize(QSize(14, 14))
        btn_add_style.setFixedHeight(32)
        btn_add_style.clicked.connect(self.add_style)

        btn_dup_style = QPushButton(" 複製")
        btn_dup_style.setIcon(get_duotone_icon("layers", 14, "blue"))
        btn_dup_style.setIconSize(QSize(14, 14))
        btn_dup_style.setFixedHeight(32)
        btn_dup_style.clicked.connect(self.duplicate_style)
        s_btn_row.addWidget(btn_add_style, 1)
        s_btn_row.addWidget(btn_dup_style, 1)
        left_v.addLayout(s_btn_row)

        btn_del_style = QPushButton(" 刪除樣式")
        btn_del_style.setIcon(get_duotone_icon("trash", 14, "rose"))
        btn_del_style.setIconSize(QSize(14, 14))
        btn_del_style.setFixedHeight(32)
        btn_del_style.setStyleSheet(DANGER_BTN_STYLE)
        btn_del_style.clicked.connect(self.delete_style)
        left_v.addWidget(btn_del_style)

        # === 右側：預覽舞台 + 三分頁設定 ===
        right_v = QVBoxLayout()
        right_v.setSpacing(12)

        prev_card, pv, prev_hdr = _make_sec_card("layers", "blue", "即時互動預覽", ACCENT_BLUE)
        lbl_drag = QLabel("拖曳文字與貼紙調整座標")
        lbl_drag.setStyleSheet(
            f"font-size: 11px; color: {TEXT_MUTED}; background-color: {BG_CRUST}; "
            f"border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; padding: 2px 8px;"
        )
        btn_quick_plus = QPushButton(" +1 測試")
        btn_quick_plus.setIcon(get_duotone_icon("plus", 13, "green"))
        btn_quick_plus.setIconSize(QSize(13, 13))
        btn_quick_plus.setFixedHeight(26)
        btn_quick_plus.setStyleSheet("font-size: 11px; padding: 1px 8px;")
        btn_quick_plus.clicked.connect(lambda: self.spin_count.setValue(self.spin_count.value() + 1))

        btn_quick_minus = QPushButton("-1")
        btn_quick_minus.setFixedHeight(26)
        btn_quick_minus.setStyleSheet("font-size: 11px; padding: 1px 8px;")
        btn_quick_minus.clicked.connect(lambda: self.spin_count.setValue(max(0, self.spin_count.value() - 1)))

        btn_quick_reset = QPushButton(" 歸零")
        btn_quick_reset.setIcon(get_duotone_icon("refresh", 13, "rose"))
        btn_quick_reset.setIconSize(QSize(13, 13))
        btn_quick_reset.setFixedHeight(26)
        btn_quick_reset.setStyleSheet(DANGER_BTN_STYLE)
        btn_quick_reset.clicked.connect(self.reset_count)

        prev_hdr.addWidget(lbl_drag)
        prev_hdr.addWidget(btn_quick_plus)
        prev_hdr.addWidget(btn_quick_minus)
        prev_hdr.addWidget(btn_quick_reset)

        stage_well = QFrame()
        stage_well.setStyleSheet(
            f"QFrame {{ background-color: {BG_CRUST}; border: 1px dashed {BORDER_SUBTLE}; border-radius: 0px; }}"
        )
        sw_v = QVBoxLayout(stage_well)
        sw_v.setContentsMargins(6, 6, 6, 6)
        self.preview = KeywordCounterPreviewWidget(self)
        sw_v.addWidget(self.preview)
        pv.addWidget(stage_well)
        right_v.addWidget(prev_card)

        self.preset_bar = StylePresetBar(
            self.main_app,
            "keyword_counter",
            self._capture_style_preset,
            self._apply_style_preset,
        )
        right_v.addWidget(self.preset_bar)

        self.tabs = QTabWidget()
        self.tabs.setIconSize(QSize(15, 15))

        def _make_scroll_tab():
            sc = QScrollArea()
            sc.setWidgetResizable(True)
            sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            sc.setStyleSheet("QScrollArea { border: none; background: transparent; }")
            w = QWidget()
            w.setStyleSheet("background: transparent;")
            lay = QVBoxLayout(w)
            lay.setContentsMargins(2, 10, 4, 8)
            lay.setSpacing(10)
            sc.setWidget(w)
            return sc, lay

        # Tab 1: 計數與偵測
        tab1, t1_v = _make_scroll_tab()
        c_basic, cb_v, _cb_h = _make_sec_card("settings", "blue", "基本設定與計數控制", TEXT_PRIMARY)

        r_name = QHBoxLayout()
        r_name.setSpacing(10)
        lbl_nm = QLabel("樣式名稱")
        lbl_nm.setStyleSheet(f"color: {TEXT_SUB}; font-size: 12px;")
        self.edit_style_name = QLineEdit()
        self.edit_style_name.setFixedHeight(32)
        self.edit_style_name.textChanged.connect(self.on_style_name_changed)
        self.chk_enabled = QCheckBox("啟用聊天室自動偵測")
        self.chk_enabled.stateChanged.connect(self.save_from_ui)
        self.chk_unique = QCheckBox("每人限計一次 (防洗版)")
        self.chk_unique.stateChanged.connect(self.save_from_ui)
        r_name.addWidget(lbl_nm)
        r_name.addWidget(self.edit_style_name, 1)
        r_name.addWidget(self.chk_enabled)
        r_name.addWidget(self.chk_unique)
        cb_v.addLayout(r_name)

        r_purp = QHBoxLayout()
        r_purp.setSpacing(10)
        lbl_purp = QLabel("計數目的")
        lbl_purp.setStyleSheet(f"color: {TEXT_SUB}; font-size: 12px;")
        self.edit_purpose = QLineEdit()
        self.edit_purpose.setFixedHeight(32)
        self.edit_purpose.setPlaceholderText("顯示於 OBS 浮窗的用途說明（例如：滿 100 次加唱一首，留空則不顯示）")
        self.edit_purpose.textChanged.connect(self.save_from_ui)
        r_purp.addWidget(lbl_purp)
        r_purp.addWidget(self.edit_purpose, 1)
        cb_v.addLayout(r_purp)

        r_cnt = QHBoxLayout()
        r_cnt.setSpacing(10)
        lbl_cnt = QLabel("目前計數")
        lbl_cnt.setStyleSheet(f"color: {TEXT_SUB}; font-size: 12px;")
        self.spin_count = QSpinBox()
        self.spin_count.setRange(0, 999999)
        self.spin_count.setFixedSize(120, 32)
        self.spin_count.valueChanged.connect(self.save_from_ui)
        lbl_anim = QLabel("數字跳動動畫")
        lbl_anim.setStyleSheet(f"color: {TEXT_SUB}; font-size: 12px;")
        self.combo_anim_style = QComboBox()
        self.combo_anim_style.setFixedHeight(32)
        for key, label in ANIM_STYLE_OPTIONS:
            self.combo_anim_style.addItem(label, key)
        self.combo_anim_style.currentIndexChanged.connect(self.on_anim_style_changed)

        btn_preview_anim = QPushButton(" 預覽動畫")
        btn_preview_anim.setIcon(get_duotone_icon("play", 13, "cyan"))
        btn_preview_anim.setIconSize(QSize(13, 13))
        btn_preview_anim.setFixedHeight(32)
        btn_preview_anim.setCursor(Qt.PointingHandCursor)
        btn_preview_anim.setToolTip("在上方即時預覽區播放一次目前選擇的數字跳動動畫（不會改變實際計數）")
        btn_preview_anim.clicked.connect(self.preview_current_animation)

        r_cnt.addWidget(lbl_cnt)
        r_cnt.addWidget(self.spin_count)
        r_cnt.addSpacing(8)
        r_cnt.addWidget(lbl_anim)
        r_cnt.addWidget(self.combo_anim_style, 1)
        r_cnt.addWidget(btn_preview_anim)
        cb_v.addLayout(r_cnt)
        t1_v.addWidget(c_basic)

        c_kw, ckw_v, _ckw_h = _make_sec_card("chat", "cyan", "偵測關鍵字詞庫", ACCENT_CYAN)
        kw_add_row = QHBoxLayout()
        kw_add_row.setSpacing(8)
        self.kw_input = QLineEdit()
        self.kw_input.setFixedHeight(32)
        self.kw_input.setPlaceholderText("輸入偵測單詞（可用逗號一次加多個，如：早安, おはよう, GM）")
        self.kw_input.returnPressed.connect(self.add_keywords)
        btn_add_kw = QPushButton(" 新增單詞")
        btn_add_kw.setIcon(get_duotone_icon("plus", 14, "blue"))
        btn_add_kw.setIconSize(QSize(14, 14))
        btn_add_kw.setFixedHeight(32)
        btn_add_kw.setStyleSheet(PRIMARY_BTN_STYLE)
        btn_add_kw.clicked.connect(self.add_keywords)
        btn_del_kw = QPushButton(" 刪除所選")
        btn_del_kw.setIcon(get_duotone_icon("trash", 14, "rose"))
        btn_del_kw.setIconSize(QSize(14, 14))
        btn_del_kw.setFixedHeight(32)
        btn_del_kw.setStyleSheet(DANGER_BTN_STYLE)
        btn_del_kw.clicked.connect(self.delete_selected_keywords)
        kw_add_row.addWidget(self.kw_input, 1)
        kw_add_row.addWidget(btn_add_kw)
        kw_add_row.addWidget(btn_del_kw)
        ckw_v.addLayout(kw_add_row)

        self.kw_list = QListWidget()
        self.kw_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.kw_list.setItemDelegate(NoFocusItemDelegate(self.kw_list))
        self.kw_list.setFocusPolicy(Qt.NoFocus)
        self.kw_list.setMinimumHeight(130)
        ckw_v.addWidget(self.kw_list, 1)
        t1_v.addWidget(c_kw, 1)

        # Tab 2: 背景與文字
        tab2, t2_v = _make_scroll_tab()
        c_bg, cbg_v, _cbg_h = _make_sec_card("palette", "blue", "畫布尺寸與透明背景", ACCENT_BLUE)

        size_row = QHBoxLayout()
        size_row.setSpacing(12)
        self.w_ctrl = LabeledSliderWidget("寬度 W", 120, 1000, 360)
        self.h_ctrl = LabeledSliderWidget("高度 H", 50, 500, 110)
        self.rad_ctrl = LabeledSliderWidget("圓角 Radius", 0, 100, 16)
        self.w_ctrl.valueChanged.connect(self.save_from_ui)
        self.h_ctrl.valueChanged.connect(self.save_from_ui)
        self.rad_ctrl.valueChanged.connect(self.save_from_ui)
        size_row.addWidget(self.w_ctrl, 1)
        size_row.addWidget(self.h_ctrl, 1)
        size_row.addWidget(self.rad_ctrl, 1)
        cbg_v.addLayout(size_row)

        bg_row = QHBoxLayout()
        bg_row.setSpacing(8)
        self.edit_bg_path = QLineEdit()
        self.edit_bg_path.setFixedHeight(32)
        self.edit_bg_path.setPlaceholderText("選擇背景圖片（留空則為純底色或全透明）...")
        self.edit_bg_path.setReadOnly(True)
        btn_pick_bg = QPushButton(" 選背景圖")
        btn_pick_bg.setIcon(get_duotone_icon("upload", 14, "blue"))
        btn_pick_bg.setIconSize(QSize(14, 14))
        btn_pick_bg.setFixedHeight(32)
        btn_pick_bg.clicked.connect(self.pick_bg_image)
        btn_clr_bg = QPushButton("清空")
        btn_clr_bg.setFixedHeight(32)
        btn_clr_bg.clicked.connect(self._clear_bg)
        self.btn_bg_color = QPushButton("底色")
        self.btn_bg_color.setFixedHeight(32)
        self.btn_bg_color.clicked.connect(self.pick_bg_color)
        bg_row.addWidget(self.edit_bg_path, 1)
        bg_row.addWidget(btn_pick_bg)
        bg_row.addWidget(btn_clr_bg)
        bg_row.addWidget(self.btn_bg_color)
        cbg_v.addLayout(bg_row)

        op_row = QHBoxLayout()
        op_row.setSpacing(12)
        self.chk_show_bg = QCheckBox("顯示底色方塊")
        self.chk_show_bg.setToolTip("取消勾選即可徹底消除黑底方塊，變成完全透明懸浮")
        self.chk_show_bg.stateChanged.connect(self._on_show_bg_toggled)
        self.bg_alpha_ctrl = LabeledSliderWidget("底色不透明度 (0=全透明)", 0, 255, 0)
        self.bg_op_ctrl = LabeledSliderWidget("背景圖不透明度 (%)", 0, 100, 100)
        self.bg_alpha_ctrl.valueChanged.connect(self.save_from_ui)
        self.bg_op_ctrl.valueChanged.connect(self.save_from_ui)
        op_row.addWidget(self.chk_show_bg)
        op_row.addWidget(self.bg_alpha_ctrl, 1)
        op_row.addWidget(self.bg_op_ctrl, 1)
        cbg_v.addLayout(op_row)
        t2_v.addWidget(c_bg)

        c_txt, ctxt_v, _ctxt_h = _make_sec_card("edit", "cyan", "文字樣式與座標", ACCENT_CYAN)
        txt_row1 = QHBoxLayout()
        txt_row1.setSpacing(8)
        txt_row1.addWidget(QLabel("前綴："))
        self.edit_prefix = QLineEdit()
        self.edit_prefix.setFixedSize(116, 32)
        self.edit_prefix.textChanged.connect(self.save_from_ui)
        txt_row1.addWidget(self.edit_prefix)

        txt_row1.addWidget(QLabel("字型："))
        self.combo_font = QComboBox()
        self.combo_font.setFixedHeight(32)
        self.combo_font.addItems(QFontDatabase().families())
        self.combo_font.currentIndexChanged.connect(self.save_from_ui)
        txt_row1.addWidget(self.combo_font, 1)

        txt_row1.addWidget(QLabel("大小："))
        self.spin_font_size = QSpinBox()
        self.spin_font_size.setFixedHeight(32)
        self.spin_font_size.setRange(10, 120)
        self.spin_font_size.valueChanged.connect(self.save_from_ui)
        txt_row1.addWidget(self.spin_font_size)

        self.btn_txt_color = QPushButton("字體色")
        self.btn_txt_color.setFixedHeight(32)
        self.btn_txt_color.clicked.connect(self.pick_text_color)
        self.chk_shadow = QCheckBox("陰影")
        self.chk_shadow.stateChanged.connect(self.save_from_ui)
        txt_row1.addWidget(self.btn_txt_color)
        txt_row1.addWidget(self.chk_shadow)
        ctxt_v.addLayout(txt_row1)

        txt_pos_row = QHBoxLayout()
        txt_pos_row.setSpacing(12)
        self.txt_x_ctrl = LabeledSliderWidget("文字 X", -100, 900, 110)
        self.txt_y_ctrl = LabeledSliderWidget("文字 Y", -50, 400, 32)
        self.txt_x_ctrl.valueChanged.connect(self.save_from_ui)
        self.txt_y_ctrl.valueChanged.connect(self.save_from_ui)
        txt_pos_row.addWidget(self.txt_x_ctrl, 1)
        txt_pos_row.addWidget(self.txt_y_ctrl, 1)
        ctxt_v.addLayout(txt_pos_row)
        t2_v.addWidget(c_txt)
        t2_v.addStretch()

        # Tab 3: 貼紙管理
        tab3, t3_v = _make_scroll_tab()
        c_st, cst_v, cst_hdr = _make_sec_card("sparkle", "purple", "裝飾貼紙管理", TEXT_PRIMARY)
        self.chk_st_front = QCheckBox("疊在文字最上層")
        self.chk_st_front.stateChanged.connect(self.on_sticker_prop_changed)
        cst_hdr.addWidget(self.chk_st_front)

        st_btn_row = QHBoxLayout()
        st_btn_row.setSpacing(8)
        btn_add_st = QPushButton(" 上傳新增貼紙")
        btn_add_st.setIcon(get_duotone_icon("plus", 14, "blue"))
        btn_add_st.setIconSize(QSize(14, 14))
        btn_add_st.setFixedHeight(32)
        btn_add_st.setStyleSheet(PRIMARY_BTN_STYLE)
        btn_add_st.clicked.connect(self.add_sticker)
        btn_del_st = QPushButton(" 刪除選取")
        btn_del_st.setIcon(get_duotone_icon("trash", 14, "rose"))
        btn_del_st.setIconSize(QSize(14, 14))
        btn_del_st.setFixedHeight(32)
        btn_del_st.setStyleSheet(DANGER_BTN_STYLE)
        btn_del_st.clicked.connect(self.delete_sticker)
        btn_clr_st = QPushButton("清空全部")
        btn_clr_st.setFixedHeight(32)
        btn_clr_st.clicked.connect(self.clear_stickers)
        st_btn_row.addWidget(btn_add_st)
        st_btn_row.addWidget(btn_del_st)
        st_btn_row.addWidget(btn_clr_st)
        st_btn_row.addStretch()
        cst_v.addLayout(st_btn_row)

        self.sticker_list = QListWidget()
        self.sticker_list.setFixedHeight(110)
        self.sticker_list.setItemDelegate(NoFocusItemDelegate(self.sticker_list))
        self.sticker_list.setFocusPolicy(Qt.NoFocus)
        self.sticker_list.currentRowChanged.connect(self.on_select_sticker)
        cst_v.addWidget(self.sticker_list)

        st_sl_row = QHBoxLayout()
        st_sl_row.setSpacing(12)
        self.st_x_ctrl = LabeledSliderWidget("貼紙 X", -100, 900, 16)
        self.st_y_ctrl = LabeledSliderWidget("貼紙 Y", -100, 500, 18)
        self.st_size_ctrl = LabeledSliderWidget("貼紙大小 Size", 16, 400, 72)
        self.st_x_ctrl.valueChanged.connect(self.on_sticker_prop_changed)
        self.st_y_ctrl.valueChanged.connect(self.on_sticker_prop_changed)
        self.st_size_ctrl.valueChanged.connect(self.on_sticker_prop_changed)
        st_sl_row.addWidget(self.st_x_ctrl, 1)
        st_sl_row.addWidget(self.st_y_ctrl, 1)
        st_sl_row.addWidget(self.st_size_ctrl, 1)
        cst_v.addLayout(st_sl_row)
        t3_v.addWidget(c_st)
        t3_v.addStretch()

        self.tabs.addTab(tab1, get_duotone_icon("counter", 15, "cyan"), " 計數與偵測")
        self.tabs.addTab(tab2, get_duotone_icon("palette", 15, "blue"), " 外觀與文字")
        self.tabs.addTab(tab3, get_duotone_icon("sparkle", 15, "purple"), " 貼紙管理")
        right_v.addWidget(self.tabs, 1)

        main_h.addWidget(left_card, 0)
        main_h.addLayout(right_v, 1)

        self.refresh_style_list()

    def _on_show_bg_toggled(self, state: int) -> None:
        if self.is_loading or not self.current_kw:
            return
        if state:
            if self.bg_alpha_ctrl.value() == 0:
                self.bg_alpha_ctrl.setValue(180)
        else:
            self.bg_alpha_ctrl.setValue(0)
        self.save_from_ui()

    def _clear_bg(self) -> None:
        self.edit_bg_path.clear()
        self.save_from_ui()

    def refresh_style_list(self) -> None:
        self.is_loading = True
        self.style_list.clear()
        kw_list = get_kw_list(self.main_app)
        for item in kw_list:
            self.style_list.addItem(item.get("name", "未命名樣式"))
        idx = self.main_app.get_active_profile().get("kw_active_index", 0)
        if not (0 <= idx < len(kw_list)):
            idx = 0
        self.style_list.setCurrentRow(idx)
        self.is_loading = False
        self.on_select_style(idx)

    def on_select_style(self, idx: int) -> None:
        if self.is_loading:
            return
        kw_list = get_kw_list(self.main_app)
        if not (0 <= idx < len(kw_list)):
            return
        self.main_app.get_active_profile()["kw_active_index"] = idx
        self.current_kw = kw_list[idx]
        self.load_kw_into_ui()
        self.main_app.save_config()
        self.sync_obs_and_preview()

    def add_style(self) -> None:
        name, ok = QInputDialog.getText(self, "新增樣式", "請輸入新計數器樣式名稱（例如：喝水計數）：")
        if ok and name.strip():
            kw_list = get_kw_list(self.main_app)
            kw_list.append(_default_kw_style(name.strip()))
            self.main_app.get_active_profile()["kw_active_index"] = len(kw_list) - 1
            self.main_app.save_config()
            self.refresh_style_list()

    def duplicate_style(self) -> None:
        if not self.current_kw:
            return
        kw_list = get_kw_list(self.main_app)
        cloned = copy.deepcopy(self.current_kw)
        cloned["name"] = f"{cloned.get('name', '樣式')} (複製)"
        kw_list.append(cloned)
        self.main_app.get_active_profile()["kw_active_index"] = len(kw_list) - 1
        self.main_app.save_config()
        self.refresh_style_list()

    def delete_style(self) -> None:
        kw_list = get_kw_list(self.main_app)
        if len(kw_list) <= 1:
            self.main_app.show_toast("至少需要保留一個計數器樣式")
            return
        idx = self.style_list.currentRow()
        if 0 <= idx < len(kw_list):
            kw_list.pop(idx)
            self.main_app.get_active_profile()["kw_active_index"] = max(0, idx - 1)
            self.main_app.save_config()
            self.refresh_style_list()

    def on_style_name_changed(self, text: str) -> None:
        if self.is_loading or not self.current_kw:
            return
        self.current_kw["name"] = text.strip() or "未命名樣式"
        row = self.style_list.currentRow()
        if row >= 0 and self.style_list.item(row):
            self.style_list.item(row).setText(self.current_kw["name"])
        self.main_app.save_config()

    _STYLE_PRESET_KEYS = (
        "frame_style", "accent_color", "anim_style", "width", "height", "corner_radius",
        "bg_color", "bg_alpha", "border_color", "border_width",
        "bg_path", "bg_opacity", "font_family", "font_size",
        "text_color", "enable_shadow", "text_x", "text_y", "stickers",
    )

    def _capture_style_preset(self) -> dict:
        if not self.current_kw:
            return {}
        return {k: copy.deepcopy(self.current_kw.get(k)) for k in self._STYLE_PRESET_KEYS if k in self.current_kw}

    def _apply_style_preset(self, data: dict) -> None:
        if not self.current_kw:
            return
        for k in self._STYLE_PRESET_KEYS:
            if k in data:
                self.current_kw[k] = copy.deepcopy(data[k])
        self.load_kw_into_ui()
        self.main_app.save_config()
        self.sync_obs_and_preview()

    def load_kw_into_ui(self) -> None:
        kw = self.current_kw
        if not kw:
            return
        self.is_loading = True

        self.edit_style_name.setText(kw.get("name", "早安台"))
        self.edit_purpose.setText(kw.get("purpose", ""))
        self.chk_enabled.setChecked(kw.get("enabled", True))
        self.chk_unique.setChecked(kw.get("unique_per_viewer", False))
        self.spin_count.setValue(kw.get("count", 0))
        a_idx = self.combo_anim_style.findData(kw.get("anim_style", "roll"))
        self.combo_anim_style.setCurrentIndex(a_idx if a_idx >= 0 else 0)
        self.preview.reset_anim_snap(kw.get("count", 0))

        self.kw_list.clear()
        for w in kw.get("keywords", []):
            self.kw_list.addItem(w)

        self.w_ctrl.setValue(kw.get("width", 360))
        self.h_ctrl.setValue(kw.get("height", 110))
        self.rad_ctrl.setValue(kw.get("corner_radius", 16))
        self.edit_bg_path.setText(kw.get("bg_path", ""))
        bg_alpha = int(kw.get("bg_alpha", 0))
        self.bg_alpha_ctrl.setValue(bg_alpha)
        self.chk_show_bg.blockSignals(True)
        self.chk_show_bg.setChecked(bg_alpha > 0)
        self.chk_show_bg.blockSignals(False)
        self.bg_op_ctrl.setValue(kw.get("bg_opacity", 100))
        self.btn_bg_color.setStyleSheet(f"background-color: {kw.get('bg_color', '#16181c')}; color: white;")

        self.edit_prefix.setText(kw.get("prefix", "早安："))
        from preset_styles import resolve_bundled_default_font
        _kw_font = kw.get("font_family") or resolve_bundled_default_font()
        f_idx = self.combo_font.findText(_kw_font)
        if f_idx < 0 and _kw_font in ("源樣明體月 SB", "GenYoMin2 TW SB", "GenYoMin2 TW"):
            f_idx = self.combo_font.findText(resolve_bundled_default_font())
        if f_idx >= 0:
            self.combo_font.setCurrentIndex(f_idx)
        self.spin_font_size.setValue(kw.get("font_size", 34))
        self.btn_txt_color.setStyleSheet(f"background-color: {kw.get('text_color', '#ffffff')}; color: black;")
        self.chk_shadow.setChecked(kw.get("enable_shadow", True))
        self.txt_x_ctrl.setValue(kw.get("text_x", 110))
        self.txt_y_ctrl.setValue(kw.get("text_y", 32))

        self.is_loading = False
        self.refresh_sticker_list()

    def preview_current_animation(self) -> None:
        if not self.current_kw:
            return
        style = self.combo_anim_style.currentData() or "roll"
        if style == "none":
            if hasattr(self.main_app, "show_toast"):
                self.main_app.show_toast("目前已選擇「關閉動畫」，請改選其他動畫風格即可預覽")
            return
        self.preview.trigger_count_animation(
            int(self.current_kw.get("count", 0) or 0),
            style=style,
            force_replay=True,
        )

    def on_anim_style_changed(self) -> None:
        if self.is_loading or not self.current_kw:
            return
        style = self.combo_anim_style.currentData() or "roll"
        self.current_kw["anim_style"] = style
        self.main_app.save_config()
        # 切換動畫風格時立刻在預覽區示範一次動畫效果（即使計數為 0 也能完整看到跳動／翻轉）
        if style != "none":
            self.preview.trigger_count_animation(
                int(self.current_kw.get("count", 0) or 0),
                style=style,
                force_replay=True,
            )
        else:
            self.preview.reset_anim_snap(int(self.current_kw.get("count", 0) or 0))

    def save_from_ui(self) -> None:
        if self.is_loading or not self.current_kw:
            return
        kw = self.current_kw
        kw["enabled"] = self.chk_enabled.isChecked()
        kw["purpose"] = self.edit_purpose.text().strip()
        kw["unique_per_viewer"] = self.chk_unique.isChecked()
        kw["count"] = self.spin_count.value()
        kw["anim_style"] = self.combo_anim_style.currentData() or "roll"
        kw["width"] = self.w_ctrl.value()
        kw["height"] = self.h_ctrl.value()
        kw["corner_radius"] = self.rad_ctrl.value()
        kw["bg_path"] = self.edit_bg_path.text().strip()
        kw["bg_alpha"] = self.bg_alpha_ctrl.value()
        kw["bg_opacity"] = self.bg_op_ctrl.value()
        kw["prefix"] = self.edit_prefix.text()
        kw["font_family"] = self.combo_font.currentText()
        kw["font_size"] = self.spin_font_size.value()
        kw["enable_shadow"] = self.chk_shadow.isChecked()
        kw["text_x"] = self.txt_x_ctrl.value()
        kw["text_y"] = self.txt_y_ctrl.value()

        self.main_app.save_config()
        self.sync_obs_and_preview()

    def sync_obs_and_preview(self) -> None:
        if self.current_kw:
            self.preview.trigger_count_animation(
                self.current_kw.get("count", 0),
                style=self.current_kw.get("anim_style", "roll"),
            )
        else:
            self.preview.update()
        kw_win = getattr(self.main_app, "kw_window", None)
        if kw_win and kw_win.isVisible():
            kw_win.refresh_display()

    def sync_count_from_chat(self, new_val: int) -> None:
        self.spin_count.blockSignals(True)
        self.spin_count.setValue(new_val)
        self.spin_count.blockSignals(False)
        style = self.current_kw.get("anim_style", "roll") if self.current_kw else "roll"
        self.preview.trigger_count_animation(new_val, style=style)

    def add_keywords(self) -> None:
        if not self.current_kw:
            return
        raw = self.kw_input.text().strip()
        if not raw:
            return
        words = self.current_kw.setdefault("keywords", [])
        for part in raw.replace("，", ",").split(","):
            w = part.strip()
            if w and w not in words:
                words.append(w)
                self.kw_list.addItem(w)
        self.kw_input.clear()
        self.main_app.save_config()

    def delete_selected_keywords(self) -> None:
        if not self.current_kw:
            return
        words = self.current_kw.get("keywords", [])
        for item in self.kw_list.selectedItems():
            if item.text() in words:
                words.remove(item.text())
            self.kw_list.takeItem(self.kw_list.row(item))
        self.main_app.save_config()

    def reset_count(self) -> None:
        self.spin_count.setValue(0)
        if hasattr(self.main_app, "kw_counted_viewers"):
            self.main_app.kw_counted_viewers.clear()
        self.main_app.show_toast("計數已歸零重置")

    def pick_bg_image(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "選擇背景圖片", "", "Images (*.png *.jpg *.jpeg *.webp)")
        if p:
            self.edit_bg_path.setText(p.replace("\\", "/"))
            self.save_from_ui()

    def pick_bg_color(self) -> None:
        if not self.current_kw:
            return
        c = QColorDialog.getColor(QColor(self.current_kw.get("bg_color", "#16181c")), self, "選擇底色")
        if c.isValid():
            self.current_kw["bg_color"] = c.name()
            self.btn_bg_color.setStyleSheet(f"background-color: {c.name()}; color: white;")
            self.save_from_ui()

    def pick_text_color(self) -> None:
        if not self.current_kw:
            return
        c = QColorDialog.getColor(QColor(self.current_kw.get("text_color", "#ffffff")), self, "選擇字體顏色")
        if c.isValid():
            self.current_kw["text_color"] = c.name()
            self.btn_txt_color.setStyleSheet(f"background-color: {c.name()}; color: black;")
            self.save_from_ui()

    def refresh_sticker_list(self) -> None:
        self.sticker_list.blockSignals(True)
        curr = self.sticker_list.currentRow()
        self.sticker_list.clear()
        stickers = self.current_kw.get("stickers", []) if self.current_kw else []
        for i, st in enumerate(stickers, 1):
            layer_tag = "[上層]" if st.get("front", True) else "[下層]"
            self.sticker_list.addItem(f"#{i} {os.path.basename(st.get('path', '貼紙'))} {layer_tag}")
        self.sticker_list.blockSignals(False)

        if stickers:
            target = min(curr if curr >= 0 else 0, len(stickers) - 1)
            self.sticker_list.setCurrentRow(target)
            self.on_select_sticker(target)
        else:
            self.st_x_ctrl.setEnabled(False)
            self.st_y_ctrl.setEnabled(False)
            self.st_size_ctrl.setEnabled(False)
            self.chk_st_front.setEnabled(False)

    def on_select_sticker(self, row: int) -> None:
        stickers = self.current_kw.get("stickers", []) if self.current_kw else []
        if 0 <= row < len(stickers):
            st = stickers[row]
            self.st_x_ctrl.setEnabled(True)
            self.st_y_ctrl.setEnabled(True)
            self.st_size_ctrl.setEnabled(True)
            self.chk_st_front.setEnabled(True)
            self.st_x_ctrl.setValue(st.get("x", 16))
            self.st_y_ctrl.setValue(st.get("y", 18))
            self.st_size_ctrl.setValue(st.get("size", 72))
            self.chk_st_front.blockSignals(True)
            self.chk_st_front.setChecked(st.get("front", True))
            self.chk_st_front.blockSignals(False)

    def on_sticker_prop_changed(self) -> None:
        if self.is_loading or not self.current_kw:
            return
        row = self.sticker_list.currentRow()
        stickers = self.current_kw.get("stickers", [])
        if 0 <= row < len(stickers):
            stickers[row]["x"] = self.st_x_ctrl.value()
            stickers[row]["y"] = self.st_y_ctrl.value()
            stickers[row]["size"] = self.st_size_ctrl.value()
            stickers[row]["front"] = self.chk_st_front.isChecked()
            layer_tag = "[上層]" if stickers[row]["front"] else "[下層]"
            self.sticker_list.item(row).setText(f"#{row+1} {os.path.basename(stickers[row].get('path', '貼紙'))} {layer_tag}")
            self.main_app.save_config()
            self.sync_obs_and_preview()

    def add_sticker(self) -> None:
        if not self.current_kw:
            return
        files, _ = QFileDialog.getOpenFileNames(self, "選擇貼紙圖片 (可多選)", "", "Images (*.png *.webp *.jpg *.gif)")
        if files:
            stickers = self.current_kw.setdefault("stickers", [])
            for f in files:
                stickers.append({"path": f.replace("\\", "/"), "x": 16, "y": 18, "size": 72, "front": True})
            self.main_app.save_config()
            self.refresh_sticker_list()
            self.sync_obs_and_preview()

    def delete_sticker(self) -> None:
        if not self.current_kw:
            return
        row = self.sticker_list.currentRow()
        stickers = self.current_kw.get("stickers", [])
        if 0 <= row < len(stickers):
            stickers.pop(row)
            self.main_app.save_config()
            self.refresh_sticker_list()
            self.sync_obs_and_preview()

    def clear_stickers(self) -> None:
        if not self.current_kw:
            return
        self.current_kw["stickers"] = []
        self.main_app.save_config()
        self.refresh_sticker_list()
        self.sync_obs_and_preview()
