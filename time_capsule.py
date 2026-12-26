"""
「觀眾時光膠囊」— 跨場次記憶火漆信封 (YTSC Studio v1.1)：
1. TimeCapsuleEngine    — 觀眾在聊天室打「!膠囊 內容」即封存入 audience.db，解封時間完全由主播統一鎖定（固定天數或指定紀念日）；到期後當該觀眾再次進台發言瞬間自動拆封播報
2. OBSTimeCapsuleWindow — 60 FPS 火漆封蠟信封拆封動畫 OBS 浮窗（[OBS 畫面] 觀眾時光膠囊）
3. TimeCapsuleDialog    — 膠囊檔案室（待解封 / 已解封管理、統一解封日排程、立即提前拆封、重播、手動封存與設定）
"""
from datetime import datetime, timedelta
import math
import os
import re
import time
from typing import List, Optional, Tuple

from PyQt5.QtCore import QDate, QObject, QPoint, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import (
    QColor,
    QFont,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QRadialGradient,
)
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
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

WAX_SEAL_THEMES: List[Tuple[str, str, str, str]] = [
    ("crimson", "古典緋紅火漆（經典）", "#9e3338", "#e5c589"),
    ("gold", "香檳金箔火漆", "#b58d3d", "#fff2cc"),
    ("forest", "松針墨綠火漆", "#2f5d4b", "#d9c79e"),
    ("navy", "午夜靛藍火漆", "#2d4266", "#cfdcf2"),
    ("plum", "乾燥玫瑰火漆", "#854a5c", "#f0d4dc"),
]

LOCK_MODE_OPTIONS: List[Tuple[str, str]] = [
    ("fixed_days", "統一固定天數"),
    ("fixed_date", "統一指定日期"),
]


def get_time_capsule_cfg(main_app) -> dict:
    prof = (
        main_app.get_active_profile()
        if main_app and hasattr(main_app, "get_active_profile") and hasattr(main_app, "active_slot")
        else {}
    )
    cfg = prof.setdefault("time_capsule_cfg", {})
    default_unlock_date = (datetime.now() + timedelta(days=30)).strftime("%Y-%m-%d")
    defaults = {
        "enabled": True,
        "command": "!膠囊",
        "lock_mode": "fixed_days",
        "default_days": 7,
        "unlock_date": default_unlock_date,
        "display_seconds": 9,
        "show_seal_confirm": True,
        "wax_color_key": "crimson",
        "frame_style": "ed_gallery",
        "bg_color": "#f4f1ea",
        "border_color": "#c6bfb2",
        "accent_color": "#9e3338",
        "text_color": "#1e1d1b",
        "muted_color": "#746e64",
        "font_family": resolve_bundled_default_font(),
        "bg_opacity": 96,
    }
    for k, v in defaults.items():
        if k not in cfg:
            cfg[k] = v
    return cfg


def _resolve_wax_colors(key: str) -> Tuple[str, str]:
    for k, _label, wax, gold in WAX_SEAL_THEMES:
        if k == key:
            return wax, gold
    return WAX_SEAL_THEMES[0][2], WAX_SEAL_THEMES[0][3]


def _parse_capsule_command(raw_msg: str, cmd_prefix: str) -> Optional[str]:
    """解析觀眾封存指令（時間完全由主播鎖定，不接受觀眾自訂天數）。"""
    text = str(raw_msg or "").strip()
    prefixes = [p.strip() for p in re.split(r"[,，、\s]+", str(cmd_prefix or "!膠囊")) if p.strip()]
    if not prefixes:
        prefixes = ["!膠囊"]
    matched_rest = None
    low = text.lower()
    for pfx in prefixes:
        if low.startswith(pfx.lower()):
            after = text[len(pfx):]
            if not after or after[0].isspace() or after[0] in (":", "："):
                matched_rest = after.lstrip(" :：")
                break
    if matched_rest is None:
        return None
    body = matched_rest.strip()
    if not body:
        return None
    return body[:220]


class TimeCapsuleEngine(QObject):
    """管理時光膠囊封存、到期自動偵測解封與 OBS 動畫排隊佇列"""

    queue_updated = pyqtSignal()
    capsules_changed = pyqtSignal()
    config_changed = pyqtSignal()

    def __init__(self, main_app):
        super().__init__(main_app if isinstance(main_app, QObject) else None)
        self.main_app = main_app
        self.active_event: Optional[dict] = None
        self.pending_queue: List[dict] = []
        self._checked_viewers_this_session = set()

    def cfg(self) -> dict:
        return get_time_capsule_cfg(self.main_app)

    def _db(self):
        return getattr(self.main_app, "audience_db", None)

    def _enqueue_event(self, ev: dict) -> None:
        if self.active_event is None:
            ev["started_at"] = time.monotonic()
            self.active_event = ev
        else:
            self.pending_queue.append(ev)
        self.queue_updated.emit()

    def advance_if_done(self, now: Optional[float] = None) -> None:
        if self.active_event is None:
            return
        t = time.monotonic() if now is None else now
        dur = float(self.active_event.get("total_duration", 10.5))
        if t - float(self.active_event.get("started_at", t)) >= dur:
            if self.pending_queue:
                nxt = self.pending_queue.pop(0)
                nxt["started_at"] = t
                self.active_event = nxt
            else:
                self.active_event = None
            self.queue_updated.emit()

    def handle_chat_message(
        self,
        viewer_key: str,
        display_name: str,
        message: str,
        platform: str = "YouTube",
        avatar_url: str = "",
    ) -> None:
        cfg = self.cfg()
        if not cfg.get("enabled", True):
            return
        db = self._db()
        vkey = str(viewer_key or "")
        disp = format_display_name(str(display_name or "觀眾"))

        # 1. 先檢查這位觀眾是否有已到期的時光膠囊（踏入直播間第一句話立即自動拆封！）
        if db is not None and vkey:
            try:
                due_list = db.pop_due_time_capsules(vkey)
            except Exception:
                due_list = []
            if due_list:
                for cap in due_list:
                    self.play_unseal(cap)
                self.capsules_changed.emit()

        # 2. 解析是否為封存新膠囊指令（如：!膠囊 寫給未來的話；解封時間完全由主播統一鎖定）
        body = _parse_capsule_command(
            message,
            str(cfg.get("command", "!膠囊")),
        )
        if body is None:
            return
        if db is not None and vkey:
            lock_mode = str(cfg.get("lock_mode", "fixed_days") or "fixed_days")
            unlock_at_arg = ""
            days_arg = max(1, min(3650, int(cfg.get("default_days", 7) or 7)))
            if lock_mode == "fixed_date":
                ud = str(cfg.get("unlock_date", "") or "").strip()
                if ud:
                    unlock_at_arg = f"{ud[:10]} 00:00:00"
            cap = db.create_time_capsule(
                viewer_key=vkey,
                display_name=disp,
                message=body,
                delay_days=days_arg,
                platform=platform,
                avatar_url=avatar_url,
                unlock_at=unlock_at_arg,
            )
            if cap:
                self.capsules_changed.emit()
                if cfg.get("show_seal_confirm", True):
                    self.play_seal_confirm(cap)

    def play_unseal(self, capsule: dict) -> None:
        disp_s = max(4, min(30, int(self.cfg().get("display_seconds", 9) or 9)))
        ev = {
            "kind": "unseal",
            "capsule": dict(capsule),
            "display_seconds": float(disp_s),
            "total_duration": 1.6 + float(disp_s) + 0.75,
        }
        self._enqueue_event(ev)

    def play_seal_confirm(self, capsule: dict) -> None:
        ev = {
            "kind": "sealed",
            "capsule": dict(capsule),
            "display_seconds": 3.4,
            "total_duration": 4.4,
        }
        self._enqueue_event(ev)

    def play_demo_unseal(self) -> None:
        now = datetime.now()
        demo = {
            "id": 0,
            "viewer_key": "demo_capsule",
            "display_name": "星光旅人",
            "platform": "YouTube",
            "message": "給一個月後的自己：希望面試順利上岸！到時候一定要再回來這間直播間聽你唱歌報喜。",
            "created_at": "2026-11-26 22:15:00",
            "unlock_at": now.strftime("%Y-%m-%d %H:%M:%S"),
            "opened_at": now.strftime("%Y-%m-%d %H:%M:%S"),
            "delay_days": 30,
            "status": "opened",
        }
        # 試播直接覆蓋當前畫面，立即看效果
        self.active_event = None
        self.play_unseal(demo)

    def play_demo_seal_confirm(self) -> None:
        now = datetime.now()
        demo = {
            "id": 0,
            "viewer_key": "demo_seal",
            "display_name": "夜空聽眾",
            "platform": "YouTube",
            "message": "（已加密封存）",
            "created_at": now.strftime("%Y-%m-%d %H:%M:%S"),
            "unlock_at": now.strftime("%Y-%m-%d %H:%M:%S"),
            "delay_days": 14,
            "status": "sealed",
        }
        self.active_event = None
        self.play_seal_confirm(demo)


def _ease_out_cubic(t: float) -> float:
    x = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - x) ** 3


def _draw_wax_seal(p: QPainter, center: QPointF, radius: float, wax_hex: str, gold_hex: str, crack_t: float = 0.0) -> None:
    """高質感立體浮雕火漆封蠟：柔順自然融蠟邊緣 ＋ 內凹壓印深井 ＋ 浮雕星月徽章"""
    p.save()
    p.translate(center)
    wax = QColor(wax_hex)
    if not wax.isValid():
        wax = QColor("#9e3338")
    gold = QColor(gold_hex)
    if not gold.isValid():
        gold = QColor("#e5c589")

    # 1. 平滑柔順的液態融蠟外緣（96 點低頻有機自然隆起，絕無鋸齒疙瘩）
    outer = QPainterPath()
    steps = 96
    for i in range(steps + 1):
        ang = (i / steps) * math.tau
        # 柔和自然的融蠟流動感（低頻雙諧波）
        wobble = (
            1.0
            + 0.042 * math.sin(ang * 2.0 + 0.55)
            + 0.028 * math.cos(ang * 3.0 - 0.9)
            + 0.012 * math.sin(ang * 5.0 + 1.2)
        )
        rx = math.cos(ang) * radius * wobble
        ry = math.sin(ang) * radius * wobble
        if i == 0:
            outer.moveTo(rx, ry)
        else:
            outer.lineTo(rx, ry)
    outer.closeSubpath()

    # 2. 兩層柔和紙面接觸陰影（遠柔影＋近緊影）
    p.setPen(Qt.NoPen)
    for dx, dy, sc_s, alpha_s in ((1.8, 3.0, 1.03, 34), (0.8, 1.5, 1.01, 56)):
        p.save()
        p.translate(dx, dy)
        p.scale(sc_s, sc_s)
        p.setBrush(QColor(24, 16, 14, alpha_s))
        p.drawPath(outer)
        p.restore()

    # 3. 隆起外緣融蠟本體（左上方柔光＋右下方天鵝絨深陰影）
    outer_grad = QRadialGradient(QPointF(-radius * 0.30, -radius * 0.32), radius * 1.45)
    outer_grad.setColorAt(0.0, wax.lighter(132))
    outer_grad.setColorAt(0.45, wax)
    outer_grad.setColorAt(0.82, wax.darker(126))
    outer_grad.setColorAt(1.0, wax.darker(162))
    p.setBrush(outer_grad)
    p.setPen(QPen(wax.darker(170), 0.75))
    p.drawPath(outer)

    # 左上融蠟隆起高光弧（真實蠟質柔光反射）
    rim_r = radius * 0.86
    p.setBrush(Qt.NoBrush)
    hl_c = QColor(255, 244, 232, 82)
    p.setPen(QPen(hl_c, max(1.2, radius * 0.085), Qt.SolidLine, Qt.RoundCap))
    p.drawArc(QRectF(-rim_r, -rim_r, rim_r * 2.0, rim_r * 2.0), 108 * 16, 62 * 16)

    # 4. 壓印內凹圓井（真正 3D 凹槽感：上左暗槽影＋下右受光內緣）
    well_r = radius * 0.73
    well_grad = QLinearGradient(QPointF(-well_r, -well_r), QPointF(well_r, well_r))
    well_grad.setColorAt(0.0, wax.darker(138))
    well_grad.setColorAt(0.50, wax.darker(106))
    well_grad.setColorAt(1.0, wax.lighter(114))
    p.setPen(Qt.NoPen)
    p.setBrush(well_grad)
    p.drawEllipse(QPointF(0.0, 0.0), well_r, well_r)

    # 內凹井邊雙向斜角線
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(wax.darker(175), max(1.0, radius * 0.055)))
    p.drawArc(QRectF(-well_r, -well_r, well_r * 2.0, well_r * 2.0), 45 * 16, 180 * 16)
    p.setPen(QPen(wax.lighter(138), max(0.85, radius * 0.045)))
    p.drawArc(QRectF(-well_r, -well_r, well_r * 2.0, well_r * 2.0), 225 * 16, 180 * 16)

    # 5. 古典細珠金環（內縮一圈，低調細緻）
    ring_r = radius * 0.62
    gold_soft = QColor(gold)
    gold_soft.setAlpha(205)
    p.setPen(QPen(gold_soft, max(0.75, radius * 0.032)))
    p.drawEllipse(QPointF(0.0, 0.0), ring_r, ring_r)

    # 6. 浮雕星月徽章（雙層壓印陰影＋柔金浮雕，取代生硬線條）
    star = QPainterPath()
    r_maj = radius * 0.42
    r_min = radius * 0.11
    for i in range(8):
        ang = (i / 8.0) * math.tau - math.pi * 0.5
        rr = r_maj if (i % 2 == 0) else r_min
        pt = QPointF(math.cos(ang) * rr, math.sin(ang) * rr)
        if i == 0:
            star.moveTo(pt)
        else:
            star.lineTo(pt)
    star.closeSubpath()

    # 四角細短星芒
    diag = QPainterPath()
    r_diag = radius * 0.24
    r_dmin = radius * 0.065
    for i in range(8):
        ang = (i / 8.0) * math.tau - math.pi * 0.25
        rr = r_diag if (i % 2 == 0) else r_dmin
        pt = QPointF(math.cos(ang) * rr, math.sin(ang) * rr)
        if i == 0:
            diag.moveTo(pt)
        else:
            diag.lineTo(pt)
    diag.closeSubpath()

    emblem = star.united(diag)

    # 浮雕底部微暗投影
    p.save()
    p.translate(0.75, 0.95)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(wax.darker(190).red(), wax.darker(190).green(), wax.darker(190).blue(), 165))
    p.drawPath(emblem)
    p.restore()

    # 浮雕燙金本體
    emb_grad = QLinearGradient(QPointF(-r_maj, -r_maj), QPointF(r_maj, r_maj))
    emb_grad.setColorAt(0.0, QColor(gold).lighter(118))
    emb_grad.setColorAt(0.55, gold)
    emb_grad.setColorAt(1.0, QColor(gold).darker(122))
    p.setBrush(emb_grad)
    p.setPen(Qt.NoPen)
    p.drawPath(emblem)

    # 中心微型珍珠凸點
    p.setBrush(QColor(255, 250, 232, 215))
    p.drawEllipse(QPointF(0.0, 0.0), max(1.2, radius * 0.065), max(1.2, radius * 0.065))

    # 7. 拆封瞬間金粉裂光
    if crack_t > 0.02:
        ca = int(240 * min(1.0, crack_t * 1.4))
        p.setPen(QPen(QColor(255, 245, 205, ca), 1.5, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(-radius * 0.68 * crack_t, -radius * 0.16), QPointF(radius * 0.72 * crack_t, radius * 0.20))
        p.drawLine(QPointF(radius * 0.05, -radius * 0.58 * crack_t), QPointF(-radius * 0.18 * crack_t, radius * 0.52 * crack_t))

    p.restore()


def render_time_capsule_overlay(
    p: QPainter,
    rect: QRectF,
    ev: Optional[dict],
    cfg: dict,
    now_t: float,
    show_idle_placeholder: bool = False,
) -> None:
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)

    font_family = str(cfg.get("font_family") or resolve_bundled_default_font())
    bg_hex = str(cfg.get("bg_color", "#f4f1ea"))
    bd_hex = str(cfg.get("border_color", "#c6bfb2"))
    acc_hex = str(cfg.get("accent_color", "#9e3338"))
    txt_hex = str(cfg.get("text_color", "#1e1d1b"))
    mut_hex = str(cfg.get("muted_color", "#746e64"))
    frame_style = str(cfg.get("frame_style", "ed_gallery"))
    bg_op = max(35, min(100, int(cfg.get("bg_opacity", 96) or 96)))
    wax_hex, gold_hex = _resolve_wax_colors(str(cfg.get("wax_color_key", "crimson")))

    if ev is None:
        if show_idle_placeholder:
            r = rect.adjusted(14, 14, -14, -14)
            draw_jp_card_frame(p, r, frame_style=frame_style, bg_color=bg_hex, bg_alpha=int(bg_op * 2.55), border_color=bd_hex, accent_color=wax_hex)
            _draw_wax_seal(p, QPointF(r.center().x(), r.top() + 54), 22.0, wax_hex, gold_hex, 0.0)
            p.setPen(QColor(txt_hex))
            p.setFont(QFont(font_family, 12, QFont.Bold))
            p.drawText(r.adjusted(20, 88, -20, -40), Qt.AlignHCenter | Qt.AlignTop, "觀眾時光膠囊 · 火漆信封")
            p.setPen(QColor(mut_hex))
            p.setFont(QFont(font_family, 9))
            cmd = str(cfg.get("command", "!膠囊") or "!膠囊")
            lock_mode = str(cfg.get("lock_mode", "fixed_days") or "fixed_days")
            if lock_mode == "fixed_date":
                ud_txt = str(cfg.get("unlock_date", "") or "").replace("-", ".")
                sched_line = f"主播統一鎖定於 {ud_txt} 解封，到期後再次發言自動拆封"
            else:
                d_cnt = max(1, int(cfg.get("default_days", 7) or 7))
                sched_line = f"主播統一鎖定封存 {d_cnt} 天，到期後再次發言自動拆封"
            p.drawText(
                r.adjusted(24, 118, -24, -18),
                Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap,
                f"聊天室輸入「{cmd} 寫給未來的話」封存記憶\n{sched_line}",
            )
        return

    cap = ev.get("capsule") or {}
    kind = ev.get("kind", "unseal")
    elapsed = max(0.0, now_t - float(ev.get("started_at", now_t)))
    total_dur = max(1.0, float(ev.get("total_duration", 10.0)))

    # 進場與退場總體透明度
    enter_a = _ease_out_cubic(elapsed / 0.48)
    exit_a = 1.0 if elapsed < total_dur - 0.65 else max(0.0, (total_dur - elapsed) / 0.65)
    master_a = max(0.0, min(1.0, enter_a * exit_a))
    if master_a <= 0.01:
        return

    p.save()
    p.setOpacity(master_a)

    # ===== 模式 A：簡潔「封蠟收件確認」小條 =====
    if kind == "sealed":
        slide_y = (1.0 - enter_a) * 18.0 + (1.0 - exit_a) * 14.0
        box = QRectF(rect.left() + 24, rect.bottom() - 108 + slide_y, rect.width() - 48, 86)
        draw_jp_card_frame(p, box, frame_style=frame_style, bg_color=bg_hex, bg_alpha=int(bg_op * 2.55), border_color=bd_hex, accent_color=wax_hex)
        _draw_wax_seal(p, QPointF(box.left() + 44, box.center().y()), 20.0, wax_hex, gold_hex, 0.0)
        disp = str(cap.get("display_name", "觀眾"))
        days = int(cap.get("delay_days", 7) or 7)
        unlock_short = str(cap.get("unlock_at", ""))[:10].replace("-", ".")
        p.setPen(QColor(wax_hex))
        p.setFont(QFont(font_family, 9, QFont.Bold))
        p.drawText(box.adjusted(80, 14, -18, -46), Qt.AlignLeft | Qt.AlignVCenter, "TIME CAPSULE SEALED · 已封蠟入庫")
        p.setPen(QColor(txt_hex))
        p.setFont(QFont(font_family, 11, QFont.Bold))
        seal_headline = f"{disp} 封存了一封給 {days} 天後的信" if days > 0 else f"{disp} 封存了一封時光膠囊"
        p.drawText(box.adjusted(80, 34, -18, -24), Qt.AlignLeft | Qt.AlignVCenter, seal_headline)
        p.setPen(QColor(mut_hex))
        p.setFont(QFont(font_family, 9))
        p.drawText(box.adjusted(80, 56, -18, -8), Qt.AlignLeft | Qt.AlignVCenter, f"將於 {unlock_short} 後重返直播間時自動拆封")
        p.restore()
        return

    # ===== 模式 B：完整 4 階段火漆信封拆封動畫 =====
    # Phase 1: 0.0~0.75 信封滑入展示
    # Phase 2: 0.75~1.55 火漆裂開 + 信封折頁掀開 + 信紙優雅抽出
    # Phase 3: 1.55~(total-0.65) 完整信箋閱讀
    open_t = _ease_out_cubic((elapsed - 0.72) / 0.82)
    crack_t = max(0.0, min(1.0, (elapsed - 0.58) / 0.35))
    slide_y = (1.0 - enter_a) * 26.0 + (1.0 - exit_a) * 22.0

    # 信封區域（底層，拆開後微微下沉）
    env_r = rect.adjusted(22, 46 + slide_y + open_t * 28.0, -22, -16 + slide_y)
    # 拆封前展示實體信封，拆封後由抽出的典雅信箋接管主視覺
    if open_t < 0.96:
        p.save()
        p.setOpacity(master_a * (1.0 - open_t * 0.72))
        env_bg = QColor(bg_hex).darker(104)
        p.setPen(QPen(QColor(bd_hex), 1.3))
        p.setBrush(env_bg)
        p.drawRect(env_r)
        # 信封 V 形折線
        flap_tip_y = env_r.top() + env_r.height() * (0.52 - open_t * 0.85)
        flap = QPolygonF([
            QPointF(env_r.left(), env_r.top()),
            QPointF(env_r.right(), env_r.top()),
            QPointF(env_r.center().x(), flap_tip_y),
        ])
        p.setBrush(QColor(bg_hex))
        p.drawPolygon(flap)
        # 信封中央火漆封蠟
        if open_t < 0.55:
            p.setOpacity(master_a * max(0.0, 1.0 - open_t * 1.9))
            _draw_wax_seal(p, QPointF(env_r.center().x(), env_r.top() + env_r.height() * 0.52), 25.0, wax_hex, gold_hex, crack_t)
        p.restore()

    # 抽出的典雅信箋主卡
    if open_t > 0.08:
        letter_a = _ease_out_cubic((open_t - 0.08) / 0.75)
        lift = (1.0 - letter_a) * 34.0
        card_r = rect.adjusted(16, 16 + slide_y + lift, -16, -16 + slide_y + lift)
        p.save()
        p.setOpacity(master_a * letter_a)
        draw_jp_card_frame(p, card_r, frame_style=frame_style, bg_color=bg_hex, bg_alpha=int(bg_op * 2.55), border_color=bd_hex, accent_color=wax_hex)

        # 右上角迷你火漆徽章
        _draw_wax_seal(p, QPointF(card_r.right() - 40, card_r.top() + 38), 18.0, wax_hex, gold_hex, 0.0)

        # 頂部眉標：來自 N 天前的時光膠囊
        created_d = str(cap.get("created_at", ""))[:10].replace("-", ".")
        opened_d = (str(cap.get("opened_at", "")) or datetime.now().strftime("%Y-%m-%d"))[:10].replace("-", ".")
        days = int(cap.get("delay_days", 0) or 0)
        try:
            d0 = datetime.strptime(str(cap.get("created_at", ""))[:10], "%Y-%m-%d")
            d1 = datetime.strptime(opened_d.replace(".", "-"), "%Y-%m-%d")
            actual_days = max(0, (d1 - d0).days)
            if actual_days > 0:
                days = actual_days
        except Exception:
            pass

        head_tag = f"TIME CAPSULE · 來自 {days} 天前的時光膠囊" if days > 0 else "TIME CAPSULE · 時光膠囊已拆封"
        p.setPen(QColor(wax_hex))
        p.setFont(QFont(font_family, 9, QFont.Bold))
        p.drawText(card_r.adjusted(26, 20, -76, -card_r.height() + 44), Qt.AlignLeft | Qt.AlignVCenter, head_tag)

        # 觀眾名稱
        disp = str(cap.get("display_name", "觀眾"))
        p.setPen(QColor(txt_hex))
        p.setFont(QFont(font_family, 15, QFont.Bold))
        p.drawText(card_r.adjusted(26, 44, -76, -card_r.height() + 78), Qt.AlignLeft | Qt.AlignVCenter, f"{disp} 寫給今天的自己")

        # 細分隔線
        p.setPen(QPen(QColor(bd_hex), 1.0))
        p.drawLine(QPointF(card_r.left() + 26, card_r.top() + 82), QPointF(card_r.right() - 26, card_r.top() + 82))

        # 內文（微淡信紙橫線 + 典雅明體）
        msg_rect = card_r.adjusted(28, 94, -28, -46)
        p.setPen(QColor(txt_hex))
        p.setFont(QFont(font_family, 12))
        p.drawText(msg_rect, Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap, f"「{str(cap.get('message', '')).strip()}」")

        # 底部時間戳記
        p.setPen(QColor(mut_hex))
        p.setFont(QFont(font_family, 9))
        p.drawText(
            card_r.adjusted(26, card_r.height() - 36, -26, -12),
            Qt.AlignLeft | Qt.AlignVCenter,
            f"封存日期 {created_d}  →  拆封日期 {opened_d}",
        )
        p.restore()

    p.restore()


class OBSTimeCapsuleWindow(QWidget):
    """60 FPS OBS 透明時光膠囊火漆信封浮窗"""

    _RESIZE_EDGE = 14

    def __init__(self, main_app, engine: TimeCapsuleEngine):
        super().__init__()
        self.main_app = main_app
        self.engine = engine
        self.setWindowTitle("[OBS 畫面] 觀眾時光膠囊")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setMinimumSize(400, 230)
        self.resize(560, 310)
        self.setMouseTracking(True)

        self._drag_pos: Optional[QPoint] = None
        self._resizing = False
        self._resize_start_pos: Optional[QPoint] = None
        self._resize_start_size = None
        self._hover_in = False
        self._intro_until = time.monotonic() + 8.0
        self._intro_cleared = False

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(16)

        self.engine.queue_updated.connect(self._on_queue_or_cfg_changed)
        self.engine.config_changed.connect(self._on_queue_or_cfg_changed)

    def _on_queue_or_cfg_changed(self) -> None:
        if self._timer.interval() != 16:
            self._timer.setInterval(16)
        if not self._timer.isActive():
            self._timer.start(16)
        self.update()

    def _tick(self) -> None:
        self.engine.advance_if_done()
        now = time.monotonic()
        in_intro = now < self._intro_until
        if not in_intro and not self._intro_cleared:
            self._intro_cleared = True
            self.update()

        ev = self.engine.active_event
        if ev is not None:
            elapsed = max(0.0, now - float(ev.get("started_at", now)))
            total_dur = max(1.0, float(ev.get("total_duration", 10.0)))
            in_motion = (elapsed <= 1.75) or (elapsed >= total_dur - 0.75)
            if in_motion:
                if self._timer.interval() != 16:
                    self._timer.setInterval(16)
                self.update()
            else:
                if self._timer.interval() != 100:
                    self._timer.setInterval(100)
            return

        if in_intro:
            if self._timer.interval() != 200:
                self._timer.setInterval(200)
            return

        self._timer.stop()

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
            d = event.globalPos() - self._resize_start_pos
            self.resize(max(self.minimumWidth(), self._resize_start_size.width() + d.x()), max(self.minimumHeight(), self._resize_start_size.height() + d.y()))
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
        act_demo = menu.addAction("試播火漆拆封動畫")
        act_seal = menu.addAction("試播封存確認提示")
        menu.addSeparator()
        act_close = menu.addAction("關閉時光膠囊浮窗")
        chosen = menu.exec_(event.globalPos())
        if chosen == act_demo:
            self.engine.play_demo_unseal()
        elif chosen == act_seal:
            self.engine.play_demo_seal_confirm()
        elif chosen == act_close:
            self.close()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        now = time.monotonic()
        show_guide = self._hover_in or (now < self._intro_until)
        render_time_capsule_overlay(
            p,
            QRectF(0, 0, self.width(), self.height()),
            self.engine.active_event,
            self.engine.cfg(),
            now,
            show_idle_placeholder=show_guide,
        )
        if show_guide:
            p.setPen(QPen(QColor(180, 175, 165, 140), 1.0, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(1.5, 1.5, self.width() - 3.0, self.height() - 3.0))
        p.end()

    def closeEvent(self, event) -> None:
        self._timer.stop()
        if self.main_app and hasattr(self.main_app, "on_time_capsule_obs_closed"):
            self.main_app.on_time_capsule_obs_closed()
        super().closeEvent(event)


class _CapsulePreviewWidget(QWidget):
    def __init__(self, engine: TimeCapsuleEngine, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.setMinimumHeight(210)
        self._demo_ev = {
            "kind": "unseal",
            "capsule": {
                "display_name": "星光旅人",
                "message": "給一個月後的自己：希望一切順利！到時候一定要再回來聽歌報喜。",
                "created_at": "2026-11-26 22:00:00",
                "opened_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "delay_days": 30,
            },
            "started_at": 0.0,
            "total_duration": 99999.0,
        }

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        # 等比縮放 540x290 虛擬 OBS 畫布至預覽框，確保完整呈現信箋零裁切
        vw, vh = 540.0, 290.0
        sc = min(max(1, self.width()) / vw, max(1, self.height()) / vh)
        ox = (self.width() - vw * sc) * 0.5
        oy = (self.height() - vh * sc) * 0.5
        p.translate(ox, oy)
        p.scale(sc, sc)
        render_time_capsule_overlay(
            p,
            QRectF(0, 0, vw, vh),
            self._demo_ev,
            self.engine.cfg(),
            now_t=3.5,
            show_idle_placeholder=False,
        )
        p.end()


class TimeCapsuleDialog(QDialog):
    """[設定] 觀眾時光膠囊管理室"""

    def __init__(self, main_app, engine: TimeCapsuleEngine, parent=None):
        super().__init__(parent or main_app)
        self.main_app = main_app
        self.engine = engine
        self.setWindowTitle("[設定] 觀眾時光膠囊管理室")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.setMinimumSize(820, 640)
        self.resize(900, 690)
        self.setProperty("_ytsc_dark_qss", MAIN_STYLESHEET)
        self.setStyleSheet(remap_stylesheet_for_theme(MAIN_STYLESHEET))

        self._loading = True
        self._capsules: List[dict] = []
        self._init_ui()
        self._load_cfg()
        self._loading = False
        self.refresh_table()
        self.engine.capsules_changed.connect(self.refresh_table)
        apply_theme_to_widget(self)

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        # 標題列
        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        ico = QLabel()
        ico.setPixmap(get_duotone_pixmap("calendar", 22, "amber"))
        tv = QVBoxLayout()
        tv.setSpacing(2)
        t_lbl = QLabel("觀眾「時光膠囊」火漆信封")
        t_lbl.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {TEXT_PRIMARY};")
        s_lbl = QLabel("觀眾打指令即可封存給未來的話（解封時間完全由主播統一鎖定）；到期後只要該觀眾再次發言，OBS 自動拆封播報！")
        s_lbl.setStyleSheet(f"font-size: 12px; color: {TEXT_SUB};")
        tv.addWidget(t_lbl)
        tv.addWidget(s_lbl)
        hdr.addWidget(ico)
        hdr.addLayout(tv, 1)

        self.btn_obs = QPushButton(" 開啟時光膠囊 (OBS)")
        self.btn_obs.setIcon(get_duotone_icon("play", 15, "amber"))
        self.btn_obs.setFixedHeight(36)
        self.btn_obs.setStyleSheet(AMBER_BTN_STYLE)
        self.btn_obs.setCursor(Qt.PointingHandCursor)
        self.btn_obs.clicked.connect(lambda: self.main_app.toggle_time_capsule_obs())
        hdr.addWidget(self.btn_obs)
        root.addLayout(hdr)

        # 上半：設定＋信箋預覽
        top_row = QHBoxLayout()
        top_row.setSpacing(12)

        cfg_card = make_card_frame()
        cv = QVBoxLayout(cfg_card)
        cv.setContentsMargins(14, 12, 14, 12)
        cv.setSpacing(8)

        self.chk_enabled = QCheckBox("啟用聊天室時光膠囊封存與自動拆封")
        self.chk_enabled.toggled.connect(self._save)
        cv.addWidget(self.chk_enabled)

        r1 = QHBoxLayout()
        r1.addWidget(QLabel("觸發指令："))
        self.in_cmd = QLineEdit()
        self.in_cmd.setPlaceholderText("!膠囊")
        self.in_cmd.setFixedWidth(96)
        self.in_cmd.textChanged.connect(self._save)
        r1.addWidget(self.in_cmd)
        r1.addWidget(QLabel("鎖定方式："))
        self.cmb_lock_mode = QComboBox()
        for mk, mlabel in LOCK_MODE_OPTIONS:
            self.cmb_lock_mode.addItem(mlabel, mk)
        self.cmb_lock_mode.currentIndexChanged.connect(self._on_lock_mode_changed)
        r1.addWidget(self.cmb_lock_mode, 1)
        cv.addLayout(r1)

        r1b = QHBoxLayout()
        r1b.setSpacing(8)
        self.lbl_lock_val = QLabel("統一封存天數：")
        r1b.addWidget(self.lbl_lock_val)
        self.spn_days = QSpinBox()
        self.spn_days.setRange(1, 3650)
        self.spn_days.setSuffix(" 天")
        self.spn_days.setFixedWidth(98)
        self.spn_days.valueChanged.connect(self._save)
        r1b.addWidget(self.spn_days)

        self.dt_unlock = QDateEdit()
        self.dt_unlock.setCalendarPopup(True)
        self.dt_unlock.setDisplayFormat("yyyy-MM-dd")
        self.dt_unlock.setFixedWidth(130)
        self.dt_unlock.dateChanged.connect(self._save)
        r1b.addWidget(self.dt_unlock)

        self.btn_apply_sealed = QPushButton(" 套用到待解封")
        self.btn_apply_sealed.setIcon(get_duotone_icon("check", 13, "amber"))
        self.btn_apply_sealed.setFixedHeight(28)
        self.btn_apply_sealed.setCursor(Qt.PointingHandCursor)
        self.btn_apply_sealed.setToolTip("將檔案室中所有尚未拆封的膠囊，一併改成這個統一解封日期")
        self.btn_apply_sealed.clicked.connect(self._on_apply_date_to_sealed)
        r1b.addWidget(self.btn_apply_sealed)
        r1b.addStretch()
        cv.addLayout(r1b)

        r2 = QHBoxLayout()
        r2.addWidget(QLabel("顯示秒數："))
        self.spn_disp = QSpinBox()
        self.spn_disp.setRange(4, 30)
        self.spn_disp.valueChanged.connect(self._save)
        r2.addWidget(self.spn_disp)
        r2.addWidget(QLabel("火漆色系："))
        self.cmb_wax = QComboBox()
        for k, label, _w, _g in WAX_SEAL_THEMES:
            self.cmb_wax.addItem(label, k)
        self.cmb_wax.currentIndexChanged.connect(self._save)
        r2.addWidget(self.cmb_wax, 1)
        cv.addLayout(r2)

        r3 = QHBoxLayout()
        r3.addWidget(QLabel("信箋畫框："))
        self.cmb_frame = QComboBox()
        for fid, fname in FRAME_STYLE_OPTIONS:
            self.cmb_frame.addItem(fname, fid)
        self.cmb_frame.currentIndexChanged.connect(self._save)
        attach_frame_style_hover_preview(self.cmb_frame)
        r3.addWidget(self.cmb_frame, 1)
        cv.addLayout(r3)

        self.chk_confirm = QCheckBox("觀眾封存成功時，在 OBS 顯示簡短封蠟收件提示")
        self.chk_confirm.toggled.connect(self._save)
        cv.addWidget(self.chk_confirm)

        btn_test_row = QHBoxLayout()
        btn_test_row.setSpacing(8)
        b_demo = QPushButton(" 試播火漆拆封動畫")
        b_demo.setIcon(get_duotone_icon("sparkle", 14, "amber"))
        b_demo.setFixedHeight(32)
        b_demo.setStyleSheet(PRIMARY_BTN_STYLE)
        b_demo.clicked.connect(self._on_demo_unseal)
        b_seal = QPushButton(" 試播封存提示")
        b_seal.setFixedHeight(32)
        b_seal.clicked.connect(self._on_demo_seal)
        btn_test_row.addWidget(b_demo, 1)
        btn_test_row.addWidget(b_seal)
        cv.addLayout(btn_test_row)

        prev_card = make_card_frame()
        pv = QVBoxLayout(prev_card)
        pv.setContentsMargins(12, 10, 12, 10)
        pv.setSpacing(4)
        pl = QLabel("信箋風格即時預覽")
        pl.setStyleSheet(f"font-size: 12px; font-weight: bold; color: {TEXT_PRIMARY};")
        pv.addWidget(pl)
        self.preview = _CapsulePreviewWidget(self.engine, self)
        pv.addWidget(self.preview, 1)

        top_row.addWidget(cfg_card, 11)
        top_row.addWidget(prev_card, 10)
        root.addLayout(top_row)

        # 下半：膠囊檔案室（清單 ＋ 手動操作）
        list_card = make_card_frame()
        lv = QVBoxLayout(list_card)
        lv.setContentsMargins(14, 12, 14, 12)
        lv.setSpacing(8)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.lbl_count = QLabel("膠囊檔案室")
        self.lbl_count.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {TEXT_PRIMARY};")
        bar.addWidget(self.lbl_count)
        bar.addStretch()

        self.cmb_filter = QComboBox()
        self.cmb_filter.addItem("全部膠囊", "all")
        self.cmb_filter.addItem("待解封", "sealed")
        self.cmb_filter.addItem("已解封", "opened")
        self.cmb_filter.currentIndexChanged.connect(self.refresh_table)
        bar.addWidget(self.cmb_filter)

        b_open_now = QPushButton(" 立即拆封／重播到 OBS")
        b_open_now.setIcon(get_duotone_icon("play", 14, "green"))
        b_open_now.setFixedHeight(30)
        b_open_now.setStyleSheet(SUCCESS_BTN_STYLE)
        b_open_now.clicked.connect(self._on_force_open_selected)
        bar.addWidget(b_open_now)

        b_del = QPushButton(" 刪除")
        b_del.setIcon(get_duotone_icon("trash", 14, "rose"))
        b_del.setFixedHeight(30)
        b_del.clicked.connect(self._on_delete_selected)
        bar.addWidget(b_del)
        lv.addLayout(bar)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["狀態", "觀眾名稱", "封存日期", "預定解封日", "膠囊內容"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(4, QHeaderView.Stretch)
        lv.addWidget(self.table, 1)

        # 快速手動代寫一封
        add_row = QHBoxLayout()
        add_row.setSpacing(6)
        self.in_manual_name = QLineEdit()
        self.in_manual_name.setPlaceholderText("觀眾名稱")
        self.in_manual_name.setFixedWidth(130)
        self.spn_manual_days = QSpinBox()
        self.spn_manual_days.setRange(0, 365)
        self.spn_manual_days.setValue(7)
        self.spn_manual_days.setSuffix(" 天")
        self.spn_manual_days.setFixedWidth(84)
        self.in_manual_msg = QLineEdit()
        self.in_manual_msg.setPlaceholderText("手動封存一封測試或紀念膠囊（0 天可立刻於發言時解封）...")
        b_add = QPushButton(" 手動封存")
        b_add.setIcon(get_duotone_icon("plus", 14, "cyan"))
        b_add.setFixedHeight(30)
        b_add.setStyleSheet(CYAN_BTN_STYLE)
        b_add.clicked.connect(self._on_manual_add)
        add_row.addWidget(self.in_manual_name)
        add_row.addWidget(self.spn_manual_days)
        add_row.addWidget(self.in_manual_msg, 1)
        add_row.addWidget(b_add)
        lv.addLayout(add_row)

        root.addWidget(list_card, 1)

    def _on_demo_unseal(self) -> None:
        if not (getattr(self.main_app, "time_capsule_obs_window", None) and self.main_app.time_capsule_obs_window.isVisible()):
            self.main_app.toggle_time_capsule_obs()
        self.engine.play_demo_unseal()

    def _on_demo_seal(self) -> None:
        if not (getattr(self.main_app, "time_capsule_obs_window", None) and self.main_app.time_capsule_obs_window.isVisible()):
            self.main_app.toggle_time_capsule_obs()
        self.engine.play_demo_seal_confirm()

    def _sync_lock_mode_widgets(self) -> None:
        is_date = str(self.cmb_lock_mode.currentData() or "fixed_days") == "fixed_date"
        self.lbl_lock_val.setText("統一解封日期：" if is_date else "統一封存天數：")
        self.spn_days.setVisible(not is_date)
        self.dt_unlock.setVisible(is_date)
        self.btn_apply_sealed.setVisible(is_date)

    def _on_lock_mode_changed(self, *_args) -> None:
        self._sync_lock_mode_widgets()
        self._save()

    def _on_apply_date_to_sealed(self) -> None:
        db = self.engine._db()
        if db is None:
            return
        ud = self.dt_unlock.date().toString("yyyy-MM-dd")
        cnt = db.update_all_sealed_capsules_unlock(f"{ud} 00:00:00")
        self.refresh_table()
        if self.main_app and hasattr(self.main_app, "show_toast"):
            if cnt > 0:
                self.main_app.show_toast(f"已將 {cnt} 封待解封膠囊統一改為 {ud} 解封")
            else:
                self.main_app.show_toast("目前沒有待解封的膠囊需要更新")

    def _load_cfg(self) -> None:
        cfg = self.engine.cfg()
        self.chk_enabled.setChecked(bool(cfg.get("enabled", True)))
        self.in_cmd.setText(str(cfg.get("command", "!膠囊")))
        lm = str(cfg.get("lock_mode", "fixed_days") or "fixed_days")
        mi = self.cmb_lock_mode.findData(lm)
        self.cmb_lock_mode.setCurrentIndex(mi if mi >= 0 else 0)
        self.spn_days.setValue(max(1, min(3650, int(cfg.get("default_days", 7) or 7))))
        ud_str = str(cfg.get("unlock_date", "") or "")
        qd = QDate.fromString(ud_str[:10], "yyyy-MM-dd")
        if not qd.isValid():
            qd = QDate.currentDate().addDays(30)
        self.dt_unlock.setDate(qd)
        self._sync_lock_mode_widgets()
        self.spn_disp.setValue(int(cfg.get("display_seconds", 9) or 9))
        wi = self.cmb_wax.findData(str(cfg.get("wax_color_key", "crimson")))
        if wi >= 0:
            self.cmb_wax.setCurrentIndex(wi)
        fi = self.cmb_frame.findData(str(cfg.get("frame_style", "ed_gallery")))
        if fi >= 0:
            self.cmb_frame.setCurrentIndex(fi)
        self.chk_confirm.setChecked(bool(cfg.get("show_seal_confirm", True)))

    def _save(self, *_args) -> None:
        if self._loading:
            return
        cfg = self.engine.cfg()
        cfg["enabled"] = self.chk_enabled.isChecked()
        cfg["command"] = self.in_cmd.text().strip() or "!膠囊"
        cfg["lock_mode"] = str(self.cmb_lock_mode.currentData() or "fixed_days")
        cfg["default_days"] = int(self.spn_days.value())
        cfg["unlock_date"] = self.dt_unlock.date().toString("yyyy-MM-dd")
        cfg["display_seconds"] = int(self.spn_disp.value())
        cfg["wax_color_key"] = str(self.cmb_wax.currentData() or "crimson")
        cfg["frame_style"] = str(self.cmb_frame.currentData() or "ed_gallery")
        cfg["show_seal_confirm"] = self.chk_confirm.isChecked()
        self.preview.update()
        self.engine.config_changed.emit()
        if self.main_app and hasattr(self.main_app, "save_config"):
            self.main_app.save_config()

    def refresh_table(self) -> None:
        db = self.engine._db()
        status = str(self.cmb_filter.currentData() or "all")
        rows = db.list_time_capsules(status=status, limit=250) if db is not None else []
        self._capsules = rows
        sealed_n = sum(1 for r in rows if r.get("status") == "sealed")
        self.lbl_count.setText(f"膠囊檔案室（共 {len(rows)} 封，待解封 {sealed_n} 封）")
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            st_txt = "待解封" if r.get("status") == "sealed" else "已解封"
            self.table.setItem(i, 0, QTableWidgetItem(st_txt))
            self.table.setItem(i, 1, QTableWidgetItem(str(r.get("display_name", ""))))
            self.table.setItem(i, 2, QTableWidgetItem(str(r.get("created_at", ""))[:10]))
            self.table.setItem(i, 3, QTableWidgetItem(str(r.get("unlock_at", ""))[:10]))
            self.table.setItem(i, 4, QTableWidgetItem(str(r.get("message", ""))))

    def _selected_capsule(self) -> Optional[dict]:
        row = self.table.currentRow()
        if 0 <= row < len(self._capsules):
            return self._capsules[row]
        return None

    def _on_force_open_selected(self) -> None:
        cap = self._selected_capsule()
        if not cap:
            return
        db = self.engine._db()
        if cap.get("status") == "sealed" and db is not None:
            opened = db.force_open_time_capsule(int(cap["id"]))
            if opened:
                cap = opened
            self.refresh_table()
        if not (getattr(self.main_app, "time_capsule_obs_window", None) and self.main_app.time_capsule_obs_window.isVisible()):
            self.main_app.toggle_time_capsule_obs()
        self.engine.play_unseal(cap)

    def _on_delete_selected(self) -> None:
        cap = self._selected_capsule()
        if not cap:
            return
        db = self.engine._db()
        if db is not None:
            db.delete_time_capsule(int(cap["id"]))
            self.refresh_table()

    def _on_manual_add(self) -> None:
        name = self.in_manual_name.text().strip() or "星光旅人"
        msg = self.in_manual_msg.text().strip()
        if not msg:
            return
        days = int(self.spn_manual_days.value())
        db = self.engine._db()
        if db is not None:
            db.create_time_capsule(
                viewer_key=f"manual_{name}",
                display_name=name,
                message=msg,
                delay_days=days,
                platform="Manual",
            )
            self.in_manual_msg.clear()
            self.refresh_table()

    def update_obs_btn_state(self, is_open: bool) -> None:
        if is_open:
            self.btn_obs.setText(" 關閉時光膠囊 (OBS)")
            self.btn_obs.setIcon(get_duotone_icon("stop", 15, "rose"))
            self.btn_obs.setProperty("_ytsc_dark_qss", STOP_BTN_STYLE)
            self.btn_obs.setStyleSheet(remap_stylesheet_for_theme(STOP_BTN_STYLE))
        else:
            self.btn_obs.setText(" 開啟時光膠囊 (OBS)")
            self.btn_obs.setIcon(get_duotone_icon("play", 15, "amber"))
            self.btn_obs.setProperty("_ytsc_dark_qss", AMBER_BTN_STYLE)
            self.btn_obs.setStyleSheet(remap_stylesheet_for_theme(AMBER_BTN_STYLE))
