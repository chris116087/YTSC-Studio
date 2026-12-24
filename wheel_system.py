"""
直播互動幸運轉盤與 SC 扭蛋系統（高質感立體金屬轉盤 ＋ 物理合成音效 ＋ 手遊級 3D 翻牌十連抽）：
1. _WheelSoundFX          — 物理建模木質指針答答聲（4 種自然音色微變）、絲滑翻牌與 SSR 豎琴滑音、立體聲殘響慶祝和弦
2. WheelEngine            — 多組轉盤方案、自訂佔比／名稱／顏色、不放回抽獎與一鍵復原、SSR/SR/R 三階稀有度、斗內動畫播畢自動延遲觸發
3. OBSWheelOverlayWindow  — 獨立透明 OBS 浮窗：
                            • 單抽：立體香檳金屬外框＋24 顆跑馬燈泡＋扇形漸層光澤＋邊界撥柱＋紙花星芒粒子＋流光大獎卡
                            • 多連抽：召喚光柱預告 → 真 3D 水平翻牌＋光爆特效＋SSR 慢拍金光粒子＋底部彩色膠囊彙整統計
4. WheelManagerDialog     — 方案切換、選項／佔比／顏色編輯表、1/5/10/自訂連抽、SC 連動設定與中獎紀錄
"""
from collections import Counter
import copy
from datetime import datetime
import math
import os
import random
import threading
import time
from typing import Dict, List, Optional, Tuple

import numpy as np
from PyQt5.QtCore import QObject, QPoint, QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontDatabase,
    QFontMetrics,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QListWidget,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from config import ICON_FILE
from icons import get_duotone_icon, get_duotone_pixmap, make_swatch_icon
from preset_styles import (
    FRAME_STYLE_OPTIONS,
    attach_combo_hover_preview,
    attach_frame_style_hover_preview,
    draw_jp_card_frame,
    resolve_bundled_default_font,
)
from theme import (
    ACCENT_CYAN,
    ACCENT_YELLOW,
    AMBER_BTN_STYLE,
    BG_CRUST,
    BG_ELEVATED,
    BG_MANTLE,
    BORDER_SUBTLE,
    DANGER_BTN_STYLE,
    MAIN_STYLESHEET,
    PRIMARY_BTN_STYLE,
    PURPLE_BTN_STYLE,
    STOP_BTN_STYLE,
    SUB_TAB_STYLE,
    SUCCESS_BTN_STYLE,
    TEXT_PRIMARY,
    make_card_frame,
    remap_stylesheet_for_theme,
)
from utils import format_display_name

try:
    import sounddevice as sd
except Exception:
    sd = None


WHEEL_PALETTE_THEMES: Dict[str, List[str]] = {
    "莫蘭迪藝廊": ["#4f6078", "#5f8578", "#7e6b94", "#a86b78", "#c29b59", "#4f7c87", "#7c6d63", "#5f7096"],
    "柔霧馬卡龍": ["#7998b8", "#7fb398", "#b38db3", "#d48d85", "#d9b468", "#73b2b8", "#9f95c9", "#cf8fa3"],
    "高飽和派對": ["#446fc4", "#369c73", "#8e52c2", "#cf596a", "#db9b2e", "#2b9bb3", "#d46e37", "#6157c7"],
}


def _default_wheel_presets() -> List[dict]:
    return [
        {
            "name": "扭蛋抽獎轉盤",
            "remove_on_win": False,
            "items": [
                {"name": "再接再厲（安慰獎）", "weight": 45.0, "color": "#4b586e"},
                {"name": "指定唱一首歌", "weight": 25.0, "color": "#507a8c"},
                {"name": "專屬語音感謝", "weight": 15.0, "color": "#5f8c78"},
                {"name": "手繪小頭貼", "weight": 10.0, "color": "#826b9c"},
                {"name": "SSR 超級大獎", "weight": 5.0, "color": "#c99c4d"},
            ],
            "removed_items": [],
        },
        {
            "name": "趣味懲罰轉盤",
            "remove_on_win": True,
            "items": [
                {"name": "學貓叫三聲", "weight": 20.0, "color": "#a86b78"},
                {"name": "台語唸留言 3 分鐘", "weight": 20.0, "color": "#597599"},
                {"name": "高八度唱副歌", "weight": 20.0, "color": "#5f8c78"},
                {"name": "花式誇獎聊天室 30 秒", "weight": 20.0, "color": "#c29b59"},
                {"name": "即興清唱一段", "weight": 20.0, "color": "#826b9c"},
            ],
            "removed_items": [],
        },
        {
            "name": "歌回隨機主題轉盤",
            "remove_on_win": False,
            "items": [
                {"name": "抒情慢歌", "weight": 30.0, "color": "#597599"},
                {"name": "日文動漫熱血", "weight": 25.0, "color": "#a86b78"},
                {"name": "輕快華語流行", "weight": 25.0, "color": "#5f8c78"},
                {"name": "觀眾點歌免排隊", "weight": 20.0, "color": "#c29b59"},
            ],
            "removed_items": [],
        },
    ]


def get_wheel_cfg(main_app) -> dict:
    """從 active profile 讀取或初始化幸運轉盤設定。"""
    prof = main_app.get_active_profile() if main_app and hasattr(main_app, "get_active_profile") else {}
    cfg = prof.setdefault("wheel_cfg", {})
    defaults = {
        "active_preset_idx": 0,
        "presets": _default_wheel_presets(),
        "spin_duration_sec": 5.0,
        "result_hold_sec": 5.5,
        "auto_hide_idle": True,
        "sound_enabled": True,
        "sound_volume": 65,
        "sc_enabled": False,
        "sc_unit_twd": 150,
        "sc_max_spins": 10,
        "sc_auto_open_obs": False,
        "wheel_size": 450,
        "font_family": resolve_bundled_default_font(),
        # 藝廊畫冊統一外框色票（與 SC 卡片、聊天室、進度條、簽到完全同源）
        "frame_style": "ed_gallery",
        "bg_color": "#f2f1ef",
        "border_color": "#c2bfba",
        "accent_color": "#1c1d20",
        "text_color": "#18181b",
        "muted_color": "#7a7772",
        "rim_color": "#c2bfba",
        "pointer_color": "#b58d52",
        "center_bg": "#1c1d20",
    }
    for k, v in defaults.items():
        if k not in cfg:
            cfg[k] = copy.deepcopy(v)
    if not isinstance(cfg.get("presets"), list) or not cfg["presets"]:
        cfg["presets"] = _default_wheel_presets()
    idx = int(cfg.get("active_preset_idx", 0) or 0)
    cfg["active_preset_idx"] = max(0, min(len(cfg["presets"]) - 1, idx))
    return cfg


def _draw_four_point_star(p: QPainter, cx: float, cy: float, r_outer: float, color: QColor, rot_deg: float = 0.0) -> None:
    """繪製高質感四芒星光點。"""
    p.save()
    p.translate(cx, cy)
    if abs(rot_deg) > 0.1:
        p.rotate(rot_deg)
    r_in = r_outer * 0.28
    path = QPainterPath()
    for i in range(8):
        ang = math.radians(i * 45.0)
        r = r_outer if (i % 2 == 0) else r_in
        pt = QPointF(r * math.cos(ang), r * math.sin(ang))
        if i == 0:
            path.moveTo(pt)
        else:
            path.lineTo(pt)
    path.closeSubpath()
    p.setPen(Qt.NoPen)
    p.setBrush(color)
    p.drawPath(path)
    p.restore()


# ==========================================
# 高質感立體聲物理合成音效器（木質答答聲 / 召喚光柱 / 翻牌 / SSR 豎琴殘響和弦）
# ==========================================
class _WheelSoundFX:
    """零外部檔案：以物理建模＋柔霧立體聲空間殘響即時合成高品質實況音效。"""

    SR = 44100

    def __init__(self):
        self._lock = threading.Lock()
        self._active_clips: List[Tuple[np.ndarray, int, float]] = []
        self._stream = None
        self._tick_idx = 0
        self._rng = np.random.default_rng(42)

        self._tick_variants = [self._synth_wood_tick(1.0 + d) for d in (-0.035, 0.0, 0.03, -0.015)]
        self._summon_std = self._synth_summon(has_ssr=False)
        self._summon_ssr = self._synth_summon(has_ssr=True)
        self._flip_r = self._synth_flip("R")
        self._flip_sr = self._synth_flip("SR")
        self._flip_ssr = self._synth_flip("SSR")
        self._win_std = self._synth_win(rare=False)
        self._win_rare = self._synth_win(rare=True)

    @classmethod
    def _stereo_hall_reverb(cls, sig_l: np.ndarray, sig_r: np.ndarray, wet: float = 0.28) -> np.ndarray:
        """輕量多抽頭立體聲空間殘響，消除乾澀電子蜂鳴感。"""
        pad = int(cls.SR * 0.48)
        n = len(sig_l) + pad
        out_l = np.zeros(n, dtype=np.float32)
        out_r = np.zeros(n, dtype=np.float32)
        out_l[: len(sig_l)] = sig_l
        out_r[: len(sig_r)] = sig_r

        taps_l = [(0.023, 0.34), (0.047, 0.25), (0.083, 0.19), (0.137, 0.13), (0.211, 0.08), (0.310, 0.045)]
        taps_r = [(0.029, 0.34), (0.053, 0.25), (0.097, 0.18), (0.151, 0.12), (0.229, 0.075), (0.337, 0.04)]
        for delay_s, gain in taps_l:
            d = int(delay_s * cls.SR)
            if d < n:
                end = min(n, d + len(sig_l))
                out_l[d:end] += sig_l[: end - d] * (gain * wet)
                out_r[d:end] += sig_l[: end - d] * (gain * wet * 0.35)
        for delay_s, gain in taps_r:
            d = int(delay_s * cls.SR)
            if d < n:
                end = min(n, d + len(sig_r))
                out_r[d:end] += sig_r[: end - d] * (gain * wet)
                out_l[d:end] += sig_r[: end - d] * (gain * wet * 0.35)

        # 柔和低通柔化高頻毛刺
        kernel = np.array([0.15, 0.70, 0.15], dtype=np.float32)
        out_l = np.convolve(out_l, kernel, mode="same")
        out_r = np.convolve(out_r, kernel, mode="same")
        peak = float(max(np.max(np.abs(out_l)), np.max(np.abs(out_r)), 1e-5))
        if peak > 0.92:
            scale = 0.92 / peak
            out_l *= scale
            out_r *= scale
        return np.ascontiguousarray(np.column_stack((out_l, out_r)), dtype=np.float32)

    @classmethod
    def _warm_bell_note(cls, dur_s: float, hz: float, amp: float = 0.22, decay: float = 4.6) -> Tuple[np.ndarray, np.ndarray]:
        """柔和音樂盒／豎琴泛音合成（帶左右微小失諧立體聲寬度與圓潤起音）。"""
        n = int(cls.SR * dur_s)
        t = np.arange(n, dtype=np.float32) / float(cls.SR)
        attack = 1.0 - np.exp(-t * 280.0)
        env1 = np.exp(-t * decay) * attack
        env2 = np.exp(-t * (decay * 1.85)) * attack
        env3 = np.exp(-t * (decay * 3.1)) * attack

        # L/R 微幅失諧創造溫暖立體聲包圍感
        l_sig = amp * (
            0.68 * np.sin(2.0 * np.pi * hz * t) * env1
            + 0.22 * np.sin(2.0 * np.pi * (hz * 2.0015) * t) * env2
            + 0.08 * np.sin(2.0 * np.pi * (hz * 3.0) * t) * env3
            + 0.04 * np.sin(2.0 * np.pi * (hz * 0.5) * t) * np.exp(-t * (decay * 0.8)) * attack
        )
        r_sig = amp * (
            0.68 * np.sin(2.0 * np.pi * (hz * 1.0012) * t) * env1
            + 0.22 * np.sin(2.0 * np.pi * (hz * 1.9985) * t) * env2
            + 0.08 * np.sin(2.0 * np.pi * (hz * 3.002) * t) * env3
            + 0.04 * np.sin(2.0 * np.pi * (hz * 0.5) * t) * np.exp(-t * (decay * 0.8)) * attack
        )
        return l_sig.astype(np.float32), r_sig.astype(np.float32)

    def _synth_wood_tick(self, pitch_mul: float = 1.0) -> np.ndarray:
        """物理建模木質／壓克力轉盤撥柱清脆答答聲（極短噪音衝擊＋雙共振腔木體，絕不刺耳）。"""
        n = int(self.SR * 0.036)
        t = np.arange(n, dtype=np.float32) / float(self.SR)
        # 1) 撥片撞擊瞬間微小木質噪音衝擊 (1.8ms)
        noise = self._rng.normal(0.0, 1.0, n).astype(np.float32)
        noise_env = np.exp(-t * 950.0)
        tap = np.convolve(noise * noise_env, np.array([0.25, 0.5, 0.25], dtype=np.float32), mode="same") * 0.22
        # 2) 溫暖木頭共鳴腔 (760Hz + 1880Hz)
        f1 = 760.0 * pitch_mul
        f2 = 1880.0 * pitch_mul
        body = (
            0.46 * np.sin(2.0 * np.pi * f1 * t) * np.exp(-t * 145.0)
            + 0.24 * np.sin(2.0 * np.pi * f2 * t) * np.exp(-t * 240.0)
        ) * (1.0 - np.exp(-t * 2800.0))
        sig = np.clip(tap + body, -0.85, 0.85).astype(np.float32)
        return np.ascontiguousarray(np.column_stack((sig, sig * 0.96)), dtype=np.float32)

    def _synth_summon(self, has_ssr: bool = False) -> np.ndarray:
        """十連抽召喚開啟前的柔和光柱上升音（含 SSR 時多一絲金色高音閃爍）。"""
        dur = 0.52
        n = int(self.SR * dur)
        t = np.arange(n, dtype=np.float32) / float(self.SR)
        sw_l = np.zeros(n, dtype=np.float32)
        sw_r = np.zeros(n, dtype=np.float32)
        notes = [392.0, 493.88, 587.33, 783.99, 987.77] if has_ssr else [329.63, 392.0, 493.88, 659.25]
        for idx, hz in enumerate(notes):
            st = int(idx * 0.065 * self.SR)
            rem = n - st
            if rem <= 10:
                continue
            nl, nr = self._warm_bell_note(rem / float(self.SR), hz, amp=0.14, decay=4.5)
            sw_l[st : st + len(nl)] += nl
            sw_r[st : st + len(nr)] += nr
        # 絲滑空氣上升呼嘯
        whoosh_n = self._rng.normal(0.0, 1.0, n).astype(np.float32)
        # 簡單一階平滑濾成柔霧氣流
        whoosh_f = np.convolve(whoosh_n, np.ones(11, dtype=np.float32) / 11.0, mode="same")
        w_env = np.sin(np.pi * (t / dur)) ** 2 * 0.08
        sw_l += whoosh_f * w_env
        sw_r += whoosh_f * w_env
        return self._stereo_hall_reverb(sw_l, sw_r, wet=0.35)

    def _synth_flip(self, tier: str = "R") -> np.ndarray:
        if tier == "SSR":
            dur = 0.95
            n = int(self.SR * dur)
            t = np.arange(n, dtype=np.float32) / float(self.SR)
            l_out = np.zeros(n, dtype=np.float32)
            r_out = np.zeros(n, dtype=np.float32)
            # 沉穩柔和低頻衝擊 + 閃耀金色豎琴五音滑音
            sub_f = 92.0 * np.exp(-t * 8.0) + 46.0
            sub = 0.24 * np.sin(2.0 * np.pi * np.cumsum(sub_f) / float(self.SR)) * np.exp(-t * 7.5) * (1.0 - np.exp(-t * 300.0))
            l_out += sub
            r_out += sub
            for i, hz in enumerate((587.33, 739.99, 880.0, 1174.66, 1479.98, 1760.0)):
                st = int(i * 0.042 * self.SR)
                rem = n - st
                if rem <= 10:
                    continue
                nl, nr = self._warm_bell_note(rem / float(self.SR), hz, amp=0.17, decay=3.6)
                l_out[st : st + len(nl)] += nl
                r_out[st : st + len(nr)] += nr
            return self._stereo_hall_reverb(l_out, r_out, wet=0.45)

        if tier == "SR":
            dur = 0.36
            n = int(self.SR * dur)
            l1, r1 = self._warm_bell_note(dur, 783.99, amp=0.16, decay=7.5)
            l2, r2 = self._warm_bell_note(dur - 0.035, 1174.66, amp=0.14, decay=6.5)
            st = int(0.035 * self.SR)
            l1[st : st + len(l2)] += l2
            r1[st : st + len(r2)] += r2
            return self._stereo_hall_reverb(l1, r1, wet=0.30)

        # 一般 R 翻牌：柔順紙張氣流＋輕巧木琴清音
        dur = 0.19
        n = int(self.SR * dur)
        t = np.arange(n, dtype=np.float32) / float(self.SR)
        l1, r1 = self._warm_bell_note(dur, 659.25, amp=0.14, decay=12.0)
        air = np.convolve(self._rng.normal(0.0, 1.0, n).astype(np.float32), np.ones(7, dtype=np.float32) / 7.0, mode="same")
        air *= np.exp(-t * 45.0) * 0.06
        return self._stereo_hall_reverb(l1 + air, r1 + air, wet=0.20)

    def _synth_win(self, rare: bool = False) -> np.ndarray:
        """溫暖空間殘響慶祝和弦（音樂盒＋豎琴層次，絕非尖銳電子音）。"""
        dur = 1.45 if rare else 1.05
        n = int(self.SR * dur)
        l_out = np.zeros(n, dtype=np.float32)
        r_out = np.zeros(n, dtype=np.float32)
        seq = (
            [
                (0.00, 261.63, 0.14, 2.2),
                (0.00, 523.25, 0.17, 3.0),
                (0.065, 659.25, 0.17, 3.0),
                (0.130, 783.99, 0.18, 2.8),
                (0.195, 987.77, 0.17, 2.6),
                (0.265, 1046.50, 0.21, 2.3),
                (0.340, 1318.51, 0.19, 2.2),
                (0.420, 1567.98, 0.16, 2.1),
            ]
            if rare
            else [
                (0.00, 261.63, 0.12, 2.8),
                (0.00, 523.25, 0.16, 3.6),
                (0.075, 659.25, 0.17, 3.4),
                (0.150, 783.99, 0.18, 3.2),
                (0.230, 1046.50, 0.20, 2.8),
            ]
        )
        for off_s, hz, amp, dec in seq:
            st = int(off_s * self.SR)
            rem = n - st
            if rem <= 16:
                continue
            nl, nr = self._warm_bell_note(rem / float(self.SR), hz, amp=amp, decay=dec)
            l_out[st : st + len(nl)] += nl
            r_out[st : st + len(nr)] += nr
        return self._stereo_hall_reverb(l_out, r_out, wet=0.42 if rare else 0.34)

    def _ensure_stream(self) -> bool:
        if sd is None:
            return False
        if self._stream is not None:
            return True
        try:
            self._stream = sd.OutputStream(
                samplerate=self.SR,
                channels=2,
                dtype="float32",
                blocksize=1024,
                callback=self._callback,
            )
            self._stream.start()
            return True
        except Exception:
            self._stream = None
            return False

    def _callback(self, outdata, frames, _time_info, _status) -> None:
        mix = np.zeros((frames, 2), dtype=np.float32)
        with self._lock:
            alive = []
            for pcm, pos, vol in self._active_clips:
                rem = pcm.shape[0] - pos
                take = min(frames, rem)
                if take > 0:
                    mix[:take] += pcm[pos : pos + take] * vol
                new_pos = pos + take
                if new_pos < pcm.shape[0]:
                    alive.append((pcm, new_pos, vol))
            self._active_clips = alive
        np.clip(mix, -1.0, 1.0, out=mix)
        outdata[:] = mix

    def _play_clip(self, pcm: np.ndarray, volume_pct: int) -> None:
        vol = max(0.0, min(1.0, float(volume_pct) / 100.0))
        if vol <= 0.005 or not self._ensure_stream():
            return
        with self._lock:
            if len(self._active_clips) > 14:
                self._active_clips = self._active_clips[-10:]
            self._active_clips.append((pcm, 0, vol))

    def play_tick(self, volume_pct: int) -> None:
        clip = self._tick_variants[self._tick_idx % len(self._tick_variants)]
        self._tick_idx += 1
        self._play_clip(clip, volume_pct)

    def play_summon(self, volume_pct: int, has_ssr: bool = False) -> None:
        self._play_clip(self._summon_ssr if has_ssr else self._summon_std, volume_pct)

    def play_flip(self, volume_pct: int, tier: str = "R") -> None:
        clip = self._flip_ssr if tier == "SSR" else (self._flip_sr if tier == "SR" else self._flip_r)
        self._play_clip(clip, volume_pct)

    def play_win(self, volume_pct: int, rare: bool = False) -> None:
        self._play_clip(self._win_rare if rare else self._win_std, volume_pct)

    def shutdown(self) -> None:
        with self._lock:
            self._active_clips.clear()
        st = self._stream
        self._stream = None
        if st is not None:
            try:
                st.stop()
            except Exception:
                pass
            try:
                st.close()
            except Exception:
                pass


# ==========================================
# 轉盤核心引擎（多方案、佔比抽獎、不放回、斗內延遲觸發）
# ==========================================
class WheelEngine(QObject):
    """管理多組轉盤方案、權重機率抽獎、不放回項目、斗內動畫播畢延遲觸發與中獎歷史。"""

    spin_dispatched = pyqtSignal(dict)
    config_changed = pyqtSignal()
    history_changed = pyqtSignal()

    def __init__(self, main_app, parent=None):
        super().__init__(parent)
        self.main_app = main_app
        self.sound = _WheelSoundFX()
        self.history: List[dict] = []
        self._deferred_after_alert: List[dict] = []
        self._flush_timer = QTimer(self)
        self._flush_timer.setSingleShot(True)
        self._flush_timer.timeout.connect(self._flush_deferred_spins)

    def cfg(self) -> dict:
        return get_wheel_cfg(self.main_app)

    def save(self) -> None:
        if self.main_app and hasattr(self.main_app, "save_config"):
            self.main_app.save_config()
        self.config_changed.emit()

    def active_preset(self) -> dict:
        c = self.cfg()
        presets = c["presets"]
        idx = max(0, min(len(presets) - 1, int(c.get("active_preset_idx", 0) or 0)))
        c["active_preset_idx"] = idx
        pr = presets[idx]
        pr.setdefault("items", [])
        pr.setdefault("removed_items", [])
        pr.setdefault("remove_on_win", False)
        return pr

    def active_items(self) -> List[dict]:
        return [it for it in self.active_preset().get("items", []) if float(it.get("weight", 0) or 0) > 0]

    @staticmethod
    def compute_item_probs(items: List[dict]) -> List[float]:
        weights = [max(0.0, float(it.get("weight", 0) or 0)) for it in items]
        tot = sum(weights)
        if tot <= 0.0:
            return [0.0] * len(items)
        return [w * 100.0 / tot for w in weights]

    @staticmethod
    def _classify_tier(prob_pct: float, total_items: int) -> Tuple[str, bool]:
        if total_items >= 3 and prob_pct <= 12.0:
            return "SSR", True
        if total_items >= 3 and prob_pct <= 28.0:
            return "SR", False
        return "R", False

    def select_preset(self, idx: int) -> None:
        c = self.cfg()
        if 0 <= idx < len(c["presets"]):
            c["active_preset_idx"] = idx
            self.save()

    def add_preset(self, name: str) -> int:
        c = self.cfg()
        clean = (name or "").strip() or f"轉盤方案 {len(c['presets']) + 1}"
        pal = WHEEL_PALETTE_THEMES["莫蘭迪藝廊"]
        new_pr = {
            "name": clean,
            "remove_on_win": False,
            "items": [
                {"name": "選項 A", "weight": 50.0, "color": pal[0]},
                {"name": "選項 B", "weight": 30.0, "color": pal[1]},
                {"name": "選項 C（大獎）", "weight": 20.0, "color": pal[4]},
            ],
            "removed_items": [],
        }
        c["presets"].append(new_pr)
        c["active_preset_idx"] = len(c["presets"]) - 1
        self.save()
        return c["active_preset_idx"]

    def rename_active_preset(self, new_name: str) -> bool:
        clean = (new_name or "").strip()
        if not clean:
            return False
        self.active_preset()["name"] = clean
        self.save()
        return True

    def delete_active_preset(self) -> bool:
        c = self.cfg()
        if len(c["presets"]) <= 1:
            return False
        idx = int(c["active_preset_idx"])
        c["presets"].pop(idx)
        c["active_preset_idx"] = max(0, idx - 1)
        self.save()
        return True

    def restore_removed_items(self) -> int:
        pr = self.active_preset()
        rem = pr.get("removed_items") or []
        if not rem:
            return 0
        cnt = len(rem)
        pr["items"].extend(rem)
        pr["removed_items"] = []
        self.save()
        return cnt

    def draw_results(self, count: int) -> Tuple[List[dict], List[dict]]:
        """
        依權重抽出 count 筆結果，回傳 (items_snapshot_before_draw, drawn_results)。
        若啟用「抽中後不放回」，自動將抽中格移入 removed_items 並保存。
        """
        pr = self.active_preset()
        pool = [it for it in pr.get("items", []) if float(it.get("weight", 0) or 0) > 0]
        if not pool:
            return [], []

        snapshot = copy.deepcopy(pool)
        remove_on_win = bool(pr.get("remove_on_win", False))
        n = max(1, min(30, int(count or 1)))
        results: List[dict] = []

        if not remove_on_win:
            probs = self.compute_item_probs(pool)
            weights = [float(it.get("weight", 1.0)) for it in pool]
            indices = random.choices(range(len(pool)), weights=weights, k=n)
            for idx in indices:
                it = pool[idx]
                p_pct = probs[idx]
                tier, is_rare = self._classify_tier(p_pct, len(pool))
                results.append({
                    "index": idx,
                    "name": str(it.get("name") or "未命名"),
                    "color": str(it.get("color") or "#648394"),
                    "prob_pct": round(p_pct, 1),
                    "tier": tier,
                    "is_rare": is_rare,
                })
        else:
            working = list(enumerate(pool))
            removed_indices = set()
            for _ in range(min(n, len(working))):
                cur_items = [x[1] for x in working]
                probs = self.compute_item_probs(cur_items)
                weights = [float(it.get("weight", 1.0)) for it in cur_items]
                pick_pos = random.choices(range(len(working)), weights=weights, k=1)[0]
                orig_idx, it = working.pop(pick_pos)
                removed_indices.add(orig_idx)
                p_pct = probs[pick_pos]
                tier, is_rare = self._classify_tier(p_pct, len(snapshot))
                results.append({
                    "index": orig_idx,
                    "name": str(it.get("name") or "未命名"),
                    "color": str(it.get("color") or "#648394"),
                    "prob_pct": round(p_pct, 1),
                    "tier": tier,
                    "is_rare": is_rare,
                })
            kept = []
            removed_list = pr.setdefault("removed_items", [])
            valid_counter = 0
            for raw_it in pr["items"]:
                if float(raw_it.get("weight", 0) or 0) > 0:
                    if valid_counter in removed_indices:
                        removed_list.append(raw_it)
                    else:
                        kept.append(raw_it)
                    valid_counter += 1
                else:
                    kept.append(raw_it)
            pr["items"] = kept
            self.save()

        return snapshot, results

    def request_spin(
        self,
        count: int = 1,
        trigger_by: str = "",
        trigger_amount: str = "",
        wait_for_alert: bool = False,
    ) -> Optional[dict]:
        req = {
            "count": max(1, min(30, int(count or 1))),
            "trigger_by": (trigger_by or "").strip(),
            "trigger_amount": (trigger_amount or "").strip(),
        }
        if wait_for_alert:
            self._deferred_after_alert.append(req)
            return None
        return self._execute_spin_request(req)

    def handle_donation_card(self, card: dict, wait_for_alert: bool = False) -> int:
        c = self.cfg()
        if not c.get("sc_enabled", False):
            return 0
        unit = max(1, int(c.get("sc_unit_twd", 150) or 150))
        max_sp = max(1, min(30, int(c.get("sc_max_spins", 10) or 10)))
        twd = float(card.get("est_twd", 0) or 0)
        spins = min(max_sp, int(twd // unit))
        if spins <= 0:
            return 0
        donor = format_display_name(str(card.get("name") or "贊助觀眾"))
        amt = str(card.get("raw_amount_str") or f"NT${int(twd)}")
        self.request_spin(count=spins, trigger_by=donor, trigger_amount=amt, wait_for_alert=wait_for_alert)
        return spins

    def notify_alerts_finished(self) -> None:
        if not self._deferred_after_alert:
            return
        self._flush_timer.start(350)

    def _flush_deferred_spins(self) -> None:
        if not self._deferred_after_alert:
            return
        pending = list(self._deferred_after_alert)
        self._deferred_after_alert.clear()
        for req in pending:
            self._execute_spin_request(req)

    def _execute_spin_request(self, req: dict) -> Optional[dict]:
        snapshot, results = self.draw_results(req["count"])
        if not results:
            if self.main_app and hasattr(self.main_app, "show_toast"):
                self.main_app.show_toast("目前轉盤沒有可用選項（若已全數抽完，請點「還原已移除」）")
            return None

        c = self.cfg()
        if req.get("trigger_by") and c.get("sc_auto_open_obs", False):
            if self.main_app and hasattr(self.main_app, "ensure_wheel_obs_open"):
                self.main_app.ensure_wheel_obs_open()

        payload = {
            "mode": "single" if len(results) == 1 else "multi",
            "preset_name": self.active_preset().get("name", "幸運轉盤"),
            "items_snapshot": snapshot,
            "results": results,
            "trigger_by": req.get("trigger_by", ""),
            "trigger_amount": req.get("trigger_amount", ""),
            "timestamp": datetime.now().strftime("%H:%M:%S"),
        }
        self.history.insert(0, payload)
        if len(self.history) > 100:
            self.history = self.history[:100]
        self.history_changed.emit()
        self.spin_dispatched.emit(payload)
        return payload

    def shutdown(self) -> None:
        self._flush_timer.stop()
        self._deferred_after_alert.clear()
        self.sound.shutdown()


# ==========================================
# OBS 獨立透明轉盤＆手遊級 3D 翻牌十連抽浮窗
# ==========================================
class OBSWheelOverlayWindow(QWidget):
    """
    高質感 OBS 透明轉盤與 3D 翻牌十連抽浮窗：
    - 單抽：立體香檳金屬外框＋24 顆跑馬燈泡＋扇形徑向光澤＋邊界金屬撥柱＋彩帶星芒煙火
    - 多連抽：召喚光柱預告 → 真 3D 水平翻牌＋光爆＋SSR 慢拍金光粒子＋彩色膠囊統計列
    """

    def __init__(self, main_app, engine: WheelEngine):
        super().__init__()
        self.main_app = main_app
        self.engine = engine

        self.setWindowTitle("[OBS 畫面] 幸運轉盤與扭蛋")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMouseTracking(True)

        self._drag_pos: Optional[QPoint] = None
        self._spin_queue: List[dict] = []
        self._active_job: Optional[dict] = None
        # "idle" | "fade_in" | "spinning" | "gacha_summon" | "gacha_reveal" | "result_hold" | "fade_out"
        self._phase: str = "idle"
        self._phase_t0: float = 0.0
        self._has_ever_spun: bool = False
        self._window_alpha: float = 1.0

        # 單抽轉盤角度、指針反彈與 60FPS 離屏盤面快取
        self._angle_deg: float = 0.0
        self._start_angle: float = 0.0
        self._target_angle: float = 0.0
        self._last_slice_idx: int = -1
        self._pointer_kick: float = 0.0
        self._disc_cache_key: Optional[tuple] = None
        self._disc_cache_pix: Optional[QPixmap] = None

        # 多連抽 3D 翻牌狀態
        self._revealed_count: int = 0
        self._reveal_timestamps: List[float] = []
        self._next_reveal_mono: float = 0.0

        # 統一慶祝粒子系統（彩帶＋四芒星光）
        self._particles: List[dict] = []
        self._last_tick_mono: float = time.monotonic()

        self.engine.spin_dispatched.connect(self._enqueue_spin)
        self.engine.config_changed.connect(self._on_cfg_changed)

        self._apply_window_size()

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(16)

    def _cfg(self) -> dict:
        return self.engine.cfg()

    def _apply_window_size(self) -> None:
        sz = max(300, min(620, int(self._cfg().get("wheel_size", 450) or 450)))
        if self._active_job and self._active_job.get("mode") == "multi":
            n = len(self._active_job.get("results") or [])
            cols = 5 if n >= 5 else max(2, n)
            rows = max(1, int(math.ceil(n / float(cols))))
            w = max(660, min(860, cols * 144 + 68))
            h = min(740, 140 + rows * 116 + 114)
            self.resize(w, h)
        else:
            self.resize(sz + 110, sz + 140)
        self.update()

    def _on_cfg_changed(self) -> None:
        self._disc_cache_key = None
        if self._phase == "idle":
            self._apply_window_size()
        self.update()

    def _enqueue_spin(self, payload: dict) -> None:
        self._spin_queue.append(payload)
        if self._phase == "idle":
            self._start_next_job()

    def _spawn_burst(self, cx: float, cy: float, count: int, palette: List[str], star_ratio: float = 0.45, speed_mul: float = 1.0) -> None:
        for _ in range(count):
            ang = random.uniform(0.0, 2.0 * math.pi)
            spd = random.uniform(70.0, 250.0) * speed_mul
            is_star = random.random() < star_ratio
            self._particles.append({
                "x": cx + random.uniform(-10, 10),
                "y": cy + random.uniform(-10, 10),
                "vx": math.cos(ang) * spd,
                "vy": math.sin(ang) * spd - random.uniform(30, 95),
                "life": 0.0,
                "max_life": random.uniform(0.85, 1.85),
                "size": random.uniform(4.0, 8.5) if is_star else random.uniform(5.0, 10.0),
                "color": random.choice(palette),
                "kind": "star" if is_star else "confetti",
                "rot": random.uniform(0, 360),
                "vrot": random.uniform(-240, 240),
            })

    def _step_particles(self, dt: float) -> None:
        if not self._particles:
            return
        alive = []
        for pt in self._particles:
            pt["life"] += dt
            if pt["life"] >= pt["max_life"]:
                continue
            pt["x"] += pt["vx"] * dt
            pt["y"] += pt["vy"] * dt
            pt["vx"] *= (1.0 - min(0.9, 1.3 * dt))
            pt["vy"] += (220.0 if pt["kind"] == "confetti" else 45.0) * dt
            pt["rot"] += pt["vrot"] * dt
            alive.append(pt)
        self._particles = alive

    def _draw_particles(self, p: QPainter) -> None:
        for pt in self._particles:
            prog = pt["life"] / max(0.01, pt["max_life"])
            alpha = int(255 * max(0.0, 1.0 - prog * prog))
            col = QColor(pt["color"])
            col.setAlpha(alpha)
            if pt["kind"] == "star":
                twinkle = 0.72 + 0.28 * math.sin(pt["life"] * 18.0)
                _draw_four_point_star(p, pt["x"], pt["y"], pt["size"] * twinkle, col, pt["rot"])
            else:
                p.save()
                p.translate(pt["x"], pt["y"])
                p.rotate(pt["rot"])
                p.setPen(Qt.NoPen)
                p.setBrush(col)
                s = pt["size"]
                p.drawRect(QRectF(-s * 0.5, -s * 0.24, s, s * 0.48))
                p.restore()

    def _start_next_job(self) -> None:
        if not self._spin_queue:
            self._active_job = None
            self._phase = "idle"
            self._revealed_count = 0
            self._reveal_timestamps = []
            self._next_reveal_mono = 0.0
            self._particles.clear()
            self._apply_window_size()
            self.update()
            return

        job = self._spin_queue.pop(0)
        self._active_job = job
        self._has_ever_spun = True
        # 立刻清空上一輪翻牌與粒子狀態，防止 fade_in 瞬間閃出新卡正面
        self._revealed_count = 0
        self._reveal_timestamps = []
        self._next_reveal_mono = 0.0
        self._particles.clear()
        self._apply_window_size()

        now = time.monotonic()
        self._phase_t0 = now
        if self._cfg().get("auto_hide_idle", True):
            self._phase = "fade_in"
            self._window_alpha = 0.0
        else:
            self._window_alpha = 1.0
            self._begin_active_animation(now)
        self.update()

    def _begin_active_animation(self, now: float) -> None:
        job = self._active_job
        if not job:
            return
        self._phase_t0 = now
        if job["mode"] == "single":
            items = job["items_snapshot"]
            win_idx = int(job["results"][0]["index"])
            spans = self._compute_slice_spans(items)
            s0, s1 = spans[win_idx] if 0 <= win_idx < len(spans) else (0.0, 360.0)
            margin = min(6.0, (s1 - s0) * 0.22)
            land_offset = random.uniform(s0 + margin, max(s0 + margin, s1 - margin))
            desired_mod = (360.0 - land_offset) % 360.0
            cur_mod = self._angle_deg % 360.0
            delta = (desired_mod - cur_mod) % 360.0
            extra_turns = random.randint(6, 8) * 360.0
            self._start_angle = self._angle_deg
            self._target_angle = self._angle_deg + extra_turns + delta
            self._last_slice_idx = self._slice_index_at_pointer(items, self._angle_deg)
            self._pointer_kick = 0.0
            self._phase = "spinning"
        else:
            self._revealed_count = 0
            self._reveal_timestamps = []
            self._next_reveal_mono = now + 0.44
            self._phase = "gacha_summon"
            # 開場一律使用中性輕柔音效，絕不提前暴雷是否抽中大獎
            self._play_fx("summon", rare=False)

    @staticmethod
    def _compute_slice_spans(items: List[dict]) -> List[Tuple[float, float]]:
        weights = [max(0.001, float(it.get("weight", 1.0) or 1.0)) for it in items]
        tot = sum(weights) or 1.0
        acc = 0.0
        spans: List[Tuple[float, float]] = []
        for w in weights:
            ang = 360.0 * w / tot
            spans.append((acc, acc + ang))
            acc += ang
        return spans

    @classmethod
    def _slice_index_at_pointer(cls, items: List[dict], angle_deg: float) -> int:
        if not items:
            return -1
        ptr_ang = (360.0 - (angle_deg % 360.0)) % 360.0
        for i, (s0, s1) in enumerate(cls._compute_slice_spans(items)):
            if s0 <= ptr_ang < s1:
                return i
        return len(items) - 1

    def _play_fx(self, kind: str, rare: bool = False, tier: str = "R") -> None:
        c = self._cfg()
        if not c.get("sound_enabled", True):
            return
        vol = int(c.get("sound_volume", 65) or 0)
        if kind == "tick":
            self.engine.sound.play_tick(vol)
        elif kind == "summon":
            self.engine.sound.play_summon(vol, has_ssr=rare)
        elif kind == "flip":
            self.engine.sound.play_flip(vol, tier=tier)
        elif kind == "win":
            self.engine.sound.play_win(vol, rare=rare)

    def _gacha_card_center(self, idx: int, total: int) -> Tuple[float, float]:
        w, h = self.width(), self.height()
        cols = 5 if total >= 5 else max(2, total)
        rows = max(1, int(math.ceil(total / float(cols))))
        pad_x = 24.0
        gap = 10.0
        grid_top = 74.0
        summary_h = 98.0
        grid_h = max(90.0, h - 20.0 - 74.0 - summary_h - 14.0)
        cell_w = (w - 20.0 - pad_x * 2 - gap * (cols - 1)) / float(cols)
        cell_h = min(104.0, (grid_h - gap * (rows - 1)) / float(rows))
        r_idx = idx // cols
        c_idx = idx % cols
        cx = 10.0 + pad_x + c_idx * (cell_w + gap) + cell_w * 0.5
        cy = 10.0 + grid_top + r_idx * (cell_h + gap) + cell_h * 0.5
        return cx, cy

    def _tick(self) -> None:
        now = time.monotonic()
        dt = max(0.0, min(0.06, now - self._last_tick_mono))
        self._last_tick_mono = now
        self._step_particles(dt)

        if self._phase == "idle":
            if self._spin_queue:
                self._start_next_job()
            return

        c = self._cfg()

        if self._phase == "fade_in":
            t = min(1.0, (now - self._phase_t0) / 0.38)
            self._window_alpha = 1.0 - (1.0 - t) ** 3
            if t >= 1.0:
                self._window_alpha = 1.0
                self._begin_active_animation(now)
            self.update()
            return

        if self._phase == "spinning":
            dur = max(2.5, min(10.0, float(c.get("spin_duration_sec", 5.0) or 5.0)))
            t = min(1.0, (now - self._phase_t0) / dur)
            ease = 1.0 - (1.0 - t) ** 5
            self._angle_deg = self._start_angle + (self._target_angle - self._start_angle) * ease

            items = self._active_job["items_snapshot"] if self._active_job else []
            cur_idx = self._slice_index_at_pointer(items, self._angle_deg)
            if cur_idx != self._last_slice_idx and cur_idx >= 0:
                self._last_slice_idx = cur_idx
                self._pointer_kick = 1.0
                self._play_fx("tick")
            self._pointer_kick *= 0.80

            if t >= 1.0:
                self._angle_deg = self._target_angle % 360.0
                self._pointer_kick = 0.0
                self._phase = "result_hold"
                self._phase_t0 = now
                res = self._active_job["results"][0] if self._active_job else {}
                is_rare = bool(res.get("is_rare"))
                self._play_fx("win", rare=is_rare)
                pal = (
                    ["#f5dc96", "#e3c173", "#ffffff", "#f0b86e", "#d6a456"]
                    if is_rare
                    else ["#f5dc96", "#a6bfc4", "#e6c3d0", "#ffffff", str(res.get("color") or "#8fb8a6")]
                )
                self._spawn_burst(self.width() * 0.5, self.height() * 0.48, 52 if is_rare else 34, pal, star_ratio=0.5, speed_mul=1.15 if is_rare else 0.95)
            self.update()
            return

        if self._phase == "gacha_summon":
            if (now - self._phase_t0) >= 0.44:
                self._phase = "gacha_reveal"
                self._phase_t0 = now
                self._next_reveal_mono = now
            self.update()
            return

        if self._phase == "gacha_reveal":
            results = self._active_job["results"] if self._active_job else []
            n = len(results)
            if self._revealed_count < n and now >= self._next_reveal_mono:
                idx = self._revealed_count
                res = results[idx]
                tier = str(res.get("tier") or ("SSR" if res.get("is_rare") else "R"))
                self._revealed_count += 1
                self._reveal_timestamps.append(now)
                self._play_fx("flip", tier=tier)

                # SSR / SR 翻開瞬間噴出星芒光爆並給予戲劇慢拍張力！
                cx, cy = self._gacha_card_center(idx, n)
                if tier == "SSR":
                    self._spawn_burst(cx, cy, 28, ["#fff4c7", "#f2cc72", "#e3b352", "#ffffff"], star_ratio=0.85, speed_mul=0.9)
                    base_step = 0.42
                elif tier == "SR":
                    self._spawn_burst(cx, cy, 14, ["#e6d4ff", "#c4a7f2", "#ffffff"], star_ratio=0.8, speed_mul=0.65)
                    base_step = 0.22
                else:
                    base_step = 0.14 if n <= 10 else max(0.075, 1.3 / float(max(1, n)))
                self._next_reveal_mono = now + base_step

            if self._revealed_count >= n:
                last_t = self._reveal_timestamps[-1] if self._reveal_timestamps else now
                if (now - last_t) >= 0.42:
                    self._phase = "result_hold"
                    self._phase_t0 = now
                    has_rare = any(r.get("is_rare") or r.get("tier") == "SSR" for r in results)
                    self._play_fx("win", rare=has_rare)
                    if has_rare:
                        self._spawn_burst(self.width() * 0.5, self.height() * 0.42, 40, ["#fff2bf", "#ebc66e", "#ffffff", "#d9a94e"], star_ratio=0.7, speed_mul=1.1)
            self.update()
            return

        if self._phase == "result_hold":
            hold = max(2.0, min(15.0, float(c.get("result_hold_sec", 5.5) or 5.5)))
            if self._active_job and self._active_job.get("mode") == "multi":
                hold += 1.8
            if (now - self._phase_t0) >= hold:
                if self._spin_queue:
                    self._start_next_job()
                elif c.get("auto_hide_idle", True):
                    self._phase = "fade_out"
                    self._phase_t0 = now
                else:
                    self._active_job = None
                    self._phase = "idle"
                    self._apply_window_size()
            self.update()
            return

        if self._phase == "fade_out":
            t = min(1.0, (now - self._phase_t0) / 0.45)
            self._window_alpha = max(0.0, 1.0 - t * t)
            if t >= 1.0:
                self._active_job = None
                self._phase = "idle"
                self._window_alpha = 0.0
                if self._spin_queue:
                    self._start_next_job()
            self.update()

    def _font(self, pt: int, bold: bool = False) -> QFont:
        f = QFont(str(self._cfg().get("font_family") or "源樣明體月 SB"), max(9, int(pt)))
        f.setBold(bold)
        return f

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)

        c = self._cfg()
        auto_hide = bool(c.get("auto_hide_idle", True))

        if self._phase == "idle" and auto_hide:
            if not self._has_ever_spun:
                r = QRectF(14, 14, self.width() - 28, self.height() - 28)
                p.setPen(QPen(QColor(227, 195, 123, 175), 1.5, Qt.DashLine))
                p.setBrush(QColor(18, 20, 25, 160))
                p.drawRect(r)
                p.setPen(QColor("#f5f0e6"))
                p.setFont(self._font(14, bold=True))
                p.drawText(r.adjusted(16, 0, -16, -34), Qt.AlignCenter, "OBS 幸運轉盤預留區（拖曳調整位置）")
                p.setPen(QColor("#a8a49c"))
                p.setFont(self._font(11))
                p.drawText(
                    r.adjusted(16, 36, -16, 0),
                    Qt.AlignCenter,
                    "平時自動隱藏 · 開轉或斗內動畫播畢後平滑淡入 · 右鍵可測試",
                )
            p.end()
            return

        p.setOpacity(max(0.0, min(1.0, self._window_alpha if auto_hide else 1.0)))

        if self._active_job and self._active_job.get("mode") == "multi":
            self._paint_multi_gacha(p, self._active_job)
        else:
            items = self._active_job["items_snapshot"] if self._active_job else self.engine.active_items()
            self._paint_single_wheel(p, items)

        self._draw_particles(p)
        p.end()

    @staticmethod
    def _cosmetic_pen(color: QColor, width: float = 1.0) -> QPen:
        pen = QPen(color, width)
        pen.setCosmetic(True)
        return pen

    @classmethod
    def _draw_foil_sheen(
        cls,
        p: QPainter,
        path: QPainterPath,
        rect: QRectF,
        now: float,
        accent: QColor,
        is_ssr: bool = True,
    ) -> None:
        """精緻 32° 斜向雙軌燙金掃光＋同步 1px 金屬邊框接光反亮（所有高稀有卡片完全同頻）。"""
        cycle = 2.85
        active = 0.86
        phase_t = now % cycle
        if phase_t >= active:
            return
        u = phase_t / active
        # Smoothstep 加速→勻速→柔煞，質感遠勝線性硬掃
        prog = u * u * (3.0 - 2.0 * u)

        cx, cy = rect.center().x(), rect.center().y()
        diag = math.hypot(rect.width(), rect.height()) * 0.62
        sx = -diag + (diag * 2.0) * prog

        # 1. 卡面 32° 雙光束鏡面反射（主高光銳線＋副細絲反光）
        p.save()
        p.setClipPath(path)
        p.translate(cx, cy)
        p.rotate(-32.0)
        bw = 42.0 if is_ssr else 34.0
        g = QLinearGradient(QPointF(sx - bw, 0.0), QPointF(sx + bw, 0.0))
        hi_r, hi_g, hi_b = (255, 248, 224) if is_ssr else (238, 226, 255)
        core_a = 84 if is_ssr else 46
        sub_a = 44 if is_ssr else 24
        g.setColorAt(0.00, QColor(hi_r, hi_g, hi_b, 0))
        g.setColorAt(0.24, QColor(accent.red(), accent.green(), accent.blue(), 16 if is_ssr else 10))
        g.setColorAt(0.42, QColor(hi_r, hi_g, hi_b, core_a))
        g.setColorAt(0.49, QColor(255, 255, 255, int(core_a * 1.12)))
        g.setColorAt(0.56, QColor(hi_r, hi_g, hi_b, 12))
        g.setColorAt(0.66, QColor(hi_r, hi_g, hi_b, sub_a))
        g.setColorAt(0.74, QColor(accent.red(), accent.green(), accent.blue(), 10))
        g.setColorAt(1.00, QColor(hi_r, hi_g, hi_b, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(g))
        p.drawRect(QRectF(sx - bw, -diag * 1.2, bw * 2.0, diag * 2.4))
        p.restore()

        # 2. 同步 1px 金屬外框接光反亮（光束經過邊緣時細框同步亮起）
        ang = math.radians(-32.0)
        dx, dy = math.cos(ang), math.sin(ang)
        rim_span = 36.0
        p0 = QPointF(cx + dx * (sx - rim_span), cy + dy * (sx - rim_span))
        p1 = QPointF(cx + dx * (sx + rim_span), cy + dy * (sx + rim_span))
        rg = QLinearGradient(p0, p1)
        rg.setColorAt(0.0, QColor(255, 255, 255, 0))
        rg.setColorAt(0.5, QColor(255, 250, 232, 235 if is_ssr else 175))
        rg.setColorAt(1.0, QColor(255, 255, 255, 0))
        rim_pen = QPen(QBrush(rg), 1.0)
        rim_pen.setCosmetic(True)
        p.setPen(rim_pen)
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)

    def _editorial_palette(self, c: dict) -> dict:
        """根據目前轉盤主題（對齊全工具 6 套藝廊風格）衍生統一的畫冊紙面／深墨色票。"""
        bg_hex = str(c.get("bg_color") or "#f2f1ef")
        bd_hex = str(c.get("border_color") or c.get("rim_color") or "#c2bfba")
        acc_hex = str(c.get("accent_color") or "#1c1d20")
        ink_hex = str(c.get("text_color") or "#18181b")
        mut_hex = str(c.get("muted_color") or "#7a7772")
        ptr_hex = str(c.get("pointer_color") or "#b58d52")
        bg_c = QColor(bg_hex)
        if not bg_c.isValid():
            bg_c = QColor("#f2f1ef")
        is_dark = bg_c.lightness() < 128

        # 若使用者仍留有舊版白字預設搭配淺色紙底，自動校正文字對比
        ink_c = QColor(ink_hex)
        if not ink_c.isValid() or (not is_dark and ink_c.lightness() > 165) or (is_dark and ink_c.lightness() < 90):
            ink_c = QColor("#f4f2ec") if is_dark else QColor("#18181b")
        mut_c = QColor(mut_hex)
        if not mut_c.isValid() or abs(mut_c.lightness() - bg_c.lightness()) < 45:
            mut_c = QColor("#9e9b93") if is_dark else QColor("#73706a")
        bd_c = QColor(bd_hex) if QColor(bd_hex).isValid() else QColor("#3c4048" if is_dark else "#c2bfba")
        acc_c = QColor(acc_hex) if QColor(acc_hex).isValid() else QColor("#d9c8a9" if is_dark else "#1c1d20")
        ptr_c = QColor(ptr_hex) if QColor(ptr_hex).isValid() else QColor("#d9b468" if is_dark else "#9c7538")
        return {
            "is_dark": is_dark,
            "frame_style": str(c.get("frame_style") or "ed_gallery"),
            "bg": bg_c,
            "bg_hex": bg_c.name(),
            "bd": bd_c,
            "bd_hex": bd_c.name(),
            "acc": acc_c,
            "acc_hex": acc_c.name(),
            "ink": ink_c,
            "mut": mut_c,
            "ptr": ptr_c,
        }

    def _get_wheel_disc_pixmap(self, items: List[dict], rad: float, c: dict) -> QPixmap:
        """離屏預繪 2x 超採樣藝廊精密輪盤快取：中間一小圈莫蘭迪彩環＋外圍純淨黑白／象牙石紋扇形＋2.2px 纖細彩色外弧框。"""
        pal = self._editorial_palette(c)
        font_fam = str(c.get("font_family") or "源樣明體月 SB")
        key = (
            "editorial_v3",
            round(rad, 1),
            pal["is_dark"],
            pal["bg_hex"],
            pal["bd_hex"],
            tuple((str(it.get("name") or ""), round(float(it.get("weight", 1.0) or 1.0), 4), str(it.get("color") or "")) for it in items),
            font_fam,
        )
        if self._disc_cache_key == key and self._disc_cache_pix is not None:
            return self._disc_cache_pix

        dpr = 2.0
        pad = 3.0
        side_logical = int(math.ceil((rad + pad) * 2.0))
        pix = QPixmap(int(side_logical * dpr), int(side_logical * dpr))
        pix.setDevicePixelRatio(dpr)
        pix.fill(Qt.transparent)

        dp = QPainter(pix)
        dp.setRenderHint(QPainter.Antialiasing, True)
        dp.setRenderHint(QPainter.TextAntialiasing, True)

        cc = side_logical * 0.5
        wheel_rect = QRectF(cc - rad, cc - rad, rad * 2.0, rad * 2.0)
        spans = self._compute_slice_spans(items)
        n_items = len(items)
        is_dark = pal["is_dark"]

        hub_r = max(22.0, rad * 0.145)
        inner_ring_r = max(hub_r + 12.0, rad * 0.275)
        inner_rect = QRectF(cc - inner_ring_r, cc - inner_ring_r, inner_ring_r * 2.0, inner_ring_r * 2.0)

        # 1. 外圍藝廊極簡黑白／石紙交替扇形（依目前全工具深淺風格自動協調，零俗氣彩底）
        for idx, (it, (s0, s1)) in enumerate(zip(items, spans)):
            span_deg = s1 - s0
            if span_deg <= 0.05:
                continue
            qt_start = 90.0 - s1
            if is_dark:
                if n_items == 1:
                    s_col, t_col = QColor("#1a1d22"), QColor("#f4f2ec")
                elif idx % 2 == 1:
                    s_col, t_col = QColor("#242830"), QColor("#f4f2ec")
                elif n_items >= 3 and n_items % 2 == 1 and idx == n_items - 1:
                    s_col, t_col = QColor("#2d323b"), QColor("#f4f2ec")
                else:
                    s_col, t_col = QColor("#17191e"), QColor("#f4f2ec")
                div_col = QColor(255, 255, 255, 28)
            else:
                if n_items == 1:
                    s_col, t_col = QColor("#faf9f6"), QColor("#18181b")
                elif idx % 2 == 1:
                    s_col, t_col = QColor("#edeae3"), QColor("#18181b")
                elif n_items >= 3 and n_items % 2 == 1 and idx == n_items - 1:
                    s_col, t_col = QColor("#e3dfd6"), QColor("#18181b")
                else:
                    s_col, t_col = QColor("#faf9f6"), QColor("#18181b")
                div_col = QColor(24, 24, 27, 36)

            dp.setBrush(s_col)
            dp.setPen(QPen(div_col, 0.8))
            dp.drawPie(wheel_rect, int(round(qt_start * 16)), int(round(span_deg * 16)))

            # 2. 編輯室明體排版（靠外緣留白呼吸感，字跡俐落清晰）
            mid_clock_deg = (s0 + s1) * 0.5
            dp.save()
            dp.translate(cc, cc)
            dp.rotate(mid_clock_deg - 90.0)
            f_pt = 13 if span_deg >= 34 else (11 if span_deg >= 18 else 9)
            f = QFont(font_fam, max(9, f_pt))
            f.setBold(True)
            dp.setFont(f)
            fm = QFontMetrics(f)
            inner_start = inner_ring_r + 12.0
            avail_w = max(24, int(rad - inner_start - 16.0))
            label = fm.elidedText(str(it.get("name") or ""), Qt.ElideRight, avail_w)
            dp.setPen(t_col)
            dp.drawText(QRectF(inner_start, -14.0, avail_w, 28.0), Qt.AlignVCenter | Qt.AlignRight, label)
            dp.restore()

        # 3. 中間一小圈莫蘭迪彩色環（清晰呈現各選項佔比與專屬色）
        for it, (s0, s1) in zip(items, spans):
            span_deg = s1 - s0
            if span_deg <= 0.05:
                continue
            qt_start = 90.0 - s1
            sl_col = QColor(str(it.get("color") or "#7c9ab0"))
            dp.setBrush(sl_col)
            dp.setPen(QPen(QColor(255, 255, 255, 110) if not is_dark else QColor(18, 20, 25, 140), 0.9))
            dp.drawPie(inner_rect, int(round(qt_start * 16)), int(round(span_deg * 16)))

        dp.setBrush(Qt.NoBrush)
        dp.setPen(QPen(QColor(24, 24, 27, 45) if not is_dark else QColor(255, 255, 255, 50), 0.9))
        dp.drawEllipse(inner_rect)

        # 4. 最外緣極細 2.2px 彩色弧框（纖細克制不搶戲）
        rim_stroke = 2.2
        arc_r = rad - rim_stroke * 0.5 - 0.5
        arc_rect = QRectF(cc - arc_r, cc - arc_r, arc_r * 2.0, arc_r * 2.0)
        for it, (s0, s1) in zip(items, spans):
            span_deg = s1 - s0
            if span_deg <= 0.05:
                continue
            qt_start = 90.0 - s1
            sl_col = QColor(str(it.get("color") or "#7c9ab0"))
            dp.setPen(QPen(sl_col, rim_stroke, Qt.SolidLine, Qt.FlatCap))
            dp.setBrush(Qt.NoBrush)
            dp.drawArc(arc_rect, int(round(qt_start * 16)), int(round(span_deg * 16)))

        # 5. 精密腕錶極細外緣刻度（每格邊界微刻線）
        tick_c = QColor(24, 24, 27, 95) if not is_dark else QColor(255, 255, 255, 95)
        dp.setPen(QPen(tick_c, 0.9))
        for s0, _s1 in spans:
            ang_rad = math.radians(s0 - 90.0)
            p1 = QPointF(cc + (rad - 5.2) * math.cos(ang_rad), cc + (rad - 5.2) * math.sin(ang_rad))
            p2 = QPointF(cc + (rad - 0.4) * math.cos(ang_rad), cc + (rad - 0.4) * math.sin(ang_rad))
            dp.drawLine(p1, p2)

        dp.end()
        self._disc_cache_key = key
        self._disc_cache_pix = pix
        return pix

    def _paint_single_wheel(self, p: QPainter, items: List[dict]) -> None:
        c = self._cfg()
        pal = self._editorial_palette(c)
        now = time.monotonic()
        w, h = float(self.width()), float(self.height())
        is_dark = pal["is_dark"]

        # 1. 藝廊展框外板（與 SC 卡片、聊天室、進度條、簽到完全同一套畫冊語彙）
        frame_rect = QRectF(10.0, 10.0, w - 20.0, h - 20.0)
        draw_jp_card_frame(
            p,
            frame_rect,
            frame_style=pal["frame_style"],
            bg_color=pal["bg_hex"],
            bg_alpha=244,
            border_color=pal["bd_hex"],
            border_width=1.0,
            corner_radius=0.0,
            accent_color=pal["acc_hex"],
            title_tag="ROULETTE",
            compact=False,
        )

        # 2. 頂部極簡編輯室標頭
        banner_txt = "幸運轉盤"
        if self._active_job and self._active_job.get("trigger_by"):
            amt = f" · {self._active_job['trigger_amount']}" if self._active_job.get("trigger_amount") else ""
            banner_txt = f"感謝 {self._active_job['trigger_by']}{amt}"
        elif self._active_job:
            banner_txt = str(self._active_job.get("preset_name") or "幸運轉盤")

        header_y = frame_rect.y() + 26.0
        p.setFont(self._font(12, bold=True))
        p.setPen(pal["ink"])
        p.drawText(QRectF(frame_rect.x() + 20.0, header_y, frame_rect.width() - 40.0, 24.0), Qt.AlignCenter, banner_txt)

        div_y = header_y + 28.0
        p.setPen(self._cosmetic_pen(QColor(pal["bd"].red(), pal["bd"].green(), pal["bd"].blue(), 150), 1.0))
        p.drawLine(QPointF(frame_rect.x() + 22.0, div_y), QPointF(frame_rect.right() - 22.0, div_y))

        # 3. 置中精密輪盤區域
        dial_top = div_y + 18.0
        dial_avail_h = max(200.0, frame_rect.bottom() - dial_top - 20.0)
        dial_avail_w = max(200.0, frame_rect.width() - 48.0)
        sz = min(dial_avail_w, dial_avail_h)
        cx = frame_rect.center().x()
        cy = dial_top + dial_avail_h * 0.5
        rad = sz * 0.5

        # 極細外圍定位圈＋淡雅投影
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 26 if not is_dark else 75))
        p.drawEllipse(QPointF(cx, cy + 3.0), rad + 3.0, rad + 3.0)

        p.setBrush(Qt.NoBrush)
        p.setPen(self._cosmetic_pen(QColor(pal["bd"].red(), pal["bd"].green(), pal["bd"].blue(), 190), 1.0))
        p.drawEllipse(QPointF(cx, cy), rad + 3.0, rad + 3.0)

        if not items:
            p.setPen(pal["mut"])
            p.setFont(self._font(13, bold=True))
            p.drawText(QRectF(cx - rad, cy - 20, rad * 2, 40), Qt.AlignCenter, "尚無可用轉盤選項")
            return

        # 單次高速旋轉貼圖（2x 快取 → 60 FPS 極致流暢）
        disc_pix = self._get_wheel_disc_pixmap(items, rad, c)
        half_side = (disc_pix.width() / disc_pix.devicePixelRatio()) * 0.5
        p.save()
        p.translate(cx, cy)
        p.rotate(self._angle_deg)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.drawPixmap(QPointF(-half_side, -half_side), disc_pix)
        p.restore()

        # 中獎扇形克制微光標示
        win_idx = int(self._active_job["results"][0]["index"]) if (self._phase in ("result_hold", "fade_out") and self._active_job) else -1
        if 0 <= win_idx < len(items):
            spans = self._compute_slice_spans(items)
            s0, s1 = spans[win_idx]
            span_deg = s1 - s0
            if span_deg > 0.05:
                qt_start = 90.0 - (s1 + self._angle_deg)
                win_c = QColor(str(items[win_idx].get("color") or pal["ptr"].name()))
                pulse = 0.5 + 0.5 * math.sin(now * 5.0)
                p.setBrush(QColor(win_c.red(), win_c.green(), win_c.blue(), int(22 + 24 * pulse)))
                p.setPen(self._cosmetic_pen(QColor(win_c.red(), win_c.green(), win_c.blue(), 220), 1.0))
                p.drawPie(QRectF(cx - rad, cy - rad, rad * 2.0, rad * 2.0), int(round(qt_start * 16)), int(round(span_deg * 16)))

        # 4. 藝廊中心圓徽（雙層極細同心線＋向量四芒星）
        hub_r = max(22.0, rad * 0.145)
        hub_bg = QColor("#18191e") if is_dark else QColor("#faf9f6")
        hub_fg = QColor("#f2eee5") if is_dark else QColor("#18181b")
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 28 if not is_dark else 75))
        p.drawEllipse(QPointF(cx, cy + 1.5), hub_r + 1.2, hub_r + 1.2)

        p.setBrush(hub_bg)
        p.setPen(self._cosmetic_pen(pal["bd"], 1.0))
        p.drawEllipse(QPointF(cx, cy), hub_r, hub_r)
        p.setBrush(Qt.NoBrush)
        p.setPen(self._cosmetic_pen(QColor(pal["bd"].red(), pal["bd"].green(), pal["bd"].blue(), 120), 1.0))
        p.drawEllipse(QPointF(cx, cy), hub_r - 3.5, hub_r - 3.5)
        _draw_four_point_star(p, cx, cy, hub_r * 0.34, hub_fg, 0.0)

        # 5. 極簡建築指針（12 點鐘纖細倒三角，零厚重陰影）
        p.save()
        p.translate(cx, cy - rad - 5.0)
        p.rotate(-self._pointer_kick * 15.0)
        ptr_main = pal["acc"] if not is_dark else pal["ptr"]
        needle = QPolygonF([QPointF(-6.5, -5.0), QPointF(6.5, -5.0), QPointF(0.0, 15.0)])
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 40 if not is_dark else 90))
        p.drawPolygon(needle.translated(0.0, 1.5))
        p.setBrush(ptr_main)
        p.setPen(self._cosmetic_pen(QColor(255, 255, 255, 150) if is_dark else QColor(255, 255, 255, 210), 1.0))
        p.drawPolygon(needle)
        p.setPen(Qt.NoPen)
        p.setBrush(hub_bg)
        p.drawEllipse(QPointF(0.0, -1.5), 1.8, 1.8)
        p.restore()

        # 6. 開獎結果卡（與 SC／簽到同一套 draw_jp_card_frame 藝廊卡片，優雅高級）
        if self._phase in ("result_hold", "fade_out") and self._active_job and self._active_job.get("results"):
            res = self._active_job["results"][0]
            is_rare = bool(res.get("is_rare") or res.get("tier") == "SSR")
            el = max(0.0, now - self._phase_t0) if self._phase == "result_hold" else 1.0
            sc = 0.92 + 0.08 * (1.0 - (1.0 - min(1.0, el / 0.24)) ** 3)

            # 微霧遮罩讓焦點集中在結果卡
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(242, 241, 239, 130) if not is_dark else QColor(12, 14, 18, 145))
            p.drawRect(frame_rect.adjusted(2, 2, -2, -2))

            p.save()
            p.translate(cx, cy)
            p.scale(sc, sc)
            card_w = min(frame_rect.width() - 40.0, 360.0)
            card_h = 112.0
            cr = QRectF(-card_w * 0.5, -card_h * 0.5, card_w, card_h)
            accent = QColor("#b58d52" if is_rare else (res.get("color") or pal["acc_hex"]))

            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 48 if not is_dark else 120))
            p.drawRect(cr.translated(0, 5))

            draw_jp_card_frame(
                p,
                cr,
                frame_style=pal["frame_style"],
                bg_color="#fbf7ec" if (is_rare and not is_dark) else ("#1f1b14" if (is_rare and is_dark) else pal["bg_hex"]),
                bg_alpha=252,
                border_color=accent.name() if is_rare else pal["bd_hex"],
                border_width=1.0,
                corner_radius=0.0,
                accent_color=accent.name(),
                title_tag="SSR PRIZE" if is_rare else "RESULT",
                compact=True,
            )

            # 左側 3px 選項色細條
            p.setPen(Qt.NoPen)
            p.setBrush(accent)
            p.drawRect(QRectF(cr.x(), cr.y(), 3.0, cr.height()))

            cpath = QPainterPath()
            cpath.addRect(cr)
            if is_rare:
                self._draw_foil_sheen(p, cpath, cr, now, accent, is_ssr=True)

            top_lbl = f"★ SSR  ·  機率 {res.get('prob_pct', 0)}%" if is_rare else f"中獎結果  ·  機率 {res.get('prob_pct', 0)}%"
            p.setPen(accent if is_rare else pal["mut"])
            p.setFont(self._font(10, bold=True))
            p.drawText(cr.adjusted(16, 22, -16, -62), Qt.AlignCenter, top_lbl)

            p.setPen(pal["ink"])
            p.setFont(self._font(19, bold=True))
            fm_w = QFontMetrics(p.font())
            win_txt = fm_w.elidedText(str(res.get("name") or ""), Qt.ElideRight, int(card_w - 36))
            p.drawText(cr.adjusted(16, 46, -16, -14), Qt.AlignCenter, win_txt)
            p.restore()

    def _paint_multi_gacha(self, p: QPainter, job: dict) -> None:
        """藝廊藏書票十連抽：完全對齊全工具畫冊美學（紙面展框＋0px 俐落票券＋極細色條＋香檳金 SSR 燙金掃光＋極簡彙整列）。"""
        c = self._cfg()
        pal = self._editorial_palette(c)
        is_dark = pal["is_dark"]
        now = time.monotonic()
        w, h = float(self.width()), float(self.height())
        results = job.get("results") or []
        n = len(results)
        if n <= 0:
            return

        # 僅依已翻開卡片判斷是否已揭曉 SSR，絕不提前暴雷
        revealed_so_far = []
        if self._phase in ("result_hold", "fade_out"):
            revealed_so_far = results
        elif self._phase == "gacha_reveal":
            for i, r in enumerate(results):
                if i < len(self._reveal_timestamps) and (now - self._reveal_timestamps[i]) >= 0.17:
                    revealed_so_far.append(r)

        has_ssr = any(r.get("tier") == "SSR" or r.get("is_rare") for r in revealed_so_far)
        gold_ink = QColor("#d9b566" if is_dark else "#9c7328")
        sr_ink = QColor("#bfa3eb" if is_dark else "#664891")

        # 1. 藝廊展框主畫板（統一使用 draw_jp_card_frame）
        stage = QRectF(10.0, 10.0, w - 20.0, h - 20.0)
        draw_jp_card_frame(
            p,
            stage,
            frame_style=pal["frame_style"],
            bg_color=pal["bg_hex"],
            bg_alpha=246,
            border_color=gold_ink.name() if has_ssr else pal["bd_hex"],
            border_width=1.0,
            corner_radius=0.0,
            accent_color=gold_ink.name() if has_ssr else pal["acc_hex"],
            title_tag=f"GACHA · ×{n}",
            compact=False,
        )

        # 2. 編輯室標頭列
        trig = job.get("trigger_by", "")
        amt = f" · {job['trigger_amount']}" if job.get("trigger_amount") else ""
        title = f"感謝 {trig}{amt}  ·  {n} 連抽揭曉" if trig else f"{job.get('preset_name', '幸運轉盤')}  ·  {n} 連抽揭曉"
        p.setPen(pal["ink"])
        p.setFont(self._font(13, bold=True))
        p.drawText(QRectF(stage.x() + 22.0, stage.y() + 24.0, stage.width() - 44.0, 26.0), Qt.AlignCenter, title)

        p.setPen(self._cosmetic_pen(QColor(pal["bd"].red(), pal["bd"].green(), pal["bd"].blue(), 155), 1.0))
        p.drawLine(QPointF(stage.x() + 24.0, stage.y() + 56.0), QPointF(stage.right() - 24.0, stage.y() + 56.0))

        # 3. 2×5 藝廊藏書票網格
        cols = 5 if n >= 5 else max(2, n)
        rows = max(1, int(math.ceil(n / float(cols))))
        pad_x = 24.0
        gap = 10.0
        grid_top = stage.y() + 68.0
        summary_h = 92.0
        grid_h = max(90.0, stage.height() - 68.0 - summary_h - 16.0)
        cell_w = (stage.width() - pad_x * 2 - gap * (cols - 1)) / float(cols)
        cell_h = min(106.0, (grid_h - gap * (rows - 1)) / float(rows))
        deal_elapsed = max(0.0, now - self._phase_t0) if self._phase == "gacha_summon" else 1.0

        for i, res in enumerate(results):
            r_idx = i // cols
            c_idx = i % cols
            x = stage.x() + pad_x + c_idx * (cell_w + gap)
            y = grid_top + r_idx * (cell_h + gap)
            cr = QRectF(x, y, cell_w, cell_h)
            card_cx, card_cy = cr.center().x(), cr.center().y()

            if self._phase in ("fade_in", "gacha_summon"):
                age, ft = -1.0, 0.0
            elif i < len(self._reveal_timestamps):
                age = max(0.0, now - self._reveal_timestamps[i])
                ft = min(1.0, age / 0.34)
            elif self._phase in ("result_hold", "fade_out"):
                age, ft = 1.0, 1.0
            else:
                age, ft = -1.0, 0.0

            # 未翻開卡背（極簡建築紙卡背，0px 直角＋內縮細框＋編號，絕不提前暴雷）
            if age < 0.0 or ft < 0.5:
                deal_alpha = 1.0
                deal_dy = 0.0
                if self._phase == "gacha_summon":
                    dt_i = (deal_elapsed - i * 0.022) / 0.20
                    if dt_i <= 0.0:
                        continue
                    dt_c = min(1.0, dt_i)
                    ease = 1.0 - (1.0 - dt_c) ** 3
                    deal_alpha = ease
                    deal_dy = (1.0 - ease) * 12.0

                scale_x = 1.0 if age < 0.0 else max(0.04, abs(math.cos(ft * math.pi)))
                p.save()
                if deal_alpha < 0.999:
                    p.setOpacity(p.opacity() * deal_alpha)
                p.translate(card_cx, card_cy + deal_dy)
                p.scale(scale_x, 1.0)
                loc = QRectF(-cell_w * 0.5, -cell_h * 0.5, cell_w, cell_h)

                back_fill = QColor("#20232a") if is_dark else QColor("#e8e5de")
                back_bd = QColor("#3a3e48") if is_dark else QColor("#c5c0b6")
                p.setBrush(back_fill)
                p.setPen(self._cosmetic_pen(back_bd, 1.0))
                p.drawRect(loc)
                p.setBrush(Qt.NoBrush)
                p.setPen(self._cosmetic_pen(QColor(back_bd.red(), back_bd.green(), back_bd.blue(), 120), 1.0))
                p.drawRect(loc.adjusted(5.0, 5.0, -5.0, -5.0))
                _draw_four_point_star(p, 0.0, -8.0, 6.5, QColor(pal["mut"].red(), pal["mut"].green(), pal["mut"].blue(), 130), 0.0)
                p.setPen(pal["mut"])
                p.setFont(self._font(9, bold=True))
                p.drawText(loc.adjusted(0, 14, 0, 0), Qt.AlignCenter, f"NO.{i + 1:02d}")
                p.restore()
                continue

            # 翻開至正面（藏書票風格：白紙／暖金紙＋頂部 2.5px 纖細色條＋1px 精準邊框）
            t_back = (ft - 0.5) * 2.0
            scale_x = max(0.05, math.sin(t_back * math.pi * 0.5))
            pop_y = 1.0 + (0.035 * math.sin(t_back * math.pi) if t_back < 1.0 else 0.0)

            tier = str(res.get("tier") or ("SSR" if res.get("is_rare") else "R"))
            is_ssr = tier == "SSR"
            is_sr = tier == "SR"
            opt_col = QColor(str(res.get("color") or "#6b849e"))

            p.save()
            p.translate(card_cx, card_cy)
            p.scale(scale_x, pop_y)
            loc = QRectF(-cell_w * 0.5, -cell_h * 0.5, cell_w, cell_h)
            cpath = QPainterPath()
            cpath.addRect(loc)

            if is_ssr:
                card_bg = QColor("#2a2417") if is_dark else QColor("#fbf6e8")
                card_bd = gold_ink
                top_bar = gold_ink
            elif is_sr:
                card_bg = QColor("#241f30") if is_dark else QColor("#f5f0fa")
                card_bd = sr_ink
                top_bar = sr_ink
            else:
                card_bg = QColor("#1f2229") if is_dark else QColor("#ffffff")
                card_bd = QColor("#383d47") if is_dark else QColor("#d0cbc0")
                top_bar = opt_col

            p.fillPath(cpath, card_bg)
            p.setPen(Qt.NoPen)
            p.setBrush(top_bar)
            p.drawRect(QRectF(loc.x(), loc.y(), loc.width(), 2.5))

            p.setPen(self._cosmetic_pen(card_bd, 1.0))
            p.setBrush(Qt.NoBrush)
            p.drawRect(loc)

            # SSR 專屬：四角建築定位細角標（⌜ ⌝ ⌞ ⌟）
            if is_ssr:
                tk = 6.0
                p.setPen(self._cosmetic_pen(gold_ink, 1.0))
                l_in = loc.adjusted(4.0, 5.5, -4.0, -4.0)
                for cx0, cy0, dx, dy in (
                    (l_in.left(), l_in.top(), tk, tk),
                    (l_in.right(), l_in.top(), -tk, tk),
                    (l_in.left(), l_in.bottom(), tk, -tk),
                    (l_in.right(), l_in.bottom(), -tk, -tk),
                ):
                    p.drawLine(QPointF(cx0, cy0), QPointF(cx0 + dx, cy0))
                    p.drawLine(QPointF(cx0, cy0), QPointF(cx0, cy0 + dy))

            # SSR / SR 同頻 32° 精緻掃光
            if is_ssr or is_sr:
                self._draw_foil_sheen(p, cpath, loc, now, gold_ink if is_ssr else sr_ink, is_ssr=is_ssr)

            # 卡片頂列：序號／等級 ＋ 機率
            p.setFont(self._font(8, bold=True))
            if is_ssr:
                p.setPen(gold_ink)
                p.drawText(loc.adjusted(8, 7, -8, -(loc.height() - 23)), Qt.AlignLeft | Qt.AlignVCenter, "★ SSR")
            elif is_sr:
                p.setPen(sr_ink)
                p.drawText(loc.adjusted(8, 7, -8, -(loc.height() - 23)), Qt.AlignLeft | Qt.AlignVCenter, "◆ SR")
            else:
                p.setPen(pal["mut"])
                p.drawText(loc.adjusted(8, 7, -8, -(loc.height() - 23)), Qt.AlignLeft | Qt.AlignVCenter, f"{i + 1:02d}")

            p.setPen(QColor(pal["mut"].red(), pal["mut"].green(), pal["mut"].blue(), 195))
            p.setFont(self._font(8))
            p.drawText(loc.adjusted(8, 7, -8, -(loc.height() - 23)), Qt.AlignRight | Qt.AlignVCenter, f"{res.get('prob_pct', 0)}%")

            # 獎項主文字
            p.setFont(self._font(12 if cell_h >= 84 else 10, bold=True))
            p.setPen(QColor("#fff5d6") if (is_ssr and is_dark) else (QColor("#694a12") if is_ssr else pal["ink"]))
            p.drawText(loc.adjusted(8, 24, -8, -8), Qt.AlignCenter | Qt.TextWordWrap, str(res.get("name") or ""))

            # 翻開瞬間清透柔光閃過
            if age >= 0.0 and age < 0.25:
                fl_a = int(120 * max(0.0, 1.0 - (age - 0.12) / 0.13)) if age >= 0.12 else 95
                p.fillPath(cpath, QColor(255, 252, 242, max(0, min(140, fl_a))))
            p.restore()

        # 4. 底部極簡藝廊彙整列（純水平細線分隔，零厚重黑框）
        sum_top = stage.bottom() - summary_h - 4.0
        p.setPen(self._cosmetic_pen(QColor(pal["bd"].red(), pal["bd"].green(), pal["bd"].blue(), 155), 1.0))
        p.drawLine(QPointF(stage.x() + 24.0, sum_top), QPointF(stage.right() - 24.0, sum_top))

        sum_rect = QRectF(stage.x() + 24.0, sum_top + 6.0, stage.width() - 48.0, summary_h - 10.0)
        if self._phase in ("result_hold", "fade_out"):
            counts = Counter(r["name"] for r in results)
            prob_map = {r["name"]: float(r.get("prob_pct", 100.0)) for r in results}
            tier_map = {r["name"]: str(r.get("tier") or ("SSR" if r.get("is_rare") else "R")) for r in results}
            col_map = {r["name"]: str(r.get("color") or "#648394") for r in results}
            ordered = sorted(counts.items(), key=lambda kv: (prob_map.get(kv[0], 100.0), -kv[1]))

            p.setFont(self._font(9, bold=True))
            p.setPen(gold_ink if has_ssr else pal["mut"])
            p.drawText(QRectF(sum_rect.x(), sum_rect.y(), sum_rect.width(), 18.0), Qt.AlignLeft | Qt.AlignVCenter, f"SUMMARY  ·  本次 {n} 連抽彙整")

            pill_f = self._font(10, bold=True)
            p.setFont(pill_f)
            fm_p = QFontMetrics(pill_f)
            px = sum_rect.x()
            py = sum_rect.y() + 24.0
            pill_h = 25.0
            max_x = sum_rect.right()
            for nm, cnt in ordered:
                tr_t = tier_map.get(nm, "R")
                prefix = "★ " if tr_t == "SSR" else ("◆ " if tr_t == "SR" else "")
                label = f"{prefix}{nm} ×{cnt}"
                pw = fm_p.horizontalAdvance(label) + 26.0
                if px + pw > max_x and px > sum_rect.x() + 2.0:
                    px = sum_rect.x()
                    py += pill_h + 6.0
                    if py + pill_h > sum_rect.bottom():
                        break
                pr_rect = QRectF(px, py, min(pw, max_x - px), pill_h)
                pc = QColor(gold_ink if tr_t == "SSR" else (sr_ink if tr_t == "SR" else QColor(col_map.get(nm, "#648394"))))
                chip_bg = QColor("#2a2417" if is_dark else "#fbf6e8") if tr_t == "SSR" else (QColor("#20232a") if is_dark else QColor("#ffffff"))
                chip_bd = gold_ink if tr_t == "SSR" else (sr_ink if tr_t == "SR" else pal["bd"])
                p.setBrush(chip_bg)
                p.setPen(self._cosmetic_pen(chip_bd, 1.0))
                p.drawRect(pr_rect)
                p.setPen(Qt.NoPen)
                p.setBrush(pc)
                p.drawRect(QRectF(pr_rect.x() + 7.0, pr_rect.center().y() - 2.5, 5.0, 5.0))
                p.setPen(gold_ink if tr_t == "SSR" else pal["ink"])
                p.drawText(pr_rect.adjusted(16.0, 0, -6.0, 0), Qt.AlignLeft | Qt.AlignVCenter, label)
                px += pw + 8.0
        else:
            p.setFont(self._font(11, bold=False))
            p.setPen(pal["mut"])
            status_txt = "正在發牌就位…" if self._phase in ("fade_in", "gacha_summon") else f"正在逐張揭曉…  ({self._revealed_count} / {n})"
            p.drawText(sum_rect, Qt.AlignCenter, status_txt)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._drag_pos = event.globalPos() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_pos is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPos() - self._drag_pos)
            event.accept()
        else:
            self.setCursor(Qt.OpenHandCursor)

    def mouseReleaseEvent(self, _event) -> None:
        self._drag_pos = None

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(MAIN_STYLESHEET)
        act_s1 = menu.addAction("測試單抽轉盤 (1 次)")
        act_s10 = menu.addAction("測試十連抽揭曉 (10 次)")
        auto_h = bool(self._cfg().get("auto_hide_idle", True))
        act_mode = menu.addAction("切換為「常駐顯示轉盤」" if auto_h else "切換為「開轉才淡入（平時隱藏）」")
        menu.addSeparator()
        act_close = menu.addAction("關閉轉盤浮窗")
        chosen = menu.exec_(event.globalPos())
        if chosen == act_s1:
            self.engine.request_spin(1)
        elif chosen == act_s10:
            self.engine.request_spin(10)
        elif chosen == act_mode:
            self._cfg()["auto_hide_idle"] = not auto_h
            self.engine.save()
        elif chosen == act_close:
            self.close()

    def closeEvent(self, event) -> None:
        self._timer.stop()
        if self.main_app and hasattr(self.main_app, "on_wheel_obs_closed"):
            self.main_app.on_wheel_obs_closed()
        super().closeEvent(event)


# ==========================================
# 轉盤控制與方案管理視窗
# ==========================================
class WheelManagerDialog(QDialog):
    """非模態幸運轉盤控制中心：多方案管理、佔比／顏色編輯、1/5/10/N 連抽、SC 連動與歷史紀錄。"""

    def __init__(self, main_app, engine: WheelEngine, parent=None):
        super().__init__(parent)
        self.main_app = main_app
        self.engine = engine
        self._loading_ui = False

        self.setWindowTitle("[設定] 幸運轉盤與 SC 扭蛋系統")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.resize(840, 660)
        self.setMinimumSize(740, 560)
        self.setStyleSheet(MAIN_STYLESHEET)

        self._build_ui()
        self.load_cfg_to_ui()
        self._refresh_history_list()

        self.engine.config_changed.connect(self._on_external_cfg_changed)
        self.engine.history_changed.connect(self._refresh_history_list)

    def _cfg(self) -> dict:
        return self.engine.cfg()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        # 頂部方案選擇與 OBS 浮窗開關
        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        ico = QLabel()
        ico.setFixedSize(34, 34)
        ico.setAlignment(Qt.AlignCenter)
        ico.setPixmap(get_duotone_pixmap("sparkle", 19, "amber"))
        ico.setStyleSheet(
            f"background-color: {BG_ELEVATED}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px;"
        )
        hdr.addWidget(ico)

        self.cmb_preset = QComboBox()
        self.cmb_preset.setFixedHeight(32)
        self.cmb_preset.setMinimumWidth(170)
        self.cmb_preset.currentIndexChanged.connect(self._on_preset_selected)
        hdr.addWidget(self.cmb_preset, 1)

        btn_add_p = QPushButton(" 新增方案")
        btn_add_p.setIcon(get_duotone_icon("plus", 13, "blue"))
        btn_add_p.setFixedHeight(32)
        btn_add_p.setCursor(Qt.PointingHandCursor)
        btn_add_p.clicked.connect(self._on_add_preset)

        btn_ren_p = QPushButton("改名")
        btn_ren_p.setFixedHeight(32)
        btn_ren_p.setCursor(Qt.PointingHandCursor)
        btn_ren_p.clicked.connect(self._on_rename_preset)

        btn_del_p = QPushButton("刪除")
        btn_del_p.setFixedHeight(32)
        btn_del_p.setCursor(Qt.PointingHandCursor)
        btn_del_p.setStyleSheet(DANGER_BTN_STYLE)
        btn_del_p.clicked.connect(self._on_delete_preset)

        self.btn_obs_toggle = QPushButton(" 開啟轉盤浮窗 (OBS)")
        self.btn_obs_toggle.setIcon(get_duotone_icon("play", 14, "green"))
        self.btn_obs_toggle.setFixedHeight(32)
        self.btn_obs_toggle.setCursor(Qt.PointingHandCursor)
        self.btn_obs_toggle.setStyleSheet(SUCCESS_BTN_STYLE)
        self.btn_obs_toggle.clicked.connect(self._toggle_obs_window)

        hdr.addWidget(btn_add_p)
        hdr.addWidget(btn_ren_p)
        hdr.addWidget(btn_del_p)
        hdr.addWidget(self.btn_obs_toggle)
        root.addLayout(hdr)

        # 快速抽獎操作條（單抽轉盤 ＋ 5/10/自訂多連抽）
        spin_bar = make_card_frame()
        sb_h = QHBoxLayout(spin_bar)
        sb_h.setContentsMargins(12, 9, 12, 9)
        sb_h.setSpacing(8)

        self.btn_spin_1 = QPushButton(" 單抽轉盤 (1 次)")
        self.btn_spin_1.setIcon(get_duotone_icon("play", 14, "green"))
        self.btn_spin_1.setFixedHeight(36)
        self.btn_spin_1.setCursor(Qt.PointingHandCursor)
        self.btn_spin_1.setStyleSheet(SUCCESS_BTN_STYLE)
        self.btn_spin_1.clicked.connect(lambda: self._trigger_spin(1))

        self.btn_spin_5 = QPushButton(" 5 連抽")
        self.btn_spin_5.setIcon(get_duotone_icon("sparkle", 13, "blue"))
        self.btn_spin_5.setFixedHeight(36)
        self.btn_spin_5.setCursor(Qt.PointingHandCursor)
        self.btn_spin_5.setStyleSheet(PRIMARY_BTN_STYLE)
        self.btn_spin_5.clicked.connect(lambda: self._trigger_spin(5))

        self.btn_spin_10 = QPushButton(" 10 連抽")
        self.btn_spin_10.setIcon(get_duotone_icon("crown", 13, "amber"))
        self.btn_spin_10.setFixedHeight(36)
        self.btn_spin_10.setCursor(Qt.PointingHandCursor)
        self.btn_spin_10.setStyleSheet(AMBER_BTN_STYLE)
        self.btn_spin_10.clicked.connect(lambda: self._trigger_spin(10))

        self.spn_custom_n = QSpinBox()
        self.spn_custom_n.setRange(1, 30)
        self.spn_custom_n.setValue(3)
        self.spn_custom_n.setSuffix(" 抽")
        self.spn_custom_n.setFixedSize(76, 36)

        self.btn_spin_custom = QPushButton(" 自訂開轉")
        self.btn_spin_custom.setIcon(get_duotone_icon("sparkle", 13, "purple"))
        self.btn_spin_custom.setFixedHeight(36)
        self.btn_spin_custom.setCursor(Qt.PointingHandCursor)
        self.btn_spin_custom.setStyleSheet(PURPLE_BTN_STYLE)
        self.btn_spin_custom.clicked.connect(lambda: self._trigger_spin(int(self.spn_custom_n.value())))

        sb_h.addWidget(self.btn_spin_1, 2)
        sb_h.addWidget(self.btn_spin_5, 1)
        sb_h.addWidget(self.btn_spin_10, 1)
        sb_h.addWidget(self.spn_custom_n)
        sb_h.addWidget(self.btn_spin_custom, 1)
        root.addWidget(spin_bar)

        # 三分頁主區
        tabs = QTabWidget()
        tabs.setStyleSheet(SUB_TAB_STYLE)

        # === Tab 1: 選項、佔比與顏色 ===
        tab_items = QWidget()
        iv = QVBoxLayout(tab_items)
        iv.setContentsMargins(10, 10, 10, 10)
        iv.setSpacing(8)

        opt_top = QHBoxLayout()
        opt_top.setSpacing(10)
        self.chk_remove_on_win = QCheckBox("抽中後不放回（自動移除該選項，避免重複抽中）")
        self.chk_remove_on_win.stateChanged.connect(self._on_remove_on_win_changed)

        self.btn_restore_removed = QPushButton(" 還原已移除 (0)")
        self.btn_restore_removed.setIcon(get_duotone_icon("refresh", 13, "cyan"))
        self.btn_restore_removed.setFixedHeight(28)
        self.btn_restore_removed.setCursor(Qt.PointingHandCursor)
        self.btn_restore_removed.clicked.connect(self._on_restore_removed)

        opt_top.addWidget(self.chk_remove_on_win, 1)
        opt_top.addWidget(self.btn_restore_removed)
        iv.addLayout(opt_top)

        self.items_table = QTableWidget(0, 4)
        self.items_table.setHorizontalHeaderLabels(["獎項 / 選項名稱", "權重數值", "實際佔比 (%)", "扇形顏色（點擊更換）"])
        self.items_table.verticalHeader().setVisible(False)
        self.items_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.items_table.setColumnWidth(1, 100)
        self.items_table.setColumnWidth(2, 104)
        self.items_table.setColumnWidth(3, 150)
        self.items_table.setStyleSheet(
            f"QTableWidget {{ background-color: {BG_MANTLE}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; }}"
            "QTableWidget::item { padding: 4px 8px; }"
        )
        self.items_table.itemChanged.connect(self._on_table_item_changed)
        self.items_table.cellClicked.connect(self._on_table_cell_clicked)
        iv.addWidget(self.items_table, 1)

        item_btns = QHBoxLayout()
        item_btns.setSpacing(6)
        btn_add_i = QPushButton(" 新增選項")
        btn_add_i.setIcon(get_duotone_icon("plus", 13, "blue"))
        btn_add_i.setFixedHeight(32)
        btn_add_i.setCursor(Qt.PointingHandCursor)
        btn_add_i.clicked.connect(self._add_item_row)

        btn_del_i = QPushButton(" 刪除選取")
        btn_del_i.setIcon(get_duotone_icon("trash", 13, "rose"))
        btn_del_i.setFixedHeight(32)
        btn_del_i.setCursor(Qt.PointingHandCursor)
        btn_del_i.setStyleSheet(DANGER_BTN_STYLE)
        btn_del_i.clicked.connect(self._del_item_row)

        btn_eq_w = QPushButton("均分佔比")
        btn_eq_w.setFixedHeight(32)
        btn_eq_w.setCursor(Qt.PointingHandCursor)
        btn_eq_w.clicked.connect(self._equalize_weights)

        self.cmb_palette = QComboBox()
        self.cmb_palette.setFixedHeight(32)
        self.cmb_palette.setToolTip("滑鼠停在選項上即可即時預覽該轉盤配色方案")
        self.cmb_palette.addItems(list(WHEEL_PALETTE_THEMES.keys()))
        self._attach_palette_hover_preview(self.cmb_palette)
        btn_apply_pal = QPushButton("一鍵套用配色")
        btn_apply_pal.setFixedHeight(32)
        btn_apply_pal.setCursor(Qt.PointingHandCursor)
        btn_apply_pal.clicked.connect(self._apply_selected_palette)

        item_btns.addWidget(btn_add_i)
        item_btns.addWidget(btn_del_i)
        item_btns.addWidget(btn_eq_w)
        item_btns.addStretch()
        item_btns.addWidget(self.cmb_palette)
        item_btns.addWidget(btn_apply_pal)
        iv.addLayout(item_btns)

        # === Tab 2: SC 斗內觸發與音效外觀設定 ===
        tab_cfg_scroll = QScrollArea()
        tab_cfg_scroll.setWidgetResizable(True)
        tab_cfg_scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        tab_cfg = QWidget()
        cv = QVBoxLayout(tab_cfg)
        cv.setContentsMargins(10, 10, 10, 10)
        cv.setSpacing(12)

        # 卡片 A：SC 斗內自動觸發
        sc_card = make_card_frame()
        scv = QVBoxLayout(sc_card)
        scv.setContentsMargins(14, 12, 14, 12)
        scv.setSpacing(8)

        lbl_sc_h = QLabel("SC 贊助自動觸發設定（確定斗內動畫播畢後才自動淡入開轉）")
        lbl_sc_h.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {ACCENT_YELLOW};")
        scv.addWidget(lbl_sc_h)

        self.chk_sc_enabled = QCheckBox("啟用單筆 SC 贊助達標自動啟動轉盤")
        self.chk_sc_enabled.stateChanged.connect(self._on_settings_changed)
        scv.addWidget(self.chk_sc_enabled)

        sc_row = QHBoxLayout()
        sc_row.setSpacing(8)
        self.spn_sc_unit = QSpinBox()
        self.spn_sc_unit.setRange(10, 100000)
        self.spn_sc_unit.setSingleStep(50)
        self.spn_sc_unit.setPrefix("NT$ ")
        self.spn_sc_unit.setFixedHeight(30)
        self.spn_sc_unit.valueChanged.connect(self._on_settings_changed)

        self.spn_sc_max = QSpinBox()
        self.spn_sc_max.setRange(1, 30)
        self.spn_sc_max.setSuffix(" 次")
        self.spn_sc_max.setFixedSize(88, 30)
        self.spn_sc_max.valueChanged.connect(self._on_settings_changed)

        sc_row.addWidget(QLabel("每滿金額轉 1 次："))
        sc_row.addWidget(self.spn_sc_unit, 1)
        sc_row.addWidget(QLabel("單筆上限："))
        sc_row.addWidget(self.spn_sc_max)
        scv.addLayout(sc_row)

        self.chk_sc_auto_open = QCheckBox("收到達標贊助時，若 OBS 轉盤浮窗尚未開啟則自動開啟")
        self.chk_sc_auto_open.stateChanged.connect(self._on_settings_changed)
        scv.addWidget(self.chk_sc_auto_open)
        cv.addWidget(sc_card)

        # 卡片 B：顯示模式、動畫時間與音效
        an_card = make_card_frame()
        anv = QVBoxLayout(an_card)
        anv.setContentsMargins(14, 12, 14, 12)
        anv.setSpacing(9)

        lbl_an_h = QLabel("OBS 顯示模式、動畫與內建音效")
        lbl_an_h.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {ACCENT_CYAN};")
        anv.addWidget(lbl_an_h)

        self.chk_auto_hide = QCheckBox("平時自動隱藏（開轉時淡入，揭曉完自動淡出；取消勾選則常駐於 OBS 畫面）")
        self.chk_auto_hide.stateChanged.connect(self._on_settings_changed)
        anv.addWidget(self.chk_auto_hide)

        t_row = QHBoxLayout()
        t_row.setSpacing(8)
        self.spn_spin_sec = QDoubleSpinBox()
        self.spn_spin_sec.setRange(2.5, 10.0)
        self.spn_spin_sec.setSingleStep(0.5)
        self.spn_spin_sec.setSuffix(" 秒")
        self.spn_spin_sec.setFixedSize(90, 28)
        self.spn_spin_sec.valueChanged.connect(self._on_settings_changed)

        self.spn_hold_sec = QDoubleSpinBox()
        self.spn_hold_sec.setRange(2.0, 15.0)
        self.spn_hold_sec.setSingleStep(0.5)
        self.spn_hold_sec.setSuffix(" 秒")
        self.spn_hold_sec.setFixedSize(90, 28)
        self.spn_hold_sec.valueChanged.connect(self._on_settings_changed)

        t_row.addWidget(QLabel("單抽旋轉秒數："))
        t_row.addWidget(self.spn_spin_sec)
        t_row.addSpacing(12)
        t_row.addWidget(QLabel("結果停留秒數："))
        t_row.addWidget(self.spn_hold_sec)
        t_row.addStretch()
        anv.addLayout(t_row)

        snd_row = QHBoxLayout()
        snd_row.setSpacing(8)
        self.chk_sound = QCheckBox("啟用木質指針答答聲與立體聲慶祝音效")
        self.chk_sound.stateChanged.connect(self._on_settings_changed)
        self.sld_sound_vol = QSlider(Qt.Horizontal)
        self.sld_sound_vol.setRange(0, 100)
        self.sld_sound_vol.valueChanged.connect(self._on_sound_vol_changed)
        self.lbl_sound_vol = QLabel("65%")
        self.lbl_sound_vol.setFixedWidth(38)
        self.lbl_sound_vol.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        snd_row.addWidget(self.chk_sound)
        snd_row.addWidget(self.sld_sound_vol, 1)
        snd_row.addWidget(self.lbl_sound_vol)
        anv.addLayout(snd_row)

        # 尺寸、字體與 4 主題色票
        sz_row = QHBoxLayout()
        sz_row.setSpacing(8)
        self.sld_wheel_sz = QSlider(Qt.Horizontal)
        self.sld_wheel_sz.setRange(300, 620)
        self.spn_wheel_sz = QSpinBox()
        self.spn_wheel_sz.setRange(300, 620)
        self.spn_wheel_sz.setSuffix(" px")
        self.spn_wheel_sz.setFixedSize(82, 28)
        self.sld_wheel_sz.valueChanged.connect(lambda v: (self.spn_wheel_sz.blockSignals(True), self.spn_wheel_sz.setValue(v), self.spn_wheel_sz.blockSignals(False), self._on_settings_changed()))
        self.spn_wheel_sz.valueChanged.connect(lambda v: (self.sld_wheel_sz.blockSignals(True), self.sld_wheel_sz.setValue(v), self.sld_wheel_sz.blockSignals(False), self._on_settings_changed()))

        self.cmb_font = QComboBox()
        self.cmb_font.setFixedHeight(28)
        self.cmb_font.setMaxVisibleItems(16)
        self.cmb_font.addItems(QFontDatabase().families())
        self.cmb_font.currentIndexChanged.connect(self._on_settings_changed)

        sz_row.addWidget(QLabel("轉盤直徑："))
        sz_row.addWidget(self.sld_wheel_sz, 1)
        sz_row.addWidget(self.spn_wheel_sz)
        sz_row.addWidget(QLabel("字體："))
        sz_row.addWidget(self.cmb_font, 1)
        anv.addLayout(sz_row)

        col_row = QHBoxLayout()
        col_row.setSpacing(6)
        self._color_btns: Dict[str, QPushButton] = {}
        for key, label in (
            ("bg_color", "畫板紙色"),
            ("border_color", "外框線色"),
            ("pointer_color", "指針／強調色"),
            ("text_color", "文字色"),
        ):
            b = QPushButton(f" {label}")
            b.setFixedHeight(32)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _c=False, k=key: self._pick_theme_color(k))
            self._color_btns[key] = b
            col_row.addWidget(b, 1)
        anv.addLayout(col_row)

        # 版型選擇（對齊其他 OBS 工具的藝廊畫冊外框）
        fr_row = QHBoxLayout()
        fr_row.setSpacing(8)
        self.cmb_frame_style = QComboBox()
        self.cmb_frame_style.setFixedHeight(28)
        for code, lbl in FRAME_STYLE_OPTIONS:
            self.cmb_frame_style.addItem(lbl, code)
        self.cmb_frame_style.currentIndexChanged.connect(self._on_settings_changed)
        attach_frame_style_hover_preview(self.cmb_frame_style, get_colors_fn=self._cfg)
        fr_row.addWidget(QLabel("展框版型："))
        fr_row.addWidget(self.cmb_frame_style, 1)
        anv.addLayout(fr_row)

        cv.addWidget(an_card)
        cv.addStretch()
        tab_cfg_scroll.setWidget(tab_cfg)

        # === Tab 3: 本場中獎紀錄 ===
        tab_hist = QWidget()
        hv = QVBoxLayout(tab_hist)
        hv.setContentsMargins(10, 10, 10, 10)
        hv.setSpacing(8)

        self.hist_list = QListWidget()
        self.hist_list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.hist_list.setStyleSheet(
            f"QListWidget {{ background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; "
            f"border-radius: 0px; padding: 6px; color: {TEXT_PRIMARY}; font-size: 12px; }}"
        )
        hv.addWidget(self.hist_list, 1)

        h_btns = QHBoxLayout()
        h_btns.setSpacing(8)
        btn_copy_hist = QPushButton(" 複製全部紀錄")
        btn_copy_hist.setIcon(get_duotone_icon("copy", 13, "blue"))
        btn_copy_hist.setFixedHeight(30)
        btn_copy_hist.setCursor(Qt.PointingHandCursor)
        btn_copy_hist.clicked.connect(self._copy_history)
        btn_clr_hist = QPushButton("清空紀錄")
        btn_clr_hist.setFixedHeight(30)
        btn_clr_hist.setCursor(Qt.PointingHandCursor)
        btn_clr_hist.clicked.connect(self._clear_history)
        h_btns.addStretch()
        h_btns.addWidget(btn_copy_hist)
        h_btns.addWidget(btn_clr_hist)
        hv.addLayout(h_btns)

        tabs.addTab(tab_items, get_duotone_icon("palette", 14, "cyan"), " 選項與佔比配色")
        tabs.addTab(tab_cfg_scroll, get_duotone_icon("settings", 14, "amber"), " SC 連動與外觀音效")
        tabs.addTab(tab_hist, get_duotone_icon("crown", 14, "green"), " 本場中獎紀錄")
        root.addWidget(tabs, 1)

    def update_obs_btn_state(self, is_open: bool) -> None:
        if is_open:
            self.btn_obs_toggle.setText(" 關閉轉盤浮窗")
            self.btn_obs_toggle.setIcon(get_duotone_icon("stop", 14, "rose"))
            self.btn_obs_toggle.setProperty("_ytsc_dark_qss", STOP_BTN_STYLE)
            self.btn_obs_toggle.setStyleSheet(remap_stylesheet_for_theme(STOP_BTN_STYLE))
        else:
            self.btn_obs_toggle.setText(" 開啟轉盤浮窗 (OBS)")
            self.btn_obs_toggle.setIcon(get_duotone_icon("play", 14, "green"))
            self.btn_obs_toggle.setProperty("_ytsc_dark_qss", SUCCESS_BTN_STYLE)
            self.btn_obs_toggle.setStyleSheet(remap_stylesheet_for_theme(SUCCESS_BTN_STYLE))

    def _toggle_obs_window(self) -> None:
        if self.main_app and hasattr(self.main_app, "toggle_wheel_obs"):
            self.main_app.toggle_wheel_obs()

    def _trigger_spin(self, count: int) -> None:
        if self.main_app and hasattr(self.main_app, "ensure_wheel_obs_open"):
            self.main_app.ensure_wheel_obs_open()
        self.engine.request_spin(count=count)

    def _on_external_cfg_changed(self) -> None:
        if not self._loading_ui:
            self.load_cfg_to_ui()

    def load_cfg_to_ui(self) -> None:
        c = self._cfg()
        self._loading_ui = True
        try:
            self.cmb_preset.blockSignals(True)
            self.cmb_preset.clear()
            for pr in c["presets"]:
                self.cmb_preset.addItem(str(pr.get("name") or "未命名方案"))
            self.cmb_preset.setCurrentIndex(int(c.get("active_preset_idx", 0) or 0))
            self.cmb_preset.blockSignals(False)

            pr = self.engine.active_preset()
            self.chk_remove_on_win.setChecked(bool(pr.get("remove_on_win", False)))
            rem_cnt = len(pr.get("removed_items") or [])
            self.btn_restore_removed.setText(f" 還原已移除 ({rem_cnt})")
            self.btn_restore_removed.setEnabled(rem_cnt > 0)
            self._populate_items_table(pr.get("items") or [])

            self.chk_sc_enabled.setChecked(bool(c.get("sc_enabled", False)))
            self.spn_sc_unit.setValue(max(10, int(c.get("sc_unit_twd", 150) or 150)))
            self.spn_sc_max.setValue(max(1, min(30, int(c.get("sc_max_spins", 10) or 10))))
            self.chk_sc_auto_open.setChecked(bool(c.get("sc_auto_open_obs", False)))

            self.chk_auto_hide.setChecked(bool(c.get("auto_hide_idle", True)))
            self.spn_spin_sec.setValue(float(c.get("spin_duration_sec", 5.0) or 5.0))
            self.spn_hold_sec.setValue(float(c.get("result_hold_sec", 5.5) or 5.5))
            self.chk_sound.setChecked(bool(c.get("sound_enabled", True)))
            vol = int(c.get("sound_volume", 65) or 0)
            self.sld_sound_vol.setValue(vol)
            self.lbl_sound_vol.setText(f"{vol}%")

            wsz = int(c.get("wheel_size", 450) or 450)
            self.sld_wheel_sz.setValue(wsz)
            self.spn_wheel_sz.setValue(wsz)
            fam = str(c.get("font_family") or resolve_bundled_default_font())
            fidx = self.cmb_font.findText(fam, Qt.MatchFixedString)
            if fidx >= 0:
                self.cmb_font.setCurrentIndex(fidx)
            if hasattr(self, "cmb_frame_style"):
                fi = self.cmb_frame_style.findData(str(c.get("frame_style") or "ed_gallery"))
                if fi >= 0:
                    self.cmb_frame_style.setCurrentIndex(fi)

            for key, btn in self._color_btns.items():
                col = str(c.get(key) or "#f2f1ef")
                btn.setIcon(make_swatch_icon(col))
                btn.setIconSize(QSize(14, 14))
                btn.setToolTip(f"目前色碼：{col.upper()}")
        finally:
            self._loading_ui = False

    def _populate_items_table(self, items: List[dict]) -> None:
        self.items_table.blockSignals(True)
        probs = self.engine.compute_item_probs(items)
        self.items_table.setRowCount(len(items))
        for i, it in enumerate(items):
            it_name = QTableWidgetItem(str(it.get("name") or ""))
            w_val = float(it.get("weight", 10.0) or 0.0)
            it_w = QTableWidgetItem(f"{w_val:g}")
            it_w.setTextAlignment(Qt.AlignCenter)

            it_pct = QTableWidgetItem(f"{probs[i]:.1f}%")
            it_pct.setTextAlignment(Qt.AlignCenter)
            it_pct.setFlags(it_pct.flags() & ~Qt.ItemIsEditable)
            from theme import theme_hex
            raw_pct_col = ACCENT_YELLOW if probs[i] <= 12.0 else ACCENT_CYAN
            it_pct.setData(Qt.UserRole + 99, raw_pct_col)
            it_pct.setForeground(QColor(theme_hex(raw_pct_col)))

            hex_c = str(it.get("color") or "#648394").upper()
            it_col = QTableWidgetItem(f" {hex_c}")
            it_col.setIcon(make_swatch_icon(hex_c))
            it_col.setFlags(it_col.flags() & ~Qt.ItemIsEditable)

            self.items_table.setItem(i, 0, it_name)
            self.items_table.setItem(i, 1, it_w)
            self.items_table.setItem(i, 2, it_pct)
            self.items_table.setItem(i, 3, it_col)
        self.items_table.blockSignals(False)

    def _on_table_item_changed(self, item: QTableWidgetItem) -> None:
        if self._loading_ui:
            return
        row, col = item.row(), item.column()
        items = self.engine.active_preset().get("items") or []
        if not (0 <= row < len(items)):
            return
        if col == 0:
            items[row]["name"] = item.text().strip() or "未命名"
        elif col == 1:
            try:
                val = max(0.1, float(item.text().strip()))
            except ValueError:
                val = max(0.1, float(items[row].get("weight", 10.0) or 10.0))
            items[row]["weight"] = round(val, 2)
        else:
            return
        self._loading_ui = True
        try:
            self._populate_items_table(items)
            self.engine.save()
        finally:
            self._loading_ui = False

    def _on_table_cell_clicked(self, row: int, col: int) -> None:
        if col != 3:
            return
        items = self.engine.active_preset().get("items") or []
        if not (0 <= row < len(items)):
            return
        cur = QColor(str(items[row].get("color") or "#648394"))
        chosen = QColorDialog.getColor(cur, self, "選擇該選項扇形顏色")
        if chosen.isValid():
            items[row]["color"] = chosen.name()
            self._loading_ui = True
            try:
                self._populate_items_table(items)
                self.engine.save()
            finally:
                self._loading_ui = False

    def _add_item_row(self) -> None:
        items = self.engine.active_preset().setdefault("items", [])
        pal = WHEEL_PALETTE_THEMES.get(self.cmb_palette.currentText(), WHEEL_PALETTE_THEMES["莫蘭迪藝廊"])
        items.append({
            "name": f"新選項 {len(items) + 1}",
            "weight": 10.0,
            "color": pal[len(items) % len(pal)],
        })
        self.engine.save()
        self.load_cfg_to_ui()

    def _del_item_row(self) -> None:
        row = self.items_table.currentRow()
        items = self.engine.active_preset().get("items") or []
        if 0 <= row < len(items):
            if len(items) <= 1:
                if self.main_app and hasattr(self.main_app, "show_toast"):
                    self.main_app.show_toast("轉盤至少需要保留 1 個選項")
                return
            items.pop(row)
            self.engine.save()
            self.load_cfg_to_ui()

    def _equalize_weights(self) -> None:
        items = self.engine.active_preset().get("items") or []
        if not items:
            return
        eq = round(100.0 / float(len(items)), 2)
        for it in items:
            it["weight"] = eq
        self.engine.save()
        self.load_cfg_to_ui()

    def _attach_palette_hover_preview(self, cmb: QComboBox) -> None:
        """為幸運轉盤配色下拉選單掛載迷你轉盤色環與色票預覽浮窗。"""
        def _render(p: QPainter, rect: QRectF, idx: int, _elapsed: float) -> None:
            pal_name = str(cmb.itemText(idx) or "")
            cols = WHEEL_PALETTE_THEMES.get(pal_name) or next(iter(WHEEL_PALETTE_THEMES.values()))
            fam = resolve_bundled_default_font()

            p.fillRect(rect, QColor(20, 22, 28, 242))
            p.setPen(QPen(QColor(186, 178, 166, 145), 1.0))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 4.0, 4.0)

            p.setFont(QFont(fam, 8, QFont.Bold))
            p.setPen(QColor("#b8b2a6"))
            p.drawText(QRectF(rect.x() + 10, rect.y() + 6, rect.width() - 20, 16), Qt.AlignLeft | Qt.AlignVCenter, f"配色預覽 · {pal_name}")

            # 左側迷你轉盤色環（對齊中間色環＋極細邊框視覺）
            cx = rect.x() + 56.0
            cy = rect.y() + 72.0
            r_out = 36.0
            r_in = 17.0
            n = max(1, len(cols))
            span = 360.0 / float(n)
            outer_box = QRectF(cx - r_out, cy - r_out, r_out * 2, r_out * 2)
            inner_box = QRectF(cx - r_in, cy - r_in, r_in * 2, r_in * 2)
            for si, hex_c in enumerate(cols):
                a0 = 90.0 - si * span
                p.setPen(QPen(QColor(hex_c), 1.6))
                p.setBrush(QColor(246, 245, 242) if si % 2 == 0 else QColor(235, 233, 228))
                p.drawPie(outer_box, int(a0 * 16), int(-span * 16))
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(hex_c))
                p.drawPie(inner_box, int(a0 * 16), int(-span * 16))
            p.setBrush(QColor("#1e2028"))
            p.setPen(QPen(QColor("#dcd8ce"), 1.0))
            p.drawEllipse(QPointF(cx, cy), 6.5, 6.5)

            # 右側 2×3 色票方塊
            sx0 = rect.x() + 108.0
            sy0 = rect.y() + 38.0
            for ci, hex_c in enumerate(cols[:6]):
                col_i = ci % 3
                row_i = ci // 3
                bx = sx0 + col_i * 48.0
                by = sy0 + row_i * 36.0
                sw_r = QRectF(bx, by, 40.0, 26.0)
                p.setPen(QPen(QColor(255, 255, 255, 55), 0.9))
                p.setBrush(QColor(hex_c))
                p.drawRoundedRect(sw_r, 3.0, 3.0)

        attach_combo_hover_preview(cmb, render_fn=_render, size=(266, 122), animate_fps=0)

    def _apply_selected_palette(self) -> None:
        items = self.engine.active_preset().get("items") or []
        pal = WHEEL_PALETTE_THEMES.get(self.cmb_palette.currentText(), WHEEL_PALETTE_THEMES["莫蘭迪藝廊"])
        for i, it in enumerate(items):
            it["color"] = pal[i % len(pal)]
        self.engine.save()
        self.load_cfg_to_ui()

    def _on_remove_on_win_changed(self, state: int) -> None:
        if self._loading_ui:
            return
        self.engine.active_preset()["remove_on_win"] = state == Qt.Checked
        self.engine.save()

    def _on_restore_removed(self) -> None:
        n = self.engine.restore_removed_items()
        if n > 0 and self.main_app and hasattr(self.main_app, "show_toast"):
            self.main_app.show_toast(f"已還原 {n} 個被抽中移除的選項")
        self.load_cfg_to_ui()

    def _on_preset_selected(self, idx: int) -> None:
        if self._loading_ui or idx < 0:
            return
        self.engine.select_preset(idx)
        self.load_cfg_to_ui()

    def _on_add_preset(self) -> None:
        name, ok = QInputDialog.getText(self, "新增轉盤方案", "請輸入新方案名稱：", text="自訂轉盤")
        if ok and name.strip():
            self.engine.add_preset(name.strip())
            self.load_cfg_to_ui()

    def _on_rename_preset(self) -> None:
        cur_name = str(self.engine.active_preset().get("name") or "")
        name, ok = QInputDialog.getText(self, "重新命名方案", "請輸入新名稱：", text=cur_name)
        if ok and name.strip():
            self.engine.rename_active_preset(name.strip())
            self.load_cfg_to_ui()

    def _on_delete_preset(self) -> None:
        if len(self._cfg()["presets"]) <= 1:
            if self.main_app and hasattr(self.main_app, "show_toast"):
                self.main_app.show_toast("至少需保留一組轉盤方案")
            return
        cur = str(self.engine.active_preset().get("name") or "")
        if QMessageBox.question(self, "刪除方案", f"確定要刪除轉盤方案「{cur}」嗎？", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            self.engine.delete_active_preset()
            self.load_cfg_to_ui()

    def _on_sound_vol_changed(self, val: int) -> None:
        self.lbl_sound_vol.setText(f"{val}%")
        if not self._loading_ui:
            self._cfg()["sound_volume"] = int(val)
            self.engine.save()

    def _on_settings_changed(self, *_args) -> None:
        if self._loading_ui:
            return
        c = self._cfg()
        c["sc_enabled"] = bool(self.chk_sc_enabled.isChecked())
        c["sc_unit_twd"] = int(self.spn_sc_unit.value())
        c["sc_max_spins"] = int(self.spn_sc_max.value())
        c["sc_auto_open_obs"] = bool(self.chk_sc_auto_open.isChecked())
        c["auto_hide_idle"] = bool(self.chk_auto_hide.isChecked())
        c["spin_duration_sec"] = round(float(self.spn_spin_sec.value()), 1)
        c["result_hold_sec"] = round(float(self.spn_hold_sec.value()), 1)
        c["sound_enabled"] = bool(self.chk_sound.isChecked())
        c["wheel_size"] = int(self.spn_wheel_sz.value())
        c["font_family"] = self.cmb_font.currentText()
        if hasattr(self, "cmb_frame_style"):
            c["frame_style"] = str(self.cmb_frame_style.currentData() or "ed_gallery")
        self.engine.save()

    def _pick_theme_color(self, key: str) -> None:
        c = self._cfg()
        cur = QColor(str(c.get(key) or "#dfd4bf"))
        chosen = QColorDialog.getColor(cur, self, "選擇顏色")
        if chosen.isValid():
            c[key] = chosen.name()
            self._color_btns[key].setIcon(make_swatch_icon(chosen.name()))
            self._color_btns[key].setToolTip(f"目前色碼：{chosen.name().upper()}")
            self.engine.save()

    def _refresh_history_list(self) -> None:
        self.hist_list.clear()
        for h in self.engine.history:
            ts = h.get("timestamp", "")
            trig = f"[SC {h['trigger_by']}] " if h.get("trigger_by") else ""
            res = h.get("results") or []
            if len(res) == 1:
                summary = f"單抽 → 【{res[0]['name']}】"
            else:
                cnts = Counter(r["name"] for r in res)
                summary = f"{len(res)} 連抽 → " + "、".join(f"{k}×{v}" for k, v in cnts.items())
            self.hist_list.addItem(f"{ts}  {trig}({h.get('preset_name', '')})  {summary}")

    def _copy_history(self) -> None:
        lines = [self.hist_list.item(i).text() for i in range(self.hist_list.count())]
        if not lines:
            return
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText("\n".join(lines))
        if self.main_app and hasattr(self.main_app, "show_toast"):
            self.main_app.show_toast("已複製轉盤中獎紀錄至剪貼簿")

    def _clear_history(self) -> None:
        self.engine.history.clear()
        self._refresh_history_list()
