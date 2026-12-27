import copy
import os

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QFontDatabase, QIcon
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from config import ICON_FILE
from icons import get_duotone_icon, get_duotone_pixmap
from preset_styles import StylePresetBar, resolve_preset_path
from theme import (
    ACCENT_BLUE,
    ACCENT_YELLOW,
    BG_CRUST,
    BG_MANTLE,
    BORDER_SUBTLE,
    DANGER_BTN_STYLE,
    MAIN_STYLESHEET,
    SUB_TAB_STYLE,
    TEXT_MUTED,
)
from widgets_common import CardPreviewCanvasWidget, GradientBarWidget, LabeledSliderWidget, NoFocusItemDelegate


class AppearanceSettingsDialog(QWidget):
    """外觀、座標、貼紙與大額設定四合一工作室（獨立持有自身控制項，關閉時不留懸空參考）"""

    def __init__(self, main_app, initial_tab: int = 0):
        super().__init__()
        self.main_app = main_app
        self.setWindowTitle("[設定] 外觀、貼紙與大額動畫工作室")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.resize(780, 720)
        self.init_ui()
        if 0 <= initial_tab < self.tabs.count():
            self.tabs.setCurrentIndex(initial_tab)

    def init_ui(self) -> None:
        self.setStyleSheet(MAIN_STYLESHEET + SUB_TAB_STYLE)

        cfg = self.main_app.get_active_profile()
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(10, 8, 10, 8)
        main_layout.setSpacing(6)

        self.preset_bar = StylePresetBar(
            self.main_app,
            "sc_card",
            self._capture_style_preset,
            self._apply_style_preset,
        )
        main_layout.addWidget(self.preset_bar, 0)

        self.tabs = QTabWidget()
        self.tabs.setIconSize(QSize(15, 15))
        main_layout.addWidget(self.tabs, 0)

        def create_section_card(title_text: str, icon_name: str = "layers", tone: str = "blue"):
            card = QFrame()
            card.setObjectName("SecCard")
            card.setStyleSheet(
                f"""
                QFrame#SecCard {{
                    background-color: {BG_MANTLE};
                    border: 1px solid {BORDER_SUBTLE};
                    border-radius: 0px;
                }}
                QLabel {{ background: transparent; border: none; }}
                """
            )
            vbox = QVBoxLayout(card)
            vbox.setContentsMargins(14, 10, 14, 10)
            vbox.setSpacing(6)
            hdr = QHBoxLayout()
            hdr.setSpacing(7)
            ico = QLabel()
            ico.setPixmap(get_duotone_pixmap(icon_name, 15, tone))
            lbl = QLabel(title_text)
            lbl.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {ACCENT_BLUE};")
            hdr.addWidget(ico)
            hdr.addWidget(lbl)
            hdr.addStretch()
            vbox.addLayout(hdr)
            return card, vbox

        # =========================================================
        # Tab 1: 視覺與字體
        # =========================================================
        tab1 = QWidget()
        tab1_layout = QVBoxLayout(tab1)
        tab1_layout.setContentsMargins(8, 8, 8, 8)
        tab1_layout.setSpacing(8)

        card_font, layout_font = create_section_card("文字與字型排版 (Typography)", "edit", "blue")
        row_font = QHBoxLayout()
        row_font.addWidget(QLabel("預設標題:"))
        self.title_input = QLineEdit(cfg.get("title", "Title"))
        self.title_input.setFixedWidth(120)
        self.title_input.textChanged.connect(self.main_app.update_settings)
        row_font.addWidget(self.title_input)

        row_font.addSpacing(8)
        row_font.addWidget(QLabel("字型:"))
        self.font_combo = QComboBox()
        self.font_combo.addItems(QFontDatabase().families())
        from preset_styles import resolve_bundled_default_font
        _want_font = cfg.get("font_family") or resolve_bundled_default_font()
        idx = self.font_combo.findText(_want_font)
        if idx < 0 and _want_font in ("源樣明體月 SB", "GenYoMin2 TW SB", "GenYoMin2 TW"):
            idx = self.font_combo.findText(resolve_bundled_default_font())
        if idx >= 0:
            self.font_combo.setCurrentIndex(idx)
        self.font_combo.currentIndexChanged.connect(self.main_app.update_settings)
        row_font.addWidget(self.font_combo, 1)

        row_font.addSpacing(8)
        row_font.addWidget(QLabel("標題大小:"))
        self.title_size_spin = QSpinBox()
        self.title_size_spin.setRange(10, 48)
        self.title_size_spin.setValue(cfg.get("title_size", 14))
        self.title_size_spin.valueChanged.connect(self.main_app.update_settings)
        row_font.addWidget(self.title_size_spin)

        row_font.addSpacing(8)
        row_font.addWidget(QLabel("內文大小:"))
        self.body_size_spin = QSpinBox()
        self.body_size_spin.setRange(10, 42)
        self.body_size_spin.setValue(cfg.get("body_size", 10))
        self.body_size_spin.valueChanged.connect(self.main_app.update_settings)
        row_font.addWidget(self.body_size_spin)
        layout_font.addLayout(row_font)
        tab1_layout.addWidget(card_font)

        card_color, layout_color = create_section_card("色彩與漸層設定 (Colors & Gradients)", "palette", "purple")
        row_color_top = QHBoxLayout()
        self.gradient_check = QCheckBox("啟用漸層色彩 / Gradient")
        self.gradient_check.setChecked(cfg.get("enable_gradient", True))
        self.gradient_check.stateChanged.connect(self.main_app.update_settings)
        row_color_top.addWidget(self.gradient_check)
        row_color_top.addStretch()

        row_color_top.addWidget(QLabel("標題單色:"))
        self.btn_title_color = QPushButton()
        self.btn_title_color.setFixedSize(55, 22)
        self.btn_title_color.setStyleSheet(f"background-color: {cfg.get('title_color', '#99e5ff')};")
        self.btn_title_color.clicked.connect(self.main_app.pick_title_color)
        row_color_top.addWidget(self.btn_title_color)

        row_color_top.addSpacing(10)
        row_color_top.addWidget(QLabel("內文單色:"))
        self.btn_body_color = QPushButton()
        self.btn_body_color.setFixedSize(55, 22)
        self.btn_body_color.setStyleSheet(f"background-color: {cfg.get('body_color', '#7c68ee')};")
        self.btn_body_color.clicked.connect(self.main_app.pick_body_color)
        row_color_top.addWidget(self.btn_body_color)
        layout_color.addLayout(row_color_top)

        grad_side_h = QHBoxLayout()
        grad_left_v = QVBoxLayout()
        grad_left_v.setSpacing(2)
        grad_left_v.addWidget(QLabel("標題漸層色條 / Title Gradient:"))
        self.title_grad_bar = GradientBarWidget(cfg.get("title_gradient_stops", [[0.0, "#99e5ff"], [1.0, "#ff99ff"]]))
        self.title_grad_bar.gradientChanged.connect(self.main_app.on_title_gradient_changed)
        grad_left_v.addWidget(self.title_grad_bar)

        grad_right_v = QVBoxLayout()
        grad_right_v.setSpacing(2)
        grad_right_v.addWidget(QLabel("內文漸層色條 / Body Gradient:"))
        self.body_grad_bar = GradientBarWidget(cfg.get("body_gradient_stops", [[0.0, "#7c68ee"], [1.0, "#ffbb55"]]))
        self.body_grad_bar.gradientChanged.connect(self.main_app.on_body_gradient_changed)
        grad_right_v.addWidget(self.body_grad_bar)

        grad_side_h.addLayout(grad_left_v, 1)
        grad_side_h.addSpacing(12)
        grad_side_h.addLayout(grad_right_v, 1)
        layout_color.addLayout(grad_side_h)
        tab1_layout.addWidget(card_color)

        card_effect, layout_effect = create_section_card("排版陰影與底圖透明度 (Effects & Opacity)", "sparkle", "cyan")
        row_eff1 = QHBoxLayout()
        self.shadow_check = QCheckBox("文字陰影")
        self.shadow_check.setChecked(cfg.get("enable_shadow", False))
        self.shadow_check.stateChanged.connect(self.main_app.update_settings)
        row_eff1.addWidget(self.shadow_check)

        row_eff1.addWidget(QLabel("陰影色:"))
        self.btn_shadow_color = QPushButton()
        self.btn_shadow_color.setFixedSize(45, 22)
        self.btn_shadow_color.setStyleSheet(f"background-color: {cfg.get('shadow_color', '#ffffff')};")
        self.btn_shadow_color.clicked.connect(self.main_app.pick_shadow_color)
        row_eff1.addWidget(self.btn_shadow_color)

        row_eff1.addWidget(QLabel("透明度:"))
        self.shadow_alpha_spin = QSpinBox()
        self.shadow_alpha_spin.setRange(0, 255)
        self.shadow_alpha_spin.setValue(cfg.get("shadow_alpha", 255))
        self.shadow_alpha_spin.valueChanged.connect(self.main_app.update_settings)
        row_eff1.addWidget(self.shadow_alpha_spin)

        row_eff1.addWidget(QLabel("X:"))
        self.shadow_x_spin = QSpinBox()
        self.shadow_x_spin.setRange(-20, 20)
        self.shadow_x_spin.setValue(cfg.get("shadow_offset_x", 2))
        self.shadow_x_spin.valueChanged.connect(self.main_app.update_settings)
        row_eff1.addWidget(self.shadow_x_spin)

        row_eff1.addWidget(QLabel("Y:"))
        self.shadow_y_spin = QSpinBox()
        self.shadow_y_spin.setRange(-20, 20)
        self.shadow_y_spin.setValue(cfg.get("shadow_offset_y", 2))
        self.shadow_y_spin.valueChanged.connect(self.main_app.update_settings)
        row_eff1.addWidget(self.shadow_y_spin)
        layout_effect.addLayout(row_eff1)

        row_op = QHBoxLayout()
        row_op.setSpacing(15)
        self.wrap_check = QCheckBox("自動跨行 / Auto Wrap")
        self.wrap_check.setChecked(cfg.get("auto_wrap", True))
        self.wrap_check.stateChanged.connect(self.main_app.update_settings)

        self.white_opacity_ctrl = LabeledSliderWidget("白底 / White BG", 0, 100, cfg.get("white_bg_opacity", 0))
        self.img_opacity_ctrl = LabeledSliderWidget("圖層 / Image", 0, 100, cfg.get("bg_opacity", 69))
        self.white_opacity_ctrl.valueChanged.connect(self.main_app.update_settings)
        self.img_opacity_ctrl.valueChanged.connect(self.main_app.update_settings)
        self.btn_clear_white_bg = QPushButton("清除底色")
        self.btn_clear_white_bg.setFixedHeight(28)
        self.btn_clear_white_bg.setToolTip("將卡片白底透明度歸零（恢復完全透明無底色）")
        self.btn_clear_white_bg.setCursor(Qt.PointingHandCursor)
        self.btn_clear_white_bg.clicked.connect(self._on_clear_white_bg)

        row_op.addWidget(self.wrap_check)
        row_op.addWidget(self.white_opacity_ctrl, 1)
        row_op.addWidget(self.btn_clear_white_bg)
        row_op.addWidget(self.img_opacity_ctrl, 1)
        layout_effect.addLayout(row_op)
        tab1_layout.addWidget(card_effect)
        tab1_layout.addStretch()

        # =========================================================
        # Tab 2: 座標與瀑布流
        # =========================================================
        tab2 = QWidget()
        tab2_layout = QVBoxLayout(tab2)
        tab2_layout.setContentsMargins(8, 8, 8, 8)
        tab2_layout.setSpacing(8)

        card_pos, layout_pos = create_section_card("卡片內部元素座標 (Element Positions)", "layers", "blue")
        title_xy_box = QHBoxLayout()
        title_xy_box.setSpacing(12)
        title_xy_box.addWidget(QLabel("標題:"))
        self.title_x_ctrl = LabeledSliderWidget("X", -200, 600, cfg.get("title_x", 216))
        self.title_y_ctrl = LabeledSliderWidget("Y", -50, 300, cfg.get("title_y", 18))
        self.title_x_ctrl.valueChanged.connect(self.main_app.update_settings)
        self.title_y_ctrl.valueChanged.connect(self.main_app.update_settings)
        self.title_center_check = QCheckBox("水平置中")
        self.title_center_check.setChecked(cfg.get("title_center", True))
        self.title_center_check.stateChanged.connect(self.main_app.update_settings)
        title_xy_box.addWidget(self.title_x_ctrl, 1)
        title_xy_box.addWidget(self.title_y_ctrl, 1)
        title_xy_box.addWidget(self.title_center_check)
        layout_pos.addLayout(title_xy_box)

        body_grid = QGridLayout()
        body_grid.setHorizontalSpacing(15)
        body_grid.setVerticalSpacing(4)
        self.body_x_ctrl = LabeledSliderWidget("內文 X", 0, 800, cfg.get("body_x", 132))
        self.body_y_ctrl = LabeledSliderWidget("內文 Y", 0, 400, cfg.get("body_y", 54))
        self.body_w_ctrl = LabeledSliderWidget("內文 W (寬)", 50, 800, cfg.get("body_w", 270))
        self.body_h_ctrl = LabeledSliderWidget("內文 H (高)", 30, 500, cfg.get("body_h", 74))
        self.body_x_ctrl.valueChanged.connect(self.main_app.update_settings)
        self.body_y_ctrl.valueChanged.connect(self.main_app.update_settings)
        self.body_w_ctrl.valueChanged.connect(self.main_app.update_settings)
        self.body_h_ctrl.valueChanged.connect(self.main_app.update_settings)
        body_grid.addWidget(self.body_x_ctrl, 0, 0)
        body_grid.addWidget(self.body_y_ctrl, 0, 1)
        body_grid.addWidget(self.body_w_ctrl, 1, 0)
        body_grid.addWidget(self.body_h_ctrl, 1, 1)
        layout_pos.addLayout(body_grid)

        avatar_xy_box = QHBoxLayout()
        avatar_xy_box.setSpacing(12)
        self.avatar_x_ctrl = LabeledSliderWidget("頭像 X", 0, 600, cfg.get("avatar_x", 43))
        self.avatar_y_ctrl = LabeledSliderWidget("頭像 Y", 0, 300, cfg.get("avatar_y", 46))
        self.avatar_size_ctrl = LabeledSliderWidget("頭像 Size", 30, 160, cfg.get("avatar_size", 72))
        self.avatar_x_ctrl.valueChanged.connect(self.main_app.update_settings)
        self.avatar_y_ctrl.valueChanged.connect(self.main_app.update_settings)
        self.avatar_size_ctrl.valueChanged.connect(self.main_app.update_settings)
        avatar_xy_box.addWidget(self.avatar_x_ctrl, 1)
        avatar_xy_box.addWidget(self.avatar_y_ctrl, 1)
        avatar_xy_box.addWidget(self.avatar_size_ctrl, 1)
        layout_pos.addLayout(avatar_xy_box)
        tab2_layout.addWidget(card_pos)

        card_flow, layout_flow = create_section_card("卡片規格與瀑布流滾動 (Metrics & Scroll)", "waterfall", "cyan")
        metrics_row = QHBoxLayout()
        metrics_row.setSpacing(10)
        self.card_w_ctrl = LabeledSliderWidget("卡寬 W", 200, 900, cfg.get("card_width", 440))
        self.card_height_ctrl = LabeledSliderWidget("卡高 H", 80, 400, cfg.get("card_height", 149))
        self.corner_radius_ctrl = LabeledSliderWidget("圓角", 0, 50, cfg.get("corner_radius", 15))
        self.card_gap_ctrl = LabeledSliderWidget("間距", 0, 200, cfg.get("card_gap", 20))
        self.card_w_ctrl.valueChanged.connect(self.main_app.update_settings)
        self.card_height_ctrl.valueChanged.connect(self.main_app.update_settings)
        self.corner_radius_ctrl.valueChanged.connect(self.main_app.update_settings)
        self.card_gap_ctrl.valueChanged.connect(self.main_app.update_settings)
        metrics_row.addWidget(self.card_w_ctrl, 1)
        metrics_row.addWidget(self.card_height_ctrl, 1)
        metrics_row.addWidget(self.corner_radius_ctrl, 1)
        metrics_row.addWidget(self.card_gap_ctrl, 1)
        layout_flow.addLayout(metrics_row)

        scroll_box = QHBoxLayout()
        scroll_box.setSpacing(12)
        scroll_box.addWidget(QLabel("方向:"))
        self.mode_combo = QComboBox()
        self.mode_combo.addItems(["垂直瀑布流 / Vertical", "水平橫移 / Horizontal"])
        self.mode_combo.setCurrentIndex(1 if cfg.get("scroll_mode", "vertical") == "horizontal" else 0)
        self.mode_combo.currentIndexChanged.connect(self.main_app.on_mode_changed)
        scroll_box.addWidget(self.mode_combo)

        self.sticky_check = QCheckBox("常駐最新卡片")
        self.sticky_check.setChecked(cfg.get("sticky_latest", True))
        self.sticky_check.stateChanged.connect(self.main_app.update_settings)
        scroll_box.addWidget(self.sticky_check)

        self.trigger_ctrl = LabeledSliderWidget("滾動門檻", 1, 15, cfg.get("scroll_trigger", 4))
        self.speed_ctrl = LabeledSliderWidget("滾動速度", 10, 100, cfg.get("scroll_speed", 30))
        self.trigger_ctrl.valueChanged.connect(self.main_app.update_settings)
        self.speed_ctrl.valueChanged.connect(self.main_app.update_settings)
        scroll_box.addWidget(self.trigger_ctrl, 1)
        scroll_box.addWidget(self.speed_ctrl, 1)
        layout_flow.addLayout(scroll_box)
        tab2_layout.addWidget(card_flow)
        tab2_layout.addStretch()

        # =========================================================
        # Tab 3: 貼紙與背景
        # =========================================================
        tab3 = QWidget()
        tab3_h = QHBoxLayout(tab3)
        tab3_h.setContentsMargins(8, 8, 8, 8)
        tab3_h.setSpacing(10)

        left_col = QVBoxLayout()
        left_col.setSpacing(8)

        card_bg, layout_bg = create_section_card("多背景庫 (隨機輪播)")
        self.bg_list_widget = QListWidget()
        self.bg_list_widget.setFixedHeight(95)
        self.bg_list_widget.setItemDelegate(NoFocusItemDelegate(self.bg_list_widget))
        self.bg_list_widget.setFocusPolicy(Qt.NoFocus)
        bg_btn_h = QHBoxLayout()
        self.btn_add_bgs = QPushButton(" 加入背景圖")
        self.btn_add_bgs.setIcon(get_duotone_icon("plus", 14, "green"))
        self.btn_add_bgs.setIconSize(QSize(14, 14))
        self.btn_add_bgs.clicked.connect(self.main_app.add_multiple_bgs)
        self.btn_del_bg = QPushButton(" 移除所選")
        self.btn_del_bg.setIcon(get_duotone_icon("trash", 14, "rose"))
        self.btn_del_bg.setIconSize(QSize(14, 14))
        self.btn_del_bg.setStyleSheet(DANGER_BTN_STYLE)
        self.btn_del_bg.clicked.connect(self.main_app.remove_selected_bg)
        self.btn_clear_bgs = QPushButton("清空背景與白底")
        self.btn_clear_bgs.setToolTip("移除全部背景圖並將卡片白底歸零，恢復完全透明")
        self.btn_clear_bgs.clicked.connect(self.main_app.clear_all_bgs)
        bg_btn_h.addWidget(self.btn_add_bgs)
        bg_btn_h.addWidget(self.btn_del_bg)
        bg_btn_h.addWidget(self.btn_clear_bgs)
        layout_bg.addWidget(self.bg_list_widget)
        layout_bg.addLayout(bg_btn_h)
        left_col.addWidget(card_bg)

        card_av, layout_av = create_section_card("預設頭像管理 (無頭像平台自動墊底)", "audience", "blue")
        self.use_default_avatar_check = QCheckBox("強制所有卡片使用下方預設頭像")
        self.use_default_avatar_check.setChecked(cfg.get("use_default_avatar", False))
        self.use_default_avatar_check.stateChanged.connect(self.main_app.update_settings)
        av_row = QHBoxLayout()
        self.default_avatar_input = QLineEdit(cfg.get("default_avatar_path", ""))
        self.default_avatar_input.setPlaceholderText("選擇本地頭像圖檔路徑...")
        self.default_avatar_input.textChanged.connect(self.main_app.update_settings)
        self.btn_choose_default_avatar = QPushButton("選擇圖檔...")
        self.btn_choose_default_avatar.clicked.connect(self.main_app.choose_default_avatar_file)
        av_row.addWidget(self.default_avatar_input, 1)
        av_row.addWidget(self.btn_choose_default_avatar)
        layout_av.addWidget(self.use_default_avatar_check)
        layout_av.addLayout(av_row)
        left_col.addWidget(card_av)
        left_col.addStretch()

        right_col = QVBoxLayout()
        right_col.setSpacing(8)
        card_st, layout_st = create_section_card("裝飾貼紙管理 (可直接於下方預覽拖曳)")
        self.sticker_list_widget = QListWidget()
        self.sticker_list_widget.setFixedHeight(95)
        self.sticker_list_widget.setItemDelegate(NoFocusItemDelegate(self.sticker_list_widget))
        self.sticker_list_widget.setFocusPolicy(Qt.NoFocus)
        self.sticker_list_widget.currentRowChanged.connect(self.main_app.on_select_sticker)

        st_btn_h = QHBoxLayout()
        self.btn_add_sticker = QPushButton(" 新增貼紙")
        self.btn_add_sticker.setIcon(get_duotone_icon("plus", 14, "green"))
        self.btn_add_sticker.setIconSize(QSize(14, 14))
        self.btn_add_sticker.clicked.connect(self.main_app.add_sticker_dialog)
        self.btn_del_sticker = QPushButton(" 刪除選取")
        self.btn_del_sticker.setIcon(get_duotone_icon("trash", 14, "rose"))
        self.btn_del_sticker.setIconSize(QSize(14, 14))
        self.btn_del_sticker.setStyleSheet(DANGER_BTN_STYLE)
        self.btn_del_sticker.clicked.connect(self.main_app.delete_selected_sticker)
        self.btn_clear_stickers = QPushButton("清空")
        self.btn_clear_stickers.clicked.connect(self.main_app.clear_all_stickers)
        st_btn_h.addWidget(self.btn_add_sticker)
        st_btn_h.addWidget(self.btn_del_sticker)
        st_btn_h.addWidget(self.btn_clear_stickers)

        st_chk_h = QHBoxLayout()
        self.st_only_high_check = QCheckBox("僅大額顯示")
        self.st_only_high_check.stateChanged.connect(self.main_app.on_current_sticker_changed)
        self.st_locked_check = QCheckBox("鎖定位置")
        self.st_locked_check.stateChanged.connect(self.main_app.on_current_sticker_changed)
        st_chk_h.addWidget(self.st_only_high_check)
        st_chk_h.addWidget(self.st_locked_check)
        st_chk_h.addStretch()

        st_sliders_h = QHBoxLayout()
        st_sliders_h.setSpacing(10)
        self.st_x_ctrl = LabeledSliderWidget("貼紙 X", -100, 900, 320)
        self.st_y_ctrl = LabeledSliderWidget("貼紙 Y", -100, 500, 10)
        self.st_size_ctrl = LabeledSliderWidget("尺寸 Size", 16, 500, 96)
        self.st_x_ctrl.valueChanged.connect(self.main_app.on_current_sticker_changed)
        self.st_y_ctrl.valueChanged.connect(self.main_app.on_current_sticker_changed)
        self.st_size_ctrl.valueChanged.connect(self.main_app.on_current_sticker_changed)
        st_sliders_h.addWidget(self.st_x_ctrl, 1)
        st_sliders_h.addWidget(self.st_y_ctrl, 1)
        st_sliders_h.addWidget(self.st_size_ctrl, 1)

        layout_st.addWidget(self.sticker_list_widget)
        layout_st.addLayout(st_btn_h)
        layout_st.addLayout(st_chk_h)
        layout_st.addLayout(st_sliders_h)
        right_col.addWidget(card_st)
        right_col.addStretch()

        tab3_h.addLayout(left_col, 1)
        tab3_h.addLayout(right_col, 1)

        # =========================================================
        # Tab 4: 大額設定
        # =========================================================
        tab4 = QWidget()
        tab4_layout = QVBoxLayout(tab4)
        tab4_layout.setContentsMargins(8, 8, 8, 8)
        tab4_layout.setSpacing(8)

        card_ht_top, layout_ht_top = create_section_card("大額贊助門檻、標題與專屬背景 (High-Tier Basic)", "crown", "amber")
        ht_row1 = QHBoxLayout()
        ht_row1.addWidget(QLabel("觸發門檻:"))
        self.high_threshold_spin = QSpinBox()
        self.high_threshold_spin.setRange(100, 100000)
        self.high_threshold_spin.setSingleStep(500)
        self.high_threshold_spin.setValue(cfg.get("high_threshold", 1000))
        self.high_threshold_spin.setSuffix(" TWD")
        self.high_threshold_spin.valueChanged.connect(self.main_app.update_settings)
        ht_row1.addWidget(self.high_threshold_spin)

        ht_row1.addSpacing(10)
        ht_row1.addWidget(QLabel("大額標題:"))
        self.high_title_input = QLineEdit(cfg.get("high_title", "特別感謝"))
        self.high_title_input.textChanged.connect(self.main_app.update_settings)
        ht_row1.addWidget(self.high_title_input, 1)

        ht_row1.addSpacing(10)
        ht_row1.addWidget(QLabel("標題尺寸:"))
        self.high_title_size_spin = QSpinBox()
        self.high_title_size_spin.setRange(10, 48)
        self.high_title_size_spin.setValue(cfg.get("high_title_size", 13))
        self.high_title_size_spin.valueChanged.connect(self.main_app.update_settings)
        ht_row1.addWidget(self.high_title_size_spin)

        ht_row1.addSpacing(10)
        ht_row1.addWidget(QLabel("內文尺寸:"))
        self.high_body_size_spin = QSpinBox()
        self.high_body_size_spin.setRange(10, 42)
        self.high_body_size_spin.setValue(cfg.get("high_body_size", 12))
        self.high_body_size_spin.valueChanged.connect(self.main_app.update_settings)
        ht_row1.addWidget(self.high_body_size_spin)
        layout_ht_top.addLayout(ht_row1)

        ht_bg_row = QHBoxLayout()
        ht_bg_row.addWidget(QLabel("專屬背景:"))
        self.high_bg_input = QLineEdit(cfg.get("high_bg_path", ""))
        self.high_bg_input.setPlaceholderText("選擇大額專屬背景圖片路徑...")
        self.high_bg_input.textChanged.connect(self.main_app.update_settings)
        btn_choose_hbg = QPushButton("選擇背景...")
        btn_choose_hbg.clicked.connect(self.choose_high_bg_file)
        btn_clear_hbg = QPushButton("清空")
        btn_clear_hbg.clicked.connect(self.clear_high_bg)
        ht_bg_row.addWidget(self.high_bg_input, 1)
        ht_bg_row.addWidget(btn_choose_hbg)
        ht_bg_row.addWidget(btn_clear_hbg)
        layout_ht_top.addLayout(ht_bg_row)
        tab4_layout.addWidget(card_ht_top)

        card_ht_col, layout_ht_col = create_section_card("大額專屬色彩與漸層 (High-Tier Colors)", "palette", "amber")
        ht_col_row = QHBoxLayout()
        self.high_gradient_check = QCheckBox("啟用大額專屬漸層")
        self.high_gradient_check.setChecked(cfg.get("high_enable_gradient", True))
        self.high_gradient_check.stateChanged.connect(self.main_app.update_settings)
        ht_col_row.addWidget(self.high_gradient_check)
        ht_col_row.addStretch()

        ht_col_row.addWidget(QLabel("大額標題色:"))
        self.btn_high_title_color = QPushButton()
        self.btn_high_title_color.setFixedSize(55, 22)
        self.btn_high_title_color.setStyleSheet(f"background-color: {cfg.get('high_title_color', '#ffd23f')};")
        self.btn_high_title_color.clicked.connect(self.main_app.pick_high_title_color)
        ht_col_row.addWidget(self.btn_high_title_color)

        ht_col_row.addSpacing(10)
        ht_col_row.addWidget(QLabel("大額內文色:"))
        self.btn_high_body_color = QPushButton()
        self.btn_high_body_color.setFixedSize(55, 22)
        self.btn_high_body_color.setStyleSheet(f"background-color: {cfg.get('high_body_color', '#ff5376')};")
        self.btn_high_body_color.clicked.connect(self.main_app.pick_high_body_color)
        ht_col_row.addWidget(self.btn_high_body_color)
        layout_ht_col.addLayout(ht_col_row)

        ht_grad_h = QHBoxLayout()
        ht_gl = QVBoxLayout()
        ht_gl.setSpacing(2)
        ht_gl.addWidget(QLabel("大額標題漸層 / High Title Gradient:"))
        self.high_title_grad_bar = GradientBarWidget(cfg.get("high_title_gradient_stops", [[0.0, "#ffe066"], [1.0, "#ff5500"]]))
        self.high_title_grad_bar.gradientChanged.connect(self.main_app.on_high_title_gradient_changed)
        ht_gl.addWidget(self.high_title_grad_bar)

        ht_gr = QVBoxLayout()
        ht_gr.setSpacing(2)
        ht_gr.addWidget(QLabel("大額內文漸層 / High Body Gradient:"))
        self.high_body_grad_bar = GradientBarWidget(cfg.get("high_body_gradient_stops", [[0.0, "#fff0a6"], [1.0, "#ff7733"]]))
        self.high_body_grad_bar.gradientChanged.connect(self.main_app.on_high_body_gradient_changed)
        ht_gr.addWidget(self.high_body_grad_bar)

        ht_grad_h.addLayout(ht_gl, 1)
        ht_grad_h.addSpacing(12)
        ht_grad_h.addLayout(ht_gr, 1)
        layout_ht_col.addLayout(ht_grad_h)
        tab4_layout.addWidget(card_ht_col)

        card_ht_tpl, layout_ht_tpl = create_section_card("大額與特殊事件範本快速編輯", "edit", "cyan")
        tpl_note = QLabel("提示：揪團降落與大額贊助共用外觀背景／配色，但「標題」與「內文範本」各自獨立、不會互相影響。")
        tpl_note.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px;")
        tpl_note.setWordWrap(True)
        layout_ht_tpl.addWidget(tpl_note)

        tpl_4col = QHBoxLayout()

        v_t1 = QVBoxLayout()
        v_t1.addWidget(QLabel("大額斗內範本:"))
        self.high_tpl_input = QTextEdit()
        self.high_tpl_input.setFixedHeight(52)
        self.high_tpl_input.setPlainText(cfg.get("high_template", "感謝 {name} 大額贊助 {amount}\n{msg}"))
        self.high_tpl_input.textChanged.connect(self.main_app.update_settings)
        v_t1.addWidget(self.high_tpl_input)

        v_t2 = QVBoxLayout()
        v_t2.addWidget(QLabel("里程碑範本:"))
        self.ms_tpl_input = QTextEdit()
        self.ms_tpl_input.setFixedHeight(52)
        self.ms_tpl_input.setPlainText(cfg.get("milestone_template", "感謝 {name} {time}\n{msg}"))
        self.ms_tpl_input.textChanged.connect(self.main_app.update_settings)
        v_t2.addWidget(self.ms_tpl_input)

        v_t3 = QVBoxLayout()
        v_t3.addWidget(QLabel("贈送訂閱範本:"))
        self.gift_tpl_input = QTextEdit()
        self.gift_tpl_input.setFixedHeight(52)
        self.gift_tpl_input.setPlainText(cfg.get("gift_template", "感謝 {name} 贈送 {amount} 份會員"))
        self.gift_tpl_input.textChanged.connect(self.main_app.update_settings)
        v_t3.addWidget(self.gift_tpl_input)

        v_t4 = QVBoxLayout()
        raid_hdr = QHBoxLayout()
        raid_hdr.setSpacing(4)
        raid_hdr.addWidget(QLabel("降落標題:"))
        self.raid_title_input = QLineEdit(cfg.get("raid_title", "揪團降落"))
        self.raid_title_input.setPlaceholderText("揪團降落")
        self.raid_title_input.textChanged.connect(self.main_app.update_settings)
        raid_hdr.addWidget(self.raid_title_input, 1)
        v_t4.addLayout(raid_hdr)
        self.raid_tpl_input = QTextEdit()
        self.raid_tpl_input.setFixedHeight(52)
        self.raid_tpl_input.setPlainText(cfg.get("raid_template", "感謝 {name} 帶隊前來\n{msg}"))
        self.raid_tpl_input.textChanged.connect(self.main_app.update_settings)
        v_t4.addWidget(self.raid_tpl_input)

        tpl_4col.addLayout(v_t1, 1)
        tpl_4col.addLayout(v_t2, 1)
        tpl_4col.addLayout(v_t3, 1)
        tpl_4col.addLayout(v_t4, 1)
        layout_ht_tpl.addLayout(tpl_4col)
        tab4_layout.addWidget(card_ht_tpl)
        tab4_layout.addStretch()

        self.tabs.addTab(tab1, get_duotone_icon("palette", 15, "blue"), " 視覺與字體")
        self.tabs.addTab(tab2, get_duotone_icon("layers", 15, "cyan"), " 座標與瀑布流")
        self.tabs.addTab(tab3, get_duotone_icon("sparkle", 15, "purple"), " 貼紙與背景")
        self.tabs.addTab(tab4, get_duotone_icon("crown", 15, "amber"), " 大額設定")

        # 底部固定即時互動預覽畫布
        preview_card = QFrame()
        preview_card.setObjectName("PrevCard")
        preview_card.setStyleSheet(
            f"""
            QFrame#PrevCard {{
                background-color: {BG_CRUST};
                border: 1px dashed {BORDER_SUBTLE};
                border-radius: 0px;
            }}
            QLabel {{ background: transparent; border: none; }}
            """
        )
        preview_layout = QVBoxLayout(preview_card)
        preview_layout.setContentsMargins(14, 8, 14, 10)
        preview_layout.setSpacing(6)

        prev_top_h = QHBoxLayout()
        prev_top_h.setSpacing(7)
        prev_ico = QLabel()
        prev_ico.setPixmap(get_duotone_pixmap("layers", 15, "blue"))
        lbl_prev = QLabel("即時互動預覽（可直接拖曳標題 / 內文 / 頭像 / 貼紙）")
        lbl_prev.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {ACCENT_BLUE};")
        prev_top_h.addWidget(prev_ico)
        prev_top_h.addWidget(lbl_prev)
        prev_top_h.addStretch()

        self.chk_high_preview = QCheckBox("預覽大額贊助樣式 (High-Tier)")
        self.chk_high_preview.setStyleSheet(f"color: {ACCENT_YELLOW}; font-weight: bold;")
        prev_top_h.addWidget(self.chk_high_preview)
        preview_layout.addLayout(prev_top_h)

        self.dialog_preview_canvas = CardPreviewCanvasWidget(self.main_app, is_high_tier_preview=False, compact=True)
        self.chk_high_preview.stateChanged.connect(self._on_high_preview_toggled)
        self.tabs.currentChanged.connect(lambda idx: self.chk_high_preview.setChecked(idx == 3))

        preview_layout.addWidget(self.dialog_preview_canvas, 0, Qt.AlignCenter)
        main_layout.addWidget(preview_card, 0)

        self.main_app.dialog_preview_canvas = self.dialog_preview_canvas

    _SC_PRESET_KEYS = (
        "frame_style", "font_family", "bg_color", "border_color", "accent_color",
        "enable_gradient", "title_color", "body_color",
        "title_gradient_stops", "body_gradient_stops",
        "enable_shadow", "shadow_color", "shadow_alpha",
        "shadow_offset_x", "shadow_offset_y",
        "corner_radius", "card_gap", "white_bg_opacity", "bg_opacity",
        "bg_list", "high_bg_path",
        "high_enable_gradient", "high_title_gradient_stops", "high_body_gradient_stops",
    )

    def _capture_style_preset(self) -> dict:
        cfg = self.main_app.get_active_profile()
        out = {k: copy.deepcopy(cfg.get(k)) for k in self._SC_PRESET_KEYS if k in cfg}
        out.setdefault("frame_style", cfg.get("frame_style", ""))
        out.setdefault("bg_list", copy.deepcopy(cfg.get("bg_list", [])))
        out.setdefault("high_bg_path", cfg.get("high_bg_path", ""))
        out["stickers"] = copy.deepcopy(cfg.get("stickers", []))
        return out

    def _apply_style_preset(self, data: dict) -> None:
        cfg = self.main_app.get_active_profile()
        for k in self._SC_PRESET_KEYS:
            if k in data:
                cfg[k] = copy.deepcopy(data[k])
        # 若套用的舊自訂存檔未含 frame_style，清空避免殘留上一個藝廊底框
        if "frame_style" not in data:
            cfg["frame_style"] = ""

        if "stickers" in data and isinstance(data["stickers"], list):
            # 完整還原風格自帶的貼紙清單（內建風格為 [] 會清掉舊插圖貼紙；自訂風格會 100% 還原所有貼紙）
            cfg["stickers"] = copy.deepcopy(data["stickers"])
        else:
            st_path = resolve_preset_path(data.get("sticker_path", ""))
            stickers = cfg.setdefault("stickers", [])
            if st_path and os.path.exists(st_path):
                preset_entry = {"path": st_path, "x": 374, "y": 8, "size": 56, "locked": False}
                if stickers and isinstance(stickers[0], dict) and "preset_assets" in str(stickers[0].get("path", "")):
                    stickers[0] = preset_entry
                elif not stickers:
                    stickers.append(preset_entry)
            else:
                stickers[:] = [
                    st for st in stickers
                    if not (isinstance(st, dict) and "preset_assets" in str(st.get("path", "")))
                ]

        # 同步所有 UI 控制項而不觸發多餘重繪
        was_refreshing = getattr(self.main_app, "is_refreshing_ui", False)
        self.main_app.is_refreshing_ui = True
        try:
            if hasattr(self, "font_combo") and cfg.get("font_family"):
                _fidx = self.font_combo.findText(str(cfg["font_family"]))
                if _fidx >= 0:
                    self.font_combo.setCurrentIndex(_fidx)
            self.gradient_check.setChecked(bool(cfg.get("enable_gradient", True)))
            self.btn_title_color.setStyleSheet(f"background-color: {cfg.get('title_color', '#99e5ff')};")
            self.btn_body_color.setStyleSheet(f"background-color: {cfg.get('body_color', '#7c68ee')};")
            self.title_grad_bar.set_stops(cfg.get("title_gradient_stops", [[0.0, "#99e5ff"], [1.0, "#ff99ff"]]))
            self.body_grad_bar.set_stops(cfg.get("body_gradient_stops", [[0.0, "#7c68ee"], [1.0, "#ffbb55"]]))
            self.shadow_check.setChecked(bool(cfg.get("enable_shadow", False)))
            self.btn_shadow_color.setStyleSheet(f"background-color: {cfg.get('shadow_color', '#ffffff')};")
            self.shadow_alpha_spin.setValue(int(cfg.get("shadow_alpha", 255)))
            self.shadow_x_spin.setValue(int(cfg.get("shadow_offset_x", 2)))
            self.shadow_y_spin.setValue(int(cfg.get("shadow_offset_y", 2)))
            self.corner_radius_ctrl.setValue(int(cfg.get("corner_radius", 15)))
            self.card_gap_ctrl.setValue(int(cfg.get("card_gap", 20)))
            self.white_opacity_ctrl.setValue(int(cfg.get("white_bg_opacity", 0)))
            self.img_opacity_ctrl.setValue(int(cfg.get("bg_opacity", 69)))
            if hasattr(self, "high_bg_input"):
                self.high_bg_input.setText(str(cfg.get("high_bg_path") or ""))
            self.high_gradient_check.setChecked(bool(cfg.get("high_enable_gradient", True)))
            self.high_title_grad_bar.set_stops(
                cfg.get("high_title_gradient_stops", [[0.0, "#ffe066"], [1.0, "#ff5500"]])
            )
            self.high_body_grad_bar.set_stops(
                cfg.get("high_body_gradient_stops", [[0.0, "#ffff99"], [1.0, "#ffffcc"]])
            )
        finally:
            self.main_app.is_refreshing_ui = was_refreshing

        if hasattr(self.main_app, "refresh_bg_list_widget"):
            self.main_app.refresh_bg_list_widget()
        if hasattr(self.main_app, "refresh_sticker_list"):
            self.main_app.refresh_sticker_list()
        if hasattr(self.main_app, "_sync_cards_backgrounds"):
            self.main_app._sync_cards_backgrounds()
        if hasattr(self.main_app, "save_config"):
            self.main_app.save_config()
        if hasattr(self.main_app, "refresh_all_previews"):
            self.main_app.refresh_all_previews()
        self.dialog_preview_canvas.update()

    def _on_clear_white_bg(self) -> None:
        cfg = self.main_app.get_active_profile()
        self.white_opacity_ctrl.setValue(0)
        cfg["white_bg_opacity"] = 0
        cfg["frame_style"] = ""
        self.main_app.update_settings()

    def _on_high_preview_toggled(self, state: int) -> None:
        self.dialog_preview_canvas.is_high_tier_preview = bool(state)
        self.dialog_preview_canvas.update()

    def choose_high_bg_file(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "選擇大額專屬背景圖", "", "Images (*.png *.jpg *.jpeg *.webp)")
        if p:
            self.high_bg_input.setText(p.replace("\\", "/"))
            self.main_app.update_settings()
            if hasattr(self.main_app, "_sync_cards_backgrounds"):
                self.main_app._sync_cards_backgrounds()
                self.main_app.refresh_all_previews()

    def clear_high_bg(self) -> None:
        self.high_bg_input.clear()
        self.main_app.update_settings()
        if hasattr(self.main_app, "_sync_cards_backgrounds"):
            self.main_app._sync_cards_backgrounds()
            self.main_app.refresh_all_previews()

    def closeEvent(self, event) -> None:
        if getattr(self.main_app, "dialog_preview_canvas", None) is self.dialog_preview_canvas:
            self.main_app.dialog_preview_canvas = None
        if getattr(self.main_app, "appearance_window", None) is self:
            self.main_app.appearance_window = None
        event.accept()
