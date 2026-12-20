import copy
import math
import os
import random
import time
from datetime import datetime

from PyQt5.QtCore import QObject, QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QBrush, QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF
from PyQt5.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMenu,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from config import ICON_FILE
from icons import get_duotone_icon, get_duotone_pixmap
from preset_styles import (
    FRAME_STYLE_OPTIONS,
    StylePresetBar,
    attach_frame_style_hover_preview,
    draw_jp_card_frame,
    get_default_preset_data,
    resolve_preset_path,
)
from theme import (
    ACCENT_BLUE,
    ACCENT_CYAN,
    ACCENT_YELLOW,
    AMBER_BTN_STYLE,
    BG_CRUST,
    BORDER_SUBTLE,
    DANGER_BTN_STYLE,
    MAIN_STYLESHEET,
    STOP_BTN_STYLE,
    SUB_TAB_STYLE,
    SUCCESS_BTN_STYLE,
    TEXT_PRIMARY,
    TEXT_SUB,
    make_card_frame,
    remap_stylesheet_for_theme,
)
from utils import format_display_name, get_cached_badge
from widgets_common import LabeledSliderWidget, NoFocusItemDelegate


POLL_BAR_COLORS = [
    ("#c8b9a6", "#5b7fc4"),
    ("#8fd4ae", "#4d9c73"),
    ("#e8cf94", "#b89b52"),
    ("#c7b3eb", "#8b72ba"),
    ("#e89ca3", "#ba656f"),
    ("#92cde6", "#5594b0"),
]


def get_interactive_style(main_app) -> dict:
    """取得互動工具 OBS 視窗的外觀風格設定（首次自動套用內建星夜琉璃預設）。"""
    defaults = get_default_preset_data("interactive_tool")
    if main_app is None or not hasattr(main_app, "get_active_profile"):
        return defaults
    prof = main_app.get_active_profile()
    if not isinstance(prof, dict):
        return defaults
    st = prof.get("interactive_style")
    if not isinstance(st, dict) or not st:
        prof["interactive_style"] = copy.deepcopy(defaults)
        return prof["interactive_style"]
    for k, v in defaults.items():
        st.setdefault(k, copy.deepcopy(v))
    return st


class InteractiveEngine(QObject):
    """抽獎與即時投票共用引擎（接收即時聊天室訊息並同步通知控制面板與 OBS 懸浮視窗）"""

    state_changed = pyqtSignal()
    roll_frame = pyqtSignal()
    winner_announced = pyqtSignal(dict)

    def __init__(self, main_app):
        super().__init__()
        self.main_app = main_app
        self.display_mode = "giveaway"  # "giveaway" | "poll"

        # 抽獎狀態
        self.gw_active = False
        self.gw_title = "觀眾抽獎"
        self.gw_keyword = "!抽"
        self.gw_members_only = False
        self.gw_member_weight = 2
        self.gw_min_attendance = 0
        self.gw_exclude_winners = True
        self.gw_participants: dict = {}  # vkey -> {name, platform, is_member, weight, attendance_pct}
        self.gw_winners: list = []
        self.gw_rolling = False
        self.gw_roll_display_name = ""
        self.gw_last_winner = None
        self.gw_roll_strip: list = []
        self.gw_roll_target_idx: int = 0
        self.gw_roll_pos: float = 0.0
        self.gw_roll_velocity: float = 0.0
        self.gw_roll_progress: float = 0.0
        self._roll_start_t: float = 0.0
        self._roll_duration: float = 3.55
        self._roll_last_idx: int = -1
        self._roll_pool: list = []
        self._roll_final = None
        self._roll_timer = QTimer(self)
        self._roll_timer.setTimerType(Qt.PreciseTimer)
        self._roll_timer.timeout.connect(self._on_roll_tick)

        # 投票狀態
        self.poll_active = False
        self.poll_question = "接下來想看什麼內容？"
        self.poll_options = [
            {"key": "1", "label": "繼續目前進度"},
            {"key": "2", "label": "觀眾互動時間"},
            {"key": "3", "label": "輕鬆雜談"},
        ]
        self.poll_allow_revote = True
        self.poll_member_weight = 1
        self.poll_votes: dict = {}  # vkey -> (opt_idx, weight)

    def _lookup_viewer_meta(self, data: dict):
        plat = data.get("platform", "YouTube")
        vid = str(data.get("viewer_id") or "").strip()
        vkey = f"{plat}_{vid}" if vid else f"{plat}_{data.get('name', '')}"
        is_mem = bool(data.get("is_member", False))
        att_pct = 0
        db = getattr(self.main_app, "audience_db", None)
        if db and vid:
            info = db.get_viewer_chat_card_info(vkey, days=30)
            if info:
                is_mem = bool(is_mem or info.get("is_member", 0))
                att_pct = int(info.get("attendance_pct") or 0)
        return vkey, format_display_name(data.get("name", "Viewer")), plat, is_mem, att_pct

    def process_chat_message(self, data: dict) -> None:
        msg = (data.get("message") or "").strip()
        if not msg:
            return
        changed = False

        # 1. 抽獎收單偵測
        if self.gw_active and not self.gw_rolling:
            kw = self.gw_keyword.strip().lower()
            if (not kw) or (kw in msg.lower()):
                vkey, name, plat, is_mem, att_pct = self._lookup_viewer_meta(data)
                already_won = any(w.get("viewer_key") == vkey for w in self.gw_winners)
                if self.gw_members_only and not is_mem:
                    pass
                elif self.gw_min_attendance > 0 and att_pct < self.gw_min_attendance:
                    pass
                elif self.gw_exclude_winners and already_won:
                    pass
                else:
                    weight = max(1, int(self.gw_member_weight)) if is_mem else 1
                    if vkey not in self.gw_participants or self.gw_participants[vkey]["weight"] != weight:
                        self.gw_participants[vkey] = {
                            "viewer_key": vkey,
                            "name": name,
                            "platform": plat,
                            "is_member": is_mem,
                            "weight": weight,
                            "attendance_pct": att_pct,
                        }
                        changed = True

        # 2. 投票收票偵測
        if self.poll_active and self.poll_options:
            tokens = msg.strip().split()
            first_tok = tokens[0].lstrip("!！#").lower() if tokens else ""
            matched_idx = -1
            for idx, opt in enumerate(self.poll_options):
                ok = str(opt.get("key") or (idx + 1)).strip().lstrip("!！#").lower()
                if first_tok == ok:
                    matched_idx = idx
                    break
            if matched_idx >= 0:
                vkey, _name, _plat, is_mem, _att = self._lookup_viewer_meta(data)
                if self.poll_allow_revote or vkey not in self.poll_votes:
                    w = max(1, int(self.poll_member_weight)) if is_mem else 1
                    old = self.poll_votes.get(vkey)
                    if old != (matched_idx, w):
                        self.poll_votes[vkey] = (matched_idx, w)
                        changed = True

        if changed:
            self.state_changed.emit()

    _TEST_VIEWER_KEYS = {
        "YouTube_yt_t1", "YouTube_yt_t2", "Twitch_tw_t3", "YouTube_yt_t4",
        "YouTube_yt_t5", "YouTube_yt_t6", "Twitch_tw_t7", "YouTube_yt_t8",
    }

    def start_giveaway_roll(self) -> bool:
        if self.gw_rolling:
            return False
        eligible = []
        won_keys = {w.get("viewer_key") for w in self.gw_winners}
        for vkey, p in self.gw_participants.items():
            if self.gw_exclude_winners and vkey in won_keys:
                continue
            eligible.append(p)
        # 若名單全是內建測試名單且已全數抽過，自動重置測試得主紀錄讓使用者切換風格連測不必重填
        if not eligible and self.gw_participants and set(self.gw_participants.keys()).issubset(self._TEST_VIEWER_KEYS):
            self.gw_winners = [w for w in self.gw_winners if w.get("viewer_key") not in self._TEST_VIEWER_KEYS]
            eligible = list(self.gw_participants.values())
        if not eligible:
            return False

        weighted_pool = []
        for p in eligible:
            weighted_pool.extend([p] * max(1, int(p.get("weight", 1))))

        self._roll_pool = eligible
        self._roll_final = random.choice(weighted_pool)

        # 建立 32 格平滑垂直滾輪名單帶（第 28 格鎖定為最終得主，前後鄰居不重複以維持節奏感）
        target_idx = 28
        strip = []
        names_pool = [p["name"] for p in eligible]
        for i in range(target_idx + 4):
            if i == target_idx:
                strip.append(self._roll_final["name"])
            else:
                if len(names_pool) > 1:
                    prev_nm = strip[-1] if strip else ""
                    cands = [nm for nm in names_pool if nm != prev_nm]
                    if i == target_idx - 1:
                        non_win = [nm for nm in cands if nm != self._roll_final["name"]]
                        if non_win:
                            cands = non_win
                    strip.append(random.choice(cands or names_pool))
                else:
                    strip.append(names_pool[0])

        self.gw_roll_strip = strip
        self.gw_roll_target_idx = target_idx
        self.gw_roll_pos = 0.0
        self.gw_roll_velocity = 0.0
        self.gw_roll_progress = 0.0
        self._roll_last_idx = 0
        self.gw_roll_display_name = strip[0]
        self._roll_start_t = time.monotonic()
        # OBS 抽獎滾輪屬於直播主秀演出，不受主控台「介面動畫」開關影響而變成 0.05 秒瞬跳
        self._roll_duration = 3.55
        self.gw_rolling = True
        self.display_mode = "giveaway"
        self._roll_timer.start(16)
        self.state_changed.emit()
        return True

    def _on_roll_tick(self) -> None:
        elapsed = time.monotonic() - self._roll_start_t
        t = min(1.0, max(0.0, elapsed / max(0.05, self._roll_duration)))
        prev_pos = self.gw_roll_pos
        target = float(self.gw_roll_target_idx)

        if t < 1.0:
            # 四次方長尾平滑減速 ＋ 尾段 12% 輕微過衝磁吸鎖定中心
            if t < 0.88:
                u = t / 0.88
                eased = 1.0 - (1.0 - u) ** 3.85
                pos = (target + 0.22) * eased
            else:
                u = (t - 0.88) / 0.12
                settle = 1.0 - (1.0 - u) ** 2.6
                pos = target + 0.22 * (1.0 - settle)

            self.gw_roll_pos = pos
            self.gw_roll_velocity = abs(pos - prev_pos) * 60.0
            self.gw_roll_progress = t
            cur_idx = max(0, min(len(self.gw_roll_strip) - 1, int(round(pos))))
            if cur_idx != self._roll_last_idx:
                self._roll_last_idx = cur_idx
                self.gw_roll_display_name = self.gw_roll_strip[cur_idx]
                self.state_changed.emit()
            self.roll_frame.emit()
        else:
            self._roll_timer.stop()
            self.gw_rolling = False
            self.gw_roll_pos = target
            self.gw_roll_velocity = 0.0
            self.gw_roll_progress = 1.0
            winner = dict(self._roll_final)
            winner["won_at"] = datetime.now().strftime("%H:%M:%S")
            self.gw_last_winner = winner
            self.gw_roll_display_name = winner["name"]
            self.gw_winners.insert(0, winner)
            self.state_changed.emit()
            self.winner_announced.emit(winner)

    def clear_giveaway(self) -> None:
        self._roll_timer.stop()
        self.gw_rolling = False
        self.gw_participants.clear()
        self.gw_winners.clear()
        self.gw_last_winner = None
        self.gw_roll_display_name = ""
        self.state_changed.emit()

    def get_poll_tallies(self):
        counts = [0] * len(self.poll_options)
        for opt_idx, w in self.poll_votes.values():
            if 0 <= opt_idx < len(counts):
                counts[opt_idx] += w
        total = sum(counts)
        return counts, total

    def reset_poll_votes(self) -> None:
        self.poll_votes.clear()
        self.state_changed.emit()

    def inject_test_giveaway_entries(self) -> None:
        samples = [
            ("yt_t1", "星野小晴", "YouTube", True, 92),
            ("yt_t2", "白川悠真", "YouTube", False, 55),
            ("tw_t3", "森田千夏", "Twitch", True, 78),
            ("yt_t4", "霧島凜", "YouTube", False, 64),
            ("yt_t5", "淺倉奏", "YouTube", True, 100),
            ("yt_t6", "藤原柚葉", "YouTube", True, 85),
            ("tw_t7", "水無月朔", "Twitch", False, 48),
            ("yt_t8", "橘花音", "YouTube", True, 96),
        ]
        # 重新注入測試名單時清除舊測試得主，確保可立刻再抽不被不重複中獎擋住
        self.gw_winners = [w for w in self.gw_winners if w.get("viewer_key") not in self._TEST_VIEWER_KEYS]
        for vid, nm, plat, is_mem, att in samples:
            if self.gw_members_only and not is_mem:
                continue
            if self.gw_min_attendance > 0 and att < self.gw_min_attendance:
                continue
            vkey = f"{plat}_{vid}"
            w = max(1, int(self.gw_member_weight)) if is_mem else 1
            self.gw_participants[vkey] = {
                "viewer_key": vkey,
                "name": nm,
                "platform": plat,
                "is_member": is_mem,
                "weight": w,
                "attendance_pct": att,
            }
        self.display_mode = "giveaway"
        self.state_changed.emit()

    def inject_test_poll_votes(self) -> None:
        if not self.poll_options:
            return
        for i in range(12):
            vkey = f"test_voter_{random.randint(1, 9999)}"
            opt_idx = random.randrange(len(self.poll_options))
            w = max(1, int(self.poll_member_weight)) if (i % 3 == 0) else 1
            self.poll_votes[vkey] = (opt_idx, w)
        self.display_mode = "poll"
        self.state_changed.emit()


class OBSInteractiveOverlayWindow(QWidget):
    """OBS 透明互動懸浮視窗（自動渲染進行中的抽獎輪盤或即時投票長條圖）"""

    def __init__(self, main_app, engine: InteractiveEngine):
        super().__init__()
        self.main_app = main_app
        self.engine = engine
        self._drag_pos = None
        self._resizing = False
        self._resize_start = None
        self._orig_size = None

        self.setWindowTitle("OBS 互動抽獎 / 投票懸浮窗")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.resize(440, 310)
        self.setMinimumSize(320, 200)

        self._fx_start_t = 0.0
        self._fx_duration = 2.15
        self._fx_motes = []
        self._fx_timer = QTimer(self)
        self._fx_timer.setTimerType(Qt.PreciseTimer)
        self._fx_timer.setInterval(16)
        self._fx_timer.timeout.connect(self._on_fx_tick)

        self.engine.state_changed.connect(self.update)
        self.engine.roll_frame.connect(self.update)
        self.engine.winner_announced.connect(self._start_winner_fx)

    def _start_winner_fx(self, _winner: dict) -> None:
        self._fx_start_t = time.monotonic()
        self._fx_motes = []
        for _ in range(16):
            self._fx_motes.append(
                {
                    "rx": random.uniform(0.08, 0.92),
                    "ry": random.uniform(0.35, 0.96),
                    "rise": random.uniform(22.0, 56.0),
                    "drift": random.uniform(-10.0, 10.0),
                    "size": random.uniform(1.1, 2.2),
                    "delay": random.uniform(0.0, 0.45),
                    "life": random.uniform(1.1, 1.8),
                }
            )
        if not self._fx_timer.isActive():
            self._fx_timer.start()
        self.update()

    def _on_fx_tick(self) -> None:
        elapsed = time.monotonic() - self._fx_start_t
        if elapsed >= self._fx_duration:
            self._fx_timer.stop()
            self._fx_motes = []
        self.update()

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        act_roll_now = menu.addAction("🎰 立即測試抽獎動畫")
        act_test_gw = menu.addAction("🎁 灌入抽獎測試名單")
        act_test_poll = menu.addAction("📊 灌入投票測試票數")
        menu.addSeparator()
        act_gw = menu.addAction("切換顯示：抽獎面板")
        act_poll = menu.addAction("切換顯示：即時投票")
        menu.addSeparator()
        act_close = menu.addAction("❌ 關閉互動工具視窗")
        chosen = menu.exec_(event.globalPos())
        if chosen == act_roll_now:
            if not self.engine.gw_participants:
                self.engine.inject_test_giveaway_entries()
            self.engine.start_giveaway_roll()
        elif chosen == act_test_gw:
            self.engine.inject_test_giveaway_entries()
        elif chosen == act_test_poll:
            self.engine.inject_test_poll_votes()
        elif chosen == act_gw:
            self.engine.display_mode = "giveaway"
            self.update()
        elif chosen == act_poll:
            self.engine.display_mode = "poll"
            self.update()
        elif chosen == act_close:
            self.close()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            if event.pos().x() >= self.width() - 22 and event.pos().y() >= self.height() - 22:
                self._resizing = True
                self._resize_start = event.globalPos()
                self._orig_size = self.size()
            else:
                self._drag_pos = event.globalPos() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._resizing and self._resize_start is not None:
            diff = event.globalPos() - self._resize_start
            self.resize(max(320, self._orig_size.width() + diff.x()), max(200, self._orig_size.height() + diff.y()))
            self.update()
            event.accept()
        elif self._drag_pos is not None and (event.buttons() & Qt.LeftButton):
            self.move(event.globalPos() - self._drag_pos)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self._drag_pos = None
        self._resizing = False

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        w, h = self.width(), self.height()
        st = get_interactive_style(self.main_app)
        rad = int(st.get("corner_radius", 6))
        f_style = st.get("frame_style", "washi")
        card_rect = QRectF(8, 8, w - 18, h - 18)

        # 依日系風格結構繪製外框（和紙雙線 / 90s 復古視窗 / 原宿漫畫硬影 / 方眼手帳 / 45° 斜切 / 雜誌色脊）
        border_hex = (
            st.get("rolling_border_color", "#c83e37")
            if self.engine.gw_rolling
            else st.get("border_color", "#9c7e4f")
        )
        draw_jp_card_frame(
            painter,
            card_rect,
            frame_style=f_style,
            bg_color=st.get("bg_color", "#f2f1ef"),
            bg_alpha=int(st.get("bg_alpha", 248)),
            border_color=border_hex,
            border_width=0.9,
            corner_radius=float(rad),
            accent_color=st.get("accent_color", "#1f1f23"),
            title_tag=("02. POLL" if self.engine.display_mode == "poll" else "01. GIVEAWAY"),
            compact=False,
        )

        if self.engine.display_mode == "poll":
            self._paint_poll(painter, card_rect, st)
        else:
            self._paint_giveaway(painter, card_rect, st)

        # 右下角內建／自訂裝飾貼紙
        st_path = resolve_preset_path(st.get("sticker_path", ""))
        st_sz = int(st.get("sticker_size", 46))
        if st_path and st_sz > 0 and os.path.exists(st_path):
            pix = get_cached_badge(st_path, st_sz, st_sz)
            if pix and not pix.isNull():
                painter.drawPixmap(int(card_rect.right() - st_sz - 10), int(card_rect.bottom() - st_sz - 10), pix)

        # 右下角微妙縮放提示點
        painter.setPen(QPen(QColor(125, 139, 168, 120), 1.5, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(w - 18, h - 13, w - 13, h - 18)
        painter.drawLine(w - 23, h - 13, w - 13, h - 23)

    def _paint_giveaway(self, painter: QPainter, r: QRectF, st: dict) -> None:
        e = self.engine
        f_style = (st.get("frame_style") or "ed_gallery").strip().lower()
        is_ed = f_style.startswith("ed_")
        pad_l = 32 if f_style == "ed_split" else 24
        pad_r = 24
        top_off = 24
        x, y, rw = r.x() + pad_l, r.y() + top_off, r.width() - pad_l - pad_r
        ff = st.get("font_family") or "源樣明體月 SB"
        title_col = QColor(st.get("title_color", "#18181b"))
        sub_col = QColor(st.get("sub_color", "#7a7772"))
        accent_col = QColor(st.get("accent_color", "#1f1f23"))
        win_border = QColor(st.get("winner_border_color", "#1f1f23"))
        pill_bg = QColor(st.get("pill_bg_color", "#1f1f23"))
        pill_fg = QColor(st.get("pill_fg_color", "#ffffff"))

        status_txt = "抽獎中" if e.gw_rolling else ("收單中" if e.gw_active else "已暫停")

        f_title = QFont(ff, 14, QFont.Normal if is_ed else QFont.Bold)
        if is_ed:
            f_title.setLetterSpacing(QFont.AbsoluteSpacing, 1.5)
        painter.setFont(f_title)
        painter.setPen(title_col)
        painter.drawText(QRectF(x, y, rw - 88, 28), Qt.AlignLeft | Qt.AlignVCenter, e.gw_title or "幸運抽獎")

        pill_r = QRectF(x + rw - 74, y + 4, 74, 20)
        if is_ed:
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(accent_col if (e.gw_active or e.gw_rolling) else sub_col, 0.9))
            painter.drawRect(pill_r)
            painter.setFont(QFont(ff, 8, QFont.Normal))
            painter.setPen(accent_col if (e.gw_active or e.gw_rolling) else sub_col)
            painter.drawText(pill_r, Qt.AlignCenter, status_txt)
        else:
            st_bg = pill_bg if (e.gw_rolling or e.gw_active) else QColor(accent_col.red(), accent_col.green(), accent_col.blue(), 190)
            st_fg = pill_fg if (e.gw_rolling or e.gw_active) else sub_col
            painter.setBrush(st_bg)
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(pill_r, 10, 10)
            painter.setFont(QFont(ff, 9, QFont.Bold))
            painter.setPen(st_fg)
            painter.drawText(pill_r, Qt.AlignCenter, status_txt)

        # 參加方式與人數
        y += 30
        kw_hint = f"聊天室輸入「{e.gw_keyword}」即可參加" if e.gw_keyword.strip() else "聊天室任意發言即可參加"
        extra = []
        if e.gw_members_only:
            extra.append("限會員")
        elif e.gw_member_weight > 1:
            extra.append(f"會員×{e.gw_member_weight}")
        if e.gw_min_attendance > 0:
            extra.append(f"看台≥{e.gw_min_attendance}%")
        sub_txt = kw_hint + (f"  ·  {' / '.join(extra)}" if extra else "")
        painter.setFont(QFont(ff, 9))
        painter.setPen(sub_col)
        painter.drawText(QRectF(x, y, rw, 20), Qt.AlignLeft | Qt.AlignVCenter, sub_txt)

        # 中央開獎舞台框（藝廊風＝0px 俐落建築框＋自動對比字色）
        y += 28
        stage_h = max(72, r.bottom() - y - 42)
        stage_r = QRectF(x, y, rw, stage_h)
        st_bg_c = QColor(st.get("stage_bg_color", "#222428"))
        stage_is_dark = (st_bg_c.red() * 0.299 + st_bg_c.green() * 0.587 + st_bg_c.blue() * 0.114) < 120
        stage_title_col = QColor("#f2f1ef") if stage_is_dark else QColor("#18181b")
        stage_sub_col = QColor("#b5b2ac") if stage_is_dark else sub_col

        if is_ed:
            painter.setBrush(st_bg_c)
            bd_st = QColor(st.get("stage_border_color", "#c2bfba"))
            painter.setPen(QPen(bd_st, 0.9))
            painter.drawRect(stage_r)
        else:
            st_bg_c.setAlpha(242)
            st_rad = max(10, int(st.get("corner_radius", 22)) - 6)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(12, 10, 28, 45))
            painter.drawRoundedRect(stage_r.translated(0, 3), st_rad, st_rad)
            painter.setBrush(st_bg_c)
            bd_st = QColor(st.get("stage_border_color", "#e4e1fb"))
            bd_st.setAlpha(155 if (e.gw_last_winner and not e.gw_rolling) else 95)
            painter.setPen(QPen(bd_st, 1.1))
            painter.drawRoundedRect(stage_r, st_rad, st_rad)

        if e.gw_rolling:
            # 60 FPS 3D 垂直減速滾輪（景深縮放淡出＋高速動態殘影＋中心對焦細線與指針＋上下漸層遮罩）
            painter.save()
            clip_p = QPainterPath()
            clip_p.addRect(stage_r.adjusted(1, 1, -1, -1))
            painter.setClipPath(clip_p)

            cy = stage_r.center().y()
            band_h = min(38.0, stage_h * 0.44)
            band_top = cy - band_h * 0.5
            band_bot = cy + band_h * 0.5

            # 中心對焦微光帶 ＋ 上下 0.8px 精密細線
            hi_c = QColor(stage_title_col)
            hi_c.setAlpha(15)
            painter.fillRect(QRectF(stage_r.left() + 12, band_top, stage_r.width() - 24, band_h), hi_c)

            rail_c = QColor(stage_title_col)
            rail_c.setAlpha(95)
            painter.setPen(QPen(rail_c, 0.8))
            painter.drawLine(QPointF(stage_r.left() + 16, band_top), QPointF(stage_r.right() - 16, band_top))
            painter.drawLine(QPointF(stage_r.left() + 16, band_bot), QPointF(stage_r.right() - 16, band_bot))

            # 左右精密三角形指針（▸  ◂）
            ptr_c = QColor(stage_title_col)
            ptr_c.setAlpha(195)
            painter.setPen(Qt.NoPen)
            painter.setBrush(ptr_c)
            lx = stage_r.left() + 12.0
            rx = stage_r.right() - 12.0
            painter.drawPolygon(QPolygonF([QPointF(lx, cy - 4.0), QPointF(lx + 5.5, cy), QPointF(lx, cy + 4.0)]))
            painter.drawPolygon(QPolygonF([QPointF(rx, cy - 4.0), QPointF(rx - 5.5, cy), QPointF(rx, cy + 4.0)]))

            # 繪製可見滾輪格位（平滑浮點捲動＋圓筒透視淡出）
            strip = e.gw_roll_strip or [e.gw_roll_display_name or "..."]
            pos = float(e.gw_roll_pos)
            vel = float(e.gw_roll_velocity)
            row_h = max(30.0, band_h * 0.94)
            center_i = int(math.floor(pos))
            half_span = max(24.0, stage_h * 0.54)

            for slot_i in range(center_i - 2, center_i + 4):
                if not (0 <= slot_i < len(strip)):
                    continue
                dy = (slot_i - pos) * row_h
                dist = abs(dy) / half_span
                if dist >= 1.05:
                    continue
                item_y = cy + dy
                alpha = max(0.0, min(1.0, (1.0 - min(1.0, dist)) ** 1.55))
                sc = 1.0 - 0.22 * min(1.0, dist)
                is_center = abs(dy) < row_h * 0.36
                f_sz = 19 if is_center else 16
                rf = QFont(ff, f_sz, QFont.Normal if is_ed else QFont.Bold)
                if is_ed:
                    rf.setLetterSpacing(QFont.AbsoluteSpacing, 2.0 if is_center else 1.2)
                painter.setFont(rf)

                # 高速捲動時加上細緻垂直殘影（模擬真實光學動態模糊）
                if vel > 8.5 and alpha > 0.15:
                    blur_off = min(7.0, vel * 0.18)
                    gc = QColor(stage_title_col)
                    gc.setAlpha(int(255 * alpha * 0.20))
                    painter.setPen(gc)
                    for bdy in (-blur_off, blur_off):
                        painter.drawText(
                            QRectF(stage_r.left() + 26, item_y + bdy - row_h * 0.5, stage_r.width() - 52, row_h),
                            Qt.AlignCenter,
                            strip[slot_i],
                        )

                painter.save()
                painter.translate(stage_r.center().x(), item_y)
                painter.scale(sc, sc)
                tc = QColor(stage_title_col)
                tc.setAlpha(int(255 * alpha))
                painter.setPen(tc)
                painter.drawText(
                    QRectF(-stage_r.width() * 0.44, -row_h * 0.5, stage_r.width() * 0.88, row_h),
                    Qt.AlignCenter,
                    strip[slot_i],
                )
                painter.restore()

            # 上下柔霧滾筒邊緣漸層遮罩（營造立體滾筒進出深度）
            fade_h = min(24.0, stage_h * 0.28)
            for is_top in (True, False):
                if is_top:
                    fg = QLinearGradient(0, stage_r.top(), 0, stage_r.top() + fade_h)
                    fg.setColorAt(0.0, QColor(st_bg_c.red(), st_bg_c.green(), st_bg_c.blue(), 245))
                    fg.setColorAt(1.0, QColor(st_bg_c.red(), st_bg_c.green(), st_bg_c.blue(), 0))
                    painter.fillRect(QRectF(stage_r.left(), stage_r.top(), stage_r.width(), fade_h), QBrush(fg))
                else:
                    fg = QLinearGradient(0, stage_r.bottom() - fade_h, 0, stage_r.bottom())
                    fg.setColorAt(0.0, QColor(st_bg_c.red(), st_bg_c.green(), st_bg_c.blue(), 0))
                    fg.setColorAt(1.0, QColor(st_bg_c.red(), st_bg_c.green(), st_bg_c.blue(), 245))
                    painter.fillRect(QRectF(stage_r.left(), stage_r.bottom() - fade_h, stage_r.width(), fade_h), QBrush(fg))

            # 底部極細 2px 減速進度線
            prog_w = (stage_r.width() - 2.0) * max(0.0, min(1.0, float(e.gw_roll_progress)))
            pc = QColor(stage_title_col)
            pc.setAlpha(150)
            painter.fillRect(QRectF(stage_r.left() + 1.0, stage_r.bottom() - 2.5, prog_w, 2.0), pc)
            painter.restore()
        elif e.gw_last_winner:
            # 電影字幕卡風格揭曉動畫：水平細線展開 ＋ 四角鎖定框收束 ＋ 單道柔光掃過 ＋ 微細浮塵
            fx_elapsed = (time.monotonic() - self._fx_start_t) if self._fx_timer.isActive() else 9.9
            cx = stage_r.center().x()
            cy = stage_r.center().y()

            painter.save()
            clip_p = QPainterPath()
            clip_p.addRect(stage_r.adjusted(1, 1, -1, -1))
            painter.setClipPath(clip_p)

            # 1. 單道斜向絲綢柔光掃過（0.04s -> 0.82s）
            if 0.04 <= fx_elapsed <= 0.85:
                sp = (fx_elapsed - 0.04) / 0.81
                se = 1.0 - (1.0 - sp) ** 2.4
                sx = stage_r.left() - stage_r.width() * 0.35 + stage_r.width() * 1.70 * se
                sw = max(48.0, stage_r.width() * 0.24)
                sheen = QLinearGradient(sx - sw, stage_r.top(), sx + sw, stage_r.bottom())
                sheen_a = int(52 * math.sin(sp * math.pi))
                sc_hi = QColor(stage_title_col)
                sheen.setColorAt(0.0, QColor(sc_hi.red(), sc_hi.green(), sc_hi.blue(), 0))
                sheen.setColorAt(0.5, QColor(sc_hi.red(), sc_hi.green(), sc_hi.blue(), sheen_a))
                sheen.setColorAt(1.0, QColor(sc_hi.red(), sc_hi.green(), sc_hi.blue(), 0))
                painter.fillRect(stage_r, QBrush(sheen))

            # 2. 微細浮塵粒子（1.1~2.2px 極致克制的靜謐星塵緩慢上浮）
            if 0.0 <= fx_elapsed < self._fx_duration and self._fx_motes:
                painter.setPen(Qt.NoPen)
                for m in self._fx_motes:
                    mp = (fx_elapsed - m["delay"]) / m["life"]
                    if 0.0 < mp < 1.0:
                        me = 1.0 - (1.0 - mp) ** 2.0
                        mx = stage_r.left() + stage_r.width() * m["rx"] + m["drift"] * me
                        my = stage_r.top() + stage_r.height() * m["ry"] - m["rise"] * me
                        ma = int(165 * math.sin(mp * math.pi))
                        mc = QColor(stage_title_col)
                        mc.setAlpha(ma)
                        painter.setBrush(mc)
                        painter.drawEllipse(QPointF(mx, my), m["size"], m["size"])

            # 3. 水平雙細線由中央向外優雅展開（0.0 -> 0.48s，結束後留駐極淡線條維持高級框感）
            line_t = min(1.0, max(0.0, fx_elapsed / 0.48))
            line_e = 1.0 - (1.0 - line_t) ** 3.0
            half_lw = stage_r.width() * 0.36 * line_e
            if half_lw > 2.0:
                line_a = 140 if fx_elapsed < 1.2 else 75
                lc = QColor(stage_title_col)
                lc.setAlpha(line_a)
                painter.setPen(QPen(lc, 0.85))
                ly_top = cy - 23.0
                ly_bot = cy + 25.0
                painter.drawLine(QPointF(cx - half_lw, ly_top), QPointF(cx + half_lw, ly_top))
                painter.drawLine(QPointF(cx - half_lw, ly_bot), QPointF(cx + half_lw, ly_bot))

            # 4. 四角精密鎖定框由外向內輕收鎖定（0.0 -> 0.38s）
            brk_t = min(1.0, max(0.0, fx_elapsed / 0.38))
            brk_e = 1.0 - (1.0 - brk_t) ** 3.2
            extra_pad = 14.0 * (1.0 - brk_e)
            box_w = min(stage_r.width() - 28.0, max(160.0, stage_r.width() * 0.72))
            box_h = min(stage_r.height() - 18.0, 56.0)
            bx0 = cx - box_w * 0.5 - extra_pad
            bx1 = cx + box_w * 0.5 + extra_pad
            by0 = cy - box_h * 0.5 - extra_pad * 0.45 + 1.0
            by1 = cy + box_h * 0.5 + extra_pad * 0.45 + 1.0
            tk = 8.0
            bc = QColor(stage_title_col)
            bc.setAlpha(int((185 if fx_elapsed < 1.0 else 105) * min(1.0, brk_t * 2.2 + 0.3)))
            painter.setPen(QPen(bc, 1.0))
            for kx, ky, dx, dy in (
                (bx0, by0, tk, tk),
                (bx1, by0, -tk, tk),
                (bx0, by1, tk, -tk),
                (bx1, by1, -tk, -tk),
            ):
                painter.drawLine(QPointF(kx, ky), QPointF(kx + dx, ky))
                painter.drawLine(QPointF(kx, ky), QPointF(kx, ky + dy))

            # 5. 微標 SELECTED · WINNER 字距呼吸收束進場
            cap_t = min(1.0, max(0.0, fx_elapsed / 0.45))
            cap_e = 1.0 - (1.0 - cap_t) ** 3.0
            wf = QFont("Arial", 7, QFont.Normal)
            wf.setLetterSpacing(QFont.AbsoluteSpacing, 4.6 - 2.2 * cap_e)
            painter.setFont(wf if is_ed else QFont(ff, 9, QFont.Bold))
            wc = QColor(stage_sub_col if is_ed else win_border)
            wc.setAlpha(int(230 * (0.25 + 0.75 * cap_e)))
            painter.setPen(wc)
            painter.drawText(QRectF(x, stage_r.top() + 7, rw, 16), Qt.AlignCenter, "SELECTED  ·  WINNER" if is_ed else "恭喜中獎得主")

            # 6. 得主名字光學定焦進場（柔和 0.94 → 1.00，不廉價彈跳）
            name_t = min(1.0, max(0.0, fx_elapsed / 0.34))
            name_e = 1.0 - (1.0 - name_t) ** 3.0
            name_rect = QRectF(x + 14, cy - 20, rw - 28, 42)
            painter.save()
            sc_n = 0.94 + 0.06 * name_e
            painter.translate(name_rect.center())
            painter.scale(sc_n, sc_n)
            painter.translate(-name_rect.center())
            nf = QFont(ff, 20, QFont.Normal if is_ed else QFont.Bold)
            if is_ed:
                nf.setLetterSpacing(QFont.AbsoluteSpacing, 2.6)
            painter.setFont(nf)
            nc = QColor(stage_title_col)
            nc.setAlpha(int(255 * (0.45 + 0.55 * name_e)))
            painter.setPen(nc)
            painter.drawText(name_rect, Qt.AlignCenter, e.gw_last_winner["name"])
            painter.restore()
            painter.restore()
        else:
            painter.setFont(QFont(ff, 11))
            painter.setPen(stage_sub_col)
            painter.drawText(stage_r, Qt.AlignCenter, "等待參加者加入抽獎池...")

        # 底部統計列
        foot_y = r.bottom() - 32
        total_p = len(e.gw_participants)
        total_tickets = sum(int(p.get("weight", 1)) for p in e.gw_participants.values())
        painter.setFont(QFont(ff, 9, QFont.Normal))
        painter.setPen(sub_col)
        painter.drawText(
            QRectF(x, foot_y, rw, 20),
            Qt.AlignLeft | Qt.AlignVCenter,
            f"PARTICIPANTS  {total_p}  ·  TICKETS  {total_tickets}" if is_ed else f"目前已參加：{total_p} 人（總權重籤數：{total_tickets}）",
        )

    def _paint_poll(self, painter: QPainter, r: QRectF, st: dict) -> None:
        e = self.engine
        f_style = (st.get("frame_style") or "ed_gallery").strip().lower()
        is_ed = f_style.startswith("ed_")
        pad_l = 32 if f_style == "ed_split" else 24
        pad_r = 24
        top_off = 24
        x, y, rw = r.x() + pad_l, r.y() + top_off, r.width() - pad_l - pad_r
        ff = st.get("font_family") or "源樣明體月 SB"
        title_col = QColor(st.get("title_color", "#18181b"))
        sub_col = QColor(st.get("sub_color", "#7a7772"))
        accent_col = QColor(st.get("accent_color", "#1f1f23"))
        bar_palette = st.get("poll_bar_colors") or POLL_BAR_COLORS
        bg_c = QColor(st.get("bg_color", "#f2f1ef"))
        bg_is_dark = (bg_c.red() * 0.299 + bg_c.green() * 0.587 + bg_c.blue() * 0.114) < 120
        counts, total = e.get_poll_tallies()

        f_title = QFont(ff, 13, QFont.Normal if is_ed else QFont.Bold)
        if is_ed:
            f_title.setLetterSpacing(QFont.AbsoluteSpacing, 1.2)
        painter.setFont(f_title)
        painter.setPen(title_col)
        painter.drawText(QRectF(x, y, rw - 82, 26), Qt.AlignLeft | Qt.AlignVCenter, e.poll_question or "聊天室投票")

        pill_r = QRectF(x + rw - 68, y + 3, 68, 20)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(accent_col if e.poll_active else sub_col, 0.9))
        painter.drawRect(pill_r)
        painter.setFont(QFont(ff, 8, QFont.Normal))
        painter.setPen(accent_col if e.poll_active else sub_col)
        painter.drawText(pill_r, Qt.AlignCenter, "投票中" if e.poll_active else "已結束")

        y += 34
        n_opts = max(1, len(e.poll_options))
        avail_h = max(76, r.bottom() - y - 34)
        row_h = min(44, avail_h / n_opts)
        track_col = QColor(255, 255, 255, 34) if bg_is_dark else QColor(24, 24, 27, 24)

        for idx, opt in enumerate(e.poll_options):
            cnt = counts[idx] if idx < len(counts) else 0
            pct = (cnt / total * 100.0) if total > 0 else 0.0
            key_s = opt.get("key") or str(idx + 1)
            lbl_s = opt.get("label") or f"選項 {idx + 1}"

            ry = y + idx * row_h
            painter.setFont(QFont(ff, 10, QFont.Normal if is_ed else QFont.Bold))
            painter.setPen(title_col)
            painter.drawText(QRectF(x, ry, rw - 95, 20), Qt.AlignLeft | Qt.AlignVCenter, f"0{key_s}  {lbl_s}" if is_ed else f"[{key_s}]  {lbl_s}")
            painter.setPen(sub_col)
            painter.drawText(QRectF(x + rw - 95, ry, 95, 20), Qt.AlignRight | Qt.AlignVCenter, f"{pct:.0f}%  ({cnt})")

            bar_h = 4.0 if is_ed else 10.0
            bar_r = QRectF(x, ry + 23, rw, bar_h)
            painter.setPen(Qt.NoPen)
            painter.setBrush(track_col)
            if is_ed:
                painter.drawRect(bar_r)
            else:
                painter.drawRoundedRect(bar_r, 5, 5)
            if pct > 0:
                fill_w = max(4.0, rw * (pct / 100.0))
                pair = bar_palette[idx % len(bar_palette)]
                c1, c2 = pair[0], pair[1]
                grad = QLinearGradient(x, ry + 23, x + fill_w, ry + 23)
                grad.setColorAt(0.0, QColor(c1))
                grad.setColorAt(1.0, QColor(c2))
                painter.setBrush(grad)
                if is_ed:
                    painter.drawRect(QRectF(x, ry + 23, fill_w, bar_h))
                else:
                    painter.drawRoundedRect(QRectF(x, ry + 23, fill_w, bar_h), 5, 5)

        foot_y = r.bottom() - 30
        painter.setFont(QFont(ff, 9, QFont.Normal))
        painter.setPen(sub_col)
        painter.drawText(
            QRectF(x, foot_y, rw, 20),
            Qt.AlignLeft | Qt.AlignVCenter,
            f"輸入選項編號（如 1 / 2）即可投票  ·  總票數：{total}",
        )

    def closeEvent(self, event) -> None:
        self._fx_timer.stop()
        if hasattr(self.main_app, "on_interactive_obs_closed"):
            self.main_app.on_interactive_obs_closed()
        event.accept()


class InteractiveToolDialog(QWidget):
    """聊天室抽獎與即時投票工作室控制面板"""

    def __init__(self, main_app, engine: InteractiveEngine):
        super().__init__()
        self.main_app = main_app
        self.engine = engine

        self.setWindowTitle("聊天室抽獎與投票工作室 (Giveaway & Poll Studio)")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.resize(860, 680)
        self.setStyleSheet(MAIN_STYLESHEET + SUB_TAB_STYLE)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 16)
        root.setSpacing(12)

        # 頂部工具列
        top_card = make_card_frame()
        th = QHBoxLayout(top_card)
        th.setContentsMargins(14, 10, 14, 10)
        th.setSpacing(10)
        ico = QLabel()
        ico.setPixmap(get_duotone_pixmap("sparkle", 20, "amber"))
        lbl_h = QLabel("聊天室抽獎 & 即時投票")
        lbl_h.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {TEXT_PRIMARY};")
        lbl_sub = QLabel("支援會員加權 · 看台率門檻 · OBS 透明互動視窗")
        lbl_sub.setStyleSheet(f"font-size: 11px; color: {TEXT_SUB};")
        hv = QVBoxLayout()
        hv.setSpacing(1)
        hv.addWidget(lbl_h)
        hv.addWidget(lbl_sub)

        self.btn_toggle_obs = QPushButton(" 開啟 OBS 互動視窗")
        self.btn_toggle_obs.setIcon(get_duotone_icon("play", 15, "amber"))
        self.btn_toggle_obs.setIconSize(QSize(15, 15))
        self.btn_toggle_obs.setFixedHeight(34)
        self.btn_toggle_obs.setStyleSheet(AMBER_BTN_STYLE)
        self.btn_toggle_obs.clicked.connect(self.main_app.toggle_interactive_obs)

        th.addWidget(ico)
        th.addLayout(hv)
        th.addStretch()
        th.addWidget(self.btn_toggle_obs)
        root.addWidget(top_card)

        self._style_loading = False
        self.preset_bar = StylePresetBar(
            self.main_app,
            "interactive_tool",
            self._capture_style_preset,
            self._apply_style_preset,
        )
        root.addWidget(self.preset_bar)

        self.tabs = QTabWidget()
        self.tabs.setIconSize(QSize(15, 15))
        self.tabs.currentChanged.connect(self._on_tab_changed)

        # ==========================
        # Tab 1: 聊天室抽獎
        # ==========================
        tab_gw = QWidget()
        gw_v = QVBoxLayout(tab_gw)
        gw_v.setContentsMargins(4, 10, 4, 6)
        gw_v.setSpacing(12)

        cfg_card = make_card_frame()
        cv = QVBoxLayout(cfg_card)
        cv.setContentsMargins(14, 12, 14, 12)
        cv.setSpacing(10)

        r1 = QHBoxLayout()
        r1.setSpacing(8)
        r1.addWidget(QLabel("活動標題："))
        self.edit_gw_title = QLineEdit(engine.gw_title)
        self.edit_gw_title.setFixedHeight(32)
        self.edit_gw_title.textChanged.connect(self._sync_gw_settings)
        r1.addWidget(self.edit_gw_title, 2)

        r1.addWidget(QLabel("參加關鍵字："))
        self.edit_gw_kw = QLineEdit(engine.gw_keyword)
        self.edit_gw_kw.setPlaceholderText("留空 = 任意發言參加")
        self.edit_gw_kw.setFixedHeight(32)
        self.edit_gw_kw.textChanged.connect(self._sync_gw_settings)
        r1.addWidget(self.edit_gw_kw, 1)
        cv.addLayout(r1)

        r2 = QHBoxLayout()
        r2.setSpacing(12)
        self.chk_gw_mem_only = QCheckBox("僅限頻道會員參加")
        self.chk_gw_mem_only.setChecked(engine.gw_members_only)
        self.chk_gw_mem_only.stateChanged.connect(self._sync_gw_settings)

        r2.addWidget(self.chk_gw_mem_only)
        r2.addWidget(QLabel("會員權重："))
        self.combo_gw_weight = QComboBox()
        for wv in (1, 2, 3, 5):
            self.combo_gw_weight.addItem(f"{wv}x", wv)
        wi = self.combo_gw_weight.findData(engine.gw_member_weight)
        self.combo_gw_weight.setCurrentIndex(wi if wi >= 0 else 1)
        self.combo_gw_weight.setFixedSize(72, 30)
        self.combo_gw_weight.currentIndexChanged.connect(self._sync_gw_settings)
        r2.addWidget(self.combo_gw_weight)

        r2.addWidget(QLabel("最低30天看台率："))
        self.spin_gw_att = QSpinBox()
        self.spin_gw_att.setRange(0, 100)
        self.spin_gw_att.setSuffix("%")
        self.spin_gw_att.setValue(engine.gw_min_attendance)
        self.spin_gw_att.setFixedSize(82, 30)
        self.spin_gw_att.valueChanged.connect(self._sync_gw_settings)
        r2.addWidget(self.spin_gw_att)

        self.chk_gw_no_dup = QCheckBox("不重複中獎")
        self.chk_gw_no_dup.setChecked(engine.gw_exclude_winners)
        self.chk_gw_no_dup.stateChanged.connect(self._sync_gw_settings)
        r2.addWidget(self.chk_gw_no_dup)
        r2.addStretch()
        cv.addLayout(r2)

        act_h = QHBoxLayout()
        act_h.setSpacing(8)
        self.btn_gw_toggle = QPushButton(" 開始收單")
        self.btn_gw_toggle.setIcon(get_duotone_icon("play", 15, "green"))
        self.btn_gw_toggle.setFixedHeight(36)
        self.btn_gw_toggle.setStyleSheet(SUCCESS_BTN_STYLE)
        self.btn_gw_toggle.clicked.connect(self._toggle_gw_active)

        self.btn_gw_draw = QPushButton(" 抽出幸運兒")
        self.btn_gw_draw.setIcon(get_duotone_icon("sparkle", 15, "amber"))
        self.btn_gw_draw.setFixedHeight(36)
        self.btn_gw_draw.setStyleSheet(AMBER_BTN_STYLE)
        self.btn_gw_draw.clicked.connect(self._draw_winner)

        btn_gw_test = QPushButton(" 注入測試名單")
        btn_gw_test.setIcon(get_duotone_icon("plus", 14, "blue"))
        btn_gw_test.setFixedHeight(36)
        btn_gw_test.clicked.connect(self.engine.inject_test_giveaway_entries)

        btn_gw_clear = QPushButton(" 清空")
        btn_gw_clear.setIcon(get_duotone_icon("trash", 14, "rose"))
        btn_gw_clear.setFixedHeight(36)
        btn_gw_clear.setStyleSheet(DANGER_BTN_STYLE)
        btn_gw_clear.clicked.connect(self.engine.clear_giveaway)

        act_h.addWidget(self.btn_gw_toggle, 2)
        act_h.addWidget(self.btn_gw_draw, 2)
        act_h.addWidget(btn_gw_test, 1)
        act_h.addWidget(btn_gw_clear)
        cv.addLayout(act_h)
        gw_v.addWidget(cfg_card)

        # 中獎結果 + 參與名單與得主紀錄
        self.lbl_gw_banner = QLabel("尚未開獎 — 點擊「開始收單」後讓聊天室輸入關鍵字即可加入")
        self.lbl_gw_banner.setAlignment(Qt.AlignCenter)
        self.lbl_gw_banner.setFixedHeight(44)
        self.lbl_gw_banner.setStyleSheet(
            f"background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; "
            f"color: {ACCENT_YELLOW}; font-size: 15px; font-weight: bold;"
        )
        gw_v.addWidget(self.lbl_gw_banner)

        lists_h = QHBoxLayout()
        lists_h.setSpacing(12)

        p_card = make_card_frame()
        pv = QVBoxLayout(p_card)
        pv.setContentsMargins(12, 10, 12, 10)
        self.lbl_gw_pool = QLabel("參與名單 (0 人)")
        self.lbl_gw_pool.setStyleSheet(f"color: {ACCENT_BLUE}; font-weight: bold; font-size: 13px;")
        self.list_gw_pool = QListWidget()
        self.list_gw_pool.setItemDelegate(NoFocusItemDelegate(self.list_gw_pool))
        self.list_gw_pool.setFocusPolicy(Qt.NoFocus)
        pv.addWidget(self.lbl_gw_pool)
        pv.addWidget(self.list_gw_pool, 1)

        w_card = make_card_frame()
        wv = QVBoxLayout(w_card)
        wv.setContentsMargins(12, 10, 12, 10)
        self.lbl_gw_winners = QLabel("中獎紀錄 (0 位)")
        self.lbl_gw_winners.setStyleSheet(f"color: {ACCENT_YELLOW}; font-weight: bold; font-size: 13px;")
        self.list_gw_winners = QListWidget()
        self.list_gw_winners.setItemDelegate(NoFocusItemDelegate(self.list_gw_winners))
        self.list_gw_winners.setFocusPolicy(Qt.NoFocus)
        wv.addWidget(self.lbl_gw_winners)
        wv.addWidget(self.list_gw_winners, 1)

        lists_h.addWidget(p_card, 3)
        lists_h.addWidget(w_card, 2)
        gw_v.addLayout(lists_h, 1)

        # ==========================
        # Tab 2: 即時投票
        # ==========================
        tab_poll = QWidget()
        pl_v = QVBoxLayout(tab_poll)
        pl_v.setContentsMargins(4, 10, 4, 6)
        pl_v.setSpacing(12)

        pcfg_card = make_card_frame()
        pcv = QVBoxLayout(pcfg_card)
        pcv.setContentsMargins(14, 12, 14, 12)
        pcv.setSpacing(10)

        pq_h = QHBoxLayout()
        pq_h.setSpacing(8)
        pq_h.addWidget(QLabel("投票主題："))
        self.edit_poll_q = QLineEdit(engine.poll_question)
        self.edit_poll_q.setFixedHeight(32)
        self.edit_poll_q.textChanged.connect(self._sync_poll_settings)
        pq_h.addWidget(self.edit_poll_q, 1)

        self.chk_poll_revote = QCheckBox("允許改票")
        self.chk_poll_revote.setChecked(engine.poll_allow_revote)
        self.chk_poll_revote.stateChanged.connect(self._sync_poll_settings)
        pq_h.addWidget(self.chk_poll_revote)

        pq_h.addWidget(QLabel("會員權重："))
        self.combo_poll_w = QComboBox()
        for wv in (1, 2, 3):
            self.combo_poll_w.addItem(f"{wv}x", wv)
        pwi = self.combo_poll_w.findData(engine.poll_member_weight)
        self.combo_poll_w.setCurrentIndex(pwi if pwi >= 0 else 0)
        self.combo_poll_w.setFixedSize(68, 30)
        self.combo_poll_w.currentIndexChanged.connect(self._sync_poll_settings)
        pq_h.addWidget(self.combo_poll_w)
        pcv.addLayout(pq_h)

        # 選項輸入列 (支援 2 ~ 6 個選項)
        self.poll_opt_inputs = []
        for idx in range(6):
            oh = QHBoxLayout()
            oh.setSpacing(8)
            k_lbl = QLabel(f"指令 {idx + 1}")
            k_lbl.setFixedWidth(52)
            k_lbl.setStyleSheet(f"color: {ACCENT_CYAN}; font-weight: bold; font-size: 12px;")
            inp = QLineEdit()
            inp.setFixedHeight(30)
            inp.setPlaceholderText(f"選項 {idx + 1}（留空則不顯示此選項）")
            if idx < len(engine.poll_options):
                inp.setText(engine.poll_options[idx].get("label", ""))
            inp.textChanged.connect(self._sync_poll_settings)
            self.poll_opt_inputs.append(inp)
            oh.addWidget(k_lbl)
            oh.addWidget(inp, 1)
            pcv.addLayout(oh)

        pact_h = QHBoxLayout()
        pact_h.setSpacing(8)
        self.btn_poll_toggle = QPushButton(" 開始投票")
        self.btn_poll_toggle.setIcon(get_duotone_icon("play", 15, "green"))
        self.btn_poll_toggle.setFixedHeight(36)
        self.btn_poll_toggle.setStyleSheet(SUCCESS_BTN_STYLE)
        self.btn_poll_toggle.clicked.connect(self._toggle_poll_active)

        btn_poll_test = QPushButton(" 注入測試票")
        btn_poll_test.setIcon(get_duotone_icon("plus", 14, "blue"))
        btn_poll_test.setFixedHeight(36)
        btn_poll_test.clicked.connect(self.engine.inject_test_poll_votes)

        btn_poll_reset = QPushButton(" 重置票數")
        btn_poll_reset.setIcon(get_duotone_icon("trash", 14, "rose"))
        btn_poll_reset.setFixedHeight(36)
        btn_poll_reset.setStyleSheet(DANGER_BTN_STYLE)
        btn_poll_reset.clicked.connect(self.engine.reset_poll_votes)

        pact_h.addWidget(self.btn_poll_toggle, 2)
        pact_h.addWidget(btn_poll_test, 1)
        pact_h.addWidget(btn_poll_reset)
        pcv.addLayout(pact_h)
        pl_v.addWidget(pcfg_card)

        self.lbl_poll_summary = QLabel("目前票數：0 票")
        self.lbl_poll_summary.setStyleSheet(
            f"background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; "
            f"padding: 12px; color: {TEXT_PRIMARY}; font-size: 13px;"
        )
        self.lbl_poll_summary.setWordWrap(True)
        pl_v.addWidget(self.lbl_poll_summary, 1)

        # ==========================
        # Tab 3: 視窗外觀自訂（支援貼紙與自訂風格存檔）
        # ==========================
        tab_style = QWidget()
        st_v = QVBoxLayout(tab_style)
        st_v.setContentsMargins(4, 10, 4, 6)
        st_v.setSpacing(12)

        st_card = make_card_frame()
        scv = QVBoxLayout(st_card)
        scv.setContentsMargins(14, 12, 14, 12)
        scv.setSpacing(10)

        lbl_st_hdr = QLabel("🎨 自訂 OBS 互動視窗配色與貼紙（調完後可按上方「另存風格」收藏）")
        lbl_st_hdr.setStyleSheet(f"font-size: 12px; font-weight: bold; color: {ACCENT_CYAN};")
        scv.addWidget(lbl_st_hdr)

        col_row = QHBoxLayout()
        col_row.setSpacing(8)
        self._color_btns = {}
        for key, label in (
            ("bg_color", "底卡背景"),
            ("border_color", "外框線色"),
            ("stage_bg_color", "開獎框底"),
            ("title_color", "標題文字"),
            ("accent_color", "強調重點色"),
            ("winner_border_color", "中獎金框"),
        ):
            btn = QPushButton(label)
            btn.setFixedHeight(32)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _chk=False, k=key: self._pick_style_color(k))
            self._color_btns[key] = btn
            col_row.addWidget(btn, 1)
        scv.addLayout(col_row)

        sl_row = QHBoxLayout()
        sl_row.setSpacing(12)
        self.sl_bg_alpha = LabeledSliderWidget("背景不透明度", 60, 255, 228)
        self.sl_bg_alpha.valueChanged.connect(self._on_style_sliders_changed)
        self.sl_radius = LabeledSliderWidget("卡片圓角", 0, 36, 18)
        self.sl_radius.valueChanged.connect(self._on_style_sliders_changed)
        self.sl_sticker_sz = LabeledSliderWidget("貼紙大小", 0, 96, 42)
        self.sl_sticker_sz.valueChanged.connect(self._on_style_sliders_changed)
        sl_row.addWidget(self.sl_bg_alpha, 1)
        sl_row.addWidget(self.sl_radius, 1)
        sl_row.addWidget(self.sl_sticker_sz, 1)
        scv.addLayout(sl_row)

        stk_row = QHBoxLayout()
        stk_row.setSpacing(8)
        stk_row.addWidget(QLabel("框架造型："))
        self.combo_frame_style = QComboBox()
        self.combo_frame_style.setFixedHeight(30)
        for f_code, f_lbl in FRAME_STYLE_OPTIONS:
            self.combo_frame_style.addItem(f_lbl, f_code)
        self.combo_frame_style.currentIndexChanged.connect(self._on_frame_style_changed)
        attach_frame_style_hover_preview(
            self.combo_frame_style,
            get_colors_fn=lambda: get_interactive_style(self.main_app),
        )
        stk_row.addWidget(self.combo_frame_style, 1)

        stk_row.addWidget(QLabel("裝飾貼紙："))
        self.lbl_sticker_name = QLabel("（無貼紙）")
        self.lbl_sticker_name.setStyleSheet(f"color: {TEXT_SUB}; font-size: 12px;")
        stk_row.addWidget(self.lbl_sticker_name, 1)

        btn_pick_custom_st = QPushButton("選擇自訂圖片...")
        btn_pick_custom_st.setFixedHeight(30)
        btn_pick_custom_st.clicked.connect(self._pick_custom_sticker)
        stk_row.addWidget(btn_pick_custom_st)

        btn_clear_st = QPushButton("清除")
        btn_clear_st.setFixedHeight(30)
        btn_clear_st.clicked.connect(self._clear_custom_sticker)
        stk_row.addWidget(btn_clear_st)
        scv.addLayout(stk_row)

        st_v.addWidget(st_card)
        st_v.addStretch()

        self.tabs.addTab(tab_gw, get_duotone_icon("sparkle", 15, "amber"), " 聊天室抽獎")
        self.tabs.addTab(tab_poll, get_duotone_icon("revenue", 15, "cyan"), " 即時投票")
        self.tabs.addTab(tab_style, get_duotone_icon("palette", 15, "purple"), " 視窗外觀")
        root.addWidget(self.tabs, 1)

        self._load_style_to_ui()
        self.engine.state_changed.connect(self.refresh_ui)
        self.refresh_ui()

    def _capture_style_preset(self) -> dict:
        return copy.deepcopy(get_interactive_style(self.main_app))

    def _apply_style_preset(self, data: dict) -> None:
        st = get_interactive_style(self.main_app)
        st.update(copy.deepcopy(data))
        self._load_style_to_ui()
        if hasattr(self.main_app, "save_config"):
            self.main_app.save_config()
        if getattr(self.main_app, "interactive_obs_window", None):
            self.main_app.interactive_obs_window.update()

    def _load_style_to_ui(self) -> None:
        self._style_loading = True
        st = get_interactive_style(self.main_app)
        for key, btn in self._color_btns.items():
            hx = str(st.get(key, "#c8b9a6"))
            c = QColor(hx)
            fg = "#0f172a" if (c.red() * 0.299 + c.green() * 0.587 + c.blue() * 0.114) > 155 else "#ffffff"
            btn.setStyleSheet(
                f"background-color: {hx}; color: {fg}; font-weight: bold; font-size: 11px; "
                f"border: 1px solid rgba(255,255,255,60); border-radius: 0px;"
            )
        self.sl_bg_alpha.setValue(int(st.get("bg_alpha", 228)))
        self.sl_radius.setValue(int(st.get("corner_radius", 18)))
        self.sl_sticker_sz.setValue(int(st.get("sticker_size", 42)))
        cur_p = resolve_preset_path(st.get("sticker_path", ""))
        self.lbl_sticker_name.setText(os.path.basename(cur_p) if cur_p else "（無貼紙）")
        f_idx = self.combo_frame_style.findData(st.get("frame_style", "ed_gallery"))
        self.combo_frame_style.setCurrentIndex(f_idx if f_idx >= 0 else 0)
        self._style_loading = False

    def _on_frame_style_changed(self, *_args) -> None:
        if self._style_loading:
            return
        st = get_interactive_style(self.main_app)
        st["frame_style"] = self.combo_frame_style.currentData() or "ed_gallery"
        self._notify_style_changed()

    def _pick_style_color(self, key: str) -> None:
        st = get_interactive_style(self.main_app)
        c = QColorDialog.getColor(QColor(st.get(key, "#c8b9a6")), self, "選擇顏色")
        if c.isValid():
            st[key] = c.name()
            self._load_style_to_ui()
            self._notify_style_changed()

    def _on_style_sliders_changed(self, *_args) -> None:
        if self._style_loading:
            return
        st = get_interactive_style(self.main_app)
        st["bg_alpha"] = int(self.sl_bg_alpha.value())
        st["corner_radius"] = int(self.sl_radius.value())
        st["sticker_size"] = int(self.sl_sticker_sz.value())
        self._notify_style_changed()

    def _clear_custom_sticker(self) -> None:
        st = get_interactive_style(self.main_app)
        st["sticker_path"] = ""
        self._load_style_to_ui()
        self._notify_style_changed()

    def _pick_custom_sticker(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "選擇裝飾貼紙圖片", "", "Images (*.png *.webp *.gif *.jpg)")
        if p:
            st = get_interactive_style(self.main_app)
            st["sticker_path"] = p.replace("\\", "/")
            self._load_style_to_ui()
            self._notify_style_changed()

    def _notify_style_changed(self) -> None:
        if hasattr(self.main_app, "save_config"):
            self.main_app.save_config()
        if getattr(self.main_app, "interactive_obs_window", None):
            self.main_app.interactive_obs_window.update()

    def _on_tab_changed(self, idx: int) -> None:
        if idx in (0, 1):
            self.engine.display_mode = "giveaway" if idx == 0 else "poll"
            self.engine.state_changed.emit()

    def _sync_gw_settings(self) -> None:
        self.engine.gw_title = self.edit_gw_title.text().strip() or "觀眾抽獎"
        self.engine.gw_keyword = self.edit_gw_kw.text().strip()
        self.engine.gw_members_only = self.chk_gw_mem_only.isChecked()
        self.engine.gw_member_weight = int(self.combo_gw_weight.currentData() or 1)
        self.engine.gw_min_attendance = self.spin_gw_att.value()
        self.engine.gw_exclude_winners = self.chk_gw_no_dup.isChecked()
        self.engine.state_changed.emit()

    def _toggle_gw_active(self) -> None:
        self.engine.gw_active = not self.engine.gw_active
        self.engine.display_mode = "giveaway"
        self.engine.state_changed.emit()

    def _draw_winner(self) -> None:
        if not self.engine.start_giveaway_roll():
            if hasattr(self.main_app, "show_toast"):
                self.main_app.show_toast("目前沒有可抽獎的參加者（或皆已中獎）")

    def _sync_poll_settings(self) -> None:
        self.engine.poll_question = self.edit_poll_q.text().strip() or "聊天室投票"
        self.engine.poll_allow_revote = self.chk_poll_revote.isChecked()
        self.engine.poll_member_weight = int(self.combo_poll_w.currentData() or 1)
        opts = []
        for idx, inp in enumerate(self.poll_opt_inputs):
            txt = inp.text().strip()
            if txt:
                opts.append({"key": str(idx + 1), "label": txt})
        if opts:
            self.engine.poll_options = opts
        self.engine.state_changed.emit()

    def _toggle_poll_active(self) -> None:
        self.engine.poll_active = not self.engine.poll_active
        self.engine.display_mode = "poll"
        self.engine.state_changed.emit()

    def update_obs_btn_state(self, is_open: bool) -> None:
        if is_open:
            self.btn_toggle_obs.setText(" 關閉 OBS 互動視窗")
            self.btn_toggle_obs.setIcon(get_duotone_icon("stop", 15, "rose"))
            self.btn_toggle_obs.setProperty("_ytsc_dark_qss", STOP_BTN_STYLE)
            self.btn_toggle_obs.setStyleSheet(remap_stylesheet_for_theme(STOP_BTN_STYLE))
        else:
            self.btn_toggle_obs.setText(" 開啟 OBS 互動視窗")
            self.btn_toggle_obs.setIcon(get_duotone_icon("play", 15, "amber"))
            self.btn_toggle_obs.setProperty("_ytsc_dark_qss", AMBER_BTN_STYLE)
            self.btn_toggle_obs.setStyleSheet(remap_stylesheet_for_theme(AMBER_BTN_STYLE))

    def refresh_ui(self) -> None:
        e = self.engine
        if e.gw_active:
            self.btn_gw_toggle.setText(" 暫停收單")
            self.btn_gw_toggle.setIcon(get_duotone_icon("stop", 15, "rose"))
            self.btn_gw_toggle.setStyleSheet(STOP_BTN_STYLE)
        else:
            self.btn_gw_toggle.setText(" 開始收單")
            self.btn_gw_toggle.setIcon(get_duotone_icon("play", 15, "green"))
            self.btn_gw_toggle.setStyleSheet(SUCCESS_BTN_STYLE)

        if e.gw_rolling:
            self.lbl_gw_banner.setText(f"抽獎轉動中...  {e.gw_roll_display_name}")
        elif e.gw_last_winner:
            self.lbl_gw_banner.setText(f"恭喜中獎得主：{e.gw_last_winner['name']}（{e.gw_last_winner.get('won_at', '')}）")
        else:
            self.lbl_gw_banner.setText(
                f"目前收單中（指令：{e.gw_keyword or '任意發言'}）" if e.gw_active else "等待開始收單..."
            )

        self.lbl_gw_pool.setText(f"參與名單 ({len(e.gw_participants)} 人)")
        self.list_gw_pool.clear()
        for p in e.gw_participants.values():
            m_tag = f"  [會員 ×{p['weight']}]" if p.get("is_member") else ""
            att_tag = f"  看台{p['attendance_pct']}%" if p.get("attendance_pct", 0) > 0 else ""
            self.list_gw_pool.addItem(f"[{p['platform']}] {p['name']}{m_tag}{att_tag}")

        self.lbl_gw_winners.setText(f"中獎紀錄 ({len(e.gw_winners)} 位)")
        self.list_gw_winners.clear()
        for idx, w in enumerate(e.gw_winners, 1):
            self.list_gw_winners.addItem(f"#{idx}  {w['name']}  ({w.get('won_at', '')})")

        # Poll UI
        if e.poll_active:
            self.btn_poll_toggle.setText(" 結束投票")
            self.btn_poll_toggle.setIcon(get_duotone_icon("stop", 15, "rose"))
            self.btn_poll_toggle.setStyleSheet(STOP_BTN_STYLE)
        else:
            self.btn_poll_toggle.setText(" 開始投票")
            self.btn_poll_toggle.setIcon(get_duotone_icon("play", 15, "green"))
            self.btn_poll_toggle.setStyleSheet(SUCCESS_BTN_STYLE)

        counts, total = e.get_poll_tallies()
        lines = [f"目前總票數：{total} 票（共 {len(e.poll_votes)} 位觀眾參與）"]
        for idx, opt in enumerate(e.poll_options):
            c = counts[idx] if idx < len(counts) else 0
            pct = (c / total * 100.0) if total > 0 else 0.0
            lines.append(f"  [{opt['key']}] {opt['label']}  —  {c} 票 ({pct:.1f}%)")
        self.lbl_poll_summary.setText("\n".join(lines))
