import csv
from datetime import datetime, timedelta
import html
import os
import re
import threading
import weakref

from PyQt5.QtCore import QEasingCurve, QPoint, QPointF, QRectF, QSize, Qt, QTimer, QVariantAnimation, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QIcon, QPainter, QPen
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from config import CURRENCY_SYMBOLS, DISPLAY_CURRENCIES, EXCHANGE_RATES, ICON_FILE
from icons import get_duotone_icon, get_duotone_pixmap
from theme import (
    ACCENT_BLUE,
    ACCENT_GREEN,
    ACCENT_PURPLE,
    ACCENT_YELLOW,
    BG_CRUST,
    BG_ELEVATED,
    BG_MANTLE,
    BORDER_SUBTLE,
    DANGER_BTN_STYLE,
    MAIN_STYLESHEET,
    PRIMARY_BTN_STYLE,
    SUB_TAB_STYLE,
    SUCCESS_BTN_STYLE,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SUB,
)
from ui_animations import SegmentedSlidingPill, animate_metric_text, install_hover_glow, is_animations_enabled
from utils import (
    classify_record_source,
    fetch_youtube_membership_tiers_detailed,
    fetch_youtube_video_title,
    format_display_name,
    get_exchange_rate,
    get_exchange_rate_info,
    get_local_emote_path,
    parse_amount_details,
    refresh_exchange_rates_async,
)
from widgets_common import AsyncThumbnailLabel, NoFocusItemDelegate

_EMOJI_TAG_RE = re.compile(r"\[\[EMOJI:.*?\|(.*?)\]\]")


def _clean_chat_text(text: str) -> str:
    """將 [[EMOJI:url|txt]] 轉為乾淨可讀文字並去除多餘換行"""
    if not text:
        return ""
    cleaned = _EMOJI_TAG_RE.sub(lambda m: m.group(1) or "[貼圖]", text)
    return cleaned.replace("\n", " ").strip()


def _format_log_html_with_emotes(text: str) -> str:
    """將留言中的 [[EMOJI:url|txt]] 轉為本地 <img> 貼圖，其餘做安全 HTML 跳脫"""
    if not text:
        return ""
    out = []
    last = 0
    for m in re.finditer(r"\[\[EMOJI:(.*?)\|(.*?)\]\]", text):
        out.append(html.escape(text[last : m.start()]))
        e_url, e_txt = m.group(1), m.group(2)
        local_p = get_local_emote_path(e_url)
        if local_p:
            out.append(f"<img src='{local_p}' width='20' height='20' style='vertical-align:middle;'>")
        else:
            out.append(html.escape(e_txt))
        last = m.end()
    out.append(html.escape(text[last:]))
    return "".join(out).replace("\n", " ")


def _aggregate_revenue(records):
    """共用收益彙總：避免 SessionStatWidget 與月/年報表重複撰寫分類邏輯"""
    totals = {"yt_sc": 0, "yt_gift": 0, "twitch": 0, "ecpay": 0, "hivebee": 0, "bmac": 0}
    max_single = 0
    real_count = 0
    for c in records:
        ev = c.get("event_type", "sc")
        if ev in ("system", "raid"):
            continue
        real_count += 1
        src_key = classify_record_source(c)
        val = int(c.get("est_twd", 0) or 0)
        totals[src_key] = totals.get(src_key, 0) + val
        if val > max_single:
            max_single = val

    grand_total = sum(totals.values())
    avg_val = int(grand_total / real_count) if real_count > 0 else 0
    return totals, grand_total, real_count, max_single, avg_val


def _make_metric_card(title: str, val: str, height: int = 74, accent: str = "#9cb8f0") -> QFrame:
    box = QFrame()
    box.setFixedHeight(height)
    box.setStyleSheet(
        f"QFrame {{ background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; "
        f"border-top: 2px solid {accent}; border-radius: 0px; }} "
        "QLabel { border: none; background: transparent; }"
    )
    v = QVBoxLayout(box)
    v.setContentsMargins(14, 10, 14, 10)
    v.setSpacing(4)
    lbl_t = QLabel(title)
    lbl_t.setStyleSheet(f"color: {TEXT_SUB}; font-size: 11px; font-weight: bold;")
    lbl_v = QLabel(val)
    lbl_v.setStyleSheet(f"color: {accent}; font-size: 19px; font-weight: bold;")
    animate_metric_text(lbl_v, val, duration_ms=440, from_zero=True)
    v.addWidget(lbl_t)
    v.addWidget(lbl_v)
    return box


def _make_stat_pill(text: str, fg: str, bg: str = "#11111b") -> QLabel:
    lbl = QLabel(text)
    lbl.setStyleSheet(
        f"background-color: {bg}; color: {fg}; border: 1px solid #2b2f36; "
        f"border-radius: 0px; padding: 3px 10px; font-size: 12px; font-weight: bold;"
    )
    return lbl


def _source_badge_info(source: str, ev_type: str):
    if source == "Twitch":
        label = {"gift": "TW 贈訂", "milestone": "TW 訂閱", "raid": "TW 降落", "chat": "Twitch"}.get(ev_type, "Twitch")
        return label, QColor("#c4b0ea")
    if source == "ECPay" or ev_type == "ecpay":
        return "綠界", QColor("#94d1b0")
    if source == "HiveBee" or ev_type == "hivebee":
        return "HiveBee", QColor("#e6ce96")
    if source == "BMAC" or ev_type == "bmac":
        return "BMAC", QColor("#ebb696")
    if ev_type == "gift":
        return "YT 贈訂", QColor("#e6a0b0")
    if ev_type == "milestone":
        return "YT 會員", QColor("#99d6cc")
    if ev_type == "raid":
        return "YT 降落", QColor("#92cde6")
    if ev_type == "chat":
        return "YouTube", QColor("#e3a3b1")
    return "YT SC", QColor("#e6a0b0")


# ===============================================
# YouTube 會員等級與價格管理視窗 (自動抓取 + 快速設定)
# ===============================================
class MembershipTiersDialog(QDialog):
    fetch_finished = pyqtSignal(dict, str)

    def __init__(self, main_app, parent=None):
        super().__init__(parent)
        self.main_app = main_app
        self.setWindowTitle("[設定] YouTube 會員等級與價格")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.resize(560, 560)
        self.setStyleSheet(MAIN_STYLESHEET)
        self.fetch_finished.connect(self._on_fetch_finished)

        self._init_ui()
        self._load_tiers_to_table()

    def _init_ui(self) -> None:
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 14, 16, 16)
        v.setSpacing(12)

        hint = QLabel(
            "當觀眾新加入會員、升級等級或送出會員里程碑時，系統會依下方等級名稱自動對應正確月費（贈訂則以最低階價格計算），並自動在「觀眾管理」加上會員標籤。"
        )
        hint.setWordWrap(True)
        hint.setStyleSheet(
            "background-color: #14161a; border: 1px solid #2c4f41; border-radius: 0px; padding: 10px; color: #8fd4ae; font-size: 12px;"
        )
        v.addWidget(hint)

        # 自動抓取區（支援匯入自己的 cookies.txt 突破 YouTube 未登入限制）
        fetch_frame = QFrame()
        fetch_frame.setStyleSheet(
            "QFrame { background-color: #1e2025; border: 1px solid #2b2f36; border-radius: 0px; }"
            "QLabel { border: none; background: transparent; }"
        )
        fv = QVBoxLayout(fetch_frame)
        fv.setContentsMargins(12, 10, 12, 10)
        fv.setSpacing(8)

        row_ck = QHBoxLayout()
        self.cookies_input = QLineEdit()
        self.cookies_input.setPlaceholderText("可選：選擇 YouTube cookies.txt 以自動抓取完整會員價格表...")
        self.cookies_input.setText(getattr(self.main_app, "saved_yt_cookies_path", "") or "")
        self.cookies_input.setReadOnly(True)
        btn_pick_ck = QPushButton(" 選 cookies.txt")
        btn_pick_ck.setIcon(get_duotone_icon("upload", 14, "blue"))
        btn_pick_ck.setIconSize(QSize(14, 14))
        btn_pick_ck.clicked.connect(self._pick_cookies)
        btn_clr_ck = QPushButton("清除")
        btn_clr_ck.clicked.connect(self._clear_cookies)
        row_ck.addWidget(self.cookies_input, 1)
        row_ck.addWidget(btn_pick_ck)
        row_ck.addWidget(btn_clr_ck)
        fv.addLayout(row_ck)

        row_fetch = QHBoxLayout()
        self.btn_auto_fetch = QPushButton(" 從 YouTube 自動抓取所有會員價格")
        self.btn_auto_fetch.setIcon(get_duotone_icon("refresh", 14, "blue"))
        self.btn_auto_fetch.setIconSize(QSize(14, 14))
        self.btn_auto_fetch.setFixedHeight(34)
        self.btn_auto_fetch.setStyleSheet(PRIMARY_BTN_STYLE)
        self.btn_auto_fetch.clicked.connect(self._start_auto_fetch)
        row_fetch.addWidget(self.btn_auto_fetch, 1)
        fv.addLayout(row_fetch)

        self.lbl_fetch_status = QLabel("提示：聊天室偵測到新會員等級名稱時也會自動學習加入下方清單。")
        self.lbl_fetch_status.setWordWrap(True)
        self.lbl_fetch_status.setStyleSheet("color: #94a3b8; font-size: 12px;")
        fv.addWidget(self.lbl_fetch_status)
        v.addWidget(fetch_frame)

        # 等級價格表格
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["會員等級名稱 (與 YouTube 顯示一致)", "每月價格 (TWD)"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.setColumnWidth(1, 140)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setFocusPolicy(Qt.NoFocus)
        self.table.setItemDelegate(NoFocusItemDelegate(self.table))
        self.table.verticalHeader().setVisible(False)
        v.addWidget(self.table, 1)

        # 快速操作列
        act_h = QHBoxLayout()
        btn_add = QPushButton(" 新增一階")
        btn_add.setIcon(get_duotone_icon("plus", 13, "green"))
        btn_add.setIconSize(QSize(13, 13))
        btn_add.clicked.connect(lambda: self._append_row("", 75))
        btn_preset = QPushButton(" 套用台灣常用 4 階")
        btn_preset.setIcon(get_duotone_icon("sparkle", 13, "amber"))
        btn_preset.setIconSize(QSize(13, 13))
        btn_preset.setToolTip("快速填入常見台灣 YT 價位 (75 / 150 / 300 / 750)，再改成你的方案名稱")
        btn_preset.clicked.connect(self._add_tw_presets)
        btn_del = QPushButton(" 刪除所選")
        btn_del.setIcon(get_duotone_icon("trash", 13, "rose"))
        btn_del.setIconSize(QSize(13, 13))
        btn_del.setStyleSheet(DANGER_BTN_STYLE)
        btn_del.clicked.connect(self._delete_selected_row)
        act_h.addWidget(btn_add)
        act_h.addWidget(btn_preset)
        act_h.addStretch()
        act_h.addWidget(btn_del)
        v.addLayout(act_h)

        # 底部儲存
        bot_h = QHBoxLayout()
        bot_h.addStretch()
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        btn_save = QPushButton(" 儲存會員價格表")
        btn_save.setIcon(get_duotone_icon("check", 14, "green"))
        btn_save.setIconSize(QSize(14, 14))
        btn_save.setStyleSheet(SUCCESS_BTN_STYLE)
        btn_save.setFixedHeight(36)
        btn_save.clicked.connect(self._save_and_close)
        bot_h.addWidget(btn_cancel)
        bot_h.addWidget(btn_save)
        v.addLayout(bot_h)

    def _append_row(self, name: str, price: int) -> None:
        r = self.table.rowCount()
        self.table.insertRow(r)
        it_name = QTableWidgetItem(str(name))
        it_price = QTableWidgetItem(str(int(price)))
        it_price.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.table.setItem(r, 0, it_name)
        self.table.setItem(r, 1, it_price)

    def _load_tiers_to_table(self) -> None:
        self.table.setRowCount(0)
        tiers = getattr(self.main_app, "member_tiers_cache", None) or {"Member": 75}
        for name, price in sorted(tiers.items(), key=lambda kv: int(kv[1] or 0)):
            self._append_row(name, int(price or 75))

    def _add_tw_presets(self) -> None:
        existing = {
            (self.table.item(r, 0).text().strip() if self.table.item(r, 0) else "")
            for r in range(self.table.rowCount())
        }
        for nm, pr in (("一階會員", 75), ("二階會員", 150), ("三階會員", 300), ("四階會員", 750)):
            if nm not in existing:
                self._append_row(nm, pr)

    def _delete_selected_row(self) -> None:
        r = self.table.currentRow()
        if r >= 0:
            self.table.removeRow(r)

    def _pick_cookies(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "選擇 YouTube cookies.txt (Netscape 格式)", "", "Cookies (*.txt);;All (*.*)")
        if p:
            p_std = p.replace("\\", "/")
            self.cookies_input.setText(p_std)
            self.main_app.saved_yt_cookies_path = p_std
            self.main_app.save_config()

    def _clear_cookies(self) -> None:
        self.cookies_input.clear()
        self.main_app.saved_yt_cookies_path = ""
        self.main_app.save_config()

    def _start_auto_fetch(self) -> None:
        yt_url = self.main_app.yt_input.text().strip() or getattr(self.main_app, "saved_yt_input", "")
        if not yt_url:
            QMessageBox.warning(self, "提示", "請先在主畫面輸入你的 YouTube 頻道連結！")
            return
        ck_path = self.cookies_input.text().strip()
        self.btn_auto_fetch.setEnabled(False)
        self.btn_auto_fetch.setText(" 正在從 YouTube 抓取會員方案...")
        self.lbl_fetch_status.setText("連線至 YouTube 會員頁面中...")

        def _task():
            tiers, msg = fetch_youtube_membership_tiers_detailed(yt_url, cookies_path=ck_path)
            self.fetch_finished.emit(tiers, msg)

        threading.Thread(target=_task, daemon=True).start()

    def _on_fetch_finished(self, tiers: dict, msg: str) -> None:
        self.btn_auto_fetch.setEnabled(True)
        self.btn_auto_fetch.setText(" 從 YouTube 自動抓取所有會員價格")
        self.lbl_fetch_status.setText(msg)
        if tiers:
            self.lbl_fetch_status.setStyleSheet("color: #4ade80; font-size: 12px; font-weight: bold;")
            # 合併進表格（以剛抓到的最新價格為主）
            merged = self._collect_table_tiers()
            merged.update(tiers)
            self.table.setRowCount(0)
            for nm, pr in sorted(merged.items(), key=lambda kv: int(kv[1])):
                self._append_row(nm, pr)
        else:
            self.lbl_fetch_status.setStyleSheet("color: #fbbf24; font-size: 12px;")

    def _collect_table_tiers(self) -> dict:
        out = {}
        for r in range(self.table.rowCount()):
            it_n = self.table.item(r, 0)
            it_p = self.table.item(r, 1)
            nm = it_n.text().strip() if it_n else ""
            raw_p = it_p.text().strip() if it_p else ""
            if not nm:
                continue
            digits = re.sub(r"[^\d]", "", raw_p)
            price = int(digits) if digits else 75
            if price > 0:
                out[nm] = price
        return out

    def _save_and_close(self) -> None:
        tiers = self._collect_table_tiers()
        if not tiers:
            tiers = {"Member": 75}
        self.main_app.member_tiers_cache = tiers
        self.main_app.saved_yt_cookies_path = self.cookies_input.text().strip()
        self.main_app.save_config()
        if hasattr(self.main_app, "show_toast"):
            summary = ", ".join(f"{k}(${v})" for k, v in tiers.items())
            self.main_app.show_toast(f"👑 已儲存 {len(tiers)} 個會員等級：{summary}")
        self.accept()


# ===============================================
# 即時匯率檢視與換算視窗 (Exchange Rates Studio)
# ===============================================
class ExchangeRatesDialog(QDialog):
    rates_refreshed = pyqtSignal(bool, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("[設定] 即時匯率表與換算工具")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.resize(560, 620)
        self.setStyleSheet(MAIN_STYLESHEET)
        self.updated_any = False
        self.rates_refreshed.connect(self._on_rates_refreshed)

        self._init_ui()
        self._populate_table()

    def _init_ui(self) -> None:
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 14, 16, 16)
        v.setSpacing(12)

        top = QHBoxLayout()
        self.lbl_meta = QLabel("資料來源：-")
        self.lbl_meta.setStyleSheet("color: #94a3b8; font-size: 12px;")
        self.btn_refresh = QPushButton(" 立即更新最新匯率")
        self.btn_refresh.setIcon(get_duotone_icon("refresh", 14, "blue"))
        self.btn_refresh.setIconSize(QSize(14, 14))
        self.btn_refresh.setFixedHeight(32)
        self.btn_refresh.setStyleSheet(PRIMARY_BTN_STYLE)
        self.btn_refresh.clicked.connect(self._trigger_refresh)
        top.addWidget(self.lbl_meta, 1)
        top.addWidget(self.btn_refresh)
        v.addLayout(top)

        # 快速換算列
        calc_frame = QFrame()
        calc_frame.setStyleSheet(
            "QFrame { background-color: #1e2025; border: 1px solid #2b2f36; border-radius: 0px; }"
            "QLabel { border: none; background: transparent; }"
        )
        ch = QHBoxLayout(calc_frame)
        ch.setContentsMargins(12, 10, 12, 10)
        ch.setSpacing(8)
        ch.addWidget(QLabel("快速換算："))

        self.calc_amt = QDoubleSpinBox()
        self.calc_amt.setRange(0.0, 99999999.0)
        self.calc_amt.setDecimals(2)
        self.calc_amt.setValue(10.0)
        self.calc_amt.setFixedWidth(110)
        self.calc_amt.valueChanged.connect(self._update_calc)

        self.calc_curr = QComboBox()
        self.calc_curr.setFixedWidth(84)
        self.calc_curr.currentTextChanged.connect(self._update_calc)

        self.calc_result = QLabel("≈ NT$ 0")
        self.calc_result.setStyleSheet("color: #8fd4ae; font-size: 15px; font-weight: bold;")

        ch.addWidget(self.calc_amt)
        ch.addWidget(self.calc_curr)
        ch.addWidget(QLabel("→"))
        ch.addWidget(self.calc_result, 1)
        v.addWidget(calc_frame)

        # 搜尋框
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("搜尋幣別代碼（例如 USD、JPY、MYR、SGD、IDR）...")
        self.search_input.setFixedHeight(32)
        self.search_input.textChanged.connect(self._populate_table)
        v.addWidget(self.search_input)

        # 匯率表格
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["幣別代碼", "常用符號", "1 單位 ≈ 台幣 (TWD)"])
        self.table.setColumnWidth(0, 110)
        self.table.setColumnWidth(1, 100)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setFocusPolicy(Qt.NoFocus)
        self.table.setItemDelegate(NoFocusItemDelegate(self.table))
        self.table.verticalHeader().setVisible(False)
        v.addWidget(self.table, 1)

    def _ordered_codes(self, rates: dict) -> list:
        common = [c for c in DISPLAY_CURRENCIES if c in rates]
        rest = sorted(c for c in rates.keys() if c not in common)
        return common + rest

    def _populate_table(self) -> None:
        rates, updated_at, source = get_exchange_rate_info()
        time_part = f" ｜ 最後更新：{updated_at}" if updated_at else ""
        self.lbl_meta.setText(f"來源：{source}（共 {len(rates)} 種幣別）{time_part}")

        ordered = self._ordered_codes(rates)
        prev_curr = self.calc_curr.currentText() or "USD"
        self.calc_curr.blockSignals(True)
        self.calc_curr.clear()
        self.calc_curr.addItems(ordered)
        if prev_curr in ordered:
            self.calc_curr.setCurrentText(prev_curr)
        self.calc_curr.blockSignals(False)
        self._update_calc()

        kw = self.search_input.text().strip().upper()
        filtered = [c for c in ordered if not kw or kw in c or kw in CURRENCY_SYMBOLS.get(c, "").upper()]

        from theme import theme_hex
        self.table.setRowCount(len(filtered))
        for i, code in enumerate(filtered):
            rate = rates[code]
            sym = CURRENCY_SYMBOLS.get(code, "-")
            it_code = QTableWidgetItem(code)
            it_code.setTextAlignment(Qt.AlignCenter)
            raw_code_col = "#9cb8f0" if code in DISPLAY_CURRENCIES else "#d6deeb"
            it_code.setData(Qt.UserRole + 99, raw_code_col)
            it_code.setForeground(QColor(theme_hex(raw_code_col)))

            it_sym = QTableWidgetItem(sym)
            it_sym.setTextAlignment(Qt.AlignCenter)
            it_sym.setData(Qt.UserRole + 99, "#a3b1cc")
            it_sym.setForeground(QColor(theme_hex("#a3b1cc")))

            rate_txt = f"NT$ {rate:.4f}" if rate < 1 else f"NT$ {rate:.2f}"
            it_rate = QTableWidgetItem(rate_txt)
            it_rate.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            it_rate.setData(Qt.UserRole + 99, "#e8cf94")
            it_rate.setForeground(QColor(theme_hex("#e8cf94")))

            self.table.setItem(i, 0, it_code)
            self.table.setItem(i, 1, it_sym)
            self.table.setItem(i, 2, it_rate)

    def _update_calc(self) -> None:
        code = self.calc_curr.currentText()
        rate = get_exchange_rate(code) or 1.0
        twd = int(round(self.calc_amt.value() * rate))
        self.calc_result.setText(f"≈ NT$ {twd:,}  (1 {code} ≈ {rate:.4f} TWD)")

    def _trigger_refresh(self) -> None:
        self.btn_refresh.setEnabled(False)
        self.btn_refresh.setText(" 更新中...")
        refresh_exchange_rates_async(force=True, callback=lambda ok, msg: self.rates_refreshed.emit(ok, msg))

    def _on_rates_refreshed(self, ok: bool, msg: str) -> None:
        self.btn_refresh.setEnabled(True)
        self.btn_refresh.setText(" 立即更新最新匯率")
        if ok:
            self.updated_any = True
            self._populate_table()
        QMessageBox.information(self, "匯率更新結果" if ok else "匯率更新失敗", msg)


# ===============================================
# 手動修正單筆斗內金額／幣別視窗
# ===============================================
class EditDonationDialog(QDialog):
    def __init__(self, record: dict, parent=None):
        super().__init__(parent)
        self.record = record
        self.setWindowTitle("[設定] 修正單筆斗內幣別與金額")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.resize(440, 320)
        self.setStyleSheet(MAIN_STYLESHEET)

        cur_code, cur_val, _fmt, _twd, _known = parse_amount_details(
            record.get("raw_amount_str") or str(record.get("est_twd", 0)),
            default_currency="TWD",
        )
        if cur_val <= 0 and int(record.get("est_twd") or 0) > 0:
            cur_val = float(record.get("est_twd", 0))
            cur_code = "TWD"

        rates, _upd, _src = get_exchange_rate_info()
        ordered_codes = [c for c in DISPLAY_CURRENCIES if c in rates] + sorted(
            c for c in rates.keys() if c not in DISPLAY_CURRENCIES
        )
        if cur_code not in ordered_codes:
            ordered_codes.insert(0, cur_code)

        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(12)

        info_box = QFrame()
        info_box.setStyleSheet(
            "QFrame { background-color: #1e2025; border: 1px solid #2b2f36; border-radius: 0px; }"
            "QLabel { border: none; background: transparent; }"
        )
        iv = QVBoxLayout(info_box)
        iv.setContentsMargins(12, 10, 12, 10)
        iv.setSpacing(4)
        clean_name = format_display_name(record.get("name", "Viewer"))
        orig_raw = record.get("orig_amount_str") or record.get("raw_amount_str") or "-"
        lbl_who = QLabel(f"{clean_name}   ｜   {record.get('timestamp', '')}")
        lbl_who.setStyleSheet("color: #7aa2f7; font-weight: bold;")
        lbl_orig = QLabel(f"原始紀錄金額：{orig_raw}（目前入帳 NT$ {int(record.get('est_twd') or 0):,}）")
        lbl_orig.setStyleSheet("color: #94a3b8; font-size: 12px;")
        msg_preview = _clean_chat_text(record.get("raw_msg", ""))[:60]
        lbl_msg = QLabel(f"留言：{msg_preview or '(無留言)'}")
        lbl_msg.setStyleSheet("color: #e2e8f0; font-size: 12px;")
        iv.addWidget(lbl_who)
        iv.addWidget(lbl_orig)
        iv.addWidget(lbl_msg)
        v.addWidget(info_box)

        form = QFormLayout()
        form.setSpacing(10)

        self.combo_curr = QComboBox()
        self.combo_curr.addItems(ordered_codes)
        self.combo_curr.setCurrentText(cur_code)
        self.combo_curr.currentTextChanged.connect(self._recalc_twd)

        self.spin_val = QDoubleSpinBox()
        self.spin_val.setRange(0.0, 99999999.0)
        self.spin_val.setDecimals(2)
        self.spin_val.setValue(cur_val)
        self.spin_val.valueChanged.connect(self._recalc_twd)

        self.spin_twd = QSpinBox()
        self.spin_twd.setRange(0, 99999999)
        self.spin_twd.setPrefix("NT$ ")
        self.spin_twd.setValue(int(record.get("est_twd") or 0))

        self.lbl_rate_hint = QLabel("")
        self.lbl_rate_hint.setStyleSheet("color: #64748b; font-size: 11px;")

        form.addRow("正確幣別：", self.combo_curr)
        form.addRow("原幣金額：", self.spin_val)
        form.addRow("入帳台幣 (可微調)：", self.spin_twd)
        form.addRow("", self.lbl_rate_hint)
        v.addLayout(form)
        self._update_rate_hint()

        btns = QHBoxLayout()
        btns.addStretch()
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        btn_save = QPushButton(" 儲存修正")
        btn_save.setIcon(get_duotone_icon("check", 14, "green"))
        btn_save.setIconSize(QSize(14, 14))
        btn_save.setStyleSheet(SUCCESS_BTN_STYLE)
        btn_save.clicked.connect(self.accept)
        btns.addWidget(btn_cancel)
        btns.addWidget(btn_save)
        v.addLayout(btns)

    def _update_rate_hint(self) -> None:
        code = self.combo_curr.currentText()
        rate = get_exchange_rate(code)
        if rate is not None:
            self.lbl_rate_hint.setText(f"套用即時匯率：1 {code} ≈ {rate:.4f} TWD")
        else:
            self.lbl_rate_hint.setText("未找到此幣別匯率，請手動填寫台幣金額")

    def _recalc_twd(self) -> None:
        self._update_rate_hint()
        code = self.combo_curr.currentText()
        rate = get_exchange_rate(code)
        if rate is not None:
            self.spin_twd.setValue(int(round(self.spin_val.value() * rate)))

    def get_result(self):
        code = self.combo_curr.currentText().strip().upper()
        val = self.spin_val.value()
        val_txt = f"{int(val)}" if float(val).is_integer() else f"{val:.2f}"
        new_amt_str = f"{code} {val_txt}"
        new_twd = int(self.spin_twd.value())
        return new_amt_str, new_twd


# ===============================================
# 美化版深色「場次聊天 & 斗內紀錄」視窗 (無格線時間軸，雙分頁：全部聊天 / 僅看斗內)
# ===============================================
class LogHistoryDialog(QDialog):
    CHAT_PAGE_SIZE = 250

    def __init__(
        self,
        records,
        main_app,
        parent=None,
        session_id: str = "",
        session_title: str = "",
        session_thumb: str = "",
    ):
        super().__init__(parent)
        self.main_app = main_app
        self.session_id = session_id
        self.session_title = session_title or (f"直播場次 ({session_id})" if session_id else "場次歷史紀錄")
        self.session_thumb = session_thumb
        self.donation_records = [c for c in (records or []) if c.get("event_type") != "system"]

        self.setWindowTitle(f"[設定] 場次紀錄 — {self.session_title}")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.resize(900, 660)
        self.setStyleSheet(MAIN_STYLESHEET + SUB_TAB_STYLE)

        self._all_chat_rows = []
        self._all_donation_rows = []
        self._filtered_chat_rows = []
        self._filtered_donation_rows = []
        self._chat_visible_limit = self.CHAT_PAGE_SIZE

        self._load_combined_data()
        self._init_ui()
        self._apply_filters()

    def _load_combined_data(self) -> None:
        """從 SQLite 讀取本場完整聊天，並合併第三方贊助與歷史斗內紀錄"""
        db = getattr(self.main_app, "audience_db", None)
        db_rows = db.get_session_messages(self.session_id) if (db and self.session_id) else []

        chat_rows = []
        db_donation_sigs = set()

        for r in db_rows:
            is_don = bool(r.get("is_donation") or int(r.get("est_twd") or 0) > 0)
            remark = (r.get("remark") or "").strip()
            raw_name = format_display_name(r.get("latest_name") or r.get("viewer_key") or "Viewer")
            raw_msg = r.get("message") or ""
            row = {
                "timestamp": r.get("timestamp", ""),
                "source": r.get("platform") or "YouTube",
                "event_type": r.get("event_type") or ("sc" if is_don else "chat"),
                "name": raw_name,
                "remark": remark,
                "raw_name": raw_name,
                "amount_str": r.get("amount_str") or (f"NT$ {int(r.get('est_twd') or 0):,}" if is_don else ""),
                "est_twd": int(r.get("est_twd") or 0),
                "message": _clean_chat_text(raw_msg),
                "raw_message": raw_msg,
                "is_donation": is_don,
            }
            chat_rows.append(row)
            if is_don:
                db_donation_sigs.add((row["timestamp"][:16], row["raw_name"], row["est_twd"]))

        donation_rows = []
        for c in self.donation_records:
            ev_type = c.get("event_type", "sc")
            source = c.get("source", "YouTube" if ev_type != "ecpay" else "ECPay")
            name = c.get("name", "Viewer")
            clean_n = format_display_name(name)
            est_twd = int(c.get("est_twd", 0) or 0)
            raw_msg = c.get("raw_msg", "") or ""
            msg = _clean_chat_text(raw_msg)
            if ev_type == "gift" and not msg:
                msg = f"贈送了 {c.get('gift_count', 1)} 份訂閱/會員！"
                raw_msg = msg
            amt_str = c.get("raw_amount_str") or (f"NT$ {est_twd:,}" if est_twd > 0 else "")
            d_row = {
                "timestamp": c.get("timestamp", ""),
                "source": source,
                "event_type": ev_type,
                "name": clean_n,
                "remark": "",
                "raw_name": name,
                "amount_str": amt_str,
                "est_twd": est_twd,
                "message": msg,
                "raw_message": raw_msg,
                "is_donation": True,
                "record_ref": c,
            }
            donation_rows.append(d_row)

            # 第三方贊助（綠界/蜂巢/BMAC）或舊版尚未寫進 SQLite 的斗內，也併入全部聊天時間軸
            sig = (d_row["timestamp"][:16], clean_n, est_twd)
            if sig not in db_donation_sigs:
                chat_rows.append(d_row)

        chat_rows.sort(key=lambda x: x["timestamp"], reverse=True)
        donation_rows.sort(key=lambda x: x["timestamp"], reverse=True)
        self._all_chat_rows = chat_rows
        self._all_donation_rows = donation_rows

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 16)
        root.setSpacing(12)

        # 1. 頂部場次資訊卡片
        header_card = QFrame()
        header_card.setStyleSheet(
            "QFrame { background-color: #1e2025; border: 1px solid #2b2f36; border-radius: 0px; } "
            "QLabel { border: none; background: transparent; }"
        )
        head_h = QHBoxLayout(header_card)
        head_h.setContentsMargins(14, 12, 14, 12)
        head_h.setSpacing(14)

        if self.session_thumb:
            thumb = AsyncThumbnailLabel(116, 65, radius=6)
            thumb.load_image(self.session_thumb)
            head_h.addWidget(thumb)

        info_v = QVBoxLayout()
        info_v.setSpacing(6)
        lbl_title = QLabel(self.session_title)
        lbl_title.setStyleSheet("font-size: 16px; font-weight: bold; color: #e2e8f0;")
        lbl_title.setWordWrap(True)
        info_v.addWidget(lbl_title)

        db = getattr(self.main_app, "audience_db", None)
        _chat_cnt, uniq_viewers = db.get_session_chat_stats(self.session_id) if (db and self.session_id) else (0, 0)
        total_twd = sum(r["est_twd"] for r in self._all_donation_rows if r["event_type"] != "raid")
        don_cnt = len(self._all_donation_rows)

        self.pills_h = QHBoxLayout()
        self.pills_h.setSpacing(8)
        self.pill_chat = _make_stat_pill(f"聊天 {len(self._all_chat_rows):,} 則", "#89b4fa")
        self.pills_h.addWidget(self.pill_chat)
        self.pill_uniq = None
        if uniq_viewers > 0:
            self.pill_uniq = _make_stat_pill(f"互動觀眾 {uniq_viewers:,} 人", "#c4b5fd")
            self.pills_h.addWidget(self.pill_uniq)
        self.pill_twd = _make_stat_pill(f"斗內 NT$ {total_twd:,}", "#ebd29c")
        self.pill_cnt = _make_stat_pill(f"贊助 {don_cnt} 筆", "#9bd6b8")
        self.pills_h.addWidget(self.pill_twd)
        self.pills_h.addWidget(self.pill_cnt)
        self.pills_h.addStretch()
        info_v.addLayout(self.pills_h)
        head_h.addLayout(info_v, 1)

        btn_recap = QPushButton(" 生成戰報卡")
        btn_recap.setIcon(get_duotone_icon("sparkle", 16, "purple"))
        btn_recap.setIconSize(QSize(16, 16))
        btn_recap.setFixedHeight(34)
        btn_recap.setStyleSheet(PRIMARY_BTN_STYLE)
        btn_recap.setCursor(Qt.PointingHandCursor)
        btn_recap.clicked.connect(self._open_summary_poster)
        head_h.addWidget(btn_recap, 0, Qt.AlignVCenter)

        btn_export = QPushButton(" 匯出 CSV")
        btn_export.setIcon(get_duotone_icon("download", 16, "green"))
        btn_export.setIconSize(QSize(16, 16))
        btn_export.setFixedHeight(34)
        btn_export.setCursor(Qt.PointingHandCursor)
        btn_export.clicked.connect(self._export_current_csv)
        head_h.addWidget(btn_export, 0, Qt.AlignVCenter)
        root.addWidget(header_card)

        # 2. 搜尋與平台篩選列
        filter_h = QHBoxLayout()
        filter_h.setSpacing(10)
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("搜尋觀眾暱稱、備註或留言內容...")
        self.search_input.setFixedHeight(34)
        self.search_input.textChanged.connect(self._on_filter_changed)

        self.platform_combo = QComboBox()
        self.platform_combo.addItems(["全部平台", "YouTube", "Twitch", "第三方贊助"])
        self.platform_combo.setFixedSize(120, 34)
        self.platform_combo.currentIndexChanged.connect(self._on_filter_changed)

        filter_h.addWidget(self.search_input, 1)
        filter_h.addWidget(self.platform_combo)
        root.addLayout(filter_h)

        # 3. 雙分頁：💬 全部聊天紀錄（無格線時間軸）/ 💰 僅看斗內紀錄（無格線時間軸卡片 + 右側 ✏️）
        self.tabs = QTabWidget()

        # Tab 1: 全部聊天時間軸
        chat_scroll = QScrollArea()
        chat_scroll.setWidgetResizable(True)
        chat_container = QWidget()
        chat_container.setStyleSheet("background-color: #14161a; border-radius: 0px;")
        chat_v = QVBoxLayout(chat_container)
        chat_v.setContentsMargins(16, 14, 16, 14)
        chat_v.setSpacing(10)
        chat_v.setAlignment(Qt.AlignTop)

        self.chat_timeline_lbl = QLabel()
        self.chat_timeline_lbl.setWordWrap(True)
        self.chat_timeline_lbl.setTextFormat(Qt.RichText)
        self.chat_timeline_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.chat_timeline_lbl.setStyleSheet("font-size: 13px; line-height: 1.55; background: transparent; border: none;")
        chat_v.addWidget(self.chat_timeline_lbl)

        self.btn_load_more_chat = QPushButton("顯示更多歷史留言...")
        self.btn_load_more_chat.setFixedHeight(34)
        self.btn_load_more_chat.setCursor(Qt.PointingHandCursor)
        self.btn_load_more_chat.clicked.connect(self._load_more_chat)
        self.btn_load_more_chat.hide()
        chat_v.addWidget(self.btn_load_more_chat)

        chat_scroll.setWidget(chat_container)

        # Tab 2: 僅看斗內時間軸（每則右側附低調 ✏️ 修正鈕）
        don_scroll = QScrollArea()
        don_scroll.setWidgetResizable(True)
        self.don_container = QWidget()
        self.don_container.setStyleSheet("background-color: #14161a; border-radius: 0px;")
        self.don_layout = QVBoxLayout(self.don_container)
        self.don_layout.setContentsMargins(14, 12, 14, 12)
        self.don_layout.setSpacing(8)
        self.don_layout.setAlignment(Qt.AlignTop)
        don_scroll.setWidget(self.don_container)

        self.tabs.addTab(chat_scroll, get_duotone_icon("chat", 14, "blue"), f" 全部聊天紀錄 ({len(self._all_chat_rows)})")
        self.tabs.addTab(don_scroll, get_duotone_icon("revenue", 14, "amber"), f" 僅看斗內紀錄 ({len(self._all_donation_rows)})")
        root.addWidget(self.tabs, 1)

    def _on_filter_changed(self) -> None:
        self._chat_visible_limit = self.CHAT_PAGE_SIZE
        self._apply_filters()

    def _load_more_chat(self) -> None:
        self._chat_visible_limit += self.CHAT_PAGE_SIZE
        self._render_chat_timeline()

    def _row_matches(self, row: dict, kw: str, plat: str) -> bool:
        if plat == "YouTube" and row["source"] != "YouTube":
            return False
        if plat == "Twitch" and row["source"] != "Twitch":
            return False
        if plat == "第三方贊助" and row["source"] in ("YouTube", "Twitch"):
            return False
        if kw:
            hay = f"{row['name']} {row.get('remark', '')} {row['message']} {row['amount_str']}".lower()
            if kw not in hay:
                return False
        return True

    def _render_chat_timeline(self) -> None:
        rows = self._filtered_chat_rows
        if not rows:
            self.chat_timeline_lbl.setText("<div style='color:#64748b; padding:18px;'>目前沒有符合條件的聊天室留言</div>")
            self.btn_load_more_chat.hide()
            return

        shown = rows[: self._chat_visible_limit]
        html_lines = []
        for row in shown:
            ts = row["timestamp"]
            t_short = ts[11:19] if len(ts) >= 19 else (ts[11:16] if len(ts) >= 16 else ts)
            src_txt, src_col = _source_badge_info(row["source"], row["event_type"])
            safe_name = html.escape(row["name"])
            remark = (row.get("remark") or "").strip()
            rem_html = f" <span style='color:#8a98b5; font-size:12px;'>{html.escape(remark)}</span>" if remark else ""
            safe_msg = _format_log_html_with_emotes(row.get("raw_message") or row.get("message") or "")

            if row["is_donation"]:
                amt_badge = html.escape(row["amount_str"] or f"NT$ {row['est_twd']:,}")
                twd_hint = (
                    f" (≈NT$ {row['est_twd']:,})"
                    if row["est_twd"] > 0 and "TWD" not in amt_badge.upper() and "NT$" not in amt_badge.upper()
                    else ""
                )
                html_lines.append(
                    f"<div style='background-color:#231e15; padding:6px 10px; margin:5px 0; "
                    f"border-left:3px solid #c9a25e; border-radius: 0px;'>"
                    f"<span style='color:#9ba8c4;'>[{html.escape(t_short)}]</span> "
                    f"<span style='color:{src_col.name()}; font-size:12px;'>[{html.escape(src_txt)}]</span> "
                    f"<span style='color:#dce4f2; font-weight:bold;'>{safe_name}</span>{rem_html} "
                    f"<span style='color:#e8cf94; font-weight:bold;'>{amt_badge}{twd_hint}</span> "
                    f"<span style='color:#d6deeb;'>{safe_msg}</span></div>"
                )
            else:
                html_lines.append(
                    f"<div style='padding:2px 2px; margin:2px 0;'>"
                    f"<span style='color:#7d8ba8;'>[{html.escape(t_short)}]</span> "
                    f"<span style='color:{src_col.name()}; font-size:12px;'>[{html.escape(src_txt)}]</span> "
                    f"<span style='color:#a8bfe8; font-weight:bold;'>{safe_name}</span>{rem_html} "
                    f"<span style='color:#ccd6e6;'>{safe_msg}</span></div>"
                )

        raw_chat_html = "".join(html_lines)
        self.chat_timeline_lbl.setProperty("_ytsc_dark_html", raw_chat_html)
        try:
            from theme import remap_html_for_theme
            self.chat_timeline_lbl.setText(remap_html_for_theme(raw_chat_html))
        except Exception:
            self.chat_timeline_lbl.setText(raw_chat_html)
        remaining = len(rows) - len(shown)
        if remaining > 0:
            self.btn_load_more_chat.setText(f"顯示更多留言（還有 {remaining:,} 則）")
            self.btn_load_more_chat.show()
        else:
            self.btn_load_more_chat.hide()

    def _render_donation_timeline(self) -> None:
        while self.don_layout.count():
            it = self.don_layout.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

        rows = self._filtered_donation_rows
        if not rows:
            empty = QLabel("目前沒有符合條件的斗內紀錄")
            empty.setStyleSheet("color: #64748b; padding: 18px; background: transparent; border: none;")
            self.don_layout.addWidget(empty)
            return

        for row in rows:
            strip = QFrame()
            strip.setStyleSheet(
                "QFrame { background-color: #1c1e24; border: none; border-left: 3px solid #c9a25e; border-radius: 0px; }"
                "QLabel { border: none; background: transparent; }"
            )
            sh = QHBoxLayout(strip)
            sh.setContentsMargins(12, 8, 10, 8)
            sh.setSpacing(10)

            ts = row["timestamp"]
            t_short = ts[11:19] if len(ts) >= 19 else (ts[11:16] if len(ts) >= 16 else ts)
            src_txt, src_col = _source_badge_info(row["source"], row["event_type"])
            amt_badge = html.escape(row["amount_str"] or f"NT$ {row['est_twd']:,}")
            twd_hint = (
                f" <span style='color:#94a3b8; font-weight:normal;'>(≈NT$ {row['est_twd']:,})</span>"
                if row["est_twd"] > 0 and "TWD" not in amt_badge.upper() and "NT$" not in amt_badge.upper()
                else ""
            )
            safe_msg = _format_log_html_with_emotes(row.get("raw_message") or row.get("message") or "")

            txt_html = (
                f"<span style='color:#9ba8c4;'>[{html.escape(t_short)}]</span> "
                f"<span style='color:{src_col.name()}; font-size:12px;'>[{html.escape(src_txt)}]</span> "
                f"<span style='color:#dce4f2; font-weight:bold;'>{html.escape(row['name'])}</span>  "
                f"<span style='color:#e8cf94; font-weight:bold;'>{amt_badge}</span>{twd_hint}"
            )
            if safe_msg:
                txt_html += f"<div style='color:#ccd6e6; margin-top:3px;'>{safe_msg}</div>"

            try:
                from theme import remap_html_for_theme
                disp_html = remap_html_for_theme(txt_html)
            except Exception:
                disp_html = txt_html
            lbl = QLabel(disp_html)
            lbl.setProperty("_ytsc_dark_html", txt_html)
            lbl.setWordWrap(True)
            lbl.setTextFormat(Qt.RichText)
            lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lbl.setStyleSheet("font-size: 13px; line-height: 1.4;")
            sh.addWidget(lbl, 1)

            rec_ref = row.get("record_ref")
            if rec_ref is not None:
                btn_edit = QPushButton()
                btn_edit.setIcon(get_duotone_icon("edit", 14, "slate"))
                btn_edit.setIconSize(QSize(14, 14))
                btn_edit.setFixedSize(30, 28)
                btn_edit.setCursor(Qt.PointingHandCursor)
                btn_edit.setToolTip("修正這筆斗內的幣別或台幣金額")
                btn_edit.setStyleSheet(
                    "QPushButton { background-color: #252830; color: #94a3b8; border: 1px solid #343942; border-radius: 0px; padding: 0; font-size: 12px; }"
                    "QPushButton:hover { background-color: #32384f; color: #e2e8f0; border-color: #5b74a3; }"
                )
                btn_edit.clicked.connect(lambda _chk=False, r=rec_ref: self._edit_record(r))
                sh.addWidget(btn_edit, 0, Qt.AlignVCenter)

            self.don_layout.addWidget(strip)

    def _apply_filters(self) -> None:
        kw = self.search_input.text().strip().lower()
        plat = self.platform_combo.currentText()

        chat_filtered = [r for r in self._all_chat_rows if self._row_matches(r, kw, plat)]
        don_filtered = [r for r in self._all_donation_rows if self._row_matches(r, kw, plat)]
        self._filtered_chat_rows = chat_filtered
        self._filtered_donation_rows = don_filtered

        self._render_chat_timeline()
        self._render_donation_timeline()

        self.tabs.setTabText(0, f" 全部聊天紀錄 ({len(chat_filtered)})")
        self.tabs.setTabText(1, f" 僅看斗內紀錄 ({len(don_filtered)})")

    def _edit_record(self, rec: dict) -> None:
        dlg = EditDonationDialog(rec, parent=self)
        if dlg.exec_() != QDialog.Accepted:
            return

        new_amt_str, new_twd = dlg.get_result()
        old_twd = int(rec.get("est_twd") or 0)
        if not rec.get("orig_amount_str"):
            rec["orig_amount_str"] = rec.get("raw_amount_str", "")
        rec["raw_amount_str"] = new_amt_str
        rec["est_twd"] = new_twd

        # 同步更新 cards 裡對應卡片（若有）
        msg_id = rec.get("msg_id")
        cards_changed = False
        for card in getattr(self.main_app, "cards", []):
            if (msg_id and card.get("msg_id") == msg_id) or (
                card.get("timestamp") == rec.get("timestamp") and card.get("name") == rec.get("name")
            ):
                card["raw_amount_str"] = new_amt_str
                card["est_twd"] = new_twd
                cards_changed = True

        self.main_app.save_revenue()
        if cards_changed:
            self.main_app.save_cards()

        # 同步更新 SQLite audience.db（若有紀錄）
        db = getattr(self.main_app, "audience_db", None)
        if db is not None:
            db.update_donation_amount(
                session_id=self.session_id,
                timestamp=rec.get("timestamp", ""),
                viewer_name=rec.get("name", ""),
                old_est_twd=old_twd,
                new_amount_str=new_amt_str,
                new_est_twd=new_twd,
            )

        # 重新整理本視窗、收益報表與進度條
        self._load_combined_data()
        self._apply_filters()
        total_twd = sum(r["est_twd"] for r in self._all_donation_rows if r["event_type"] != "raid")
        self.pill_twd.setText(f"斗內 NT$ {total_twd:,}")
        if hasattr(self.main_app, "_safe_refresh_revenue_ui"):
            self.main_app._safe_refresh_revenue_ui()
        if getattr(self.main_app, "pb_window", None) and self.main_app.pb_window.isVisible():
            self.main_app.pb_window.refresh_display()
        if hasattr(self.main_app, "show_toast"):
            self.main_app.show_toast(f"✅ 已修正金額為 {new_amt_str}（NT$ {new_twd:,}）")

    def _open_summary_poster(self) -> None:
        from summary_card import StreamSummaryDialog

        db = getattr(self.main_app, "audience_db", None)
        stats = db.get_session_summary_stats(self.session_id) if (db and self.session_id) else {}
        if not stats:
            stats = {
                "session_id": self.session_id,
                "title": self.session_title,
                "thumb_url": self.session_thumb,
                "start_time": "",
                "duration_mins": 0,
                "total_msgs": len(self._all_chat_rows),
                "unique_viewers": len({r.get("name") for r in self._all_chat_rows}),
                "new_viewers": 0,
                "member_viewers": 0,
                "minute_series": [],
                "peak_minute": "",
                "peak_count": 0,
                "top_chatters": [],
            }
        else:
            if not stats.get("thumb_url") and self.session_thumb:
                stats["thumb_url"] = self.session_thumb
            if self.session_title and not self.session_title.startswith("YouTube 直播 ("):
                stats["title"] = self.session_title
        total_twd = sum(r["est_twd"] for r in self._all_donation_rows if r["event_type"] != "raid")
        dlg = StreamSummaryDialog(stats, total_twd=total_twd, don_count=len(self._all_donation_rows), parent=self)
        dlg.exec_()

    def _export_current_csv(self) -> None:
        is_don_tab = self.tabs.currentIndex() == 1
        rows = self._all_donation_rows if is_don_tab else self._all_chat_rows
        tag = "Donations" if is_don_tab else "AllChat"
        safe_sid = re.sub(r'[\\/*?:"<>|]', "_", self.session_id or "session")
        path, _ = QFileDialog.getSaveFileName(
            self,
            "匯出本場紀錄 CSV",
            f"{safe_sid}_{tag}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
            "CSV Files (*.csv)",
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["Time", "Platform", "Type", "Viewer", "Amount", "Est. TWD", "Message"])
                for r in rows:
                    writer.writerow([r["timestamp"], r["source"], r["event_type"], r["name"], r["amount_str"], r["est_twd"], r["message"]])
            QMessageBox.information(self, "匯出成功", f"已匯出 {len(rows)} 筆紀錄至：\n{path}")
        except Exception as e:
            QMessageBox.warning(self, "匯出失敗", f"寫入失敗：{e}")


# ===============================================
# 場次卡片內的「互動聊天/斗內預覽框」 (點擊展開完整雙分頁紀錄)
# ===============================================
class RollingMessageWidget(QFrame):
    def __init__(
        self,
        records,
        main_app,
        session_id: str = "",
        session_title: str = "",
        session_thumb: str = "",
        parent=None,
    ):
        super().__init__(parent)
        self.main_app = main_app
        self.session_id = session_id
        self.session_title = session_title
        self.session_thumb = session_thumb
        self.records = sorted([c for c in records if c.get("event_type") != "system"], key=lambda x: x.get("timestamp", ""), reverse=True)
        self.preview_items = []
        self.idx = 0

        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(88)
        self.setObjectName("RollingBox")
        self.setStyleSheet(
            f"""
            QFrame#RollingBox {{
                background-color: {BG_CRUST};
                border: 1px solid {BORDER_SUBTLE};
                border-radius: 0px;
            }}
            QFrame#RollingBox:hover {{
                border: 1px solid {ACCENT_BLUE};
                background-color: #171a28;
            }}
            QLabel {{ border: none; background: transparent; }}
            """
        )

        # 讀取本場 SQLite 聊天統計與最新訊息
        db = getattr(main_app, "audience_db", None)
        chat_cnt, uniq_cnt = db.get_session_chat_stats(session_id) if (db and session_id) else (0, 0)
        if db and session_id and chat_cnt > 0:
            db_msgs = db.get_session_messages(session_id)[:25]
            for m in db_msgs:
                name = m.get("latest_name") or "Viewer"
                txt = _clean_chat_text(m.get("message") or "")
                is_don = bool(m.get("is_donation") or int(m.get("est_twd") or 0) > 0)
                prefix = f"[{m.get('amount_str') or '斗內'}] " if is_don else ""
                if txt or is_don:
                    self.preview_items.append((is_don, f"{prefix}{name}：{txt}".strip()))

        if not self.preview_items:
            for c in self.records:
                name = c.get("name", "Viewer")
                msg = _clean_chat_text(c.get("raw_msg", ""))
                if not msg and c.get("event_type") == "gift":
                    msg = f"贈送了 {c.get('gift_count', 1)} 份會員！"
                self.preview_items.append((True, f"{name}：{msg}"))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(5)

        head_h = QHBoxLayout()
        head_h.setSpacing(6)
        hdr_ico = QLabel()
        hdr_ico.setPixmap(get_duotone_pixmap("chat" if chat_cnt > 0 else "revenue", 14, "blue" if chat_cnt > 0 else "amber"))
        head_h.addWidget(hdr_ico)
        if chat_cnt > 0:
            hdr_txt = f"聊天 {chat_cnt} 則 · {uniq_cnt} 位互動觀眾"
        else:
            hdr_txt = f"贊助留言 ({len(self.records)})"
        lbl_title = QLabel(hdr_txt)
        lbl_title.setStyleSheet(f"color: {ACCENT_BLUE}; font-weight: bold; font-size: 12px;")
        lbl_open = QLabel("查看完整時間軸 ↗")
        lbl_open.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px;")
        head_h.addWidget(lbl_title)
        head_h.addStretch()
        head_h.addWidget(lbl_open)

        self.lbl_msg = QLabel()
        self.lbl_msg.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.lbl_msg.setWordWrap(True)
        self.lbl_msg.setFixedHeight(46)

        layout.addLayout(head_h)
        layout.addWidget(self.lbl_msg)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.next_msg)
        if len(self.preview_items) > 1:
            self.timer.start(2600)
        self.update_msg()

    def next_msg(self) -> None:
        if not self.preview_items:
            return
        self.idx = (self.idx + 1) % len(self.preview_items)
        self.update_msg()

    def update_msg(self) -> None:
        if not self.preview_items:
            self.lbl_msg.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
            self.lbl_msg.setText("目前尚無聊天或斗內紀錄")
            return
        is_don, text = self.preview_items[self.idx]
        col = ACCENT_YELLOW if is_don else TEXT_PRIMARY
        self.lbl_msg.setStyleSheet(f"color: {col}; font-size: 12px;")
        self.lbl_msg.setText(text)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            dlg = LogHistoryDialog(
                self.records,
                self.main_app,
                self,
                session_id=self.session_id,
                session_title=self.session_title,
                session_thumb=self.session_thumb,
            )
            dlg.exec_()


class RevenueChartWidget(QWidget):
    def __init__(self, main_app):
        super().__init__()
        self.main_app = main_app
        self.setMinimumHeight(180)
        self.chart_data = {"YT SC": 0, "YT Gifts": 0, "Twitch": 0, "ECPay": 0, "HiveBee": 0, "BMAC": 0}
        self.currency_symbol = "NT$"
        self._anim_progress = 1.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(520)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.valueChanged.connect(self._on_anim_val)

    def _on_anim_val(self, val) -> None:
        self._anim_progress = max(0.0, min(1.0, float(val)))
        self.update()

    def set_data(self, data: dict, symbol: str = "NT$") -> None:
        self.chart_data = data
        self.currency_symbol = symbol
        self._anim.stop()
        if is_animations_enabled() and sum(data.values()) > 0:
            self._anim_progress = 0.0
            self._anim.start()
        else:
            self._anim_progress = 1.0
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        w, h = self.width(), self.height()
        total = sum(self.chart_data.values())
        prog = self._anim_progress
        radius = min(h // 2 - 14, 78)
        center = QPoint(radius + 24, h // 2)

        # 柔和粉霧莫蘭迪平台配色
        colors = {
            "YT SC": QColor("#d98c9a"),
            "YT Gifts": QColor("#e3a8b5"),
            "Twitch": QColor("#b39ce0"),
            "ECPay": QColor("#82c4a3"),
            "HiveBee": QColor("#dfc589"),
            "BMAC": QColor("#e0aa87"),
        }

        ring_thick = max(12.0, radius * 0.25)
        ring_rect = QRectF(
            center.x() - radius + ring_thick / 2,
            center.y() - radius + ring_thick / 2,
            (radius - ring_thick / 2) * 2,
            (radius - ring_thick / 2) * 2,
        )

        try:
            from theme import is_light_theme
            light = is_light_theme()
        except Exception:
            light = False

        # 底部空心環底軌
        painter.setPen(QPen(QColor("#e8e4da" if light else "#25293b"), ring_thick, Qt.SolidLine, Qt.FlatCap))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(ring_rect)

        # 順時針掃描展開圓環圖
        if total > 0 and prog > 0.005:
            remaining_sweep = int(360 * 16 * prog)
            start_angle = 90 * 16
            for key, val in self.chart_data.items():
                if val <= 0 or remaining_sweep <= 0:
                    continue
                full_span = max(24, int((val / total) * 360 * 16))
                draw_span = min(full_span, remaining_sweep)
                painter.setPen(QPen(colors.get(key, QColor("#9cb8f0")), ring_thick, Qt.SolidLine, Qt.FlatCap))
                painter.drawArc(ring_rect, start_angle, -draw_span)
                start_angle -= draw_span
                remaining_sweep -= draw_span

        # 圓心總計與小標（同步跳動）
        inner_r = radius - ring_thick - 2
        painter.setPen(QColor("#5b5852" if light else TEXT_SUB))
        painter.setFont(QFont("Microsoft JhengHei UI", 9))
        painter.drawText(
            QRectF(center.x() - inner_r, center.y() - 22, inner_r * 2, 18),
            Qt.AlignCenter,
            "平台占比",
        )
        painter.setPen(QColor("#1b1d22" if light else TEXT_PRIMARY))
        painter.setFont(QFont("Segoe UI", 11, QFont.Bold))
        disp_tot = int(round(total * prog)) if total > 0 else 0
        tot_txt = f"{self.currency_symbol}{disp_tot:,}" if disp_tot < 100000 else f"{self.currency_symbol}{disp_tot // 1000}k"
        painter.drawText(
            QRectF(center.x() - inner_r, center.y() - 2, inner_r * 2, 22),
            Qt.AlignCenter,
            tot_txt,
        )

        # 右側優雅長條明細（錯落波浪生長）
        bar_start_x = center.x() + radius + 34
        bar_w = max(80, w - bar_start_x - 16)
        num_items = max(1, len(self.chart_data))
        row_h = min(30, max(23, (h - 16) // num_items))
        item_y = (h - num_items * row_h) // 2

        for idx, (key, val) in enumerate(self.chart_data.items()):
            ratio = (val / total) if total > 0 else 0.0
            pct = int(round(ratio * 100)) if total > 0 else 0
            col = colors.get(key, QColor("#9cb8f0"))
            # 每列微錯落生長進度
            local_p = 1.0 if prog >= 0.999 else max(0.0, min(1.0, (prog - idx * 0.06) / 0.70))

            # 小色點
            painter.setPen(Qt.NoPen)
            painter.setBrush(col if val > 0 else QColor("#cfc9bd" if light else "#3a4058"))
            painter.drawEllipse(QPointF(bar_start_x + 4, item_y + 8), 3.5, 3.5)

            # 平台名稱 + 百分比
            lbl_pri = "#1b1d22" if light else TEXT_PRIMARY
            lbl_mut = "#7a7770" if light else TEXT_MUTED
            painter.setPen(QColor(lbl_pri) if val > 0 else QColor(lbl_mut))
            painter.setFont(QFont("Segoe UI", 9, QFont.Bold if val > 0 else QFont.Normal))
            painter.drawText(QRectF(bar_start_x + 14, item_y, bar_w * 0.55, 16), Qt.AlignLeft | Qt.AlignVCenter, f"{key}  {pct}%")

            # 右對齊金額
            painter.setPen(QColor("#855814" if light else "#e8cf94") if val > 0 else QColor(lbl_mut))
            disp_val = int(round(val * local_p)) if val > 0 else 0
            painter.drawText(
                QRectF(bar_start_x, item_y, bar_w, 16),
                Qt.AlignRight | Qt.AlignVCenter,
                f"{self.currency_symbol} {disp_val:,}",
            )

            # 超薄圓角進度條
            bg_bar = QRectF(bar_start_x, item_y + 18, bar_w, 5)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#e8e4da" if light else "#232738"))
            painter.drawRoundedRect(bg_bar, 2.5, 2.5)
            if val > 0 and local_p > 0.01:
                fill_w = max(5.0, bar_w * ratio * local_p)
                fill_bar = QRectF(bar_start_x, item_y + 18, fill_w, 5)
                painter.setBrush(col)
                painter.drawRoundedRect(fill_bar, 2.5, 2.5)

            item_y += row_h


class SessionStatWidget(QFrame):
    def __init__(
        self,
        session_id,
        session_title,
        session_thumb,
        records,
        curr_sym,
        curr_rate,
        main_app,
        parent=None,
    ):
        super().__init__(parent)
        self.main_app = main_app
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        install_hover_glow(
            self,
            "SessionCard",
            base_bg=BG_MANTLE,
            hover_bg="#202436",
            base_border=BORDER_SUBTLE,
            hover_border="#425075",
            radius=14,
            extra_css=f"QLabel {{ color: {TEXT_PRIMARY}; background: transparent; border: none; }}",
        )

        main_layout = QHBoxLayout(self)
        main_layout.setContentsMargins(18, 16, 18, 16)
        main_layout.setSpacing(22)

        left_v = QVBoxLayout()
        left_v.setSpacing(10)
        left_v.setAlignment(Qt.AlignTop)

        self.thumb_lbl = AsyncThumbnailLabel(248, 139, 10)
        if session_thumb:
            self.thumb_lbl.load_image(session_thumb)

        self.title_lbl = QLabel()
        self.title_lbl.setStyleSheet(f"font-weight: bold; font-size: 14px; color: {TEXT_PRIMARY};")
        self.title_lbl.setFixedWidth(248)
        metrics = QFontMetrics(self.title_lbl.font())
        self.title_lbl.setText(metrics.elidedText(session_title, Qt.ElideRight, 244))
        self.title_lbl.setToolTip(session_title)

        real_records = [c for c in records if c.get("event_type") != "system"]
        self.rolling_msg = RollingMessageWidget(
            real_records,
            main_app,
            session_id=session_id,
            session_title=session_title,
            session_thumb=session_thumb,
        )
        self.rolling_msg.setFixedWidth(248)

        left_v.addWidget(self.thumb_lbl)
        left_v.addWidget(self.title_lbl)
        left_v.addWidget(self.rolling_msg)

        btn_poster = QPushButton(" 生成本場下播戰報卡")
        btn_poster.setIcon(get_duotone_icon("sparkle", 14, "purple"))
        btn_poster.setIconSize(QSize(14, 14))
        btn_poster.setFixedSize(248, 30)
        btn_poster.setStyleSheet("font-size: 12px;")
        btn_poster.setCursor(Qt.PointingHandCursor)

        def _open_card():
            from summary_card import StreamSummaryDialog

            db = getattr(main_app, "audience_db", None)
            stats = db.get_session_summary_stats(session_id) if (db and session_id) else {}
            if not stats:
                stats = {
                    "session_id": session_id,
                    "title": session_title,
                    "thumb_url": session_thumb,
                    "start_time": (real_records[0].get("timestamp", "") if real_records else ""),
                    "duration_mins": 0,
                    "total_msgs": len(real_records),
                    "unique_viewers": len({r.get("name") for r in real_records}),
                    "new_viewers": 0,
                    "member_viewers": 0,
                    "minute_series": [],
                    "peak_minute": "",
                    "peak_count": 0,
                    "top_chatters": [],
                }
            else:
                if not stats.get("thumb_url") and session_thumb:
                    stats["thumb_url"] = session_thumb
                if session_title and not session_title.startswith("YouTube 直播 ("):
                    stats["title"] = session_title
            _t, g_tot, r_cnt, _mx, _av = _aggregate_revenue(records)
            dlg = StreamSummaryDialog(stats, total_twd=g_tot, don_count=r_cnt, parent=self)
            dlg.exec_()

        btn_poster.clicked.connect(_open_card)
        left_v.addWidget(btn_poster)

        right_v = QVBoxLayout()
        right_v.setSpacing(12)
        right_v.setAlignment(Qt.AlignTop)

        totals, grand_total, real_count, max_single, avg_val = _aggregate_revenue(records)

        cards_h = QHBoxLayout()
        cards_h.setSpacing(10)
        cards_h.addWidget(_make_metric_card("本場預估收益", f"{curr_sym} {int(grand_total / curr_rate):,}", 68, ACCENT_YELLOW))
        cards_h.addWidget(_make_metric_card("贊助 / 訂閱", f"{real_count} 筆", 68, ACCENT_GREEN))
        cards_h.addWidget(_make_metric_card("最高單筆", f"{curr_sym} {int(max_single / curr_rate):,}", 68, ACCENT_PURPLE))
        cards_h.addWidget(_make_metric_card("平均單筆", f"{curr_sym} {int(avg_val / curr_rate):,}", 68, ACCENT_BLUE))

        chart_box = QFrame()
        chart_box.setStyleSheet(
            f"QFrame {{ background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; }}"
        )
        cb_v = QVBoxLayout(chart_box)
        cb_v.setContentsMargins(8, 6, 8, 6)
        self.chart_widget = RevenueChartWidget(self.main_app)
        self.chart_widget.setFixedHeight(178)
        self.chart_widget.set_data(
            {
                "YT SC": int(totals["yt_sc"] / curr_rate),
                "YT Gifts": int(totals["yt_gift"] / curr_rate),
                "Twitch": int(totals["twitch"] / curr_rate),
                "ECPay": int(totals["ecpay"] / curr_rate),
                "HiveBee": int(totals["hivebee"] / curr_rate),
                "BMAC": int(totals["bmac"] / curr_rate),
            },
            symbol=curr_sym,
        )
        cb_v.addWidget(self.chart_widget)

        right_v.addLayout(cards_h)
        right_v.addWidget(chart_box)

        main_layout.addLayout(left_v, 0)
        main_layout.addLayout(right_v, 1)


class MiniSessionWidget(QFrame):
    """月/年模式單場摘要卡（點擊可直接彈出該場無格線聊天與斗內時間軸）"""

    def __init__(self, s_data, curr_sym, curr_rate, main_app, parent=None):
        super().__init__(parent)
        self.s_data = s_data
        self.main_app = main_app
        self.setFixedHeight(84)
        self.setCursor(Qt.PointingHandCursor)
        install_hover_glow(
            self,
            "MiniSessionCard",
            base_bg=BG_MANTLE,
            hover_bg=BG_ELEVATED,
            base_border=BORDER_SUBTLE,
            hover_border="#546994",
            radius=12,
            extra_css=f"QLabel {{ border: none; background: transparent; color: {TEXT_PRIMARY}; }}",
        )
        h_layout = QHBoxLayout(self)
        h_layout.setContentsMargins(12, 9, 18, 9)
        h_layout.setSpacing(14)

        self.thumb_lbl = AsyncThumbnailLabel(114, 64, 7)
        if s_data.get("thumb"):
            self.thumb_lbl.load_image(s_data["thumb"])

        info_v = QVBoxLayout()
        info_v.setSpacing(4)
        info_v.setAlignment(Qt.AlignVCenter)

        title_lbl = QLabel(s_data["title"])
        title_lbl.setStyleSheet(f"font-size: 14px; font-weight: bold; color: {TEXT_PRIMARY};")
        metrics = QFontMetrics(title_lbl.font())
        title_lbl.setText(metrics.elidedText(s_data["title"], Qt.ElideRight, 460))
        title_lbl.setToolTip(s_data["title"])

        db = getattr(main_app, "audience_db", None)
        chat_cnt, uniq_cnt = db.get_session_chat_stats(s_data["id"]) if db else (0, 0)
        sub_meta = s_data["timestamp"][:16]
        if chat_cnt > 0:
            sub_meta += f"   ·   聊天 {chat_cnt:,} 則 / 觀眾 {uniq_cnt} 人"
        sub_meta += "   ·   點擊查看時間軸 ↗"
        time_lbl = QLabel(sub_meta)
        time_lbl.setStyleSheet(f"font-size: 12px; color: {TEXT_SUB};")

        info_v.addWidget(title_lbl)
        info_v.addWidget(time_lbl)

        rev_val = int(s_data["total"] / curr_rate)
        rev_lbl = QLabel(f"{curr_sym} {rev_val:,}")
        rev_lbl.setStyleSheet(f"font-size: 18px; font-weight: bold; color: {ACCENT_YELLOW};")
        rev_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

        h_layout.addWidget(self.thumb_lbl)
        h_layout.addLayout(info_v, 1)
        h_layout.addWidget(rev_lbl)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            dlg = LogHistoryDialog(
                self.s_data.get("records", []),
                self.main_app,
                self,
                session_id=self.s_data["id"],
                session_title=self.s_data["title"],
                session_thumb=self.s_data.get("thumb", ""),
            )
            dlg.exec_()


class _DayCellButton(QPushButton):
    """自繪極簡圓角日期格：數字居中偏上、直播圓點獨立置於下方絕不重疊"""

    def __init__(self, day_num: int, in_month: bool, is_selected: bool, is_today: bool, has_dot: bool, parent=None):
        super().__init__(parent)
        self.day_num = day_num
        self.in_month = in_month
        self.is_selected = is_selected
        self.is_today = is_today
        self.has_dot = has_dot
        self._hovered = False
        self.setFixedSize(40, 40)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setFlat(True)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(2.5, 2.5, self.width() - 5, self.height() - 5)

        try:
            from theme import is_light_theme
            light = is_light_theme()
        except Exception:
            light = False

        if self.is_selected:
            painter.setBrush(QColor("#dde5f2" if light else "#2f4066"))
            painter.setPen(QPen(QColor("#5a7494" if light else "#c8b9a6"), 1.3))
            painter.drawRoundedRect(rect, 10, 10)
        elif self.has_dot and self.in_month:
            # 有開台的日子：柔和翡翠綠底塊＋細框，一眼區分開播日
            bg_c = QColor("#d5eadc" if light else "#213830") if self._hovered else QColor("#e3f2e8" if light else "#182b24")
            bd_c = QColor("#4d8566" if light else "#4d8a72") if self._hovered else QColor("#89b29a" if light else "#346150")
            painter.setBrush(bg_c)
            painter.setPen(QPen(bd_c, 1.1))
            painter.drawRoundedRect(rect, 10, 10)
        elif self.has_dot and not self.in_month:
            painter.setBrush(QColor("#eef5f0" if light else "#16211e"))
            painter.setPen(QPen(QColor("#b8d4c2" if light else "#273d35"), 1.0))
            painter.drawRoundedRect(rect, 10, 10)
        elif self._hovered:
            painter.setBrush(QColor("#efece4" if light else "#24293d"))
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(rect, 10, 10)
        elif self.is_today:
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor("#5a7494" if light else "#5b74a3"), 1.0))
            painter.drawRoundedRect(rect, 10, 10)

        # 日期數字置中
        is_bold = self.is_selected or self.is_today or (self.has_dot and self.in_month)
        font = QFont("Microsoft JhengHei", 10, QFont.Bold if is_bold else QFont.Normal)
        painter.setFont(font)
        if self.is_selected:
            painter.setPen(QColor("#1b1d22" if light else "#edf3ff"))
        elif self.has_dot and self.in_month:
            painter.setPen(QColor("#1d5737" if light else "#b8e6cd"))
        elif self.has_dot and not self.in_month:
            painter.setPen(QColor("#6a8c79" if light else "#4f7566"))
        elif self.in_month:
            painter.setPen(QColor("#2c2f36" if light else "#8794b0"))
        else:
            painter.setPen(QColor("#a8a399" if light else "#464f66"))

        text_rect = QRectF(0, 2, self.width(), self.height() - (8 if self.has_dot else 4))
        painter.drawText(text_rect, Qt.AlignCenter, str(self.day_num))

        # 有開台日的底部極簡短光條（12x2.5px 圓角細條）
        if self.has_dot:
            painter.setPen(Qt.NoPen)
            bar_col = (
                QColor("#266e47" if light else "#8fd4ae")
                if self.is_selected
                else (QColor("#2e7a50" if light else "#6ebd94") if self.in_month else QColor("#89b29a" if light else "#3a6150"))
            )
            painter.setBrush(bar_col)
            bar_w = 12.0
            painter.drawRoundedRect(
                QRectF((self.width() - bar_w) / 2.0, self.height() - 8.0, bar_w, 2.5),
                1.25,
                1.25,
            )


class ModernDatePickerDialog(QDialog):
    """全新極簡深色月曆選擇器（支援直播標記圓點、年份快切、今天／最近直播跳轉）"""

    def __init__(self, current_date: datetime, active_dates: set = None, parent=None, popup_mode: bool = True, title: str = "選擇日期"):
        super().__init__(parent)
        self.active_dates = set(active_dates or ())
        self.selected_date = current_date
        self.view_year = current_date.year
        self.view_month = current_date.month

        if popup_mode:
            self.setWindowFlags(Qt.Popup | Qt.FramelessWindowHint)
            self.setAttribute(Qt.WA_TranslucentBackground, True)
        else:
            self.setWindowTitle(title if title.startswith("[設定]") else f"[設定] {title}")
            self.setStyleSheet(MAIN_STYLESHEET)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0 if popup_mode else 10, 0 if popup_mode else 10, 0 if popup_mode else 10, 0 if popup_mode else 10)

        card = QFrame()
        card.setObjectName("ModernCalCard")
        card.setStyleSheet(
            f"""
            QFrame#ModernCalCard {{
                background-color: {BG_MANTLE};
                border: 1px solid #343942;
                border-radius: 0px;
            }}
            QLabel {{ border: none; background: transparent; }}
            QPushButton#CalNavBtn {{
                background-color: {BG_CRUST};
                border: 1px solid {BORDER_SUBTLE};
                border-radius: 0px;
                color: {TEXT_PRIMARY};
                font-size: 12px;
                font-weight: bold;
            }}
            QPushButton#CalNavBtn:hover {{
                background-color: {BG_ELEVATED};
                border-color: #4f5b7a;
            }}
            QPushButton#CalFooterBtn {{
                background-color: {BG_CRUST};
                border: 1px solid {BORDER_SUBTLE};
                border-radius: 0px;
                color: {TEXT_SUB};
                font-size: 11px;
                font-weight: bold;
                padding: 4px 10px;
            }}
            QPushButton#CalFooterBtn:hover {{
                background-color: {BG_ELEVATED};
                color: {TEXT_PRIMARY};
                border-color: #4f5b7a;
            }}
            """
        )
        v = QVBoxLayout(card)
        v.setContentsMargins(14, 14, 14, 12)
        v.setSpacing(10)

        # 1. 頂部年月導覽列（簡潔雙色箭頭 + 置中年月）
        nav_h = QHBoxLayout()
        nav_h.setSpacing(6)

        btn_prev_y = QPushButton("«")
        btn_prev_y.setObjectName("CalNavBtn")
        btn_prev_y.setFixedSize(28, 30)
        btn_prev_y.setToolTip("上一年")
        btn_prev_y.setCursor(Qt.PointingHandCursor)
        btn_prev_y.clicked.connect(lambda: self._shift_month(-12))

        btn_prev_m = QPushButton()
        btn_prev_m.setObjectName("CalNavBtn")
        btn_prev_m.setIcon(get_duotone_icon("chevron_left", 15, "slate"))
        btn_prev_m.setIconSize(QSize(15, 15))
        btn_prev_m.setFixedSize(30, 30)
        btn_prev_m.setToolTip("上個月")
        btn_prev_m.setCursor(Qt.PointingHandCursor)
        btn_prev_m.clicked.connect(lambda: self._shift_month(-1))

        self.lbl_ym = QLabel()
        self.lbl_ym.setAlignment(Qt.AlignCenter)
        self.lbl_ym.setStyleSheet(f"font-size: 14px; font-weight: bold; color: {TEXT_PRIMARY};")

        btn_next_m = QPushButton()
        btn_next_m.setObjectName("CalNavBtn")
        btn_next_m.setIcon(get_duotone_icon("chevron_right", 15, "slate"))
        btn_next_m.setIconSize(QSize(15, 15))
        btn_next_m.setFixedSize(30, 30)
        btn_next_m.setToolTip("下個月")
        btn_next_m.setCursor(Qt.PointingHandCursor)
        btn_next_m.clicked.connect(lambda: self._shift_month(1))

        btn_next_y = QPushButton("»")
        btn_next_y.setObjectName("CalNavBtn")
        btn_next_y.setFixedSize(28, 30)
        btn_next_y.setToolTip("下一年")
        btn_next_y.setCursor(Qt.PointingHandCursor)
        btn_next_y.clicked.connect(lambda: self._shift_month(12))

        nav_h.addWidget(btn_prev_y)
        nav_h.addWidget(btn_prev_m)
        nav_h.addWidget(self.lbl_ym, 1)
        nav_h.addWidget(btn_next_m)
        nav_h.addWidget(btn_next_y)
        v.addLayout(nav_h)

        # 2. 星期列
        wk_h = QHBoxLayout()
        wk_h.setSpacing(2)
        for idx, wd in enumerate(("日", "一", "二", "三", "四", "五", "六")):
            lw = QLabel(wd)
            lw.setFixedWidth(40)
            lw.setAlignment(Qt.AlignCenter)
            col = "#c995a0" if idx in (0, 6) else TEXT_MUTED
            lw.setStyleSheet(f"font-size: 11px; font-weight: bold; color: {col}; padding: 2px 0;")
            wk_h.addWidget(lw)
        v.addLayout(wk_h)

        # 3. 6x7 日期格網（凹槽深色背景）
        grid_well = QFrame()
        grid_well.setStyleSheet(
            f"QFrame {{ background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; }}"
        )
        self.grid_layout = QGridLayout(grid_well)
        self.grid_layout.setContentsMargins(6, 6, 6, 6)
        self.grid_layout.setSpacing(2)
        v.addWidget(grid_well)

        # 4. 底部圖例與快捷跳轉
        foot_h = QHBoxLayout()
        foot_h.setSpacing(6)
        if self.active_dates:
            lbl_legend = QLabel("有開台紀錄")
            lbl_legend.setStyleSheet(
                "font-size: 11px; color: #a8dec0; font-weight: bold; "
                "background-color: #182b24; border: 1px solid #346150; border-radius: 0px; padding: 2px 8px;"
            )
            foot_h.addWidget(lbl_legend)
        foot_h.addStretch()

        if self.active_dates:
            btn_latest = QPushButton("最近直播")
            btn_latest.setObjectName("CalFooterBtn")
            btn_latest.setCursor(Qt.PointingHandCursor)
            btn_latest.clicked.connect(self._jump_latest)
            foot_h.addWidget(btn_latest)

        btn_today = QPushButton("今天")
        btn_today.setObjectName("CalFooterBtn")
        btn_today.setCursor(Qt.PointingHandCursor)
        btn_today.clicked.connect(lambda: self._pick_date(datetime.now()))
        foot_h.addWidget(btn_today)
        v.addLayout(foot_h)

        outer.addWidget(card)
        self._render_month()

    def _shift_month(self, delta: int) -> None:
        total = self.view_year * 12 + (self.view_month - 1) + delta
        self.view_year = max(2015, min(2099, total // 12))
        self.view_month = (total % 12) + 1
        self._render_month()

    def _jump_latest(self) -> None:
        valid = []
        for s in self.active_dates:
            try:
                valid.append(datetime.strptime(s[:10], "%Y-%m-%d"))
            except ValueError:
                pass
        if valid:
            self._pick_date(max(valid))

    def _pick_date(self, dt: datetime) -> None:
        self.selected_date = datetime(dt.year, dt.month, dt.day)
        self.accept()

    def _render_month(self) -> None:
        while self.grid_layout.count():
            it = self.grid_layout.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        self.lbl_ym.setText(f"{self.view_year} 年 {self.view_month} 月")
        first_day = datetime(self.view_year, self.view_month, 1)
        # 週日為第一欄：Monday=0 -> offset 1, Sunday=6 -> offset 0
        start_offset = (first_day.weekday() + 1) % 7
        grid_start = first_day - timedelta(days=start_offset)
        today_str = datetime.now().strftime("%Y-%m-%d")
        sel_str = self.selected_date.strftime("%Y-%m-%d")

        for idx in range(42):
            dt = grid_start + timedelta(days=idx)
            d_str = dt.strftime("%Y-%m-%d")
            btn = _DayCellButton(
                day_num=dt.day,
                in_month=(dt.month == self.view_month),
                is_selected=(d_str == sel_str),
                is_today=(d_str == today_str),
                has_dot=(d_str in self.active_dates),
            )
            btn.clicked.connect(lambda _checked=False, d=dt: self._pick_date(d))
            self.grid_layout.addWidget(btn, idx // 7, idx % 7)


class MonthPickerDialog(QDialog):
    def __init__(self, current_date, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.Popup | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.selected_date = current_date
        self.view_year = current_date.year

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = QFrame()
        card.setStyleSheet(
            f"QFrame {{ background-color: {BG_MANTLE}; border: 1px solid #343942; border-radius: 0px; }}"
            "QLabel { border: none; background: transparent; }"
        )
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        yr_h = QHBoxLayout()
        btn_py = QPushButton()
        btn_py.setIcon(get_duotone_icon("chevron_left", 15, "slate"))
        btn_py.setFixedSize(30, 30)
        btn_py.setCursor(Qt.PointingHandCursor)
        btn_py.clicked.connect(lambda: self._set_year(self.view_year - 1))

        self.lbl_yr = QLabel(f"{self.view_year} 年")
        self.lbl_yr.setAlignment(Qt.AlignCenter)
        self.lbl_yr.setStyleSheet(f"font-size: 15px; font-weight: bold; color: {TEXT_PRIMARY};")

        btn_ny = QPushButton()
        btn_ny.setIcon(get_duotone_icon("chevron_right", 15, "slate"))
        btn_ny.setFixedSize(30, 30)
        btn_ny.setCursor(Qt.PointingHandCursor)
        btn_ny.clicked.connect(lambda: self._set_year(self.view_year + 1))

        yr_h.addWidget(btn_py)
        yr_h.addWidget(self.lbl_yr, 1)
        yr_h.addWidget(btn_ny)
        layout.addLayout(yr_h)

        grid = QGridLayout()
        grid.setSpacing(6)
        for i in range(1, 13):
            is_cur = (i == current_date.month)
            btn = QPushButton(f"{i} 月")
            btn.setFixedSize(64, 34)
            btn.setCursor(Qt.PointingHandCursor)
            if is_cur:
                btn.setStyleSheet(
                    "QPushButton { background-color: #2f4066; color: #edf3ff; font-size: 13px; font-weight: bold; "
                    "border-radius: 0px; border: 1px solid #c8b9a6; }"
                )
            else:
                btn.setStyleSheet(
                    f"QPushButton {{ background-color: {BG_CRUST}; color: {TEXT_PRIMARY}; font-size: 13px; "
                    f"border-radius: 0px; border: 1px solid {BORDER_SUBTLE}; }} "
                    f"QPushButton:hover {{ background-color: {BG_ELEVATED}; border-color: {ACCENT_BLUE}; }}"
                )
            btn.clicked.connect(lambda _checked=False, m=i: self.select_month(m))
            grid.addWidget(btn, (i - 1) // 4, (i - 1) % 4)
        layout.addLayout(grid)
        outer.addWidget(card)

    def _set_year(self, yr: int) -> None:
        self.view_year = max(2015, min(2099, yr))
        self.lbl_yr.setText(f"{self.view_year} 年")

    def select_month(self, m: int) -> None:
        self.selected_date = datetime(self.view_year, m, 1)
        self.accept()


class YearPickerDialog(QDialog):
    def __init__(self, current_date, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.Popup | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.selected_date = current_date

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = QFrame()
        card.setStyleSheet(
            f"QFrame {{ background-color: {BG_MANTLE}; border: 1px solid #343942; border-radius: 0px; }}"
            "QLabel { border: none; background: transparent; }"
        )
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(8)

        lbl = QLabel("選擇年份")
        lbl.setAlignment(Qt.AlignCenter)
        lbl.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {TEXT_SUB};")
        layout.addWidget(lbl)

        grid = QGridLayout()
        grid.setSpacing(6)
        start_y = max(2020, current_date.year - 4)
        for idx in range(9):
            yr = start_y + idx
            btn = QPushButton(f"{yr} 年")
            btn.setFixedSize(72, 34)
            btn.setCursor(Qt.PointingHandCursor)
            if yr == current_date.year:
                btn.setStyleSheet(
                    "QPushButton { background-color: #2f4066; color: #edf3ff; font-size: 13px; font-weight: bold; "
                    "border-radius: 0px; border: 1px solid #c8b9a6; }"
                )
            else:
                btn.setStyleSheet(
                    f"QPushButton {{ background-color: {BG_CRUST}; color: {TEXT_PRIMARY}; font-size: 13px; "
                    f"border-radius: 0px; border: 1px solid {BORDER_SUBTLE}; }} "
                    f"QPushButton:hover {{ background-color: {BG_ELEVATED}; border-color: {ACCENT_BLUE}; }}"
                )
            btn.clicked.connect(lambda _checked=False, y=yr: self.select_year(y))
            grid.addWidget(btn, idx // 3, idx % 3)
        layout.addLayout(grid)
        outer.addWidget(card)

    def select_year(self, yr: int) -> None:
        self.selected_date = datetime(yr, 1, 1)
        self.accept()


class RevenueReportDialog(QWidget):
    """收益報表視窗（深色美化 + 完整場次聊天/斗內檢視 + 非同步標題修復 + 標準 CSV 匯出）"""

    titles_resolved = pyqtSignal(dict)

    def __init__(self, main_app, embedded: bool = False):
        super().__init__()
        self.main_app = main_app
        self.embedded = embedded
        self.setWindowTitle("[設定] 收益統計" if self.main_app.current_lang == "zh" else "[Settings] Revenue Report")
        if not embedded and os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        if not embedded:
            self.resize(1020, 760)
        self.filter_mode = "day"
        self.month_sort_mode = "time"
        self.current_date = self._get_latest_session_date()
        self._resolving_vids: set = set()
        self.titles_resolved.connect(self._apply_resolved_titles)
        self.init_ui()
        self.refresh_stats()

    def _get_latest_session_date(self) -> datetime:
        """開啟收益統計時自動跳轉至最近一次直播日期"""
        session_starts = self._get_session_start_dates()
        valid_dates = []
        for ts in session_starts.values():
            if isinstance(ts, str) and len(ts) >= 10:
                try:
                    valid_dates.append(datetime.strptime(ts[:10], "%Y-%m-%d"))
                except ValueError:
                    pass
        return max(valid_dates) if valid_dates else datetime.now()

    def init_ui(self) -> None:
        self.setStyleSheet(
            MAIN_STYLESHEET
            + f"""
            QFrame#RevSegBar {{
                background-color: {BG_CRUST};
                border: 1px solid {BORDER_SUBTLE};
                border-radius: 0px;
            }}
            QPushButton[seg="true"] {{
                background-color: transparent;
                color: {TEXT_SUB};
                border: none;
                border-radius: 0px;
                font-weight: bold;
                font-size: 13px;
                padding: 4px 14px;
            }}
            QPushButton[seg="true"]:hover {{
                color: {TEXT_PRIMARY};
                background-color: transparent;
            }}
            QPushButton[seg="true"][selected="true"] {{
                background-color: transparent;
                color: #e4ecff;
                border: none;
            }}
            """
        )
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(24 if self.embedded else 18, 20 if self.embedded else 16, 24 if self.embedded else 18, 18)
        main_layout.setSpacing(14)

        if self.embedded:
            hdr_h = QHBoxLayout()
            hdr_h.setSpacing(12)
            badge = QLabel()
            badge.setFixedSize(40, 40)
            badge.setAlignment(Qt.AlignCenter)
            badge.setPixmap(get_duotone_pixmap("revenue", 22, "green"))
            badge.setStyleSheet(
                f"background-color: {BG_MANTLE}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px;"
            )
            hdr_v = QVBoxLayout()
            hdr_v.setSpacing(2)
            lt = QLabel("斗內與收益統計")
            lt.setStyleSheet(f"font-size: 20px; font-weight: bold; color: {TEXT_PRIMARY}; background: transparent;")
            ls = QLabel("依日、月、年瀏覽各場直播收益分佈、完整聊天時間軸與下播戰報卡")
            ls.setStyleSheet(f"font-size: 12px; color: {TEXT_SUB}; background: transparent;")
            hdr_v.addWidget(lt)
            hdr_v.addWidget(ls)
            hdr_h.addWidget(badge)
            hdr_h.addLayout(hdr_v, 1)
            main_layout.addLayout(hdr_h)

        # === 頂部現代控制列：分段切換 + 日期導覽 + 幣別／匯率／匯出 ===
        top_bar = QFrame()
        top_bar.setStyleSheet(
            f"QFrame {{ background-color: {BG_MANTLE}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; }}"
            "QLabel { border: none; background: transparent; }"
        )
        filter_h = QHBoxLayout(top_bar)
        filter_h.setContentsMargins(12, 10, 12, 10)
        filter_h.setSpacing(10)

        seg_frame = QFrame()
        seg_frame.setObjectName("RevSegBar")
        seg_h = QHBoxLayout(seg_frame)
        seg_h.setContentsMargins(4, 4, 4, 4)
        seg_h.setSpacing(4)

        self.btn_day = QPushButton("日")
        self.btn_day.setFixedSize(56, 30)
        self.btn_day.setProperty("seg", "true")
        self.btn_day.setProperty("selected", True)
        self.btn_day.setCursor(Qt.PointingHandCursor)
        self.btn_day.clicked.connect(lambda: self.set_filter_mode("day"))

        self.btn_month = QPushButton("月")
        self.btn_month.setFixedSize(56, 30)
        self.btn_month.setProperty("seg", "true")
        self.btn_month.setProperty("selected", False)
        self.btn_month.setCursor(Qt.PointingHandCursor)
        self.btn_month.clicked.connect(lambda: self.set_filter_mode("month"))

        self.btn_year = QPushButton("年")
        self.btn_year.setFixedSize(56, 30)
        self.btn_year.setProperty("seg", "true")
        self.btn_year.setProperty("selected", False)
        self.btn_year.setCursor(Qt.PointingHandCursor)
        self.btn_year.clicked.connect(lambda: self.set_filter_mode("year"))

        seg_h.addWidget(self.btn_day)
        seg_h.addWidget(self.btn_month)
        seg_h.addWidget(self.btn_year)
        self.seg_pill = SegmentedSlidingPill(seg_frame, bg_hex="#2c3b57", border_hex="#465b82", radius=7)
        QTimer.singleShot(0, lambda: self.seg_pill.move_to_button(self.btn_day, animate=False))
        filter_h.addWidget(seg_frame)

        # 中央精緻日期導覽器 (共用日/月/年)
        nav_frame = QFrame()
        nav_frame.setObjectName("RevSegBar")
        nav_h = QHBoxLayout(nav_frame)
        nav_h.setContentsMargins(4, 3, 4, 3)
        nav_h.setSpacing(4)

        self.btn_nav_prev = QPushButton()
        self.btn_nav_prev.setIcon(get_duotone_icon("chevron_left", 16, "slate"))
        self.btn_nav_prev.setFixedSize(30, 30)
        self.btn_nav_prev.setCursor(Qt.PointingHandCursor)
        self.btn_nav_prev.setStyleSheet("QPushButton { background: transparent; border: none; border-radius: 0px; } QPushButton:hover { background: #252830; }")
        self.btn_nav_prev.clicked.connect(lambda: self._step_period(-1))

        self.btn_period_picker = QPushButton()
        self.btn_period_picker.setIcon(get_duotone_icon("calendar", 16, "blue"))
        self.btn_period_picker.setFixedHeight(30)
        self.btn_period_picker.setMinimumWidth(148)
        self.btn_period_picker.setCursor(Qt.PointingHandCursor)
        self.btn_period_picker.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; color: {TEXT_PRIMARY}; font-weight: bold; font-size: 13px; padding: 0 10px; border-radius: 0px; }}"
            "QPushButton:hover { background: #252830; }"
        )
        self.btn_period_picker.clicked.connect(lambda: self.show_picker(self.btn_period_picker))

        self.btn_nav_next = QPushButton()
        self.btn_nav_next.setIcon(get_duotone_icon("chevron_right", 16, "slate"))
        self.btn_nav_next.setFixedSize(30, 30)
        self.btn_nav_next.setCursor(Qt.PointingHandCursor)
        self.btn_nav_next.setStyleSheet("QPushButton { background: transparent; border: none; border-radius: 0px; } QPushButton:hover { background: #252830; }")
        self.btn_nav_next.clicked.connect(lambda: self._step_period(1))

        nav_h.addWidget(self.btn_nav_prev)
        nav_h.addWidget(self.btn_period_picker)
        nav_h.addWidget(self.btn_nav_next)
        filter_h.addWidget(nav_frame)

        filter_h.addStretch()

        self.combo_currency = QComboBox()
        self.combo_currency.addItems(list(DISPLAY_CURRENCIES))
        self.combo_currency.setCurrentText("TWD")
        self.combo_currency.setFixedSize(82, 34)
        self.combo_currency.currentIndexChanged.connect(self.refresh_stats)

        self.btn_rates = QPushButton(" 即時匯率")
        self.btn_rates.setIcon(get_duotone_icon("currency", 16, "amber"))
        self.btn_rates.setFixedHeight(34)
        self.btn_rates.setCursor(Qt.PointingHandCursor)
        self.btn_rates.clicked.connect(self.open_exchange_rates_dialog)

        self.btn_export = QPushButton(" 匯出 CSV")
        self.btn_export.setIcon(get_duotone_icon("download", 16, "blue"))
        self.btn_export.setFixedHeight(34)
        self.btn_export.setCursor(Qt.PointingHandCursor)
        self.btn_export.clicked.connect(self.export_csv)

        lbl_cur = QLabel("幣別")
        lbl_cur.setStyleSheet(f"color: {TEXT_SUB}; font-size: 12px;")
        filter_h.addWidget(lbl_cur)
        filter_h.addWidget(self.combo_currency)
        filter_h.addWidget(self.btn_rates)
        filter_h.addWidget(self.btn_export)
        main_layout.addWidget(top_bar)

        self.content_layout = QVBoxLayout()
        self.content_layout.setContentsMargins(0, 0, 0, 0)
        self.content_layout.setSpacing(12)
        main_layout.addLayout(self.content_layout, 1)

    def _step_period(self, delta: int) -> None:
        if self.filter_mode == "day":
            self.current_date += timedelta(days=delta)
        elif self.filter_mode == "month":
            m = self.current_date.month - 1 + delta
            y = self.current_date.year + m // 12
            m = (m % 12) + 1
            self.current_date = datetime(y, m, 1)
        else:
            self.current_date = datetime(self.current_date.year + delta, 1, 1)
        self.refresh_stats()

    def _update_period_label(self) -> None:
        lang = self.main_app.current_lang
        if self.filter_mode == "day":
            txt = (
                f" {self.current_date.year} 年 {self.current_date.month} 月 {self.current_date.day} 日"
                if lang == "zh"
                else f" {self.current_date.strftime('%b %d, %Y')}"
            )
        elif self.filter_mode == "month":
            txt = (
                f" {self.current_date.year} 年 {self.current_date.month} 月"
                if lang == "zh"
                else f" {self.current_date.strftime('%b %Y')}"
            )
        else:
            txt = f" {self.current_date.year} 年" if lang == "zh" else f" {self.current_date.year}"
        self.btn_period_picker.setText(txt)

    def open_exchange_rates_dialog(self) -> None:
        dlg = ExchangeRatesDialog(self)
        dlg.exec_()
        if dlg.updated_any:
            self.refresh_stats()

    def set_filter_mode(self, mode: str) -> None:
        self.filter_mode = mode
        target_btn = self.btn_day
        for btn, m in [(self.btn_day, "day"), (self.btn_month, "month"), (self.btn_year, "year")]:
            is_sel = mode == m
            btn.setProperty("selected", is_sel)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
            if is_sel:
                target_btn = btn
        if hasattr(self, "seg_pill"):
            self.seg_pill.move_to_button(target_btn, animate=True)
        self.refresh_stats()

    def _get_session_start_dates(self) -> dict:
        session_start_dates = {}
        for c in self.main_app.revenue_records:
            s_id = c.get("session_id", c.get("timestamp", "")[:10])
            ts = c.get("timestamp", "")
            if s_id not in session_start_dates or ts < session_start_dates[s_id]:
                session_start_dates[s_id] = ts
        return session_start_dates

    def _clear_layout(self, layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
            elif item.layout() is not None:
                self._clear_layout(item.layout())

    def refresh_stats(self) -> None:
        self._clear_layout(self.content_layout)

        if self.filter_mode == "day":
            target_str = self.current_date.strftime("%Y-%m-%d")
        elif self.filter_mode == "month":
            target_str = self.current_date.strftime("%Y-%m")
        else:
            target_str = self.current_date.strftime("%Y")

        session_start_dates = self._get_session_start_dates()
        filtered = [
            c
            for c in self.main_app.revenue_records
            if session_start_dates.get(c.get("session_id", c.get("timestamp", "")[:10]), "").startswith(target_str)
        ]

        self._update_period_label()
        if self.filter_mode == "day":
            self.build_day_view(filtered)
        else:
            self.build_month_year_view(filtered)

    def _schedule_title_resolution(self, vids: list) -> None:
        todo = [v for v in vids if v not in self._resolving_vids]
        if not todo:
            return
        self._resolving_vids.update(todo)
        self_ref = weakref.ref(self)

        def _worker():
            resolved = {}
            for vid in todo:
                real_t = fetch_youtube_video_title(vid)
                if real_t:
                    resolved[vid] = real_t
            inst = self_ref()
            if inst is not None and resolved:
                try:
                    inst.titles_resolved.emit(resolved)
                except RuntimeError:
                    pass

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_resolved_titles(self, resolved: dict) -> None:
        changed = False
        for vid, real_t in resolved.items():
            for rec in self.main_app.revenue_records:
                if rec.get("session_id") == vid:
                    rec["session_title"] = real_t
                    changed = True
            if getattr(self.main_app, "current_session_id", "") == vid:
                self.main_app.current_session_title = real_t
        if changed:
            self.main_app.save_revenue()
            self.refresh_stats()

    def build_day_view(self, filtered) -> None:
        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        scroll_container = QWidget()
        scroll_container.setObjectName("ytsc_scroll_host")
        scroll_container.setStyleSheet("#ytsc_scroll_host { background: transparent; }")
        blocks_layout = QVBoxLayout(scroll_container)
        blocks_layout.setContentsMargins(0, 0, 4, 0)
        blocks_layout.setSpacing(14)
        blocks_layout.setAlignment(Qt.AlignTop)

        sessions = {}
        missing_title_vids = []
        for c in filtered:
            s_id = c.get("session_id", c.get("timestamp", "")[:10])
            s_title = c.get("session_title", "未分類收益 / 本機紀錄")
            if len(str(s_id)) == 11 and (
                not s_title or s_title.startswith("YouTube 直播 (") or s_title == "未分類收益 / 本機紀錄"
            ):
                missing_title_vids.append(str(s_id))

            if s_id not in sessions:
                sessions[s_id] = {"title": s_title, "thumb": c.get("session_thumb", ""), "records": []}
            elif sessions[s_id]["title"].startswith("YouTube 直播 (") and not s_title.startswith("YouTube 直播 ("):
                sessions[s_id]["title"] = s_title
            sessions[s_id]["records"].append(c)

        if missing_title_vids:
            self._schedule_title_resolution(list(dict.fromkeys(missing_title_vids)))

        curr_code = self.combo_currency.currentText()
        curr_rate = EXCHANGE_RATES.get(curr_code, 1.0)
        curr_sym = CURRENCY_SYMBOLS.get(curr_code, "")

        if not sessions:
            empty_box = QFrame()
            empty_box.setStyleSheet(
                f"QFrame {{ background-color: {BG_MANTLE}; border: 1px dashed {BORDER_SUBTLE}; border-radius: 0px; }}"
                "QLabel { border: none; background: transparent; }"
            )
            ev = QVBoxLayout(empty_box)
            ev.setContentsMargins(24, 56, 24, 56)
            ev.setSpacing(8)
            empty_lbl = QLabel("這一天沒有收益紀錄")
            empty_lbl.setAlignment(Qt.AlignCenter)
            empty_lbl.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 16px; font-weight: bold;")
            hint_lbl = QLabel("點選上方日期或左右箭頭，即可快速瀏覽其他開播日")
            hint_lbl.setAlignment(Qt.AlignCenter)
            hint_lbl.setStyleSheet(f"color: {TEXT_SUB}; font-size: 12px;")
            ev.addWidget(empty_lbl)
            ev.addWidget(hint_lbl)
            blocks_layout.addWidget(empty_box)
        else:
            for s_id, s_data in sessions.items():
                blocks_layout.addWidget(
                    SessionStatWidget(
                        s_id,
                        s_data["title"],
                        s_data["thumb"],
                        s_data["records"],
                        curr_sym,
                        curr_rate,
                        self.main_app,
                    )
                )

        scroll_area.setWidget(scroll_container)
        self.content_layout.addWidget(scroll_area)

    def build_month_year_view(self, filtered) -> None:
        curr_code = self.combo_currency.currentText()
        curr_rate = EXCHANGE_RATES.get(curr_code, 1.0)
        curr_sym = CURRENCY_SYMBOLS.get(curr_code, "")

        sessions_total = {}
        for c in filtered:
            s_id = c.get("session_id", c.get("timestamp", "")[:10])
            s_title = c.get("session_title", "未分類收益 / 本機紀錄")
            if s_id not in sessions_total:
                sessions_total[s_id] = {
                    "id": s_id,
                    "title": s_title,
                    "thumb": c.get("session_thumb", ""),
                    "timestamp": c.get("timestamp", ""),
                    "total": 0,
                    "records": [],
                }
            elif sessions_total[s_id]["title"].startswith("YouTube 直播 (") and not s_title.startswith("YouTube 直播 ("):
                sessions_total[s_id]["title"] = s_title
            sessions_total[s_id]["total"] += int(c.get("est_twd", 0) or 0)
            sessions_total[s_id]["records"].append(c)

        session_list = list(sessions_total.values())
        totals, grand_total, real_count, max_single, avg_val = _aggregate_revenue(filtered)

        # 1. 頂部 4 張現代 KPI 卡片列
        kpi_h = QHBoxLayout()
        kpi_h.setSpacing(12)
        kpi_h.addWidget(_make_metric_card("期間預估總收益", f"{curr_sym} {int(grand_total / curr_rate):,}", 76, ACCENT_YELLOW), 1)
        kpi_h.addWidget(_make_metric_card("總開播場次", f"{len(sessions_total)} 場", 76, ACCENT_BLUE), 1)
        kpi_h.addWidget(_make_metric_card("總贊助 / 訂閱", f"{real_count} 筆", 76, ACCENT_GREEN), 1)
        kpi_h.addWidget(
            _make_metric_card(
                "最高 / 平均單筆",
                f"{curr_sym} {int(max_single / curr_rate):,} / {int(avg_val / curr_rate):,}",
                76,
                ACCENT_PURPLE,
            ),
            1,
        )
        self.content_layout.addLayout(kpi_h)

        # 2. 簡潔的圓環圖與平台明細卡
        chart_card = QFrame()
        chart_card.setObjectName("MonthYearMain")
        chart_card.setFixedHeight(210)
        chart_card.setStyleSheet(
            f"QFrame#MonthYearMain {{ background-color: {BG_MANTLE}; border-radius: 0px; border: 1px solid {BORDER_SUBTLE}; }}"
        )
        cv = QVBoxLayout(chart_card)
        cv.setContentsMargins(16, 10, 18, 10)
        chart_widget = RevenueChartWidget(self.main_app)
        chart_widget.set_data(
            {
                "YT SC": int(totals["yt_sc"] / curr_rate),
                "YT Gifts": int(totals["yt_gift"] / curr_rate),
                "Twitch": int(totals["twitch"] / curr_rate),
                "ECPay": int(totals["ecpay"] / curr_rate),
                "HiveBee": int(totals["hivebee"] / curr_rate),
                "BMAC": int(totals["bmac"] / curr_rate),
            },
            symbol=curr_sym,
        )
        cv.addWidget(chart_widget)
        self.content_layout.addWidget(chart_card)

        # 3. 直播場次明細標頭與排序
        sort_h = QHBoxLayout()
        sort_h.setContentsMargins(2, 4, 2, 0)
        lbl_list_title = QLabel("直播場次明細（點選任一場次查看完整聊天與斗內時間軸）")
        lbl_list_title.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {TEXT_SUB};")

        self.combo_sort = QComboBox()
        self.combo_sort.addItems(["時間排序 (新 → 舊)", "收益排序 (高 → 低)"])
        self.combo_sort.setCurrentIndex(0 if self.month_sort_mode == "time" else 1)
        self.combo_sort.setFixedSize(172, 30)
        self.combo_sort.currentIndexChanged.connect(self.on_month_sort_changed)

        sort_h.addWidget(lbl_list_title)
        sort_h.addStretch()
        sort_h.addWidget(self.combo_sort)
        self.content_layout.addLayout(sort_h)

        if self.month_sort_mode == "revenue":
            session_list.sort(key=lambda x: x["total"], reverse=True)
        else:
            session_list.sort(key=lambda x: x["timestamp"], reverse=True)

        list_scroll = QScrollArea()
        list_scroll.setWidgetResizable(True)
        list_scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        list_wrapper = QWidget()
        list_wrapper.setObjectName("ytsc_scroll_host")
        list_wrapper.setStyleSheet("#ytsc_scroll_host { background: transparent; }")
        list_v = QVBoxLayout(list_wrapper)
        list_v.setContentsMargins(0, 0, 0, 0)
        list_v.setSpacing(10)
        list_v.setAlignment(Qt.AlignTop)

        if not session_list:
            empty_lbl = QLabel("目前無收益紀錄")
            empty_lbl.setAlignment(Qt.AlignCenter)
            empty_lbl.setStyleSheet("color: #888; font-size: 14px; margin-top: 20px;")
            list_v.addWidget(empty_lbl)
        else:
            for s in session_list:
                list_v.addWidget(MiniSessionWidget(s, curr_sym, curr_rate, self.main_app))

        list_scroll.setWidget(list_wrapper)
        self.content_layout.addWidget(list_scroll)

    def on_month_sort_changed(self, idx: int) -> None:
        self.month_sort_mode = "time" if idx == 0 else "revenue"
        self.refresh_stats()

    def show_picker(self, anchor_widget) -> None:
        if self.filter_mode == "day":
            session_start_dates = self._get_session_start_dates()
            active_dates = {ts[:10] for ts in session_start_dates.values() if len(ts) >= 10}
            dlg = ModernDatePickerDialog(self.current_date, active_dates=active_dates, parent=self, popup_mode=True)
            dlg.move(anchor_widget.mapToGlobal(QPoint(0, anchor_widget.height() + 6)))
            if dlg.exec_() == QDialog.Accepted:
                self.current_date = dlg.selected_date
                self.refresh_stats()
        elif self.filter_mode == "month":
            dlg = MonthPickerDialog(self.current_date, self)
            dlg.move(anchor_widget.mapToGlobal(QPoint(0, anchor_widget.height() + 6)))
            if dlg.exec_() == QDialog.Accepted:
                self.current_date = dlg.selected_date
                self.refresh_stats()
        elif self.filter_mode == "year":
            dlg = YearPickerDialog(self.current_date, self)
            dlg.move(anchor_widget.mapToGlobal(QPoint(0, anchor_widget.height() + 6)))
            if dlg.exec_() == QDialog.Accepted:
                self.current_date = dlg.selected_date
                self.refresh_stats()

    def export_csv(self) -> None:
        t = self.main_app.get_text
        path, _ = QFileDialog.getSaveFileName(
            self,
            t("rev_export_title"),
            f"Revenue_Report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
            "CSV Files (*.csv)",
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["Time", "Platform", "Name", "Event", "Raw Amount", "Estimated TWD", "Session ID"])
                for c in self.main_app.revenue_records:
                    writer.writerow(
                        [
                            c.get("timestamp", ""),
                            c.get("source", "YouTube"),
                            c.get("name", ""),
                            c.get("event_type", "sc"),
                            c.get("raw_amount_str", "") or c.get("gift_count", ""),
                            c.get("est_twd", 0),
                            c.get("session_id", ""),
                        ]
                    )
            QMessageBox.information(self, t("rev_export_success"), t("rev_export_success_msg").format(path=path))
        except Exception as e:
            QMessageBox.warning(self, t("rev_export_fail"), t("rev_export_fail_msg").format(error=str(e)))


class ChannelScanDialog(QDialog):
    def __init__(self, video_list, parent=None):
        super().__init__(parent)
        self.setWindowTitle("[設定] 頻道 VOD 批次掃描")
        self.resize(620, 720)
        self.setStyleSheet(MAIN_STYLESHEET)
        self.selected_videos = []
        self.import_chat_enabled = True
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 16)
        layout.setSpacing(10)

        lbl_info = QLabel(f"共找到 {len(video_list)} 部影片，請勾選要排隊補抓的場次：")
        lbl_info.setStyleSheet("font-size: 15px; font-weight: bold; color: #e2e8f0; background: transparent; padding: 4px 0;")
        layout.addWidget(lbl_info)

        btn_h = QHBoxLayout()
        btn_select_all = QPushButton("全選")
        btn_select_all.setCursor(Qt.PointingHandCursor)
        btn_select_all.clicked.connect(lambda: self.set_all_checked(True))
        btn_deselect_all = QPushButton("全不選")
        btn_deselect_all.setCursor(Qt.PointingHandCursor)
        btn_deselect_all.clicked.connect(lambda: self.set_all_checked(False))
        btn_h.addWidget(btn_select_all)
        btn_h.addWidget(btn_deselect_all)
        btn_h.addStretch()
        layout.addLayout(btn_h)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.list_container = QWidget()
        self.list_layout = QVBoxLayout(self.list_container)
        self.list_layout.setSpacing(8)
        self.list_layout.setAlignment(Qt.AlignTop)

        self.checkboxes = []
        self.video_data = video_list
        for v in video_list:
            item_w = QWidget()
            item_w.setStyleSheet("background-color: #1e2025; border-radius: 0px; border: 1px solid #2b2f36;")
            item_l = QHBoxLayout(item_w)
            item_l.setContentsMargins(10, 8, 10, 8)

            chk = QCheckBox()
            chk.setStyleSheet("border: none;")
            self.checkboxes.append(chk)

            thumb = AsyncThumbnailLabel(120, 67, 4)
            if v.get("thumb"):
                thumb.load_image(v["thumb"])

            title_lbl = QLabel(v.get("title", "Unknown Title"))
            title_lbl.setWordWrap(True)
            title_lbl.setStyleSheet("font-size: 13px; font-weight: bold; color: #e2e8f0; border: none; background: transparent;")

            item_l.addWidget(chk)
            item_l.addWidget(thumb)
            item_l.addWidget(title_lbl, 1)
            self.list_layout.addWidget(item_w)

        scroll.setWidget(self.list_container)
        layout.addWidget(scroll, 1)

        # 可選是否寫入觀眾管理留言（預設開啟，自動去重）
        self.chk_import_chat = QCheckBox("同時將勾選場次的聊天室留言、看台率與會員標籤寫入「觀眾管理」（自動去重）")
        self.chk_import_chat.setChecked(True)
        self.chk_import_chat.setStyleSheet("color: #9bd6b8; font-weight: bold; padding: 4px 0;")
        layout.addWidget(self.chk_import_chat)

        bottom_h = QHBoxLayout()
        btn_cancel = QPushButton("取消")
        btn_cancel.setCursor(Qt.PointingHandCursor)
        btn_cancel.clicked.connect(self.reject)
        btn_confirm = QPushButton("確認並開始排隊抓取")
        btn_confirm.setCursor(Qt.PointingHandCursor)
        btn_confirm.setStyleSheet(SUCCESS_BTN_STYLE)
        btn_confirm.clicked.connect(self.confirm_selection)
        bottom_h.addStretch()
        bottom_h.addWidget(btn_cancel)
        bottom_h.addWidget(btn_confirm)
        layout.addLayout(bottom_h)

    def set_all_checked(self, state: bool) -> None:
        for chk in self.checkboxes:
            chk.setChecked(state)

    def confirm_selection(self) -> None:
        self.selected_videos = [v for i, v in enumerate(self.video_data) if self.checkboxes[i].isChecked()]
        self.import_chat_enabled = self.chk_import_chat.isChecked()
        self.accept()
