import copy
from datetime import datetime
import math
import os
import random
import time

from PyQt5.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer
from PyQt5.QtGui import QColor, QFont, QFontDatabase, QIcon, QLinearGradient, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from config import ICON_FILE
from icons import get_duotone_icon, get_duotone_pixmap
from number_animator import (
    ANIM_STYLE_OPTIONS,
    AnimatedNumberState,
    attach_number_anim_hover_preview,
    draw_animated_number,
)
from preset_styles import (
    StylePresetBar,
    draw_jp_progress_bar_chrome,
    get_default_preset_data,
    resolve_preset_path,
)
from theme import (
    ACCENT_BLUE,
    ACCENT_YELLOW,
    BG_CRUST,
    BORDER_SUBTLE,
    DANGER_BTN_STYLE,
    MAIN_STYLESHEET,
    PRIMARY_BTN_STYLE,
    SUB_TAB_STYLE,
    SUCCESS_BTN_STYLE,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SUB,
    make_card_frame,
)
from ui_animations import is_animations_enabled
from utils import classify_record_source, get_cached_badge
from widgets_common import GradientBarWidget, LabeledSliderWidget, NoFocusItemDelegate, ToastNotification


SESSION_FILTER_SINCE_CREATED = "__since_created__"
SESSION_FILTER_CURRENT_LIVE = "__current_live__"


def _record_session_id(rec: dict) -> str:
    return str(rec.get("session_id") or (rec.get("timestamp") or "")[:10] or "").strip()


def calculate_progress_total(
    revenue_records: list,
    created_at: str,
    allowed_sources: list,
    session_filter: str = SESSION_FILTER_SINCE_CREATED,
    current_session_id: str = "",
) -> int:
    """共用進度條金額統計邏輯（OBS 視窗與預覽畫布共用，支援全時段 / 目前直播 / 指定場次）"""
    allowed = set(allowed_sources)
    mode = (session_filter or SESSION_FILTER_SINCE_CREATED).strip()
    cur_sid = str(current_session_id or "").strip()
    total = 0
    for c in revenue_records:
        if c.get("is_test", False) or c.get("event_type") in ("system", "raid"):
            continue
        if classify_record_source(c) not in allowed:
            continue
        if mode == SESSION_FILTER_SINCE_CREATED:
            if c.get("timestamp", "") < created_at:
                continue
        elif mode == SESSION_FILTER_CURRENT_LIVE:
            if not cur_sid or _record_session_id(c) != cur_sid:
                continue
        else:
            if _record_session_id(c) != mode:
                continue
        total += int(c.get("est_twd", 0) or 0)
    return total


def collect_progress_sessions(main_app) -> list:
    """整理所有可選擇的直播場次清單（含目前連線中場次與歷史收益場次，依最新排序）。"""
    records = getattr(main_app, "revenue_records", None) or []
    cur_sid = str(getattr(main_app, "current_session_id", "") or "").strip()
    cur_title = str(getattr(main_app, "current_session_title", "") or "").strip()

    db_titles = {}
    db = getattr(main_app, "audience_db", None)
    if db and hasattr(db, "get_all_sessions"):
        try:
            for row in db.get_all_sessions():
                sid = str(row.get("session_id") or "").strip()
                t = str(row.get("title") or "").strip()
                if sid and t:
                    db_titles[sid] = t
        except Exception:
            pass

    sessions = {}
    for c in records:
        if c.get("is_test", False):
            continue
        sid = _record_session_id(c)
        if not sid:
            continue
        ts = str(c.get("timestamp") or "")
        stitle = str(c.get("session_title") or "").strip()
        if not stitle or stitle == "未分類收益 / 本機紀錄":
            stitle = db_titles.get(sid, stitle or f"直播場次 ({sid})")
        entry = sessions.get(sid)
        if entry is None:
            entry = {
                "session_id": sid,
                "title": stitle,
                "latest_ts": ts,
                "date": ts[:10],
                "total_twd": 0,
                "count": 0,
            }
            sessions[sid] = entry
        else:
            if ts > entry["latest_ts"]:
                entry["latest_ts"] = ts
                entry["date"] = ts[:10]
            if (
                stitle
                and not stitle.startswith("YouTube 直播 (")
                and (entry["title"].startswith("YouTube 直播 (") or entry["title"].startswith("直播場次 ("))
            ):
                entry["title"] = stitle

        if c.get("event_type") not in ("system", "raid"):
            entry["total_twd"] += int(c.get("est_twd", 0) or 0)
            entry["count"] += 1

    if cur_sid and cur_sid not in sessions:
        sessions[cur_sid] = {
            "session_id": cur_sid,
            "title": cur_title or db_titles.get(cur_sid) or f"目前直播 ({cur_sid})",
            "latest_ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "date": datetime.now().strftime("%Y-%m-%d"),
            "total_twd": 0,
            "count": 0,
        }
    elif cur_sid and cur_sid in sessions and cur_title:
        if sessions[cur_sid]["title"].startswith(("YouTube 直播 (", "直播場次 (", "未分類")):
            sessions[cur_sid]["title"] = cur_title

    out = list(sessions.values())
    out.sort(key=lambda x: (x["session_id"] == cur_sid, x["latest_ts"]), reverse=True)
    return out


def describe_progress_source(main_app, pb: dict) -> tuple:
    """回傳 (badge_short_text, detail_summary_text, matched_total_twd)。"""
    records = getattr(main_app, "revenue_records", None) or []
    created_at = pb.get("created_at", "1970-01-01 00:00:00")
    allowed = set(pb.get("sources", ["yt_sc", "yt_gift", "twitch", "ecpay", "hivebee", "bmac"]))
    mode = (pb.get("session_filter") or SESSION_FILTER_SINCE_CREATED).strip()
    cur_sid = str(getattr(main_app, "current_session_id", "") or "").strip()
    cur_title = str(getattr(main_app, "current_session_title", "") or "").strip()
    base_amt = int(pb.get("base_amt", 0) or 0)

    sessions_by_id = {s["session_id"]: s for s in collect_progress_sessions(main_app)}

    matched_total = 0
    matched_count = 0
    contributing_sids = []
    seen_sids = set()

    for c in records:
        if c.get("is_test", False) or c.get("event_type") in ("system", "raid"):
            continue
        if classify_record_source(c) not in allowed:
            continue
        sid = _record_session_id(c)
        if mode == SESSION_FILTER_SINCE_CREATED:
            if c.get("timestamp", "") < created_at:
                continue
        elif mode == SESSION_FILTER_CURRENT_LIVE:
            if not cur_sid or sid != cur_sid:
                continue
        else:
            if sid != mode:
                continue
        matched_total += int(c.get("est_twd", 0) or 0)
        matched_count += 1
        if sid and sid not in seen_sids:
            seen_sids.add(sid)
            contributing_sids.append(sid)

    final_val = matched_total + base_amt

    if mode == SESSION_FILTER_CURRENT_LIVE:
        live_name = (sessions_by_id.get(cur_sid, {}).get("title") or cur_title or cur_sid or "尚未連線直播")
        short_name = live_name if len(live_name) <= 18 else (live_name[:17] + "…")
        badge = f"收益來源：目前直播 · {short_name}"
        detail = (
            f"目前追蹤直播：{live_name}"
            + (f" ({cur_sid})" if cur_sid and cur_sid not in live_name else "")
            + f"  ·  本場納入 NT$ {matched_total:,}（{matched_count} 筆）"
            + (f" ＋ 墊底 NT$ {base_amt:,} ＝ NT$ {final_val:,}" if base_amt > 0 else "")
        )
    elif mode == SESSION_FILTER_SINCE_CREATED:
        if contributing_sids:
            first_title = sessions_by_id.get(contributing_sids[-1], {}).get("title") or contributing_sids[-1]
            if len(contributing_sids) == 1:
                scope_desc = f"涵蓋 1 場：{first_title}"
                short_t = first_title if len(first_title) <= 16 else (first_title[:15] + "…")
                badge = f"收益來源：{short_t}"
            else:
                scope_desc = f"涵蓋 {len(contributing_sids)} 場（最新：{first_title}）"
                badge = f"收益來源：建立後 {len(contributing_sids)} 場累計"
        else:
            scope_desc = "尚無符合條件的收益紀錄"
            badge = f"收益來源：建立後累計（自 {created_at[:10]}）"
        detail = (
            f"統計範圍：自 {created_at[:16]} 起全部直播（{scope_desc}）"
            f"  ·  累計 NT$ {matched_total:,}（{matched_count} 筆）"
            + (f" ＋ 墊底 NT$ {base_amt:,} ＝ NT$ {final_val:,}" if base_amt > 0 else "")
        )
    else:
        info = sessions_by_id.get(mode)
        s_title = (info["title"] if info else f"直播場次 ({mode})")
        s_date = f"[{info['date']}] " if (info and info.get("date")) else ""
        short_name = s_title if len(s_title) <= 18 else (s_title[:17] + "…")
        badge = f"收益來源：{short_name}"
        detail = (
            f"鎖定直播場次：{s_date}{s_title} ({mode})"
            f"  ·  本場納入 NT$ {matched_total:,}（{matched_count} 筆）"
            + (f" ＋ 墊底 NT$ {base_amt:,} ＝ NT$ {final_val:,}" if base_amt > 0 else "")
        )

    return badge, detail, matched_total


_CELEBRATION_MOTES = ("#f4f2ee", "#e2d8c8", "#c8c2b8", "#dfd5c9")


class _CelebrationParticles:
    """目標達成時的極簡藝廊質感慶祝特效：單道絲綢斜光掃過 ＋ 外框極細呼吸擴散 ＋ 香檳微塵浮升（2.3 秒）"""

    def __init__(self):
        self.particles = []
        self._start_t = 0.0
        self._last_t = 0.0
        self._duration = 2.3
        self._bar_rect = QRectF()

    def trigger(self, bx: float, by: float, bw: float, bh: float, count: int = 20) -> None:
        if not is_animations_enabled():
            return
        self.particles.clear()
        now = time.monotonic()
        self._start_t = now
        self._last_t = now
        self._bar_rect = QRectF(bx, by, bw, bh)
        for _ in range(count):
            px = bx + random.uniform(bw * 0.04, bw * 0.96)
            py = by + random.uniform(bh * 0.25, bh * 0.95)
            vx = random.uniform(-14.0, 14.0)
            vy = random.uniform(-46.0, -18.0)
            life = random.uniform(1.25, 2.15)
            self.particles.append(
                {
                    "x": px,
                    "y": py,
                    "vx": vx,
                    "vy": vy,
                    "size": random.uniform(1.1, 2.3),
                    "color": random.choice(_CELEBRATION_MOTES),
                    "age": 0.0,
                    "delay": random.uniform(0.0, 0.35),
                    "life": life,
                }
            )

    def has_active(self) -> bool:
        if self._start_t <= 0.0:
            return False
        if (time.monotonic() - self._start_t) < self._duration:
            return True
        return bool(self.particles)

    def step(self) -> bool:
        if not self.has_active():
            self.particles.clear()
            self._start_t = 0.0
            return False
        now = time.monotonic()
        dt = min(0.05, max(0.004, now - self._last_t))
        self._last_t = now
        alive = []
        for pt in self.particles:
            pt["age"] += dt
            if pt["age"] < pt["delay"]:
                alive.append(pt)
                continue
            eff = pt["age"] - pt["delay"]
            if eff >= pt["life"]:
                continue
            pt["vy"] *= 0.985
            pt["vx"] *= 0.98
            pt["x"] += pt["vx"] * dt
            pt["y"] += pt["vy"] * dt
            alive.append(pt)
        self.particles = alive
        return self.has_active()

    def draw(self, painter: QPainter) -> None:
        if not self.has_active() or self._bar_rect.isEmpty():
            return
        elapsed = time.monotonic() - self._start_t
        r = self._bar_rect
        painter.save()

        # 1. 外框極細 0.85px 建築線呼吸擴散（0.0s -> 0.95s）
        if 0.0 <= elapsed < 0.95:
            rp = elapsed / 0.95
            re = 1.0 - (1.0 - rp) ** 3.0
            grow = 11.0 * re
            ra = int(155 * (1.0 - rp) ** 1.6)
            if ra > 2:
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(QColor(236, 232, 224, ra), 0.9))
                painter.drawRect(r.adjusted(-grow, -grow * 0.65, grow, grow * 0.65))

        # 2. 單道絲綢斜向柔光掃過進度條卡片（0.04s -> 0.88s）
        if 0.04 <= elapsed <= 0.88:
            sp = (elapsed - 0.04) / 0.84
            se = 1.0 - (1.0 - sp) ** 2.3
            sx = r.left() - r.width() * 0.25 + r.width() * 1.50 * se
            sw = max(44.0, r.width() * 0.18)
            painter.save()
            painter.setClipRect(r)
            sheen = QLinearGradient(sx - sw, r.top(), sx + sw, r.bottom())
            sa = int(72 * math.sin(sp * math.pi))
            sheen.setColorAt(0.0, QColor(255, 253, 248, 0))
            sheen.setColorAt(0.5, QColor(255, 253, 248, sa))
            sheen.setColorAt(1.0, QColor(255, 253, 248, 0))
            painter.fillRect(r, sheen)
            painter.restore()

        # 3. 靜謐極細香檳／珍珠浮塵緩緩升起淡出
        painter.setPen(Qt.NoPen)
        for pt in self.particles:
            eff = pt["age"] - pt["delay"]
            if eff <= 0.0 or eff >= pt["life"]:
                continue
            ratio = eff / pt["life"]
            alpha = int(195 * math.sin(ratio * math.pi))
            if alpha <= 4:
                continue
            col = QColor(pt["color"])
            col.setAlpha(alpha)
            painter.setBrush(col)
            sz = pt["size"]
            painter.drawEllipse(QPointF(pt["x"], pt["y"]), sz, sz)
        painter.restore()


def _progress_shimmer_phase(now: float) -> float:
    if not is_animations_enabled():
        return -1.0
    cycle = now % 3.8
    if cycle <= 1.35:
        t = cycle / 1.35
        return 1.0 - (1.0 - t) ** 3
    return -1.0


def render_progress_bar(
    painter: QPainter,
    pb: dict,
    current_val: int,
    x: float,
    y: float,
    highlight_sticker: bool = False,
    anim_state: AnimatedNumberState = None,
    shimmer_phase: float = -1.0,
) -> None:
    """共用進度條繪圖核心（支援平滑進度填充 + 數字變動動畫 + 貼紙上下層）"""
    w = int(pb.get("w", 600))
    h = int(pb.get("h", 40))
    radius = int(pb.get("corner_radius", 20))
    target_val = max(1, int(pb.get("target", 10000)))

    st_path = resolve_preset_path(pb.get("sticker_path", ""))
    st_x = int(pb.get("st_x", -30))
    st_y = int(pb.get("st_y", -30))
    st_size = int(pb.get("st_size", 100))
    is_front = bool(pb.get("st_front", True))

    def _draw_sticker():
        if st_path and os.path.exists(st_path):
            pix = get_cached_badge(st_path, st_size, st_size)
            if pix and not pix.isNull():
                painter.drawPixmap(int(x + st_x), int(y + st_y), pix)
                if highlight_sticker:
                    painter.save()
                    painter.setPen(QPen(QColor("#89b4fa"), 1.5, Qt.DashLine))
                    painter.setBrush(Qt.NoBrush)
                    painter.drawRect(int(x + st_x), int(y + st_y), pix.width(), pix.height())
                    painter.restore()

    if not is_front:
        _draw_sticker()

    # 1 & 2. 進度條底槽＋日系風格填充（支援和風金箔 / 90s 方塊 / 原宿斜紋 / 喫茶方眼 / 渋谷斜切 / 雜誌極簡）
    fill_numeric = anim_state.current_float if (anim_state is not None and anim_state.initialized) else float(current_val)
    ratio = max(0.0, min(1.0, fill_numeric / target_val))
    draw_jp_progress_bar_chrome(painter, QRectF(x, y, w, h), ratio, pb, shimmer_phase=shimmer_phase)

    # 3. 進度文字（ed_* 藝廊風：上方留白區細緻排版，底部 4px 精密進度線不重疊）
    f_style = (pb.get("frame_style") or "ed_gallery").strip().lower()
    is_editorial = f_style.startswith("ed_")
    font_weight = QFont.Normal if is_editorial else QFont.Bold
    font = QFont(pb.get("font", "微軟正黑體") or "微軟正黑體", int(pb.get("font_size", 16)), font_weight)
    if is_editorial:
        font.setLetterSpacing(QFont.AbsoluteSpacing, 1.2)
    painter.setFont(font)
    title = pb.get("title", "目標")
    reached_txt = pb.get("reached_text", "GOAL REACHED  ·  目標達成")
    text_color = QColor(pb.get("text_color", "#18181b"))
    enable_shadow = bool(pb.get("enable_shadow", False))
    if is_editorial:
        pad_x = 22.0 if f_style == "ed_split" else 16.0
        text_rect = QRectF(x + pad_x, y + 11.0, max(40.0, w - pad_x - 16.0), max(18.0, h - 26.0))
    else:
        text_rect = QRectF(x, y, w, h)
    luma_txt = text_color.red() * 0.299 + text_color.green() * 0.587 + text_color.blue() * 0.114
    need_light_halo = (not is_editorial) and (not enable_shadow) and (luma_txt < 120)
    need_dark_halo = (f_style == "cyber_jp") and (luma_txt >= 120)

    def _draw_crisp_text(txt_str: str) -> None:
        if need_light_halo or need_dark_halo:
            halo_c = QColor("#0c0f17") if need_dark_halo else QColor(pb.get("bg_color", "#fffaf0"))
            halo_c.setAlpha(240)
            painter.setPen(halo_c)
            for ox, oy in ((-1.6, 0), (1.6, 0), (0, -1.6), (0, 1.6), (-1.2, -1.2), (1.2, 1.2), (-1.2, 1.2), (1.2, -1.2)):
                painter.drawText(text_rect.translated(ox, oy), Qt.AlignCenter, txt_str)
        elif enable_shadow:
            painter.setPen(QColor(15, 12, 34, 150))
            painter.drawText(text_rect.translated(0, 1.5), Qt.AlignCenter, txt_str)
        painter.setPen(text_color)
        align = (Qt.AlignLeft | Qt.AlignVCenter) if is_editorial else Qt.AlignCenter
        painter.drawText(text_rect, align, txt_str)

    reached_and_done = (
        current_val >= target_val
        and bool(reached_txt)
        and (anim_state is None or not anim_state.is_animating)
    )
    if reached_and_done:
        if is_editorial:
            # 藝廊極簡達標呈現：極細向量勾選方框 ＋ 乾淨去 emoji 寬字距文字 ＋ 右側 100% 建築微標
            clean_reached = reached_txt.replace("🎉", "").replace("🎊", "").replace("✨", "").strip() or "GOAL REACHED  ·  目標達成"
            if clean_reached == "目標達成！":
                clean_reached = "GOAL REACHED  ·  目標達成"
            stops = pb.get("grad_stops", [[0.0, "#1f1f23"]])
            acc_col = QColor(stops[0][1]) if stops else text_color

            # 左側 15×15 極細向量勾選方框
            box_sz = 14.0
            bx = text_rect.left()
            by = text_rect.center().y() - box_sz * 0.5
            painter.save()
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(acc_col, 1.0))
            painter.drawRect(QRectF(bx, by, box_sz, box_sz))
            # 內部俐落向量勾號
            chk_path = QPainterPath()
            chk_path.moveTo(bx + 3.2, by + 7.2)
            chk_path.lineTo(bx + 6.0, by + 10.2)
            chk_path.lineTo(bx + 11.0, by + 4.2)
            painter.setPen(QPen(acc_col, 1.35, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.drawPath(chk_path)

            # 主達標文字（寬字距細體，零 emoji）
            rf = QFont(pb.get("font", "微軟正黑體") or "微軟正黑體", max(12, int(pb.get("font_size", 16)) - 1), QFont.Normal)
            rf.setLetterSpacing(QFont.AbsoluteSpacing, 1.8)
            painter.setFont(rf)
            painter.setPen(text_color)
            lbl_r = QRectF(bx + box_sz + 10.0, text_rect.top(), max(40.0, text_rect.width() - box_sz - 72.0), text_rect.height())
            painter.drawText(lbl_r, Qt.AlignLeft | Qt.AlignVCenter, clean_reached)

            # 右側極簡 100% 完成微標
            pf = QFont("Arial", 8, QFont.Normal)
            pf.setLetterSpacing(QFont.AbsoluteSpacing, 1.8)
            painter.setFont(pf)
            pct_r = QRectF(text_rect.right() - 56.0, text_rect.center().y() - 9.0, 56.0, 18.0)
            painter.setPen(QPen(acc_col, 0.9))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(pct_r)
            painter.drawText(pct_r, Qt.AlignCenter, "100%")
            painter.restore()
        else:
            _draw_crisp_text(reached_txt)
    elif anim_state is not None:
        if need_light_halo or need_dark_halo:
            halo_c = QColor("#0c0f17") if need_dark_halo else QColor(pb.get("bg_color", "#fffaf0"))
            halo_c.setAlpha(240)
            for ox, oy in ((-1.6, 0), (1.6, 0), (0, -1.6), (0, 1.6), (-1.2, -1.2), (1.2, 1.2)):
                draw_animated_number(
                    painter=painter,
                    rect=text_rect.translated(ox, oy),
                    state=anim_state,
                    style=pb.get("anim_style", "roll"),
                    font=font,
                    text_color=halo_c,
                    prefix=f"{title} : ",
                    suffix=f" / {target_val:,}",
                    use_commas=True,
                    align_center=not is_editorial,
                    enable_shadow=False,
                )
        draw_animated_number(
            painter=painter,
            rect=text_rect,
            state=anim_state,
            style=pb.get("anim_style", "roll"),
            font=font,
            text_color=text_color,
            prefix=f"{title}   " if is_editorial else f"{title} : ",
            suffix=f" / {target_val:,}",
            use_commas=True,
            align_center=not is_editorial,
            enable_shadow=enable_shadow,
        )
    else:
        _draw_crisp_text(f"{title}   {current_val:,} / {target_val:,}" if is_editorial else f"{title} : {current_val:,} / {target_val:,}")

    if is_front:
        _draw_sticker()


class OBSProgressBarWindow(QWidget):
    def __init__(self, main_app):
        super().__init__()
        self.main_app = main_app
        self.setWindowTitle("[OBS 畫面] 目標進度條")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAutoFillBackground(False)

        self.drag_position = None
        self._cached_total = 0
        self._was_reached = None
        self._celebration = _CelebrationParticles()
        self.anim_state = AnimatedNumberState()
        self.anim_timer = QTimer(self)
        self.anim_timer.timeout.connect(self._on_anim_tick)
        self.fx_timer = QTimer(self)
        self.fx_timer.timeout.connect(self._on_fx_tick)
        self.fx_timer.start(33)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update_progress)
        self.timer.start(1000)
        self.update_progress()

    def _on_anim_tick(self) -> None:
        if not self.anim_state.tick():
            self.anim_timer.stop()
        self.update()

    def _on_fx_tick(self) -> None:
        if not is_animations_enabled():
            return
        need_paint = self._celebration.step()
        if not need_paint and _progress_shimmer_phase(time.monotonic()) >= 0.0:
            need_paint = True
        if need_paint:
            self.update()

    def get_active_pb(self):
        cfg = self.main_app.get_active_profile()
        pbs = cfg.get("progress_bars", [])
        idx = cfg.get("pb_active_index", 0)
        if 0 <= idx < len(pbs):
            return pbs[idx]
        return None

    def update_progress(self) -> None:
        pb = self.get_active_pb()
        if pb:
            target_w = int(pb.get("w", 600)) + 200
            target_h = int(pb.get("h", 40)) + 200
            if self.width() != target_w or self.height() != target_h:
                self.resize(target_w, target_h)
            created_at = pb.get("created_at", "1970-01-01 00:00:00")
            allowed_sources = pb.get("sources", ["yt_sc", "yt_gift", "twitch", "ecpay", "hivebee", "bmac"])
            session_filter = pb.get("session_filter", SESSION_FILTER_SINCE_CREATED)
            cur_sid = getattr(self.main_app, "current_session_id", "")
            self._cached_total = calculate_progress_total(
                self.main_app.revenue_records,
                created_at,
                allowed_sources,
                session_filter=session_filter,
                current_session_id=cur_sid,
            )
            current_val = self._cached_total + int(pb.get("base_amt", 0))
            target_val = max(1, int(pb.get("target", 10000)))
            is_reached = current_val >= target_val
            if self._was_reached is False and is_reached:
                self._celebration.trigger(100.0, 100.0, float(pb.get("w", 600)), float(pb.get("h", 40)))
            self._was_reached = is_reached
            if self.anim_state.set_target(current_val, style=pb.get("anim_style", "roll")):
                if not self.anim_timer.isActive():
                    self.anim_timer.start(16)
        self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.drag_position = event.globalPos() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if event.buttons() == Qt.LeftButton and self.drag_position:
            self.move(event.globalPos() - self.drag_position)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self.drag_position = None
        event.accept()

    def paintEvent(self, event) -> None:
        pb = self.get_active_pb()
        if not pb:
            return
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.fillRect(self.rect(), Qt.transparent)
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        current_val = self._cached_total + int(pb.get("base_amt", 0))
        shimmer = _progress_shimmer_phase(time.monotonic())
        render_progress_bar(
            painter,
            pb,
            current_val,
            100,
            100,
            highlight_sticker=False,
            anim_state=self.anim_state,
            shimmer_phase=shimmer,
        )
        self._celebration.draw(painter)

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        act_test = menu.addAction("🎉 測試達標慶祝特效")
        menu.addSeparator()
        act_close = menu.addAction("❌ 關閉進度條視窗")
        chosen = menu.exec_(event.globalPos())
        if chosen == act_test:
            pb = self.get_active_pb()
            if pb:
                self._celebration.trigger(100.0, 100.0, float(pb.get("w", 600)), float(pb.get("h", 40)))
                current_val = self._cached_total + int(pb.get("base_amt", 0))
                style = pb.get("anim_style", "roll")
                if style == "none":
                    style = "roll"
                self.anim_state.delta = 500
                if self.anim_state.set_target(current_val, style=style, force_replay=True):
                    if not self.anim_timer.isActive():
                        self.anim_timer.start(16)
                self.update()
        elif chosen == act_close:
            self.close()

    def closeEvent(self, event) -> None:
        self.timer.stop()
        self.anim_timer.stop()
        self.fx_timer.stop()
        if hasattr(self.main_app, "on_pb_window_closed"):
            self.main_app.on_pb_window_closed()
        event.accept()


class ProgressBarPreviewWidget(QWidget):
    def __init__(self, settings_dialog):
        super().__init__()
        self.settings_dialog = settings_dialog
        self.setMinimumSize(700, 250)
        self.setMouseTracking(True)
        self.dragging_sticker = False
        self.drag_start_mouse = QPoint(0, 0)
        self.drag_start_st = QPoint(0, 0)

        self.anim_state = AnimatedNumberState()
        self.anim_timer = QTimer(self)
        self.anim_timer.timeout.connect(self._on_anim_tick)

    def _on_anim_tick(self) -> None:
        if not self.anim_state.tick():
            self.anim_timer.stop()
        self.update()

    def trigger_value_animation(self, new_val: int, style: str, force_replay: bool = False) -> None:
        if force_replay:
            # 切換風格時以 +500 落差演示一次，讓使用者能一眼看出效果
            self.anim_state.delta = 500
        if self.anim_state.set_target(new_val, style=style, force_replay=force_replay):
            if not self.anim_timer.isActive():
                self.anim_timer.start(16)
        self.update()

    def reset_anim_snap(self, val: int) -> None:
        self.anim_timer.stop()
        self.anim_state = AnimatedNumberState()
        self.anim_state.set_target(val, style="none")
        self.update()

    def get_bar_origin(self):
        w = self.settings_dialog.ctrl_w.value()
        h = self.settings_dialog.ctrl_h.value()
        return (self.width() - w) / 2, (self.height() - h) / 2

    def get_sticker_rect(self):
        st_path = self.settings_dialog.lbl_sticker_path.text()
        if not st_path or not os.path.exists(st_path):
            return None
        bx, by = self.get_bar_origin()
        st_x = self.settings_dialog.ctrl_st_x.value()
        st_y = self.settings_dialog.ctrl_st_y.value()
        st_size = self.settings_dialog.ctrl_st_size.value()

        pix = get_cached_badge(st_path, st_size, st_size)
        pw, ph = (pix.width(), pix.height()) if (pix and not pix.isNull()) else (st_size, st_size)
        return QRect(int(bx + st_x), int(by + st_y), pw, ph)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            rect = self.get_sticker_rect()
            if rect and rect.contains(event.pos()):
                self.dragging_sticker = True
                self.drag_start_mouse = event.pos()
                self.drag_start_st = QPoint(
                    self.settings_dialog.ctrl_st_x.value(),
                    self.settings_dialog.ctrl_st_y.value(),
                )
                self.setCursor(Qt.ClosedHandCursor)
                self.update()
                event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self.dragging_sticker and (event.buttons() & Qt.LeftButton):
            diff = event.pos() - self.drag_start_mouse
            new_st_x = max(-500, min(1500, self.drag_start_st.x() + diff.x()))
            new_st_y = max(-300, min(500, self.drag_start_st.y() + diff.y()))
            self.settings_dialog.ctrl_st_x.setValue(new_st_x)
            self.settings_dialog.ctrl_st_y.setValue(new_st_y)
            self.settings_dialog.update_preview()
            event.accept()
        else:
            rect = self.get_sticker_rect()
            self.setCursor(Qt.SizeAllCursor if (rect and rect.contains(event.pos())) else Qt.ArrowCursor)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.dragging_sticker:
            self.dragging_sticker = False
            rect = self.get_sticker_rect()
            self.setCursor(Qt.SizeAllCursor if (rect and rect.contains(event.pos())) else Qt.ArrowCursor)
            self.update()
            event.accept()

    def wheelEvent(self, event) -> None:
        rect = self.get_sticker_rect()
        if rect and rect.contains(event.pos()):
            step = 10 if event.angleDelta().y() > 0 else -10
            cur_size = self.settings_dialog.ctrl_st_size.value()
            self.settings_dialog.ctrl_st_size.setValue(max(20, min(1500, cur_size + step)))
            self.settings_dialog.update_preview()
            event.accept()
        else:
            super().wheelEvent(event)

    def paintEvent(self, event) -> None:
        pb = self.settings_dialog.current_pb_data
        if not pb:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        created_at = pb.get("created_at", "1970-01-01 00:00:00")
        allowed_sources = pb.get("sources", ["yt_sc", "yt_gift", "twitch", "ecpay", "hivebee", "bmac"])
        session_filter = pb.get("session_filter", SESSION_FILTER_SINCE_CREATED)
        cur_sid = getattr(self.settings_dialog.main_app, "current_session_id", "")
        total = calculate_progress_total(
            self.settings_dialog.main_app.revenue_records,
            created_at,
            allowed_sources,
            session_filter=session_filter,
            current_session_id=cur_sid,
        )
        current_val = total + int(pb.get("base_amt", 0))
        x, y = self.get_bar_origin()
        render_progress_bar(painter, pb, current_val, x, y, highlight_sticker=self.dragging_sticker, anim_state=self.anim_state)


class ProgressBarSettingsDialog(QWidget):
    def __init__(self, main_app):
        super().__init__()
        self.main_app = main_app
        self.setWindowTitle("[設定] 目標進度條工作室")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.resize(1020, 780)
        self.setStyleSheet(MAIN_STYLESHEET + SUB_TAB_STYLE)

        self.current_pb_data = None
        self.is_loading = True

        main_layout = QHBoxLayout(self)
        main_layout.setContentsMargins(16, 16, 16, 16)
        main_layout.setSpacing(14)

        def _make_sec_card(icon_name: str, tone: str, title: str, title_color: str = TEXT_PRIMARY):
            card = make_card_frame()
            v = QVBoxLayout(card)
            v.setContentsMargins(14, 12, 14, 12)
            v.setSpacing(10)
            hdr = QHBoxLayout()
            hdr.setSpacing(7)
            ico = QLabel()
            ico.setPixmap(get_duotone_pixmap(icon_name, 16, tone))
            lbl = QLabel(title)
            lbl.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {title_color};")
            hdr.addWidget(ico)
            hdr.addWidget(lbl)
            hdr.addStretch()
            v.addLayout(hdr)
            return card, v, hdr

        # === 左側：進度條存檔卡片 ===
        left_card, left_panel, _lhdr = _make_sec_card("goal", "amber", "目標進度條清單", ACCENT_YELLOW)
        left_card.setFixedWidth(234)

        self.list_widget = QListWidget()
        self.list_widget.setItemDelegate(NoFocusItemDelegate(self.list_widget))
        self.list_widget.setFocusPolicy(Qt.NoFocus)
        self.list_widget.currentRowChanged.connect(self.load_selected_pb)
        left_panel.addWidget(self.list_widget, 1)

        btn_add = QPushButton(" 新增進度條")
        btn_add.setIcon(get_duotone_icon("plus", 14, "green"))
        btn_add.setIconSize(QSize(14, 14))
        btn_add.setFixedHeight(34)
        btn_add.setStyleSheet(PRIMARY_BTN_STYLE)
        btn_add.clicked.connect(self.add_pb)

        btn_del = QPushButton(" 刪除所選")
        btn_del.setIcon(get_duotone_icon("trash", 14, "rose"))
        btn_del.setIconSize(QSize(14, 14))
        btn_del.setFixedHeight(32)
        btn_del.setStyleSheet(DANGER_BTN_STYLE)
        btn_del.clicked.connect(self.delete_pb)

        left_panel.addWidget(btn_add)
        left_panel.addWidget(btn_del)

        # === 右側：即時預覽舞台 + 三分頁設定 ===
        right_panel = QVBoxLayout()
        right_panel.setSpacing(12)

        prev_card, pv, prev_hdr = _make_sec_card("layers", "blue", "即時互動預覽", ACCENT_BLUE)
        self.lbl_preview_source = QLabel("收益來源：建立後累計")
        self.lbl_preview_source.setStyleSheet(
            f"font-size: 11px; color: {TEXT_PRIMARY}; background-color: {BG_CRUST}; "
            f"border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; padding: 2px 8px;"
        )
        lbl_hint = QLabel("拖曳調整貼紙 · 滾輪縮放大小")
        lbl_hint.setStyleSheet(
            f"font-size: 11px; color: {TEXT_MUTED}; background-color: {BG_CRUST}; "
            f"border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; padding: 2px 8px;"
        )
        btn_save = QPushButton(" 儲存並套用至 OBS")
        btn_save.setIcon(get_duotone_icon("sparkle", 14, "green"))
        btn_save.setIconSize(QSize(14, 14))
        btn_save.setFixedHeight(30)
        btn_save.setStyleSheet(SUCCESS_BTN_STYLE)
        btn_save.setCursor(Qt.PointingHandCursor)
        btn_save.clicked.connect(self.save_and_apply)
        prev_hdr.addWidget(self.lbl_preview_source)
        prev_hdr.addWidget(lbl_hint)
        prev_hdr.addWidget(btn_save)

        stage_well = QFrame()
        stage_well.setStyleSheet(
            f"QFrame {{ background-color: {BG_CRUST}; border: 1px dashed {BORDER_SUBTLE}; border-radius: 0px; }}"
        )
        sw_v = QVBoxLayout(stage_well)
        sw_v.setContentsMargins(6, 6, 6, 6)
        self.preview = ProgressBarPreviewWidget(self)
        sw_v.addWidget(self.preview)
        pv.addWidget(stage_well)
        right_panel.addWidget(prev_card)

        self.preset_bar = StylePresetBar(
            self.main_app,
            "progress_bar",
            self._capture_style_preset,
            self._apply_style_preset,
        )
        right_panel.addWidget(self.preset_bar)

        self.tabs = QTabWidget()
        self.tabs.setIconSize(QSize(15, 15))

        def _make_scroll_tab():
            sc = QScrollArea()
            sc.setWidgetResizable(True)
            sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            sc.setStyleSheet("QScrollArea { border: none; background: transparent; }")
            w = QWidget()
            w.setObjectName("ytsc_scroll_host")
            w.setStyleSheet("#ytsc_scroll_host { background: transparent; }")
            lay = QVBoxLayout(w)
            lay.setContentsMargins(4, 10, 14, 8)
            lay.setSpacing(10)
            sc.setWidget(w)
            return sc, lay

        # Tab 1: 目標與計算來源
        tab1, t1_v = _make_scroll_tab()
        c_goal, cg_v, cg_hdr = _make_sec_card("goal", "amber", "目標數值與達標設定", ACCENT_YELLOW)
        self.lbl_timestamp = QLabel("建立時間：無")
        self.lbl_timestamp.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px;")
        cg_hdr.addWidget(self.lbl_timestamp)

        row_g1 = QHBoxLayout()
        row_g1.setSpacing(10)
        c1 = QVBoxLayout()
        c1.setSpacing(3)
        l1 = QLabel("進度條名稱")
        l1.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED}; font-weight: bold;")
        self.edit_title = QLineEdit()
        self.edit_title.setFixedHeight(32)
        c1.addWidget(l1)
        c1.addWidget(self.edit_title)

        c2 = QVBoxLayout()
        c2.setSpacing(3)
        l2 = QLabel("目標金額 (NT$)")
        l2.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED}; font-weight: bold;")
        self.spin_target = QSpinBox()
        self.spin_target.setRange(1, 9999999)
        self.spin_target.setFixedHeight(32)
        c2.addWidget(l2)
        c2.addWidget(self.spin_target)

        c3 = QVBoxLayout()
        c3.setSpacing(3)
        l3 = QLabel("起始墊底金額 (NT$)")
        l3.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED}; font-weight: bold;")
        self.spin_base = QSpinBox()
        self.spin_base.setRange(0, 9999999)
        self.spin_base.setFixedHeight(32)
        c3.addWidget(l3)
        c3.addWidget(self.spin_base)

        row_g1.addLayout(c1, 2)
        row_g1.addLayout(c2, 1)
        row_g1.addLayout(c3, 1)
        cg_v.addLayout(row_g1)

        row_g2 = QHBoxLayout()
        row_g2.setSpacing(10)
        c4 = QVBoxLayout()
        c4.setSpacing(3)
        l4 = QLabel("達標提示文字（留空則維持原標題）")
        l4.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED}; font-weight: bold;")
        self.edit_reached = QLineEdit()
        self.edit_reached.setFixedHeight(32)
        self.edit_reached.setPlaceholderText("例如：目標達成！感謝大家的支持")
        c4.addWidget(l4)
        c4.addWidget(self.edit_reached)

        c5 = QVBoxLayout()
        c5.setSpacing(3)
        l5 = QLabel("數字跳動動畫")
        l5.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED}; font-weight: bold;")
        self.combo_anim_style = QComboBox()
        self.combo_anim_style.setFixedHeight(32)
        self.combo_anim_style.setToolTip("滑鼠停在下拉選單或選項上即可即時循環預覽該動畫")
        for key, label in ANIM_STYLE_OPTIONS:
            self.combo_anim_style.addItem(label, key)
        self.combo_anim_style.currentIndexChanged.connect(self.on_anim_style_changed)
        attach_number_anim_hover_preview(
            self.combo_anim_style,
            get_prefix=lambda: "NT$ ",
            step=100,
            use_commas=True,
        )
        c5.addWidget(l5)
        c5.addWidget(self.combo_anim_style)

        row_g2.addLayout(c4, 2)
        row_g2.addLayout(c5, 1)
        cg_v.addLayout(row_g2)
        t1_v.addWidget(c_goal)

        # 直播場次來源選擇與即時明細（讓使用者清楚查看並切換計算哪一場直播的收益）
        c_sess, csess_v, _csess_h = _make_sec_card("calendar", "cyan", "計算的直播場次（收益來源）", TEXT_PRIMARY)
        sess_row = QHBoxLayout()
        sess_row.setSpacing(8)
        self.combo_stream_scope = QComboBox()
        self.combo_stream_scope.setFixedHeight(32)
        self.combo_stream_scope.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.combo_stream_scope.setMinimumContentsLength(10)
        self.combo_stream_scope.wheelEvent = lambda e: e.ignore()
        self.combo_stream_scope.currentIndexChanged.connect(self.update_preview)
        btn_refresh_sess = QPushButton(" 重整場次")
        btn_refresh_sess.setIcon(get_duotone_icon("refresh", 13, "cyan"))
        btn_refresh_sess.setIconSize(QSize(13, 13))
        btn_refresh_sess.setFixedHeight(32)
        btn_refresh_sess.setCursor(Qt.PointingHandCursor)
        btn_refresh_sess.clicked.connect(self._refresh_session_scope_combo)
        sess_row.addWidget(self.combo_stream_scope, 1)
        sess_row.addWidget(btn_refresh_sess)
        csess_v.addLayout(sess_row)

        self.lbl_stream_summary = QLabel("統計範圍：尚未載入")
        self.lbl_stream_summary.setWordWrap(True)
        self.lbl_stream_summary.setStyleSheet(
            f"font-size: 12px; color: {TEXT_SUB}; background-color: {BG_CRUST}; "
            f"border: 1px solid {BORDER_SUBTLE}; border-left: 2px solid #c8b9a6; "
            f"border-radius: 0px; padding: 7px 10px;"
        )
        csess_v.addWidget(self.lbl_stream_summary)
        t1_v.addWidget(c_sess)

        c_src, csrc_v, _csrc_h = _make_sec_card("revenue", "green", "納入計算的贊助平台", TEXT_PRIMARY)
        src_grid = QGridLayout()
        src_grid.setSpacing(10)
        self.chk_src_yt_sc = QCheckBox("YouTube SuperChat")
        self.chk_src_yt_gift = QCheckBox("YouTube 會員 / 贈訂")
        self.chk_src_twitch = QCheckBox("Twitch 小奇點 / 訂閱")
        self.chk_src_ecpay = QCheckBox("綠界 ECPay")
        self.chk_src_hivebee = QCheckBox("蜂巢 HiveBee")
        self.chk_src_bmac = QCheckBox("Buy Me a Coffee")
        for idx, chk in enumerate(
            (
                self.chk_src_yt_sc,
                self.chk_src_yt_gift,
                self.chk_src_twitch,
                self.chk_src_ecpay,
                self.chk_src_hivebee,
                self.chk_src_bmac,
            )
        ):
            src_grid.addWidget(chk, idx // 2, idx % 2)
        csrc_v.addLayout(src_grid)
        t1_v.addWidget(c_src)
        t1_v.addStretch()

        # Tab 2: 外觀與漸層色彩
        tab2, t2_v = _make_scroll_tab()
        c_dim, cdim_v, _cdim_h = _make_sec_card("layers", "cyan", "進度條尺寸與圓角", TEXT_PRIMARY)
        dim_h = QHBoxLayout()
        dim_h.setSpacing(12)
        self.ctrl_w = LabeledSliderWidget("寬度 W", 200, 1500, 600)
        self.ctrl_h = LabeledSliderWidget("高度 H", 20, 200, 40)
        self.ctrl_radius = LabeledSliderWidget("圓角 Radius", 0, 100, 20)
        dim_h.addWidget(self.ctrl_w, 1)
        dim_h.addWidget(self.ctrl_h, 1)
        dim_h.addWidget(self.ctrl_radius, 1)
        cdim_v.addLayout(dim_h)
        t2_v.addWidget(c_dim)

        c_col, ccol_v, _ccol_h = _make_sec_card("palette", "blue", "字體、底槽與進度漸層", ACCENT_BLUE)
        font_h = QHBoxLayout()
        font_h.setSpacing(8)
        font_h.addWidget(QLabel("字型："))
        self.combo_font = QComboBox()
        self.combo_font.setFixedHeight(32)
        self.combo_font.addItems(QFontDatabase().families())
        font_h.addWidget(self.combo_font, 1)

        font_h.addWidget(QLabel("大小："))
        self.spin_font_size = QSpinBox()
        self.spin_font_size.setFixedHeight(32)
        self.spin_font_size.setRange(10, 80)
        font_h.addWidget(self.spin_font_size)

        self.chk_shadow = QCheckBox("文字陰影")
        self.btn_bg_color = QPushButton("空底槽色")
        self.btn_bg_color.setFixedHeight(32)
        self.btn_bg_color.clicked.connect(self.pick_bg)
        self.btn_txt_color = QPushButton("字體顏色")
        self.btn_txt_color.setFixedHeight(32)
        self.btn_txt_color.clicked.connect(self.pick_txt)
        font_h.addWidget(self.chk_shadow)
        font_h.addWidget(self.btn_bg_color)
        font_h.addWidget(self.btn_txt_color)
        ccol_v.addLayout(font_h)

        lbl_grad = QLabel("進度條漸層色帶（點擊色點調整顏色，雙擊色帶新增節點）")
        lbl_grad.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
        self.grad_bar = GradientBarWidget()
        ccol_v.addWidget(lbl_grad)
        ccol_v.addWidget(self.grad_bar)
        t2_v.addWidget(c_col)
        t2_v.addStretch()

        # Tab 3: 裝飾貼紙 (立繪 / 外框)
        tab3, t3_v = _make_scroll_tab()
        c_st, cst_v, cst_hdr = _make_sec_card("sparkle", "purple", "裝飾貼紙（立繪 / 進度條外框）", TEXT_PRIMARY)
        self.chk_st_front = QCheckBox("疊在進度條最上層")
        cst_hdr.addWidget(self.chk_st_front)

        st_pick_h = QHBoxLayout()
        st_pick_h.setSpacing(8)
        self.lbl_sticker_path = QLineEdit()
        self.lbl_sticker_path.setFixedHeight(32)
        self.lbl_sticker_path.setPlaceholderText("選擇透明 PNG 立繪或外框圖片...")
        self.lbl_sticker_path.setReadOnly(True)
        self.btn_pick_st = QPushButton(" 選擇圖片")
        self.btn_pick_st.setIcon(get_duotone_icon("upload", 14, "blue"))
        self.btn_pick_st.setIconSize(QSize(14, 14))
        self.btn_pick_st.setFixedHeight(32)
        self.btn_pick_st.setStyleSheet(PRIMARY_BTN_STYLE)
        self.btn_pick_st.clicked.connect(self.pick_sticker)
        self.btn_clear_st = QPushButton("清空")
        self.btn_clear_st.setFixedHeight(32)
        self.btn_clear_st.clicked.connect(self._clear_sticker)
        st_pick_h.addWidget(self.lbl_sticker_path, 1)
        st_pick_h.addWidget(self.btn_pick_st)
        st_pick_h.addWidget(self.btn_clear_st)
        cst_v.addLayout(st_pick_h)

        st_sl_h = QHBoxLayout()
        st_sl_h.setSpacing(12)
        self.ctrl_st_x = LabeledSliderWidget("X 偏移", -500, 1500, -30)
        self.ctrl_st_y = LabeledSliderWidget("Y 偏移", -300, 500, -30)
        self.ctrl_st_size = LabeledSliderWidget("貼紙大小", 20, 1500, 100)
        st_sl_h.addWidget(self.ctrl_st_x, 1)
        st_sl_h.addWidget(self.ctrl_st_y, 1)
        st_sl_h.addWidget(self.ctrl_st_size, 1)
        cst_v.addLayout(st_sl_h)
        t3_v.addWidget(c_st)
        t3_v.addStretch()

        self.tabs.addTab(tab1, get_duotone_icon("goal", 15, "amber"), " 目標與來源")
        self.tabs.addTab(tab2, get_duotone_icon("palette", 15, "blue"), " 外觀與漸層")
        self.tabs.addTab(tab3, get_duotone_icon("sparkle", 15, "purple"), " 裝飾貼紙")
        right_panel.addWidget(self.tabs, 1)

        main_layout.addWidget(left_card, 0)
        main_layout.addLayout(right_panel, 1)

        for sig in (
            self.edit_title.textChanged,
            self.spin_target.valueChanged,
            self.spin_base.valueChanged,
            self.edit_reached.textChanged,
            self.chk_src_yt_sc.stateChanged,
            self.chk_src_yt_gift.stateChanged,
            self.chk_src_twitch.stateChanged,
            self.chk_src_ecpay.stateChanged,
            self.chk_src_hivebee.stateChanged,
            self.chk_src_bmac.stateChanged,
            self.ctrl_w.valueChanged,
            self.ctrl_h.valueChanged,
            self.ctrl_radius.valueChanged,
            self.combo_font.currentIndexChanged,
            self.spin_font_size.valueChanged,
            self.chk_shadow.stateChanged,
            self.grad_bar.gradientChanged,
            self.chk_st_front.stateChanged,
            self.ctrl_st_x.valueChanged,
            self.ctrl_st_y.valueChanged,
            self.ctrl_st_size.valueChanged,
        ):
            sig.connect(self.update_preview)

        self.refresh_list()

    def _clear_sticker(self) -> None:
        self.lbl_sticker_path.clear()
        self.update_preview()

    def get_pbs(self) -> list:
        cfg = self.main_app.get_active_profile()
        pbs = cfg.setdefault("progress_bars", [])
        if not pbs:
            pb = {
                "title": "今日目標",
                "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "target": 10000,
                "base_amt": 0,
                "reached_text": "GOAL REACHED  ·  目標達成",
                "sources": ["yt_sc", "yt_gift", "twitch", "ecpay", "hivebee", "bmac"],
            }
            pb.update(get_default_preset_data("progress_bar"))
            pbs.append(pb)
            cfg["pb_active_index"] = 0
        return pbs

    _STYLE_PRESET_KEYS = (
        "frame_style", "border_color", "w", "h", "corner_radius", "bg_color", "grad_stops",
        "font", "font_size", "text_color", "enable_shadow",
        "anim_style", "sticker_path", "st_x", "st_y", "st_size", "st_front",
    )

    def _capture_style_preset(self) -> dict:
        if not self.current_pb_data:
            return {}
        self.save_to_current_pb_memory()
        return {k: copy.deepcopy(self.current_pb_data.get(k)) for k in self._STYLE_PRESET_KEYS if k in self.current_pb_data}

    def _apply_style_preset(self, data: dict) -> None:
        if not self.current_pb_data:
            return
        for k in self._STYLE_PRESET_KEYS:
            if k in data:
                self.current_pb_data[k] = copy.deepcopy(data[k])
        self.load_selected_pb()
        self.main_app.save_config()
        if getattr(self.main_app, "pb_window", None):
            self.main_app.pb_window.update_progress()

    def refresh_list(self) -> None:
        self.is_loading = True
        self.list_widget.clear()
        pbs = self.get_pbs()
        for pb in pbs:
            self.list_widget.addItem(f"{pb.get('title', '未命名')} ({pb.get('created_at', '')[:10]})")

        cfg = self.main_app.get_active_profile()
        idx = cfg.get("pb_active_index", 0)
        if pbs and 0 <= idx < len(pbs):
            self.list_widget.setCurrentRow(idx)
        self.is_loading = False
        self.load_selected_pb()

    def load_selected_pb(self) -> None:
        if self.is_loading:
            return
        idx = self.list_widget.currentRow()
        pbs = self.get_pbs()
        if not pbs or not (0 <= idx < len(pbs)):
            self.current_pb_data = None
            self.preview.update()
            return

        self.is_loading = True
        pb = pbs[idx]
        self.current_pb_data = pb
        self.main_app.get_active_profile()["pb_active_index"] = idx

        self.edit_title.setText(pb.get("title", "今日目標"))
        self.spin_target.setValue(pb.get("target", 10000))
        self.spin_base.setValue(pb.get("base_amt", 0))
        self.edit_reached.setText(pb.get("reached_text", "GOAL REACHED  ·  目標達成"))
        self.lbl_timestamp.setText(f"建立時間：{pb.get('created_at', '無')}")
        a_idx = self.combo_anim_style.findData(pb.get("anim_style", "roll"))
        self.combo_anim_style.setCurrentIndex(a_idx if a_idx >= 0 else 0)

        self._refresh_session_scope_combo(selected_value=pb.get("session_filter", SESSION_FILTER_SINCE_CREATED))

        srcs = pb.get("sources", ["yt_sc", "yt_gift", "twitch", "ecpay", "hivebee", "bmac"])
        self.chk_src_yt_sc.setChecked("yt_sc" in srcs)
        self.chk_src_yt_gift.setChecked("yt_gift" in srcs)
        self.chk_src_twitch.setChecked("twitch" in srcs)
        self.chk_src_ecpay.setChecked("ecpay" in srcs)
        self.chk_src_hivebee.setChecked("hivebee" in srcs)
        self.chk_src_bmac.setChecked("bmac" in srcs)

        self.ctrl_w.setValue(pb.get("w", 600))
        self.ctrl_h.setValue(pb.get("h", 40))
        self.ctrl_radius.setValue(pb.get("corner_radius", 20))

        from preset_styles import resolve_bundled_default_font
        _pb_font = pb.get("font") or resolve_bundled_default_font()
        idx_font = self.combo_font.findText(_pb_font)
        if idx_font < 0 and _pb_font in ("源樣明體月 SB", "GenYoMin2 TW SB", "GenYoMin2 TW"):
            idx_font = self.combo_font.findText(resolve_bundled_default_font())
        if idx_font >= 0:
            self.combo_font.setCurrentIndex(idx_font)
        self.spin_font_size.setValue(pb.get("font_size", 24))
        self.chk_shadow.setChecked(pb.get("enable_shadow", True))
        self.grad_bar.set_stops(pb.get("grad_stops", [[0.0, "#00ffcc"], [1.0, "#0066ff"]]))

        self.lbl_sticker_path.setText(pb.get("sticker_path", ""))
        self.ctrl_st_x.setValue(pb.get("st_x", -30))
        self.ctrl_st_y.setValue(pb.get("st_y", -30))
        self.ctrl_st_size.setValue(pb.get("st_size", 100))
        self.chk_st_front.setChecked(pb.get("st_front", True))

        self.is_loading = False
        created_at = pb.get("created_at", "1970-01-01 00:00:00")
        allowed_sources = pb.get("sources", ["yt_sc", "yt_gift", "twitch", "ecpay", "hivebee", "bmac"])
        session_filter = pb.get("session_filter", SESSION_FILTER_SINCE_CREATED)
        cur_sid = getattr(self.main_app, "current_session_id", "")
        total = calculate_progress_total(
            self.main_app.revenue_records,
            created_at,
            allowed_sources,
            session_filter=session_filter,
            current_session_id=cur_sid,
        )
        self.preview.reset_anim_snap(total + int(pb.get("base_amt", 0)))
        self._update_stream_source_labels()
        self.update_preview()
        if getattr(self.main_app, "pb_window", None):
            self.main_app.pb_window.update_progress()

    def _refresh_session_scope_combo(self, selected_value: str = None) -> None:
        if not hasattr(self, "combo_stream_scope"):
            return
        target_val = selected_value
        if target_val is None:
            target_val = self.combo_stream_scope.currentData() or (
                self.current_pb_data.get("session_filter", SESSION_FILTER_SINCE_CREATED)
                if self.current_pb_data
                else SESSION_FILTER_SINCE_CREATED
            )
        cur_sid = str(getattr(self.main_app, "current_session_id", "") or "").strip()
        cur_title = str(getattr(self.main_app, "current_session_title", "") or "").strip()
        created_str = (self.current_pb_data.get("created_at", "")[:16] if self.current_pb_data else "")

        self.combo_stream_scope.blockSignals(True)
        self.combo_stream_scope.clear()
        since_lbl = f"建立後全部直播（預設 · 自 {created_str} 起）" if created_str else "建立後全部直播（預設）"
        self.combo_stream_scope.addItem(since_lbl, SESSION_FILTER_SINCE_CREATED)
        live_hint = f" · {cur_title}" if cur_title else (f" · {cur_sid}" if cur_sid else "")
        self.combo_stream_scope.addItem(f"目前連線中的直播（即時追蹤{live_hint}）", SESSION_FILTER_CURRENT_LIVE)

        sessions = collect_progress_sessions(self.main_app)
        seen_ids = set()
        for s in sessions:
            sid = s["session_id"]
            seen_ids.add(sid)
            d_tag = f"[{s['date']}] " if s.get("date") else ""
            cur_tag = " [進行中]" if sid == cur_sid else ""
            title_s = s["title"]
            if len(title_s) > 30:
                title_s = title_s[:29] + "…"
            item_text = f"{d_tag}{title_s}{cur_tag}  ·  NT$ {s['total_twd']:,}（{s['count']} 筆）"
            self.combo_stream_scope.addItem(item_text, sid)

        if (
            target_val
            and target_val not in (SESSION_FILTER_SINCE_CREATED, SESSION_FILTER_CURRENT_LIVE)
            and target_val not in seen_ids
        ):
            self.combo_stream_scope.addItem(f"已鎖定場次 ({target_val})", target_val)

        idx = self.combo_stream_scope.findData(target_val)
        self.combo_stream_scope.setCurrentIndex(idx if idx >= 0 else 0)
        self.combo_stream_scope.blockSignals(False)
        self._update_stream_source_labels()

    def _update_stream_source_labels(self) -> None:
        if not self.current_pb_data:
            return
        badge, detail, _ = describe_progress_source(self.main_app, self.current_pb_data)
        if hasattr(self, "lbl_preview_source"):
            self.lbl_preview_source.setText(badge)
        if hasattr(self, "lbl_stream_summary"):
            self.lbl_stream_summary.setText(detail)

    def add_pb(self) -> None:
        text, ok = QInputDialog.getText(self, "新增進度條", "請輸入進度條名稱 (例如：新麥克風目標)：")
        if ok and text.strip():
            new_pb = {
                "title": text.strip(),
                "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "target": 10000,
                "base_amt": 0,
                "reached_text": "GOAL REACHED  ·  目標達成",
                "sources": ["yt_sc", "yt_gift", "twitch", "ecpay", "hivebee", "bmac"],
            }
            new_pb.update(get_default_preset_data("progress_bar"))
            pbs = self.get_pbs()
            pbs.append(new_pb)
            self.main_app.get_active_profile()["pb_active_index"] = len(pbs) - 1
            self.main_app.save_config()
            self.refresh_list()

    def delete_pb(self) -> None:
        idx = self.list_widget.currentRow()
        pbs = self.get_pbs()
        if 0 <= idx < len(pbs):
            reply = QMessageBox.question(
                self,
                "刪除進度條",
                f"確定要刪除「{pbs[idx].get('title')}」嗎？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply == QMessageBox.Yes:
                pbs.pop(idx)
                self.main_app.get_active_profile()["pb_active_index"] = max(0, idx - 1)
                self.main_app.save_config()
                self.refresh_list()

    def pick_bg(self) -> None:
        if not self.current_pb_data:
            return
        c = QColorDialog.getColor(QColor(self.current_pb_data.get("bg_color", "#11111b")), self)
        if c.isValid():
            self.current_pb_data["bg_color"] = c.name()
            self.update_preview()

    def pick_txt(self) -> None:
        if not self.current_pb_data:
            return
        c = QColorDialog.getColor(QColor(self.current_pb_data.get("text_color", "#ffffff")), self)
        if c.isValid():
            self.current_pb_data["text_color"] = c.name()
            self.update_preview()

    def pick_sticker(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "選擇裝飾貼紙", "", "Images (*.png *.webp *.gif)")
        if p:
            self.lbl_sticker_path.setText(p.replace("\\", "/"))
            self.update_preview()

    def _get_current_preview_val(self) -> int:
        pb = self.current_pb_data
        if not pb:
            return 0
        created_at = pb.get("created_at", "1970-01-01 00:00:00")
        allowed_sources = pb.get("sources", ["yt_sc", "yt_gift", "twitch", "ecpay", "hivebee", "bmac"])
        session_filter = pb.get("session_filter", SESSION_FILTER_SINCE_CREATED)
        cur_sid = getattr(self.main_app, "current_session_id", "")
        total = calculate_progress_total(
            self.main_app.revenue_records,
            created_at,
            allowed_sources,
            session_filter=session_filter,
            current_session_id=cur_sid,
        )
        return total + int(pb.get("base_amt", 0))

    def on_anim_style_changed(self) -> None:
        if self.is_loading or not self.current_pb_data:
            return
        style = self.combo_anim_style.currentData() or "roll"
        self.current_pb_data["anim_style"] = style
        self.preview.trigger_value_animation(self._get_current_preview_val(), style=style, force_replay=True)

    def update_preview(self, *args) -> None:
        if not self.is_loading and self.current_pb_data:
            self.save_to_current_pb_memory()
            self._update_stream_source_labels()
            self.preview.trigger_value_animation(
                self._get_current_preview_val(),
                style=self.current_pb_data.get("anim_style", "roll"),
            )
            pb_win = getattr(self.main_app, "pb_window", None)
            if pb_win and pb_win.isVisible():
                pb_win.update_progress()

    def save_to_current_pb_memory(self) -> None:
        pb = self.current_pb_data
        pb["title"] = self.edit_title.text()
        pb["target"] = self.spin_target.value()
        pb["base_amt"] = self.spin_base.value()
        pb["reached_text"] = self.edit_reached.text()
        pb["anim_style"] = self.combo_anim_style.currentData() or "roll"
        if hasattr(self, "combo_stream_scope"):
            pb["session_filter"] = self.combo_stream_scope.currentData() or SESSION_FILTER_SINCE_CREATED

        srcs = []
        if self.chk_src_yt_sc.isChecked():
            srcs.append("yt_sc")
        if self.chk_src_yt_gift.isChecked():
            srcs.append("yt_gift")
        if self.chk_src_twitch.isChecked():
            srcs.append("twitch")
        if self.chk_src_ecpay.isChecked():
            srcs.append("ecpay")
        if self.chk_src_hivebee.isChecked():
            srcs.append("hivebee")
        if self.chk_src_bmac.isChecked():
            srcs.append("bmac")
        pb["sources"] = srcs

        pb["w"] = self.ctrl_w.value()
        pb["h"] = self.ctrl_h.value()
        pb["corner_radius"] = self.ctrl_radius.value()
        pb["font"] = self.combo_font.currentText()
        pb["font_size"] = self.spin_font_size.value()
        pb["enable_shadow"] = self.chk_shadow.isChecked()
        pb["grad_stops"] = self.grad_bar.get_stops()
        pb["sticker_path"] = self.lbl_sticker_path.text()
        pb["st_x"] = self.ctrl_st_x.value()
        pb["st_y"] = self.ctrl_st_y.value()
        pb["st_size"] = self.ctrl_st_size.value()
        pb["st_front"] = self.chk_st_front.isChecked()

    def save_and_apply(self) -> None:
        if not self.current_pb_data:
            ToastNotification("⚠️ 請先點擊左下角的「➕ 新增進度條」！", self)
            return

        self.save_to_current_pb_memory()
        curr = self.list_widget.currentRow()
        self.main_app.get_active_profile()["pb_active_index"] = curr
        self.main_app.save_config()

        if curr >= 0 and self.list_widget.item(curr):
            self.list_widget.item(curr).setText(
                f"{self.current_pb_data.get('title')} ({self.current_pb_data.get('created_at', '')[:10]})"
            )

        pb_win = getattr(self.main_app, "pb_window", None)
        if not pb_win or not pb_win.isVisible():
            self.main_app.toggle_pb_obs()
            ToastNotification("🚀 已儲存設定，並為您開啟 OBS 進度條視窗！", self)
        else:
            pb_win.update_progress()
            ToastNotification("✅ 進度條設定已儲存並同步至 OBS！", self)
