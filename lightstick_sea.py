"""
「歌回應援手燈海」— 真實音樂節拍連動 ＋ 自訂偵測詞觀眾應援浮窗 (YTSC Studio v1.1)：
1. LightstickSeaEngine    — 監聽自訂應援偵測詞／表情貼圖／SC，支援觀眾自選燈色、連刷星光浪潮與歌回真實頻譜節拍同步
2. OBSLightstickSeaWindow — 60 FPS 透明雙層景深手燈海 OBS 浮窗（[OBS 畫面] 歌回應援手燈海）
3. LightstickSeaDialog    — 自訂偵測詞編輯器、節拍靈敏度、燈色盤、即時 60 FPS 預覽與一鍵示範工作室
"""
import math
import os
import random
import re
import time
from typing import Dict, List, Optional, Tuple

from PyQt5.QtCore import QObject, QPoint, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import (
    QColor,
    QFont,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSlider,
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
    BORDER_SUBTLE,
    CYAN_BTN_STYLE,
    MAIN_STYLESHEET,
    PRIMARY_BTN_STYLE,
    PURPLE_BTN_STYLE,
    STOP_BTN_STYLE,
    SUCCESS_BTN_STYLE,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SUB,
    apply_theme_to_widget,
    make_card_frame,
    remap_stylesheet_for_theme,
)
from utils import format_display_name

PALETTE_MODES: List[Tuple[str, str, List[str]]] = [
    (
        "gallery_pastel",
        "藝廊莫蘭迪（低飽和霧光・推薦）",
        ["#c49aa3", "#8fa8bf", "#ccb88f", "#8fab9c", "#a99bb8", "#c4a38d", "#8aaeb0"],
    ),
    (
        "warm_gold",
        "微光香檳（低飽和暖金）",
        ["#ccb88f", "#c4a782", "#d9ccb0", "#b89b7e", "#c9ba9b"],
    ),
    (
        "ocean_aurora",
        "靜謐霧藍（低飽和冷調）",
        ["#8fa8bf", "#8eb0b5", "#a3adc2", "#9aa0ba", "#8caea4"],
    ),
    (
        "concert_vivid",
        "柔彩演唱會（中低飽和多色）",
        ["#cf8fa2", "#84aac9", "#d4be85", "#86b89a", "#ad93c4", "#cf9e80"],
    ),
]

_COLOR_KEYWORD_MAP: List[Tuple[str, str]] = [
    ("粉紅", "#c49aa3"),
    ("粉", "#c49aa3"),
    ("櫻花", "#cfaab2"),
    ("紅", "#b88288"),
    ("橘", "#c4a087"),
    ("橙", "#c4a087"),
    ("金", "#ccb88f"),
    ("黃", "#cfc295"),
    ("綠", "#8fab9c"),
    ("薄荷", "#8eb0ab"),
    ("青", "#8aaeb0"),
    ("藍", "#8fa8bf"),
    ("紫", "#a99bb8"),
    ("白", "#dcdfe6"),
]

_HEX_COLOR_RE = re.compile(r"#([0-9a-fA-F]{6})\b")

KEYWORD_PRESETS: List[Tuple[str, str]] = [
    ("歌回經典", "!應援, 888, 安可, 打call, 好聽, 拍手, 尖叫, 👏, 🔥, ✨, 🎤"),
    ("純指令模式", "!應援, !手燈, !call"),
    ("全場嗨歌", "!應援, 888, 666, 安可, 好聽, 好強, 神回, 最棒, 衝, 👏, 🔥, ✨, 💖, 🎶"),
]

_DEMO_NAMES = [
    "星光觀眾A",
    "音符聽眾B",
    "前排應援C",
    "夜空聽眾D",
    "旋律旅人E",
    "和弦聽眾F",
    "舞台觀眾G",
    "節拍應援H",
]


def parse_trigger_keywords(raw: str) -> List[str]:
    parts = re.split(r"[,，、;\n]+", str(raw or ""))
    out: List[str] = []
    seen = set()
    for p in parts:
        tok = p.strip()
        if not tok:
            continue
        low = tok.lower()
        if low not in seen:
            seen.add(low)
            out.append(tok)
    return out


def get_lightstick_cfg(main_app) -> dict:
    prof = (
        main_app.get_active_profile()
        if main_app and hasattr(main_app, "get_active_profile") and hasattr(main_app, "active_slot")
        else {}
    )
    cfg = prof.setdefault("lightstick_cfg", {})
    defaults = {
        "enabled": True,
        "trigger_keywords": KEYWORD_PRESETS[0][1],
        "trigger_any_emote": True,
        "trigger_on_sc": True,
        "beat_sync_enabled": True,
        "beat_sensitivity": 130,  # 50 ~ 250 (%)
        "transparent_stage": True,  # 純透明懸浮手燈海（無外框底板）
        "show_names": True,
        "max_sticks": 32,
        "stay_seconds": 180,
        "surge_threshold": 6,
        "palette_mode": "gallery_pastel",
        "frame_style": "ed_gallery",
        "bg_color": "#14161b",
        "border_color": "#383d47",
        "accent_color": "#e0c58f",
        "text_color": "#f4f2ec",
        "muted_color": "#a8aeb8",
        "font_family": resolve_bundled_default_font(),
        "bg_opacity": 82,
    }
    for k, v in defaults.items():
        if k not in cfg:
            cfg[k] = v
    return cfg


def _get_palette_colors(mode: str) -> List[str]:
    for key, _label, cols in PALETTE_MODES:
        if key == mode:
            return cols
    return PALETTE_MODES[0][2]


def _extract_requested_color(msg: str) -> Optional[str]:
    m = _HEX_COLOR_RE.search(msg)
    if m:
        return "#" + m.group(1)
    # 僅在包含「應援 / 手燈 / call」指令語境下才解析單字色名，避免一般歌詞/對話誤判顏色
    low = msg.lower()
    if any(k in low for k in ("!應援", "!手燈", "!call", "換色", "燈色")):
        for word, hex_c in _COLOR_KEYWORD_MAP:
            if word in msg:
                return hex_c
    return None


class LightstickSeaEngine(QObject):
    """管理所有觀眾手燈狀態、連刷星光浪潮與即時音頻節拍平滑器"""

    updated = pyqtSignal()
    config_changed = pyqtSignal()

    def __init__(self, main_app):
        super().__init__(main_app if isinstance(main_app, QObject) else None)
        self.main_app = main_app
        self.sticks: List[dict] = []
        self.particles: List[dict] = []
        self.wave_flash: float = 0.0
        self.wave_x: float = -1.0  # 0..1 sweep across stage
        self.total_cheers: int = 0
        self._recent_cheer_ts: List[float] = []
        self._last_wave_ts: float = 0.0
        self._smooth_beat: float = 0.0
        self._beat_phase: float = 0.0
        self._last_sample_t: float = time.monotonic()
        self.sim_beat_active: bool = False  # 預覽用模擬節拍

    def cfg(self) -> dict:
        return get_lightstick_cfg(self.main_app)

    def _pick_color(self, viewer_key: str, requested: Optional[str] = None, is_vip: bool = False) -> str:
        if requested:
            return requested
        if is_vip:
            return "#d1be92"
        cols = _get_palette_colors(str(self.cfg().get("palette_mode", "gallery_pastel")))
        idx = sum(ord(ch) for ch in str(viewer_key or "v")) % len(cols)
        return cols[idx]

    def _find_free_x(self, row: int) -> float:
        same_row_xs = [float(s["x_norm"]) for s in self.sticks if int(s.get("row", 1)) == row]
        best_x = random.uniform(0.06, 0.94)
        best_dist = -1.0
        for _ in range(14):
            cand = random.uniform(0.05, 0.95)
            d = min((abs(cand - x) for x in same_row_xs), default=1.0)
            if d > best_dist:
                best_dist = d
                best_x = cand
        return best_x

    def spawn_or_boost(
        self,
        viewer_key: str,
        display_name: str,
        color_hex: Optional[str] = None,
        is_member: bool = False,
        is_vip: bool = False,
        trigger_wave: bool = False,
    ) -> dict:
        cfg = self.cfg()
        now = time.monotonic()
        self.total_cheers += 1
        self._recent_cheer_ts.append(now)
        self._recent_cheer_ts = [t for t in self._recent_cheer_ts if now - t <= 8.0]

        vkey = str(viewer_key or display_name or f"v_{self.total_cheers}")
        disp = format_display_name(str(display_name or "觀眾"))[:12]

        existing = None
        for s in self.sticks:
            if s.get("viewer_key") == vkey:
                existing = s
                break

        if existing is not None:
            existing["display_name"] = disp
            existing["last_cheer_t"] = now
            existing["boost"] = 1.0
            if color_hex:
                existing["color"] = color_hex
            if is_member:
                existing["is_member"] = True
            if is_vip:
                existing["is_vip"] = True
                existing["color"] = "#d1be92"
            stick = existing
        else:
            max_sticks = max(6, min(60, int(cfg.get("max_sticks", 32) or 32)))
            if len(self.sticks) >= max_sticks:
                # 優先淘汰最久沒互動且非 VIP 的手燈
                self.sticks.sort(key=lambda x: (1 if x.get("is_vip") else 0, x.get("last_cheer_t", 0.0)))
                self.sticks.pop(0)

            back_cnt = sum(1 for s in self.sticks if s.get("row") == 0)
            front_cnt = len(self.sticks) - back_cnt
            row = 1 if (is_vip or front_cnt <= back_cnt) else 0
            x_norm = self._find_free_x(row)
            col = self._pick_color(vkey, requested=color_hex, is_vip=is_vip)
            stick = {
                "viewer_key": vkey,
                "display_name": disp,
                "color": col,
                "row": row,  # 0=後排, 1=前排
                "x_norm": x_norm,
                "phase": random.uniform(0.0, math.tau),
                "spawn_t": now,
                "last_cheer_t": now,
                "boost": 1.0,
                "is_member": bool(is_member),
                "is_vip": bool(is_vip),
            }
            self.sticks.append(stick)

        # 局部星光小火花
        self._emit_sparks(stick["x_norm"], 0.68 if stick["row"] == 1 else 0.56, stick["color"], count=6 if not is_vip else 14)

        surge_th = max(2, int(cfg.get("surge_threshold", 6) or 6))
        if trigger_wave or (len(self._recent_cheer_ts) >= surge_th and now - self._last_wave_ts >= 5.0):
            self.trigger_crowd_wave()

        self.updated.emit()
        return stick

    def _emit_sparks(self, x_norm: float, y_norm: float, color_hex: str, count: int = 8) -> None:
        now = time.monotonic()
        for _ in range(count):
            ang = random.uniform(-math.pi * 0.9, -math.pi * 0.1)
            spd = random.uniform(0.12, 0.34)
            self.particles.append(
                {
                    "x": x_norm + random.uniform(-0.02, 0.02),
                    "y": y_norm + random.uniform(-0.04, 0.04),
                    "vx": math.cos(ang) * spd * 0.45,
                    "vy": math.sin(ang) * spd,
                    "size": random.uniform(2.0, 4.6),
                    "color": color_hex,
                    "born": now,
                    "life": random.uniform(0.65, 1.35),
                }
            )
        if len(self.particles) > 160:
            self.particles = self.particles[-160:]

    def trigger_crowd_wave(self) -> None:
        now = time.monotonic()
        self._last_wave_ts = now
        self.wave_flash = 1.0
        self.wave_x = 0.0
        cols = _get_palette_colors(str(self.cfg().get("palette_mode", "gallery_pastel")))
        for i in range(28):
            self._emit_sparks(
                (i + 0.5) / 28.0,
                random.uniform(0.45, 0.78),
                cols[i % len(cols)],
                count=1,
            )
        self.updated.emit()

    def handle_chat_message(
        self,
        viewer_key: str,
        display_name: str,
        message: str,
        is_member: bool = False,
        has_emote: bool = False,
    ) -> bool:
        cfg = self.cfg()
        if not cfg.get("enabled", True):
            return False
        raw_msg = str(message or "").strip()
        if not raw_msg:
            return False

        kws = parse_trigger_keywords(str(cfg.get("trigger_keywords", "")))
        low = raw_msg.lower()
        matched = any(k.lower() in low for k in kws)
        if not matched and cfg.get("trigger_any_emote", True):
            if has_emote or "[[EMOJI:" in raw_msg:
                matched = True
        if not matched:
            return False

        req_col = _extract_requested_color(raw_msg)
        self.spawn_or_boost(viewer_key, display_name, color_hex=req_col, is_member=is_member, is_vip=False)
        return True

    def handle_donation(self, display_name: str, est_twd: int = 0) -> None:
        cfg = self.cfg()
        if not cfg.get("enabled", True) or not cfg.get("trigger_on_sc", True):
            return
        vkey = f"sc_{display_name}"
        self.spawn_or_boost(
            vkey,
            display_name,
            color_hex="#d1be92",
            is_member=True,
            is_vip=True,
            trigger_wave=(int(est_twd or 0) >= 150),
        )

    def spawn_demo_crowd(self, count: int = 10) -> None:
        cols = _get_palette_colors(str(self.cfg().get("palette_mode", "gallery_pastel")))
        for i in range(count):
            name = _DEMO_NAMES[i % len(_DEMO_NAMES)]
            self.spawn_or_boost(
                f"demo_{i}_{random.randint(100, 999)}",
                name,
                color_hex=cols[i % len(cols)],
                is_member=(i % 3 == 0),
                is_vip=(i == 0),
                trigger_wave=False,
            )
        self.trigger_crowd_wave()

    def clear_all(self) -> None:
        self.sticks.clear()
        self.particles.clear()
        self.wave_flash = 0.0
        self.wave_x = -1.0
        self.updated.emit()

    def step_animation(self) -> Tuple[float, float]:
        """更新 60 FPS 節拍能量、手燈退場與粒子，回傳 (beat_energy, beat_phase)"""
        now = time.monotonic()
        dt = max(0.001, min(0.08, now - self._last_sample_t))
        self._last_sample_t = now
        cfg = self.cfg()

        # 1. 取得真實音頻節拍能量（優先歌回即時頻譜低中頻）
        raw_energy = 0.0
        if cfg.get("beat_sync_enabled", True):
            try:
                pk = getattr(self.main_app, "page_karaoke", None)
                if pk is not None and getattr(pk, "audio", None) is not None:
                    bars = pk.audio.get_spectrum_bars() or []
                    if bars:
                        # 低頻 (0..4) 主導鼓點節拍 + 全頻平均
                        low_slice = bars[: max(1, min(5, len(bars)))]
                        bass = sum(float(b) for b in low_slice) / len(low_slice)
                        mid = sum(float(b) for b in bars) / len(bars)
                        raw_energy = min(1.0, (bass * 0.72 + mid * 0.28) * 1.45)
            except Exception:
                raw_energy = 0.0

            if raw_energy < 0.03 and self.sim_beat_active:
                # 預覽模擬 122 BPM 節拍脈動
                pulse = max(0.0, math.sin(now * math.pi * 2.0 * (122.0 / 60.0)))
                raw_energy = 0.22 + (pulse ** 3) * 0.78

        sens = max(0.4, min(2.6, float(cfg.get("beat_sensitivity", 130) or 130) / 100.0))
        target = min(1.0, raw_energy * sens)
        # 快速上升、柔和回落（真實鼓點手感）
        if target > self._smooth_beat:
            self._smooth_beat += (target - self._smooth_beat) * min(1.0, dt * 18.0)
        else:
            self._smooth_beat += (target - self._smooth_beat) * min(1.0, dt * 5.2)

        # 節拍推進相位（音樂有節奏時揮動更帶勁，無音樂時溫柔慢搖）
        sway_speed = 2.0 + self._smooth_beat * 3.8
        self._beat_phase = (self._beat_phase + dt * sway_speed) % (math.tau * 1000.0)

        # 2. 更新手燈壽命與 boost 衰減
        stay_s = max(15, int(cfg.get("stay_seconds", 180) or 180))
        alive_sticks = []
        for s in self.sticks:
            age = now - float(s.get("last_cheer_t", now))
            if age <= stay_s + 1.2:
                s["boost"] = max(0.0, float(s.get("boost", 0.0)) - dt * 1.4)
                alive_sticks.append(s)
        self.sticks = alive_sticks

        # 3. 浪潮掃過舞台
        if self.wave_x >= 0.0:
            self.wave_x += dt * 0.95
            if self.wave_x > 1.25:
                self.wave_x = -1.0
        if self.wave_flash > 0.0:
            self.wave_flash = max(0.0, self.wave_flash - dt * 0.9)

        # 4. 粒子物理
        alive_p = []
        for p in self.particles:
            p_age = now - p["born"]
            if p_age < p["life"]:
                p["x"] += p["vx"] * dt
                p["y"] += p["vy"] * dt
                p["vy"] += 0.22 * dt  # 輕柔重力
                alive_p.append(p)
        self.particles = alive_p

        return self._smooth_beat, self._beat_phase


def _draw_single_lightstick(
    p: QPainter,
    cx: float,
    base_y: float,
    scale: float,
    angle_deg: float,
    pump_y: float,
    color_hex: str,
    glow_strength: float,
    alpha: float,
    name: str,
    show_name: bool,
    is_member: bool,
    is_vip: bool,
    font_family: str,
    text_color: str,
) -> None:
    if alpha <= 0.02:
        return
    c = QColor(color_hex)
    if not c.isValid():
        c = QColor("#8fa8bf")
    # 嚴格保留低飽和莫蘭迪霧感色調，不額外拉高飽和度
    h_hue, s_sat, l_lit, _ = c.getHsl()
    muted = QColor.fromHsl(
        h_hue if h_hue >= 0 else 210,
        min(108, max(28, s_sat)),
        min(198, max(136, l_lit)),
    )

    p.save()
    p.setOpacity(alpha)
    p.translate(cx, base_y - pump_y)
    p.rotate(angle_deg)
    p.scale(scale, scale)

    # 1. 低飽和柔霧橢圓光暈（內斂克制、不刺眼）
    p.save()
    p.scale(0.66, 1.32)
    halo_r = 26.0 + glow_strength * 11.0
    grad = QRadialGradient(QPointF(0.0, -42.0), halo_r)
    g0 = QColor(muted)
    g0.setAlpha(int(min(132, 62 + glow_strength * 56)))
    g1 = QColor(muted)
    g1.setAlpha(int(min(48, 18 + glow_strength * 24)))
    g2 = QColor(muted)
    g2.setAlpha(0)
    grad.setColorAt(0.0, g0)
    grad.setColorAt(0.45, g1)
    grad.setColorAt(1.0, g2)
    p.setPen(Qt.NoPen)
    p.setBrush(grad)
    p.drawEllipse(QPointF(0.0, -42.0), halo_r, halo_r)
    p.restore()

    # 2. 纖細霧面磨砂壓克力螢光棒本體
    wand_path = QPainterPath()
    wand_path.moveTo(-4.2, -24.0)
    wand_path.lineTo(-3.5, -82.0)
    wand_path.quadTo(-3.5, -88.2, 0.0, -88.2)
    wand_path.quadTo(3.5, -88.2, 3.5, -82.0)
    wand_path.lineTo(4.2, -24.0)
    wand_path.closeSubpath()

    tube_grad = QLinearGradient(-4.3, 0.0, 4.3, 0.0)
    rim_c = QColor(muted).darker(110)
    rim_c.setAlpha(220)
    mid_c = QColor(muted)
    mid_c.setAlpha(235)
    core_c = QColor(246, 244, 239, 232)
    tube_grad.setColorAt(0.0, rim_c)
    tube_grad.setColorAt(0.25, mid_c)
    tube_grad.setColorAt(0.50, core_c)
    tube_grad.setColorAt(0.75, mid_c)
    tube_grad.setColorAt(1.0, rim_c)
    p.setPen(QPen(QColor(245, 243, 238, 105), 0.65))
    p.setBrush(tube_grad)
    p.drawPath(wand_path)

    # 內部柔白導光蕊
    inner_core = QLinearGradient(0.0, -85.0, 0.0, -25.0)
    inner_core.setColorAt(0.0, QColor(250, 248, 244, 215))
    inner_core.setColorAt(0.65, QColor(250, 248, 244, 145))
    inner_core.setColorAt(1.0, QColor(muted.red(), muted.green(), muted.blue(), 95))
    p.setPen(Qt.NoPen)
    p.setBrush(inner_core)
    p.drawRoundedRect(QRectF(-1.35, -84.5, 2.7, 58.0), 1.3, 1.3)

    # 燈頂柔和磨砂高光點（僅 VIP 點綴低調香檳金微星）
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(250, 248, 244, int(min(210, 130 + glow_strength * 65))))
    p.drawEllipse(QPointF(0.0, -83.5), 1.9, 2.4)

    if is_vip:
        star_r = 4.6 + glow_strength * 3.0
        star_c = QColor("#e6d8b5")
        star_c.setAlpha(int(min(220, 135 + glow_strength * 75)))
        sp = QPainterPath()
        cy_tip = -92.0
        sp.moveTo(0.0, cy_tip - star_r)
        sp.quadTo(0.0, cy_tip, star_r * 0.52, cy_tip)
        sp.quadTo(0.0, cy_tip, 0.0, cy_tip + star_r)
        sp.quadTo(0.0, cy_tip, -star_r * 0.52, cy_tip)
        sp.quadTo(0.0, cy_tip, 0.0, cy_tip - star_r)
        sp.closeSubpath()
        p.setBrush(star_c)
        p.drawPath(sp)

    # 3. 霧銀／低飽和香檳金環頸 ＋ 霧白握把
    collar_grad = QLinearGradient(-5.0, 0, 5.0, 0)
    if is_vip:
        collar_grad.setColorAt(0.0, QColor("#9e8c68"))
        collar_grad.setColorAt(0.45, QColor("#dfd3b8"))
        collar_grad.setColorAt(1.0, QColor("#8a7959"))
    else:
        collar_grad.setColorAt(0.0, QColor("#8e949e"))
        collar_grad.setColorAt(0.45, QColor("#dce0e6"))
        collar_grad.setColorAt(1.0, QColor("#7e848f"))
    p.setPen(Qt.NoPen)
    p.setBrush(collar_grad)
    p.drawRoundedRect(QRectF(-5.0, -25.2, 10.0, 4.2), 1.5, 1.5)

    grip_grad = QLinearGradient(-3.7, 0, 3.7, 0)
    grip_grad.setColorAt(0.0, QColor("#c4c8cf"))
    grip_grad.setColorAt(0.42, QColor("#ebe9e4"))
    grip_grad.setColorAt(1.0, QColor("#afb4bd"))
    p.setBrush(grip_grad)
    p.setPen(QPen(QColor(80, 86, 96, 62), 0.6))
    p.drawRoundedRect(QRectF(-3.6, -21.0, 7.2, 23.0), 2.8, 2.8)

    p.setPen(Qt.NoPen)
    p.setBrush(muted)
    p.drawEllipse(QPointF(0.0, -14.0), 1.25, 1.25)

    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(210, 212, 218, 120), 0.85))
    p.drawArc(QRectF(-2.5, 0.8, 5.0, 7.0), 180 * 16, 180 * 16)

    p.restore()


def _draw_floating_viewer_name(
    p: QPainter,
    cx: float,
    y_top: float,
    name: str,
    color_hex: str,
    alpha: float,
    scale: float,
    is_vip: bool,
    is_member: bool,
    font_family: str,
) -> None:
    """無厚重黑框的極簡透明懸浮姓名（純淨細字＋柔和陰影＋同色微光小點）"""
    if alpha <= 0.05 or not name:
        return
    p.save()
    p.setOpacity(min(1.0, alpha * 0.96))
    f = QFont(font_family, max(8, int(9.2 * scale)))
    f.setBold(is_vip or is_member)
    p.setFont(f)
    fm = p.fontMetrics()
    disp = fm.elidedText(name, Qt.ElideRight, int(86 * scale))
    tw = fm.horizontalAdvance(disp)
    dot_r = 2.4 * scale
    gap = 4.5 * scale
    total_w = dot_r * 2 + gap + tw
    x0 = cx - total_w * 0.5
    text_rect = QRectF(x0 + dot_r * 2 + gap, y_top, tw + 2.0, fm.height() + 2.0)

    # 柔和暗陰影（無硬框，任何淺/深直播畫面皆清晰可辨）
    for dx, dy, op in ((0.0, 1.2, 165), (0.0, 0.0, 110)):
        p.setPen(QColor(10, 12, 18, op))
        p.drawText(text_rect.translated(dx, dy), Qt.AlignLeft | Qt.AlignVCenter, disp)

    # 前景色光點與文字
    c = QColor(color_hex)
    if not c.isValid():
        c = QColor("#8ab4cf")
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#d9caa4") if is_vip else c)
    p.drawEllipse(QPointF(x0 + dot_r, text_rect.center().y()), dot_r, dot_r)

    p.setPen(QColor("#e6dcc2") if is_vip else QColor("#eceae4"))
    p.drawText(text_rect, Qt.AlignLeft | Qt.AlignVCenter, disp)
    p.restore()


def render_lightstick_sea_scene(
    p: QPainter,
    rect: QRectF,
    engine: LightstickSeaEngine,
    cfg: dict,
    beat_energy: float,
    beat_phase: float,
    is_preview: bool = False,
) -> None:
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)

    transparent_stage = bool(cfg.get("transparent_stage", True))
    font_family = str(cfg.get("font_family") or resolve_bundled_default_font())
    text_color = str(cfg.get("text_color", "#f4f2ec"))
    accent_color = str(cfg.get("accent_color", "#e0c58f"))
    show_names = bool(cfg.get("show_names", True))

    if not transparent_stage:
        op = max(20, min(100, int(cfg.get("bg_opacity", 82) or 82)))
        draw_jp_card_frame(
            p,
            rect.adjusted(6, 6, -6, -6),
            frame_style=str(cfg.get("frame_style", "ed_gallery")),
            bg_color=str(cfg.get("bg_color", "#14161b")),
            bg_alpha=int(op * 2.55),
            border_color=str(cfg.get("border_color", "#383d47")),
            accent_color=accent_color,
        )
    elif is_preview:
        bg = QLinearGradient(rect.left(), rect.top(), rect.left(), rect.bottom())
        bg.setColorAt(0.0, QColor("#10131a"))
        bg.setColorAt(1.0, QColor("#181c26"))
        p.setPen(QPen(QColor("#2c313d"), 1.0))
        p.setBrush(bg)
        p.drawRect(rect.adjusted(1, 1, -1, -1))

    w = rect.width()
    h = rect.height()
    # 極輕薄的舞台地平線微霧（僅在浪潮或強節拍時微微亮起）
    if beat_energy > 0.1 or engine.wave_flash > 0.05 or is_preview:
        stage_glow = QLinearGradient(rect.left(), rect.bottom() - h * 0.28, rect.left(), rect.bottom())
        ac = QColor(accent_color)
        ac.setAlpha(0)
        ac2 = QColor(accent_color)
        ac2.setAlpha(int(10 + beat_energy * 22 + engine.wave_flash * 26))
        stage_glow.setColorAt(0.0, ac)
        stage_glow.setColorAt(1.0, ac2)
        p.setPen(Qt.NoPen)
        p.setBrush(stage_glow)
        p.drawRect(QRectF(rect.left() + 8, rect.bottom() - h * 0.28, w - 16, h * 0.26))

    # 浪潮掃光柱
    if engine.wave_x >= 0.0:
        wx = rect.left() + w * engine.wave_x
        wg = QRadialGradient(QPointF(wx, rect.bottom() - h * 0.35), max(72.0, w * 0.14))
        wc = QColor("#fff3cf")
        wc.setAlpha(int(58 * max(0.25, engine.wave_flash)))
        wc0 = QColor("#fff3cf")
        wc0.setAlpha(0)
        wg.setColorAt(0.0, wc)
        wg.setColorAt(1.0, wc0)
        p.setBrush(wg)
        p.drawRect(rect)

    now = time.monotonic()
    stay_s = max(15, int(cfg.get("stay_seconds", 180) or 180))

    if not engine.sticks:
        if is_preview or not transparent_stage:
            p.setPen(QColor(str(cfg.get("muted_color", "#a8aeb8"))))
            p.setFont(QFont(font_family, 10))
            kws = parse_trigger_keywords(str(cfg.get("trigger_keywords", "")))
            hint_kw = " / ".join(kws[:4]) if kws else "!應援"
            p.drawText(rect, Qt.AlignCenter, f"聊天室輸入 {hint_kw} 即可點亮應援手燈")
        return

    # 依景深先畫後排 (row=0) 再畫前排 (row=1)
    ordered = sorted(engine.sticks, key=lambda s: (int(s.get("row", 1)), float(s.get("x_norm", 0.5))))
    scale_fit = max(0.72, min(1.20, h / 225.0))
    label_candidates = []

    for s in ordered:
        row = int(s.get("row", 1))
        x_norm = float(s.get("x_norm", 0.5))
        spawn_age = now - float(s.get("spawn_t", now))
        idle_age = now - float(s.get("last_cheer_t", now))
        fade_in = min(1.0, 0.25 + max(0.0, spawn_age) / 0.28)
        fade_out = 1.0 if idle_age <= stay_s else max(0.0, 1.0 - (idle_age - stay_s) / 1.2)
        alpha = fade_in * fade_out * (0.72 if row == 0 else 1.0)

        wave_boost = 0.0
        if engine.wave_x >= 0.0:
            dist = abs(engine.wave_x - x_norm)
            if dist < 0.16:
                wave_boost = (1.0 - dist / 0.16) ** 2

        glow = min(1.25, beat_energy * 0.80 + float(s.get("boost", 0.0)) * 0.58 + wave_boost * 0.80)
        phase = float(s.get("phase", 0.0))
        sway_amp = 9.0 + beat_energy * 16.0 + float(s.get("boost", 0.0)) * 9.0 + wave_boost * 10.0
        angle = math.sin(beat_phase + phase * 0.28) * sway_amp
        pump = (beat_energy * 12.0 + float(s.get("boost", 0.0)) * 14.0 + wave_boost * 20.0) * scale_fit

        cx = rect.left() + 44.0 + (w - 88.0) * x_norm
        base_y = rect.bottom() - (56.0 if row == 0 else 34.0) * scale_fit
        sc = (0.80 if row == 0 else 1.0) * scale_fit * (0.88 + 0.12 * fade_in)

        _draw_single_lightstick(
            p=p,
            cx=cx,
            base_y=base_y,
            scale=sc,
            angle_deg=angle,
            pump_y=pump,
            color_hex=str(s.get("color", "#8ab4cf")),
            glow_strength=glow,
            alpha=alpha,
            name=str(s.get("display_name", "")),
            show_name=False,
            is_member=bool(s.get("is_member", False)),
            is_vip=bool(s.get("is_vip", False)),
            font_family=font_family,
            text_color=text_color,
        )

        if show_names:
            label_candidates.append({
                "cx": cx,
                "row": row,
                "y_top": rect.bottom() - 22.0 * scale_fit,
                "name": str(s.get("display_name", "")),
                "color": str(s.get("color", "#8ab4cf")),
                "alpha": alpha,
                "scale": scale_fit,
                "is_vip": bool(s.get("is_vip", False)),
                "is_member": bool(s.get("is_member", False)),
                "priority": (3 if s.get("is_vip") else 0) + (2 if row == 1 else 0) + (1 if s.get("is_member") else 0),
                "last_cheer_t": float(s.get("last_cheer_t", 0.0)),
            })

    # 自動水平防重疊繪製觀眾名稱（高優先度先放，絕不互相撞疊）
    if show_names and label_candidates:
        label_candidates.sort(key=lambda c: (-c["priority"], -c["last_cheer_t"]))
        placed_xs: List[Tuple[float, float]] = []
        min_half = 46.0 * scale_fit
        for lc in label_candidates:
            lx = lc["cx"]
            if any(not (lx + min_half < ox0 or lx - min_half > ox1) for ox0, ox1 in placed_xs):
                continue
            placed_xs.append((lx - min_half, lx + min_half))
            _draw_floating_viewer_name(
                p=p,
                cx=lx,
                y_top=lc["y_top"],
                name=lc["name"],
                color_hex=lc["color"],
                alpha=lc["alpha"],
                scale=lc["scale"],
                is_vip=lc["is_vip"],
                is_member=lc["is_member"],
                font_family=font_family,
            )

    # 細緻星塵火花（精緻微光十字小星，非粗圓點）
    for pt in engine.particles:
        age = now - pt["born"]
        life = max(0.05, float(pt["life"]))
        pa = max(0.0, 1.0 - age / life)
        px = rect.left() + w * float(pt["x"])
        py = rect.top() + h * float(pt["y"])
        sz = max(1.0, float(pt["size"]) * 0.58 * (0.5 + 0.5 * pa))
        pc = QColor(pt["color"])
        pc.setAlpha(int(215 * pa))
        p.setPen(Qt.NoPen)
        p.setBrush(pc)
        p.drawEllipse(QPointF(px, py), sz, sz)
        if sz > 1.7:
            wc = QColor(255, 255, 255, int(190 * pa))
            p.setBrush(wc)
            p.drawEllipse(QPointF(px, py), sz * 0.45, sz * 0.45)


class OBSLightstickSeaWindow(QWidget):
    """60 FPS OBS 透明應援手燈海懸浮視窗"""

    _RESIZE_EDGE = 14

    def __init__(self, main_app, engine: LightstickSeaEngine):
        super().__init__()
        self.main_app = main_app
        self.engine = engine
        self.setWindowTitle("[OBS 畫面] 歌回應援手燈海")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setMinimumSize(460, 180)
        self.resize(860, 260)
        self.setMouseTracking(True)

        self._drag_pos: Optional[QPoint] = None
        self._resizing = False
        self._resize_start_pos: Optional[QPoint] = None
        self._resize_start_size = None
        self._hover_in = False
        self._intro_until = time.monotonic() + 8.0
        self._beat_energy = 0.0
        self._beat_phase = 0.0

        self._anim_timer = QTimer(self)
        self._anim_timer.timeout.connect(self._tick)
        self._anim_timer.start(16)

        self.engine.updated.connect(self.update)
        self.engine.config_changed.connect(self.update)

    def _tick(self) -> None:
        self._beat_energy, self._beat_phase = self.engine.step_animation()
        self.update()

    def enterEvent(self, event) -> None:
        self._hover_in = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_in = False
        self.setCursor(Qt.ArrowCursor)
        self.update()
        super().leaveEvent(event)

    def _in_resize_corner(self, pos: QPoint) -> bool:
        return pos.x() >= self.width() - self._RESIZE_EDGE and pos.y() >= self.height() - self._RESIZE_EDGE

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            if self._in_resize_corner(event.pos()):
                self._resizing = True
                self._resize_start_pos = event.globalPos()
                self._resize_start_size = self.size()
            else:
                self._drag_pos = event.globalPos() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._resizing and self._resize_start_pos is not None:
            delta = event.globalPos() - self._resize_start_pos
            nw = max(self.minimumWidth(), self._resize_start_size.width() + delta.x())
            nh = max(self.minimumHeight(), self._resize_start_size.height() + delta.y())
            self.resize(nw, nh)
            event.accept()
            return
        if self._drag_pos is not None and (event.buttons() & Qt.LeftButton):
            self.move(event.globalPos() - self._drag_pos)
            event.accept()
            return
        self.setCursor(Qt.SizeFDiagCursor if self._in_resize_corner(event.pos()) else Qt.OpenHandCursor)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_pos = None
        self._resizing = False
        event.accept()

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        act_demo = menu.addAction("示範應援手燈海")
        act_wave = menu.addAction("觸發全場星光浪潮")
        act_clear = menu.addAction("清空目前手燈")
        menu.addSeparator()
        act_close = menu.addAction("關閉應援手燈海浮窗")
        chosen = menu.exec_(event.globalPos())
        if chosen == act_demo:
            self.engine.spawn_demo_crowd(12)
        elif chosen == act_wave:
            self.engine.trigger_crowd_wave()
        elif chosen == act_clear:
            self.engine.clear_all()
        elif chosen == act_close:
            self.close()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        cfg = self.engine.cfg()
        now_t = time.monotonic()
        show_guide = self._hover_in or (not self.engine.sticks and now_t < self._intro_until)
        render_lightstick_sea_scene(
            p,
            QRectF(0, 0, self.width(), self.height()),
            self.engine,
            cfg,
            self._beat_energy,
            self._beat_phase,
            is_preview=False,
        )
        # 剛開啟 8 秒內（無手燈時）或滑鼠移入時顯示乾淨對位框，方便拖曳與 OBS 擷取
        if show_guide:
            r = QRectF(2.0, 2.0, self.width() - 4.0, self.height() - 4.0)
            if not self.engine.sticks and bool(cfg.get("transparent_stage", True)):
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(20, 22, 27, 165))
                p.drawRect(r)
                p.setPen(QColor("#e8e6e0"))
                p.setFont(QFont(str(cfg.get("font_family") or resolve_bundled_default_font()), 12, QFont.Bold))
                p.drawText(r.adjusted(16, 0, -16, -24), Qt.AlignCenter, "[OBS 畫面] 歌回應援手燈海（可拖曳移動 · 右下角縮放）")
                p.setPen(QColor("#a8aeb8"))
                p.setFont(QFont(str(cfg.get("font_family") or resolve_bundled_default_font()), 9))
                kws = parse_trigger_keywords(str(cfg.get("trigger_keywords", "")))
                hint_kw = " / ".join(kws[:4]) if kws else "!應援"
                p.drawText(r.adjusted(16, 36, -16, 0), Qt.AlignCenter, f"聊天室輸入 {hint_kw} 即可點亮手燈 · 數秒後背景自動隱藏為純透明")
            pen = QPen(QColor(230, 226, 218, 130), 1.0, Qt.DashLine)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawRect(r)
            p.setPen(QPen(QColor(230, 226, 218, 185), 1.6))
            w, h = self.width(), self.height()
            p.drawLine(w - 11, h - 4, w - 4, h - 11)
            p.drawLine(w - 7, h - 4, w - 4, h - 7)
        p.end()

    def closeEvent(self, event) -> None:
        self._anim_timer.stop()
        if self.main_app and hasattr(self.main_app, "on_lightstick_obs_closed"):
            self.main_app.on_lightstick_obs_closed()
        super().closeEvent(event)


class _LightstickPreviewCanvas(QWidget):
    """工作室內建 60 FPS 即時預覽舞台"""

    def __init__(self, engine: LightstickSeaEngine, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.setMinimumHeight(210)
        self._beat_energy = 0.0
        self._beat_phase = 0.0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(25)

    def _tick(self) -> None:
        self._beat_energy, self._beat_phase = self.engine.step_animation()
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        render_lightstick_sea_scene(
            p,
            QRectF(0, 0, self.width(), self.height()),
            self.engine,
            self.engine.cfg(),
            self._beat_energy,
            self._beat_phase,
            is_preview=True,
        )
        p.end()


class LightstickSeaDialog(QDialog):
    """[設定] 歌回應援手燈海工作室"""

    def __init__(self, main_app, engine: LightstickSeaEngine, parent=None):
        super().__init__(parent or main_app)
        self.main_app = main_app
        self.engine = engine
        self.setWindowTitle("[設定] 歌回應援手燈海工作室")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.setMinimumSize(780, 620)
        self.resize(840, 680)
        self.setProperty("_ytsc_dark_qss", MAIN_STYLESHEET)
        self.setStyleSheet(remap_stylesheet_for_theme(MAIN_STYLESHEET))

        self._loading = True
        self._init_ui()
        self._load_cfg()
        self._loading = False
        apply_theme_to_widget(self)

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        # 頂部標題列
        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        ico = QLabel()
        ico.setPixmap(get_duotone_pixmap("music", 22, "cyan"))
        t_v = QVBoxLayout()
        t_v.setSpacing(2)
        t_lbl = QLabel("歌回「真實節拍」觀眾應援手燈海")
        t_lbl.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {TEXT_PRIMARY};")
        s_lbl = QLabel("可自由調整聊天室偵測詞；觀眾刷應援詞或貼圖即點亮專屬手燈，隨歌回即時音頻節拍一起揮舞。")
        s_lbl.setStyleSheet(f"font-size: 12px; color: {TEXT_SUB};")
        t_v.addWidget(t_lbl)
        t_v.addWidget(s_lbl)
        hdr.addWidget(ico)
        hdr.addLayout(t_v, 1)

        self.btn_obs = QPushButton(" 開啟手燈海 (OBS)")
        self.btn_obs.setIcon(get_duotone_icon("play", 15, "cyan"))
        self.btn_obs.setFixedHeight(36)
        self.btn_obs.setStyleSheet(CYAN_BTN_STYLE)
        self.btn_obs.setCursor(Qt.PointingHandCursor)
        self.btn_obs.clicked.connect(lambda: self.main_app.toggle_lightstick_obs())
        hdr.addWidget(self.btn_obs)
        root.addLayout(hdr)

        # 即時預覽舞台卡
        prev_card = make_card_frame()
        pv = QVBoxLayout(prev_card)
        pv.setContentsMargins(14, 12, 14, 12)
        pv.setSpacing(8)
        p_top = QHBoxLayout()
        plbl = QLabel("即時舞台預覽（支援滑鼠於 OBS 浮窗右下角拖曳縮放）")
        plbl.setStyleSheet(f"font-size: 12px; font-weight: bold; color: {TEXT_PRIMARY};")
        p_top.addWidget(plbl)
        p_top.addStretch()
        self.chk_sim_beat = QCheckBox("預覽模擬 122 BPM 節拍")
        self.chk_sim_beat.setChecked(True)
        self.chk_sim_beat.toggled.connect(self._on_sim_beat_toggled)
        p_top.addWidget(self.chk_sim_beat)
        pv.addLayout(p_top)

        self.preview_canvas = _LightstickPreviewCanvas(self.engine, self)
        pv.addWidget(self.preview_canvas)

        p_btns = QHBoxLayout()
        p_btns.setSpacing(8)
        btn_demo = QPushButton(" 試放 12 支應援手燈")
        btn_demo.setIcon(get_duotone_icon("sparkle", 14, "amber"))
        btn_demo.setFixedHeight(32)
        btn_demo.setStyleSheet(AMBER_BTN_STYLE)
        btn_demo.clicked.connect(lambda: self.engine.spawn_demo_crowd(12))

        btn_wave = QPushButton(" 觸發星光浪潮")
        btn_wave.setIcon(get_duotone_icon("music", 14, "purple"))
        btn_wave.setFixedHeight(32)
        btn_wave.setStyleSheet(PURPLE_BTN_STYLE)
        btn_wave.clicked.connect(self.engine.trigger_crowd_wave)

        btn_clr = QPushButton(" 清空手燈")
        btn_clr.setIcon(get_duotone_icon("trash", 14, "rose"))
        btn_clr.setFixedHeight(32)
        btn_clr.clicked.connect(self.engine.clear_all)

        p_btns.addWidget(btn_demo)
        p_btns.addWidget(btn_wave)
        p_btns.addWidget(btn_clr)
        p_btns.addStretch()
        pv.addLayout(p_btns)
        root.addWidget(prev_card)

        # 下方設定區（雙欄、無橫向捲軸）
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        body = QWidget()
        body.setObjectName("ytsc_scroll_host")
        body.setStyleSheet("#ytsc_scroll_host { background: transparent; }")
        cols = QHBoxLayout(body)
        cols.setContentsMargins(0, 0, 2, 0)
        cols.setSpacing(12)

        # 左欄：自訂偵測詞與觸發規則
        left_card = make_card_frame()
        lv = QVBoxLayout(left_card)
        lv.setContentsMargins(14, 12, 14, 12)
        lv.setSpacing(8)

        l_title = QLabel("自訂應援偵測詞（逗號或換行分隔，不分大小寫）")
        l_title.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {TEXT_PRIMARY};")
        lv.addWidget(l_title)

        self.chk_enabled = QCheckBox("啟用聊天室應援偵測")
        self.chk_enabled.toggled.connect(self._save)
        lv.addWidget(self.chk_enabled)

        self.txt_keywords = QPlainTextEdit()
        self.txt_keywords.setFixedHeight(86)
        self.txt_keywords.setPlaceholderText("例如：!應援, 888, 安可, 打call, 好聽")
        self.txt_keywords.textChanged.connect(self._save)
        lv.addWidget(self.txt_keywords)

        # 一鍵偵測詞組快捷
        pre_row = QHBoxLayout()
        pre_row.setSpacing(6)
        for pname, pval in KEYWORD_PRESETS:
            b = QPushButton(pname)
            b.setFixedHeight(26)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _c=False, v=pval: self.txt_keywords.setPlainText(v))
            pre_row.addWidget(b)
        lv.addLayout(pre_row)

        tip = QLabel("觀眾還可加色名指定燈色（例如「!應援 粉」、「!應援 藍」或色碼 #88ccff）。")
        tip.setWordWrap(True)
        tip.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
        lv.addWidget(tip)

        self.chk_emote = QCheckBox("頻道會員表情貼圖也自動觸發應援")
        self.chk_emote.toggled.connect(self._save)
        lv.addWidget(self.chk_emote)

        self.chk_sc = QCheckBox("收到 SC / 斗內時點亮「黃金雙環 VIP 手燈」並觸發浪潮")
        self.chk_sc.toggled.connect(self._save)
        lv.addWidget(self.chk_sc)
        lv.addStretch()

        # 右欄：節拍連動與外觀參數
        right_card = make_card_frame()
        rv = QVBoxLayout(right_card)
        rv.setContentsMargins(14, 12, 14, 12)
        rv.setSpacing(8)

        r_title = QLabel("節拍連動與舞台風格")
        r_title.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {TEXT_PRIMARY};")
        rv.addWidget(r_title)

        self.chk_beat = QCheckBox("同步歌回即時音頻頻譜節拍")
        self.chk_beat.toggled.connect(self._save)
        rv.addWidget(self.chk_beat)

        sens_row = QHBoxLayout()
        sens_row.addWidget(QLabel("節拍靈敏度："))
        self.sld_sens = QSlider(Qt.Horizontal)
        self.sld_sens.setRange(50, 250)
        self.sld_sens.valueChanged.connect(self._on_sens_changed)
        self.lbl_sens = QLabel("130%")
        self.lbl_sens.setFixedWidth(42)
        sens_row.addWidget(self.sld_sens, 1)
        sens_row.addWidget(self.lbl_sens)
        rv.addLayout(sens_row)

        pal_row = QHBoxLayout()
        pal_row.addWidget(QLabel("手燈色系："))
        self.cmb_palette = QComboBox()
        for key, label, _cols in PALETTE_MODES:
            self.cmb_palette.addItem(label, key)
        self.cmb_palette.currentIndexChanged.connect(self._save)
        pal_row.addWidget(self.cmb_palette, 1)
        rv.addLayout(pal_row)

        frm_row = QHBoxLayout()
        frm_row.addWidget(QLabel("畫框版型："))
        self.cmb_frame = QComboBox()
        for fid, fname in FRAME_STYLE_OPTIONS:
            self.cmb_frame.addItem(fname, fid)
        self.cmb_frame.currentIndexChanged.connect(self._save)
        attach_frame_style_hover_preview(self.cmb_frame)
        frm_row.addWidget(self.cmb_frame, 1)
        rv.addLayout(frm_row)

        self.chk_transparent = QCheckBox("純透明懸浮舞台（無外框底板，直接疊在直播畫面上）")
        self.chk_transparent.toggled.connect(self._save)
        rv.addWidget(self.chk_transparent)

        self.chk_names = QCheckBox("在手燈下方顯示觀眾名稱標籤")
        self.chk_names.toggled.connect(self._save)
        rv.addWidget(self.chk_names)

        num_row = QHBoxLayout()
        num_row.setSpacing(8)
        num_row.addWidget(QLabel("上限"))
        self.spn_max = QSpinBox()
        self.spn_max.setRange(6, 60)
        self.spn_max.valueChanged.connect(self._save)
        num_row.addWidget(self.spn_max)

        num_row.addWidget(QLabel("停留(秒)"))
        self.spn_stay = QSpinBox()
        self.spn_stay.setRange(15, 900)
        self.spn_stay.valueChanged.connect(self._save)
        num_row.addWidget(self.spn_stay)

        num_row.addWidget(QLabel("浪潮門檻"))
        self.spn_surge = QSpinBox()
        self.spn_surge.setRange(2, 30)
        self.spn_surge.valueChanged.connect(self._save)
        num_row.addWidget(self.spn_surge)
        rv.addLayout(num_row)
        rv.addStretch()

        cols.addWidget(left_card, 1)
        cols.addWidget(right_card, 1)
        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        self.engine.sim_beat_active = True

    def _on_sim_beat_toggled(self, checked: bool) -> None:
        self.engine.sim_beat_active = bool(checked)

    def _on_sens_changed(self, val: int) -> None:
        self.lbl_sens.setText(f"{val}%")
        self._save()

    def _load_cfg(self) -> None:
        cfg = self.engine.cfg()
        self.chk_enabled.setChecked(bool(cfg.get("enabled", True)))
        self.txt_keywords.setPlainText(str(cfg.get("trigger_keywords", KEYWORD_PRESETS[0][1])))
        self.chk_emote.setChecked(bool(cfg.get("trigger_any_emote", True)))
        self.chk_sc.setChecked(bool(cfg.get("trigger_on_sc", True)))
        self.chk_beat.setChecked(bool(cfg.get("beat_sync_enabled", True)))
        sens = int(cfg.get("beat_sensitivity", 130) or 130)
        self.sld_sens.setValue(sens)
        self.lbl_sens.setText(f"{sens}%")
        pi = self.cmb_palette.findData(str(cfg.get("palette_mode", "gallery_pastel")))
        if pi >= 0:
            self.cmb_palette.setCurrentIndex(pi)
        fi = self.cmb_frame.findData(str(cfg.get("frame_style", "ed_gallery")))
        if fi >= 0:
            self.cmb_frame.setCurrentIndex(fi)
        self.chk_transparent.setChecked(bool(cfg.get("transparent_stage", True)))
        self.chk_names.setChecked(bool(cfg.get("show_names", True)))
        self.spn_max.setValue(int(cfg.get("max_sticks", 32) or 32))
        self.spn_stay.setValue(int(cfg.get("stay_seconds", 180) or 180))
        self.spn_surge.setValue(int(cfg.get("surge_threshold", 6) or 6))

    def _save(self, *_args) -> None:
        if self._loading:
            return
        cfg = self.engine.cfg()
        cfg["enabled"] = self.chk_enabled.isChecked()
        cfg["trigger_keywords"] = self.txt_keywords.toPlainText().strip()
        cfg["trigger_any_emote"] = self.chk_emote.isChecked()
        cfg["trigger_on_sc"] = self.chk_sc.isChecked()
        cfg["beat_sync_enabled"] = self.chk_beat.isChecked()
        cfg["beat_sensitivity"] = int(self.sld_sens.value())
        cfg["palette_mode"] = str(self.cmb_palette.currentData() or "gallery_pastel")
        cfg["frame_style"] = str(self.cmb_frame.currentData() or "ed_gallery")
        cfg["transparent_stage"] = self.chk_transparent.isChecked()
        cfg["show_names"] = self.chk_names.isChecked()
        cfg["max_sticks"] = int(self.spn_max.value())
        cfg["stay_seconds"] = int(self.spn_stay.value())
        cfg["surge_threshold"] = int(self.spn_surge.value())
        self.engine.config_changed.emit()
        if self.main_app and hasattr(self.main_app, "save_config"):
            self.main_app.save_config()

    def update_obs_btn_state(self, is_open: bool) -> None:
        if is_open:
            self.btn_obs.setText(" 關閉手燈海 (OBS)")
            self.btn_obs.setIcon(get_duotone_icon("stop", 15, "rose"))
            self.btn_obs.setProperty("_ytsc_dark_qss", STOP_BTN_STYLE)
            self.btn_obs.setStyleSheet(remap_stylesheet_for_theme(STOP_BTN_STYLE))
        else:
            self.btn_obs.setText(" 開啟手燈海 (OBS)")
            self.btn_obs.setIcon(get_duotone_icon("play", 15, "cyan"))
            self.btn_obs.setProperty("_ytsc_dark_qss", CYAN_BTN_STYLE)
            self.btn_obs.setStyleSheet(remap_stylesheet_for_theme(CYAN_BTN_STYLE))

    def closeEvent(self, event) -> None:
        self.engine.sim_beat_active = False
        self.preview_canvas._timer.stop()
        super().closeEvent(event)
