"""
直播場次自動簽到系統（零門檻首句自動簽到 ＋ 場次制累積與連續簽到 Streak ＋ 里程碑稱號慶祝）：
1. CheckinEngine           — 監聽聊天室首句自動簽到、寫入 audience.db、發射簽到與里程碑事件
2. OBSCheckinOverlayWindow — 獨立透明 OBS 懸浮視窗（浮動通知卡 / 常駐簽到板 雙模式，同步 6 套藝廊主題）
3. CheckinManagerDialog    — 本場簽到名單、累積／連續簽到排行榜、可自訂里程碑稱號與 OBS 外觀設定
"""
import copy
from datetime import datetime
import math
import os
import threading
import time
import weakref
from typing import Dict, List, Optional, Tuple

try:
    import numpy as np
except Exception:
    np = None

try:
    import sounddevice as sd
except Exception:
    sd = None

from PyQt5.QtCore import QObject, QPoint, QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QFontMetrics,
    QIcon,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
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
    StylePresetBar,
    attach_frame_style_hover_preview,
    draw_jp_card_frame,
    get_default_preset_data,
)
from theme import (
    ACCENT_CYAN,
    ACCENT_GREEN,
    ACCENT_YELLOW,
    AMBER_BTN_STYLE,
    BG_CRUST,
    BG_ELEVATED,
    BG_MANTLE,
    BORDER_SUBTLE,
    DANGER_BTN_STYLE,
    MAIN_STYLESHEET,
    PRIMARY_BTN_STYLE,
    STOP_BTN_STYLE,
    SUB_TAB_STYLE,
    SUCCESS_BTN_STYLE,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SUB,
    make_card_frame,
    remap_stylesheet_for_theme,
)
from utils import BoundedLRUCache, format_display_name, get_http_session


DEFAULT_CHECKIN_MILESTONES: List[dict] = [
    {"count": 1, "title": "初訪旅人"},
    {"count": 3, "title": "微微熟悉"},
    {"count": 5, "title": "熟面孔"},
    {"count": 10, "title": "忠實聽眾"},
    {"count": 20, "title": "常駐夥伴"},
    {"count": 50, "title": "黃金鐵粉"},
    {"count": 100, "title": "傳奇守護者"},
]

# 5 階漸進式里程碑視覺規格（從低調啟程到靜奢典藏，隨門檻逐步升級質感與層次）
MILESTONE_TIER_SPECS: Dict[int, dict] = {
    1: {
        "roman": "TIER I",
        "name": "啟程",
        "accent": "#adb6c4",
        "accent_hi": "#d6dce6",
        "light_ink": "#4d5666",
        "bg_a": (24, 26, 31, 238),
        "bg_b": (29, 31, 36, 240),
        "bar_w": 2.6,
        "halo_alpha": 24,
        "sheen_alpha": 14,
        "double_border": False,
        "corner_ticks": False,
        "hold_bonus": 0.8,
    },
    2: {
        "roman": "TIER II",
        "name": "熟絡",
        "accent": "#76b89c",
        "accent_hi": "#b4e0cb",
        "light_ink": "#277355",
        "bg_a": (21, 26, 26, 242),
        "bg_b": (24, 31, 29, 244),
        "bar_w": 3.0,
        "halo_alpha": 36,
        "sheen_alpha": 20,
        "double_border": False,
        "corner_ticks": False,
        "hold_bonus": 1.2,
    },
    3: {
        "roman": "TIER III",
        "name": "陪伴",
        "accent": "#79a8d8",
        "accent_hi": "#bfd8f2",
        "light_ink": "#2a5d91",
        "bg_a": (20, 23, 31, 244),
        "bg_b": (24, 28, 38, 246),
        "bar_w": 3.4,
        "halo_alpha": 46,
        "sheen_alpha": 26,
        "double_border": True,
        "corner_ticks": False,
        "hold_bonus": 1.6,
    },
    4: {
        "roman": "TIER IV",
        "name": "榮耀",
        "accent": "#cfa968",
        "accent_hi": "#f0d9a8",
        "light_ink": "#8c651c",
        "bg_a": (22, 21, 20, 246),
        "bg_b": (30, 27, 22, 248),
        "bar_w": 3.8,
        "halo_alpha": 58,
        "sheen_alpha": 32,
        "double_border": True,
        "corner_ticks": True,
        "hold_bonus": 2.0,
    },
    5: {
        "roman": "TIER V",
        "name": "典藏",
        "accent": "#dfb09a",
        "accent_hi": "#f7dfc2",
        "light_ink": "#94464e",
        "bg_a": (24, 19, 21, 248),
        "bg_b": (33, 25, 24, 250),
        "bar_w": 4.2,
        "halo_alpha": 72,
        "sheen_alpha": 40,
        "double_border": True,
        "corner_ticks": True,
        "hold_bonus": 2.6,
    },
}


def compute_milestone_tier(level_idx: int, total_levels: int) -> int:
    if level_idx <= 0:
        return 1
    if total_levels <= 5:
        return max(1, min(5, level_idx))
    return max(1, min(5, 1 + int(round((level_idx - 1) * 4.0 / max(1, total_levels - 1)))))


def resolve_tier_colors(tier: int, cfg_milestone_color: str = "") -> Tuple[QColor, QColor, dict]:
    """依里程碑階級 (1..5) 回傳 (主色, 亮色, 規格字典)；Tier 4 會自然融合使用者自訂里程碑色。"""
    t = max(1, min(5, int(tier or 1)))
    spec = MILESTONE_TIER_SPECS[t]
    base = QColor(spec["accent"])
    hi = QColor(spec["accent_hi"])
    if t == 4 and cfg_milestone_color:
        custom = QColor(str(cfg_milestone_color))
        if custom.isValid():
            base = custom
            hi = QColor(
                min(255, int(custom.red() * 0.65 + 235 * 0.35)),
                min(255, int(custom.green() * 0.65 + 212 * 0.35)),
                min(255, int(custom.blue() * 0.60 + 158 * 0.40)),
            )
    return base, hi, spec

_CHECKIN_AVATAR_CACHE = BoundedLRUCache(maxsize=256)
_CHECKIN_AVATAR_PENDING: set = set()


def get_checkin_cfg(main_app) -> dict:
    """從 active profile 讀取或初始化直播簽到系統設定。"""
    prof = main_app.get_active_profile() if main_app and hasattr(main_app, "get_active_profile") else {}
    cfg = prof.setdefault("checkin_cfg", {})
    preset0 = get_default_preset_data("checkin_overlay")
    defaults = {
        "enabled": True,
        "milestone_sound": True,     # 達成里程碑時播放榮耀解鎖音效
        "milestone_sound_volume": 68,
        "display_mode": "toast",     # "toast" 浮動通知卡 | "board" 常駐本場簽到板
        "display_sec": 4.5,          # 浮動通知顯示秒數 (2.0 ~ 15.0)
        "width": 440,
        "max_board_rows": 6,
        "milestones": copy.deepcopy(DEFAULT_CHECKIN_MILESTONES),
        **preset0,
    }
    for k, v in defaults.items():
        if k not in cfg:
            cfg[k] = copy.deepcopy(v)
    if not isinstance(cfg.get("milestones"), list):
        cfg["milestones"] = copy.deepcopy(DEFAULT_CHECKIN_MILESTONES)
    return cfg


class _CheckinMilestoneSFX:
    """漸進式里程碑解鎖音效（Tier 1 輕柔雙音 → Tier 5 豐潤六音殿堂和弦，零外部音檔依賴）。"""

    _SR = 44100

    def __init__(self):
        self._chimes: Dict[int, object] = {}
        self._lock = threading.Lock()

    def _get_tier_chime(self, tier: int):
        t = max(1, min(5, int(tier or 2)))
        if np is None:
            return None
        cached = self._chimes.get(t)
        if cached is not None:
            return cached
        with self._lock:
            cached = self._chimes.get(t)
            if cached is None:
                cached = self._synth_milestone_fanfare(t)
                self._chimes[t] = cached
            return cached

    @classmethod
    def _velvet_bell_note(cls, freq: float, dur: float, amp: float, pan: float = 0.0):
        """溫潤現代電鋼琴／琉璃鐘音色（柔和起音、純淨泛音、絕不刺耳）。"""
        n = max(1, int(cls._SR * dur))
        t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
        env_a = 1.0 - np.exp(-t * 240.0)
        sig = (
            1.00 * np.sin(2.0 * np.pi * freq * t).astype(np.float32) * np.exp(-t * 2.8).astype(np.float32)
            + 0.22 * np.sin(2.0 * np.pi * (freq * 2.0) * t).astype(np.float32) * np.exp(-t * 5.8).astype(np.float32)
            + 0.06 * np.sin(2.0 * np.pi * (freq * 3.0) * t).astype(np.float32) * np.exp(-t * 10.5).astype(np.float32)
        )
        mono = sig * env_a * amp * 0.56
        pan_c = max(-1.0, min(1.0, float(pan)))
        gl = math.sqrt(0.5 * (1.0 - pan_c))
        gr = math.sqrt(0.5 * (1.0 + pan_c))
        return np.stack([mono * gl, mono * gr], axis=1).astype(np.float32)

    @classmethod
    def _studio_reverb(cls, stereo, wet: float = 0.22):
        out = stereo.copy()
        n = out.shape[0]
        for delay_ms, gain, swap in (
            (31.0, 0.42, False),
            (59.0, 0.28, True),
            (97.0, 0.16, False),
        ):
            d = int(cls._SR * delay_ms / 1000.0)
            if 0 < d < n:
                src = stereo[:-d, ::-1] if swap else stereo[:-d]
                out[d:] += src * (wet * gain)
        return out

    @classmethod
    def _synth_milestone_fanfare(cls, tier: int = 2):
        # 依 Tier 1..5 漸進增加音符層次、和聲張力與殘響空間感
        if tier == 1:
            dur, wet = 0.85, 0.16
            notes = [
                (0.000, 587.33, 0.65, 0.30, -0.15),  # D5
                (0.090, 880.00, 0.72, 0.28, +0.15),  # A5
            ]
        elif tier == 2:
            dur, wet = 1.15, 0.20
            notes = [
                (0.000, 659.25, 0.78, 0.32, -0.22),  # E5
                (0.090, 987.77, 0.88, 0.30, +0.18),  # B5
                (0.185, 1318.51, 0.92, 0.26, 0.00),  # E6
            ]
        elif tier == 3:
            dur, wet = 1.38, 0.24
            notes = [
                (0.000, 523.25, 0.88, 0.30, -0.28),  # C5
                (0.085, 659.25, 0.92, 0.30, -0.10),  # E5
                (0.175, 987.77, 1.00, 0.30, +0.14),  # B5
                (0.265, 1479.98, 1.05, 0.26, +0.26), # F#6
            ]
        elif tier == 4:
            dur, wet = 1.60, 0.28
            notes = [
                (0.000, 440.00, 1.15, 0.28, -0.32),  # A4
                (0.080, 659.25, 1.10, 0.30, -0.16),  # E5
                (0.165, 830.61, 1.15, 0.30, +0.04),  # G#5
                (0.250, 987.77, 1.20, 0.28, +0.20),  # B5
                (0.340, 1661.22, 1.22, 0.24, 0.00),  # G#6
            ]
        else:
            dur, wet = 1.95, 0.34
            notes = [
                (0.000, 329.63, 1.55, 0.26, -0.35),  # E4 (warm bass)
                (0.070, 493.88, 1.40, 0.28, -0.22),  # B4
                (0.145, 659.25, 1.38, 0.30, -0.06),  # E5
                (0.220, 830.61, 1.38, 0.30, +0.10),  # G#5
                (0.300, 1244.51, 1.42, 0.28, +0.24), # D#6
                (0.385, 1975.53, 1.50, 0.24, 0.00),  # B6 (celesta shimmer)
            ]

        n = int(cls._SR * dur)
        buf = np.zeros((n, 2), dtype=np.float32)
        for st, freq, ndur, amp, pan in notes:
            idx = int(st * cls._SR)
            seg = cls._velvet_bell_note(freq, ndur, amp, pan=pan)
            end = min(n, idx + seg.shape[0])
            if end > idx:
                buf[idx:end] += seg[: end - idx]

        buf = cls._studio_reverb(buf, wet=wet)
        fade_n = min(n, int(cls._SR * 0.16))
        if fade_n > 0:
            buf[-fade_n:] *= np.linspace(1.0, 0.0, fade_n, dtype=np.float32)[:, None]
        peak = float(np.max(np.abs(buf))) or 1.0
        return (buf / max(1.0, peak * 1.18)).astype(np.float32)

    def play_milestone(self, volume: float = 0.68, tier: int = 2) -> None:
        if sd is None or np is None or volume <= 0.01:
            return
        chime = self._get_tier_chime(tier)
        if chime is None:
            return
        vol = max(0.0, min(1.0, float(volume)))

        def _worker():
            try:
                sd.play(chime * vol, self._SR, blocking=False)
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()


_CHECKIN_MILESTONE_SFX = _CheckinMilestoneSFX()


class CheckinEngine(QObject):
    """直播場次首句自動簽到引擎：自動跟隨場次、快取防重複查表、發射簽到與里程碑通知。"""

    checked_in = pyqtSignal(dict)
    session_changed = pyqtSignal(str, str)  # (session_id, session_title)
    config_changed = pyqtSignal()

    def __init__(self, main_app, parent=None):
        super().__init__(parent)
        self.main_app = main_app
        self._manual_session_id: str = ""
        self._manual_session_title: str = ""
        self._tracked_session_id: str = ""
        self._seen_vkeys: set = set()
        self._recent_events: List[dict] = []
        self._test_seq: int = 0
        self._test_ms_idx: int = 0
        self._auto_history_synced: bool = False

    def active_session_id(self) -> str:
        if self._manual_session_id:
            return self._manual_session_id
        app_sid = getattr(self.main_app, "current_session_id", "") or ""
        return app_sid or datetime.now().strftime("%Y-%m-%d")

    def active_session_title(self) -> str:
        if self._manual_session_id:
            return self._manual_session_title or self._manual_session_id
        return getattr(self.main_app, "current_session_title", "") or self.active_session_id()

    def sync_from_audience_history(self) -> dict:
        """從觀眾管理（audience.db）歷史場次紀錄回補簽到、連簽與漸進稱號，並刷新本場名單。"""
        db = getattr(self.main_app, "audience_db", None)
        if db is None or not hasattr(db, "sync_checkins_from_audience_history"):
            return {"sessions_total": 0, "sessions_added": 0, "records_added": 0, "total_records": 0, "total_viewers": 0}
        cfg = get_checkin_cfg(self.main_app)
        res = db.sync_checkins_from_audience_history(milestones=cfg.get("milestones"))
        self._auto_history_synced = True
        # 重新載入本場快取
        self._tracked_session_id = ""
        self._ensure_session_sync()
        return res

    def _ensure_session_sync(self) -> str:
        db = getattr(self.main_app, "audience_db", None)
        # 若觀眾管理已有尚未同步的歷史場次，首次存取時自動回補一次（冪等且不重複計數）
        if not self._auto_history_synced and db is not None and hasattr(db, "count_unsynced_audience_sessions"):
            self._auto_history_synced = True
            try:
                if db.count_unsynced_audience_sessions() > 0:
                    cfg = get_checkin_cfg(self.main_app)
                    db.sync_checkins_from_audience_history(milestones=cfg.get("milestones"))
            except Exception:
                pass

        sid = self.active_session_id()
        if sid != self._tracked_session_id:
            self._tracked_session_id = sid
            self._seen_vkeys.clear()
            self._recent_events.clear()
            # 從 DB 預載本場次已簽到名單（重開程式續播時不重複彈出已簽過的人）
            if db is not None:
                cfg = get_checkin_cfg(self.main_app)
                rows = db.get_session_checkins(sid, milestones=cfg.get("milestones"))
                for r in rows:
                    self._seen_vkeys.add(r["viewer_key"])
                self._recent_events = rows
            self.session_changed.emit(sid, self.active_session_title())
        return sid

    def start_new_session(self, title: str = "") -> str:
        """手動開啟新的一場簽到場次（所有觀眾可重新簽到，連續簽到自動延續計算）。"""
        now_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        new_sid = f"chk_{now_str}"
        self._manual_session_id = new_sid
        self._manual_session_title = title.strip() or f"直播場次 ({datetime.now().strftime('%m/%d %H:%M')})"
        self._ensure_session_sync()
        return new_sid

    def recent_session_events(self) -> List[dict]:
        self._ensure_session_sync()
        return list(self._recent_events)

    def current_session_count(self) -> int:
        self._ensure_session_sync()
        return len(self._seen_vkeys)

    def process_chat_message(self, data: dict) -> Optional[dict]:
        """聊天室收到訊息時呼叫：若為該觀眾於本場首次發言，自動完成簽到並發射通知。"""
        cfg = get_checkin_cfg(self.main_app)
        if not cfg.get("enabled", True):
            return None
        db = getattr(self.main_app, "audience_db", None)
        if db is None:
            return None

        platform = str(data.get("platform") or "YouTube").strip()
        raw_name = str(data.get("name") or "觀眾").strip()
        viewer_id = str(data.get("viewer_id") or raw_name).strip()
        if not viewer_id:
            return None
        vkey = f"{platform}_{viewer_id}"

        sid = self._ensure_session_sync()
        if vkey in self._seen_vkeys:
            return None

        clean_name = format_display_name(raw_name) or raw_name
        ev = db.record_session_checkin(
            viewer_key=vkey,
            session_id=sid,
            session_title=self.active_session_title(),
            display_name=clean_name,
            platform=platform,
            avatar_url=str(data.get("avatar") or ""),
            is_member=bool(data.get("is_member", False)),
            milestones=cfg.get("milestones"),
        )
        self._seen_vkeys.add(vkey)
        if ev is not None:
            self._recent_events.append(ev)
            self.checked_in.emit(ev)
        return ev

    def trigger_test_checkin(self, milestone: bool = False) -> dict:
        """發射一筆不寫入資料庫的測試簽到通知；里程碑模式會依階級由淺入深輪播預覽。"""
        self._test_seq += 1
        cfg = get_checkin_cfg(self.main_app)
        ms_list = sorted(
            [m for m in (cfg.get("milestones") or DEFAULT_CHECKIN_MILESTONES) if isinstance(m, dict)],
            key=lambda x: int(x.get("count", 0) or 0),
        )
        if not ms_list:
            ms_list = list(DEFAULT_CHECKIN_MILESTONES)

        if milestone:
            idx = self._test_ms_idx % len(ms_list)
            self._test_ms_idx += 1
            pick = ms_list[idx]
            cnt = int(pick.get("count", 10) or 10)
            tl = str(pick.get("title") or "忠實聽眾")
            nxt = ms_list[idx + 1] if idx + 1 < len(ms_list) else None
            tier = compute_milestone_tier(idx + 1, len(ms_list))
            ev = {
                "viewer_key": f"test_ms_{self._test_seq}",
                "session_id": self.active_session_id(),
                "display_name": f"測試觀眾 #{self._test_seq}",
                "platform": "YouTube",
                "avatar_url": "",
                "is_member": True,
                "rank_in_session": max(1, len(self._recent_events) + 1),
                "total_checkins": cnt,
                "streak": min(cnt, max(1, cnt // 2)),
                "max_streak": min(cnt, max(1, cnt)),
                "title_badge": tl,
                "milestone_unlocked": True,
                "milestone_threshold": cnt,
                "milestone_tier": tier,
                "milestone_level": idx + 1,
                "milestone_total": len(ms_list),
                "prev_threshold": cnt,
                "next_threshold": int(nxt.get("count", 0)) if nxt else 0,
                "next_title": str(nxt.get("title") or "") if nxt else "",
                "checked_in_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "is_test": True,
            }
        else:
            # 一般簽到測試依序輪播 Tier 1 → Tier 5 觀眾，方便一次檢視各里程碑階級的進場視覺差異
            sample_tots = [2, 6, 14, 55, 118]
            tot = sample_tots[(self._test_seq - 1) % len(sample_tots)]
            cur_idx = 0
            cur_tl = ""
            prev_th = 0
            nxt_th, nxt_tl = 0, ""
            for i_m, m in enumerate(ms_list, 1):
                c_m = int(m.get("count", 0) or 0)
                if tot >= c_m:
                    cur_idx = i_m
                    cur_tl = str(m.get("title") or "")
                    prev_th = c_m
                elif nxt_th == 0:
                    nxt_th = c_m
                    nxt_tl = str(m.get("title") or "")
            ev = {
                "viewer_key": f"test_std_{self._test_seq}",
                "session_id": self.active_session_id(),
                "display_name": f"測試觀眾 #{self._test_seq}",
                "platform": "YouTube" if self._test_seq % 2 == 1 else "Twitch",
                "avatar_url": "",
                "is_member": (self._test_seq % 2 == 0),
                "rank_in_session": max(1, len(self._recent_events) + 1),
                "total_checkins": tot,
                "streak": min(tot, 2 + (self._test_seq % 6)),
                "max_streak": min(tot, 8),
                "title_badge": cur_tl or str(ms_list[0].get("title") or "初訪旅人"),
                "milestone_unlocked": False,
                "milestone_threshold": 0,
                "milestone_tier": compute_milestone_tier(cur_idx, len(ms_list)) if cur_idx > 0 else 1,
                "milestone_level": cur_idx,
                "milestone_total": len(ms_list),
                "prev_threshold": prev_th,
                "next_threshold": nxt_th,
                "next_title": nxt_tl,
                "checked_in_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "is_test": True,
            }
        self.checked_in.emit(ev)
        return ev


class OBSCheckinOverlayWindow(QWidget):
    """獨立透明 OBS 直播簽到浮窗（支援「浮動通知卡」與「常駐簽到板」雙模式，同步 6 套藝廊主題）。"""

    _avatar_ready = pyqtSignal(str, QImage)

    def __init__(self, main_app, engine: CheckinEngine):
        super().__init__()
        self.main_app = main_app
        self.engine = engine

        self.setWindowTitle("[OBS 畫面] 直播簽到通知")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMouseTracking(True)

        self._drag_pos: Optional[QPoint] = None
        self._resizing = False
        self._resize_origin_pos: Optional[QPoint] = None
        self._resize_origin_size: Optional[QSize] = None

        self._queue: List[dict] = []
        self._active_event: Optional[dict] = None
        self._active_started_mono: float = 0.0
        self._has_ever_triggered: bool = False
        self._board_items: List[dict] = list(self.engine.recent_session_events())

        self._avatar_ready.connect(self._on_avatar_ready)
        self.engine.checked_in.connect(self._on_checked_in)
        self.engine.session_changed.connect(self._on_session_changed)
        self.engine.config_changed.connect(self.apply_cfg_geometry)

        self.apply_cfg_geometry()

        self._anim_timer = QTimer(self)
        self._anim_timer.timeout.connect(self._on_tick)
        self._anim_timer.start(16)

    def _cfg(self) -> dict:
        return get_checkin_cfg(self.main_app)

    def apply_cfg_geometry(self) -> None:
        cfg = self._cfg()
        cfg_w = max(320, min(680, int(cfg.get("width", 440) or 440)))
        mode = str(cfg.get("display_mode", "toast") or "toast")
        if mode == "board":
            rows = max(3, min(12, int(cfg.get("max_board_rows", 6) or 6)))
            w = cfg_w
            h = 74 + rows * 34 + 16
        else:
            w = max(460, cfg_w)
            h = 166
        self.resize(w, h)
        self.update()

    def _activate_next_event(self, ev: dict, now: float) -> None:
        self._active_event = ev
        self._active_started_mono = now
        if ev.get("milestone_unlocked"):
            cfg = self._cfg()
            if cfg.get("milestone_sound", True):
                vol = max(0, min(100, int(cfg.get("milestone_sound_volume", 68) or 68))) / 100.0
                tier = int(ev.get("milestone_tier", 2) or 2)
                _CHECKIN_MILESTONE_SFX.play_milestone(vol, tier=tier)

    def _on_session_changed(self, _sid: str, _title: str) -> None:
        self._board_items = list(self.engine.recent_session_events())
        self.update()

    def _on_checked_in(self, ev: dict) -> None:
        self._has_ever_triggered = True
        self._queue.append(dict(ev))
        self._board_items.append(dict(ev))
        if len(self._board_items) > 40:
            self._board_items = self._board_items[-40:]
        av = str(ev.get("avatar_url") or "").strip()
        if av:
            self._ensure_avatar_loaded(av)
        self.update()

    def _ensure_avatar_loaded(self, url: str) -> Optional[QPixmap]:
        cached = _CHECKIN_AVATAR_CACHE.get(url)
        if cached is not None:
            return cached
        if url in _CHECKIN_AVATAR_PENDING:
            return None
        _CHECKIN_AVATAR_PENDING.add(url)
        wref = weakref.ref(self)

        def _worker():
            try:
                resp = get_http_session().get(url, timeout=6)
                if resp.status_code == 200 and resp.content:
                    img = QImage.fromData(resp.content)
                    if not img.isNull():
                        self_obj = wref()
                        if self_obj is not None:
                            self_obj._avatar_ready.emit(url, img)
            except Exception:
                pass
            finally:
                _CHECKIN_AVATAR_PENDING.discard(url)

        threading.Thread(target=_worker, daemon=True).start()
        return None

    def _on_avatar_ready(self, url: str, img: QImage) -> None:
        pix = QPixmap.fromImage(img).scaled(52, 52, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        _CHECKIN_AVATAR_CACHE.set(url, pix)
        self.update()

    def _on_tick(self) -> None:
        cfg = self._cfg()
        if str(cfg.get("display_mode", "toast")) != "toast":
            return
        now = time.monotonic()
        if self._active_event is None:
            if self._queue:
                self._activate_next_event(self._queue.pop(0), now)
                self.update()
            return
        is_ms = bool(self._active_event.get("milestone_unlocked"))
        hold_sec = max(2.0, min(15.0, float(cfg.get("display_sec", 4.5) or 4.5)))
        tier = max(1, min(5, int(self._active_event.get("milestone_tier", 1) or 1)))
        if is_ms:
            in_sec, out_sec = 0.42, 0.42
            hold_sec += float(MILESTONE_TIER_SPECS[tier]["hold_bonus"])
        else:
            in_sec, out_sec = 0.35, 0.38
            if tier == 4:
                hold_sec += 0.4
            elif tier >= 5:
                hold_sec += 0.8
        total_sec = in_sec + hold_sec + out_sec
        if (now - self._active_started_mono) >= total_sec:
            self._active_event = None
            if self._queue:
                self._activate_next_event(self._queue.pop(0), now)
        self.update()

    def _make_font(self, family: str, pt: int, bold: bool = False) -> QFont:
        f = QFont(family or "源樣明體月 SB", max(9, int(pt)))
        f.setBold(bold)
        return f

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)

        cfg = self._cfg()
        mode = str(cfg.get("display_mode", "toast") or "toast")
        if mode == "board":
            self._paint_board_mode(p, cfg)
        else:
            self._paint_toast_mode(p, cfg)
        p.end()

    def _paint_toast_mode(self, p: QPainter, cfg: dict) -> None:
        w, h = self.width(), self.height()
        # 尚未有簽到事件前顯示半透明定位預覽框，方便 OBS 視窗擷取對位
        if self._active_event is None:
            if not self._has_ever_triggered:
                r = QRectF(14, 20, w - 28, h - 40)
                p.setPen(QPen(QColor(166, 191, 196, 165), 1.2, Qt.DashLine))
                p.setBrush(QColor(18, 20, 24, 150))
                p.drawRect(r)
                p.setPen(QColor("#ecebe8"))
                p.setFont(self._make_font(str(cfg.get("font_family", "")), 12, bold=True))
                p.drawText(r.adjusted(10, 22, -10, -40), Qt.AlignCenter, "OBS 直播簽到通知預留區（拖曳調整位置）")
                p.setPen(QColor("#a3a19c"))
                p.setFont(self._make_font(str(cfg.get("font_family", "")), 10, bold=False))
                p.drawText(r.adjusted(10, 56, -10, -14), Qt.AlignCenter, "觀眾本場首次發言即自動彈出 · 里程碑達標自動切換質感紀念卡")
            return

        ev = self._active_event
        now = time.monotonic()
        elapsed = max(0.0, now - self._active_started_mono)
        if bool(ev.get("milestone_unlocked", False)):
            self._paint_milestone_toast(p, cfg, ev, now, elapsed)
            return

        in_dur = 0.35
        tier = max(1, min(5, int(ev.get("milestone_tier", 1) or 1)))
        hold_dur = max(2.0, min(15.0, float(cfg.get("display_sec", 4.5) or 4.5))) + (0.4 if tier == 4 else (0.8 if tier >= 5 else 0.0))
        out_dur = 0.38

        if elapsed < in_dur:
            t = elapsed / in_dur
            ease = 1.0 - (1.0 - t) ** 3
            alpha = ease
            offset_y = (1.0 - ease) * 18.0
        elif elapsed < in_dur + hold_dur:
            alpha = 1.0
            offset_y = 0.0
        else:
            t = min(1.0, (elapsed - in_dur - hold_dur) / out_dur)
            ease = 1.0 - t * t
            alpha = ease
            offset_y = -t * 14.0

        p.save()
        p.setOpacity(max(0.0, min(1.0, alpha)))
        p.translate(0.0, offset_y)

        # 一般簽到卡置中於透明畫布，依觀眾所屬里程碑階級呈現 5 階差異化視覺特效
        cfg_w = max(320, min(w - 16, int(cfg.get("width", 440) or 440)))
        card_h = 118.0
        card_x = (w - cfg_w) * 0.5
        card_y = (h - card_h) * 0.5
        card_rect = QRectF(card_x, card_y, cfg_w, card_h)
        av_pix = _CHECKIN_AVATAR_CACHE.get(str(ev.get("avatar_url") or ""))
        _draw_tiered_regular_checkin_card(p, card_rect, cfg, ev, elapsed=elapsed, av_pix=av_pix)
        p.restore()

    def _paint_milestone_toast(self, p: QPainter, cfg: dict, ev: dict, now: float, elapsed: float) -> None:
        """5 階漸進式靜奢里程碑紀念卡（依階級由素雅銀灰 → 青瓷 → 暮藍 → 香檳金 → 曜石玫瑰金遞增）。"""
        w, h = float(self.width()), float(self.height())
        tier = max(1, min(5, int(ev.get("milestone_tier", 2) or 2)))
        spec = MILESTONE_TIER_SPECS[tier]
        in_dur = 0.42
        hold_dur = max(2.0, min(15.0, float(cfg.get("display_sec", 4.5) or 4.5))) + float(spec["hold_bonus"])
        out_dur = 0.42

        if elapsed < in_dur:
            t = elapsed / in_dur
            ease = 1.0 - (1.0 - t) ** 3
            alpha = ease
            offset_y = (1.0 - ease) * 12.0
        elif elapsed < in_dur + hold_dur:
            alpha = 1.0
            offset_y = 0.0
        else:
            t = min(1.0, (elapsed - in_dur - hold_dur) / out_dur)
            alpha = max(0.0, 1.0 - t * t)
            offset_y = -t * 10.0

        p.save()
        p.setOpacity(max(0.0, min(1.0, alpha)))
        p.translate(0.0, offset_y)
        card_rect = QRectF(14.0, 12.0, w - 28.0, h - 24.0)
        av_pix = _CHECKIN_AVATAR_CACHE.get(str(ev.get("avatar_url") or ""))
        _draw_progressive_milestone_card(p, card_rect, cfg, ev, elapsed=elapsed, av_pix=av_pix)
        p.restore()

    def _paint_board_mode(self, p: QPainter, cfg: dict) -> None:
        w, h = self.width(), self.height()
        card_rect = QRectF(8, 8, w - 16, h - 16)
        bg_alpha = int(round(max(10, min(100, int(cfg.get("bg_opacity", 94) or 94))) * 2.55))
        bd_col = str(cfg.get("border_color") or "#c2bfba")
        ac_col = str(cfg.get("accent_color") or "#1c1d20")
        ms_col = str(cfg.get("milestone_color") or "#b58d52")
        bw = max(0.0, float(cfg.get("border_width", 1) or 1))
        cr = max(0.0, float(cfg.get("corner_radius", 0) or 0))

        draw_jp_card_frame(
            p,
            card_rect,
            frame_style=str(cfg.get("frame_style") or "ed_gallery"),
            bg_color=str(cfg.get("bg_color") or "#f2f1ef"),
            bg_alpha=bg_alpha,
            border_color=bd_col,
            border_width=bw,
            corner_radius=cr,
            accent_color=ac_col,
            title_tag="CHECK-IN BOARD",
            compact=False,
        )

        font_fam = str(cfg.get("font_family") or "源樣明體月 SB")
        base_pt = max(11, min(20, int(cfg.get("font_size", 15) or 15)))
        ink = QColor(str(cfg.get("text_color") or "#18181b"))
        muted = QColor(str(cfg.get("muted_color") or "#7a7772"))

        # 標頭摘要
        total_now = max(self.engine.current_session_count(), len(self._board_items))
        p.setFont(self._make_font(font_fam, base_pt, bold=True))
        p.setPen(ink)
        p.drawText(
            QRectF(card_rect.x() + 18, card_rect.y() + 26, card_rect.width() - 36, 26),
            Qt.AlignLeft | Qt.AlignVCenter,
            f"本場已簽到 {total_now} 位觀眾",
        )
        p.setPen(QPen(QColor(bd_col), 0.9))
        p.drawLine(
            int(card_rect.x() + 18),
            int(card_rect.y() + 56),
            int(card_rect.right() - 18),
            int(card_rect.y() + 56),
        )

        max_rows = max(3, min(12, int(cfg.get("max_board_rows", 6) or 6)))
        recent = list(reversed(self._board_items))[:max_rows]
        if not recent:
            p.setFont(self._make_font(font_fam, max(10, base_pt - 3)))
            p.setPen(muted)
            p.drawText(
                QRectF(card_rect.x() + 18, card_rect.y() + 68, card_rect.width() - 36, 36),
                Qt.AlignCenter,
                "等待觀眾在聊天室發言自動簽到...",
            )
            return

        y = card_rect.y() + 66.0
        row_h = 34.0
        f_row = self._make_font(font_fam, max(10, base_pt - 2), bold=True)
        f_meta = self._make_font(font_fam, max(9, base_pt - 4), bold=False)
        fm_row = QFontMetrics(f_row)
        is_dark_board = QColor(str(cfg.get("bg_color") or "#f2f1ef")).lightness() < 128
        for item in recent:
            rk = int(item.get("rank_in_session", 1) or 1)
            nm = str(item.get("display_name") or "觀眾")
            tot = int(item.get("total_checkins", 1) or 1)
            st = int(item.get("streak", 1) or 1)
            tl = str(item.get("title_badge") or "").strip()
            t_lvl = max(1, min(5, int(item.get("milestone_tier", 1) or 1)))
            t_base, _t_hi, t_sp = resolve_tier_colors(t_lvl, ms_col)
            row_tier_col = t_base if is_dark_board else QColor(t_sp["light_ink"])

            p.setFont(f_meta)
            p.setPen(row_tier_col if t_lvl >= 2 else QColor(ac_col))
            p.drawText(QRectF(card_rect.x() + 18, y, 36, row_h), Qt.AlignLeft | Qt.AlignVCenter, f"#{rk:02d}")

            star_p = "◆ " if t_lvl >= 3 else ""
            right_txt = f"累{tot} · 連{st}" + (f" · {star_p}{tl}" if tl else "")
            p.setFont(f_meta)
            rw = QFontMetrics(f_meta).horizontalAdvance(right_txt) + 10.0
            name_w = max(70.0, card_rect.width() - 36.0 - 40.0 - rw)
            p.setFont(f_row)
            p.setPen(ink)
            p.drawText(
                QRectF(card_rect.x() + 56, y, name_w, row_h),
                Qt.AlignLeft | Qt.AlignVCenter,
                fm_row.elidedText(nm, Qt.ElideRight, int(name_w)),
            )

            p.setFont(f_meta)
            p.setPen(row_tier_col if t_lvl >= 3 else muted)
            p.drawText(
                QRectF(card_rect.right() - 18.0 - rw, y, rw, row_h),
                Qt.AlignRight | Qt.AlignVCenter,
                right_txt,
            )
            y += row_h

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            if event.pos().x() >= self.width() - 18 and event.pos().y() >= self.height() - 18:
                self._resizing = True
                self._resize_origin_pos = event.globalPos()
                self._resize_origin_size = self.size()
            else:
                self._drag_pos = event.globalPos() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._resizing and self._resize_origin_pos is not None and self._resize_origin_size is not None:
            delta = event.globalPos() - self._resize_origin_pos
            new_w = max(320, min(680, self._resize_origin_size.width() + delta.x()))
            self._cfg()["width"] = int(new_w)
            self.apply_cfg_geometry()
            event.accept()
        elif self._drag_pos is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPos() - self._drag_pos)
            event.accept()
        else:
            if event.pos().x() >= self.width() - 18 and event.pos().y() >= self.height() - 18:
                self.setCursor(Qt.SizeFDiagCursor)
            else:
                self.setCursor(Qt.OpenHandCursor)

    def mouseReleaseEvent(self, _event) -> None:
        if self._resizing and self.main_app and hasattr(self.main_app, "save_config"):
            self.main_app.save_config()
        self._resizing = False
        self._drag_pos = None

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(MAIN_STYLESHEET)
        cur_mode = str(self._cfg().get("display_mode", "toast"))
        act_swap = menu.addAction("切換為「常駐簽到板」" if cur_mode == "toast" else "切換為「浮動通知卡」")
        act_t1 = menu.addAction("測試一般簽到通知")
        act_t2 = menu.addAction("測試里程碑慶祝通知")
        menu.addSeparator()
        act_close = menu.addAction("關閉簽到浮窗")
        chosen = menu.exec_(event.globalPos())
        if chosen == act_swap:
            self._cfg()["display_mode"] = "board" if cur_mode == "toast" else "toast"
            self.apply_cfg_geometry()
            self.engine.config_changed.emit()
            if self.main_app and hasattr(self.main_app, "save_config"):
                self.main_app.save_config()
        elif chosen == act_t1:
            self.engine.trigger_test_checkin(milestone=False)
        elif chosen == act_t2:
            self.engine.trigger_test_checkin(milestone=True)
        elif chosen == act_close:
            self.close()

    def closeEvent(self, event) -> None:
        self._anim_timer.stop()
        if self.main_app and hasattr(self.main_app, "on_checkin_obs_closed"):
            self.main_app.on_checkin_obs_closed()
        super().closeEvent(event)


def _draw_tiered_regular_checkin_card(
    p: QPainter,
    card_rect: QRectF,
    cfg: dict,
    ev: dict,
    elapsed: float = 0.5,
    av_pix: Optional[QPixmap] = None,
) -> None:
    """
    共用 5 階差異化「一般簽到卡」繪製器（保留使用者選擇的主題框架，同時讓不同里程碑觀眾每次簽到都有專屬階級待遇）：
    - Tier 1 (啟程): 素雅主題原框
    - Tier 2 (熟絡): 左側青瓷細飾條 ＋ 階級頭像環 ＋ 青瓷稱號框與進度條
    - Tier 3 (陪伴): 左側暮藍漸層條 ＋ 柔和頭像微光 ＋ 進場斜光掃過 ＋ 鑽石徽記稱號
    - Tier 4 (榮耀): 左側香檳流金條 ＋ 上下內層金線 ＋ 頂部流光軌 ＋ 流金頭像環
    - Tier 5 (典藏): 左側玫瑰金流光條 ＋ 四隅典藏角標 ＋ 頭像雙重星環 ＋ 右上 TIER V 典藏標記
    """
    tier = max(1, min(5, int(ev.get("milestone_tier", 1) or 1)))
    bg_hex = str(cfg.get("bg_color") or "#f2f1ef")
    bg_alpha = int(round(max(10, min(100, int(cfg.get("bg_opacity", 94) or 94))) * 2.55))
    bd_col = str(cfg.get("border_color") or "#c2bfba")
    ac_col = str(cfg.get("accent_color") or "#1c1d20")
    ms_col = str(cfg.get("milestone_color") or "#cfa968")
    bw = max(0.0, float(cfg.get("border_width", 1) or 1))
    cr = max(0.0, float(cfg.get("corner_radius", 0) or 0))

    is_dark_card = QColor(bg_hex).lightness() < 128
    base_col, hi_col, spec = resolve_tier_colors(tier, ms_col)
    tier_ink = base_col if is_dark_card else QColor(spec["light_ink"])
    tier_glow = hi_col if is_dark_card else base_col

    draw_jp_card_frame(
        p,
        card_rect,
        frame_style=str(cfg.get("frame_style") or "ed_gallery"),
        bg_color=bg_hex,
        bg_alpha=bg_alpha,
        border_color=tier_glow.name() if tier >= 4 else bd_col,
        border_width=bw,
        corner_radius=cr,
        accent_color=tier_ink.name() if tier >= 2 else ac_col,
        title_tag="CHECK-IN",
        compact=True,
    )

    clip_card = QPainterPath()
    if cr > 0.1:
        clip_card.addRoundedRect(card_rect, cr, cr)
    else:
        clip_card.addRect(card_rect)

    # Tier 2+: 左側階級漸層飾條 ＋ Tier 3+: 柔和進場掃光
    if tier >= 2:
        p.save()
        p.setClipPath(clip_card)
        bar_w = 2.4 + (tier - 2) * 0.55
        bar_g = QLinearGradient(card_rect.topLeft(), card_rect.bottomLeft())
        bar_g.setColorAt(0.0, tier_glow)
        bar_g.setColorAt(1.0, tier_ink)
        p.setPen(Qt.NoPen)
        p.setBrush(bar_g)
        p.drawRect(QRectF(card_rect.x(), card_rect.y(), bar_w, card_rect.height()))

        # Tier 3+: 進場斜向絲光掃過（優雅不刺眼）
        if tier >= 3:
            sheen_cycle = (elapsed % 3.6) / 3.6
            if sheen_cycle < 0.34:
                sp = sheen_cycle / 0.34
                sx = card_rect.x() - 60.0 + (card_rect.width() + 120.0) * sp
                sheen = QLinearGradient(sx - 40, card_rect.top(), sx + 40, card_rect.bottom())
                s_alpha = (18 + (tier - 3) * 9) if is_dark_card else (22 + (tier - 3) * 10)
                sheen.setColorAt(0.0, QColor(tier_glow.red(), tier_glow.green(), tier_glow.blue(), 0))
                sheen.setColorAt(0.5, QColor(tier_glow.red(), tier_glow.green(), tier_glow.blue(), s_alpha))
                sheen.setColorAt(1.0, QColor(tier_glow.red(), tier_glow.green(), tier_glow.blue(), 0))
                p.fillRect(card_rect, sheen)
        p.restore()

    # Tier 4+: 精緻內框細線 ＋ 進場頂部微光軌
    if tier >= 4:
        inner_r = card_rect.adjusted(4.0, 4.0, -4.0, -4.0)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(tier_ink.red(), tier_ink.green(), tier_ink.blue(), 65 if not is_dark_card else 95), 0.75))
        if cr > 2.0:
            p.drawRoundedRect(inner_r, max(1.0, cr - 2.0), max(1.0, cr - 2.0))
        else:
            p.drawRect(inner_r)

        if 0.0 < elapsed < 0.75:
            gt = elapsed / 0.75
            gx = card_rect.x() + card_rect.width() * gt
            gl = QLinearGradient(gx - 65, card_rect.y(), gx + 10, card_rect.y())
            gl.setColorAt(0.0, QColor(tier_glow.red(), tier_glow.green(), tier_glow.blue(), 0))
            gl.setColorAt(0.85, QColor(tier_glow.red(), tier_glow.green(), tier_glow.blue(), int(200 * (1.0 - gt * 0.4))))
            gl.setColorAt(1.0, QColor(tier_glow.red(), tier_glow.green(), tier_glow.blue(), 0))
            p.setPen(QPen(gl, 1.5))
            p.drawLine(
                QPointF(max(card_rect.x(), gx - 65), card_rect.y()),
                QPointF(min(card_rect.right(), gx + 10), card_rect.y()),
            )

    # Tier 5: 四隅典藏細角標
    if tier >= 5:
        tk = 10.0
        p.setPen(QPen(tier_ink if not is_dark_card else tier_glow, 1.3))
        x0, y0, x1, y1 = card_rect.left() + 6.0, card_rect.top() + 6.0, card_rect.right() - 6.0, card_rect.bottom() - 6.0
        for cx_c, cy_c, dx, dy in (
            (x0, y0, tk, tk),
            (x1, y0, -tk, tk),
            (x0, y1, tk, -tk),
            (x1, y1, -tk, -tk),
        ):
            p.drawLine(QPointF(cx_c, cy_c), QPointF(cx_c + dx, cy_c))
            p.drawLine(QPointF(cx_c, cy_c), QPointF(cx_c, cy_c + dy))

    font_fam = str(cfg.get("font_family") or "源樣明體月 SB")
    base_pt = max(11, min(22, int(cfg.get("font_size", 15) or 15)))
    ink = QColor(str(cfg.get("text_color") or "#18181b"))
    muted = QColor(str(cfg.get("muted_color") or "#7a7772"))
    acc = tier_ink if tier >= 2 else QColor(ac_col)

    def _mkf(pt: int, bold: bool = False) -> QFont:
        f = QFont(font_fam, max(8, int(pt)))
        f.setBold(bold)
        return f

    # 左側圓形頭像（Tier 3+ 柔和微光；Tier 5 雙重星環）
    av_size = 50.0
    av_x = card_rect.x() + 19.0
    av_y = card_rect.y() + (card_rect.height() - av_size) * 0.5 + 2.0
    av_rect = QRectF(av_x, av_y, av_size, av_size)
    av_cx, av_cy = av_rect.center().x(), av_rect.center().y()

    if tier >= 3:
        av_glow = QRadialGradient(QPointF(av_cx, av_cy), av_size * 0.72)
        g_alpha = (26 + (tier - 3) * 16) if is_dark_card else (32 + (tier - 3) * 14)
        av_glow.setColorAt(0.0, QColor(tier_glow.red(), tier_glow.green(), tier_glow.blue(), g_alpha))
        av_glow.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(av_glow)
        p.drawEllipse(QPointF(av_cx, av_cy), av_size * 0.72, av_size * 0.72)

    p.save()
    clip_path = QPainterPath()
    clip_path.addEllipse(av_rect)
    p.setClipPath(clip_path)
    if av_pix is not None and not av_pix.isNull():
        p.drawPixmap(av_rect.toRect(), av_pix)
    else:
        p.setBrush(acc)
        p.setPen(Qt.NoPen)
        p.drawEllipse(av_rect)
        initial = (str(ev.get("display_name") or "★").strip()[:1] or "★").upper()
        p.setPen(QColor("#ffffff") if acc.lightness() < 150 else QColor("#18181b"))
        p.setFont(_mkf(max(13, base_pt + 2), bold=True))
        p.drawText(av_rect, Qt.AlignCenter, initial)
    p.restore()

    ring_col = tier_ink if tier >= 2 else QColor(bd_col)
    ring_w = 1.2 if tier <= 2 else (1.5 if tier <= 4 else 1.8)
    p.setPen(QPen(ring_col, ring_w))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(av_rect)

    if tier >= 5:
        p.setPen(QPen(QColor(ring_col.red(), ring_col.green(), ring_col.blue(), 115), 0.8))
        p.drawEllipse(av_rect.adjusted(-3.2, -3.2, 3.2, 3.2))

    # Tier 5 右上角細微 TIER V 典藏小標
    if tier >= 5:
        p.setFont(_mkf(max(7, base_pt - 7), bold=True))
        p.setPen(QColor(tier_ink.red(), tier_ink.green(), tier_ink.blue(), 190))
        p.drawText(QRectF(card_rect.right() - 88.0, card_rect.top() + 8.0, 72.0, 14.0), Qt.AlignRight | Qt.AlignVCenter, "◆ TIER V")

    # 右側主資訊排版
    tx = av_x + av_size + 14.0
    tw = max(120.0, card_rect.right() - tx - 16.0)
    name_txt = str(ev.get("display_name") or "觀眾")
    raw_badge = str(ev.get("title_badge") or "").strip()
    badge_txt = (f"◆ {raw_badge}" if tier >= 3 else (f"· {raw_badge}" if tier == 2 else raw_badge)) if raw_badge else ""

    f_name = _mkf(base_pt, bold=True)
    p.setFont(f_name)
    fm_name = QFontMetrics(f_name)

    badge_w = 0.0
    f_badge = _mkf(max(9, base_pt - 4), bold=True)
    if badge_txt:
        fm_b = QFontMetrics(f_badge)
        badge_w = min(tw * 0.46, fm_b.horizontalAdvance(badge_txt) + 16.0)

    avail_name_w = max(80.0, tw - (badge_w + 8.0 if badge_w > 0 else 0.0))
    elided_name = fm_name.elidedText(name_txt, Qt.ElideRight, int(avail_name_w))
    top_y = card_rect.y() + 24.0
    p.setPen(ink)
    p.drawText(QRectF(tx, top_y, avail_name_w, 26.0), Qt.AlignLeft | Qt.AlignVCenter, elided_name)

    if badge_txt:
        bx = tx + min(avail_name_w, fm_name.horizontalAdvance(elided_name)) + 8.0
        bx = min(bx, card_rect.right() - badge_w - 14.0)
        b_rect = QRectF(bx, top_y + 3.0, badge_w, 20.0)
        b_bg = QColor(tier_ink if tier >= 2 else QColor(ac_col))
        b_bg.setAlpha(26 if tier <= 2 else (34 if tier <= 4 else 44))
        p.setBrush(b_bg)
        b_bd = tier_ink if tier >= 2 else QColor(bd_col)
        p.setPen(QPen(QColor(b_bd.red(), b_bd.green(), b_bd.blue(), 170 if tier >= 2 else 210), 1.0))
        if tier >= 3:
            p.drawRoundedRect(b_rect, 2.5, 2.5)
        else:
            p.drawRect(b_rect)
        p.setFont(f_badge)
        p.setPen(tier_ink if tier >= 2 else ink)
        p.drawText(b_rect, Qt.AlignCenter, QFontMetrics(f_badge).elidedText(badge_txt, Qt.ElideRight, int(badge_w - 8)))

    rank_n = int(ev.get("rank_in_session", 1) or 1)
    tot_n = int(ev.get("total_checkins", 1) or 1)
    st_n = int(ev.get("streak", 1) or 1)
    stats_txt = f"第 {rank_n} 位簽到  ·  累積 {tot_n} 場  ·  連續 {st_n} 場"
    f_sub = _mkf(max(10, base_pt - 3), bold=False)
    p.setFont(f_sub)
    p.setPen(muted)
    p.drawText(QRectF(tx, top_y + 28.0, tw, 20.0), Qt.AlignLeft | Qt.AlignVCenter, stats_txt)

    # 底部下一階里程碑漸進進度條（或滿階榮耀條）
    next_th = int(ev.get("next_threshold", 0) or 0)
    prev_th = int(ev.get("prev_threshold", 0) or 0)
    next_tl = str(ev.get("next_title") or "").strip()
    bar_y = card_rect.bottom() - 16.0
    f_tiny = _mkf(max(8, base_pt - 6), bold=(tier >= 5))
    p.setFont(f_tiny)
    if next_th > 0 and next_tl:
        span = max(1, next_th - prev_th)
        ratio = max(0.06, min(1.0, (tot_n - prev_th) / float(span)))
        p.setPen(muted)
        prog_lbl = f"下一稱號 {next_tl} ({tot_n}/{next_th})"
    else:
        ratio = 1.0
        p.setPen(tier_ink)
        prog_lbl = "◆ 已達最高榮耀殿堂"
    lbl_w = min(tw * 0.58, QFontMetrics(f_tiny).horizontalAdvance(prog_lbl) + 6.0)
    p.drawText(QRectF(tx, bar_y - 6.0, lbl_w, 14.0), Qt.AlignLeft | Qt.AlignVCenter, prog_lbl)
    tr_x = tx + lbl_w + 6.0
    tr_w = max(40.0, card_rect.right() - 16.0 - tr_x)
    p.setPen(Qt.NoPen)
    tr_bg = QColor(bd_col)
    tr_bg.setAlpha(72)
    p.setBrush(tr_bg)
    p.drawRoundedRect(QRectF(tr_x, bar_y, tr_w, 3.0), 1.5, 1.5)
    p.setBrush(acc)
    p.drawRoundedRect(QRectF(tr_x, bar_y, tr_w * ratio, 3.0), 1.5, 1.5)


def _draw_progressive_milestone_card(
    p: QPainter,
    card_rect: QRectF,
    cfg: dict,
    ev: dict,
    elapsed: float = 0.6,
    av_pix: Optional[QPixmap] = None,
) -> None:
    """
    共用 5 階漸進式里程碑紀念卡繪製器（OBS 浮窗與設定頁預覽 100% 一致）：
    Tier 1 素雅霧銀 → Tier 2 青瓷翠綠 → Tier 3 暮藍雙線 → Tier 4 香檳流金角飾 → Tier 5 曜石玫瑰金典藏。
    """
    tier = max(1, min(5, int(ev.get("milestone_tier", 2) or 2)))
    base_col, hi_col, spec = resolve_tier_colors(tier, str(cfg.get("milestone_color") or ""))

    cr = max(0.0, min(14.0, float(cfg.get("corner_radius", 4) or 4)))
    card_path = QPainterPath()
    if cr > 0.1:
        card_path.addRoundedRect(card_rect, cr, cr)
    else:
        card_path.addRect(card_rect)

    # 1. 柔和投影
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(0, 0, 0, 92 + tier * 6))
    if cr > 0.1:
        p.drawRoundedRect(card_rect.translated(0, 4), cr, cr)
    else:
        p.drawRect(card_rect.translated(0, 4))

    # 2. 階級緞面底色
    bg_g = QLinearGradient(card_rect.topLeft(), card_rect.bottomRight())
    bg_g.setColorAt(0.0, QColor(*spec["bg_a"]))
    bg_g.setColorAt(1.0, QColor(*spec["bg_b"]))
    p.fillPath(card_path, bg_g)

    # 3. 卡內掃光＋左側階級漸層飾條（隨階級增寬與亮度微幅遞升）
    p.save()
    p.setClipPath(card_path)
    sheen_cycle = (elapsed % 3.2) / 3.2
    if sheen_cycle < 0.36:
        sp = sheen_cycle / 0.36
        sx = card_rect.x() - 70.0 + (card_rect.width() + 140.0) * sp
        sheen = QLinearGradient(sx - 45, card_rect.top(), sx + 45, card_rect.bottom())
        sheen.setColorAt(0.0, QColor(255, 255, 255, 0))
        sheen.setColorAt(0.5, QColor(hi_col.red(), hi_col.green(), hi_col.blue(), int(spec["sheen_alpha"])))
        sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillRect(card_rect, sheen)

    accent_bar = QLinearGradient(card_rect.topLeft(), card_rect.bottomLeft())
    accent_bar.setColorAt(0.0, hi_col)
    accent_bar.setColorAt(1.0, base_col)
    p.setPen(Qt.NoPen)
    p.setBrush(accent_bar)
    p.drawRect(QRectF(card_rect.x(), card_rect.y(), float(spec["bar_w"]), card_rect.height()))
    p.restore()

    # 4. 漸進邊框（Tier 1-2 單層極細框；Tier 3-5 加上內層極細裝飾框；Tier 4-5 加上四隅典藏角標）
    p.setPen(QPen(QColor(hi_col.red(), hi_col.green(), hi_col.blue(), 135 + tier * 14), 1.0))
    p.setBrush(Qt.NoBrush)
    p.drawPath(card_path)

    if spec["double_border"]:
        inner_r = card_rect.adjusted(4.0, 4.0, -4.0, -4.0)
        p.setPen(QPen(QColor(hi_col.red(), hi_col.green(), hi_col.blue(), 55 + tier * 8), 0.75))
        if cr > 2.0:
            p.drawRoundedRect(inner_r, max(1.0, cr - 2.0), max(1.0, cr - 2.0))
        else:
            p.drawRect(inner_r)

    if spec["corner_ticks"]:
        tk = 10.0 if tier == 4 else 13.0
        p.setPen(QPen(hi_col, 1.35))
        x0, y0, x1, y1 = card_rect.left() + 6.0, card_rect.top() + 6.0, card_rect.right() - 6.0, card_rect.bottom() - 6.0
        for cx_c, cy_c, dx, dy in (
            (x0, y0, tk, tk),
            (x1, y0, -tk, tk),
            (x0, y1, tk, -tk),
            (x1, y1, -tk, -tk),
        ):
            p.drawLine(QPointF(cx_c, cy_c), QPointF(cx_c + dx, cy_c))
            p.drawLine(QPointF(cx_c, cy_c), QPointF(cx_c, cy_c + dy))

    # 進場時頂部微光軌（Tier 2 以上出現，越高級越明亮）
    if tier >= 2 and 0.0 < elapsed < 0.75:
        gt = elapsed / 0.75
        gx = card_rect.x() + card_rect.width() * gt
        gl = QLinearGradient(gx - 70, card_rect.y(), gx + 10, card_rect.y())
        gl.setColorAt(0.0, QColor(hi_col.red(), hi_col.green(), hi_col.blue(), 0))
        gl.setColorAt(0.85, QColor(255, 250, 234, int((130 + tier * 20) * (1.0 - gt * 0.4))))
        gl.setColorAt(1.0, QColor(hi_col.red(), hi_col.green(), hi_col.blue(), 0))
        p.setPen(QPen(gl, 1.4 + (tier - 2) * 0.25))
        p.drawLine(
            QPointF(max(card_rect.x(), gx - 70), card_rect.y()),
            QPointF(min(card_rect.right(), gx + 10), card_rect.y()),
        )

    font_fam = str(cfg.get("font_family") or "源樣明體月 SB")
    base_pt = max(12, min(20, int(cfg.get("font_size", 15) or 15)))
    tot_n = int(ev.get("milestone_threshold") or ev.get("total_checkins", 1) or 1)
    rank_n = int(ev.get("rank_in_session", 1) or 1)
    st_n = int(ev.get("streak", 1) or 1)
    name_txt = str(ev.get("display_name") or "觀眾")
    badge_txt = str(ev.get("title_badge") or "榮耀稱號").strip()
    lv_idx = int(ev.get("milestone_level", tier) or tier)
    lv_tot = max(lv_idx, int(ev.get("milestone_total", 5) or 5))
    next_th = int(ev.get("next_threshold", 0) or 0)
    next_tl = str(ev.get("next_title") or "").strip()

    def _mkf(pt: int, bold: bool = False) -> QFont:
        f = QFont(font_fam, max(8, int(pt)))
        f.setBold(bold)
        return f

    # 5. 左側圓形頭像（光暈強度隨階級漸進）
    av_size = 54.0
    av_cx = card_rect.x() + 48.0
    av_cy = card_rect.center().y() - 2.0
    av_rect = QRectF(av_cx - av_size * 0.5, av_cy - av_size * 0.5, av_size, av_size)

    av_glow = QRadialGradient(QPointF(av_cx, av_cy), av_size * (0.68 + tier * 0.04))
    av_glow.setColorAt(0.0, QColor(hi_col.red(), hi_col.green(), hi_col.blue(), int(spec["halo_alpha"])))
    av_glow.setColorAt(1.0, QColor(0, 0, 0, 0))
    p.setPen(Qt.NoPen)
    p.setBrush(av_glow)
    p.drawEllipse(QPointF(av_cx, av_cy), av_size * 0.78, av_size * 0.78)

    p.save()
    clip_av = QPainterPath()
    clip_av.addEllipse(av_rect)
    p.setClipPath(clip_av)
    if av_pix is not None and not av_pix.isNull():
        p.drawPixmap(av_rect.toRect(), av_pix)
    else:
        av_bg = QLinearGradient(av_rect.topLeft(), av_rect.bottomRight())
        av_bg.setColorAt(0.0, QColor(42, 39, 36))
        av_bg.setColorAt(1.0, QColor(22, 21, 22))
        p.setBrush(av_bg)
        p.setPen(Qt.NoPen)
        p.drawEllipse(av_rect)
        initial = (name_txt.strip()[:1] or "★").upper()
        p.setPen(hi_col)
        p.setFont(_mkf(max(15, base_pt + 3), bold=True))
        p.drawText(av_rect, Qt.AlignCenter, initial)
    p.restore()
    p.setPen(QPen(hi_col, 1.15 + (tier - 1) * 0.15))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(av_rect)

    # Tier 5 額外外圈極細星環
    if tier >= 5:
        p.setPen(QPen(QColor(hi_col.red(), hi_col.green(), hi_col.blue(), 95), 0.75))
        p.drawEllipse(av_rect.adjusted(-3.5, -3.5, 3.5, 3.5))

    # 6. 右側編輯室排版
    tx = av_cx + av_size * 0.5 + 16.0
    tw = max(160.0, card_rect.right() - tx - 18.0)

    # 第一列：階級羅馬編號 ＋ 達成場次
    top_y = card_rect.y() + 14.0
    p.setFont(_mkf(max(8, base_pt - 5), bold=True))
    p.setPen(hi_col)
    tier_hdr = f"{spec['roman']} · {spec['name']}  ·  達成 {tot_n} 場里程碑"
    p.drawText(QRectF(tx, top_y, tw, 17.0), Qt.AlignLeft | Qt.AlignVCenter, tier_hdr)

    # 右上角 LV 階級點點（直觀顯示漸進等級進度）
    dot_r = 2.6
    dot_gap = 8.0
    dots_n = min(7, max(1, lv_tot))
    dots_w = (dots_n - 1) * dot_gap
    dot_x0 = card_rect.right() - 18.0 - dots_w
    dot_y = top_y + 8.5
    p.setPen(Qt.NoPen)
    for di in range(dots_n):
        filled = di < lv_idx
        p.setBrush(hi_col if filled else QColor(hi_col.red(), hi_col.green(), hi_col.blue(), 48))
        p.drawEllipse(QPointF(dot_x0 + di * dot_gap, dot_y), dot_r if filled else 2.0, dot_r if filled else 2.0)

    # 第二列：觀眾名稱 ＋ 階級稱號膠囊
    name_y = top_y + 21.0
    f_name = _mkf(max(15, base_pt + 1), bold=True)
    fm_name = QFontMetrics(f_name)
    f_badge = _mkf(max(9, base_pt - 4), bold=True)
    fm_badge = QFontMetrics(f_badge)

    star_mark = "◆" if tier >= 3 else "·"
    badge_lbl = f"{star_mark} {badge_txt}"
    badge_w = min(tw * 0.48, fm_badge.horizontalAdvance(badge_lbl) + 18.0)
    avail_name_w = max(80.0, tw - badge_w - 10.0)
    elided_name = fm_name.elidedText(name_txt, Qt.ElideRight, int(avail_name_w))

    p.setFont(f_name)
    p.setPen(QColor("#f5f3ee"))
    p.drawText(QRectF(tx, name_y, avail_name_w, 28.0), Qt.AlignLeft | Qt.AlignVCenter, elided_name)

    bx = min(tx + min(avail_name_w, fm_name.horizontalAdvance(elided_name)) + 10.0, card_rect.right() - badge_w - 18.0)
    b_rect = QRectF(bx, name_y + 3.0, badge_w, 22.0)
    p.setBrush(QColor(hi_col.red(), hi_col.green(), hi_col.blue(), 26 + tier * 5))
    p.setPen(QPen(QColor(hi_col.red(), hi_col.green(), hi_col.blue(), 155 + tier * 15), 1.0))
    p.drawRoundedRect(b_rect, 3.0, 3.0)
    p.setFont(f_badge)
    p.setPen(hi_col)
    p.drawText(b_rect, Qt.AlignCenter, fm_badge.elidedText(badge_lbl, Qt.ElideRight, int(badge_w - 8)))

    # 第三列：極細水平分隔線
    div_y = name_y + 34.0
    p.setPen(QPen(QColor(hi_col.red(), hi_col.green(), hi_col.blue(), 46), 0.8))
    p.drawLine(QPointF(tx, div_y), QPointF(card_rect.right() - 18.0, div_y))

    # 第四列：數據與下一目標提示
    stats_txt = f"本場第 {rank_n} 位  ·  累積 {tot_n} 場  ·  連簽 {st_n} 場"
    p.setFont(_mkf(max(9, base_pt - 5), bold=False))
    p.setPen(QColor("#a8a39a"))
    p.drawText(QRectF(tx, div_y + 5.0, tw, 18.0), Qt.AlignLeft | Qt.AlignVCenter, stats_txt)

    # 第五列：底部漸進階級條（LV.X / Y → 下一目標）
    prog_y = card_rect.bottom() - 16.0
    ratio = max(0.12, min(1.0, lv_idx / float(max(1, lv_tot))))
    if next_th > 0 and next_tl:
        nxt_txt = f"LV.{lv_idx}/{lv_tot}  ·  下一目標：{next_tl} ({next_th} 場)"
    else:
        nxt_txt = f"LV.{lv_idx}/{lv_tot}  ·  ◆ 已達最高榮耀殿堂"
    f_prog = _mkf(max(8, base_pt - 6), bold=False)
    p.setFont(f_prog)
    p.setPen(QColor(hi_col.red(), hi_col.green(), hi_col.blue(), 210))
    p_lbl_w = min(tw * 0.62, QFontMetrics(f_prog).horizontalAdvance(nxt_txt) + 6.0)
    p.drawText(QRectF(tx, prog_y - 6.0, p_lbl_w, 14.0), Qt.AlignLeft | Qt.AlignVCenter, nxt_txt)

    tr_x = tx + p_lbl_w + 8.0
    tr_w = max(36.0, card_rect.right() - 18.0 - tr_x)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(hi_col.red(), hi_col.green(), hi_col.blue(), 42))
    p.drawRoundedRect(QRectF(tr_x, prog_y, tr_w, 3.2), 1.6, 1.6)
    p.setBrush(hi_col)
    p.drawRoundedRect(QRectF(tr_x, prog_y, tr_w * ratio, 3.2), 1.6, 1.6)


class CheckinStylePreviewWidget(QWidget):
    """簽到設定頁即時預覽畫布：免開 OBS 浮窗即可切換預覽一般簽到卡、5 階漸進里程碑卡與常駐簽到板。"""

    def __init__(self, get_cfg_fn, parent=None):
        super().__init__(parent)
        self._get_cfg = get_cfg_fn
        self._preview_kind = "toast"  # "toast" | "milestone" | "board"
        self._preview_tier = 4        # 1..5 漸進階級預覽
        self.setProperty("_ytsc_skip_theme", True)
        self.setMinimumHeight(180)
        self.setFixedHeight(190)

    def set_preview_kind(self, kind: str) -> None:
        if kind in ("toast", "milestone", "board") and kind != self._preview_kind:
            self._preview_kind = kind
            self.update()

    def set_preview_tier(self, tier: int) -> None:
        t = max(1, min(5, int(tier or 1)))
        if t != self._preview_tier:
            self._preview_tier = t
            self.update()

    @staticmethod
    def _mk_font(family: str, pt: int, bold: bool = False) -> QFont:
        f = QFont(family or "源樣明體月 SB", max(9, int(pt)))
        f.setBold(bold)
        return f

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)

        w, h = float(self.width()), float(self.height())
        p.fillRect(self.rect(), QColor("#181b24"))
        tile = 14
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 11))
        for ry in range(0, self.height(), tile):
            for rx in range(0, self.width(), tile):
                if ((rx // tile) + (ry // tile)) % 2 == 0:
                    p.drawRect(rx, ry, tile, tile)
        p.setPen(QPen(QColor(255, 255, 255, 28), 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0))

        cfg = self._get_cfg() or {}
        font_fam = str(cfg.get("font_family") or "源樣明體月 SB")
        base_pt = max(11, min(20, int(cfg.get("font_size", 15) or 15)))
        bg_alpha = int(round(max(10, min(100, int(cfg.get("bg_opacity", 94) or 94))) * 2.55))
        bd_col = str(cfg.get("border_color") or "#c2bfba")
        ac_col = str(cfg.get("accent_color") or "#1c1d20")
        ms_col = str(cfg.get("milestone_color") or "#cfa968")
        bw = max(0.0, float(cfg.get("border_width", 1) or 1))
        cr = max(0.0, float(cfg.get("corner_radius", 0) or 0))
        ink = QColor(str(cfg.get("text_color") or "#18181b"))
        muted = QColor(str(cfg.get("muted_color") or "#7a7772"))
        acc = QColor(ac_col)

        if self._preview_kind == "milestone":
            ms_list = sorted(
                [m for m in (cfg.get("milestones") or DEFAULT_CHECKIN_MILESTONES) if isinstance(m, dict)],
                key=lambda x: int(x.get("count", 0) or 0),
            ) or list(DEFAULT_CHECKIN_MILESTONES)
            t_idx = min(len(ms_list) - 1, max(0, int(round((self._preview_tier - 1) * (len(ms_list) - 1) / 4.0))))
            pick = ms_list[t_idx]
            nxt = ms_list[t_idx + 1] if t_idx + 1 < len(ms_list) else None
            ev = {
                "display_name": "測試觀眾 A",
                "title_badge": str(pick.get("title") or "忠實聽眾"),
                "milestone_threshold": int(pick.get("count", 10) or 10),
                "total_checkins": int(pick.get("count", 10) or 10),
                "rank_in_session": 1,
                "streak": min(int(pick.get("count", 10) or 10), 8),
                "milestone_tier": self._preview_tier,
                "milestone_level": t_idx + 1,
                "milestone_total": len(ms_list),
                "next_threshold": int(nxt.get("count", 0)) if nxt else 0,
                "next_title": str(nxt.get("title") or "") if nxt else "",
            }
            cw = min(w - 32.0, max(380.0, float(cfg.get("width", 440) or 440)))
            ch = 142.0
            card_rect = QRectF((w - cw) * 0.5, (h - ch) * 0.5, cw, ch)
            _draw_progressive_milestone_card(p, card_rect, cfg, ev, elapsed=0.45, av_pix=None)
            p.end()
            return

        if self._preview_kind == "board":
            cw = min(w - 36.0, max(320.0, float(cfg.get("width", 440) or 440)))
            ch = h - 22.0
            card_rect = QRectF((w - cw) * 0.5, (h - ch) * 0.5, cw, ch)
            draw_jp_card_frame(
                p,
                card_rect,
                frame_style=str(cfg.get("frame_style") or "ed_gallery"),
                bg_color=str(cfg.get("bg_color") or "#f2f1ef"),
                bg_alpha=bg_alpha,
                border_color=bd_col,
                border_width=bw,
                corner_radius=cr,
                accent_color=ac_col,
                title_tag="CHECK-IN BOARD",
                compact=False,
            )
            p.setFont(self._mk_font(font_fam, max(10, base_pt - 2), bold=True))
            p.setPen(ink)
            p.drawText(QRectF(card_rect.x() + 16, card_rect.y() + 26, card_rect.width() - 32, 22), Qt.AlignLeft | Qt.AlignVCenter, "本場已簽到 3 位")
            samples = [("#1", "測試觀眾 A", "常駐夥伴", "累積 20 場"), ("#2", "測試觀眾 B", "熟面孔", "累積 5 場"), ("#3", "測試觀眾 C", "初訪旅人", "累積 1 場")]
            ry = card_rect.y() + 56.0
            for rk, nm, tg, st in samples:
                p.setFont(self._mk_font(font_fam, max(10, base_pt - 3), bold=True))
                p.setPen(QColor(ms_col) if rk == "#1" else acc)
                p.drawText(QRectF(card_rect.x() + 16, ry, 28, 26), Qt.AlignLeft | Qt.AlignVCenter, rk)
                p.setPen(ink)
                p.drawText(QRectF(card_rect.x() + 46, ry, 130, 26), Qt.AlignLeft | Qt.AlignVCenter, nm)
                p.setFont(self._mk_font(font_fam, max(9, base_pt - 4), bold=False))
                p.setPen(muted)
                p.drawText(QRectF(card_rect.x() + 46, ry, card_rect.width() - 64, 26), Qt.AlignRight | Qt.AlignVCenter, f"{tg} · {st}")
                ry += 30.0
            p.end()
            return

        ms_list = sorted(
            [m for m in (cfg.get("milestones") or DEFAULT_CHECKIN_MILESTONES) if isinstance(m, dict)],
            key=lambda x: int(x.get("count", 0) or 0),
        ) or list(DEFAULT_CHECKIN_MILESTONES)
        t_idx = min(len(ms_list) - 1, max(0, int(round((self._preview_tier - 1) * (len(ms_list) - 1) / 4.0))))
        pick = ms_list[t_idx]
        nxt = ms_list[t_idx + 1] if t_idx + 1 < len(ms_list) else None
        base_cnt = int(pick.get("count", 1) or 1)
        nxt_cnt = int(nxt.get("count", 0)) if nxt else 0
        mid_cnt = base_cnt + max(1, (nxt_cnt - base_cnt) // 2) if nxt_cnt > base_cnt else base_cnt + 12
        ev = {
            "display_name": "測試觀眾 A",
            "title_badge": str(pick.get("title") or "忠實聽眾"),
            "total_checkins": mid_cnt,
            "rank_in_session": 1,
            "streak": min(mid_cnt, 6),
            "milestone_tier": self._preview_tier,
            "milestone_level": t_idx + 1,
            "milestone_total": len(ms_list),
            "prev_threshold": base_cnt,
            "next_threshold": nxt_cnt,
            "next_title": str(nxt.get("title") or "") if nxt else "",
        }
        cw = min(w - 36.0, max(320.0, float(cfg.get("width", 440) or 440)))
        ch = 118.0
        card_rect = QRectF((w - cw) * 0.5, (h - ch) * 0.5, cw, ch)
        _draw_tiered_regular_checkin_card(p, card_rect, cfg, ev, elapsed=0.45, av_pix=None)
        p.end()


class CheckinManagerDialog(QDialog):
    """直播簽到管理、排行榜、里程碑稱號設定與 OBS 外觀調整視窗（非模態）。"""

    def __init__(self, main_app, engine: CheckinEngine, parent=None):
        super().__init__(parent)
        self.main_app = main_app
        self.engine = engine

        self.setWindowTitle("[設定] 直播自動簽到系統與排行榜")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.resize(800, 620)
        self.setMinimumSize(700, 540)
        self.setStyleSheet(MAIN_STYLESHEET)

        self._build_ui()
        self.load_cfg_to_ui()
        self.refresh_board_table()

        self.engine.checked_in.connect(lambda _ev: self.refresh_board_table())
        self.engine.session_changed.connect(lambda _s, _t: self.refresh_board_table())
        self.engine.config_changed.connect(self.load_cfg_to_ui)

    def _cfg(self) -> dict:
        return get_checkin_cfg(self.main_app)

    def _save_and_emit(self) -> None:
        if self.main_app and hasattr(self.main_app, "save_config"):
            self.main_app.save_config()
        self.engine.config_changed.emit()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        # 頂部總覽與動作列
        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        ico = QLabel()
        ico.setFixedSize(36, 36)
        ico.setAlignment(Qt.AlignCenter)
        ico.setPixmap(get_duotone_pixmap("check", 20, "green"))
        ico.setStyleSheet(
            f"background-color: {BG_ELEVATED}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px;"
        )
        t_col = QVBoxLayout()
        t_col.setSpacing(2)
        lbl_t = QLabel("直播自動簽到系統（場次制）")
        lbl_t.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {TEXT_PRIMARY};")
        self.lbl_session_info = QLabel("目前場次：-")
        self.lbl_session_info.setStyleSheet(f"font-size: 12px; color: {TEXT_MUTED};")
        t_col.addWidget(lbl_t)
        t_col.addWidget(self.lbl_session_info)

        self.btn_test_std = QPushButton(" 測試簽到")
        self.btn_test_std.setIcon(get_duotone_icon("sparkle", 13, "cyan"))
        self.btn_test_std.setFixedHeight(32)
        self.btn_test_std.setCursor(Qt.PointingHandCursor)
        self.btn_test_std.clicked.connect(lambda: self.engine.trigger_test_checkin(milestone=False))

        self.btn_test_ms = QPushButton(" 測試里程碑")
        self.btn_test_ms.setIcon(get_duotone_icon("crown", 13, "amber"))
        self.btn_test_ms.setFixedHeight(32)
        self.btn_test_ms.setCursor(Qt.PointingHandCursor)
        self.btn_test_ms.setStyleSheet(AMBER_BTN_STYLE)
        self.btn_test_ms.clicked.connect(lambda: self.engine.trigger_test_checkin(milestone=True))

        self.btn_obs_toggle = QPushButton(" 開啟 OBS 簽到窗")
        self.btn_obs_toggle.setIcon(get_duotone_icon("play", 14, "green"))
        self.btn_obs_toggle.setFixedHeight(32)
        self.btn_obs_toggle.setCursor(Qt.PointingHandCursor)
        self.btn_obs_toggle.setStyleSheet(SUCCESS_BTN_STYLE)
        self.btn_obs_toggle.clicked.connect(self._toggle_obs_window)

        hdr.addWidget(ico)
        hdr.addLayout(t_col, 1)
        hdr.addWidget(self.btn_test_std)
        hdr.addWidget(self.btn_test_ms)
        hdr.addWidget(self.btn_obs_toggle)
        root.addLayout(hdr)

        # 三分頁主體
        tabs = QTabWidget()
        tabs.setStyleSheet(SUB_TAB_STYLE)

        # === Tab 1: 本場簽到與排行榜 ===
        tab_board = QWidget()
        bv = QVBoxLayout(tab_board)
        bv.setContentsMargins(10, 10, 10, 10)
        bv.setSpacing(10)

        top_bar = QHBoxLayout()
        top_bar.setSpacing(8)
        self.cmb_board_view = QComboBox()
        self.cmb_board_view.setFixedHeight(30)
        self.cmb_board_view.addItem("本場簽到順序（第 1 位 → 最新）", "session")
        self.cmb_board_view.addItem("總累積簽到排行榜（全勤王）", "total")
        self.cmb_board_view.addItem("目前連續簽到榜 (Active Streak)", "streak")
        self.cmb_board_view.addItem("歷史最高連簽紀錄榜", "max_streak")
        self.cmb_board_view.currentIndexChanged.connect(self.refresh_board_table)

        self.lbl_session_cnt = QLabel("本場已簽到 0 位")
        self.lbl_session_cnt.setStyleSheet(
            f"font-size: 12px; font-weight: bold; color: {ACCENT_GREEN}; background-color: {BG_CRUST}; "
            f"border: 1px solid {BORDER_SUBTLE}; padding: 4px 10px;"
        )

        self.btn_sync_history = QPushButton(" 同步觀眾管理紀錄")
        self.btn_sync_history.setIcon(get_duotone_icon("audience", 13, "cyan"))
        self.btn_sync_history.setFixedHeight(30)
        self.btn_sync_history.setCursor(Qt.PointingHandCursor)
        self.btn_sync_history.setToolTip("讀取「觀眾管理」所有歷史場次發言紀錄，自動回補累積簽到、連簽與里程碑稱號（不重複計數）")
        self.btn_sync_history.clicked.connect(self._on_sync_audience_history)

        self.btn_new_session = QPushButton(" 開啟新場次簽到")
        self.btn_new_session.setIcon(get_duotone_icon("refresh", 13, "blue"))
        self.btn_new_session.setFixedHeight(30)
        self.btn_new_session.setCursor(Qt.PointingHandCursor)
        self.btn_new_session.setToolTip("手動切換為全新簽到場次（連簽紀錄會自動延續計算）")
        self.btn_new_session.clicked.connect(self._on_start_new_session)

        top_bar.addWidget(self.cmb_board_view, 1)
        top_bar.addWidget(self.lbl_session_cnt)
        top_bar.addWidget(self.btn_sync_history)
        top_bar.addWidget(self.btn_new_session)
        bv.addLayout(top_bar)

        self.board_table = QTableWidget(0, 6)
        self.board_table.setHorizontalHeaderLabels(["名次", "觀眾名稱", "平台", "累積場次", "連續簽到", "稱號與進度"])
        self.board_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.board_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.board_table.verticalHeader().setVisible(False)
        self.board_table.setShowGrid(False)
        self.board_table.setColumnWidth(0, 56)
        self.board_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.board_table.setColumnWidth(2, 88)
        self.board_table.setColumnWidth(3, 76)
        self.board_table.setColumnWidth(4, 98)
        self.board_table.setColumnWidth(5, 178)
        self.board_table.setStyleSheet(
            f"QTableWidget {{ background-color: {BG_MANTLE}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; }}"
            "QTableWidget::item { border-bottom: 1px solid #1d2130; padding: 4px 6px; }"
        )
        bv.addWidget(self.board_table, 1)

        # === Tab 2: 里程碑稱號設定 ===
        tab_ms = QWidget()
        mv = QVBoxLayout(tab_ms)
        mv.setContentsMargins(10, 10, 10, 10)
        mv.setSpacing(10)

        self.chk_enabled = QCheckBox("啟用自動簽到（觀眾本場首次在聊天室發言即自動簽到，並寫入觀眾管理個人檔案）")
        self.chk_enabled.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {ACCENT_GREEN};")
        self.chk_enabled.stateChanged.connect(self._on_enabled_changed)
        mv.addWidget(self.chk_enabled)

        self.chk_ms_sound = QCheckBox("達成里程碑時播放柔和三音和弦提示音")
        self.chk_ms_sound.setStyleSheet(f"font-size: 12px; color: {TEXT_SUB};")
        self.chk_ms_sound.stateChanged.connect(self._on_ms_sound_changed)
        mv.addWidget(self.chk_ms_sound)

        lbl_ms_hint = QLabel("里程碑會依門檻由低至高自動分成 5 階漸進視覺與音效（Tier I 啟程 → Tier V 典藏），卡片底部也會顯示下一階進度條：")
        lbl_ms_hint.setWordWrap(True)
        lbl_ms_hint.setStyleSheet(f"font-size: 12px; color: {TEXT_MUTED};")
        mv.addWidget(lbl_ms_hint)

        self.ms_table = QTableWidget(0, 3)
        self.ms_table.setHorizontalHeaderLabels(["漸進階級", "達成累積場次", "頒發稱號名稱"])
        self.ms_table.verticalHeader().setVisible(False)
        self.ms_table.setColumnWidth(0, 140)
        self.ms_table.setColumnWidth(1, 130)
        self.ms_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.ms_table.setStyleSheet(
            f"QTableWidget {{ background-color: {BG_MANTLE}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; }}"
            "QTableWidget::item { padding: 4px 8px; }"
        )
        mv.addWidget(self.ms_table, 1)

        ms_btns = QHBoxLayout()
        ms_btns.setSpacing(8)
        btn_ms_add = QPushButton(" 新增里程碑")
        btn_ms_add.setIcon(get_duotone_icon("plus", 13, "blue"))
        btn_ms_add.setFixedHeight(32)
        btn_ms_add.setCursor(Qt.PointingHandCursor)
        btn_ms_add.clicked.connect(self._add_milestone_row)

        btn_ms_del = QPushButton(" 刪除選取")
        btn_ms_del.setIcon(get_duotone_icon("trash", 13, "rose"))
        btn_ms_del.setFixedHeight(32)
        btn_ms_del.setCursor(Qt.PointingHandCursor)
        btn_ms_del.setStyleSheet(DANGER_BTN_STYLE)
        btn_ms_del.clicked.connect(self._del_milestone_row)

        btn_ms_reset = QPushButton("還原預設稱號")
        btn_ms_reset.setFixedHeight(32)
        btn_ms_reset.setCursor(Qt.PointingHandCursor)
        btn_ms_reset.clicked.connect(self._reset_milestones)

        btn_ms_save = QPushButton(" 儲存稱號設定")
        btn_ms_save.setIcon(get_duotone_icon("check", 14, "green"))
        btn_ms_save.setFixedHeight(32)
        btn_ms_save.setCursor(Qt.PointingHandCursor)
        btn_ms_save.setStyleSheet(PRIMARY_BTN_STYLE)
        btn_ms_save.clicked.connect(self._save_milestones)

        ms_btns.addWidget(btn_ms_add)
        ms_btns.addWidget(btn_ms_del)
        ms_btns.addWidget(btn_ms_reset)
        ms_btns.addStretch()
        ms_btns.addWidget(btn_ms_save)
        mv.addLayout(ms_btns)

        # === Tab 3: OBS 外觀與顯示模式 ===
        tab_style_scroll = QScrollArea()
        tab_style_scroll.setWidgetResizable(True)
        tab_style_scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        tab_style = QWidget()
        sv = QVBoxLayout(tab_style)
        sv.setContentsMargins(10, 10, 10, 10)
        sv.setSpacing(10)

        # 即時外觀預覽卡（可直接切換檢視一般簽到／里程碑解鎖／常駐板）
        prev_card = make_card_frame()
        pv = QVBoxLayout(prev_card)
        pv.setContentsMargins(12, 10, 12, 12)
        pv.setSpacing(8)
        p_hdr = QHBoxLayout()
        p_hdr.setSpacing(6)
        p_ico = QLabel()
        p_ico.setPixmap(get_duotone_pixmap("layers", 15, "cyan"))
        p_lbl = QLabel("即時外觀預覽")
        p_lbl.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {TEXT_PRIMARY};")
        p_hdr.addWidget(p_ico)
        p_hdr.addWidget(p_lbl)
        p_hdr.addStretch()

        self._prev_mode_btns: Dict[str, QPushButton] = {}
        for p_key, p_txt in (("toast", "一般簽到"), ("milestone", "里程碑解鎖"), ("board", "常駐簽到板")):
            pb = QPushButton(p_txt)
            pb.setFixedHeight(24)
            pb.setCursor(Qt.PointingHandCursor)
            pb.clicked.connect(lambda _c=False, pk=p_key: self._set_preview_kind(pk))
            self._prev_mode_btns[p_key] = pb
            p_hdr.addWidget(pb)
        pv.addLayout(p_hdr)

        self.style_preview = CheckinStylePreviewWidget(self._cfg, prev_card)
        pv.addWidget(self.style_preview)

        # 漸進里程碑 5 階快速預覽列（僅於預覽「里程碑解鎖」時顯示）
        self._tier_bar_widget = QWidget()
        t_row = QHBoxLayout(self._tier_bar_widget)
        t_row.setContentsMargins(0, 0, 0, 0)
        t_row.setSpacing(6)
        lbl_tr = QLabel("漸進階級預覽：")
        lbl_tr.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
        t_row.addWidget(lbl_tr)
        self._prev_tier_btns: Dict[int, QPushButton] = {}
        for t_num in range(1, 6):
            sp = MILESTONE_TIER_SPECS[t_num]
            tb = QPushButton(f"{sp['roman']} {sp['name']}")
            tb.setFixedHeight(22)
            tb.setCursor(Qt.PointingHandCursor)
            tb.clicked.connect(lambda _c=False, tn=t_num: self._set_preview_tier(tn))
            self._prev_tier_btns[t_num] = tb
            t_row.addWidget(tb)
        t_row.addStretch()
        self._tier_bar_widget.setVisible(False)
        pv.addWidget(self._tier_bar_widget)
        sv.addWidget(prev_card)

        self.preset_bar = StylePresetBar(
            self.main_app,
            "checkin_overlay",
            capture_fn=self._capture_style_dict,
            apply_fn=self._apply_preset_dict,
        )
        sv.addWidget(self.preset_bar)

        card_s = make_card_frame()
        cv = QVBoxLayout(card_s)
        cv.setContentsMargins(14, 12, 14, 12)
        cv.setSpacing(9)

        # 顯示模式與外框風格
        r_mode = QHBoxLayout()
        r_mode.setSpacing(8)
        self.cmb_disp_mode = QComboBox()
        self.cmb_disp_mode.setFixedHeight(30)
        self.cmb_disp_mode.addItem("浮動通知卡（有人簽到時自動彈出）", "toast")
        self.cmb_disp_mode.addItem("常駐簽到板（持續顯示本場最新簽到名單）", "board")
        self.cmb_disp_mode.currentIndexChanged.connect(self._on_style_ui_changed)

        self.cmb_frame_style = QComboBox()
        self.cmb_frame_style.setFixedHeight(30)
        for code, lbl in FRAME_STYLE_OPTIONS:
            self.cmb_frame_style.addItem(lbl, code)
        self.cmb_frame_style.currentIndexChanged.connect(self._on_style_ui_changed)
        attach_frame_style_hover_preview(self.cmb_frame_style, get_colors_fn=self._cfg)
        r_mode.addWidget(QLabel("顯示模式："))
        r_mode.addWidget(self.cmb_disp_mode, 1)
        r_mode.addWidget(QLabel("版型："))
        r_mode.addWidget(self.cmb_frame_style, 1)
        cv.addLayout(r_mode)

        # 字體與停留秒數
        r_font = QHBoxLayout()
        r_font.setSpacing(8)
        self.cmb_font = QComboBox()
        self.cmb_font.setFixedHeight(30)
        self.cmb_font.setMaxVisibleItems(16)
        fams = QFontDatabase().families()
        self.cmb_font.addItems(fams)
        self.cmb_font.currentIndexChanged.connect(self._on_style_ui_changed)

        self.spn_disp_sec = QDoubleSpinBox()
        self.spn_disp_sec.setRange(2.0, 15.0)
        self.spn_disp_sec.setSingleStep(0.5)
        self.spn_disp_sec.setDecimals(1)
        self.spn_disp_sec.setSuffix(" 秒")
        self.spn_disp_sec.setFixedSize(88, 30)
        self.spn_disp_sec.valueChanged.connect(self._on_style_ui_changed)

        self.spn_board_rows = QSpinBox()
        self.spn_board_rows.setRange(3, 12)
        self.spn_board_rows.setSuffix(" 列")
        self.spn_board_rows.setFixedSize(76, 30)
        self.spn_board_rows.valueChanged.connect(self._on_style_ui_changed)

        r_font.addWidget(QLabel("字體："))
        r_font.addWidget(self.cmb_font, 1)
        r_font.addWidget(QLabel("停留："))
        r_font.addWidget(self.spn_disp_sec)
        r_font.addWidget(QLabel("板列數："))
        r_font.addWidget(self.spn_board_rows)
        cv.addLayout(r_font)

        def _add_slider_row(lbl_txt: str, lo: int, hi: int, suffix: str):
            row = QHBoxLayout()
            row.setSpacing(8)
            lbl = QLabel(lbl_txt)
            lbl.setFixedWidth(74)
            lbl.setStyleSheet(f"font-size: 12px; color: {TEXT_SUB};")
            sld = QSlider(Qt.Horizontal)
            sld.setRange(lo, hi)
            spn = QSpinBox()
            spn.setRange(lo, hi)
            spn.setSuffix(suffix)
            spn.setFixedSize(90, 26)
            sld.valueChanged.connect(lambda v: (spn.blockSignals(True), spn.setValue(v), spn.blockSignals(False), self._on_style_ui_changed()))
            spn.valueChanged.connect(lambda v: (sld.blockSignals(True), sld.setValue(v), sld.blockSignals(False), self._on_style_ui_changed()))
            row.addWidget(lbl)
            row.addWidget(sld, 1)
            row.addWidget(spn)
            cv.addLayout(row)
            return sld, spn

        self.sld_width, self.spn_width = _add_slider_row("視窗寬度", 320, 680, " px")
        self.sld_fsize, self.spn_fsize = _add_slider_row("字體大小", 11, 24, " pt")
        self.sld_radius, self.spn_radius = _add_slider_row("卡片圓角", 0, 28, " px")
        self.sld_border, self.spn_border = _add_slider_row("邊框粗細", 0, 6, " px")
        self.sld_opacity, self.spn_opacity = _add_slider_row("背景透明度", 10, 100, " %")

        # 5 色票按鈕
        col_row = QHBoxLayout()
        col_row.setSpacing(6)
        self._color_btns: Dict[str, QPushButton] = {}
        for key, label in (
            ("bg_color", "背景色"),
            ("border_color", "邊框色"),
            ("accent_color", "主強調色"),
            ("text_color", "文字色"),
            ("milestone_color", "里程碑色"),
        ):
            b = QPushButton(f" {label}")
            b.setFixedHeight(32)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _c=False, k=key: self._pick_color(k))
            self._color_btns[key] = b
            col_row.addWidget(b, 1)
        cv.addLayout(col_row)

        sv.addWidget(card_s)
        sv.addStretch()
        tab_style_scroll.setWidget(tab_style)

        tabs.addTab(tab_board, get_duotone_icon("crown", 14, "amber"), " 本場與排行榜")
        tabs.addTab(tab_ms, get_duotone_icon("sparkle", 14, "green"), " 里程碑稱號")
        tabs.addTab(tab_style_scroll, get_duotone_icon("palette", 14, "cyan"), " OBS 外觀設定")
        root.addWidget(tabs, 1)

    def update_obs_btn_state(self, is_open: bool) -> None:
        if is_open:
            self.btn_obs_toggle.setText(" 關閉 OBS 簽到窗")
            self.btn_obs_toggle.setIcon(get_duotone_icon("stop", 14, "rose"))
            self.btn_obs_toggle.setProperty("_ytsc_dark_qss", STOP_BTN_STYLE)
            self.btn_obs_toggle.setStyleSheet(remap_stylesheet_for_theme(STOP_BTN_STYLE))
        else:
            self.btn_obs_toggle.setText(" 開啟 OBS 簽到窗")
            self.btn_obs_toggle.setIcon(get_duotone_icon("play", 14, "green"))
            self.btn_obs_toggle.setProperty("_ytsc_dark_qss", SUCCESS_BTN_STYLE)
            self.btn_obs_toggle.setStyleSheet(remap_stylesheet_for_theme(SUCCESS_BTN_STYLE))

    def _toggle_obs_window(self) -> None:
        if self.main_app and hasattr(self.main_app, "toggle_checkin_obs"):
            self.main_app.toggle_checkin_obs()

    def _on_sync_audience_history(self) -> None:
        res = self.engine.sync_from_audience_history()
        self.refresh_board_table()
        # 同步完若主程式正在顯示觀眾管理頁，順便更新該頁卡片
        if self.main_app and hasattr(self.main_app, "show_toast"):
            if res.get("sessions_total", 0) > 0:
                self.main_app.show_toast(
                    f"已從觀眾管理同步 {res['sessions_total']} 場歷史紀錄（共 {res['total_viewers']} 位觀眾、{res['total_records']} 筆簽到）"
                )
            else:
                self.main_app.show_toast("觀眾管理目前尚無可匯入的歷史發言場次")

    def _on_start_new_session(self) -> None:
        self.engine.start_new_session()
        self.refresh_board_table()
        if self.main_app and hasattr(self.main_app, "show_toast"):
            self.main_app.show_toast("已開啟全新簽到場次（觀眾發言將重新計算本場簽到並延續連簽）")

    def refresh_board_table(self) -> None:
        sid = self.engine.active_session_id()
        stitle = self.engine.active_session_title()
        short_title = stitle if len(stitle) <= 22 else (stitle[:21] + "…")
        self.lbl_session_info.setText(f"目前場次：{short_title} · 自動記錄每場首句發言")
        cnt = self.engine.current_session_count()
        self.lbl_session_cnt.setText(f"本場已簽到 {cnt} 位")

        db = getattr(self.main_app, "audience_db", None)
        if db is None:
            return
        view_mode = str(self.cmb_board_view.currentData() or "session")
        ms = self._cfg().get("milestones")

        if view_mode == "session":
            rows = db.get_session_checkins(sid, milestones=ms)
            self.board_table.setHorizontalHeaderLabels(["順位", "觀眾名稱", "平台", "累積場次", "連續簽到", "稱號與進度"])
        else:
            rows = db.get_checkin_leaderboard(sort_by=view_mode, limit=150, milestones=ms)
            self.board_table.setHorizontalHeaderLabels(["名次", "觀眾名稱", "平台", "累積場次", "連續 / 最高", "稱號與進度"])

        self.board_table.setRowCount(len(rows))
        for idx, r in enumerate(rows):
            rk_txt = f"#{r['rank_in_session']}" if view_mode == "session" else f"#{idx + 1}"
            nm = str(r.get("display_name") or "")
            rem = str(r.get("remark") or "").strip()
            nm_disp = f"{nm}  ({rem})" if rem else nm
            plat = str(r.get("platform") or "YouTube")
            tot_n = int(r.get("total_checkins", 0) or 0)
            tot_txt = f"{tot_n} 場"
            if view_mode == "session":
                st_txt = f"連 {int(r.get('streak', 1))} 場"
            else:
                st_txt = f"連 {int(r.get('current_streak', 0))} / 最高 {int(r.get('max_streak', 0))}"
            badge = str(r.get("title_badge") or "-")
            lv_i = int(r.get("milestone_level", 0) or 0)
            nxt_th = int(r.get("next_threshold", 0) or 0)
            if badge != "-":
                prog_s = f" ({tot_n}/{nxt_th})" if nxt_th > 0 else " ★MAX"
                badge_disp = f"Lv.{lv_i} {badge}{prog_s}" if lv_i > 0 else f"{badge}{prog_s}"
            else:
                badge_disp = "-"

            tier_n = int(r.get("milestone_tier", 0) or 0)
            vals = (rk_txt, nm_disp, plat, tot_txt, st_txt, badge_disp)
            for col, text in enumerate(vals):
                it = QTableWidgetItem(text)
                if col in (0, 2, 3, 4):
                    it.setTextAlignment(Qt.AlignCenter)
                from theme import get_ui_theme, theme_hex
                if col == 0 and idx < 3:
                    it.setData(Qt.UserRole + 99, ACCENT_YELLOW)
                    it.setForeground(QColor(theme_hex(ACCENT_YELLOW)))
                elif col == 5 and badge != "-":
                    sp_t = MILESTONE_TIER_SPECS.get(max(1, min(5, tier_n)), {})
                    t_dark = sp_t.get("accent", ACCENT_CYAN)
                    t_light = sp_t.get("light_ink", theme_hex(ACCENT_CYAN))
                    it.setData(Qt.UserRole + 99, t_dark)
                    it.setForeground(QColor(t_light if get_ui_theme() == "light" else t_dark))
                self.board_table.setItem(idx, col, it)

    def _populate_milestone_table(self, milestones: List[dict]) -> None:
        ordered = sorted(
            [m for m in (milestones or []) if isinstance(m, dict)],
            key=lambda x: int(x.get("count", 0) or 0),
        )
        n_ms = len(ordered)
        self.ms_table.setRowCount(n_ms)
        from theme import get_ui_theme
        is_light = get_ui_theme() == "light"
        for i, m in enumerate(ordered):
            tier = compute_milestone_tier(i + 1, n_ms)
            sp = MILESTONE_TIER_SPECS[tier]
            it_tier = QTableWidgetItem(f"{sp['roman']} · {sp['name']} (Lv.{i + 1})")
            it_tier.setFlags(it_tier.flags() & ~Qt.ItemIsEditable)
            it_tier.setTextAlignment(Qt.AlignCenter)
            it_tier.setData(Qt.UserRole + 99, sp["accent"])
            it_tier.setForeground(QColor(sp["light_ink"] if is_light else sp["accent"]))

            it_c = QTableWidgetItem(str(int(m.get("count", 1) or 1)))
            it_c.setTextAlignment(Qt.AlignCenter)
            it_t = QTableWidgetItem(str(m.get("title") or ""))
            self.ms_table.setItem(i, 0, it_tier)
            self.ms_table.setItem(i, 1, it_c)
            self.ms_table.setItem(i, 2, it_t)

    def _add_milestone_row(self) -> None:
        r = self.ms_table.rowCount()
        self.ms_table.insertRow(r)
        it_tier = QTableWidgetItem("儲存後自動分配")
        it_tier.setFlags(it_tier.flags() & ~Qt.ItemIsEditable)
        it_tier.setTextAlignment(Qt.AlignCenter)
        it_c = QTableWidgetItem("30")
        it_c.setTextAlignment(Qt.AlignCenter)
        self.ms_table.setItem(r, 0, it_tier)
        self.ms_table.setItem(r, 1, it_c)
        self.ms_table.setItem(r, 2, QTableWidgetItem("新稱號"))
        self.ms_table.setCurrentCell(r, 2)

    def _del_milestone_row(self) -> None:
        r = self.ms_table.currentRow()
        if r >= 0:
            self.ms_table.removeRow(r)

    def _reset_milestones(self) -> None:
        self._populate_milestone_table(copy.deepcopy(DEFAULT_CHECKIN_MILESTONES))
        self._save_milestones()

    def _save_milestones(self) -> None:
        parsed: List[dict] = []
        seen_counts = set()
        for r in range(self.ms_table.rowCount()):
            c_it = self.ms_table.item(r, 1)
            t_it = self.ms_table.item(r, 2)
            try:
                cnt = int((c_it.text() if c_it else "").strip())
            except ValueError:
                continue
            tl = (t_it.text() if t_it else "").strip()
            if cnt > 0 and tl and cnt not in seen_counts:
                seen_counts.add(cnt)
                parsed.append({"count": cnt, "title": tl})
        parsed.sort(key=lambda x: x["count"])
        self._cfg()["milestones"] = parsed or copy.deepcopy(DEFAULT_CHECKIN_MILESTONES)
        self._populate_milestone_table(self._cfg()["milestones"])
        self._save_and_emit()
        self.refresh_board_table()
        if self.main_app and hasattr(self.main_app, "show_toast"):
            self.main_app.show_toast("已儲存漸進里程碑稱號設定")

    def _on_enabled_changed(self, state: int) -> None:
        self._cfg()["enabled"] = state == Qt.Checked
        self._save_and_emit()

    def _on_ms_sound_changed(self, state: int) -> None:
        if getattr(self, "_loading_ui", False):
            return
        self._cfg()["milestone_sound"] = state == Qt.Checked
        self._save_and_emit()

    def _capture_style_dict(self) -> dict:
        cfg = self._cfg()
        keys = (
            "frame_style", "bg_color", "border_color", "accent_color", "text_color",
            "muted_color", "milestone_color", "bg_opacity", "corner_radius",
            "border_width", "font_family", "font_size",
        )
        return {k: cfg.get(k) for k in keys}

    def _apply_preset_dict(self, data: dict) -> None:
        cfg = self._cfg()
        cfg.update(copy.deepcopy(data))
        self.load_cfg_to_ui()
        self._save_and_emit()

    def load_cfg_to_ui(self) -> None:
        cfg = self._cfg()
        self._loading_ui = True
        try:
            self.chk_enabled.setChecked(bool(cfg.get("enabled", True)))
            self.chk_ms_sound.setChecked(bool(cfg.get("milestone_sound", True)))
            self._populate_milestone_table(cfg.get("milestones") or DEFAULT_CHECKIN_MILESTONES)

            mi = self.cmb_disp_mode.findData(str(cfg.get("display_mode", "toast")))
            if mi >= 0:
                self.cmb_disp_mode.setCurrentIndex(mi)
            fi = self.cmb_frame_style.findData(str(cfg.get("frame_style", "ed_gallery")))
            if fi >= 0:
                self.cmb_frame_style.setCurrentIndex(fi)
            fam = str(cfg.get("font_family") or "源樣明體月 SB")
            fidx = self.cmb_font.findText(fam, Qt.MatchFixedString)
            if fidx >= 0:
                self.cmb_font.setCurrentIndex(fidx)

            self.spn_disp_sec.setValue(float(cfg.get("display_sec", 4.5) or 4.5))
            self.spn_board_rows.setValue(int(cfg.get("max_board_rows", 6) or 6))
            for sld, spn, key, default_v in (
                (self.sld_width, self.spn_width, "width", 420),
                (self.sld_fsize, self.spn_fsize, "font_size", 15),
                (self.sld_radius, self.spn_radius, "corner_radius", 0),
                (self.sld_border, self.spn_border, "border_width", 1),
                (self.sld_opacity, self.spn_opacity, "bg_opacity", 94),
            ):
                val = int(cfg.get(key, default_v) or default_v)
                sld.setValue(val)
                spn.setValue(val)

            for key, btn in self._color_btns.items():
                col = str(cfg.get(key) or "#f2f1ef")
                btn.setIcon(make_swatch_icon(col))
                btn.setIconSize(QSize(14, 14))
                btn.setToolTip(f"目前色碼：{col.upper()}")
            self._set_preview_kind("board" if str(cfg.get("display_mode", "toast")) == "board" else "toast")
        finally:
            self._loading_ui = False

    def _set_preview_kind(self, kind: str) -> None:
        if hasattr(self, "style_preview"):
            self.style_preview.set_preview_kind(kind)
            self.style_preview.update()
        if hasattr(self, "_tier_bar_widget"):
            show_tiers = kind in ("toast", "milestone")
            self._tier_bar_widget.setVisible(show_tiers)
            if show_tiers:
                self._set_preview_tier(getattr(self.style_preview, "_preview_tier", 4))
        for k, btn in getattr(self, "_prev_mode_btns", {}).items():
            if k == kind:
                raw_qss = PRIMARY_BTN_STYLE + " QPushButton { padding: 2px 10px; font-size: 11px; }"
                btn.setProperty("_ytsc_dark_qss", raw_qss)
                btn.setStyleSheet(remap_stylesheet_for_theme(raw_qss))
            else:
                raw_qss = "QPushButton { padding: 2px 10px; font-size: 11px; }"
                btn.setProperty("_ytsc_dark_qss", raw_qss)
                btn.setStyleSheet(remap_stylesheet_for_theme(raw_qss))

    def _set_preview_tier(self, tier: int) -> None:
        t = max(1, min(5, int(tier or 1)))
        if hasattr(self, "style_preview"):
            self.style_preview.set_preview_tier(t)
        for tn, btn in getattr(self, "_prev_tier_btns", {}).items():
            if tn == t:
                raw_qss = PRIMARY_BTN_STYLE + " QPushButton { padding: 1px 8px; font-size: 10px; }"
                btn.setProperty("_ytsc_dark_qss", raw_qss)
                btn.setStyleSheet(remap_stylesheet_for_theme(raw_qss))
            else:
                raw_qss = "QPushButton { padding: 1px 8px; font-size: 10px; }"
                btn.setProperty("_ytsc_dark_qss", raw_qss)
                btn.setStyleSheet(remap_stylesheet_for_theme(raw_qss))

    def _on_style_ui_changed(self, *_args) -> None:
        if getattr(self, "_loading_ui", False):
            return
        cfg = self._cfg()
        new_mode = str(self.cmb_disp_mode.currentData() or "toast")
        prev_mode = str(cfg.get("display_mode", "toast"))
        cfg["display_mode"] = new_mode
        cfg["frame_style"] = str(self.cmb_frame_style.currentData() or "ed_gallery")
        cfg["font_family"] = self.cmb_font.currentText()
        cfg["display_sec"] = round(float(self.spn_disp_sec.value()), 1)
        cfg["max_board_rows"] = int(self.spn_board_rows.value())
        cfg["width"] = int(self.spn_width.value())
        cfg["font_size"] = int(self.spn_fsize.value())
        cfg["corner_radius"] = int(self.spn_radius.value())
        cfg["border_width"] = int(self.spn_border.value())
        cfg["bg_opacity"] = int(self.spn_opacity.value())
        if new_mode != prev_mode:
            self._set_preview_kind("board" if new_mode == "board" else "toast")
        elif hasattr(self, "style_preview"):
            self.style_preview.update()
        self._save_and_emit()

    def _pick_color(self, key: str) -> None:
        cfg = self._cfg()
        cur = QColor(str(cfg.get(key) or "#f2f1ef"))
        chosen = QColorDialog.getColor(cur, self, "選擇顏色")
        if chosen.isValid():
            cfg[key] = chosen.name()
            self._color_btns[key].setIcon(make_swatch_icon(chosen.name()))
            self._color_btns[key].setToolTip(f"目前色碼：{chosen.name().upper()}")
            if key == "milestone_color":
                self._set_preview_kind("milestone")
            elif hasattr(self, "style_preview"):
                self.style_preview.update()
            self._save_and_emit()
