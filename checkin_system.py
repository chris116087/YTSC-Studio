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
from typing import Dict, List, Optional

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
    {"count": 5, "title": "熟面孔"},
    {"count": 10, "title": "忠實聽眾"},
    {"count": 30, "title": "常駐夥伴"},
    {"count": 50, "title": "黃金鐵粉"},
    {"count": 100, "title": "傳奇守護者"},
]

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
    """里程碑解鎖極簡現代音效（三音溫潤電鋼琴／琉璃和弦＋輕柔空間殘響，零外部音檔依賴）。"""

    _SR = 44100

    def __init__(self):
        self._chime = None
        self._ready = False
        self._lock = threading.Lock()

    def _ensure_ready(self) -> None:
        if self._ready or np is None:
            return
        with self._lock:
            if self._ready or np is None:
                return
            self._chime = self._synth_milestone_fanfare()
            self._ready = True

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
    def _synth_milestone_fanfare(cls):
        # 極簡現代 Emaj9 三音琉璃和弦：E5 -> B5 -> F#6（乾淨、柔和、高質感不吵雜）
        dur = 1.28
        n = int(cls._SR * dur)
        buf = np.zeros((n, 2), dtype=np.float32)

        notes = [
            (0.000, 659.25, 0.85, 0.34, -0.22),  # E5
            (0.095, 987.77, 0.95, 0.32, +0.18),  # B5
            (0.195, 1479.98, 1.05, 0.28, 0.00),  # F#6
        ]
        for st, freq, ndur, amp, pan in notes:
            idx = int(st * cls._SR)
            seg = cls._velvet_bell_note(freq, ndur, amp, pan=pan)
            end = min(n, idx + seg.shape[0])
            if end > idx:
                buf[idx:end] += seg[: end - idx]

        buf = cls._studio_reverb(buf, wet=0.22)
        fade_n = min(n, int(cls._SR * 0.14))
        if fade_n > 0:
            buf[-fade_n:] *= np.linspace(1.0, 0.0, fade_n, dtype=np.float32)[:, None]
        peak = float(np.max(np.abs(buf))) or 1.0
        return (buf / max(1.0, peak * 1.2)).astype(np.float32)

    def play_milestone(self, volume: float = 0.68) -> None:
        if sd is None or np is None or volume <= 0.01:
            return
        self._ensure_ready()
        if self._chime is None:
            return
        vol = max(0.0, min(1.0, float(volume)))

        def _worker():
            try:
                sd.play(self._chime * vol, self._SR, blocking=False)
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

    def active_session_id(self) -> str:
        if self._manual_session_id:
            return self._manual_session_id
        app_sid = getattr(self.main_app, "current_session_id", "") or ""
        return app_sid or datetime.now().strftime("%Y-%m-%d")

    def active_session_title(self) -> str:
        if self._manual_session_id:
            return self._manual_session_title or self._manual_session_id
        return getattr(self.main_app, "current_session_title", "") or self.active_session_id()

    def _ensure_session_sync(self) -> str:
        sid = self.active_session_id()
        if sid != self._tracked_session_id:
            self._tracked_session_id = sid
            self._seen_vkeys.clear()
            self._recent_events.clear()
            # 從 DB 預載本場次已簽到名單（重開程式續播時不重複彈出已簽過的人）
            db = getattr(self.main_app, "audience_db", None)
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
        """發射一筆不寫入資料庫的測試簽到通知，方便在 OBS 調整位置與配色。"""
        self._test_seq += 1
        cfg = get_checkin_cfg(self.main_app)
        ms_list = cfg.get("milestones") or DEFAULT_CHECKIN_MILESTONES
        if milestone:
            pick = ms_list[min(len(ms_list) - 1, 2)] if ms_list else {"count": 10, "title": "忠實聽眾"}
            cnt = int(pick.get("count", 10) or 10)
            tl = str(pick.get("title") or "忠實聽眾")
            ev = {
                "viewer_key": f"test_ms_{self._test_seq}",
                "session_id": self.active_session_id(),
                "display_name": "小星河",
                "platform": "YouTube",
                "avatar_url": "",
                "is_member": True,
                "rank_in_session": max(1, len(self._recent_events) + 1),
                "total_checkins": cnt,
                "streak": min(cnt, 7),
                "max_streak": min(cnt, 10),
                "title_badge": tl,
                "milestone_unlocked": True,
                "milestone_threshold": cnt,
                "checked_in_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "is_test": True,
            }
        else:
            ev = {
                "viewer_key": f"test_std_{self._test_seq}",
                "session_id": self.active_session_id(),
                "display_name": f"測試觀眾 #{self._test_seq}",
                "platform": "YouTube" if self._test_seq % 2 == 1 else "Twitch",
                "avatar_url": "",
                "is_member": (self._test_seq % 2 == 0),
                "rank_in_session": max(1, len(self._recent_events) + 1),
                "total_checkins": 3 + (self._test_seq % 5),
                "streak": 2 + (self._test_seq % 3),
                "max_streak": 5,
                "title_badge": str((ms_list[0].get("title") if ms_list else "初訪旅人") or "初訪旅人"),
                "milestone_unlocked": False,
                "milestone_threshold": 0,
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

        self.setWindowTitle("OBS 直播簽到通知")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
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
                _CHECKIN_MILESTONE_SFX.play_milestone(vol)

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
        if is_ms:
            in_sec, out_sec = 0.48, 0.45
            hold_sec += 2.2
        else:
            in_sec, out_sec = 0.35, 0.38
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
        hold_dur = max(2.0, min(15.0, float(cfg.get("display_sec", 4.5) or 4.5)))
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

        # 一般簽到卡置中於透明畫布，維持精巧俐落比例
        cfg_w = max(320, min(w - 16, int(cfg.get("width", 440) or 440)))
        card_h = 114.0
        card_x = (w - cfg_w) * 0.5
        card_y = (h - card_h) * 0.5
        card_rect = QRectF(card_x, card_y, cfg_w, card_h)
        bg_alpha = int(round(max(10, min(100, int(cfg.get("bg_opacity", 94) or 94))) * 2.55))
        bd_col = str(cfg.get("border_color") or "#c2bfba")
        ac_col = str(cfg.get("accent_color") or "#1c1d20")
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
            title_tag="CHECK-IN",
            compact=True,
        )

        font_fam = str(cfg.get("font_family") or "源樣明體月 SB")
        base_pt = max(11, min(24, int(cfg.get("font_size", 15) or 15)))
        ink = QColor(str(cfg.get("text_color") or "#18181b"))
        muted = QColor(str(cfg.get("muted_color") or "#7a7772"))
        acc = QColor(ac_col)

        # 左側圓形頭像（無頭像時顯示優雅首字圓徽）
        av_size = 50.0
        av_x = card_rect.x() + 18.0
        av_y = card_rect.y() + (card_rect.height() - av_size) * 0.5 + 4.0
        av_rect = QRectF(av_x, av_y, av_size, av_size)
        av_pix = _CHECKIN_AVATAR_CACHE.get(str(ev.get("avatar_url") or ""))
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
            p.setFont(self._make_font(font_fam, max(13, base_pt + 2), bold=True))
            p.drawText(av_rect, Qt.AlignCenter, initial)
        p.restore()
        p.setPen(QPen(QColor(bd_col), 1.2))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(av_rect)

        # 右側主資訊排版
        tx = av_x + av_size + 14.0
        tw = max(120.0, card_rect.right() - tx - 16.0)
        name_txt = str(ev.get("display_name") or "觀眾")
        badge_txt = str(ev.get("title_badge") or "").strip()

        f_name = self._make_font(font_fam, base_pt, bold=True)
        p.setFont(f_name)
        fm_name = QFontMetrics(f_name)

        badge_w = 0.0
        f_badge = self._make_font(font_fam, max(9, base_pt - 4), bold=True)
        if badge_txt:
            fm_b = QFontMetrics(f_badge)
            badge_w = fm_b.horizontalAdvance(badge_txt) + 16.0

        avail_name_w = max(80.0, tw - (badge_w + 8.0 if badge_w > 0 else 0.0))
        elided_name = fm_name.elidedText(name_txt, Qt.ElideRight, int(avail_name_w))
        top_y = card_rect.y() + 26.0
        p.setPen(ink)
        p.drawText(QRectF(tx, top_y, avail_name_w, 28.0), Qt.AlignLeft | Qt.AlignVCenter, elided_name)

        if badge_txt:
            bx = tx + min(avail_name_w, fm_name.horizontalAdvance(elided_name)) + 8.0
            bx = min(bx, card_rect.right() - badge_w - 14.0)
            b_rect = QRectF(bx, top_y + 4.0, badge_w, 20.0)
            b_bg = QColor(ac_col)
            b_bg.setAlpha(34)
            p.setBrush(b_bg)
            p.setPen(QPen(QColor(bd_col), 1.0))
            p.drawRect(b_rect)
            p.setFont(f_badge)
            p.setPen(ink)
            p.drawText(b_rect, Qt.AlignCenter, badge_txt)

        rank_n = int(ev.get("rank_in_session", 1) or 1)
        tot_n = int(ev.get("total_checkins", 1) or 1)
        st_n = int(ev.get("streak", 1) or 1)
        stats_txt = f"第 {rank_n} 位簽到  ·  累積 {tot_n} 場  ·  連續 {st_n} 場"
        f_sub = self._make_font(font_fam, max(10, base_pt - 3), bold=False)
        p.setFont(f_sub)
        p.setPen(muted)
        p.drawText(QRectF(tx, top_y + 32.0, tw, 22.0), Qt.AlignLeft | Qt.AlignVCenter, stats_txt)
        p.restore()

    def _paint_milestone_toast(self, p: QPainter, cfg: dict, ev: dict, now: float, elapsed: float) -> None:
        """極簡靜奢里程碑通知卡：霧黑緞面底、單層香檳金細框、左側俐落金條、無浮誇粒子與花紋。"""
        w, h = float(self.width()), float(self.height())
        in_dur = 0.40
        hold_dur = max(2.0, min(15.0, float(cfg.get("display_sec", 4.5) or 4.5))) + 1.8
        out_dur = 0.40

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

        ms_base = QColor(str(cfg.get("milestone_color") or "#cfa968"))
        if not ms_base.isValid():
            ms_base = QColor("#cfa968")
        champagne = QColor(
            min(255, int(ms_base.red() * 0.65 + 235 * 0.35)),
            min(255, int(ms_base.green() * 0.65 + 212 * 0.35)),
            min(255, int(ms_base.blue() * 0.60 + 158 * 0.40)),
        )

        p.save()
        p.setOpacity(max(0.0, min(1.0, alpha)))
        p.translate(0.0, offset_y)

        card_rect = QRectF(14.0, 14.0, w - 28.0, h - 28.0)
        cr = max(0.0, min(14.0, float(cfg.get("corner_radius", 4) or 4)))

        # 1. 柔和投影
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 105))
        if cr > 0.1:
            p.drawRoundedRect(card_rect.translated(0, 4), cr, cr)
        else:
            p.drawRect(card_rect.translated(0, 4))

        # 2. 霧面深炭黑卡片底面
        card_path = QPainterPath()
        if cr > 0.1:
            card_path.addRoundedRect(card_rect, cr, cr)
        else:
            card_path.addRect(card_rect)
        bg_g = QLinearGradient(card_rect.topLeft(), card_rect.bottomRight())
        bg_g.setColorAt(0.0, QColor(20, 21, 25, 244))
        bg_g.setColorAt(1.0, QColor(26, 24, 22, 246))
        p.fillPath(card_path, bg_g)

        # 卡內極細微斜向絲光掃過（低調不刺眼）＋ 左側 3px 香檳金飾條
        p.save()
        p.setClipPath(card_path)
        sheen_cycle = (elapsed % 3.2) / 3.2
        if sheen_cycle < 0.36:
            sp = sheen_cycle / 0.36
            sx = card_rect.x() - 70.0 + (card_rect.width() + 140.0) * sp
            sheen = QLinearGradient(sx - 45, card_rect.top(), sx + 45, card_rect.bottom())
            sheen.setColorAt(0.0, QColor(255, 255, 255, 0))
            sheen.setColorAt(0.5, QColor(champagne.red(), champagne.green(), champagne.blue(), 24))
            sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.fillRect(card_rect, sheen)

        accent_bar = QLinearGradient(card_rect.topLeft(), card_rect.bottomLeft())
        accent_bar.setColorAt(0.0, champagne)
        accent_bar.setColorAt(1.0, ms_base)
        p.setPen(Qt.NoPen)
        p.setBrush(accent_bar)
        p.drawRect(QRectF(card_rect.x(), card_rect.y(), 3.2, card_rect.height()))
        p.restore()

        # 3. 單層極細香檳金邊框（1.0px，俐落高級）
        p.setPen(QPen(QColor(champagne.red(), champagne.green(), champagne.blue(), 170), 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawPath(card_path)

        # 進場時頂部細金線輕輕劃過一次（前 0.75s）
        if elapsed < 0.75:
            gt = elapsed / 0.75
            gx = card_rect.x() + card_rect.width() * gt
            gl = QLinearGradient(gx - 70, card_rect.y(), gx + 10, card_rect.y())
            gl.setColorAt(0.0, QColor(champagne.red(), champagne.green(), champagne.blue(), 0))
            gl.setColorAt(0.85, QColor(255, 248, 224, int(210 * (1.0 - gt * 0.4))))
            gl.setColorAt(1.0, QColor(champagne.red(), champagne.green(), champagne.blue(), 0))
            p.setPen(QPen(gl, 1.6))
            p.drawLine(QPointF(max(card_rect.x(), gx - 70), card_rect.y()), QPointF(min(card_rect.right(), gx + 10), card_rect.y()))

        font_fam = str(cfg.get("font_family") or "源樣明體月 SB")
        base_pt = max(12, min(20, int(cfg.get("font_size", 15) or 15)))
        tot_n = int(ev.get("milestone_threshold") or ev.get("total_checkins", 1) or 1)
        rank_n = int(ev.get("rank_in_session", 1) or 1)
        st_n = int(ev.get("streak", 1) or 1)
        name_txt = str(ev.get("display_name") or "觀眾")
        badge_txt = str(ev.get("title_badge") or "榮耀稱號").strip()

        # 4. 左側簡潔圓形頭像（單層細金環＋極柔和光暈，無皇冠與雜訊）
        av_size = 56.0
        av_cx = card_rect.x() + 50.0
        av_cy = card_rect.center().y()
        av_rect = QRectF(av_cx - av_size * 0.5, av_cy - av_size * 0.5, av_size, av_size)

        av_glow = QRadialGradient(QPointF(av_cx, av_cy), av_size * 0.72)
        av_glow.setColorAt(0.0, QColor(champagne.red(), champagne.green(), champagne.blue(), 48))
        av_glow.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(av_glow)
        p.drawEllipse(QPointF(av_cx, av_cy), av_size * 0.72, av_size * 0.72)

        av_pix = _CHECKIN_AVATAR_CACHE.get(str(ev.get("avatar_url") or ""))
        p.save()
        clip_av = QPainterPath()
        clip_av.addEllipse(av_rect)
        p.setClipPath(clip_av)
        if av_pix is not None and not av_pix.isNull():
            p.drawPixmap(av_rect.toRect(), av_pix)
        else:
            av_bg = QLinearGradient(av_rect.topLeft(), av_rect.bottomRight())
            av_bg.setColorAt(0.0, QColor(42, 38, 32))
            av_bg.setColorAt(1.0, QColor(24, 22, 20))
            p.setBrush(av_bg)
            p.setPen(Qt.NoPen)
            p.drawEllipse(av_rect)
            initial = (name_txt.strip()[:1] or "★").upper()
            p.setPen(champagne)
            p.setFont(self._make_font(font_fam, max(16, base_pt + 4), bold=True))
            p.drawText(av_rect, Qt.AlignCenter, initial)
        p.restore()
        p.setPen(QPen(champagne, 1.2))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(av_rect)

        # 5. 右側編輯室留白排版
        tx = av_cx + av_size * 0.5 + 18.0
        tw = max(160.0, card_rect.right() - tx - 20.0)

        # 第一列：極簡微標籤
        top_y = card_rect.y() + 20.0
        f_tag = self._make_font(font_fam, max(9, base_pt - 5), bold=True)
        p.setFont(f_tag)
        p.setPen(champagne)
        p.drawText(QRectF(tx, top_y, tw, 18.0), Qt.AlignLeft | Qt.AlignVCenter, f"MILESTONE  ·  達成 {tot_n} 場里程碑")

        # 第二列：觀眾名稱 ＋ 低調香檳金細框稱號膠囊
        name_y = top_y + 24.0
        f_name = self._make_font(font_fam, max(16, base_pt + 2), bold=True)
        fm_name = QFontMetrics(f_name)
        f_badge = self._make_font(font_fam, max(10, base_pt - 4), bold=True)
        fm_badge = QFontMetrics(f_badge)

        badge_lbl = f"✦ {badge_txt}"
        badge_w = min(tw * 0.48, fm_badge.horizontalAdvance(badge_lbl) + 20.0)
        avail_name_w = max(80.0, tw - badge_w - 10.0)
        elided_name = fm_name.elidedText(name_txt, Qt.ElideRight, int(avail_name_w))

        p.setFont(f_name)
        p.setPen(QColor("#f5f3ee"))
        p.drawText(QRectF(tx, name_y, avail_name_w, 30.0), Qt.AlignLeft | Qt.AlignVCenter, elided_name)

        bx = tx + min(avail_name_w, fm_name.horizontalAdvance(elided_name)) + 10.0
        bx = min(bx, card_rect.right() - badge_w - 20.0)
        b_rect = QRectF(bx, name_y + 3.0, badge_w, 24.0)
        p.setBrush(QColor(champagne.red(), champagne.green(), champagne.blue(), 32))
        p.setPen(QPen(QColor(champagne.red(), champagne.green(), champagne.blue(), 190), 1.0))
        p.drawRoundedRect(b_rect, 3.0, 3.0)
        p.setFont(f_badge)
        p.setPen(champagne)
        p.drawText(b_rect, Qt.AlignCenter, fm_badge.elidedText(badge_lbl, Qt.ElideRight, int(badge_w - 10)))

        # 第三列：極細水平分隔線
        div_y = name_y + 40.0
        p.setPen(QPen(QColor(champagne.red(), champagne.green(), champagne.blue(), 46), 0.8))
        p.drawLine(QPointF(tx, div_y), QPointF(card_rect.right() - 20.0, div_y))

        # 第四列：乾淨數據列
        stats_txt = f"本場第 {rank_n} 位簽到  ·  累積 {tot_n} 場  ·  連續 {st_n} 場"
        f_sub = self._make_font(font_fam, max(10, base_pt - 4), bold=False)
        p.setFont(f_sub)
        p.setPen(QColor("#a39e95"))
        p.drawText(QRectF(tx, div_y + 8.0, tw, 20.0), Qt.AlignLeft | Qt.AlignVCenter, stats_txt)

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
        for item in recent:
            rk = int(item.get("rank_in_session", 1) or 1)
            nm = str(item.get("display_name") or "觀眾")
            tot = int(item.get("total_checkins", 1) or 1)
            st = int(item.get("streak", 1) or 1)
            tl = str(item.get("title_badge") or "").strip()

            p.setFont(f_meta)
            p.setPen(QColor(ms_col if item.get("milestone_unlocked") else ac_col))
            p.drawText(QRectF(card_rect.x() + 18, y, 36, row_h), Qt.AlignLeft | Qt.AlignVCenter, f"#{rk:02d}")

            right_txt = f"累{tot} · 連{st}" + (f" · {tl}" if tl else "")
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
            p.setPen(muted)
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


class CheckinStylePreviewWidget(QWidget):
    """簽到設定頁即時預覽畫布：免開 OBS 浮窗即可切換預覽一般簽到卡、里程碑卡與常駐簽到板。"""

    def __init__(self, get_cfg_fn, parent=None):
        super().__init__(parent)
        self._get_cfg = get_cfg_fn
        self._preview_kind = "toast"  # "toast" | "milestone" | "board"
        self.setProperty("_ytsc_skip_theme", True)
        self.setMinimumHeight(176)
        self.setFixedHeight(186)

    def set_preview_kind(self, kind: str) -> None:
        if kind in ("toast", "milestone", "board") and kind != self._preview_kind:
            self._preview_kind = kind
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
            ms_base = QColor(ms_col) if QColor(ms_col).isValid() else QColor("#cfa968")
            champagne = QColor(
                min(255, int(ms_base.red() * 0.65 + 235 * 0.35)),
                min(255, int(ms_base.green() * 0.65 + 212 * 0.35)),
                min(255, int(ms_base.blue() * 0.60 + 158 * 0.40)),
            )
            cw = min(w - 36.0, max(340.0, float(cfg.get("width", 440) or 440)))
            ch = 128.0
            card_rect = QRectF((w - cw) * 0.5, (h - ch) * 0.5, cw, ch)
            rcr = max(0.0, min(14.0, cr))
            cpath = QPainterPath()
            if rcr > 0.1:
                cpath.addRoundedRect(card_rect, rcr, rcr)
            else:
                cpath.addRect(card_rect)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 95))
            if rcr > 0.1:
                p.drawRoundedRect(card_rect.translated(0, 4), rcr, rcr)
            else:
                p.drawRect(card_rect.translated(0, 4))
            bg_g = QLinearGradient(card_rect.topLeft(), card_rect.bottomRight())
            bg_g.setColorAt(0.0, QColor(20, 21, 25, 246))
            bg_g.setColorAt(1.0, QColor(26, 24, 22, 248))
            p.fillPath(cpath, bg_g)
            p.save()
            p.setClipPath(cpath)
            p.setPen(Qt.NoPen)
            p.setBrush(champagne)
            p.drawRect(QRectF(card_rect.x(), card_rect.y(), 3.2, card_rect.height()))
            p.restore()
            p.setPen(QPen(QColor(champagne.red(), champagne.green(), champagne.blue(), 175), 1.0))
            p.setBrush(Qt.NoBrush)
            p.drawPath(cpath)

            av_sz = 50.0
            av_r = QRectF(card_rect.x() + 20.0, card_rect.center().y() - av_sz * 0.5, av_sz, av_sz)
            p.setBrush(QColor(34, 31, 27))
            p.setPen(QPen(champagne, 1.2))
            p.drawEllipse(av_r)
            p.setPen(champagne)
            p.setFont(self._mk_font(font_fam, max(14, base_pt + 2), bold=True))
            p.drawText(av_r, Qt.AlignCenter, "星")

            tx = av_r.right() + 16.0
            tw = max(140.0, card_rect.right() - tx - 16.0)
            p.setFont(self._mk_font(font_fam, max(9, base_pt - 5), bold=True))
            p.setPen(champagne)
            p.drawText(QRectF(tx, card_rect.y() + 18.0, tw, 18.0), Qt.AlignLeft | Qt.AlignVCenter, "MILESTONE  ·  達成 10 場里程碑")

            p.setFont(self._mk_font(font_fam, max(14, base_pt + 1), bold=True))
            p.setPen(QColor("#f5f3ee"))
            p.drawText(QRectF(tx, card_rect.y() + 40.0, tw * 0.52, 28.0), Qt.AlignLeft | Qt.AlignVCenter, "小星觀眾")

            f_b = self._mk_font(font_fam, max(9, base_pt - 4), bold=True)
            b_lbl = "✦ 資深常客"
            bw_pill = min(tw * 0.45, QFontMetrics(f_b).horizontalAdvance(b_lbl) + 18.0)
            b_rect = QRectF(card_rect.right() - bw_pill - 18.0, card_rect.y() + 43.0, bw_pill, 22.0)
            p.setBrush(QColor(champagne.red(), champagne.green(), champagne.blue(), 34))
            p.setPen(QPen(QColor(champagne.red(), champagne.green(), champagne.blue(), 190), 1.0))
            p.drawRoundedRect(b_rect, 3.0, 3.0)
            p.setFont(f_b)
            p.setPen(champagne)
            p.drawText(b_rect, Qt.AlignCenter, b_lbl)

            div_y = card_rect.y() + 78.0
            p.setPen(QPen(QColor(champagne.red(), champagne.green(), champagne.blue(), 46), 0.8))
            p.drawLine(QPointF(tx, div_y), QPointF(card_rect.right() - 18.0, div_y))
            p.setFont(self._mk_font(font_fam, max(9, base_pt - 4)))
            p.setPen(QColor("#a39e95"))
            p.drawText(QRectF(tx, div_y + 8.0, tw, 20.0), Qt.AlignLeft | Qt.AlignVCenter, "本場第 1 位簽到  ·  累積 10 場  ·  連續 5 場")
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
            samples = [("#1", "觀眾 A", "資深常客", "累積 12 場"), ("#2", "觀眾 B", "熟悉面孔", "累積 5 場"), ("#3", "觀眾 C", "初訪旅人", "累積 1 場")]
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

        cw = min(w - 36.0, max(320.0, float(cfg.get("width", 440) or 440)))
        ch = 114.0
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
            title_tag="CHECK-IN",
            compact=True,
        )
        av_size = 48.0
        av_rect = QRectF(card_rect.x() + 18.0, card_rect.y() + (card_rect.height() - av_size) * 0.5 + 4.0, av_size, av_size)
        p.setBrush(acc)
        p.setPen(QPen(QColor(bd_col), 1.2))
        p.drawEllipse(av_rect)
        p.setPen(QColor("#ffffff") if acc.lightness() < 150 else QColor("#18181b"))
        p.setFont(self._mk_font(font_fam, max(13, base_pt + 1), bold=True))
        p.drawText(av_rect, Qt.AlignCenter, "星")

        tx = av_rect.right() + 14.0
        tw = max(120.0, card_rect.right() - tx - 16.0)
        top_y = card_rect.y() + 26.0
        f_name = self._mk_font(font_fam, base_pt, bold=True)
        p.setFont(f_name)
        p.setPen(ink)
        p.drawText(QRectF(tx, top_y, tw * 0.58, 28.0), Qt.AlignLeft | Qt.AlignVCenter, "小星觀眾")

        f_badge = self._mk_font(font_fam, max(9, base_pt - 4), bold=True)
        badge_txt = "資深常客"
        badge_w = QFontMetrics(f_badge).horizontalAdvance(badge_txt) + 16.0
        bx = min(tx + QFontMetrics(f_name).horizontalAdvance("小星觀眾") + 8.0, card_rect.right() - badge_w - 14.0)
        b_rect = QRectF(bx, top_y + 4.0, badge_w, 20.0)
        b_bg = QColor(ac_col)
        b_bg.setAlpha(34)
        p.setBrush(b_bg)
        p.setPen(QPen(QColor(bd_col), 1.0))
        p.drawRect(b_rect)
        p.setFont(f_badge)
        p.setPen(ink)
        p.drawText(b_rect, Qt.AlignCenter, badge_txt)

        p.setFont(self._mk_font(font_fam, max(10, base_pt - 3), bold=False))
        p.setPen(muted)
        p.drawText(QRectF(tx, top_y + 32.0, tw, 22.0), Qt.AlignLeft | Qt.AlignVCenter, "第 1 位簽到  ·  累積 12 場  ·  連續 5 場")
        p.end()


class CheckinManagerDialog(QDialog):
    """直播簽到管理、排行榜、里程碑稱號設定與 OBS 外觀調整視窗（非模態）。"""

    def __init__(self, main_app, engine: CheckinEngine, parent=None):
        super().__init__(parent)
        self.main_app = main_app
        self.engine = engine

        self.setWindowTitle("直播自動簽到系統與排行榜")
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

        self.btn_new_session = QPushButton(" 開啟新場次簽到")
        self.btn_new_session.setIcon(get_duotone_icon("refresh", 13, "blue"))
        self.btn_new_session.setFixedHeight(30)
        self.btn_new_session.setCursor(Qt.PointingHandCursor)
        self.btn_new_session.setToolTip("手動切換為全新簽到場次（連簽紀錄會自動延續計算）")
        self.btn_new_session.clicked.connect(self._on_start_new_session)

        top_bar.addWidget(self.cmb_board_view, 1)
        top_bar.addWidget(self.lbl_session_cnt)
        top_bar.addWidget(self.btn_new_session)
        bv.addLayout(top_bar)

        self.board_table = QTableWidget(0, 6)
        self.board_table.setHorizontalHeaderLabels(["名次", "觀眾名稱", "平台", "累積場次", "連續簽到", "目前稱號"])
        self.board_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.board_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.board_table.verticalHeader().setVisible(False)
        self.board_table.setShowGrid(False)
        self.board_table.setColumnWidth(0, 56)
        self.board_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.board_table.setColumnWidth(2, 78)
        self.board_table.setColumnWidth(3, 84)
        self.board_table.setColumnWidth(4, 96)
        self.board_table.setColumnWidth(5, 130)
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

        lbl_ms_hint = QLabel("當觀眾累積簽到剛好達標時，OBS 簽到浮窗會自動切換為極簡黑金紀念卡片並頒發稱號：")
        lbl_ms_hint.setStyleSheet(f"font-size: 12px; color: {TEXT_MUTED};")
        mv.addWidget(lbl_ms_hint)

        self.ms_table = QTableWidget(0, 2)
        self.ms_table.setHorizontalHeaderLabels(["達成累積場次", "頒發稱號名稱"])
        self.ms_table.verticalHeader().setVisible(False)
        self.ms_table.setColumnWidth(0, 150)
        self.ms_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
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

    def _on_start_new_session(self) -> None:
        self.engine.start_new_session()
        self.refresh_board_table()
        if self.main_app and hasattr(self.main_app, "show_toast"):
            self.main_app.show_toast("已開啟全新簽到場次（觀眾發言將重新計算本場簽到並延續連簽）")

    def refresh_board_table(self) -> None:
        sid = self.engine.active_session_id()
        stitle = self.engine.active_session_title()
        self.lbl_session_info.setText(f"目前場次：{stitle}  （自動記錄觀眾本場首次發言）")
        cnt = self.engine.current_session_count()
        self.lbl_session_cnt.setText(f"本場已簽到 {cnt} 位")

        db = getattr(self.main_app, "audience_db", None)
        if db is None:
            return
        view_mode = str(self.cmb_board_view.currentData() or "session")
        ms = self._cfg().get("milestones")

        if view_mode == "session":
            rows = db.get_session_checkins(sid, milestones=ms)
            self.board_table.setHorizontalHeaderLabels(["順位", "觀眾名稱", "平台", "累積場次", "連續簽到", "稱號"])
        else:
            rows = db.get_checkin_leaderboard(sort_by=view_mode, limit=150, milestones=ms)
            self.board_table.setHorizontalHeaderLabels(["名次", "觀眾名稱", "平台", "累積場次", "連續 / 最高", "目前稱號"])

        self.board_table.setRowCount(len(rows))
        for idx, r in enumerate(rows):
            rk_txt = f"#{r['rank_in_session']}" if view_mode == "session" else f"#{idx + 1}"
            nm = str(r.get("display_name") or "")
            rem = str(r.get("remark") or "").strip()
            nm_disp = f"{nm}  ({rem})" if rem else nm
            plat = str(r.get("platform") or "YouTube")
            tot_txt = f"{int(r.get('total_checkins', 0))} 場"
            if view_mode == "session":
                st_txt = f"連 {int(r.get('streak', 1))} 場"
            else:
                st_txt = f"連 {int(r.get('current_streak', 0))} / 最高 {int(r.get('max_streak', 0))}"
            badge = str(r.get("title_badge") or "-")

            vals = (rk_txt, nm_disp, plat, tot_txt, st_txt, badge)
            for col, text in enumerate(vals):
                it = QTableWidgetItem(text)
                if col in (0, 2, 3, 4):
                    it.setTextAlignment(Qt.AlignCenter)
                from theme import theme_hex
                if col == 0 and idx < 3:
                    it.setData(Qt.UserRole + 99, ACCENT_YELLOW)
                    it.setForeground(QColor(theme_hex(ACCENT_YELLOW)))
                elif col == 5 and badge != "-":
                    it.setData(Qt.UserRole + 99, ACCENT_CYAN)
                    it.setForeground(QColor(theme_hex(ACCENT_CYAN)))
                self.board_table.setItem(idx, col, it)

    def _populate_milestone_table(self, milestones: List[dict]) -> None:
        ordered = sorted(
            [m for m in (milestones or []) if isinstance(m, dict)],
            key=lambda x: int(x.get("count", 0) or 0),
        )
        self.ms_table.setRowCount(len(ordered))
        for i, m in enumerate(ordered):
            it_c = QTableWidgetItem(str(int(m.get("count", 1) or 1)))
            it_c.setTextAlignment(Qt.AlignCenter)
            it_t = QTableWidgetItem(str(m.get("title") or ""))
            self.ms_table.setItem(i, 0, it_c)
            self.ms_table.setItem(i, 1, it_t)

    def _add_milestone_row(self) -> None:
        r = self.ms_table.rowCount()
        self.ms_table.insertRow(r)
        it_c = QTableWidgetItem("20")
        it_c.setTextAlignment(Qt.AlignCenter)
        self.ms_table.setItem(r, 0, it_c)
        self.ms_table.setItem(r, 1, QTableWidgetItem("新稱號"))
        self.ms_table.setCurrentCell(r, 1)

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
            c_it = self.ms_table.item(r, 0)
            t_it = self.ms_table.item(r, 1)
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
            self.main_app.show_toast("已儲存里程碑稱號設定")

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
        for k, btn in getattr(self, "_prev_mode_btns", {}).items():
            if k == kind:
                btn.setStyleSheet(PRIMARY_BTN_STYLE + " QPushButton { padding: 2px 10px; font-size: 11px; }")
            else:
                btn.setStyleSheet("QPushButton { padding: 2px 10px; font-size: 11px; }")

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
