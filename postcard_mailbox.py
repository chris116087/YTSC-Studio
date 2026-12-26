"""
「深夜電台觀眾明信片信箱」— 審核制投稿展示 ＋ 實體郵戳與蓋章已回復動畫 (YTSC Studio v1.1)：
1. PostcardMailboxEngine — 收集聊天室 !投稿（與可選 SC 留言）進入待審信箱，不亂噴上畫面；由主播挑選抽出展示並蓋章「已回復」
2. OBSPostcardWindow     — 60 FPS 齒孔郵票＋波浪郵戳實體明信片 OBS 浮窗（[OBS 畫面] 觀眾明信片信箱）
3. PostcardMailboxDialog — 待審信箱／已回復典藏管理、即時預覽、一鍵抽出與蓋章「已回復」收起
"""
from datetime import datetime
import math
import os
import re
import time
from typing import List, Optional

from PyQt5.QtCore import QObject, QPoint, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
)
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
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

_DEMO_POSTCARDS = [
    ("深夜聽眾A", "今天加班到十一點才回家，一打開直播剛好聽到你唱那首慢歌，整個人瞬間被治癒了，謝謝你一直在！", 14, False),
    ("電台常客B", "想請問主播平常喉嚨保養都喝什麼？每次歌回連續唱兩小時聲音都還是超穩的。", 28, True),
    ("星光路人C", "第一次剛好路過點進來，聊天室氛圍好溫柔，先追蹤起來下次準時報到！", 1, False),
]


def get_postcard_cfg(main_app) -> dict:
    prof = (
        main_app.get_active_profile()
        if main_app and hasattr(main_app, "get_active_profile") and hasattr(main_app, "active_slot")
        else {}
    )
    cfg = prof.setdefault("postcard_cfg", {})
    defaults = {
        "enabled": True,
        "command": "!投稿, !明信片",
        "auto_collect_sc": True,
        "station_title": "LATE NIGHT RADIO",
        "stamp_label": "已回復",
        "stamp_color": "#b03a3e",
        "frame_style": "ed_gallery",
        "bg_color": "#f5f2ea",
        "border_color": "#c7c0b3",
        "accent_color": "#2f5d6b",
        "text_color": "#1c1b19",
        "muted_color": "#756f65",
        "font_family": resolve_bundled_default_font(),
        "bg_opacity": 97,
    }
    for k, v in defaults.items():
        if k not in cfg:
            cfg[k] = v
    if cfg.get("stamp_label") == "已讀 · READ":
        cfg["stamp_label"] = "已回復"
    return cfg


def _extract_command_body(raw_msg: str, cmd_str: str) -> Optional[str]:
    text = str(raw_msg or "").strip()
    if not text:
        return None
    prefixes = [p.strip() for p in re.split(r"[,，、;\n]+", str(cmd_str or "!投稿")) if p.strip()]
    low = text.lower()
    for pfx in prefixes:
        if low.startswith(pfx.lower()):
            rest = text[len(pfx):]
            if not rest or rest[0].isspace() or rest[0] in (":", "："):
                body = rest.lstrip(" :：").strip()
                if body:
                    return body[:260]
    return None


class PostcardMailboxEngine(QObject):
    """審核制觀眾明信片信箱與 On-Air 展示＋蓋章狀態機"""

    inbox_changed = pyqtSignal()
    stage_updated = pyqtSignal()
    config_changed = pyqtSignal()

    def __init__(self, main_app):
        super().__init__(main_app if isinstance(main_app, QObject) else None)
        self.main_app = main_app
        self._seq: int = 0
        self.inbox: List[dict] = []  # status: "pending" | "archived"
        self.on_air_card: Optional[dict] = None
        self.on_air_started: float = 0.0
        self.stamp_started: Optional[float] = None  # 蓋章已讀動畫起始時間
        self.hide_started: Optional[float] = None

    def cfg(self) -> dict:
        return get_postcard_cfg(self.main_app)

    def _lookup_visits(self, viewer_key: str) -> int:
        db = getattr(self.main_app, "audience_db", None)
        if db is None or not viewer_key:
            return 1
        try:
            info = db.get_viewer_history_summary(viewer_key)
            return max(1, int(info.get("total_sessions", 1) or 1))
        except Exception:
            return 1

    def add_submission(
        self,
        viewer_key: str,
        display_name: str,
        message: str,
        is_sc: bool = False,
        sc_amount_str: str = "",
        sessions_override: Optional[int] = None,
    ) -> dict:
        self._seq += 1
        visits = sessions_override if sessions_override is not None else self._lookup_visits(viewer_key)
        now = datetime.now()
        card = {
            "id": self._seq,
            "viewer_key": str(viewer_key or f"pc_{self._seq}"),
            "display_name": format_display_name(str(display_name or "觀眾")),
            "message": str(message or "").strip()[:260],
            "is_sc": bool(is_sc),
            "sc_amount_str": str(sc_amount_str or ""),
            "visits": int(visits),
            "date_str": now.strftime("%Y.%m.%d"),
            "time_str": now.strftime("%H:%M"),
            "status": "pending",
        }
        self.inbox.insert(0, card)
        if len(self.inbox) > 200:
            self.inbox = self.inbox[:200]
        self.inbox_changed.emit()
        return card

    def handle_chat_message(self, viewer_key: str, display_name: str, message: str) -> bool:
        cfg = self.cfg()
        if not cfg.get("enabled", True):
            return False
        body = _extract_command_body(message, str(cfg.get("command", "!投稿, !明信片")))
        if not body:
            return False
        self.add_submission(viewer_key, display_name, body, is_sc=False)
        return True

    def handle_donation(self, display_name: str, message: str, raw_amount_str: str = "") -> bool:
        cfg = self.cfg()
        if not cfg.get("enabled", True) or not cfg.get("auto_collect_sc", True):
            return False
        body = str(message or "").strip()
        if not body:
            return False
        self.add_submission(f"sc_{display_name}", display_name, body, is_sc=True, sc_amount_str=raw_amount_str)
        return True

    def show_on_air(self, card_id: int) -> Optional[dict]:
        for c in self.inbox:
            if c["id"] == card_id:
                self.on_air_card = dict(c)
                self.on_air_started = time.monotonic()
                self.stamp_started = None
                self.hide_started = None
                self.stage_updated.emit()
                return c
        return None

    def stamp_and_archive_on_air(self) -> None:
        if self.on_air_card is None or self.stamp_started is not None:
            return
        self.stamp_started = time.monotonic()
        cid = self.on_air_card.get("id")
        for c in self.inbox:
            if c["id"] == cid:
                c["status"] = "archived"
                break
        self.inbox_changed.emit()
        self.stage_updated.emit()

    def clear_on_air(self) -> None:
        if self.on_air_card is None:
            return
        self.on_air_card = None
        self.stamp_started = None
        self.hide_started = None
        self.stage_updated.emit()

    def delete_card(self, card_id: int) -> None:
        self.inbox = [c for c in self.inbox if c["id"] != card_id]
        if self.on_air_card and self.on_air_card.get("id") == card_id:
            self.clear_on_air()
        self.inbox_changed.emit()

    def inject_demo_cards(self) -> dict:
        idx = self._seq % len(_DEMO_POSTCARDS)
        name, msg, visits, is_sc = _DEMO_POSTCARDS[idx]
        return self.add_submission(
            f"demo_pc_{self._seq + 1}",
            name,
            msg,
            is_sc=is_sc,
            sc_amount_str="NT$ 150" if is_sc else "",
            sessions_override=visits,
        )

    def step_animation(self, now: Optional[float] = None) -> None:
        if self.on_air_card is None:
            return
        t = time.monotonic() if now is None else now
        if self.stamp_started is not None:
            # 蓋章後停留 1.5 秒再淡出收起（0.55 秒淡出）
            if t - self.stamp_started >= 2.05:
                self.on_air_card = None
                self.stamp_started = None
                self.stage_updated.emit()


def _draw_perforated_stamp(p: QPainter, r: QRectF, accent_hex: str, is_sc: bool, font_family: str) -> None:
    p.save()
    ac = QColor("#b88936" if is_sc else accent_hex)
    paper = QColor("#fbf9f3")

    # 郵票齒孔輪廓
    path = QPainterPath()
    path.addRect(r)
    hole_r = 2.6
    step = 8.0
    holes = QPainterPath()
    x = r.left() + step * 0.5
    while x < r.right() - 2:
        holes.addEllipse(QPointF(x, r.top()), hole_r, hole_r)
        holes.addEllipse(QPointF(x, r.bottom()), hole_r, hole_r)
        x += step
    y = r.top() + step * 0.5
    while y < r.bottom() - 2:
        holes.addEllipse(QPointF(r.left(), y), hole_r, hole_r)
        holes.addEllipse(QPointF(r.right(), y), hole_r, hole_r)
        y += step
    stamp_shape = path.subtracted(holes)

    p.setPen(QPen(ac.darker(115), 0.85))
    p.setBrush(paper)
    p.drawPath(stamp_shape)

    # 郵票內框與極簡山月插畫
    inner = r.adjusted(5.5, 5.5, -5.5, -5.5)
    bg_in = QColor(ac)
    bg_in.setAlpha(28)
    p.setBrush(bg_in)
    p.setPen(QPen(ac, 1.0))
    p.drawRect(inner)

    # 內畫：新月＋地平線星光
    p.setPen(Qt.NoPen)
    p.setBrush(ac)
    p.drawEllipse(QPointF(inner.center().x() + 6, inner.top() + 16), 7.0, 7.0)
    p.setBrush(paper)
    p.drawEllipse(QPointF(inner.center().x() + 9, inner.top() + 14), 6.2, 6.2)

    p.setPen(QPen(ac, 1.1))
    p.drawLine(QPointF(inner.left() + 4, inner.bottom() - 18), QPointF(inner.right() - 4, inner.bottom() - 18))

    p.setFont(QFont(font_family, 6, QFont.Bold))
    p.drawText(inner.adjusted(2, inner.height() - 16, -2, -2), Qt.AlignCenter, "VIP SC" if is_sc else "AIR MAIL")
    p.restore()


def _draw_postmark(p: QPainter, center: QPointF, date_str: str, station: str, ink_color: QColor, font_family: str) -> None:
    p.save()
    c = QColor(ink_color)
    c.setAlpha(125)
    p.setPen(QPen(c, 1.1))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(center, 24.0, 24.0)
    p.drawEllipse(center, 20.5, 20.5)

    # 波浪郵戳線（向左延伸）
    for dy in (-10.0, -3.5, 3.5, 10.0):
        wp = QPainterPath()
        sx = center.x() - 26.0
        sy = center.y() + dy
        wp.moveTo(sx, sy)
        for step_i in range(1, 5):
            nx = sx - step_i * 12.0
            cy = sy + (2.4 if step_i % 2 else -2.4)
            wp.quadTo(sx - (step_i - 0.5) * 12.0, cy, nx, sy)
        p.drawPath(wp)

    p.setFont(QFont(font_family, 6, QFont.Bold))
    p.drawText(QRectF(center.x() - 20, center.y() - 13, 40, 12), Qt.AlignCenter, station[:8].upper())
    p.drawText(QRectF(center.x() - 22, center.y() + 1, 44, 12), Qt.AlignCenter, date_str)
    p.restore()


def _wrap_text_to_lines(text: str, fm: QFontMetricsF, max_w: float, max_lines: int) -> List[str]:
    """依精準字寬分行（支援中英混排與換行），讓每一行都能嚴絲合縫對齊信紙橫線。"""
    if max_w <= 20.0 or max_lines <= 0:
        return []
    lines: List[str] = []
    paragraphs = str(text or "").replace("\r\n", "\n").split("\n")
    for para in paragraphs:
        if not para:
            lines.append("")
            continue
        cur = ""
        i = 0
        n = len(para)
        while i < n:
            ch = para[i]
            # 連續英文／數字詞組盡量不從中間折斷
            if ch.isascii() and ch.isalnum():
                j = i + 1
                while j < n and para[j].isascii() and (para[j].isalnum() or para[j] in ("'", "-", ".")):
                    j += 1
                tok = para[i:j]
                i = j
            else:
                tok = ch
                i += 1
            cand = cur + tok
            if fm.horizontalAdvance(cand) <= max_w:
                cur = cand
            else:
                if cur:
                    lines.append(cur.rstrip())
                    cur = tok.lstrip()
                    # 若單一長英文單字本身就超寬，逐字切開
                    while cur and fm.horizontalAdvance(cur) > max_w:
                        cut = 1
                        while cut < len(cur) and fm.horizontalAdvance(cur[: cut + 1]) <= max_w:
                            cut += 1
                        lines.append(cur[:cut])
                        cur = cur[cut:]
                else:
                    # 單字元也超寬時保底推進
                    lines.append(tok)
                    cur = ""
        if cur or not lines:
            lines.append(cur.rstrip())

    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and fm.horizontalAdvance(last + "…") > max_w:
            last = last[:-1]
        lines[-1] = (last or "") + "…"
    return lines


def _draw_read_stamp(p: QPainter, center: QPointF, label: str, color_hex: str, anim_t: float, font_family: str) -> None:
    """紅墨「已回復」印章落印彈性動畫（嚴格乘上父層透明度，退場時跟著卡片同步淡出）"""
    t = max(0.0, min(1.0, anim_t))
    if t < 0.45:
        u = t / 0.45
        sc = 1.72 - 0.78 * (u ** 2)
    else:
        u = (t - 0.45) / 0.55
        sc = min(1.02, 0.94 + 0.06 * math.sin(u * math.pi * 0.5))
    alpha = min(0.92, t * 3.5)

    p.save()
    # 乘上外層卡片的透明度，確保卡片淡出時紅章同步平順消失
    p.setOpacity(p.opacity() * alpha)
    p.translate(center)
    p.rotate(-11.5)
    p.scale(sc, sc)

    col = QColor(color_hex)
    if not col.isValid():
        col = QColor("#b03a3e")
    txt = (label or "已回復").strip()
    box_w = max(108.0, min(168.0, len(txt) * 20.0 + 44.0))
    box = QRectF(-box_w * 0.5, -23.0, box_w, 46.0)
    p.setPen(QPen(col, 2.6))
    p.setBrush(QColor(col.red(), col.green(), col.blue(), 18))
    p.drawRoundedRect(box, 4.0, 4.0)
    p.setPen(QPen(col, 1.0))
    p.drawRoundedRect(box.adjusted(4, 4, -4, -4), 2.0, 2.0)

    p.setFont(QFont(font_family, 13, QFont.Bold))
    p.drawText(box, Qt.AlignCenter, txt)
    p.restore()


def render_postcard_scene(
    p: QPainter,
    rect: QRectF,
    card: Optional[dict],
    cfg: dict,
    enter_t: float = 1.0,
    stamp_t: Optional[float] = None,
    exit_a: float = 1.0,
    show_idle_placeholder: bool = False,
) -> None:
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)

    font_family = str(cfg.get("font_family") or resolve_bundled_default_font())
    bg_hex = str(cfg.get("bg_color", "#f5f2ea"))
    bd_hex = str(cfg.get("border_color", "#c7c0b3"))
    acc_hex = str(cfg.get("accent_color", "#2f5d6b"))
    txt_hex = str(cfg.get("text_color", "#1c1b19"))
    mut_hex = str(cfg.get("muted_color", "#756f65"))
    frame_style = str(cfg.get("frame_style", "ed_gallery"))
    bg_op = max(40, min(100, int(cfg.get("bg_opacity", 97) or 97)))
    station = str(cfg.get("station_title", "LATE NIGHT RADIO") or "LATE NIGHT RADIO")
    stamp_label = str(cfg.get("stamp_label", "已回復") or "已回復")
    stamp_color = str(cfg.get("stamp_color", "#b03a3e") or "#b03a3e")

    if card is None:
        if show_idle_placeholder:
            r = rect.adjusted(14, 14, -14, -14)
            draw_jp_card_frame(p, r, frame_style=frame_style, bg_color=bg_hex, bg_alpha=int(bg_op * 2.55), border_color=bd_hex, accent_color=acc_hex)
            p.setPen(QColor(txt_hex))
            p.setFont(QFont(font_family, 13, QFont.Bold))
            p.drawText(r.adjusted(24, 34, -24, -60), Qt.AlignCenter, "觀眾明信片信箱 · 等待主播抽出展示")
            p.setPen(QColor(mut_hex))
            p.setFont(QFont(font_family, 9))
            cmd = str(cfg.get("command", "!投稿"))
            p.drawText(r.adjusted(24, 96, -24, -20), Qt.AlignCenter, f"聊天室輸入 {cmd} 內容，投稿會先進入後台審核信箱")
        return

    e = 1.0 - (1.0 - max(0.0, min(1.0, enter_t))) ** 3
    slide_x = (1.0 - e) * 34.0
    # 蓋章瞬間極細微紙張震動感
    shake_y = 0.0
    if stamp_t is not None and 0.12 <= stamp_t <= 0.35:
        shake_y = math.sin((stamp_t - 0.12) * 55.0) * 2.5 * (1.0 - (stamp_t - 0.12) / 0.23)

    p.save()
    p.setOpacity(max(0.0, min(1.0, e * exit_a)))
    r = rect.adjusted(14 + slide_x, 14 + shake_y, -14 + slide_x, -14 + shake_y)
    draw_jp_card_frame(p, r, frame_style=frame_style, bg_color=bg_hex, bg_alpha=int(bg_op * 2.55), border_color=bd_hex, accent_color=acc_hex)

    # 內側經典明信片雙細邊
    inner = r.adjusted(12, 12, -12, -12)
    p.setPen(QPen(QColor(bd_hex), 0.9))
    p.setBrush(Qt.NoBrush)
    p.drawRect(inner)

    scale = max(0.75, min(1.45, r.width() / 620.0))

    # 頂部電台眉標與編號
    cid = int(card.get("id", 1) or 1)
    is_sc = bool(card.get("is_sc", False))
    sc_str = str(card.get("sc_amount_str", "") or "")
    header_txt = f"POSTCARD NO.{cid:03d}  ·  {station}"
    if is_sc and sc_str:
        header_txt += f"  ·  SC {sc_str}"

    p.setPen(QColor("#a87b2b" if is_sc else acc_hex))
    p.setFont(QFont(font_family, max(8, int(9 * scale)), QFont.Bold))
    p.drawText(inner.adjusted(18, 12, -135 * scale, -inner.height() + 34 * scale), Qt.AlignLeft | Qt.AlignVCenter, header_txt)

    # 寄件觀眾＋陪伴場次
    disp = str(card.get("display_name", "觀眾"))
    visits = int(card.get("visits", 1) or 1)
    p.setPen(QColor(txt_hex))
    p.setFont(QFont(font_family, max(12, int(15 * scale)), QFont.Bold))
    p.drawText(inner.adjusted(18, int(34 * scale), -135 * scale, -inner.height() + int(68 * scale)), Qt.AlignLeft | Qt.AlignVCenter, f"FROM  {disp}")

    p.setPen(QColor(mut_hex))
    p.setFont(QFont(font_family, max(8, int(9 * scale))))
    visit_badge = f"初見來信 · 第 1 場" if visits <= 1 else f"老友來信 · 陪伴本台第 {visits} 場"
    p.drawText(inner.adjusted(18, int(64 * scale), -135 * scale, -inner.height() + int(86 * scale)), Qt.AlignLeft | Qt.AlignVCenter, f"{visit_badge}  ·  {card.get('date_str', '')} {card.get('time_str', '')}")

    # 右上齒孔郵票＋波浪郵戳
    stamp_w = 64.0 * scale
    stamp_h = 78.0 * scale
    stamp_r = QRectF(inner.right() - stamp_w - 16, inner.top() + 14, stamp_w, stamp_h)
    _draw_perforated_stamp(p, stamp_r, acc_hex, is_sc, font_family)
    _draw_postmark(p, QPointF(stamp_r.left() - 28 * scale, stamp_r.bottom() - 26 * scale), str(card.get("date_str", "")), station, QColor(mut_hex), font_family)

    # 中央分隔細線
    sep_y = inner.top() + 94.0 * scale
    p.setPen(QPen(QColor(bd_hex), 1.0))
    p.drawLine(QPointF(inner.left() + 18, sep_y), QPointF(inner.right() - 18, sep_y))

    # 明信片淡橫線書寫區（精準依字體高度排版，讓每一行字穩穩落在橫線上）
    body_r = QRectF(inner.left() + 20, sep_y + 10 * scale, inner.width() - 40, inner.bottom() - sep_y - 38 * scale)
    msg_font = QFont(font_family, max(11, int(13 * scale)))
    fm = QFontMetricsF(msg_font)
    line_step = max(28.0, math.ceil(fm.height() * 1.48))
    num_rules = max(1, int(body_r.height() // line_step))

    line_pen = QPen(QColor(bd_hex), 0.7, Qt.DotLine)
    p.setPen(line_pen)
    for i in range(num_rules):
        ly = body_r.top() + (i + 1) * line_step
        p.drawLine(QPointF(body_r.left(), ly), QPointF(body_r.right(), ly))

    # 逐行對齊橫線繪製內文（基線緊貼每條點線上方）
    wrapped_lines = _wrap_text_to_lines(str(card.get("message", "")), fm, body_r.width() - 4.0, num_rules)
    p.setPen(QColor(txt_hex))
    p.setFont(msg_font)
    baseline_lift = max(4.5, fm.descent() + 3.0)
    for i, line_txt in enumerate(wrapped_lines):
        if not line_txt:
            continue
        rule_y = body_r.top() + (i + 1) * line_step
        p.drawText(QPointF(body_r.left() + 2.0, rule_y - baseline_lift), line_txt)

    # 底部小字
    p.setPen(QColor(mut_hex))
    p.setFont(QFont(font_family, max(7, int(8 * scale))))
    p.drawText(inner.adjusted(18, inner.height() - 26 * scale, -18, -6), Qt.AlignLeft | Qt.AlignVCenter, "YTSC STUDIO · POSTAL ARCHIVE")

    # 紅墨「已讀」蓋章動畫
    if stamp_t is not None:
        _draw_read_stamp(
            p,
            QPointF(inner.right() - 94 * scale, inner.bottom() - 56 * scale),
            stamp_label,
            stamp_color,
            stamp_t / 0.42,
            font_family,
        )

    p.restore()


class OBSPostcardWindow(QWidget):
    """60 FPS OBS 透明明信片展示浮窗"""

    _RESIZE_EDGE = 14

    def __init__(self, main_app, engine: PostcardMailboxEngine):
        super().__init__()
        self.main_app = main_app
        self.engine = engine
        self.setWindowTitle("[OBS 畫面] 觀眾明信片信箱")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setMinimumSize(460, 270)
        self.resize(640, 380)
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

        self.engine.stage_updated.connect(self._on_stage_or_cfg_changed)
        self.engine.config_changed.connect(self._on_stage_or_cfg_changed)

    def _on_stage_or_cfg_changed(self) -> None:
        if not self._timer.isActive():
            self._timer.start(16)
        self.update()

    def _tick(self) -> None:
        self.engine.step_animation()
        now = time.monotonic()
        in_intro = now < self._intro_until
        if not in_intro and not self._intro_cleared:
            self._intro_cleared = True
            self.update()

        card = self.engine.on_air_card
        if card is not None:
            entering = (now - self.engine.on_air_started) < 0.55
            stamping = self.engine.stamp_started is not None
            if entering or stamping:
                if self._timer.interval() != 16:
                    self._timer.setInterval(16)
                self.update()
                return
            # 靜態停留展示期間不再每秒 60 次無意義重繪，切為省電待機
            self._timer.stop()
            return

        if in_intro:
            if self._timer.interval() != 200:
                self._timer.setInterval(200)
            return

        # 完全待機且無動畫時停止計時器（零背景 CPU 耗能）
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
        act_stamp = menu.addAction("蓋章「已回復」並收起")
        act_clear = menu.addAction("直接收回畫面")
        menu.addSeparator()
        act_close = menu.addAction("關閉明信片浮窗")
        chosen = menu.exec_(event.globalPos())
        if chosen == act_stamp:
            self.engine.stamp_and_archive_on_air()
        elif chosen == act_clear:
            self.engine.clear_on_air()
        elif chosen == act_close:
            self.close()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        now = time.monotonic()
        enter_t = 1.0
        stamp_t = None
        exit_a = 1.0
        if self.engine.on_air_card is not None:
            enter_t = min(1.0, max(0.0, (now - self.engine.on_air_started) / 0.48))
            if self.engine.stamp_started is not None:
                st = max(0.0, now - self.engine.stamp_started)
                stamp_t = st
                if st > 1.50:
                    exit_a = max(0.0, 1.0 - (st - 1.50) / 0.55)

        show_guide = self._hover_in or (now < self._intro_until)
        render_postcard_scene(
            p,
            QRectF(0, 0, self.width(), self.height()),
            self.engine.on_air_card,
            self.engine.cfg(),
            enter_t=enter_t,
            stamp_t=stamp_t,
            exit_a=exit_a,
            show_idle_placeholder=show_guide,
        )
        if show_guide:
            p.setPen(QPen(QColor(175, 170, 160, 130), 1.0, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(1.5, 1.5, self.width() - 3.0, self.height() - 3.0))
        p.end()

    def closeEvent(self, event) -> None:
        self._timer.stop()
        if self.main_app and hasattr(self.main_app, "on_postcard_obs_closed"):
            self.main_app.on_postcard_obs_closed()
        super().closeEvent(event)


class _PostcardPreviewWidget(QWidget):
    def __init__(self, engine: PostcardMailboxEngine, parent=None):
        super().__init__(parent)
        self.engine = engine
        self._card: Optional[dict] = None
        self.setMinimumHeight(230)

    def set_card(self, card: Optional[dict]) -> None:
        self._card = card
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        card = self._card or {
            "id": 1,
            "display_name": "深夜聽眾A",
            "message": "點選左側來信即可預覽；確認內容沒問題再按「抽出展示」，不會讓怪訊息直接衝上直播畫面。",
            "is_sc": False,
            "sc_amount_str": "",
            "visits": 12,
            "date_str": datetime.now().strftime("%Y.%m.%d"),
            "time_str": datetime.now().strftime("%H:%M"),
            "status": "pending",
        }
        vw, vh = 620.0, 365.0
        sc = min(max(1, self.width()) / vw, max(1, self.height()) / vh)
        ox = (self.width() - vw * sc) * 0.5
        oy = (self.height() - vh * sc) * 0.5
        p.translate(ox, oy)
        p.scale(sc, sc)
        render_postcard_scene(
            p,
            QRectF(0, 0, vw, vh),
            card,
            self.engine.cfg(),
            enter_t=1.0,
            stamp_t=1.0 if card.get("status") == "archived" else None,
            exit_a=1.0,
            show_idle_placeholder=False,
        )
        p.end()


class PostcardMailboxDialog(QDialog):
    """[設定] 深夜電台觀眾明信片信箱"""

    def __init__(self, main_app, engine: PostcardMailboxEngine, parent=None):
        super().__init__(parent or main_app)
        self.main_app = main_app
        self.engine = engine
        self.setWindowTitle("[設定] 深夜電台觀眾明信片信箱")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.setMinimumSize(860, 640)
        self.resize(940, 690)
        self.setProperty("_ytsc_dark_qss", MAIN_STYLESHEET)
        self.setStyleSheet(remap_stylesheet_for_theme(MAIN_STYLESHEET))

        self._loading = True
        self._shown_cards: List[dict] = []
        self._init_ui()
        self._load_cfg()
        self._loading = False
        self.refresh_inbox()
        self.engine.inbox_changed.connect(self.refresh_inbox)
        apply_theme_to_widget(self)

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        ico = QLabel()
        ico.setPixmap(get_duotone_pixmap("chat", 22, "cyan"))
        tv = QVBoxLayout()
        tv.setSpacing(2)
        t_lbl = QLabel("深夜電台「觀眾明信片信箱」")
        t_lbl.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {TEXT_PRIMARY};")
        s_lbl = QLabel("觀眾投稿先進後台審核信箱，主播挑選後抽出展示於 OBS；唸完一鍵蓋章「已回復」並平滑淡出。")
        s_lbl.setStyleSheet(f"font-size: 12px; color: {TEXT_SUB};")
        tv.addWidget(t_lbl)
        tv.addWidget(s_lbl)
        hdr.addWidget(ico)
        hdr.addLayout(tv, 1)

        self.btn_obs = QPushButton(" 開啟明信片浮窗 (OBS)")
        self.btn_obs.setIcon(get_duotone_icon("play", 15, "cyan"))
        self.btn_obs.setFixedHeight(36)
        self.btn_obs.setStyleSheet(CYAN_BTN_STYLE)
        self.btn_obs.setCursor(Qt.PointingHandCursor)
        self.btn_obs.clicked.connect(lambda: self.main_app.toggle_postcard_obs())
        hdr.addWidget(self.btn_obs)
        root.addLayout(hdr)

        body = QHBoxLayout()
        body.setSpacing(12)

        # 左欄：待審信箱清單
        left_card = make_card_frame()
        lv = QVBoxLayout(left_card)
        lv.setContentsMargins(14, 12, 14, 12)
        lv.setSpacing(8)

        l_top = QHBoxLayout()
        self.lbl_inbox = QLabel("待審信箱 (0)")
        self.lbl_inbox.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {TEXT_PRIMARY};")
        l_top.addWidget(self.lbl_inbox)
        l_top.addStretch()
        self.cmb_box = QComboBox()
        self.cmb_box.addItem("待審信箱", "pending")
        self.cmb_box.addItem("已回復典藏", "archived")
        self.cmb_box.addItem("全部來信", "all")
        self.cmb_box.currentIndexChanged.connect(self.refresh_inbox)
        l_top.addWidget(self.cmb_box)
        lv.addLayout(l_top)

        self.list_inbox = QListWidget()
        self.list_inbox.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list_inbox.currentRowChanged.connect(self._on_row_selected)
        lv.addWidget(self.list_inbox, 1)

        l_btns1 = QHBoxLayout()
        l_btns1.setSpacing(6)
        b_show = QPushButton(" 抽出展示 (OBS)")
        b_show.setIcon(get_duotone_icon("play", 14, "green"))
        b_show.setFixedHeight(34)
        b_show.setStyleSheet(SUCCESS_BTN_STYLE)
        b_show.clicked.connect(self._on_show_selected)

        b_stamp = QPushButton(" 蓋章「已回復」收起")
        b_stamp.setIcon(get_duotone_icon("check", 14, "amber"))
        b_stamp.setFixedHeight(34)
        b_stamp.setStyleSheet(AMBER_BTN_STYLE)
        b_stamp.clicked.connect(self.engine.stamp_and_archive_on_air)
        l_btns1.addWidget(b_show, 1)
        l_btns1.addWidget(b_stamp, 1)
        lv.addLayout(l_btns1)

        l_btns2 = QHBoxLayout()
        l_btns2.setSpacing(6)
        b_demo = QPushButton(" 注入示範來信")
        b_demo.setIcon(get_duotone_icon("sparkle", 14, "purple"))
        b_demo.setFixedHeight(30)
        b_demo.clicked.connect(self._on_inject_demo)

        b_hide = QPushButton(" 收回畫面")
        b_hide.setFixedHeight(30)
        b_hide.clicked.connect(self.engine.clear_on_air)

        b_del = QPushButton(" 略過刪除")
        b_del.setIcon(get_duotone_icon("trash", 14, "rose"))
        b_del.setFixedHeight(30)
        b_del.clicked.connect(self._on_delete_selected)

        l_btns2.addWidget(b_demo, 1)
        l_btns2.addWidget(b_hide)
        l_btns2.addWidget(b_del)
        lv.addLayout(l_btns2)

        # 右欄：明信片預覽 ＋ 電台設定
        right_col = QVBoxLayout()
        right_col.setSpacing(12)

        prev_card = make_card_frame()
        pv = QVBoxLayout(prev_card)
        pv.setContentsMargins(14, 12, 14, 12)
        pv.setSpacing(8)
        p_hdr = QHBoxLayout()
        p_lbl = QLabel("明信片樣貌預覽")
        p_lbl.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {TEXT_PRIMARY};")
        p_hdr.addWidget(p_lbl)
        p_hdr.addStretch()
        pv.addLayout(p_hdr)

        self.preview = _PostcardPreviewWidget(self.engine, self)
        pv.addWidget(self.preview, 1)
        right_col.addWidget(prev_card, 1)

        cfg_card = make_card_frame()
        cv = QVBoxLayout(cfg_card)
        cv.setContentsMargins(14, 12, 14, 12)
        cv.setSpacing(8)
        self.chk_enabled = QCheckBox("啟用聊天室明信片投稿收件")
        self.chk_enabled.toggled.connect(self._save)
        cv.addWidget(self.chk_enabled)

        self.chk_sc = QCheckBox("自動將帶有留言的 SC / 斗內收進信箱（附 VIP 郵票）")
        self.chk_sc.toggled.connect(self._save)
        cv.addWidget(self.chk_sc)

        r1 = QHBoxLayout()
        r1.addWidget(QLabel("投稿指令："))
        self.in_cmd = QLineEdit()
        self.in_cmd.textChanged.connect(self._save)
        r1.addWidget(self.in_cmd, 1)
        r1.addWidget(QLabel("電台郵戳名："))
        self.in_station = QLineEdit()
        self.in_station.textChanged.connect(self._save)
        r1.addWidget(self.in_station, 1)
        cv.addLayout(r1)

        r2 = QHBoxLayout()
        r2.addWidget(QLabel("紅章文字："))
        self.in_stamp = QLineEdit()
        self.in_stamp.textChanged.connect(self._save)
        r2.addWidget(self.in_stamp, 1)
        r2.addWidget(QLabel("紙卡畫框："))
        self.cmb_frame = QComboBox()
        for fid, fname in FRAME_STYLE_OPTIONS:
            self.cmb_frame.addItem(fname, fid)
        self.cmb_frame.currentIndexChanged.connect(self._save)
        attach_frame_style_hover_preview(self.cmb_frame)
        r2.addWidget(self.cmb_frame, 1)
        cv.addLayout(r2)
        right_col.addWidget(cfg_card)

        body.addWidget(left_card, 10)
        body.addLayout(right_col, 13)
        root.addLayout(body, 1)

    def _load_cfg(self) -> None:
        cfg = self.engine.cfg()
        self.chk_enabled.setChecked(bool(cfg.get("enabled", True)))
        self.chk_sc.setChecked(bool(cfg.get("auto_collect_sc", True)))
        self.in_cmd.setText(str(cfg.get("command", "!投稿, !明信片")))
        self.in_cmd.setCursorPosition(0)
        self.in_station.setText(str(cfg.get("station_title", "LATE NIGHT RADIO")))
        self.in_station.setCursorPosition(0)
        self.in_stamp.setText(str(cfg.get("stamp_label", "已回復")))
        self.in_stamp.setCursorPosition(0)
        fi = self.cmb_frame.findData(str(cfg.get("frame_style", "ed_gallery")))
        if fi >= 0:
            self.cmb_frame.setCurrentIndex(fi)

    def _save(self, *_args) -> None:
        if self._loading:
            return
        cfg = self.engine.cfg()
        cfg["enabled"] = self.chk_enabled.isChecked()
        cfg["auto_collect_sc"] = self.chk_sc.isChecked()
        cfg["command"] = self.in_cmd.text().strip() or "!投稿"
        cfg["station_title"] = self.in_station.text().strip() or "LATE NIGHT RADIO"
        cfg["stamp_label"] = self.in_stamp.text().strip() or "已回復"
        cfg["frame_style"] = str(self.cmb_frame.currentData() or "ed_gallery")
        self.preview.update()
        self.engine.config_changed.emit()
        if self.main_app and hasattr(self.main_app, "save_config"):
            self.main_app.save_config()

    def refresh_inbox(self) -> None:
        mode = str(self.cmb_box.currentData() or "pending")
        if mode == "all":
            cards = list(self.engine.inbox)
        else:
            cards = [c for c in self.engine.inbox if c.get("status") == mode]
        self._shown_cards = cards
        pend_n = sum(1 for c in self.engine.inbox if c.get("status") == "pending")
        self.lbl_inbox.setText(f"待審信箱（待審 {pend_n} / 總計 {len(self.engine.inbox)}）")

        prev_sel_id = None
        cur_row = self.list_inbox.currentRow()
        if 0 <= cur_row < len(self._shown_cards):
            prev_sel_id = self._shown_cards[cur_row]["id"]

        self.list_inbox.clear()
        sel_idx = 0
        for idx, c in enumerate(cards):
            tag = "[SC] " if c.get("is_sc") else ""
            st = "[已回復] " if c.get("status") == "archived" else ""
            snippet = str(c.get("message", "")).replace("\n", " ")
            if len(snippet) > 34:
                snippet = snippet[:34] + "..."
            item = QListWidgetItem(f"{st}{tag}{c.get('display_name')} ({c.get('time_str')})\n{snippet}")
            self.list_inbox.addItem(item)
            if prev_sel_id is not None and c["id"] == prev_sel_id:
                sel_idx = idx
        if cards:
            self.list_inbox.setCurrentRow(sel_idx)
        else:
            self.preview.set_card(None)

    def _selected_card(self) -> Optional[dict]:
        row = self.list_inbox.currentRow()
        if 0 <= row < len(self._shown_cards):
            return self._shown_cards[row]
        return None

    def _on_row_selected(self, row: int) -> None:
        if 0 <= row < len(self._shown_cards):
            self.preview.set_card(self._shown_cards[row])
        else:
            self.preview.set_card(None)

    def _on_show_selected(self) -> None:
        card = self._selected_card()
        if not card:
            return
        if not (getattr(self.main_app, "postcard_obs_window", None) and self.main_app.postcard_obs_window.isVisible()):
            self.main_app.toggle_postcard_obs()
        self.engine.show_on_air(card["id"])

    def _on_inject_demo(self) -> None:
        card = self.engine.inject_demo_cards()
        if self.cmb_box.currentData() != "pending":
            self.cmb_box.setCurrentIndex(0)
        if self._shown_cards:
            self.list_inbox.setCurrentRow(0)
            self.preview.set_card(card)

    def _on_delete_selected(self) -> None:
        card = self._selected_card()
        if card:
            self.engine.delete_card(card["id"])

    def update_obs_btn_state(self, is_open: bool) -> None:
        if is_open:
            self.btn_obs.setText(" 關閉明信片浮窗 (OBS)")
            self.btn_obs.setIcon(get_duotone_icon("stop", 15, "rose"))
            self.btn_obs.setProperty("_ytsc_dark_qss", STOP_BTN_STYLE)
            self.btn_obs.setStyleSheet(remap_stylesheet_for_theme(STOP_BTN_STYLE))
        else:
            self.btn_obs.setText(" 開啟明信片浮窗 (OBS)")
            self.btn_obs.setIcon(get_duotone_icon("play", 15, "cyan"))
            self.btn_obs.setProperty("_ytsc_dark_qss", CYAN_BTN_STYLE)
            self.btn_obs.setStyleSheet(remap_stylesheet_for_theme(CYAN_BTN_STYLE))
