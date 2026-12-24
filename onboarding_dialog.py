"""
YTSC Studio 首次開啟「3 步驟快速設定精靈」與「OBS 透明視窗擷取小抄」。
- 步驟 1：直播平台網址綁定 ＋ 選擇初始全工具主題（6 套藝廊色票）
- 步驟 2：歌回音訊輸出裝置設定 ＋ 系統內建環境快速健檢（字體 / AI / ffmpeg）
- 步驟 3：OBS 透明視窗擷取圖文小抄 ＋ 一鍵當場試開懸浮視窗測試
"""
import shutil

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from config import APP_VERSION
from icons import get_duotone_icon, get_duotone_pixmap
from karaoke_audio import list_output_devices
from karaoke_overlays import resolve_default_lyrics_font
from preset_styles import get_global_theme_metas
from theme import (
    ACCENT_BLUE,
    ACCENT_CYAN,
    ACCENT_GREEN,
    ACCENT_YELLOW,
    BG_CRUST,
    BG_ELEVATED,
    BG_MANTLE,
    BORDER_SUBTLE,
    MAIN_STYLESHEET,
    PRIMARY_BTN_STYLE,
    SUCCESS_BTN_STYLE,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SUB,
    make_card_frame,
)
from utils import get_platform_icon


def _make_swatch_icon(bg_hex: str, acc_hex: str, bd_hex: str) -> QIcon:
    pix = QPixmap(16, 16)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(QPen(QColor(bd_hex), 1.2))
    p.setBrush(QColor(bg_hex))
    p.drawRect(1, 1, 13, 13)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(acc_hex))
    p.drawRect(9, 9, 5, 5)
    p.end()
    return QIcon(pix)


class QuickStartWizardDialog(QDialog):
    """3 步驟快速設定精靈 ＋ OBS 透明視窗擷取小抄"""

    def __init__(self, main_app, first_run: bool = False, parent=None):
        super().__init__(parent or main_app)
        self.main_app = main_app
        self.first_run = bool(first_run)
        self._step_idx = 0
        self._selected_theme_idx = int(getattr(main_app, "active_global_theme_idx", 0))
        self._theme_btns = []

        self.setWindowTitle(f"[設定] YTSC Studio v{APP_VERSION} · 快速設定精靈與 OBS 擷取小抄")
        self.setMinimumSize(740, 600)
        self.resize(780, 630)
        self.setStyleSheet(MAIN_STYLESHEET)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(14)

        # === 頂部標題與步驟進度條 ===
        hdr = QHBoxLayout()
        hdr.setSpacing(12)
        badge = QLabel()
        badge.setFixedSize(40, 40)
        badge.setAlignment(Qt.AlignCenter)
        badge.setPixmap(get_duotone_pixmap("sparkle", 22, "amber"))
        badge.setStyleSheet(f"background-color: {BG_MANTLE}; border: 1px solid {BORDER_SUBTLE};")
        hdr.addWidget(badge)

        title_v = QVBoxLayout()
        title_v.setSpacing(2)
        t_lbl = QLabel("歡迎使用 YTSC Studio" if first_run else "快速設定精靈 · OBS 擷取小抄")
        t_lbl.setStyleSheet(f"font-size: 18px; font-weight: bold; color: {TEXT_PRIMARY};")
        s_lbl = QLabel("花 30 秒完成平台綁定、音訊輸出與 OBS 透明視窗設定，馬上就能開台！")
        s_lbl.setStyleSheet(f"font-size: 12px; color: {TEXT_SUB};")
        title_v.addWidget(t_lbl)
        title_v.addWidget(s_lbl)
        hdr.addLayout(title_v, 1)
        root.addLayout(hdr)

        # 步驟切換膠囊列（可直接點擊跳轉任何一步）
        step_row = QHBoxLayout()
        step_row.setSpacing(8)
        self._step_pills = []
        step_names = [
            "1 · 平台連線與全工具主題",
            "2 · 歌回音訊與環境檢查",
            "3 · OBS 透明視窗擷取小抄",
        ]
        for idx, sname in enumerate(step_names):
            b = QPushButton(sname)
            b.setFixedHeight(34)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _c=False, i=idx: self._go_step(i))
            self._step_pills.append(b)
            step_row.addWidget(b, 1)
        root.addLayout(step_row)

        # === 內容堆疊 ===
        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_step1_platforms_and_theme())
        self.stack.addWidget(self._build_step2_audio_and_env())
        self.stack.addWidget(self._build_step3_obs_cheatsheet())
        root.addWidget(self.stack, 1)

        # === 底部按鈕列 ===
        foot = QHBoxLayout()
        foot.setSpacing(10)

        self.btn_skip = QPushButton("稍後再說" if first_run else "關閉視窗")
        self.btn_skip.setFixedHeight(36)
        self.btn_skip.setCursor(Qt.PointingHandCursor)
        self.btn_skip.clicked.connect(self.reject)

        self.btn_prev = QPushButton(" 上一步")
        self.btn_prev.setFixedHeight(36)
        self.btn_prev.setCursor(Qt.PointingHandCursor)
        self.btn_prev.clicked.connect(lambda: self._go_step(self._step_idx - 1))

        self.btn_next = QPushButton("下一步 →")
        self.btn_next.setFixedHeight(36)
        self.btn_next.setMinimumWidth(130)
        self.btn_next.setStyleSheet(PRIMARY_BTN_STYLE)
        self.btn_next.setCursor(Qt.PointingHandCursor)
        self.btn_next.clicked.connect(self._on_next_or_finish)

        foot.addWidget(self.btn_skip)
        foot.addStretch()
        foot.addWidget(self.btn_prev)
        foot.addWidget(self.btn_next)
        root.addLayout(foot)

        self._go_step(0)

    # ------------------------------------------
    # Step 1: 平台連線 + 全工具初始主題
    # ------------------------------------------
    def _build_step1_platforms_and_theme(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 4, 0, 0)
        v.setSpacing(12)

        # 平台快速綁定卡
        plat_card = make_card_frame()
        pv = QVBoxLayout(plat_card)
        pv.setContentsMargins(16, 14, 16, 14)
        pv.setSpacing(10)

        lbl_p = QLabel("綁定常用直播平台（可先留空，之後隨時可在首頁修改）")
        lbl_p.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {TEXT_PRIMARY};")
        pv.addWidget(lbl_p)

        # YouTube
        yt_row = QHBoxLayout()
        yt_ico = QLabel()
        yt_ico.setPixmap(get_platform_icon("YouTube", 18).pixmap(18, 18))
        yt_lbl = QLabel("YouTube 頻道")
        yt_lbl.setFixedWidth(96)
        yt_lbl.setStyleSheet(f"color: {TEXT_SUB}; font-size: 12px;")
        self.in_yt = QLineEdit(getattr(self.main_app, "saved_yt_input", ""))
        self.in_yt.setPlaceholderText("貼上頻道網址（例如 https://youtube.com/@handle）或直播連結...")
        self.in_yt.setFixedHeight(32)
        yt_row.addWidget(yt_ico)
        yt_row.addWidget(yt_lbl)
        yt_row.addWidget(self.in_yt, 1)
        pv.addLayout(yt_row)

        # Twitch
        tw_row = QHBoxLayout()
        tw_ico = QLabel()
        tw_ico.setPixmap(get_platform_icon("Twitch", 18).pixmap(18, 18))
        tw_lbl = QLabel("Twitch 頻道")
        tw_lbl.setFixedWidth(96)
        tw_lbl.setStyleSheet(f"color: {TEXT_SUB}; font-size: 12px;")
        self.in_tw = QLineEdit(getattr(self.main_app, "saved_twitch_input", ""))
        self.in_tw.setPlaceholderText("輸入 Twitch 頻道 ID 或網址（免登入直接監聽聊天室與訂閱）...")
        self.in_tw.setFixedHeight(32)
        tw_row.addWidget(tw_ico)
        tw_row.addWidget(tw_lbl)
        tw_row.addWidget(self.in_tw, 1)
        pv.addLayout(tw_row)

        # 綠界 ECPay
        ec_row = QHBoxLayout()
        ec_ico = QLabel()
        ec_ico.setPixmap(get_duotone_pixmap("layers", 18, "cyan"))
        ec_lbl = QLabel("綠界播報連結")
        ec_lbl.setFixedWidth(96)
        ec_lbl.setStyleSheet(f"color: {TEXT_SUB}; font-size: 12px;")
        self.in_ec = QLineEdit(getattr(self.main_app, "saved_ecpay_url", ""))
        self.in_ec.setPlaceholderText("（選填）貼上綠界播報網址或 32 碼 Token...")
        self.in_ec.setFixedHeight(32)
        ec_row.addWidget(ec_ico)
        ec_row.addWidget(ec_lbl)
        ec_row.addWidget(self.in_ec, 1)
        pv.addLayout(ec_row)
        v.addWidget(plat_card)

        # 全工具初始主題挑選卡
        theme_card = make_card_frame()
        tv = QVBoxLayout(theme_card)
        tv.setContentsMargins(16, 14, 16, 14)
        tv.setSpacing(10)

        lbl_th = QLabel("挑選初始「全工具主題」（同時套用 12 大 OBS 工具，之後隨時可一鍵切換）")
        lbl_th.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {TEXT_PRIMARY};")
        tv.addWidget(lbl_th)

        grid = QGridLayout()
        grid.setSpacing(8)
        for i, meta in enumerate(get_global_theme_metas()):
            btn = QPushButton(" " + meta["short_name"])
            btn.setIcon(_make_swatch_icon(meta["bg"], meta["accent"], meta["border"]))
            btn.setIconSize(QSize(16, 16))
            btn.setFixedHeight(36)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setProperty("theme_idx", meta["index"])
            btn.clicked.connect(lambda _c=False, ti=meta["index"]: self._pick_theme(ti))
            grid.addWidget(btn, i // 3, i % 3)
            self._theme_btns.append(btn)
        tv.addLayout(grid)

        hint = QLabel("✦ 內建字體已預設鎖定「源樣明體月 SB」，歌回透明歌詞已預設為橫式純白三行聚焦流。")
        hint.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px;")
        tv.addWidget(hint)
        v.addWidget(theme_card)
        v.addStretch()

        self._refresh_theme_pills()
        return page

    # ------------------------------------------
    # Step 2: 歌回音訊輸出 + 系統環境健檢
    # ------------------------------------------
    def _build_step2_audio_and_env(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 4, 0, 0)
        v.setSpacing(12)

        # 音訊輸出裝置
        aud_card = make_card_frame()
        av = QVBoxLayout(aud_card)
        av.setContentsMargins(16, 14, 16, 14)
        av.setSpacing(8)

        lbl_a = QLabel("歌回伴奏音訊輸出裝置（唱歌時伴奏要送到哪個耳機／虛擬音效線）")
        lbl_a.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {TEXT_PRIMARY};")
        av.addWidget(lbl_a)

        self.cmb_audio = QComboBox()
        self.cmb_audio.setFixedHeight(34)
        devices = list_output_devices()
        for dev_id, dev_name in devices:
            self.cmb_audio.addItem(dev_name, dev_id)
        # 同步目前歌回面板已選裝置
        pk = getattr(self.main_app, "page_karaoke", None)
        if pk is not None and hasattr(pk, "device_combo"):
            cur_dev = pk.device_combo.currentData()
            idx = self.cmb_audio.findData(cur_dev)
            if idx >= 0:
                self.cmb_audio.setCurrentIndex(idx)
        av.addWidget(self.cmb_audio)

        aud_tip = QLabel("提示：若有使用 VoiceMeeter / 虛擬音效線分軌給 OBS，直接選該虛擬輸出即可。")
        aud_tip.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px;")
        av.addWidget(aud_tip)
        v.addWidget(aud_card)

        # 內建環境快速健檢
        env_card = make_card_frame()
        ev = QVBoxLayout(env_card)
        ev.setContentsMargins(16, 14, 16, 14)
        ev.setSpacing(10)

        lbl_e = QLabel("隨附引擎與硬體環境檢查（本分享版已全數內建，免額外安裝）")
        lbl_e.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {TEXT_PRIMARY};")
        ev.addWidget(lbl_e)

        checks_grid = QGridLayout()
        checks_grid.setSpacing(8)

        # 1. 內建字體
        resolved_font = resolve_default_lyrics_font()
        font_ok = resolved_font in ("源樣明體月 SB", "GenYoMin2 TW SB", "GenYoMin2 TW")
        # 2. ffmpeg
        ff_ok = bool(shutil.which("ffmpeg"))
        # 3. AI 去人聲 & AI 對拍可用性（不預載 360MB onnxruntime，只做輕量檢測）
        try:
            from karaoke_ai_vocal import is_ai_vocal_available
            voc_ok = is_ai_vocal_available()
        except Exception:
            voc_ok = False
        try:
            from karaoke_ai_lrc import is_ai_lrc_available, is_cuda_runtime_ready
            lrc_ok = is_ai_lrc_available()
            cuda_ok = is_cuda_runtime_ready()
        except Exception:
            lrc_ok, cuda_ok = False, False

        status_items = [
            (
                "內建字體（源樣明體月 SB）",
                "已載入並鎖定（免安裝）" if font_ok else f"使用備援：{resolved_font}",
                font_ok,
            ),
            (
                "隨附音訊引擎（ffmpeg）",
                "就緒（支援即時升降 Key）" if ff_ok else "未偵測到 ffmpeg",
                ff_ok,
            ),
            (
                "離線 AI 去人聲（UVR GPU）",
                "就緒（首次點擊自動高速下載模型）" if voc_ok else "未偵測到 onnxruntime",
                voc_ok,
            ),
            (
                "離線 AI 歌詞對拍（Whisper）",
                "RTX GPU 4 秒加速已啟用" if cuda_ok else ("就緒（NVIDIA 顯卡可於 AI 視窗一鍵啟用 4 秒加速）" if lrc_ok else "未就緒"),
                lrc_ok,
            ),
        ]

        for idx, (title, desc, ok) in enumerate(status_items):
            box = QFrame()
            box.setStyleSheet(
                f"QFrame {{ background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; }}"
                "QLabel { border: none; background: transparent; }"
            )
            bv = QVBoxLayout(box)
            bv.setContentsMargins(12, 10, 12, 10)
            bv.setSpacing(4)
            mark = "● " if ok else "○ "
            col = ACCENT_GREEN if ok else ACCENT_YELLOW
            lt = QLabel(mark + title)
            lt.setStyleSheet(f"color: {col}; font-weight: bold; font-size: 12px;")
            ld = QLabel(desc)
            ld.setWordWrap(True)
            ld.setStyleSheet(f"color: {TEXT_SUB}; font-size: 11px;")
            bv.addWidget(lt)
            bv.addWidget(ld)
            checks_grid.addWidget(box, idx // 2, idx % 2)

        ev.addLayout(checks_grid)
        v.addWidget(env_card)
        v.addStretch()
        return page

    # ------------------------------------------
    # Step 3: OBS 透明視窗擷取小抄 + 一鍵試開
    # ------------------------------------------
    def _build_step3_obs_cheatsheet(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 4, 0, 0)
        v.setSpacing(12)

        guide_card = make_card_frame()
        gv = QVBoxLayout(guide_card)
        gv.setContentsMargins(16, 14, 16, 14)
        gv.setSpacing(10)

        lbl_g = QLabel("OBS Studio 擷取透明懸浮視窗 4 步驟小抄（照著設保證去背透明！）")
        lbl_g.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {ACCENT_CYAN};")
        gv.addWidget(lbl_g)

        steps = [
            ("STEP 1", "先開啟你要的懸浮視窗", "先在本軟體點開任一個 OBS 浮窗（如 SC 瀑布流、歌回透明歌詞、觀眾共創生態瓶等，請保持開啟，不要最小化）。"),
            ("STEP 2", "在 OBS 只選「[OBS 畫面]」開頭", "OBS 來源清單點「＋」→ 選擇「視窗擷取」→ 下拉選單裡統一認明「[OBS 畫面] ...」開頭的視窗即可（「[設定] ...」是調整用的工作室視窗，不要擷取）。"),
            ("STEP 3", "擷取方式選 Windows 10 (1903+)", "最關鍵一步！將「擷取方式」改為「Windows 10 (1903 及更新版本)」，並勾選「允許透明度 (Allow Transparency)」，背景就會完美去背透明。"),
            ("STEP 4", "關閉「擷取游標」並鎖定位置", "取消勾選「擷取游標」與「用戶端區域」依需求調整，擺好大小位置後在 OBS 按下鎖頭即可；本軟體也會自動記憶每個視窗的座標。"),
        ]

        for badge_txt, head_txt, body_txt in steps:
            row_box = QFrame()
            row_box.setStyleSheet(
                f"QFrame {{ background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; }}"
                "QLabel { border: none; background: transparent; }"
            )
            rh = QHBoxLayout(row_box)
            rh.setContentsMargins(12, 8, 12, 8)
            rh.setSpacing(12)

            b_lbl = QLabel(badge_txt)
            b_lbl.setFixedWidth(58)
            b_lbl.setAlignment(Qt.AlignCenter)
            b_lbl.setStyleSheet(
                f"color: {ACCENT_BLUE}; background-color: {BG_MANTLE}; border: 1px solid {BORDER_SUBTLE}; "
                "padding: 3px 4px; font-size: 11px; font-weight: bold;"
            )
            txt_v = QVBoxLayout()
            txt_v.setSpacing(2)
            lh = QLabel(head_txt)
            lh.setStyleSheet(f"color: {TEXT_PRIMARY}; font-weight: bold; font-size: 12px;")
            lb = QLabel(body_txt)
            lb.setWordWrap(True)
            lb.setStyleSheet(f"color: {TEXT_SUB}; font-size: 11px;")
            txt_v.addWidget(lh)
            txt_v.addWidget(lb)

            rh.addWidget(b_lbl, 0, Qt.AlignTop)
            rh.addLayout(txt_v, 1)
            gv.addWidget(row_box)

        v.addWidget(guide_card)

        # 當場試開懸浮視窗區塊
        try_card = make_card_frame()
        trv = QVBoxLayout(try_card)
        trv.setContentsMargins(16, 12, 16, 12)
        trv.setSpacing(8)

        lbl_tr = QLabel("現在就在 OBS 裡測試擷取（點擊直接開出透明視窗）")
        lbl_tr.setStyleSheet(f"font-size: 12px; font-weight: bold; color: {TEXT_PRIMARY};")
        trv.addWidget(lbl_tr)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self.btn_try_sc = QPushButton(" 試開 SC 卡片視窗")
        self.btn_try_sc.setIcon(get_duotone_icon("waterfall", 15, "cyan"))
        self.btn_try_sc.setFixedHeight(34)
        self.btn_try_sc.setCursor(Qt.PointingHandCursor)
        self.btn_try_sc.clicked.connect(self._try_open_sc_overlay)

        self.btn_try_lrc = QPushButton(" 試開歌回透明歌詞")
        self.btn_try_lrc.setIcon(get_duotone_icon("music", 15, "rose"))
        self.btn_try_lrc.setFixedHeight(34)
        self.btn_try_lrc.setCursor(Qt.PointingHandCursor)
        self.btn_try_lrc.clicked.connect(self._try_open_lyrics_overlay)

        self.btn_try_chat = QPushButton(" 試開 OBS 聊天室")
        self.btn_try_chat.setIcon(get_duotone_icon("chat", 15, "blue"))
        self.btn_try_chat.setFixedHeight(34)
        self.btn_try_chat.setCursor(Qt.PointingHandCursor)
        self.btn_try_chat.clicked.connect(self._try_open_chat_overlay)

        btn_row.addWidget(self.btn_try_sc, 1)
        btn_row.addWidget(self.btn_try_lrc, 1)
        btn_row.addWidget(self.btn_try_chat, 1)
        trv.addLayout(btn_row)
        v.addWidget(try_card)
        self._refresh_try_buttons()
        return page

    # ------------------------------------------
    # 互動控制與套用設定
    # ------------------------------------------
    def _pick_theme(self, idx: int) -> None:
        self._selected_theme_idx = int(idx)
        self._refresh_theme_pills()

    def _refresh_theme_pills(self) -> None:
        for btn in self._theme_btns:
            is_sel = int(btn.property("theme_idx")) == self._selected_theme_idx
            if is_sel:
                btn.setStyleSheet(
                    f"QPushButton {{ background-color: {BG_ELEVATED}; color: {TEXT_PRIMARY}; "
                    f"border: 2px solid {ACCENT_BLUE}; border-radius: 0px; font-weight: bold; "
                    "text-align: left; padding: 4px 10px; font-size: 12px; }}"
                )
            else:
                btn.setStyleSheet(
                    f"QPushButton {{ background-color: {BG_CRUST}; color: {TEXT_SUB}; "
                    f"border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; "
                    "text-align: left; padding: 4px 10px; font-size: 12px; }} "
                    f"QPushButton:hover {{ border-color: {ACCENT_BLUE}; color: {TEXT_PRIMARY}; }}"
                )

    def _go_step(self, idx: int) -> None:
        self._step_idx = max(0, min(2, int(idx)))
        self.stack.setCurrentIndex(self._step_idx)
        for i, pill in enumerate(self._step_pills):
            if i == self._step_idx:
                pill.setStyleSheet(
                    f"QPushButton {{ background-color: {BG_ELEVATED}; color: {TEXT_PRIMARY}; "
                    f"border: 2px solid {ACCENT_BLUE}; border-radius: 0px; font-weight: bold; font-size: 12px; }}"
                )
            elif i < self._step_idx:
                pill.setStyleSheet(
                    f"QPushButton {{ background-color: {BG_MANTLE}; color: {ACCENT_GREEN}; "
                    f"border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; font-size: 12px; }}"
                )
            else:
                pill.setStyleSheet(
                    f"QPushButton {{ background-color: {BG_CRUST}; color: {TEXT_MUTED}; "
                    f"border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; font-size: 12px; }}"
                )
        self.btn_prev.setVisible(self._step_idx > 0)
        if self._step_idx == 2:
            self._refresh_try_buttons()
            self.btn_next.setText("✓ 完成並套用設定")
            self.btn_next.setStyleSheet(SUCCESS_BTN_STYLE)
        else:
            self.btn_next.setText("下一步 →")
            self.btn_next.setStyleSheet(PRIMARY_BTN_STYLE)

    def _apply_selections(self) -> None:
        # 1. 同步平台輸入框
        yt = self.in_yt.text().strip()
        tw = self.in_tw.text().strip()
        ec = self.in_ec.text().strip()
        if hasattr(self.main_app, "yt_input") and yt != self.main_app.yt_input.text().strip():
            self.main_app.yt_input.setText(yt)
        if hasattr(self.main_app, "twitch_input") and tw != self.main_app.twitch_input.text().strip():
            self.main_app.twitch_input.setText(tw)
        if hasattr(self.main_app, "ecpay_input") and ec != self.main_app.ecpay_input.text().strip():
            self.main_app.ecpay_input.setText(ec)

        # 2. 同步全工具主題（若使用者有變更）
        if self._selected_theme_idx != getattr(self.main_app, "active_global_theme_idx", 0):
            if hasattr(self.main_app, "apply_global_theme"):
                self.main_app.apply_global_theme(self._selected_theme_idx, show_toast=False)

        # 3. 同步歌回音訊輸出裝置
        pk = getattr(self.main_app, "page_karaoke", None)
        if pk is not None and hasattr(pk, "device_combo"):
            sel_dev = self.cmb_audio.currentData()
            idx = pk.device_combo.findData(sel_dev)
            if idx >= 0 and pk.device_combo.currentIndex() != idx:
                pk.device_combo.setCurrentIndex(idx)

        self.main_app.onboarding_done = True
        self.main_app.save_config()

    def _on_next_or_finish(self) -> None:
        if self._step_idx < 2:
            self._go_step(self._step_idx + 1)
            return
        self._apply_selections()
        self.accept()
        if hasattr(self.main_app, "show_toast"):
            self.main_app.show_toast("🎉 快速設定已套用！隨時可點擊「OBS 小抄」重看教學")

    def _refresh_try_buttons(self) -> None:
        if not hasattr(self, "btn_try_sc"):
            return
        sc_open = bool(getattr(self.main_app, "obs_window", None) and self.main_app.obs_window.isVisible())
        self.btn_try_sc.setText(" 關閉 SC 卡片視窗" if sc_open else " 試開 SC 卡片視窗")

        pk = getattr(self.main_app, "page_karaoke", None)
        lrc_open = bool(pk and getattr(pk, "obs_lyrics_win", None) and pk.obs_lyrics_win.isVisible())
        self.btn_try_lrc.setText(" 關閉歌回透明歌詞" if lrc_open else " 試開歌回透明歌詞")

        chat_open = bool(getattr(self.main_app, "live_chat_window", None) and self.main_app.live_chat_window.isVisible())
        self.btn_try_chat.setText(" 關閉 OBS 聊天室" if chat_open else " 試開 OBS 聊天室")

    def _place_preview_beside(self, win: QWidget, prefer_below: bool = False) -> None:
        from PyQt5.QtWidgets import QApplication
        scr = QApplication.screenAt(self.frameGeometry().center()) or QApplication.primaryScreen()
        avail = scr.availableGeometry() if scr else None
        g = self.frameGeometry()
        if prefer_below:
            x, y = g.left(), g.bottom() + 14
        else:
            x, y = g.right() + 18, g.top()
        if avail is not None:
            if not prefer_below and x + win.width() > avail.right():
                x = max(avail.left() + 12, g.left() - win.width() - 18)
            if prefer_below and y + win.height() > avail.bottom():
                y = max(avail.top() + 12, g.top() - win.height() - 14)
            x = max(avail.left() + 12, min(x, avail.right() - win.width() - 12))
            y = max(avail.top() + 12, min(y, avail.bottom() - win.height() - 12))
        win.move(int(x), int(y))

    def _try_open_sc_overlay(self) -> None:
        self._apply_selections()
        was_open = bool(getattr(self.main_app, "obs_window", None) and self.main_app.obs_window.isVisible())
        self.main_app.toggle_obs_window()
        if not was_open:
            if not getattr(self.main_app, "cards", None) and hasattr(self.main_app, "inject_selected_test_event"):
                try:
                    if hasattr(self.main_app, "inject_type_combo"):
                        self.main_app.inject_type_combo.setCurrentIndex(0)
                    self.main_app.inject_selected_test_event()
                except Exception:
                    pass
            obs_w = getattr(self.main_app, "obs_window", None)
            if obs_w is not None and obs_w.isVisible():
                self._place_preview_beside(obs_w, prefer_below=False)
        self._refresh_try_buttons()

    def _try_open_lyrics_overlay(self) -> None:
        self._apply_selections()
        pk = getattr(self.main_app, "page_karaoke", None)
        if pk is not None and hasattr(pk, "toggle_obs_lyrics_window"):
            was_open = bool(pk.obs_lyrics_win and pk.obs_lyrics_win.isVisible())
            pk.toggle_obs_lyrics_window()
            if not was_open and pk.obs_lyrics_win and pk.obs_lyrics_win.isVisible():
                self._place_preview_beside(pk.obs_lyrics_win, prefer_below=True)
        self._refresh_try_buttons()

    def _try_open_chat_overlay(self) -> None:
        self._apply_selections()
        was_open = bool(getattr(self.main_app, "live_chat_window", None) and self.main_app.live_chat_window.isVisible())
        self.main_app.toggle_live_chat_obs()
        if not was_open:
            cw = getattr(self.main_app, "live_chat_window", None)
            if cw is not None and cw.isVisible():
                self._place_preview_beside(cw, prefer_below=False)
        self._refresh_try_buttons()
