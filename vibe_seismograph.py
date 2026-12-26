"""
「直播情緒心電圖」＋「自動精華剪輯時間軸」 (YTSC Studio v1.0)：
1. VibeSeismographEngine    — 即時追蹤聊天室流速、笑／神回／溫馨／感人情緒詞與 SC 衝擊波，自動偵測峰值並標記 VOD 時間軸
2. OBSVibeSeismographWindow — 藝廊精密心電圖 OBS 透明浮窗（draw_jp_card_frame，完整連動全工具 6 套主題）
3. VibeSeismographDialog    — 管理面板、靈敏度設定、手動打點、模擬暴衝測試與一鍵複製 YouTube 精華時間軸
"""
from collections import deque
import copy
from datetime import datetime
import math
import os
import random
import re
import time
from typing import Dict, List, Optional

from PyQt5.QtCore import QObject, QPoint, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import (
    QBrush,
    QColor,
    QFont,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QMenu,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from config import ICON_FILE
from icons import get_duotone_icon, get_duotone_pixmap
from preset_styles import (
    FRAME_STYLE_OPTIONS,
    attach_frame_style_hover_preview,
    draw_jp_card_frame,
    resolve_bundled_default_font,
)
from theme import (
    AMBER_BTN_STYLE,
    BG_CRUST,
    BORDER_SUBTLE,
    MAIN_STYLESHEET,
    PRIMARY_BTN_STYLE,
    STOP_BTN_STYLE,
    SUCCESS_BTN_STYLE,
    TEXT_PRIMARY,
    TEXT_SUB,
    make_card_frame,
    remap_stylesheet_for_theme,
)

_MOOD_RULES = (
    ("laugh", "爆笑雷陣雨", "#c98548", re.compile(r"草+|笑死|哈哈|呵+|www+|lmao|kek|🤣|😂|XD", re.I)),
    ("hype", "神回極光", "#b58d52", re.compile(r"888+|666+|神回|好聽|安可|太神|神曲|拍手|厲害|👏|🔥|⭐|✨", re.I)),
    ("cry", "感人微雨", "#5d7fa3", re.compile(r"哭|破防|感人|淚|好感動|qq|😭|🥺|😢", re.I)),
    ("cozy", "微風暖陽", "#5e8f75", re.compile(r"可愛|溫馨|晚安|早安|安安|辛苦|抱抱|喜歡|❤️|💕|💗|🥰", re.I)),
)


def get_vibe_cfg(main_app) -> dict:
    prof = (
        main_app.get_active_profile()
        if main_app and hasattr(main_app, "get_active_profile") and hasattr(main_app, "active_slot")
        else {}
    )
    cfg = prof.setdefault("vibe_cfg", {})
    defaults = {
        "auto_bookmark": True,
        "peak_threshold_10s": 12,
        "cooldown_sec": 25,
        "frame_style": "ed_gallery",
        "bg_color": "#f2f1ef",
        "border_color": "#c2bfba",
        "accent_color": "#1c1d20",
        "text_color": "#18181b",
        "muted_color": "#7a7772",
        "wave_color": "#9c4b40",
        "font_family": resolve_bundled_default_font(),
        "bg_opacity": 94,
    }
    for k, v in defaults.items():
        if k not in cfg:
            cfg[k] = copy.deepcopy(v)
    return cfg


def _format_vod_seconds(sec: float) -> str:
    s = max(0, int(sec))
    h = s // 3600
    m = (s % 3600) // 60
    r = s % 60
    return f"{h:02d}:{m:02d}:{r:02d}"


class VibeSeismographEngine(QObject):
    """即時聊天室情緒心電圖引擎＋自動峰值精華書籤紀錄器。"""

    updated = pyqtSignal()
    bookmarks_changed = pyqtSignal()
    config_changed = pyqtSignal()

    WAVE_LEN = 72

    def __init__(self, main_app, parent=None):
        super().__init__(parent)
        self.main_app = main_app
        self.stream_start_mono: float = time.monotonic()
        self._events: "deque[tuple]" = deque()  # (mono_t, mood_key, weight)
        self.wave_points: "deque[float]" = deque([0.04] * self.WAVE_LEN, maxlen=self.WAVE_LEN)
        self._pulse_impulse: float = 0.0
        self._last_bookmark_mono: float = -999.0
        self.last_bookmark_flash_mono: float = -999.0

        self.current_mood_key: str = "calm"
        self.current_weather_name: str = "平靜微風"
        self.current_mood_color: str = "#6b7c8f"
        self.rate_per_min: float = 0.0
        self.peak_rate_per_min: float = 0.0
        self.bookmarks: List[dict] = []

        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(110)
        self._tick_timer.timeout.connect(self._on_tick)
        self._tick_timer.start()

    def cfg(self) -> dict:
        return get_vibe_cfg(self.main_app)

    def save(self) -> None:
        if self.main_app and hasattr(self.main_app, "save_config"):
            self.main_app.save_config()
        self.config_changed.emit()

    def reset_stream_clock(self) -> None:
        self.stream_start_mono = time.monotonic()
        self.peak_rate_per_min = 0.0
        self.updated.emit()

    def record_chat(self, message: str, is_donation: bool = False, est_twd: int = 0) -> None:
        now = time.monotonic()
        txt = str(message or "")
        mood = "calm"
        if is_donation or est_twd > 0:
            mood = "hype"
            weight = 3.2 if est_twd >= 500 else 2.0
        else:
            weight = 1.0
            for m_key, _m_lbl, _m_col, pat in _MOOD_RULES:
                if pat.search(txt):
                    mood = m_key
                    weight = 1.35
                    break

        self._events.append((now, mood, weight))
        self._pulse_impulse = min(1.0, self._pulse_impulse + (0.36 if is_donation else 0.14))

    def inject_test_burst(self, mood_key: str = "laugh") -> None:
        """模擬一場聊天室爆衝，方便在 OBS 現場測試波形跳動與自動精華標記。"""
        samples = {
            "laugh": ["草草草草草", "笑死哈哈哈", "wwwwww", "今天太好笑了🤣"],
            "hype": ["88888888", "神回！！", "太好聽了安可👏👏", "神曲降臨🔥"],
            "cozy": ["好可愛❤️", "溫馨晚安", "主播辛苦了💕", "抱抱"],
            "cry": ["直接破防😭", "好感動嗚嗚", "眼淚停不下來🥺"],
        }
        pool = samples.get(mood_key, samples["laugh"])
        for _ in range(16):
            self.record_chat(random.choice(pool), is_donation=False)
        if mood_key == "hype":
            self.record_chat("神回贊助！", is_donation=True, est_twd=300)

    def add_manual_bookmark(self, label: str = "") -> dict:
        now = time.monotonic()
        vod_str = _format_vod_seconds(now - self.stream_start_mono)
        clock_str = datetime.now().strftime("%H:%M:%S")
        txt = (label or "").strip() or f"手動精彩標記（{self.current_weather_name}）"
        bm = {
            "vod_str": vod_str,
            "clock_str": clock_str,
            "label": txt,
            "mood": self.current_mood_key,
            "rate_bpm": int(round(self.rate_per_min)),
            "manual": True,
        }
        self.bookmarks.insert(0, bm)
        self.last_bookmark_flash_mono = now
        self.bookmarks_changed.emit()
        self.updated.emit()
        return bm

    def export_youtube_timeline(self) -> str:
        if not self.bookmarks:
            return ""
        # 依時間由早到晚輸出標準 YouTube 章節時間軸格式
        ordered = list(reversed(self.bookmarks))
        return "\n".join(f"{b['vod_str']} {b['label']}" for b in ordered)

    def clear_bookmarks(self) -> None:
        self.bookmarks.clear()
        self.bookmarks_changed.emit()
        self.updated.emit()

    def _has_visible_view(self) -> bool:
        app = self.main_app
        if app is None:
            return False
        obs = getattr(app, "vibe_obs_window", None)
        dlg = getattr(app, "vibe_window", None)
        return bool((obs is not None and obs.isVisible()) or (dlg is not None and dlg.isVisible()))

    def _on_tick(self) -> None:
        now = time.monotonic()
        # 保留最近 10 秒視窗事件
        cutoff = now - 10.0
        while self._events and self._events[0][0] < cutoff:
            self._events.popleft()

        n_10s = len(self._events)
        has_view = self._has_visible_view()
        want_iv = 110 if (has_view or n_10s > 0 or self._pulse_impulse >= 0.005) else 350
        if self._tick_timer.interval() != want_iv:
            self._tick_timer.setInterval(want_iv)
        if not has_view and n_10s == 0 and self._pulse_impulse < 0.005 and self.rate_per_min == 0.0:
            return

        bpm = n_10s * 6.0
        self.rate_per_min = bpm
        if bpm > self.peak_rate_per_min:
            self.peak_rate_per_min = bpm

        # 計算主導情緒氣象
        mood_scores: Dict[str, float] = {}
        for _t, m_key, w in self._events:
            if m_key != "calm":
                mood_scores[m_key] = mood_scores.get(m_key, 0.0) + w

        if n_10s == 0:
            self.current_mood_key = "calm"
            self.current_weather_name = "平靜微風"
            self.current_mood_color = "#6b7c8f"
        elif mood_scores:
            top_m = max(mood_scores.items(), key=lambda kv: kv[1])[0]
            self.current_mood_key = top_m
            for m_key, m_lbl, m_col, _pat in _MOOD_RULES:
                if m_key == top_m:
                    self.current_weather_name = m_lbl
                    self.current_mood_color = m_col
                    break
        else:
            self.current_mood_key = "active"
            self.current_weather_name = "熱絡晴空" if n_10s >= 6 else "微風閒聊"
            self.current_mood_color = "#4c7d8a"

        # 推進心電圖波形（自然心跳基底 + 即時語速脈衝）
        base_level = min(0.92, (n_10s / 24.0) ** 0.85)
        jitter = 0.035 * math.sin(now * 6.5) + (random.uniform(-0.08, 0.14) * min(1.0, n_10s / 8.0))
        val = max(0.03, min(1.0, base_level * 0.72 + self._pulse_impulse * 0.65 + jitter))
        self._pulse_impulse *= 0.72
        self.wave_points.append(val)

        # 自動峰值精華標記
        c = self.cfg()
        thresh = max(4, int(c.get("peak_threshold_10s", 12) or 12))
        cooldown = max(8, int(c.get("cooldown_sec", 25) or 25))
        if c.get("auto_bookmark", True) and n_10s >= thresh and (now - self._last_bookmark_mono) >= cooldown:
            self._last_bookmark_mono = now
            self.last_bookmark_flash_mono = now
            bm = {
                "vod_str": _format_vod_seconds(now - self.stream_start_mono),
                "clock_str": datetime.now().strftime("%H:%M:%S"),
                "label": f"{self.current_weather_name}峰值（{n_10s} 則/10秒）",
                "mood": self.current_mood_key,
                "rate_bpm": int(round(bpm)),
                "manual": False,
            }
            self.bookmarks.insert(0, bm)
            if len(self.bookmarks) > 80:
                self.bookmarks = self.bookmarks[:80]
            self.bookmarks_changed.emit()

        self.updated.emit()

    def shutdown(self) -> None:
        self._tick_timer.stop()


class OBSVibeSeismographWindow(QWidget):
    """藝廊極簡情緒心電圖 OBS 透明懸浮窗。"""

    def __init__(self, main_app, engine: VibeSeismographEngine):
        super().__init__()
        self.main_app = main_app
        self.engine = engine
        self._drag_pos: Optional[QPoint] = None

        self.setWindowTitle("[OBS 畫面] 直播情緒心電圖")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.resize(390, 152)
        self.setMinimumSize(300, 124)

        self.engine.updated.connect(self.update)
        self.engine.config_changed.connect(self.update)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)

        w, h = float(self.width()), float(self.height())
        c = self.engine.cfg()
        bg_hex = str(c.get("bg_color") or "#f2f1ef")
        bd_hex = str(c.get("border_color") or "#c2bfba")
        acc_hex = str(c.get("accent_color") or "#1c1d20")
        ink_c = QColor(str(c.get("text_color") or "#18181b"))
        mut_c = QColor(str(c.get("muted_color") or "#7a7772"))
        is_dark = QColor(bg_hex).lightness() < 128
        if (not is_dark and ink_c.lightness() > 165) or (is_dark and ink_c.lightness() < 90):
            ink_c = QColor("#f2efe8") if is_dark else QColor("#18181b")
        bg_alpha = int(round(max(15, min(100, int(c.get("bg_opacity", 94) or 94))) * 2.55))

        card_rect = QRectF(8.0, 8.0, w - 16.0, h - 16.0)
        draw_jp_card_frame(
            p,
            card_rect,
            frame_style=str(c.get("frame_style") or "ed_gallery"),
            bg_color=bg_hex,
            bg_alpha=bg_alpha,
            border_color=bd_hex,
            border_width=1.0,
            corner_radius=0.0,
            accent_color=acc_hex,
            title_tag="VIBE METER",
            compact=True,
        )

        fam = str(c.get("font_family") or resolve_bundled_default_font())
        mood_col = QColor(self.engine.current_mood_color or str(c.get("wave_color") or "#9c4b40"))
        if is_dark and mood_col.lightness() < 115:
            mood_col = mood_col.lighter(135)

        # 頂列：情緒氣象＋即時語速
        lx = card_rect.x() + 16.0
        rx = card_rect.right() - 16.0
        top_y = card_rect.y() + 20.0

        p.setPen(Qt.NoPen)
        p.setBrush(mood_col)
        p.drawEllipse(QPointF(lx + 4.0, top_y + 11.0), 4.0, 4.0)

        f_title = QFont(fam, 12, QFont.Bold)
        p.setFont(f_title)
        p.setPen(ink_c)
        p.drawText(QRectF(lx + 14.0, top_y, 170.0, 22.0), Qt.AlignLeft | Qt.AlignVCenter, self.engine.current_weather_name)

        f_stat = QFont(fam, 10, QFont.Bold)
        p.setFont(f_stat)
        p.setPen(mood_col)
        bpm_txt = f"{int(round(self.engine.rate_per_min))} 則/分"
        p.drawText(QRectF(lx + 140.0, top_y, rx - lx - 140.0, 22.0), Qt.AlignRight | Qt.AlignVCenter, bpm_txt)

        # 中央精密心電圖紙帶
        wave_rect = QRectF(lx, top_y + 28.0, rx - lx, max(36.0, card_rect.bottom() - top_y - 54.0))
        grid_c = QColor(255, 255, 255, 18) if is_dark else QColor(24, 24, 27, 16)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(grid_c, 0.8))
        for k in range(1, 4):
            gy = wave_rect.y() + wave_rect.height() * (k / 4.0)
            p.drawLine(QPointF(wave_rect.left(), gy), QPointF(wave_rect.right(), gy))
        p.drawRect(wave_rect)

        pts = list(self.engine.wave_points)
        if len(pts) >= 2:
            line_path = QPainterPath()
            fill_path = QPainterPath()
            step_x = wave_rect.width() / float(len(pts) - 1)
            base_y = wave_rect.bottom() - 2.0
            usable_h = max(10.0, wave_rect.height() - 8.0)

            for i, v in enumerate(pts):
                px = wave_rect.left() + i * step_x
                py = base_y - v * usable_h
                if i == 0:
                    line_path.moveTo(px, py)
                    fill_path.moveTo(px, base_y)
                    fill_path.lineTo(px, py)
                else:
                    line_path.lineTo(px, py)
                    fill_path.lineTo(px, py)
            fill_path.lineTo(wave_rect.right(), base_y)
            fill_path.closeSubpath()

            wash = QLinearGradient(wave_rect.topLeft(), wave_rect.bottomLeft())
            wash.setColorAt(0.0, QColor(mood_col.red(), mood_col.green(), mood_col.blue(), 68))
            wash.setColorAt(1.0, QColor(mood_col.red(), mood_col.green(), mood_col.blue(), 4))
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(wash))
            p.drawPath(fill_path)

            pen_w = QPen(mood_col, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            p.setPen(pen_w)
            p.setBrush(Qt.NoBrush)
            p.drawPath(line_path)

            # 右端活躍筆尖圓點
            tip_y = base_y - pts[-1] * usable_h
            p.setPen(Qt.NoPen)
            p.setBrush(mood_col)
            p.drawEllipse(QPointF(wave_rect.right(), tip_y), 3.0, 3.0)

        # 底部微資訊列（峰值 ＋ 最新精華標記提示）
        foot_y = card_rect.bottom() - 21.0
        p.setFont(QFont(fam, 8))
        flash_age = time.monotonic() - self.engine.last_bookmark_flash_mono
        if flash_age < 4.5 and self.engine.bookmarks:
            p.setPen(mood_col)
            latest = self.engine.bookmarks[0]
            p.drawText(QRectF(lx, foot_y, rx - lx, 16.0), Qt.AlignLeft | Qt.AlignVCenter, f"★ 已自動標記精華 [{latest['vod_str']}]")
        else:
            p.setPen(mut_c)
            p.drawText(QRectF(lx, foot_y, (rx - lx) * 0.55, 16.0), Qt.AlignLeft | Qt.AlignVCenter, f"PEAK {int(round(self.engine.peak_rate_per_min))} 則/分")
            p.drawText(QRectF(lx, foot_y, rx - lx, 16.0), Qt.AlignRight | Qt.AlignVCenter, f"精華書籤 {len(self.engine.bookmarks)} 筆")
        p.end()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._drag_pos = event.globalPos() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_pos is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPos() - self._drag_pos)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self._drag_pos = None

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        act_laugh = menu.addAction("模擬「爆笑雷陣雨」暴衝")
        act_hype = menu.addAction("模擬「神回極光」暴衝")
        act_mark = menu.addAction("手動標記此刻為精華")
        menu.addSeparator()
        act_close = menu.addAction("關閉情緒心電圖浮窗")
        chosen = menu.exec_(event.globalPos())
        if chosen == act_laugh:
            self.engine.inject_test_burst("laugh")
        elif chosen == act_hype:
            self.engine.inject_test_burst("hype")
        elif chosen == act_mark:
            self.engine.add_manual_bookmark()
        elif chosen == act_close:
            self.close()

    def closeEvent(self, event) -> None:
        if self.main_app and hasattr(self.main_app, "on_vibe_obs_closed"):
            self.main_app.on_vibe_obs_closed()
        super().closeEvent(event)


class VibeSeismographDialog(QDialog):
    """直播情緒心電圖＆精華剪輯時間軸管理視窗。"""

    def __init__(self, main_app, engine: VibeSeismographEngine, parent=None):
        super().__init__(parent)
        self.main_app = main_app
        self.engine = engine

        self.setWindowTitle("[設定] 直播情緒心電圖與精華時間軸")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.resize(760, 580)
        self.setMinimumSize(640, 480)
        self.setStyleSheet(MAIN_STYLESHEET)

        self._build_ui()
        self._load_cfg_to_ui()
        self._refresh_bookmarks()
        self.engine.bookmarks_changed.connect(self._refresh_bookmarks)
        self.engine.updated.connect(self._refresh_live_badge)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        # 頂部標頭
        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        ico = QLabel()
        ico.setPixmap(get_duotone_pixmap("revenue", 20, "rose"))
        tv = QVBoxLayout()
        tv.setSpacing(2)
        t = QLabel("直播情緒心電圖 · 自動精華剪輯時間軸")
        t.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {TEXT_PRIMARY};")
        self.lbl_live_status = QLabel("目前氣象：平靜微風  ·  0 則/分  ·  峰值 0 則/分")
        self.lbl_live_status.setStyleSheet(f"font-size: 12px; color: {TEXT_SUB};")
        tv.addWidget(t)
        tv.addWidget(self.lbl_live_status)

        self.btn_obs_toggle = QPushButton(" 開啟 OBS 心電圖")
        self.btn_obs_toggle.setIcon(get_duotone_icon("play", 14, "green"))
        self.btn_obs_toggle.setFixedHeight(34)
        self.btn_obs_toggle.setCursor(Qt.PointingHandCursor)
        self.btn_obs_toggle.setStyleSheet(SUCCESS_BTN_STYLE)
        self.btn_obs_toggle.clicked.connect(self._toggle_obs)

        hdr.addWidget(ico)
        hdr.addLayout(tv, 1)
        hdr.addWidget(self.btn_obs_toggle)
        root.addLayout(hdr)

        # 操作測試列
        ctrl_card = make_card_frame()
        cv = QVBoxLayout(ctrl_card)
        cv.setContentsMargins(14, 12, 14, 12)
        cv.setSpacing(9)

        row1 = QHBoxLayout()
        row1.setSpacing(8)
        btn_mark = QPushButton(" 手動標記此刻精華")
        btn_mark.setIcon(get_duotone_icon("sparkle", 14, "amber"))
        btn_mark.setFixedHeight(32)
        btn_mark.setCursor(Qt.PointingHandCursor)
        btn_mark.setStyleSheet(AMBER_BTN_STYLE)
        btn_mark.clicked.connect(self._manual_mark)

        btn_test_laugh = QPushButton(" 模擬爆笑暴衝")
        btn_test_laugh.setIcon(get_duotone_icon("play", 13, "rose"))
        btn_test_laugh.setFixedHeight(32)
        btn_test_laugh.setCursor(Qt.PointingHandCursor)
        btn_test_laugh.clicked.connect(lambda: self.engine.inject_test_burst("laugh"))

        btn_test_hype = QPushButton(" 模擬神回暴衝")
        btn_test_hype.setIcon(get_duotone_icon("sparkle", 13, "blue"))
        btn_test_hype.setFixedHeight(32)
        btn_test_hype.setCursor(Qt.PointingHandCursor)
        btn_test_hype.clicked.connect(lambda: self.engine.inject_test_burst("hype"))

        btn_reset_clk = QPushButton(" 重設 00:00:00 計時")
        btn_reset_clk.setIcon(get_duotone_icon("refresh", 13, "slate"))
        btn_reset_clk.setFixedHeight(32)
        btn_reset_clk.setCursor(Qt.PointingHandCursor)
        btn_reset_clk.clicked.connect(self._reset_clock)

        row1.addWidget(btn_mark)
        row1.addWidget(btn_test_laugh)
        row1.addWidget(btn_test_hype)
        row1.addStretch()
        row1.addWidget(btn_reset_clk)
        cv.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(10)
        self.chk_auto_bm = QCheckBox("自動標記聊天室峰值")
        self.chk_auto_bm.stateChanged.connect(self._on_cfg_ui_changed)
        self.spn_thresh = QSpinBox()
        self.spn_thresh.setRange(4, 120)
        self.spn_thresh.setSuffix(" 則/10秒")
        self.spn_thresh.setFixedSize(112, 28)
        self.spn_thresh.valueChanged.connect(self._on_cfg_ui_changed)

        self.cmb_frame = QComboBox()
        self.cmb_frame.setFixedHeight(28)
        for code, lbl in FRAME_STYLE_OPTIONS:
            self.cmb_frame.addItem(lbl, code)
        self.cmb_frame.currentIndexChanged.connect(self._on_cfg_ui_changed)
        attach_frame_style_hover_preview(self.cmb_frame, get_colors_fn=self.engine.cfg)

        row2.addWidget(self.chk_auto_bm)
        row2.addWidget(QLabel("觸發門檻："))
        row2.addWidget(self.spn_thresh)
        row2.addWidget(QLabel("展框版型："))
        row2.addWidget(self.cmb_frame, 1)
        cv.addLayout(row2)
        root.addWidget(ctrl_card)

        # 精華書籤清單
        bm_card = make_card_frame()
        bv = QVBoxLayout(bm_card)
        bv.setContentsMargins(14, 12, 14, 12)
        bv.setSpacing(8)
        lbl_b = QLabel("本場精華剪輯時間軸（可直接貼至 YouTube 資訊欄或剪片軟體標記）")
        lbl_b.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {TEXT_PRIMARY};")
        bv.addWidget(lbl_b)

        self.bm_list = QListWidget()
        self.bm_list.setStyleSheet(
            f"QListWidget {{ background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; padding: 6px; font-size: 13px; }}"
        )
        bv.addWidget(self.bm_list, 1)

        b_row = QHBoxLayout()
        b_row.setSpacing(8)
        btn_copy = QPushButton(" 一鍵複製 YouTube 精華時間軸")
        btn_copy.setIcon(get_duotone_icon("copy", 14, "blue"))
        btn_copy.setFixedHeight(34)
        btn_copy.setCursor(Qt.PointingHandCursor)
        btn_copy.setStyleSheet(PRIMARY_BTN_STYLE)
        btn_copy.clicked.connect(self._copy_timeline)

        btn_clr = QPushButton(" 清空書籤")
        btn_clr.setIcon(get_duotone_icon("trash", 14, "rose"))
        btn_clr.setFixedHeight(34)
        btn_clr.setCursor(Qt.PointingHandCursor)
        btn_clr.clicked.connect(self.engine.clear_bookmarks)

        b_row.addWidget(btn_copy)
        b_row.addStretch()
        b_row.addWidget(btn_clr)
        bv.addLayout(b_row)
        root.addWidget(bm_card, 1)

    def update_obs_btn_state(self, is_open: bool) -> None:
        if is_open:
            self.btn_obs_toggle.setText(" 關閉 OBS 心電圖")
            self.btn_obs_toggle.setIcon(get_duotone_icon("stop", 14, "rose"))
            self.btn_obs_toggle.setProperty("_ytsc_dark_qss", STOP_BTN_STYLE)
            self.btn_obs_toggle.setStyleSheet(remap_stylesheet_for_theme(STOP_BTN_STYLE))
        else:
            self.btn_obs_toggle.setText(" 開啟 OBS 心電圖")
            self.btn_obs_toggle.setIcon(get_duotone_icon("play", 14, "green"))
            self.btn_obs_toggle.setProperty("_ytsc_dark_qss", SUCCESS_BTN_STYLE)
            self.btn_obs_toggle.setStyleSheet(remap_stylesheet_for_theme(SUCCESS_BTN_STYLE))

    def _toggle_obs(self) -> None:
        if self.main_app and hasattr(self.main_app, "toggle_vibe_obs"):
            self.main_app.toggle_vibe_obs()

    def _load_cfg_to_ui(self) -> None:
        c = self.engine.cfg()
        self._loading = True
        try:
            self.chk_auto_bm.setChecked(bool(c.get("auto_bookmark", True)))
            self.spn_thresh.setValue(int(c.get("peak_threshold_10s", 12) or 12))
            fi = self.cmb_frame.findData(str(c.get("frame_style") or "ed_gallery"))
            if fi >= 0:
                self.cmb_frame.setCurrentIndex(fi)
        finally:
            self._loading = False

    def _on_cfg_ui_changed(self, *_args) -> None:
        if getattr(self, "_loading", False):
            return
        c = self.engine.cfg()
        c["auto_bookmark"] = bool(self.chk_auto_bm.isChecked())
        c["peak_threshold_10s"] = int(self.spn_thresh.value())
        c["frame_style"] = str(self.cmb_frame.currentData() or "ed_gallery")
        self.engine.save()

    def _manual_mark(self) -> None:
        note, ok = QInputDialog.getText(self, "手動標記精華時刻", "輸入簡短備註（可留空）：")
        if ok:
            self.engine.add_manual_bookmark(note)

    def _reset_clock(self) -> None:
        self.engine.reset_stream_clock()
        if self.main_app and hasattr(self.main_app, "show_toast"):
            self.main_app.show_toast("已重設 VOD 精華計時起點為 00:00:00")

    def _refresh_live_badge(self) -> None:
        self.lbl_live_status.setText(
            f"目前氣象：{self.engine.current_weather_name}  ·  "
            f"{int(round(self.engine.rate_per_min))} 則/分  ·  "
            f"本場峰值 {int(round(self.engine.peak_rate_per_min))} 則/分"
        )

    def _refresh_bookmarks(self) -> None:
        self.bm_list.clear()
        for b in self.engine.bookmarks:
            tag = "★ 手動" if b.get("manual") else "✦ 自動"
            self.bm_list.addItem(f"[{b['vod_str']}]  ({b['clock_str']})  {tag} · {b['label']}")

    def _copy_timeline(self) -> None:
        txt = self.engine.export_youtube_timeline()
        if not txt:
            if self.main_app and hasattr(self.main_app, "show_toast"):
                self.main_app.show_toast("目前尚無精華書籤（可按「模擬爆笑暴衝」試用）")
            return
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(txt)
        if self.main_app and hasattr(self.main_app, "show_toast"):
            self.main_app.show_toast(f"已複製 {len(self.engine.bookmarks)} 筆 YouTube 精華時間軸！")
