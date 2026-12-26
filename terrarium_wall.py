"""
「觀眾共創生態瓶」— 藝廊手繪植物與金紙鶴共創畫框 (YTSC Studio v1.0)：
1. TerrariumEngine        — 連動簽到／關鍵字／頻道會員／SC，為每位觀眾在畫框裡種下專屬植物、紙燈或金紙鶴
2. OBSTerrariumWindow     — 60 FPS 微風輕擺 OBS 透明畫框（draw_jp_card_frame，完整連動全工具 6 套主題）
3. render_terrarium_artwork_pixmap — 一鍵匯出 1200×840 展覽級「本場觀眾共創紀念畫作」PNG（底下附全體創作者名錄）
4. TerrariumManagerDialog — 管理設定、種植規則、一鍵測試示範花園與高解析畫作匯出
"""
import copy
from datetime import datetime
import math
import os
import random
import time
from typing import List, Optional, Tuple

from PyQt5.QtCore import QObject, QPoint, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import (
    QColor,
    QFont,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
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
    attach_combo_hover_preview,
    attach_frame_style_hover_preview,
    draw_jp_card_frame,
    resolve_bundled_default_font,
)
from theme import (
    AMBER_BTN_STYLE,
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

_BOTANICAL_PALETTE = [
    "#c78d96",  # 枯玫瑰粉
    "#789e89",  # 霧松綠
    "#7e9ab5",  # 靜謐霧藍
    "#a48fb8",  # 灰丁香紫
    "#cfa37a",  # 暖杏橘
    "#c9ae6d",  # 香檳金
]

SPRITE_MOTION_OPTIONS: List[Tuple[str, str]] = [
    ("default", "預設（自動依槽位）"),
    ("sway_ground", "地面・植物微風搖擺"),
    ("breathe_ground", "地面・原地打盹呼吸"),
    ("bounce_spot", "地面・原地開心連跳"),
    ("stroll_pause", "地面・散步偶爾張望"),
    ("walk", "地面・左右走動"),
    ("hop", "地面・蹦跳跑動"),
    ("run", "地面・快跑衝刺"),
    ("hover_air", "空中・定點懸停"),
    ("glide_air", "空中・悠閒盤旋滑翔"),
    ("float", "空中・飄浮漫遊"),
    ("hang_top", "頂部・絲線垂掛輕晃"),
    ("drift_fall", "空中・花瓣飄落循環"),
    ("still", "原地靜止（依高度）"),
]

_VALID_SPRITE_MOTIONS = frozenset(code for code, _ in SPRITE_MOTION_OPTIONS)


def get_terrarium_cfg(main_app) -> dict:
    prof = (
        main_app.get_active_profile()
        if main_app and hasattr(main_app, "get_active_profile") and hasattr(main_app, "active_slot")
        else {}
    )
    cfg = prof.setdefault("terrarium_cfg", {})
    defaults = {
        "plant_on_checkin": True,
        "plant_on_sc": True,
        "plant_on_keyword": True,
        "keyword": "!種花",
        "max_items": 64,
        "frame_style": "ed_gallery",
        "bg_color": "#f2f1ef",
        "border_color": "#c2bfba",
        "accent_color": "#1c1d20",
        "text_color": "#18181b",
        "muted_color": "#7a7772",
        "font_family": resolve_bundled_default_font(),
        "bg_opacity": 92,
        "custom_sprout_paths": [],
        "custom_flower_paths": [],
        "custom_lantern_paths": [],
        "custom_crane_paths": [],
        "custom_sprout_scale": 100,
        "custom_flower_scale": 100,
        "custom_lantern_scale": 100,
        "custom_crane_scale": 100,
        "custom_sprout_motion": "default",
        "custom_flower_motion": "default",
        "custom_lantern_motion": "default",
        "custom_crane_motion": "default",
        "custom_sprout_height": 0,
        "custom_flower_height": 0,
        "custom_lantern_height": 0,
        "custom_crane_height": 0,
        "custom_bg_path": "",
        "obs_width": 720,
        "obs_height": 340,
        "custom_sprite_scale": 140,
    }
    for k, v in defaults.items():
        if k not in cfg:
            cfg[k] = copy.deepcopy(v)
    return cfg


class TerrariumEngine(QObject):
    """管理本場觀眾共創生態瓶中的所有植物、星燈與金紙鶴。"""

    changed = pyqtSignal()
    config_changed = pyqtSignal()

    def __init__(self, main_app, parent=None):
        super().__init__(parent)
        self.main_app = main_app
        self.specimens: List[dict] = []
        self._planted_viewers: set = set()
        self.last_notice: str = ""
        self.last_notice_mono: float = -999.0

    def cfg(self) -> dict:
        return get_terrarium_cfg(self.main_app)

    def save(self) -> None:
        if self.main_app and hasattr(self.main_app, "save_config"):
            self.main_app.save_config()
        self.config_changed.emit()

    def plant_specimen(self, viewer_name: str, kind: str = "sprout", color_hex: str = "") -> dict:
        """在生態瓶中種下一株標本：kind in ('sprout', 'flower', 'lantern', 'crane')。"""
        c = self.cfg()
        max_n = max(12, min(120, int(c.get("max_items", 64) or 64)))
        clean_name = format_display_name(viewer_name or "觀眾")
        now = time.monotonic()

        # 均勻分散水平位置（避免全都擠在同一點）
        rx = random.uniform(0.08, 0.92)
        if self.specimens:
            best_x, best_dist = rx, -1.0
            for _ in range(7):
                cand = random.uniform(0.07, 0.93)
                d = min(abs(cand - s["rx"]) for s in self.specimens[-14:])
                if d > best_dist:
                    best_dist = d
                    best_x = cand
            rx = best_x

        if kind == "crane":
            ry = random.uniform(0.24, 0.48)
            col = color_hex or "#cfa658"
            desc = "放飛一隻燙金紙鶴"
        elif kind == "lantern":
            ry = random.uniform(0.26, 0.48)
            col = color_hex or "#d9b468"
            desc = "點亮一盞星光紙燈"
        elif kind == "flower":
            ry = 1.0
            col = color_hex or random.choice(_BOTANICAL_PALETTE)
            desc = "種下一株山茶花"
        else:
            ry = 1.0
            col = color_hex or "#6f9982"
            desc = "種下一株小嫩芽"

        item = {
            "viewer": clean_name,
            "kind": kind,
            "rx": rx,
            "ry": ry,
            "height_ratio": random.uniform(0.26, 0.50) if kind == "flower" else random.uniform(0.16, 0.30),
            "lean": random.uniform(-0.18, 0.18),
            "color": col,
            "phase": random.uniform(0.0, math.tau),
            "speed": random.uniform(1.1, 1.9),
            "born_mono": now,
            "petals": random.choice([5, 6, 7]),
            "sprite_idx": random.randint(0, 9999),
            "walk_dir": random.choice([-1.0, 1.0]),
            "walk_speed": random.uniform(0.055, 0.095),
            "float_y": random.uniform(0.24, 0.56),
            "pause_until": 0.0,
            "next_idle_mono": now + random.uniform(2.5, 6.5),
            "last_step_mono": now,
        }
        self.specimens.append(item)
        if len(self.specimens) > max_n:
            self.specimens = self.specimens[-max_n:]

        self.last_notice = f"{clean_name} {desc}"
        self.last_notice_mono = now
        self.changed.emit()
        return item

    def handle_checkin_event(self, ev: dict) -> None:
        if not self.cfg().get("plant_on_checkin", True):
            return
        vkey = str(ev.get("viewer_key") or ev.get("display_name") or "")
        if vkey in self._planted_viewers:
            return
        self._planted_viewers.add(vkey)
        tot = int(ev.get("total_checkins", 1) or 1)
        is_mem = bool(ev.get("is_member", False))
        if is_mem:
            kind = "lantern"
        elif tot >= 3:
            kind = "flower"
        else:
            kind = "sprout"
        self.plant_specimen(str(ev.get("display_name") or "觀眾"), kind=kind)

    def handle_chat_message(self, viewer_key: str, display_name: str, message: str, is_member: bool = False) -> None:
        c = self.cfg()
        if not c.get("plant_on_keyword", True):
            return
        kw = str(c.get("keyword") or "!種花").strip()
        if not kw or kw not in str(message or ""):
            return
        # 關鍵字種花允許每場每名觀眾觸發，避免刷爆
        tag = f"kw_{viewer_key}"
        if tag in self._planted_viewers:
            return
        self._planted_viewers.add(tag)
        self.plant_specimen(display_name, kind="lantern" if is_member else "flower")

    def handle_donation(self, donor_name: str, est_twd: int = 0) -> None:
        if not self.cfg().get("plant_on_sc", True):
            return
        self.plant_specimen(donor_name, kind="crane")

    def seed_demo_garden(self) -> None:
        demo_names = [
            ("旅人 01", "flower"), ("旅人 02", "sprout"), ("旅人 03", "flower"),
            ("旅人 04", "crane"), ("旅人 05", "lantern"), ("旅人 06", "flower"),
            ("旅人 07", "sprout"), ("旅人 08", "flower"), ("旅人 09", "lantern"),
            ("旅人 10", "crane"), ("旅人 11", "sprout"), ("旅人 12", "flower"),
        ]
        for nm, kd in demo_names:
            it = self.plant_specimen(nm, kind=kd)
            it["born_mono"] = time.monotonic() - 3.0  # 直接成熟綻放
        self.last_notice = f"已載入示範共創花園（共 {len(self.specimens)} 株作品）"
        self.last_notice_mono = time.monotonic()
        self.changed.emit()

    def clear(self) -> None:
        self.specimens.clear()
        self._planted_viewers.clear()
        self.last_notice = ""
        self.changed.emit()


_TERRARIUM_SPRITE_CACHE: dict = {}


def _load_terrarium_pixmap(path: str) -> Optional[QPixmap]:
    """快取自訂透明 PNG / WebP 圖片，確保 60 FPS 動畫零磁碟讀取延遲。"""
    p = str(path or "").strip()
    if not p or not os.path.isfile(p):
        return None
    try:
        mtime = os.path.getmtime(p)
    except OSError:
        return None
    key = (p, mtime)
    cached = _TERRARIUM_SPRITE_CACHE.get(key)
    if cached is not None:
        return cached
    pix = QPixmap(p)
    if pix.isNull():
        return None
    if len(_TERRARIUM_SPRITE_CACHE) > 64:
        _TERRARIUM_SPRITE_CACHE.clear()
    _TERRARIUM_SPRITE_CACHE[key] = pix
    return pix


def _pick_custom_sprite(sp: dict, custom_assets: Optional[dict]) -> Optional[QPixmap]:
    if not isinstance(custom_assets, dict):
        return None
    kind = str(sp.get("kind") or "sprout")
    raw_list = custom_assets.get(f"custom_{kind}_paths")
    if not isinstance(raw_list, list) or not raw_list:
        return None
    valid = [p for p in raw_list if isinstance(p, str) and os.path.isfile(p)]
    if not valid:
        return None
    idx = int(sp.get("sprite_idx", 0) or 0) % len(valid)
    return _load_terrarium_pixmap(valid[idx])


def _get_slot_scale_motion_height(kind: str, custom_assets: Optional[dict]) -> Tuple[float, str, int]:
    if not isinstance(custom_assets, dict):
        return 1.4, "default", 0
    global_sc = max(0.5, min(2.5, float(custom_assets.get("custom_sprite_scale", 140) or 140) / 100.0))
    slot_sc = max(0.4, min(3.0, float(custom_assets.get(f"custom_{kind}_scale", 100) or 100) / 100.0))
    motion = str(custom_assets.get(f"custom_{kind}_motion", "default") or "default").strip()
    if motion not in _VALID_SPRITE_MOTIONS:
        motion = "default"
    raw_h = int(custom_assets.get(f"custom_{kind}_height", 0) or 0)
    height_pct = 0 if raw_h <= 0 else max(10, min(100, raw_h))
    return max(0.35, min(4.0, global_sc * slot_sc)), motion, height_pct


def _step_specimen_motion(sp: dict, motion: str, now: float, is_exhibition: bool) -> Tuple[float, float, bool]:
    """
    更新小人物／貼圖在生態瓶中的水平移動與自然停頓，回傳 (rx, facing_dir, is_paused)。
    """
    if "walk_dir" not in sp:
        sp["walk_dir"] = random.choice([-1.0, 1.0])
    if "walk_speed" not in sp:
        sp["walk_speed"] = random.uniform(0.055, 0.095)
    if "pause_until" not in sp:
        sp["pause_until"] = 0.0
    if "next_idle_mono" not in sp:
        sp["next_idle_mono"] = now + random.uniform(2.5, 6.5)
    if "last_step_mono" not in sp:
        sp["last_step_mono"] = now

    if is_exhibition or motion in ("default", "still", "sway_ground", "breathe_ground", "bounce_spot", "hover_air", "hang_top", "drift_fall"):
        sp["last_step_mono"] = now
        return float(sp.get("rx", 0.5)), float(sp.get("walk_dir", 1.0)), False

    dt = max(0.0, min(0.06, now - float(sp.get("last_step_mono", now))))
    sp["last_step_mono"] = now

    if now < float(sp.get("pause_until", 0.0)):
        return float(sp["rx"]), float(sp["walk_dir"]), True

    # 偶爾自然停頓一下並隨機決定是否轉頭（stroll_pause 停頓張望更頻繁自然）
    if motion in ("walk", "stroll_pause", "hop", "float") and now >= float(sp.get("next_idle_mono", now + 4.0)):
        if motion == "stroll_pause":
            sp["pause_until"] = now + random.uniform(1.1, 2.5)
            sp["next_idle_mono"] = now + random.uniform(2.2, 4.6)
            if random.random() < 0.55:
                sp["walk_dir"] = -float(sp["walk_dir"])
        else:
            sp["pause_until"] = now + random.uniform(0.45, 1.35)
            sp["next_idle_mono"] = now + random.uniform(3.2, 7.5)
            if random.random() < 0.45:
                sp["walk_dir"] = -float(sp["walk_dir"])
        return float(sp["rx"]), float(sp["walk_dir"]), True

    speed_mult = {
        "walk": 1.0,
        "stroll_pause": 0.72,
        "hop": 1.38,
        "run": 2.35,
        "float": 0.78,
        "glide_air": 1.15,
    }.get(motion, 1.0)
    v = float(sp["walk_speed"]) * speed_mult
    new_rx = float(sp["rx"]) + float(sp["walk_dir"]) * v * dt

    if new_rx <= 0.06:
        new_rx = 0.06
        sp["walk_dir"] = 1.0
        sp["pause_until"] = now + (0.18 if motion in ("run", "glide_air") else random.uniform(0.28, 0.65))
    elif new_rx >= 0.94:
        new_rx = 0.94
        sp["walk_dir"] = -1.0
        sp["pause_until"] = now + (0.18 if motion in ("run", "glide_air") else random.uniform(0.28, 0.65))

    sp["rx"] = new_rx
    return new_rx, float(sp["walk_dir"]), False


def _specimen_height_jitter(sp: dict) -> float:
    """為同一槽位多隻貼圖產生穩定且自然的 [-1.0, +1.0] 微錯落係數，避免排成死板水平直線。"""
    seed = abs(hash(f"{sp.get('viewer', '')}|{sp.get('sprite_idx', 0)}|{round(float(sp.get('phase', 0.0)), 3)}"))
    return ((seed % 201) / 100.0) - 1.0


def _draw_custom_sprite_with_motion(
    p: QPainter,
    rect: QRectF,
    soil_y: float,
    sc: float,
    sp: dict,
    custom_pix: QPixmap,
    now: float,
    ease: float,
    total_scale: float,
    motion: str,
    is_dark: bool,
    is_exhibition: bool,
    height_pct: int = 0,
    bd_col: Optional[QColor] = None,
) -> None:
    """依指定活動方式（14 種地面／空中／垂掛／飄落動作）與高度％繪製自訂透明貼圖。"""
    w, h = rect.width(), rect.height()
    kind = str(sp.get("kind") or "sprout")
    aspect = float(custom_pix.width()) / max(1.0, float(custom_pix.height()))
    base_h_unit = 44.0 * sc if kind in ("sprout", "flower") else 38.0 * sc
    draw_h = min(h * 0.82, max(16.0 * sc, base_h_unit * total_scale) * max(0.35, ease))
    draw_w = min(draw_h * aspect, draw_h * 2.1)

    # 解析「預設（自動依槽位）」對應行為
    eff_motion = motion
    if eff_motion == "default":
        if kind == "lantern":
            eff_motion = "hang_top"
        elif kind == "crane":
            eff_motion = "hover_air"
        else:
            eff_motion = "sway_ground"

    rx, facing, is_paused = _step_specimen_motion(sp, eff_motion, now, is_exhibition)
    x = rect.left() + w * rx
    phase = float(sp.get("phase", 0.0))
    spd = float(sp.get("speed", 1.4))
    jitter = _specimen_height_jitter(sp)

    # 地面基準 Y（height_pct == 0 時貼原土層；> 0 時對齊使用者指定百分比高度，方便貼合自訂背景草地／桌面）
    ground_y = soil_y if height_pct <= 0 else (rect.top() + h * (height_pct / 100.0))

    # 空中基準 Y（height_pct == 0 時採自然中上空 25%~55% 錯落；> 0 時以指定高度為中心 ±7% 錯落）
    if height_pct <= 0:
        air_ratio = max(0.16, min(0.64, 0.38 + jitter * 0.14))
        hang_ratio = max(0.16, min(0.52, 0.32 + jitter * 0.12))
    else:
        base_r = height_pct / 100.0
        air_ratio = max(0.10, min(0.92, base_r + jitter * 0.065))
        hang_ratio = max(0.12, min(0.86, base_r + jitter * 0.055))

    # -------------------------------------------------
    # A. 地面移動系：walk / stroll_pause / hop / run
    # -------------------------------------------------
    if eff_motion in ("walk", "stroll_pause", "hop", "run"):
        step_rate = {"walk": 8.5, "stroll_pause": 6.4, "hop": 6.4, "run": 14.5}[eff_motion]
        step_t = now * step_rate + phase
        bounce_y = 0.0
        tilt_deg = 0.0
        sx, sy = 1.0, 1.0
        if is_paused:
            breath = math.sin(now * 3.0 + phase) * 0.028
            sx, sy = 1.0 + breath, 1.0 - breath
            if eff_motion == "stroll_pause":
                # 停下來好奇輕輕歪頭張望
                tilt_deg = math.sin(now * 2.2 + phase) * 6.5
        elif eff_motion in ("walk", "stroll_pause"):
            bounce_y = abs(math.sin(step_t)) * (3.6 * sc)
            tilt_deg = math.sin(step_t) * (4.8 if eff_motion == "stroll_pause" else 5.8)
        elif eff_motion == "hop":
            s_val = abs(math.sin(step_t))
            bounce_y = (s_val ** 0.85) * (17.0 * sc)
            tilt_deg = math.cos(step_t) * 6.5
            squash = (0.5 - s_val) * 0.10
            sx, sy = 1.0 + squash, 1.0 - squash
        elif eff_motion == "run":
            bounce_y = abs(math.sin(step_t)) * (6.2 * sc)
            tilt_deg = 8.5 + math.sin(step_t) * 5.0
            p.save()
            p.setPen(Qt.NoPen)
            dust_c = QColor(235, 232, 224, 90) if is_dark else QColor(125, 132, 122, 72)
            for di in range(2):
                d_prog = ((now * 4.5 + phase + di * 0.48) % 1.0)
                dx = x - facing * (draw_w * 0.34 + d_prog * 14.0 * sc)
                dy = ground_y - (2.0 + d_prog * 7.0) * sc
                dr = max(1.4, (4.0 - d_prog * 2.6) * sc)
                dc = QColor(dust_c)
                dc.setAlpha(int(dust_c.alpha() * (1.0 - d_prog)))
                p.setBrush(dc)
                p.drawEllipse(QPointF(dx, dy), dr, dr)
            p.restore()

        sh_scale = max(0.45, 1.0 - bounce_y / max(18.0, 28.0 * sc))
        sh_c = QColor(0, 0, 0, int((52 if is_dark else 36) * sh_scale))
        p.save()
        p.setPen(Qt.NoPen)
        p.setBrush(sh_c)
        p.drawEllipse(QPointF(x, ground_y + 1.5 * sc), draw_w * 0.34 * sh_scale, max(2.0, 3.2 * sc * sh_scale))
        p.restore()

        p.save()
        p.translate(x, ground_y + 2.0 * sc - bounce_y)
        if facing < 0:
            p.scale(-1.0, 1.0)
        p.rotate(tilt_deg)
        p.scale(sx, sy)
        p.setOpacity(min(1.0, ease * 1.15))
        p.drawPixmap(QRectF(-draw_w * 0.5, -draw_h, draw_w, draw_h), custom_pix, QRectF(0, 0, custom_pix.width(), custom_pix.height()))
        p.restore()
        return

    # -------------------------------------------------
    # B. 地面原地系：breathe_ground / bounce_spot / sway_ground
    # -------------------------------------------------
    if eff_motion == "breathe_ground":
        breath = math.sin(now * 2.1 + phase) * 0.048
        sx, sy = 1.0 + breath * 0.85, 1.0 - breath
        p.save()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 42 if is_dark else 26))
        p.drawEllipse(QPointF(x, ground_y + 1.5 * sc), draw_w * 0.36 * sx, max(2.0, 3.2 * sc))
        p.translate(x, ground_y + 2.0 * sc)
        p.scale(sx, sy)
        p.setOpacity(min(1.0, ease * 1.15))
        p.drawPixmap(QRectF(-draw_w * 0.5, -draw_h, draw_w, draw_h), custom_pix, QRectF(0, 0, custom_pix.width(), custom_pix.height()))
        p.restore()
        return

    if eff_motion == "bounce_spot":
        # 每 3.6 秒開心地原地連跳兩下
        cyc = (now + phase * 1.1) % 3.6
        bounce_y = 0.0
        sx, sy = 1.0, 1.0
        tilt_deg = 0.0
        if cyc < 0.95:
            hop_u = (cyc / 0.475) % 1.0
            s_val = math.sin(hop_u * math.pi)
            bounce_y = (s_val ** 0.85) * (15.0 * sc)
            squash = (0.45 - s_val) * 0.12
            sx, sy = 1.0 + squash, 1.0 - squash
            tilt_deg = (1.0 if cyc < 0.475 else -1.0) * s_val * 5.0
        else:
            b = math.sin(now * 2.8 + phase) * 0.02
            sx, sy = 1.0 + b, 1.0 - b
        sh_scale = max(0.5, 1.0 - bounce_y / max(18.0, 26.0 * sc))
        p.save()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, int((46 if is_dark else 30) * sh_scale)))
        p.drawEllipse(QPointF(x, ground_y + 1.5 * sc), draw_w * 0.33 * sh_scale, max(2.0, 3.0 * sc * sh_scale))
        p.translate(x, ground_y + 2.0 * sc - bounce_y)
        p.rotate(tilt_deg)
        p.scale(sx, sy)
        p.setOpacity(min(1.0, ease * 1.15))
        p.drawPixmap(QRectF(-draw_w * 0.5, -draw_h, draw_w, draw_h), custom_pix, QRectF(0, 0, custom_pix.width(), custom_pix.height()))
        p.restore()
        return

    # -------------------------------------------------
    # C. 空中系：hover_air / glide_air / float
    # -------------------------------------------------
    if eff_motion == "hover_air":
        y = rect.top() + h * air_ratio + math.sin(now * (spd * 1.15) + phase) * (6.0 * sc)
        x_drift = math.cos(now * (spd * 0.65) + phase) * (4.5 * sc)
        tilt_deg = math.sin(now * (spd * 0.9) + phase) * 4.5
        p.save()
        p.translate(x + x_drift, y)
        p.rotate(tilt_deg)
        p.setOpacity(min(1.0, ease * 1.15))
        p.drawPixmap(QRectF(-draw_w * 0.5, -draw_h * 0.5, draw_w, draw_h), custom_pix, QRectF(0, 0, custom_pix.width(), custom_pix.height()))
        p.restore()
        return

    if eff_motion == "glide_air":
        # 優美的空中大波浪盤旋滑翔（自動朝飛行方向翻轉＋微微傾翼）
        y = rect.top() + h * air_ratio + math.sin(now * (spd * 1.25) + phase) * (14.0 * sc)
        vy_cos = math.cos(now * (spd * 1.25) + phase)
        bank_deg = vy_cos * 9.0
        p.save()
        p.translate(x, y)
        if facing < 0:
            p.scale(-1.0, 1.0)
        p.rotate(bank_deg)
        p.setOpacity(min(1.0, ease * 1.15))
        p.drawPixmap(QRectF(-draw_w * 0.5, -draw_h * 0.5, draw_w, draw_h), custom_pix, QRectF(0, 0, custom_pix.width(), custom_pix.height()))
        p.restore()
        return

    if eff_motion == "float":
        y = rect.top() + h * air_ratio + math.sin(now * (spd * 1.35) + phase) * (7.5 * sc)
        tilt_deg = 4.5 * (0.3 if is_paused else 1.0) + math.sin(now * spd + phase) * 3.5
        p.save()
        p.translate(x, y)
        if facing < 0:
            p.scale(-1.0, 1.0)
        p.rotate(tilt_deg)
        p.setOpacity(min(1.0, ease * 1.15))
        p.drawPixmap(QRectF(-draw_w * 0.5, -draw_h * 0.5, draw_w, draw_h), custom_pix, QRectF(0, 0, custom_pix.width(), custom_pix.height()))
        p.restore()
        return

    # -------------------------------------------------
    # D. 頂部絲線垂掛輕晃：hang_top（像星燈／晴天娃娃／風鈴吊飾）
    # -------------------------------------------------
    if eff_motion == "hang_top":
        anchor_y = rect.top()
        line_len = max(18.0 * sc, h * hang_ratio) * ease
        swing_rad = math.sin(now * (spd * 0.95) + phase) * 0.085
        end_x = x + math.sin(swing_rad) * line_len
        end_y = anchor_y + math.cos(swing_rad) * line_len

        thread_c = QColor(bd_col) if bd_col is not None else QColor("#9a958b")
        thread_c.setAlpha(155)
        p.save()
        p.setPen(QPen(thread_c, max(0.85, 0.9 * sc)))
        p.drawLine(QPointF(x, anchor_y), QPointF(end_x, end_y))

        p.translate(end_x, end_y)
        p.rotate(-math.degrees(swing_rad) * 1.15)
        p.setOpacity(min(1.0, ease * 1.15))
        p.drawPixmap(QRectF(-draw_w * 0.5, -draw_h * 0.12, draw_w, draw_h), custom_pix, QRectF(0, 0, custom_pix.width(), custom_pix.height()))
        p.restore()
        return

    # -------------------------------------------------
    # E. 花瓣／雪花緩慢飄落循環：drift_fall
    # -------------------------------------------------
    if eff_motion == "drift_fall":
        fall_dur = 6.5 + (abs(hash(str(sp.get("viewer", "")))) % 35) / 10.0
        u = ((now / fall_dur) + (phase / math.tau)) % 1.0
        start_y = rect.top() - draw_h * 0.35
        end_y = ground_y - draw_h * 0.25
        y = start_y + (end_y - start_y) * u
        x_sway = math.sin(u * math.tau * 2.0 + phase) * (20.0 * sc)
        tilt_deg = math.cos(u * math.tau * 2.0 + phase) * 18.0
        fade = min(1.0, u / 0.12) * min(1.0, (1.0 - u) / 0.16)
        p.save()
        p.translate(x + x_sway, y)
        p.rotate(tilt_deg)
        p.setOpacity(min(1.0, ease * fade))
        p.drawPixmap(QRectF(-draw_w * 0.5, -draw_h * 0.5, draw_w, draw_h), custom_pix, QRectF(0, 0, custom_pix.width(), custom_pix.height()))
        p.restore()
        return

    # -------------------------------------------------
    # F. 原地靜止模式：still（高度為自動時依槽位決定地面／空中，有設高度％則精準停在該高度）
    # -------------------------------------------------
    if eff_motion == "still":
        is_aerial_still = (height_pct > 0 and height_pct < 92) or (height_pct <= 0 and kind in ("lantern", "crane"))
        if is_aerial_still:
            y = rect.top() + h * air_ratio
            p.save()
            p.translate(x, y)
            p.setOpacity(min(1.0, ease * 1.15))
            p.drawPixmap(QRectF(-draw_w * 0.5, -draw_h * 0.5, draw_w, draw_h), custom_pix, QRectF(0, 0, custom_pix.width(), custom_pix.height()))
            p.restore()
        else:
            p.save()
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 44 if is_dark else 28))
            p.drawEllipse(QPointF(x, ground_y + 1.5 * sc), draw_w * 0.32, max(2.0, 3.0 * sc))
            p.translate(x, ground_y + 2.0 * sc)
            p.setOpacity(min(1.0, ease * 1.15))
            p.drawPixmap(QRectF(-draw_w * 0.5, -draw_h, draw_w, draw_h), custom_pix, QRectF(0, 0, custom_pix.width(), custom_pix.height()))
            p.restore()
        return

    # -------------------------------------------------
    # G. 地面植物微風搖擺：sway_ground
    # -------------------------------------------------
    sway_deg = math.sin(now * spd + phase) * 5.2 + float(sp.get("lean", 0.0)) * 16.0
    p.save()
    p.translate(x, ground_y + 2.0 * sc)
    p.rotate(sway_deg)
    p.setOpacity(min(1.0, ease * 1.15))
    p.drawPixmap(QRectF(-draw_w * 0.5, -draw_h, draw_w, draw_h), custom_pix, QRectF(0, 0, custom_pix.width(), custom_pix.height()))
    p.restore()


def _draw_terrarium_scene(
    p: QPainter,
    rect: QRectF,
    specimens: List[dict],
    now: float,
    is_dark: bool,
    bd_col: QColor,
    is_exhibition: bool = False,
    custom_assets: Optional[dict] = None,
) -> None:
    """在指定矩形內繪製展覽級比例縮放的手繪水墨植物、星光紙燈與摺紙金鶴生態瓶（亦支援自訂 PNG 素材替換）。"""
    p.save()
    p.setClipRect(rect)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)

    # 依畫框高度等比縮放所有筆觸與花朵比例（OBS 小窗約 1.0x，1200×840 展覽畫作約 2.5x）
    sc = max(0.85, min(2.65, rect.height() / 175.0))
    w, h = rect.width(), rect.height()
    soil_y = rect.bottom() - 16.0 * sc

    custom_bg_pix = _load_terrarium_pixmap((custom_assets or {}).get("custom_bg_path", "")) if isinstance(custom_assets, dict) else None
    if custom_bg_pix is not None:
        # 繪製使用者自訂背景圖（等比填滿不變形）
        pw, ph = float(custom_bg_pix.width()), float(custom_bg_pix.height())
        if pw > 0 and ph > 0:
            scale_bg = max(w / pw, h / ph)
            dw, dh = pw * scale_bg, ph * scale_bg
            dx = rect.left() + (w - dw) * 0.5
            dy = rect.top() + (h - dh) * 0.5
            p.drawPixmap(QRectF(dx, dy, dw, dh), custom_bg_pix, QRectF(0, 0, pw, ph))
    else:
        # 1. 水彩氛圍天空漸層底色
        sky = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        if is_dark:
            sky.setColorAt(0.0, QColor(24, 29, 38, 225 if is_exhibition else 120))
            sky.setColorAt(0.62, QColor(31, 39, 46, 215 if is_exhibition else 95))
            sky.setColorAt(1.0, QColor(36, 44, 42, 230 if is_exhibition else 115))
        else:
            sky.setColorAt(0.0, QColor(251, 249, 243, 245 if is_exhibition else 145))
            sky.setColorAt(0.62, QColor(242, 244, 236, 240 if is_exhibition else 125))
            sky.setColorAt(1.0, QColor(233, 234, 224, 248 if is_exhibition else 140))
        p.setPen(Qt.NoPen)
        p.setBrush(sky)
        p.drawRect(rect)

        # 2. 溫柔弦月／晨光微暈（左上留白處）
        moon_cx = rect.left() + w * 0.14
        moon_cy = rect.top() + h * 0.21
        moon_r = 15.0 * sc
        m_glow = QRadialGradient(QPointF(moon_cx, moon_cy), moon_r * 3.0)
        if is_dark:
            m_glow.setColorAt(0.0, QColor(232, 212, 160, 52))
            m_glow.setColorAt(1.0, QColor(232, 212, 160, 0))
        else:
            m_glow.setColorAt(0.0, QColor(225, 198, 138, 60))
            m_glow.setColorAt(1.0, QColor(225, 198, 138, 0))
        p.setBrush(m_glow)
        p.drawEllipse(QPointF(moon_cx, moon_cy), moon_r * 3.0, moon_r * 3.0)

        moon_path = QPainterPath()
        moon_path.addEllipse(QPointF(moon_cx, moon_cy), moon_r * 0.68, moon_r * 0.68)
        cut_path = QPainterPath()
        cut_path.addEllipse(QPointF(moon_cx + moon_r * 0.34, moon_cy - moon_r * 0.16), moon_r * 0.58, moon_r * 0.58)
        crescent = moon_path.subtracted(cut_path)
        p.setBrush(QColor(236, 220, 174, 170) if is_dark else QColor(214, 186, 126, 155))
        p.drawPath(crescent)

        # 3. 生態瓶極細玻璃穹頂弧線
        dome_pad_x = w * 0.045
        dome_pad_top = h * 0.055
        dome_r = QRectF(rect.left() + dome_pad_x, rect.top() + dome_pad_top, w - dome_pad_x * 2.0, h * 1.45)
        glass_pen = QColor(255, 255, 255, 36) if is_dark else QColor(120, 124, 114, 48)
        p.setPen(QPen(glass_pen, 1.0 * min(1.5, sc)))
        p.setBrush(Qt.NoBrush)
        p.drawArc(dome_r, 15 * 16, 150 * 16)

    # 細微浮動花粉／螢火光點
    for i in range(18):
        fx = rect.left() + w * (((i * 0.173 + 0.07) % 0.90) + 0.05)
        fy_base = rect.top() + h * (((i * 0.291 + 0.12) % 0.64) + 0.10)
        fy = fy_base + math.sin(now * (0.7 + (i % 4) * 0.25) + i * 1.3) * (3.0 * sc)
        tw = 0.45 + 0.55 * (0.5 + 0.5 * math.sin(now * 1.6 + i * 2.1))
        dot_r = (1.1 + (i % 3) * 0.45) * sc
        dc = QColor(232, 206, 144, int(115 * tw)) if is_dark else QColor(196, 168, 108, int(105 * tw))
        p.setPen(Qt.NoPen)
        p.setBrush(dc)
        p.drawEllipse(QPointF(fx, fy), dot_r, dot_r)

    if custom_bg_pix is None:
        # 4. 雙層遠近苔蘚水彩丘陵與前景草叢細筆觸
        far_hill = QPainterPath()
        far_hill.moveTo(rect.left(), rect.bottom())
        far_hill.lineTo(rect.left(), soil_y - 16.0 * sc)
        far_hill.cubicTo(
            rect.left() + w * 0.26, soil_y - 38.0 * sc,
            rect.left() + w * 0.62, soil_y - 8.0 * sc,
            rect.right(), soil_y - 26.0 * sc,
        )
        far_hill.lineTo(rect.right(), rect.bottom())
        far_hill.closeSubpath()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(118, 148, 132, 26) if is_dark else QColor(142, 162, 146, 36))
        p.drawPath(far_hill)

        near_hill = QPainterPath()
        near_hill.moveTo(rect.left(), rect.bottom())
        near_hill.lineTo(rect.left(), soil_y - 4.0 * sc)
        near_hill.cubicTo(
            rect.left() + w * 0.30, soil_y - 18.0 * sc,
            rect.left() + w * 0.72, soil_y + 3.0 * sc,
            rect.right(), soil_y - 10.0 * sc,
        )
        near_hill.lineTo(rect.right(), rect.bottom())
        near_hill.closeSubpath()
        p.setBrush(QColor(102, 132, 114, 42) if is_dark else QColor(126, 148, 130, 48))
        p.drawPath(near_hill)

        # 土壤微景線與稀疏手繪細草葉
        p.setPen(QPen(QColor(bd_col.red(), bd_col.green(), bd_col.blue(), 130), 0.9 * min(1.4, sc)))
        p.drawLine(QPointF(rect.left() + 10.0 * sc, soil_y), QPointF(rect.right() - 10.0 * sc, soil_y))

        grass_ink = QColor(135, 168, 150, 115) if is_dark else QColor(92, 122, 104, 110)
        p.setPen(QPen(grass_ink, 0.9 * sc, Qt.SolidLine, Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        for gi in range(28):
            gx = rect.left() + w * (0.04 + (gi / 27.0) * 0.92)
            gh = (6.5 + (gi * 7 % 9)) * sc
            glean = (-4.5 if gi % 2 == 0 else 4.5) * sc + math.sin(now * 1.1 + gi) * (1.2 * sc)
            gp = QPainterPath()
            gp.moveTo(gx, soil_y + 1.0)
            gp.quadTo(gx + glean * 0.4, soil_y - gh * 0.55, gx + glean, soil_y - gh)
            p.drawPath(gp)

    stem_ink = QColor("#8ab39d") if is_dark else QColor("#466655")
    leaf_fill = QColor("#6b9980") if is_dark else QColor("#66917a")
    leaf_fill_alt = QColor("#7ea890") if is_dark else QColor("#7ca38c")
    outline_ink = QColor(240, 236, 228, 125) if is_dark else QColor(32, 34, 38, 130)

    # 依層次排序繪製：先畫遠距植物與嫩芽，再畫花朵，最後畫前景紙燈與金紙鶴
    order_rank = {"sprout": 0, "flower": 1, "lantern": 2, "crane": 3}
    sorted_specs = sorted(specimens, key=lambda s: (order_rank.get(s.get("kind", "sprout"), 0), -float(s.get("height_ratio", 0.3))))

    for sp in sorted_specs:
        age = max(0.0, now - float(sp.get("born_mono", now - 2.0)))
        grow = min(1.0, age / 0.85)
        ease = 1.0 - (1.0 - grow) ** 3
        sway = math.sin(now * sp["speed"] + sp["phase"]) * ((3.8 if sp["kind"] in ("flower", "sprout") else 5.2) * sc)

        x = rect.left() + w * sp["rx"]
        kind = sp["kind"]
        col = QColor(sp["color"])
        custom_pix = _pick_custom_sprite(sp, custom_assets)
        slot_total_scale, slot_motion, slot_height = _get_slot_scale_motion_height(kind, custom_assets)

        # 只要該類別有自訂貼圖，統一由動態＋高度引擎繪製（含預設槽位行為、自訂高度％與 14 種動作）
        if custom_pix is not None and custom_pix.height() > 0:
            _draw_custom_sprite_with_motion(
                p,
                rect,
                soil_y,
                sc,
                sp,
                custom_pix,
                now,
                ease,
                slot_total_scale,
                slot_motion,
                is_dark,
                is_exhibition,
                height_pct=slot_height,
                bd_col=bd_col,
            )
            continue

        if kind in ("sprout", "flower"):
            # 確保花株高度飽滿自然
            base_ratio = float(sp["height_ratio"])
            if is_exhibition:
                base_ratio = min(0.56, base_ratio * 1.12)
            h_px = h * base_ratio * ease

            top_x = x + h_px * sp["lean"] + sway
            top_y = soil_y - h_px

            # 極簡柔和曲線植物莖
            stem = QPainterPath()
            stem.moveTo(x, soil_y)
            ctrl_x = (x + top_x) * 0.5 + sway * 0.42
            ctrl_y = (soil_y + top_y) * 0.52
            stem.quadTo(ctrl_x, ctrl_y, top_x, top_y)
            p.setPen(QPen(stem_ink, 1.2 * sc, Qt.SolidLine, Qt.RoundCap))
            p.setBrush(Qt.NoBrush)
            p.drawPath(stem)

            # 單對簡約無框柔色葉片
            ly = soil_y - h_px * 0.45
            lx = x + (top_x - x) * 0.45 + sway * 0.12
            leaf_sz = max(3.6, (8.8 if kind == "flower" else 7.6) * sc * ease)
            for side in (-1.0, 1.0):
                p.save()
                p.translate(lx, ly)
                p.rotate(side * 34.0 + sway * (0.5 / max(1.0, sc)))
                lp = QPainterPath()
                lp.moveTo(0, 0)
                lp.quadTo(side * leaf_sz * 0.70, -leaf_sz * 0.52, side * leaf_sz * 1.38, -leaf_sz * 0.06)
                lp.quadTo(side * leaf_sz * 0.66, leaf_sz * 0.44, 0, 0)
                p.setPen(Qt.NoPen)
                p.setBrush(leaf_fill)
                p.drawPath(lp)
                p.restore()

            if kind == "flower" and ease > 0.25:
                # 極簡日系無框單層 5 瓣莫蘭迪小花（輕盈留白、不繁複）
                fl_r = max(4.5, 9.6 * sc * ease)
                p.save()
                p.translate(top_x, top_y)
                p.rotate(sway * (0.8 / max(1.0, sc)))
                pet_col = QColor(col)
                pet_col.setAlpha(232)
                p.setPen(Qt.NoPen)
                p.setBrush(pet_col)
                for k in range(5):
                    p.save()
                    p.rotate(72.0 * k)
                    p.drawEllipse(QRectF(-fl_r * 0.42, -fl_r * 1.06, fl_r * 0.84, fl_r * 0.94))
                    p.restore()
                p.setBrush(QColor("#f5e6bd"))
                p.drawEllipse(QPointF(0, 0), fl_r * 0.29, fl_r * 0.29)
                p.restore()

            elif kind == "sprout" and ease > 0.2:
                # 簡約無框雙嫩芽
                p.save()
                p.translate(top_x, top_y)
                p.setPen(Qt.NoPen)
                p.setBrush(col)
                for side in (-1.0, 1.0):
                    p.save()
                    p.rotate(side * 28.0)
                    p.drawEllipse(QRectF(-2.9 * sc, -9.2 * sc * ease, 5.8 * sc, 9.2 * sc * ease))
                    p.restore()
                p.restore()

        elif kind == "lantern":
            # 會員漂浮星光和紙紙燈（細絲掛線 ＋ 雙層暖光芯 ＋ 下方垂穗）
            y_target = rect.top() + h * sp["ry"]
            y = rect.top() - 18.0 * sc + (y_target - (rect.top() - 18.0 * sc)) * ease + math.sin(now * sp["speed"] + sp["phase"]) * (3.5 * sc)
            cx = x + sway * 0.55

            glow_r = 26.0 * sc
            glow = QRadialGradient(QPointF(cx, y), glow_r)
            glow.setColorAt(0.0, QColor(col.red(), col.green(), col.blue(), 115))
            glow.setColorAt(0.45, QColor(col.red(), col.green(), col.blue(), 42))
            glow.setColorAt(1.0, QColor(col.red(), col.green(), col.blue(), 0))
            p.setPen(Qt.NoPen)
            p.setBrush(glow)
            p.drawEllipse(QPointF(cx, y), glow_r, glow_r)

            lw = 8.2 * sc
            lh = 11.2 * sc
            # 細掛線與頂端金珠
            p.setPen(QPen(outline_ink, 0.75 * sc))
            p.drawLine(QPointF(cx, rect.top()), QPointF(cx, y - lh))
            p.setBrush(QColor("#b88d42"))
            p.drawEllipse(QPointF(cx, y - lh), 1.8 * sc, 1.8 * sc)

            if custom_pix is not None and custom_pix.height() > 0:
                aspect = float(custom_pix.width()) / float(custom_pix.height())
                draw_h = min(h * 0.65, max(24.0 * sc, 36.0 * sc * ease) * slot_total_scale)
                draw_w = min(draw_h * aspect, draw_h * 1.9)
                p.save()
                p.translate(cx, y - lh)
                p.rotate(math.sin(now * sp["speed"] + sp["phase"]) * 5.0)
                p.drawPixmap(
                    QRectF(-draw_w * 0.5, 0.0, draw_w, draw_h),
                    custom_pix,
                    QRectF(0, 0, custom_pix.width(), custom_pix.height()),
                )
                p.restore()
                continue

            # 六角形古典和紙紙燈籠外框＋暖光內芯
            hex_l = QPolygonF([
                QPointF(cx, y - lh),
                QPointF(cx + lw, y - lh * 0.35),
                QPointF(cx + lw, y + lh * 0.35),
                QPointF(cx, y + lh),
                QPointF(cx - lw, y + lh * 0.35),
                QPointF(cx - lw, y - lh * 0.35),
            ])
            p.setBrush(col)
            p.setPen(QPen(outline_ink, 0.9 * sc))
            p.drawPolygon(hex_l)

            # 溫暖燭光核心
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 246, 212, 200))
            p.drawEllipse(QPointF(cx, y), lw * 0.45, lh * 0.42)

            # 下方細緻流蘇絲穗
            p.setPen(QPen(QColor("#b88d42"), 0.9 * sc, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(cx, y + lh), QPointF(cx, y + lh + 7.5 * sc))
            p.drawLine(QPointF(cx, y + lh + 2.0 * sc), QPointF(cx - 2.0 * sc, y + lh + 6.5 * sc))
            p.drawLine(QPointF(cx, y + lh + 2.0 * sc), QPointF(cx + 2.0 * sc, y + lh + 6.5 * sc))

        elif kind == "crane":
            # SC 贊助：滑翔入鏡的燙金摺紙鶴（等比放大 ＋ 金色星塵尾跡）
            y_target = rect.top() + h * sp["ry"]
            y = rect.top() - 24.0 * sc + (y_target - (rect.top() - 24.0 * sc)) * ease + math.sin(now * sp["speed"] + sp["phase"]) * (4.5 * sc)
            cx = x + (1.0 - ease) * (45.0 * sc) + sway
            wing_lift = math.sin(now * 3.8 + sp["phase"]) * 3.2

            glow_r = 30.0 * sc
            glow = QRadialGradient(QPointF(cx, y), glow_r)
            glow.setColorAt(0.0, QColor(col.red(), col.green(), col.blue(), 105))
            glow.setColorAt(0.5, QColor(col.red(), col.green(), col.blue(), 35))
            glow.setColorAt(1.0, QColor(col.red(), col.green(), col.blue(), 0))
            p.setPen(Qt.NoPen)
            p.setBrush(glow)
            p.drawEllipse(QPointF(cx, y), glow_r, glow_r)

            # 尾後金色微星塵尾跡
            for ti in range(4):
                tx = cx - (16.0 + ti * 6.5) * sc
                ty = y + (2.5 + math.sin(now * 2.4 + ti) * 1.8) * sc
                tr = max(0.8, (2.0 - ti * 0.35) * sc)
                p.setBrush(QColor(col.red(), col.green(), col.blue(), max(40, 170 - ti * 38)))
                p.drawEllipse(QPointF(tx, ty), tr, tr)

            if custom_pix is not None and custom_pix.height() > 0:
                aspect = float(custom_pix.width()) / float(custom_pix.height())
                draw_h = min(h * 0.65, max(26.0 * sc, 38.0 * sc * ease) * slot_total_scale)
                draw_w = min(draw_h * aspect, draw_h * 2.0)
                p.save()
                p.translate(cx, y)
                p.rotate(math.sin(now * 2.4 + sp["phase"]) * 6.0)
                p.drawPixmap(
                    QRectF(-draw_w * 0.5, -draw_h * 0.5, draw_w, draw_h),
                    custom_pix,
                    QRectF(0, 0, custom_pix.width(), custom_pix.height()),
                )
                p.restore()
                continue

            p.save()
            p.translate(cx, y)
            p.scale(sc * 1.08, sc * 1.08)
            p.setPen(QPen(outline_ink, 0.8))
            body = QPolygonF([QPointF(-14, 2.5), QPointF(0, -3.5), QPointF(12, 2.0), QPointF(0, 6.8)])
            tail = QPolygonF([QPointF(-12, 2.0), QPointF(-19, -5.5), QPointF(-8, 0.5)])
            wing_r = QPolygonF([QPointF(1.5, -0.5), QPointF(12.5, -10.5 - wing_lift * 0.55), QPointF(-2, -2.5)])
            wing_l = QPolygonF([QPointF(-2.5, 0.5), QPointF(-11.5, -12.0 + wing_lift), QPointF(3.5, -1.0)])
            head = QPolygonF([QPointF(9.5, 1.0), QPointF(15.5, -6.5), QPointF(19.5, -4.2), QPointF(12.0, 3.2)])
            p.setBrush(col.darker(112))
            p.drawPolygon(wing_r)
            p.drawPolygon(tail)
            p.setBrush(col)
            p.drawPolygon(body)
            p.drawPolygon(head)
            p.setBrush(col.lighter(118))
            p.drawPolygon(wing_l)
            p.restore()

    p.restore()


def render_terrarium_artwork_pixmap(engine: TerrariumEngine) -> QPixmap:
    """匯出 1200×840 展覽圖錄級「本場觀眾共創紀念畫作」PNG。"""
    c = engine.cfg()
    bg_hex = str(c.get("bg_color") or "#f2f1ef")
    bd_hex = str(c.get("border_color") or "#c2bfba")
    acc_hex = str(c.get("accent_color") or "#1c1d20")
    is_dark = QColor(bg_hex).lightness() < 128
    ink = QColor("#f2efe8") if is_dark else QColor("#18181b")
    mut = QColor("#9e9b93") if is_dark else QColor("#73706a")
    bd = QColor(bd_hex)
    stamp_c = QColor("#c45c5c") if is_dark else QColor("#a83b3b")
    fam = str(c.get("font_family") or resolve_bundled_default_font())

    W, H = 1200, 840
    pix = QPixmap(W, H)
    pix.fill(QColor(bg_hex))

    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)

    outer = QRectF(34.0, 34.0, W - 68.0, H - 68.0)
    draw_jp_card_frame(
        p,
        outer,
        frame_style=str(c.get("frame_style") or "ed_gallery"),
        bg_color=bg_hex,
        bg_alpha=255,
        border_color=bd_hex,
        border_width=1.4,
        corner_radius=0.0,
        accent_color=acc_hex,
        title_tag="EXHIBITION EDITION",
        compact=False,
    )

    # 頂部展覽標題與右側朱紅「共創」方章
    p.setFont(QFont(fam, 22, QFont.Bold))
    p.setPen(ink)
    p.drawText(QRectF(outer.x() + 48, outer.y() + 26, outer.width() - 96, 38), Qt.AlignCenter, "今夜觀眾共創生態畫作")

    seal_r = QRectF(outer.right() - 88.0, outer.y() + 28.0, 42.0, 42.0)
    p.setPen(QPen(stamp_c, 1.8))
    p.setBrush(Qt.NoBrush)
    p.drawRect(seal_r)
    p.setPen(QPen(stamp_c, 0.8))
    p.drawRect(seal_r.adjusted(3.0, 3.0, -3.0, -3.0))
    p.setFont(QFont(fam, 11, QFont.Bold))
    p.setPen(stamp_c)
    p.drawText(seal_r, Qt.AlignCenter, "共創")

    date_str = datetime.now().strftime("%Y . %m . %d")
    contributors = list(dict.fromkeys(s["viewer"] for s in engine.specimens))
    n_sp = sum(1 for s in engine.specimens if s.get("kind") == "sprout")
    n_fl = sum(1 for s in engine.specimens if s.get("kind") == "flower")
    n_ln = sum(1 for s in engine.specimens if s.get("kind") == "lantern")
    n_cr = sum(1 for s in engine.specimens if s.get("kind") == "crane")
    p.setFont(QFont(fam, 10))
    p.setPen(mut)
    p.drawText(
        QRectF(outer.x() + 48, outer.y() + 66, outer.width() - 96, 22),
        Qt.AlignCenter,
        f"{date_str}  ·  {len(contributors)} 位觀眾共創  ·  嫩芽 {n_sp}  /  山茶花 {n_fl}  /  星燈 {n_ln}  /  金紙鶴 {n_cr}",
    )

    # 中央展覽級雙框生態畫布（516px 飽滿比例）
    garden_rect = QRectF(outer.x() + 44, outer.y() + 100, outer.width() - 88, 514.0)
    p.setBrush(QColor("#1a1f27") if is_dark else QColor("#faf8f2"))
    p.setPen(QPen(bd, 1.1))
    p.drawRect(garden_rect)
    _draw_terrarium_scene(
        p,
        garden_rect.adjusted(3, 3, -3, -3),
        engine.specimens,
        time.monotonic() + 10.0,
        is_dark,
        bd,
        is_exhibition=True,
        custom_assets=c,
    )
    # 內層精細畫框壓邊
    p.setPen(QPen(QColor(bd.red(), bd.green(), bd.blue(), 110), 0.8))
    p.setBrush(Qt.NoBrush)
    p.drawRect(garden_rect.adjusted(6, 6, -6, -6))

    # 底部美術館創作者名錄與圖錄頁尾
    cred_y = garden_rect.bottom() + 20.0
    p.setFont(QFont(fam, 9, QFont.Bold))
    p.setPen(mut)
    p.drawText(QRectF(outer.x() + 48, cred_y, outer.width() - 96, 18), Qt.AlignCenter, "CO-CREATORS · 本場參與創作名錄")

    names_txt = "  ·  ".join(contributors[:45]) if contributors else "尚無參與紀錄"
    if len(contributors) > 45:
        names_txt += f"  …及其他 {len(contributors) - 45} 位觀眾"
    p.setFont(QFont(fam, 11))
    p.setPen(ink)
    p.drawText(QRectF(outer.x() + 60, cred_y + 22.0, outer.width() - 120, 70.0), Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap, names_txt)

    # 極簡圖錄頁尾線
    foot_y = outer.bottom() - 32.0
    p.setPen(QPen(QColor(bd.red(), bd.green(), bd.blue(), 120), 0.8))
    p.drawLine(QPointF(outer.x() + 44, foot_y), QPointF(outer.right() - 44, foot_y))
    p.setFont(QFont(fam, 8))
    p.setPen(mut)
    p.drawText(QRectF(outer.x() + 44, foot_y + 6, outer.width() * 0.5, 16), Qt.AlignLeft | Qt.AlignVCenter, "YTSC STUDIO · BOTANICAL CO-CREATION ARCHIVE")
    p.drawText(QRectF(outer.x() + 44, foot_y + 6, outer.width() - 88, 16), Qt.AlignRight | Qt.AlignVCenter, "感謝今晚一起點亮這座花園的每一位觀眾")

    p.end()
    return pix


class OBSTerrariumWindow(QWidget):
    """60 FPS 微風輕擺「觀眾共創生態瓶」OBS 透明畫框。"""

    def __init__(self, main_app, engine: TerrariumEngine):
        super().__init__()
        self.main_app = main_app
        self.engine = engine
        self._drag_pos: Optional[QPoint] = None
        self._resizing: bool = False
        self._resize_origin: Optional[QPoint] = None
        self._resize_start_size: Optional[Tuple[int, int]] = None

        self.setWindowTitle("[OBS 畫面] 觀眾共創生態瓶")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self.setMinimumSize(420, 210)
        self._sync_size_from_cfg()

        self._timer = QTimer(self)
        self._timer.setInterval(33)  # 平滑 30fps 微風輕擺，極低 CPU 佔用
        self._timer.timeout.connect(self.update)
        self._timer.start()

        self.engine.changed.connect(self.update)
        self.engine.config_changed.connect(self._on_cfg_updated)

    def _sync_size_from_cfg(self) -> None:
        c = self.engine.cfg()
        tw = max(420, min(1400, int(c.get("obs_width", 720) or 720)))
        th = max(210, min(720, int(c.get("obs_height", 340) or 340)))
        if self.width() != tw or self.height() != th:
            self.resize(tw, th)

    def _on_cfg_updated(self) -> None:
        if not self._resizing:
            self._sync_size_from_cfg()
        self.update()

    def _in_resize_corner(self, pos: QPoint) -> bool:
        return (self.width() - pos.x()) <= 24 and (self.height() - pos.y()) <= 24

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)

        w, h = float(self.width()), float(self.height())
        c = self.engine.cfg()
        bg_hex = str(c.get("bg_color") or "#f2f1ef")
        bd_hex = str(c.get("border_color") or "#c2bfba")
        acc_hex = str(c.get("accent_color") or "#1c1d20")
        is_dark = QColor(bg_hex).lightness() < 128
        ink = QColor("#f2efe8") if is_dark else QColor("#18181b")
        mut = QColor("#9e9b93") if is_dark else QColor("#73706a")
        bd = QColor(bd_hex)
        bg_alpha = int(round(max(15, min(100, int(c.get("bg_opacity", 92) or 92))) * 2.55))
        fam = str(c.get("font_family") or resolve_bundled_default_font())

        card_rect = QRectF(8.0, 12.0, w - 16.0, h - 20.0)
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
            title_tag="TERRARIUM",
            compact=True,
        )

        now = time.monotonic()
        garden = card_rect.adjusted(10.0, 22.0, -10.0, -26.0)
        if self.engine.specimens:
            _draw_terrarium_scene(p, garden, self.engine.specimens, now, is_dark, bd, custom_assets=c)
        else:
            p.setFont(QFont(fam, 10))
            p.setPen(mut)
            p.drawText(garden, Qt.AlignCenter, f"觀眾簽到、輸入「{c.get('keyword', '!種花')}」或丟 SC 即會種下植物與金紙鶴")

        # 底部極簡生態資訊列
        foot_y = card_rect.bottom() - 22.0
        p.setFont(QFont(fam, 9))
        if (now - self.engine.last_notice_mono) < 4.5 and self.engine.last_notice:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#6f9982"))
            p.drawEllipse(QPointF(card_rect.x() + 18.0, foot_y + 8.0), 3.4, 3.4)
            p.setPen(ink)
            p.drawText(QRectF(card_rect.x() + 26.0, foot_y, card_rect.width() - 46.0, 17), Qt.AlignLeft | Qt.AlignVCenter, self.engine.last_notice)
        else:
            uniq = len({s["viewer"] for s in self.engine.specimens})
            p.setPen(mut)
            p.drawText(QRectF(card_rect.x() + 14, foot_y, card_rect.width() - 36, 17), Qt.AlignLeft | Qt.AlignVCenter, f"共創 {len(self.engine.specimens)} 株 · {uniq} 位觀眾")
            p.drawText(QRectF(card_rect.x() + 14, foot_y, card_rect.width() - 36, 17), Qt.AlignRight | Qt.AlignVCenter, f"輸入 {c.get('keyword', '!種花')} 種花")

        # 右下角極淡縮放拉角提示（可自由拖曳放大縮小）
        p.setPen(QPen(QColor(bd.red(), bd.green(), bd.blue(), 155), 1.1))
        p.drawLine(QPointF(card_rect.right() - 10, card_rect.bottom() - 3), QPointF(card_rect.right() - 3, card_rect.bottom() - 10))
        p.drawLine(QPointF(card_rect.right() - 6, card_rect.bottom() - 3), QPointF(card_rect.right() - 3, card_rect.bottom() - 6))
        p.end()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            if self._in_resize_corner(event.pos()):
                self._resizing = True
                self._resize_origin = event.globalPos()
                self._resize_start_size = (self.width(), self.height())
            else:
                self._drag_pos = event.globalPos() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._resizing and self._resize_origin is not None and self._resize_start_size is not None:
            delta = event.globalPos() - self._resize_origin
            nw = max(420, min(1400, self._resize_start_size[0] + delta.x()))
            nh = max(210, min(720, self._resize_start_size[1] + delta.y()))
            self.resize(nw, nh)
            event.accept()
            return
        if self._drag_pos is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPos() - self._drag_pos)
            event.accept()
            return
        self.setCursor(Qt.SizeFDiagCursor if self._in_resize_corner(event.pos()) else Qt.OpenHandCursor)

    def mouseReleaseEvent(self, event) -> None:
        if self._resizing:
            self._resizing = False
            self._resize_origin = None
            self._resize_start_size = None
            c = self.engine.cfg()
            c["obs_width"] = int(self.width())
            c["obs_height"] = int(self.height())
            self.engine.save()
        self._drag_pos = None

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        act_fl = menu.addAction("測試種一株花")
        act_cr = menu.addAction("測試放飛 SC 金紙鶴")
        act_demo = menu.addAction("一鍵載入示範花園")
        menu.addSeparator()
        act_close = menu.addAction("關閉生態瓶浮窗")
        chosen = menu.exec_(event.globalPos())
        if chosen == act_fl:
            self.engine.plant_specimen("測試觀眾", kind="flower")
        elif chosen == act_cr:
            self.engine.plant_specimen("贊助觀眾", kind="crane")
        elif chosen == act_demo:
            self.engine.seed_demo_garden()
        elif chosen == act_close:
            self.close()

    def closeEvent(self, event) -> None:
        self._timer.stop()
        if self.main_app and hasattr(self.main_app, "on_terrarium_obs_closed"):
            self.main_app.on_terrarium_obs_closed()
        super().closeEvent(event)


class TerrariumManagerDialog(QDialog):
    """「觀眾共創生態瓶」控制、測試與展覽畫作匯出視窗。"""

    def __init__(self, main_app, engine: TerrariumEngine, parent=None):
        super().__init__(parent)
        self.main_app = main_app
        self.engine = engine

        self.setWindowTitle("[設定] 觀眾共創生態瓶與紀念畫作")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.resize(920, 720)
        self.setMinimumSize(840, 620)
        self.setProperty("_ytsc_dark_qss", MAIN_STYLESHEET)
        self.setStyleSheet(remap_stylesheet_for_theme(MAIN_STYLESHEET))

        self._build_ui()
        self._load_cfg()
        self._refresh_stats()
        apply_theme_to_widget(self)
        self.engine.changed.connect(self._refresh_stats)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        ico = QLabel()
        ico.setPixmap(get_duotone_pixmap("sparkle", 20, "green"))
        tv = QVBoxLayout()
        tv.setSpacing(2)
        t = QLabel("觀眾共創生態瓶 · 藝廊紀念畫作")
        t.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {TEXT_PRIMARY};")
        self.lbl_stats = QLabel("目前生態瓶：0 株作品 · 0 位創作者")
        self.lbl_stats.setStyleSheet(f"font-size: 12px; color: {TEXT_SUB};")
        tv.addWidget(t)
        tv.addWidget(self.lbl_stats)

        self.btn_obs_toggle = QPushButton(" 開啟 OBS 生態瓶")
        self.btn_obs_toggle.setIcon(get_duotone_icon("play", 14, "green"))
        self.btn_obs_toggle.setFixedHeight(34)
        self.btn_obs_toggle.setCursor(Qt.PointingHandCursor)
        self.btn_obs_toggle.setStyleSheet(SUCCESS_BTN_STYLE)
        self.btn_obs_toggle.clicked.connect(self._toggle_obs)

        hdr.addWidget(ico)
        hdr.addLayout(tv, 1)
        hdr.addWidget(self.btn_obs_toggle)
        root.addLayout(hdr)

        # 觸發規則與展框設定
        cfg_card = make_card_frame()
        cv = QVBoxLayout(cfg_card)
        cv.setContentsMargins(14, 12, 14, 12)
        cv.setSpacing(9)

        r1 = QHBoxLayout()
        self.chk_checkin = QCheckBox("觀眾簽到自動種植（初見＝嫩芽／常客＝山茶花／會員＝星光紙燈）")
        self.chk_checkin.stateChanged.connect(self._on_cfg_changed)
        r1.addWidget(self.chk_checkin)
        cv.addLayout(r1)

        r2 = QHBoxLayout()
        self.chk_sc = QCheckBox("收到 SC / 斗內自動放飛「燙金紙鶴」")
        self.chk_sc.stateChanged.connect(self._on_cfg_changed)
        r2.addWidget(self.chk_sc)
        cv.addLayout(r2)

        r3 = QHBoxLayout()
        r3.setSpacing(8)
        self.chk_kw = QCheckBox("聊天室關鍵字種花：")
        self.chk_kw.stateChanged.connect(self._on_cfg_changed)
        self.ed_kw = QLineEdit()
        self.ed_kw.setFixedWidth(130)
        self.ed_kw.setFixedHeight(28)
        self.ed_kw.textChanged.connect(self._on_cfg_changed)
        self.cmb_frame = QComboBox()
        self.cmb_frame.setFixedHeight(28)
        for code, lbl in FRAME_STYLE_OPTIONS:
            self.cmb_frame.addItem(lbl, code)
        self.cmb_frame.currentIndexChanged.connect(self._on_cfg_changed)
        attach_frame_style_hover_preview(self.cmb_frame, get_colors_fn=self.engine.cfg)
        r3.addWidget(self.chk_kw)
        r3.addWidget(self.ed_kw)
        r3.addWidget(QLabel("展框版型："))
        r3.addWidget(self.cmb_frame, 1)
        cv.addLayout(r3)

        r4 = QHBoxLayout()
        r4.setSpacing(8)
        r4.addWidget(QLabel("OBS 浮窗寬度："))
        self.sp_obs_w = QSpinBox()
        self.sp_obs_w.setRange(420, 1400)
        self.sp_obs_w.setSingleStep(20)
        self.sp_obs_w.setSuffix(" px")
        self.sp_obs_w.setFixedHeight(28)
        self.sp_obs_w.valueChanged.connect(self._on_cfg_changed)
        r4.addWidget(self.sp_obs_w)

        r4.addWidget(QLabel("高度："))
        self.sp_obs_h = QSpinBox()
        self.sp_obs_h.setRange(210, 720)
        self.sp_obs_h.setSingleStep(20)
        self.sp_obs_h.setSuffix(" px")
        self.sp_obs_h.setFixedHeight(28)
        self.sp_obs_h.valueChanged.connect(self._on_cfg_changed)
        r4.addWidget(self.sp_obs_h)

        r4.addWidget(QLabel("貼圖全域倍率："))
        self.sp_sprite_scale = QSpinBox()
        self.sp_sprite_scale.setRange(50, 250)
        self.sp_sprite_scale.setSingleStep(10)
        self.sp_sprite_scale.setSuffix(" %")
        self.sp_sprite_scale.setFixedHeight(28)
        self.sp_sprite_scale.setToolTip("統一放大或縮小所有自訂貼圖（會與下方各類別獨立大小相乘）")
        self.sp_sprite_scale.valueChanged.connect(self._on_cfg_changed)
        r4.addWidget(self.sp_sprite_scale)
        r4.addStretch()
        cv.addLayout(r4)
        root.addWidget(cfg_card)

        # 自訂替換手繪素材卡片（支援透明 PNG / WebP 多選隨機輪替 ＋ 獨立大小與活動方式）
        asset_card = make_card_frame()
        av = QVBoxLayout(asset_card)
        av.setContentsMargins(14, 12, 14, 12)
        av.setSpacing(7)

        lbl_a = QLabel("自訂貼圖素材、動作、高度與大小（14 種地面／空中／垂掛／飄落動作；高度：自動＝依動作，10% 頂端 ↔ 100% 地面）")
        lbl_a.setStyleSheet(f"font-size: 12px; font-weight: bold; color: {TEXT_PRIMARY};")
        av.addWidget(lbl_a)

        self._asset_labels = {}
        self._slot_motion_combos = {}
        self._slot_height_spins = {}
        self._slot_scale_spins = {}
        for cfg_key, slot_kind, title_txt, is_multi in (
            ("custom_sprout_paths", "sprout", "簽到嫩芽：", True),
            ("custom_flower_paths", "flower", "關鍵字花朵：", True),
            ("custom_lantern_paths", "lantern", "會員星燈：", True),
            ("custom_crane_paths", "crane", "SC 金紙鶴：", True),
            ("custom_bg_path", "", "生態瓶底圖：", False),
        ):
            ar = QHBoxLayout()
            ar.setSpacing(6)
            lt_a = QLabel(title_txt)
            lt_a.setFixedWidth(78)
            lt_a.setStyleSheet(f"font-size: 12px; color: {TEXT_PRIMARY};")
            lbl_val = QLabel("內建向量手繪" if is_multi else "內建水彩天空")
            lbl_val.setStyleSheet(f"font-size: 12px; color: {TEXT_MUTED};")
            self._asset_labels[cfg_key] = lbl_val

            ar.addWidget(lt_a)
            ar.addWidget(lbl_val, 1)

            if is_multi and slot_kind:
                cmb_m = QComboBox()
                cmb_m.setFixedHeight(28)
                cmb_m.setFixedWidth(166)
                cmb_m.setToolTip("滑鼠停在選項上即可即時觀看 60 FPS 貼圖活動預覽")
                for m_code, m_lbl in SPRITE_MOTION_OPTIONS:
                    cmb_m.addItem(m_lbl, m_code)
                cmb_m.currentIndexChanged.connect(self._on_cfg_changed)
                self._attach_motion_hover_preview(cmb_m, slot_kind)
                self._slot_motion_combos[slot_kind] = cmb_m
                ar.addWidget(cmb_m)

                sp_h = QSpinBox()
                sp_h.setRange(0, 100)
                sp_h.setSingleStep(5)
                sp_h.setSpecialValueText("高: 自動")
                sp_h.setPrefix("高: ")
                sp_h.setSuffix("%")
                sp_h.setFixedSize(98, 28)
                sp_h.setToolTip("貼圖垂直高度：自動＝依動作自動配置；10%＝靠近頂端，100%＝底部地面（同槽多隻自動帶自然微錯落）")
                sp_h.valueChanged.connect(self._on_cfg_changed)
                self._slot_height_spins[slot_kind] = sp_h
                ar.addWidget(sp_h)

                sp_s = QSpinBox()
                sp_s.setRange(40, 300)
                sp_s.setSingleStep(10)
                sp_s.setSuffix("%")
                sp_s.setFixedSize(68, 28)
                sp_s.setToolTip("單獨調整此類別自訂貼圖的大小倍率")
                sp_s.valueChanged.connect(self._on_cfg_changed)
                self._slot_scale_spins[slot_kind] = sp_s
                ar.addWidget(sp_s)

            btn_pick = QPushButton(" 選圖" if is_multi else " 選擇底圖")
            btn_pick.setIcon(get_duotone_icon("upload", 13, "blue"))
            btn_pick.setFixedHeight(28)
            btn_pick.setCursor(Qt.PointingHandCursor)
            btn_pick.setToolTip("可一次多選多張透明 PNG / WebP 隨機輪替" if is_multi else "選擇生態瓶自訂底圖")
            btn_pick.clicked.connect(lambda _c=False, k=cfg_key, m=is_multi: self._pick_custom_asset(k, m))

            btn_clr = QPushButton("還原")
            btn_clr.setFixedHeight(28)
            btn_clr.setFixedWidth(52)
            btn_clr.setCursor(Qt.PointingHandCursor)
            btn_clr.clicked.connect(lambda _c=False, k=cfg_key, m=is_multi, sk=slot_kind: self._clear_custom_asset(k, m, sk))

            ar.addWidget(btn_pick)
            ar.addWidget(btn_clr)
            av.addLayout(ar)
        root.addWidget(asset_card)

        # 即時互動測試列
        test_card = make_card_frame()
        tv2 = QVBoxLayout(test_card)
        tv2.setContentsMargins(14, 12, 14, 12)
        tv2.setSpacing(8)
        lbl_t = QLabel("現場測試與示範（點一下立刻看生態瓶長出植物與紙鶴）")
        lbl_t.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {TEXT_PRIMARY};")
        tv2.addWidget(lbl_t)

        t_row = QHBoxLayout()
        t_row.setSpacing(8)
        for txt, kind, tone in (
            ("種初見嫩芽", "sprout", "green"),
            ("開常客山茶花", "flower", "rose"),
            ("放會員星燈", "lantern", "amber"),
            ("放 SC 金紙鶴", "crane", "purple"),
        ):
            b = QPushButton(f" {txt}")
            b.setIcon(get_duotone_icon("plus", 13, tone))
            b.setFixedHeight(32)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _c=False, k=kind, nm=txt: self.engine.plant_specimen(f"測試·{nm[:2]}", kind=k))
            t_row.addWidget(b, 1)
        tv2.addLayout(t_row)

        t_row2 = QHBoxLayout()
        t_row2.setSpacing(8)
        btn_demo = QPushButton(" 一鍵載入示範花園 (12 株)")
        btn_demo.setIcon(get_duotone_icon("sparkle", 14, "blue"))
        btn_demo.setFixedHeight(32)
        btn_demo.setCursor(Qt.PointingHandCursor)
        btn_demo.setStyleSheet(PRIMARY_BTN_STYLE)
        btn_demo.clicked.connect(self.engine.seed_demo_garden)

        btn_clear = QPushButton(" 清空本場花園")
        btn_clear.setIcon(get_duotone_icon("trash", 14, "rose"))
        btn_clear.setFixedHeight(32)
        btn_clear.setCursor(Qt.PointingHandCursor)
        btn_clear.clicked.connect(self.engine.clear)
        t_row2.addWidget(btn_demo)
        t_row2.addStretch()
        t_row2.addWidget(btn_clear)
        tv2.addLayout(t_row2)
        root.addWidget(test_card)

        root.addStretch()

        # 下播紀念畫作匯出列
        exp_row = QHBoxLayout()
        exp_row.setSpacing(10)
        lbl_exp = QLabel("下播時可將今晚所有觀眾種出的生態瓶輸出為 1200×840 美術館紀念畫作（含全體創作者名錄）。")
        lbl_exp.setWordWrap(True)
        lbl_exp.setStyleSheet(f"font-size: 12px; color: {TEXT_MUTED};")

        btn_copy_art = QPushButton(" 複製畫作")
        btn_copy_art.setIcon(get_duotone_icon("copy", 14, "purple"))
        btn_copy_art.setFixedHeight(36)
        btn_copy_art.setCursor(Qt.PointingHandCursor)
        btn_copy_art.setStyleSheet(PURPLE_BTN_STYLE)
        btn_copy_art.clicked.connect(self._copy_artwork)

        btn_save_art = QPushButton(" 匯出紀念畫作 PNG")
        btn_save_art.setIcon(get_duotone_icon("download", 14, "amber"))
        btn_save_art.setFixedHeight(36)
        btn_save_art.setCursor(Qt.PointingHandCursor)
        btn_save_art.setStyleSheet(AMBER_BTN_STYLE)
        btn_save_art.clicked.connect(self._export_artwork)

        exp_row.addWidget(lbl_exp, 1)
        exp_row.addWidget(btn_copy_art)
        exp_row.addWidget(btn_save_art)
        root.addLayout(exp_row)

    def update_obs_btn_state(self, is_open: bool) -> None:
        if is_open:
            self.btn_obs_toggle.setText(" 關閉 OBS 生態瓶")
            self.btn_obs_toggle.setIcon(get_duotone_icon("stop", 14, "rose"))
            self.btn_obs_toggle.setProperty("_ytsc_dark_qss", STOP_BTN_STYLE)
            self.btn_obs_toggle.setStyleSheet(remap_stylesheet_for_theme(STOP_BTN_STYLE))
        else:
            self.btn_obs_toggle.setText(" 開啟 OBS 生態瓶")
            self.btn_obs_toggle.setIcon(get_duotone_icon("play", 14, "green"))
            self.btn_obs_toggle.setProperty("_ytsc_dark_qss", SUCCESS_BTN_STYLE)
            self.btn_obs_toggle.setStyleSheet(remap_stylesheet_for_theme(SUCCESS_BTN_STYLE))

    def _attach_motion_hover_preview(self, cmb: QComboBox, slot_kind: str) -> None:
        """為生態瓶貼圖活動方式掛載 60 FPS 即時動態預覽小窗（使用實際自訂貼圖或可愛小人剪影示範）。"""
        demo_sp = {
            "viewer": "preview",
            "kind": slot_kind,
            "rx": 0.5,
            "ry": 0.42,
            "float_y": 0.42,
            "lean": 0.0,
            "phase": 0.0,
            "speed": 1.6,
            "walk_dir": 1.0,
            "walk_speed": 0.14,
            "pause_until": 0.0,
            "next_idle_mono": time.monotonic() + 999.0,
            "last_step_mono": time.monotonic(),
        }
        last_motion_holder = {"m": ""}

        def _make_fallback_mascot() -> QPixmap:
            pm = QPixmap(72, 72)
            pm.fill(Qt.transparent)
            qp = QPainter(pm)
            qp.setRenderHint(QPainter.Antialiasing, True)
            qp.setPen(QPen(QColor("#2c2529"), 2.4))
            qp.setBrush(QColor("#e3a5b0"))
            qp.drawEllipse(12, 12, 46, 42)
            qp.drawLine(27, 54, 25, 65)
            qp.drawLine(43, 54, 46, 65)
            qp.setBrush(QColor("#2c2529"))
            qp.drawEllipse(38, 27, 4, 4)
            qp.drawEllipse(48, 27, 4, 4)
            qp.end()
            return pm

        fallback_pix = _make_fallback_mascot()

        def _render(p: QPainter, rect: QRectF, idx: int, _elapsed: float) -> None:
            m_code = str(cmb.itemData(idx) or "default")
            m_lbl = str(cmb.itemText(idx) or m_code)
            now = time.monotonic()
            if last_motion_holder["m"] != m_code:
                last_motion_holder["m"] = m_code
                demo_sp["rx"] = 0.28 if m_code in ("walk", "stroll_pause", "hop", "run", "float", "glide_air") else 0.50
                demo_sp["walk_dir"] = 1.0
                demo_sp["pause_until"] = 0.0
                demo_sp["next_idle_mono"] = now + (1.4 if m_code == "stroll_pause" else 999.0)
                demo_sp["last_step_mono"] = now

            c = self.engine.cfg()
            h_pct = int(c.get(f"custom_{slot_kind}_height", 0) or 0)
            h_tag = "自動" if h_pct <= 0 else f"{h_pct}%"

            fam = resolve_bundled_default_font()
            p.fillRect(rect, QColor(20, 22, 28, 242))
            p.setPen(QPen(QColor(186, 178, 166, 145), 1.0))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 4.0, 4.0)

            p.setFont(QFont(fam, 8, QFont.Bold))
            p.setPen(QColor("#b8b2a6"))
            p.drawText(QRectF(rect.x() + 10, rect.y() + 5, rect.width() - 20, 16), Qt.AlignLeft | Qt.AlignVCenter, f"動作預覽 · {m_lbl}（高度:{h_tag}）")

            stage = QRectF(rect.x() + 10, rect.y() + 24, rect.width() - 20, rect.height() - 32)
            p.save()
            p.setClipRect(stage)
            sky = QLinearGradient(stage.topLeft(), stage.bottomLeft())
            sky.setColorAt(0.0, QColor("#f5f2e9"))
            sky.setColorAt(1.0, QColor("#e7e4da"))
            p.fillRect(stage, sky)
            soil_y = stage.bottom() - 12.0
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#c7d1c6"))
            p.drawRect(QRectF(stage.left(), soil_y - 2.0, stage.width(), stage.bottom() - soil_y + 2.0))

            if h_pct > 0:
                ref_y = stage.top() + stage.height() * (h_pct / 100.0)
                p.setPen(QPen(QColor(120, 140, 155, 130), 0.9, Qt.DashLine))
                p.drawLine(QPointF(stage.left(), ref_y), QPointF(stage.right(), ref_y))

            paths = [x for x in (c.get(f"custom_{slot_kind}_paths") or []) if isinstance(x, str) and os.path.isfile(x)]
            pix = _load_terrarium_pixmap(paths[0]) if paths else None
            if pix is None:
                pix = fallback_pix
            _draw_custom_sprite_with_motion(
                p=p,
                rect=stage,
                soil_y=soil_y,
                sc=0.88,
                sp=demo_sp,
                custom_pix=pix,
                now=now,
                ease=1.0,
                total_scale=1.02,
                motion=m_code,
                is_dark=False,
                is_exhibition=False,
                height_pct=h_pct,
                bd_col=QColor("#9a958b"),
            )
            p.restore()
            p.setPen(QPen(QColor("#bdb7ab"), 0.9))
            p.setBrush(Qt.NoBrush)
            p.drawRect(stage)

        attach_combo_hover_preview(cmb, render_fn=_render, size=(288, 140), animate_fps=60)

    def _toggle_obs(self) -> None:
        if self.main_app and hasattr(self.main_app, "toggle_terrarium_obs"):
            self.main_app.toggle_terrarium_obs()

    def _load_cfg(self) -> None:
        c = self.engine.cfg()
        self._loading = True
        try:
            self.chk_checkin.setChecked(bool(c.get("plant_on_checkin", True)))
            self.chk_sc.setChecked(bool(c.get("plant_on_sc", True)))
            self.chk_kw.setChecked(bool(c.get("plant_on_keyword", True)))
            self.ed_kw.setText(str(c.get("keyword") or "!種花"))
            fi = self.cmb_frame.findData(str(c.get("frame_style") or "ed_gallery"))
            if fi >= 0:
                self.cmb_frame.setCurrentIndex(fi)
            self.sp_obs_w.setValue(int(c.get("obs_width", 720) or 720))
            self.sp_obs_h.setValue(int(c.get("obs_height", 340) or 340))
            self.sp_sprite_scale.setValue(int(c.get("custom_sprite_scale", 140) or 140))
            for sk, cmb in getattr(self, "_slot_motion_combos", {}).items():
                mi = cmb.findData(str(c.get(f"custom_{sk}_motion", "default") or "default"))
                if mi >= 0:
                    cmb.setCurrentIndex(mi)
            for sk, spn in getattr(self, "_slot_height_spins", {}).items():
                spn.setValue(int(c.get(f"custom_{sk}_height", 0) or 0))
            for sk, spn in getattr(self, "_slot_scale_spins", {}).items():
                spn.setValue(int(c.get(f"custom_{sk}_scale", 100) or 100))
            self._refresh_asset_labels()
        finally:
            self._loading = False

    def _refresh_asset_labels(self) -> None:
        c = self.engine.cfg()
        for cfg_key, lbl in getattr(self, "_asset_labels", {}).items():
            if cfg_key == "custom_bg_path":
                p = str(c.get(cfg_key) or "").strip()
                lbl.setText(os.path.basename(p) if (p and os.path.isfile(p)) else "內建水彩天空")
            else:
                paths = [p for p in (c.get(cfg_key) or []) if isinstance(p, str) and os.path.isfile(p)]
                if not paths:
                    lbl.setText("內建向量手繪")
                elif len(paths) == 1:
                    lbl.setText(f"已自訂：{os.path.basename(paths[0])}")
                else:
                    lbl.setText(f"已自訂 {len(paths)} 張（{os.path.basename(paths[0])} 等隨機輪替）")

    def _pick_custom_asset(self, cfg_key: str, is_multi: bool) -> None:
        c = self.engine.cfg()
        if is_multi:
            paths, _ = QFileDialog.getOpenFileNames(
                self, "選擇自訂透明素材圖片（可多選）", "", "圖片檔 (*.png *.webp *.gif *.jpg *.jpeg)"
            )
            if not paths:
                return
            c[cfg_key] = [p.replace("\\", "/") for p in paths]
        else:
            path, _ = QFileDialog.getOpenFileName(
                self, "選擇生態瓶自訂底圖", "", "圖片檔 (*.png *.webp *.jpg *.jpeg)"
            )
            if not path:
                return
            c[cfg_key] = path.replace("\\", "/")
        self._refresh_asset_labels()
        self.engine.save()
        self.engine.changed.emit()

    def _clear_custom_asset(self, cfg_key: str, is_multi: bool, slot_kind: str = "") -> None:
        c = self.engine.cfg()
        c[cfg_key] = [] if is_multi else ""
        if slot_kind:
            c[f"custom_{slot_kind}_scale"] = 100
            c[f"custom_{slot_kind}_motion"] = "default"
            c[f"custom_{slot_kind}_height"] = 0
            self._load_cfg()
        self._refresh_asset_labels()
        self.engine.save()
        self.engine.changed.emit()

    def _on_cfg_changed(self, *_args) -> None:
        if getattr(self, "_loading", False):
            return
        c = self.engine.cfg()
        c["plant_on_checkin"] = bool(self.chk_checkin.isChecked())
        c["plant_on_sc"] = bool(self.chk_sc.isChecked())
        c["plant_on_keyword"] = bool(self.chk_kw.isChecked())
        c["keyword"] = self.ed_kw.text().strip() or "!種花"
        c["frame_style"] = str(self.cmb_frame.currentData() or "ed_gallery")
        c["obs_width"] = int(self.sp_obs_w.value())
        c["obs_height"] = int(self.sp_obs_h.value())
        c["custom_sprite_scale"] = int(self.sp_sprite_scale.value())
        for sk, cmb in getattr(self, "_slot_motion_combos", {}).items():
            c[f"custom_{sk}_motion"] = str(cmb.currentData() or "default")
        for sk, spn in getattr(self, "_slot_height_spins", {}).items():
            c[f"custom_{sk}_height"] = int(spn.value())
        for sk, spn in getattr(self, "_slot_scale_spins", {}).items():
            c[f"custom_{sk}_scale"] = int(spn.value())
        self.engine.save()

    def _refresh_stats(self) -> None:
        uniq = len({s["viewer"] for s in self.engine.specimens})
        self.lbl_stats.setText(f"目前生態瓶：{len(self.engine.specimens)} 株作品 · {uniq} 位創作者")

    def _copy_artwork(self) -> None:
        pix = render_terrarium_artwork_pixmap(self.engine)
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setPixmap(pix)
        if self.main_app and hasattr(self.main_app, "show_toast"):
            self.main_app.show_toast("已複製共創紀念畫作至剪貼簿")

    def _export_artwork(self) -> None:
        pix = render_terrarium_artwork_pixmap(self.engine)
        default_name = f"觀眾共創生態畫作_{datetime.now().strftime('%Y%m%d_%H%M')}.png"
        path, _ = QFileDialog.getSaveFileName(self, "匯出觀眾共創紀念畫作", default_name, "PNG 圖片 (*.png)")
        if path:
            pix.save(path, "PNG")
            if self.main_app and hasattr(self.main_app, "show_toast"):
                self.main_app.show_toast(f"已匯出紀念畫作：{os.path.basename(path)}")
