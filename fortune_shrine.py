"""
「今日命運籤詩亭」— 結合觀眾歷史履歷的版畫翻牌抽籤浮窗 (YTSC Studio v1.1)：
1. FortuneShrineEngine — 監聽聊天室 !抽籤 / !運勢（支援每場限抽一次、SC 金箔特等籤），讀取觀眾陪伴場次與簽到紀錄生成專屬籤文
2. OBSFortuneWindow    — 60 FPS 版畫／塔羅 3D 翻牌動畫 OBS 浮窗（[OBS 畫面] 今日命運籤詩亭）
3. FortuneShrineDialog — 自訂籤庫（新增／編輯／刪除籤詩與宜忌）、抽籤規則、即時籤詩預覽與試抽工作室
"""
import copy
from datetime import datetime
import hashlib
import math
import os
import random
import re
import threading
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
    QPixmap,
    QPolygonF,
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
from utils import BoundedLRUCache, format_display_name, get_http_session

_FORTUNE_AVATAR_CACHE = BoundedLRUCache(maxsize=256)
_FORTUNE_AVATAR_PENDING = set()
_FORTUNE_FACE_CACHE = BoundedLRUCache(maxsize=12)

_TIER_SUB_EN = {
    "特大吉": "SUPREME LUCK",
    "大吉": "GREAT FORTUNE",
    "中吉": "GOOD FORTUNE",
    "小吉": "MODEST LUCK",
    "末吉": "RISING LUCK",
}

FORTUNE_TIERS: List[Tuple[str, str, str]] = [
    ("特大吉", "#8c7448", "#f7f3ea"),
    ("大吉", "#8c585a", "#f6f0ef"),
    ("中吉", "#546e62", "#eff4f1"),
    ("小吉", "#53687a", "#eff2f5"),
    ("末吉", "#6d6275", "#f2f0f4"),
]

DEFAULT_FORTUNE_DECK: List[dict] = [
    {"tier": "特大吉", "verse": "星河皆為你讓路，今晚點歌必中、抽獎必歐，好運連成一道光。", "do": "大膽許願、多喝溫水", "dont": "提早關掉直播偷溜"},
    {"tier": "特大吉", "verse": "稀有金光降臨之日！本場所有溫柔與驚喜都正朝你飛奔而來。", "do": "刷滿 888、截圖留念", "dont": "懷疑自己的好運氣"},
    {"tier": "大吉", "verse": "晚風正好，歌聲入耳。今天適合把煩惱交給旋律，安心當個快樂聽眾。", "do": "戴上耳機、細聽慢歌", "dont": "一邊看台一邊加班"},
    {"tier": "大吉", "verse": "人氣與緣分雙雙走高，今日發言特別容易被主播一眼捕捉並唸出！", "do": "留下一句溫暖的話", "dont": "潛水太久忘記呼吸"},
    {"tier": "大吉", "verse": "靈感如泉湧，不管工作學業都能順順收尾，今晚值得獎勵自己一杯飲料。", "do": "買杯喜歡的飲料配台", "dont": "熬夜後悔沒早睡"},
    {"tier": "大吉", "verse": "如願以償之兆。心裡默默期待的小事，最近三天內會有好消息。", "do": "保持微笑、準時簽到", "dont": "忘記吃晚餐"},
    {"tier": "中吉", "verse": "穩中帶甜的一天。雖然偶爾有小插曲，但最後都會化作好笑的回憶。", "do": "跟著聊天室一起刷梗", "dont": "手滑打錯主播名字"},
    {"tier": "中吉", "verse": "微風輕拂心頭，平靜就是最棒的運氣。今晚適合舒舒服服掛台放空。", "do": "伸懶腰、換個舒服姿勢", "dont": "同時開十個分頁"},
    {"tier": "中吉", "verse": "小確幸正在路上！可能是一首剛好戳中你的歌，或是一頓意外好吃的宵夜。", "do": "點一首懷舊老歌", "dont": "猶豫太久錯過好康"},
    {"tier": "中吉", "verse": "貴人就在聊天室裡，多跟左右鄰居打個招呼，心情會亮起來。", "do": "跟初見觀眾說聲安安", "dont": "把音量開到爆表"},
    {"tier": "小吉", "verse": "淡淡的幸運像茶香一樣耐人尋味，不急不躁，好運會在後半場發酵。", "do": "泡杯熱茶、慢慢欣賞", "dont": "三心二意切換視窗"},
    {"tier": "小吉", "verse": "今天走的是低調可愛路線，雖然安靜但存在感其實比你以為的高很多。", "do": "偶爾冒出來刷個貼圖", "dont": "以為主播沒看到你"},
    {"tier": "小吉", "verse": "小小轉折帶來小小驚喜，換個角度看事情會發現其實沒那麼難。", "do": "深呼吸、聽完下一首歌", "dont": "盯著時鐘算時間"},
    {"tier": "末吉", "verse": "今日容易嘴瓢或手滑，但反而會製造出全場最歡樂的節目效果！", "do": "放寬心大笑三聲", "dont": "跟自動選字硬碰硬"},
    {"tier": "末吉", "verse": "運勢正在蓄力中，把今天的平淡存起來，明天會一次加倍奉還給你。", "do": "早點休息養精蓄銳", "dont": "半夜偷點超辣宵夜"},
    {"tier": "末吉", "verse": "小心被主播突然點名考驗反應！保持警覺就能華麗過關。", "do": "隨時準備好回覆表情", "dont": "掛台偷打瞌睡"},
]


def get_fortune_cfg(main_app) -> dict:
    prof = (
        main_app.get_active_profile()
        if main_app and hasattr(main_app, "get_active_profile") and hasattr(main_app, "active_slot")
        else {}
    )
    cfg = prof.setdefault("fortune_cfg", {})
    defaults = {
        "enabled": True,
        "command": "!抽籤, !運勢",
        "once_per_session": True,
        "deterministic_daily": True,
        "sc_golden_fortune": True,
        "display_seconds": 7,
        "shrine_title": "今日命運籤詩亭",
        "custom_deck": copy.deepcopy(DEFAULT_FORTUNE_DECK),
        "frame_style": "ed_gallery",
        "bg_color": "#f5f2ea",
        "border_color": "#c6bfb2",
        "accent_color": "#a8383b",
        "text_color": "#1c1b19",
        "muted_color": "#746e64",
        "font_family": resolve_bundled_default_font(),
        "bg_opacity": 97,
    }
    for k, v in defaults.items():
        if k not in cfg:
            cfg[k] = copy.deepcopy(v) if isinstance(v, (list, dict)) else v
    if not isinstance(cfg.get("custom_deck"), list) or not cfg["custom_deck"]:
        cfg["custom_deck"] = copy.deepcopy(DEFAULT_FORTUNE_DECK)
    return cfg


def _tier_colors(tier: str, is_golden: bool = False) -> Tuple[str, str]:
    if is_golden:
        return "#8c7448", "#f7f3ea"
    for name, fg, bg in FORTUNE_TIERS:
        if name == tier:
            return fg, bg
    return "#8c585a", "#f6f0ef"


def _matches_fortune_cmd(raw_msg: str, cmd_str: str) -> bool:
    text = str(raw_msg or "").strip().lower()
    if not text:
        return False
    cmds = [c.strip().lower() for c in re.split(r"[,，、;\n]+", str(cmd_str or "!抽籤")) if c.strip()]
    for c in cmds:
        if text == c or text.startswith(c + " "):
            return True
    return False


class FortuneShrineEngine(QObject):
    """結合觀眾資料庫履歷的抽籤佇列引擎"""

    queue_updated = pyqtSignal()
    history_updated = pyqtSignal()
    config_changed = pyqtSignal()
    avatar_ready = pyqtSignal(str, bytes)

    def __init__(self, main_app):
        super().__init__(main_app if isinstance(main_app, QObject) else None)
        self.main_app = main_app
        self.active_draw: Optional[dict] = None
        self.pending_queue: List[dict] = []
        self.recent_draws: List[dict] = []
        self._drawn_viewers_session = set()
        self._seq = 0
        self.avatar_ready.connect(self._on_avatar_bytes)

    def cfg(self) -> dict:
        return get_fortune_cfg(self.main_app)

    def _on_avatar_bytes(self, url: str, data: bytes) -> None:
        _FORTUNE_AVATAR_PENDING.discard(url)
        if not data:
            return
        pix = QPixmap()
        if pix.loadFromData(data) and not pix.isNull():
            _FORTUNE_AVATAR_CACHE.set(url, pix)
            self.queue_updated.emit()

    def _ensure_avatar_loaded(self, url: str) -> None:
        u = str(url or "").strip()
        if not u or not u.startswith(("http://", "https://")):
            return
        if _FORTUNE_AVATAR_CACHE.get(u) is not None or u in _FORTUNE_AVATAR_PENDING:
            return
        _FORTUNE_AVATAR_PENDING.add(u)

        def _worker():
            raw = b""
            try:
                dl_url = re.sub(r"=s\d+-c", "=s128-c", u)
                resp = get_http_session().get(dl_url, timeout=6)
                if resp.status_code == 200 and resp.content:
                    raw = resp.content
                else:
                    resp2 = get_http_session().get(u, timeout=6)
                    if resp2.status_code == 200 and resp2.content:
                        raw = resp2.content
            except Exception:
                raw = b""
            try:
                self.avatar_ready.emit(u, raw)
            except RuntimeError:
                _FORTUNE_AVATAR_PENDING.discard(u)

        threading.Thread(target=_worker, daemon=True).start()

    def _lookup_history_and_avatar(self, viewer_key: str, is_member: bool = False, is_golden: bool = False) -> Tuple[str, str]:
        db = getattr(self.main_app, "audience_db", None)
        info = None
        if db is not None and viewer_key:
            try:
                info = db.get_viewer_history_summary(viewer_key)
            except Exception:
                info = None

        parts: List[str] = []
        db_avatar = ""
        if info and info.get("found"):
            db_avatar = str(info.get("avatar_url") or "")
            sess = int(info.get("total_sessions", 0) or 0)
            msgs = int(info.get("msg_count", 0) or 0)
            streak = int(info.get("current_streak", 0) or 0)
            mem = bool(is_member or info.get("is_member", False))
            if sess <= 1:
                parts.append("初遇星光・第 1 場")
            else:
                parts.append(f"陪伴本台第 {sess} 場")
            if streak >= 2:
                parts.append(f"連簽 {streak} 場")
            elif msgs >= 10:
                parts.append(f"累積 {msgs} 則發言")
            if mem:
                parts.append("會員氣場加持")
        else:
            if is_member:
                parts.append("頻道會員氣場加持")
            else:
                parts.append("今晚限定邂逅籤")

        if is_golden:
            parts.append("SC 金箔特等祈願")
        return " · ".join(parts), db_avatar

    def draw_for_viewer(
        self,
        viewer_key: str,
        display_name: str,
        is_member: bool = False,
        is_golden: bool = False,
        force_preview: bool = False,
        avatar_url: str = "",
    ) -> dict:
        cfg = self.cfg()
        deck = cfg.get("custom_deck") or DEFAULT_FORTUNE_DECK
        if is_golden:
            gold_pool = [d for d in deck if d.get("tier") in ("特大吉", "大吉")]
            pool = gold_pool if gold_pool else deck
        else:
            pool = deck

        if cfg.get("deterministic_daily", True) and not is_golden and not force_preview:
            seed_str = f"{viewer_key}|{datetime.now().strftime('%Y-%m-%d')}"
            h = int(hashlib.sha256(seed_str.encode("utf-8")).hexdigest()[:8], 16)
            chosen = pool[h % len(pool)]
            slip_no = (h % 99) + 1
        else:
            chosen = random.choice(pool)
            slip_no = random.randint(1, 99)

        self._seq += 1
        disp_s = max(3, min(25, int(cfg.get("display_seconds", 7) or 7)))
        tier = "特大吉" if is_golden else str(chosen.get("tier", "大吉"))
        note, db_avatar = self._lookup_history_and_avatar(viewer_key, is_member=is_member, is_golden=is_golden)
        final_avatar = str(avatar_url or "").strip() or db_avatar
        if final_avatar:
            self._ensure_avatar_loaded(final_avatar)

        draw = {
            "seq": self._seq,
            "slip_no": slip_no,
            "viewer_key": str(viewer_key or display_name),
            "display_name": format_display_name(str(display_name or "觀眾")),
            "avatar_url": final_avatar,
            "tier": tier,
            "verse": str(chosen.get("verse", "")),
            "do": str(chosen.get("do", "")),
            "dont": str(chosen.get("dont", "")),
            "history_note": note,
            "is_member": bool(is_member),
            "is_golden": bool(is_golden),
            "date_str": datetime.now().strftime("%Y.%m.%d"),
            "display_seconds": float(disp_s),
            "total_duration": 1.15 + float(disp_s) + 0.55,
        }

        self.recent_draws.insert(0, draw)
        if len(self.recent_draws) > 60:
            self.recent_draws = self.recent_draws[:60]
        self.history_updated.emit()

        if force_preview or self.active_draw is None:
            draw["started_at"] = time.monotonic()
            self.active_draw = draw
        else:
            self.pending_queue.append(draw)
        self.queue_updated.emit()
        return draw

    def handle_chat_message(
        self,
        viewer_key: str,
        display_name: str,
        message: str,
        is_member: bool = False,
        avatar_url: str = "",
    ) -> bool:
        cfg = self.cfg()
        if not cfg.get("enabled", True):
            return False
        if not _matches_fortune_cmd(message, str(cfg.get("command", "!抽籤, !運勢"))):
            return False
        vkey = str(viewer_key or display_name)
        if cfg.get("once_per_session", True) and vkey in self._drawn_viewers_session:
            return False
        self._drawn_viewers_session.add(vkey)
        self.draw_for_viewer(vkey, display_name, is_member=is_member, is_golden=False, avatar_url=avatar_url)
        return True

    def handle_donation(self, display_name: str, avatar_url: str = "") -> None:
        cfg = self.cfg()
        if not cfg.get("enabled", True) or not cfg.get("sc_golden_fortune", True):
            return
        self.draw_for_viewer(f"sc_{display_name}", display_name, is_member=True, is_golden=True, avatar_url=avatar_url)

    def reset_session_draws(self) -> None:
        self._drawn_viewers_session.clear()

    def advance_if_done(self, now: Optional[float] = None) -> None:
        if self.active_draw is None:
            return
        t = time.monotonic() if now is None else now
        dur = float(self.active_draw.get("total_duration", 8.5))
        if t - float(self.active_draw.get("started_at", t)) >= dur:
            if self.pending_queue:
                nxt = self.pending_queue.pop(0)
                nxt["started_at"] = t
                self.active_draw = nxt
            else:
                self.active_draw = None
            self.queue_updated.emit()


def _draw_circular_avatar(
    p: QPainter,
    center: QPointF,
    radius: float,
    avatar_pix: Optional[QPixmap],
    display_name: str,
    ring_hex: str,
    is_golden: bool,
    font_family: str,
) -> None:
    p.save()
    rc = QColor(ring_hex)
    if not rc.isValid():
        rc = QColor("#a83234")
    box = QRectF(center.x() - radius, center.y() - radius, radius * 2.0, radius * 2.0)

    # 柔和頭像接觸投影
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(0, 0, 0, 32))
    p.drawEllipse(center + QPointF(0.0, 1.8), radius + 1.5, radius + 1.5)

    # 圓形裁切繪製真實觀眾頭像（或高質感首字徽章）
    clip = QPainterPath()
    clip.addEllipse(box)
    p.save()
    p.setClipPath(clip)
    if avatar_pix is not None and not avatar_pix.isNull():
        scaled = avatar_pix.scaled(
            int(math.ceil(radius * 2.0)),
            int(math.ceil(radius * 2.0)),
            Qt.KeepAspectRatioByExpanding,
            Qt.SmoothTransformation,
        )
        sx = (scaled.width() - box.width()) * 0.5
        sy = (scaled.height() - box.height()) * 0.5
        p.drawPixmap(box, scaled, QRectF(sx, sy, box.width(), box.height()))
    else:
        bg_grad = QLinearGradient(box.topLeft(), box.bottomRight())
        bg_grad.setColorAt(0.0, rc.lighter(128))
        bg_grad.setColorAt(1.0, rc.darker(118))
        p.setBrush(bg_grad)
        p.setPen(Qt.NoPen)
        p.drawRect(box)
        ch = (display_name or "觀").strip()[:1].upper()
        p.setPen(QColor("#fffaf0"))
        p.setFont(QFont(font_family, max(11, int(radius * 0.78)), QFont.Bold))
        p.drawText(box, Qt.AlignCenter, ch)
    p.restore()

    # 細緻極簡雙環（低飽和、不厚重）
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor("#f5f3ee"), 1.6))
    p.drawEllipse(center, radius, radius)
    p.setPen(QPen(QColor("#9e885c" if is_golden else ring_hex), 1.0))
    p.drawEllipse(center, radius + 1.1, radius + 1.1)
    p.restore()


def _draw_woodblock_back(p: QPainter, r: QRectF, accent_hex: str, bg_hex: str, is_golden: bool, font_family: str) -> None:
    ac = QColor("#d9b159" if is_golden else "#d8c7a3")
    bg = QColor("#211c14" if is_golden else "#19202b")
    p.setPen(QPen(ac, 2.2))
    p.setBrush(bg)
    p.drawRect(r)

    inner = r.adjusted(10, 10, -10, -10)
    p.setPen(QPen(ac, 1.1))
    p.setBrush(Qt.NoBrush)
    p.drawRect(inner)
    p.drawRect(inner.adjusted(5, 5, -5, -5))

    cx, cy = r.center().x(), r.center().y()
    # 古典羅盤星芒背紋
    p.setPen(QPen(QColor(ac.red(), ac.green(), ac.blue(), 110), 1.0))
    p.drawEllipse(QPointF(cx, cy), 56.0, 56.0)
    p.drawEllipse(QPointF(cx, cy), 46.0, 46.0)
    for rad in (62.0, 40.0):
        diamond = QPolygonF([
            QPointF(cx, cy - rad * 1.45),
            QPointF(cx + rad * 0.85, cy),
            QPointF(cx, cy + rad * 1.45),
            QPointF(cx - rad * 0.85, cy),
        ])
        p.drawPolygon(diamond)

    # 中央反白字牌
    plaque = QRectF(cx - 28, cy - 58, 56, 116)
    p.setBrush(bg)
    p.setPen(QPen(ac, 1.4))
    p.drawRect(plaque)
    p.setPen(ac)
    p.setFont(QFont(font_family, 14, QFont.Bold))
    p.drawText(plaque, Qt.AlignCenter, "今\n日\n運\n勢")


def _render_fortune_front_face(p: QPainter, local_r: QRectF, draw: dict, cfg: dict) -> None:
    """繪製命運籤正面完整排版（供離屏快取一次繪製，翻牌動畫中零重複文字光柵化）。"""
    font_family = str(cfg.get("font_family") or resolve_bundled_default_font())
    bg_hex = str(cfg.get("bg_color", "#f5f2ea"))
    bd_hex = str(cfg.get("border_color", "#c6bfb2"))
    txt_hex = str(cfg.get("text_color", "#1c1b19"))
    mut_hex = str(cfg.get("muted_color", "#746e64"))
    frame_style = str(cfg.get("frame_style", "ed_gallery"))
    bg_op = max(40, min(100, int(cfg.get("bg_opacity", 97) or 97)))
    shrine_title = str(cfg.get("shrine_title", "今日命運籤詩亭") or "今日命運籤詩亭")

    is_golden = bool(draw.get("is_golden", False))
    tier = str(draw.get("tier", "大吉"))
    tier_fg, _tier_bg = _tier_colors(tier, is_golden=is_golden)

    card_bg = "#f7f4ec" if is_golden else bg_hex
    card_bd = "#c4b69a" if is_golden else bd_hex
    card_acc = "#8c7448" if is_golden else tier_fg
    draw_jp_card_frame(p, local_r, frame_style=frame_style, bg_color=card_bg, bg_alpha=int(bg_op * 2.55), border_color=card_bd, accent_color=card_acc)

    inner = local_r.adjusted(12, 12, -12, -12)
    p.setPen(QPen(QColor(card_bd), 0.85))
    p.setBrush(Qt.NoBrush)
    p.drawRect(inner)

    sc = max(0.75, min(1.3, inner.height() / 500.0))
    pad_x = 22.0

    # 1. 頂部極簡眉標列
    slip_no = int(draw.get("slip_no", 7) or 7)
    top_y = inner.top() + 12.0 * sc
    top_h = 20.0 * sc
    p.setPen(QColor(card_acc))
    p.setFont(QFont(font_family, max(8, int(8.6 * sc)), QFont.Bold))
    left_tag = f"SPECIAL · NO.{slip_no:02d}" if is_golden else f"NO.{slip_no:02d}"
    p.drawText(QRectF(inner.left() + pad_x, top_y, inner.width() * 0.45, top_h), Qt.AlignLeft | Qt.AlignVCenter, left_tag)

    p.setPen(QColor(mut_hex))
    p.setFont(QFont(font_family, max(8, int(8.6 * sc))))
    right_tag = "金箔特等祈願" if is_golden else shrine_title
    p.drawText(QRectF(inner.left() + inner.width() * 0.42, top_y, inner.width() * 0.58 - pad_x, top_h), Qt.AlignRight | Qt.AlignVCenter, right_tag)

    sep0_y = top_y + top_h + 8.0 * sc
    p.setPen(QPen(QColor(card_bd), 0.8))
    p.drawLine(QPointF(inner.left() + pad_x, sep0_y), QPointF(inner.right() - pad_x, sep0_y))

    # 2. 觀眾身分區：俐落圓形頭像 ＋ 觀眾名稱與歷史副標
    id_top = sep0_y + 14.0 * sc
    av_r = 19.0 * sc
    av_c = QPointF(inner.left() + pad_x + av_r, id_top + av_r)
    av_url = str(draw.get("avatar_url") or "").strip()
    av_pix = _FORTUNE_AVATAR_CACHE.get(av_url) if av_url else None
    disp_name = str(draw.get("display_name", "觀眾"))
    _draw_circular_avatar(p, av_c, av_r, av_pix, disp_name, card_acc, is_golden, font_family)

    tx_x = av_c.x() + av_r + 12.0
    tx_w = inner.right() - pad_x - tx_x
    p.setPen(QColor(txt_hex))
    nf = QFont(font_family, max(11, int(12.8 * sc)), QFont.Bold)
    p.setFont(nf)
    fm_n = p.fontMetrics()
    p.drawText(
        QRectF(tx_x, id_top, tx_w, 21.0 * sc),
        Qt.AlignLeft | Qt.AlignVCenter,
        fm_n.elidedText(disp_name, Qt.ElideRight, int(tx_w)),
    )

    p.setPen(QColor(mut_hex))
    hf = QFont(font_family, max(8, int(8.5 * sc)))
    p.setFont(hf)
    fm_h = p.fontMetrics()
    hist_txt = str(draw.get("history_note", "") or "今日限定運勢籤")
    p.drawText(
        QRectF(tx_x, id_top + 21.0 * sc, tx_w, 18.0 * sc),
        Qt.AlignLeft | Qt.AlignVCenter,
        fm_h.elidedText(hist_txt, Qt.ElideRight, int(tx_w)),
    )

    # 3. 乾淨俐落的版畫吉凶主視覺
    hero_top = id_top + av_r * 2.0 + 18.0 * sc
    hero_h = 92.0 * sc
    hero_r = QRectF(inner.left() + pad_x, hero_top, inner.width() - pad_x * 2.0, hero_h)

    tc = QColor(tier_fg)
    tint = QColor(tc)
    tint.setAlpha(14 if not is_golden else 22)
    p.setPen(QPen(QColor(tc.red(), tc.green(), tc.blue(), 135), 1.0))
    p.setBrush(tint)
    p.drawRect(hero_r)

    p.setPen(Qt.NoPen)
    p.setBrush(tc)
    p.drawRect(QRectF(hero_r.left(), hero_r.top(), 3.2, hero_r.height()))

    p.setPen(tc)
    tier_font_sz = max(22, int((27 if len(tier) >= 3 else 32) * sc))
    p.setFont(QFont(font_family, tier_font_sz, QFont.Bold))
    p.drawText(hero_r.adjusted(10, 6 * sc, -10, -24 * sc), Qt.AlignCenter, tier)

    sub_en = _TIER_SUB_EN.get(tier, "FORTUNE SLIP")
    p.setPen(QColor(mut_hex))
    p.setFont(QFont(font_family, max(7, int(8.0 * sc))))
    p.drawText(hero_r.adjusted(10, hero_h - 24 * sc, -10, -6 * sc), Qt.AlignCenter, sub_en)

    # 4. 籤詩正文
    verse_top = hero_r.bottom() + 18.0 * sc
    do_top = inner.bottom() - 118.0 * sc
    verse_h = max(68.0 * sc, do_top - verse_top - 14.0 * sc)
    verse_r = QRectF(inner.left() + pad_x + 4, verse_top, inner.width() - (pad_x + 4) * 2.0, verse_h)
    p.setPen(QColor(txt_hex))
    p.setFont(QFont(font_family, max(11, int(11.8 * sc))))
    p.drawText(
        verse_r,
        Qt.AlignHCenter | Qt.AlignVCenter | Qt.TextWordWrap,
        f"「{str(draw.get('verse', '')).strip()}」",
    )

    # 5. 宜 / 忌 極簡細線雙欄
    p.setPen(QPen(QColor(card_bd), 0.75))
    p.drawLine(QPointF(inner.left() + pad_x, do_top), QPointF(inner.right() - pad_x, do_top))

    col_w = (inner.width() - pad_x * 2.0 - 16.0) * 0.5
    col_h = 72.0 * sc
    do_r = QRectF(inner.left() + pad_x, do_top + 10.0 * sc, col_w, col_h)
    dont_r = QRectF(do_r.right() + 16.0, do_top + 10.0 * sc, col_w, col_h)

    mid_x = do_r.right() + 8.0
    p.setPen(QPen(QColor(card_bd), 0.7))
    p.drawLine(QPointF(mid_x, do_r.top() + 4), QPointF(mid_x, do_r.bottom() - 6))

    for br, label, col_hex, content in (
        (do_r, "宜", "#546e62", str(draw.get("do", ""))),
        (dont_r, "忌", "#8c585a", str(draw.get("dont", ""))),
    ):
        bc = QColor(col_hex)
        p.setPen(bc)
        p.setFont(QFont(font_family, max(9, int(9.5 * sc)), QFont.Bold))
        p.drawText(QRectF(br.left(), br.top(), br.width(), 20.0 * sc), Qt.AlignCenter, label)
        p.setPen(QColor(txt_hex))
        p.setFont(QFont(font_family, max(9, int(9.8 * sc))))
        p.drawText(br.adjusted(4, 24.0 * sc, -4, -2), Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap, content)

    # 6. 底部安靜落款
    p.setPen(QColor(mut_hex))
    p.setFont(QFont(font_family, max(7, int(8.2 * sc))))
    p.drawText(
        QRectF(inner.left() + pad_x, inner.bottom() - 28 * sc, inner.width() - pad_x * 2.0, 18 * sc),
        Qt.AlignCenter,
        f"{draw.get('date_str', '')}  ·  YTSC OMIKUJI",
    )


def _get_cached_face_pixmap(kind: str, card_w: int, card_h: int, dpr: float, draw: dict, cfg: dict) -> QPixmap:
    """快取正反面高清離屏 QPixmap，3D 翻牌每幀只需 1 次 SmoothPixmapTransform 貼圖（零字型重算、穩定滿幀 60 FPS）。"""
    safe_w = max(64, int(card_w))
    safe_h = max(64, int(card_h))
    safe_dpr = max(1.0, min(2.5, float(dpr or 1.0)))
    font_family = str(cfg.get("font_family") or resolve_bundled_default_font())
    is_golden = bool(draw.get("is_golden", False))

    if kind == "back":
        key = ("back", safe_w, safe_h, round(safe_dpr, 2), is_golden, font_family)
    else:
        av_url = str(draw.get("avatar_url") or "").strip()
        av_ready = bool(av_url and _FORTUNE_AVATAR_CACHE.get(av_url) is not None)
        key = (
            "front",
            safe_w,
            safe_h,
            round(safe_dpr, 2),
            int(draw.get("seq", 0) or 0),
            int(draw.get("slip_no", 0) or 0),
            str(draw.get("display_name", "")),
            str(draw.get("tier", "")),
            str(draw.get("verse", "")),
            str(draw.get("do", "")),
            str(draw.get("dont", "")),
            str(draw.get("history_note", "")),
            is_golden,
            av_ready,
            str(cfg.get("frame_style", "")),
            str(cfg.get("bg_color", "")),
            str(cfg.get("border_color", "")),
            str(cfg.get("accent_color", "")),
            str(cfg.get("text_color", "")),
            str(cfg.get("muted_color", "")),
            str(cfg.get("shrine_title", "")),
            int(cfg.get("bg_opacity", 97) or 97),
            font_family,
        )

    cached = _FORTUNE_FACE_CACHE.get(key)
    if cached is not None and not cached.isNull():
        return cached

    pix = QPixmap(int(math.ceil(safe_w * safe_dpr)), int(math.ceil(safe_h * safe_dpr)))
    pix.setDevicePixelRatio(safe_dpr)
    pix.fill(Qt.transparent)
    pp = QPainter(pix)
    pp.setRenderHint(QPainter.Antialiasing, True)
    pp.setRenderHint(QPainter.TextAntialiasing, True)
    face_r = QRectF(0.0, 0.0, float(safe_w), float(safe_h))
    if kind == "back":
        tier_fg, _ = _tier_colors(str(draw.get("tier", "大吉")), is_golden=is_golden)
        _draw_woodblock_back(pp, face_r, tier_fg, str(cfg.get("bg_color", "#f5f2ea")), is_golden, font_family)
    else:
        _render_fortune_front_face(pp, face_r, draw, cfg)
    pp.end()
    _FORTUNE_FACE_CACHE.set(key, pix)
    return pix


def render_fortune_slip(
    p: QPainter,
    rect: QRectF,
    draw: Optional[dict],
    cfg: dict,
    now_t: float,
    show_idle_placeholder: bool = False,
    dpr: float = 1.0,
) -> None:
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)

    font_family = str(cfg.get("font_family") or resolve_bundled_default_font())
    bg_hex = str(cfg.get("bg_color", "#f5f2ea"))
    bd_hex = str(cfg.get("border_color", "#c6bfb2"))
    acc_hex = str(cfg.get("accent_color", "#a8383b"))
    txt_hex = str(cfg.get("text_color", "#1c1b19"))
    mut_hex = str(cfg.get("muted_color", "#746e64"))
    frame_style = str(cfg.get("frame_style", "ed_gallery"))
    bg_op = max(40, min(100, int(cfg.get("bg_opacity", 97) or 97)))
    shrine_title = str(cfg.get("shrine_title", "今日命運籤詩亭") or "今日命運籤詩亭")

    if draw is None:
        if show_idle_placeholder:
            r = rect.adjusted(14, 14, -14, -14)
            draw_jp_card_frame(p, r, frame_style=frame_style, bg_color=bg_hex, bg_alpha=int(bg_op * 2.55), border_color=bd_hex, accent_color=acc_hex)
            p.setPen(QColor(txt_hex))
            p.setFont(QFont(font_family, 13, QFont.Bold))
            p.drawText(r.adjusted(20, 40, -20, -60), Qt.AlignCenter, shrine_title)
            p.setPen(QColor(mut_hex))
            p.setFont(QFont(font_family, 9))
            cmd = str(cfg.get("command", "!抽籤"))
            p.drawText(r.adjusted(20, 96, -20, -20), Qt.AlignCenter | Qt.TextWordWrap, f"聊天室輸入 {cmd}\n抽出結合觀眾履歷的今日運勢籤")
        return

    elapsed = max(0.0, now_t - float(draw.get("started_at", now_t)))
    total_dur = max(1.0, float(draw.get("total_duration", 8.5)))
    enter_t = min(1.0, elapsed / 0.30)
    enter_e = 1.0 - (1.0 - enter_t) ** 3
    exit_a = 1.0 if elapsed < total_dur - 0.55 else max(0.0, (total_dur - elapsed) / 0.55)
    alpha = max(0.0, min(1.0, enter_e * exit_a))
    if alpha <= 0.01:
        return

    # 絲滑 3D 水平翻牌動畫（0.28s ~ 0.90s，附帶微幅立體浮起感；使用離屏快取貼圖零卡頓）
    flip_progress = max(0.0, min(1.0, (elapsed - 0.28) / 0.62))
    flip_e = 0.5 - 0.5 * math.cos(flip_progress * math.pi)
    cos_val = math.cos(flip_e * math.pi)  # 1 -> 0 -> -1
    show_back = cos_val > 0.0
    scale_x = max(0.025, abs(cos_val))
    scale_y = 1.0 + 0.032 * math.sin(flip_e * math.pi)

    slide_y = (1.0 - enter_e) * 24.0 + (1.0 - exit_a) * 18.0
    is_golden = bool(draw.get("is_golden", False))

    card_w = max(80.0, rect.width() - 24.0)
    card_h = max(80.0, rect.height() - 24.0)
    face_pix = _get_cached_face_pixmap("back" if show_back else "front", int(round(card_w)), int(round(card_h)), dpr, draw, cfg)

    p.save()
    p.setOpacity(alpha)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    cx = rect.center().x()
    cy = rect.center().y() + slide_y
    p.translate(cx, cy)
    p.scale(scale_x, scale_y)
    target_r = QRectF(-card_w * 0.5, -card_h * 0.5, card_w, card_h)
    p.drawPixmap(target_r, face_pix, QRectF(0.0, 0.0, face_pix.width(), face_pix.height()))

    # 金箔掃光微效（僅特等籤翻開後，單次線性漸層疊加，幾乎零耗能）
    if (not show_back) and is_golden and flip_progress >= 1.0:
        inner = target_r.adjusted(12, 12, -12, -12)
        shimmer_t = ((elapsed - 0.90) % 2.6) / 2.6
        sx = inner.left() + inner.width() * shimmer_t
        sg = QLinearGradient(sx - 34, inner.top(), sx + 34, inner.bottom())
        sg.setColorAt(0.0, QColor(235, 220, 185, 0))
        sg.setColorAt(0.5, QColor(235, 220, 185, 36))
        sg.setColorAt(1.0, QColor(235, 220, 185, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(sg)
        p.drawRect(inner)

    p.restore()


class OBSFortuneWindow(QWidget):
    """60 FPS OBS 透明命運籤詩翻牌浮窗"""

    _RESIZE_EDGE = 14

    def __init__(self, main_app, engine: FortuneShrineEngine):
        super().__init__()
        self.main_app = main_app
        self.engine = engine
        self.setWindowTitle("[OBS 畫面] 今日命運籤詩亭")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setMinimumSize(290, 420)
        self.resize(370, 540)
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

        draw = self.engine.active_draw
        if draw is not None:
            elapsed = max(0.0, now - float(draw.get("started_at", now)))
            total_dur = max(1.0, float(draw.get("total_duration", 8.5)))
            in_motion = (elapsed <= 1.05) or (elapsed >= total_dur - 0.65)
            if in_motion:
                if self._timer.interval() != 16:
                    self._timer.setInterval(16)
                self.update()
            elif draw.get("is_golden", False):
                if self._timer.interval() != 33:
                    self._timer.setInterval(33)
                self.update()
            else:
                # 靜態閱讀停留期不重複繪製，僅以 100ms 檢查何時開始淡出
                if self._timer.interval() != 100:
                    self._timer.setInterval(100)
            return

        if in_intro:
            if self._timer.interval() != 200:
                self._timer.setInterval(200)
            return

        # 完全待機時停止計時器（0% 背景 CPU）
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
        act_demo = menu.addAction("試抽一般籤")
        act_gold = menu.addAction("試抽金箔特等籤")
        menu.addSeparator()
        act_close = menu.addAction("關閉命運籤詩浮窗")
        chosen = menu.exec_(event.globalPos())
        if chosen == act_demo:
            self.engine.draw_for_viewer("demo_fortune", "星光旅人", is_member=True, is_golden=False, force_preview=True)
        elif chosen == act_gold:
            self.engine.draw_for_viewer("demo_gold", "星光旅人", is_member=True, is_golden=True, force_preview=True)
        elif chosen == act_close:
            self.close()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        now = time.monotonic()
        show_guide = self._hover_in or (now < self._intro_until)
        render_fortune_slip(
            p,
            QRectF(0, 0, self.width(), self.height()),
            self.engine.active_draw,
            self.engine.cfg(),
            now,
            show_idle_placeholder=show_guide,
            dpr=float(self.devicePixelRatioF()),
        )
        if show_guide:
            p.setPen(QPen(QColor(175, 170, 160, 130), 1.0, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(1.5, 1.5, self.width() - 3.0, self.height() - 3.0))
        p.end()

    def closeEvent(self, event) -> None:
        self._timer.stop()
        if self.main_app and hasattr(self.main_app, "on_fortune_obs_closed"):
            self.main_app.on_fortune_obs_closed()
        super().closeEvent(event)


class _FortunePreviewWidget(QWidget):
    def __init__(self, engine: FortuneShrineEngine, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.setMinimumSize(290, 400)
        self._sample: dict = {
            "slip_no": 7,
            "display_name": "星光旅人",
            "tier": "大吉",
            "verse": DEFAULT_FORTUNE_DECK[2]["verse"],
            "do": DEFAULT_FORTUNE_DECK[2]["do"],
            "dont": DEFAULT_FORTUNE_DECK[2]["dont"],
            "history_note": "陪伴本台第 14 場 · 連簽 5 場 · 會員氣場加持",
            "is_golden": False,
            "date_str": datetime.now().strftime("%Y.%m.%d"),
            "started_at": 0.0,
            "total_duration": 99999.0,
        }

    def set_sample(self, item: dict, is_golden: bool = False) -> None:
        self._sample.update({
            "tier": "特大吉" if is_golden else str(item.get("tier", "大吉")),
            "verse": str(item.get("verse", "")),
            "do": str(item.get("do", "")),
            "dont": str(item.get("dont", "")),
            "is_golden": is_golden,
        })
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        render_fortune_slip(
            p,
            QRectF(0, 0, self.width(), self.height()),
            self._sample,
            self.engine.cfg(),
            now_t=3.0,
            show_idle_placeholder=False,
        )
        p.end()


class FortuneShrineDialog(QDialog):
    """[設定] 今日命運籤詩亭工作室"""

    def __init__(self, main_app, engine: FortuneShrineEngine, parent=None):
        super().__init__(parent or main_app)
        self.main_app = main_app
        self.engine = engine
        self.setWindowTitle("[設定] 今日命運籤詩亭工作室")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.setMinimumSize(860, 640)
        self.resize(940, 700)
        self.setProperty("_ytsc_dark_qss", MAIN_STYLESHEET)
        self.setStyleSheet(remap_stylesheet_for_theme(MAIN_STYLESHEET))

        self._loading = True
        self._init_ui()
        self._load_cfg()
        self._loading = False
        self._refresh_deck_list()
        apply_theme_to_widget(self)

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        ico = QLabel()
        ico.setPixmap(get_duotone_pixmap("sparkle", 22, "purple"))
        tv = QVBoxLayout()
        tv.setSpacing(2)
        t_lbl = QLabel("結合觀眾履歷的「今日命運籤詩亭」")
        t_lbl.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {TEXT_PRIMARY};")
        s_lbl = QLabel("聊天室輸入 !抽籤 即可翻牌抽出今日運勢與宜忌，並自動串接觀眾陪伴場次、連簽與會員身分。")
        s_lbl.setStyleSheet(f"font-size: 12px; color: {TEXT_SUB};")
        tv.addWidget(t_lbl)
        tv.addWidget(s_lbl)
        hdr.addWidget(ico)
        hdr.addLayout(tv, 1)

        self.btn_obs = QPushButton(" 開啟籤詩浮窗 (OBS)")
        self.btn_obs.setIcon(get_duotone_icon("play", 15, "purple"))
        self.btn_obs.setFixedHeight(36)
        self.btn_obs.setStyleSheet(PURPLE_BTN_STYLE)
        self.btn_obs.setCursor(Qt.PointingHandCursor)
        self.btn_obs.clicked.connect(lambda: self.main_app.toggle_fortune_obs())
        hdr.addWidget(self.btn_obs)
        root.addLayout(hdr)

        body = QHBoxLayout()
        body.setSpacing(12)

        # 左欄：設定 ＋ 自訂籤庫
        left_col = QVBoxLayout()
        left_col.setSpacing(10)

        cfg_card = make_card_frame()
        cv = QVBoxLayout(cfg_card)
        cv.setContentsMargins(14, 12, 14, 12)
        cv.setSpacing(8)

        self.chk_enabled = QCheckBox("啟用聊天室抽籤偵測")
        self.chk_enabled.toggled.connect(self._save)
        cv.addWidget(self.chk_enabled)

        r1 = QHBoxLayout()
        r1.addWidget(QLabel("觸發指令："))
        self.in_cmd = QLineEdit()
        self.in_cmd.textChanged.connect(self._save)
        r1.addWidget(self.in_cmd, 1)
        r1.addWidget(QLabel("顯示(秒)："))
        self.spn_disp = QSpinBox()
        self.spn_disp.setRange(3, 25)
        self.spn_disp.valueChanged.connect(self._save)
        r1.addWidget(self.spn_disp)
        cv.addLayout(r1)

        r2 = QHBoxLayout()
        r2.addWidget(QLabel("籤亭標題："))
        self.in_title = QLineEdit()
        self.in_title.textChanged.connect(self._save)
        r2.addWidget(self.in_title, 1)
        r2.addWidget(QLabel("版型："))
        self.cmb_frame = QComboBox()
        for fid, fname in FRAME_STYLE_OPTIONS:
            self.cmb_frame.addItem(fname, fid)
        self.cmb_frame.currentIndexChanged.connect(self._save)
        attach_frame_style_hover_preview(self.cmb_frame)
        r2.addWidget(self.cmb_frame, 1)
        cv.addLayout(r2)

        opt_row = QHBoxLayout()
        self.chk_once = QCheckBox("每人每場限抽一次")
        self.chk_once.toggled.connect(self._save)
        self.chk_daily = QCheckBox("同日結果固定（重抽一致）")
        self.chk_daily.toggled.connect(self._save)
        self.chk_sc = QCheckBox("SC 自動贈送「金箔特等籤」")
        self.chk_sc.toggled.connect(self._save)
        opt_row.addWidget(self.chk_once)
        opt_row.addWidget(self.chk_daily)
        opt_row.addWidget(self.chk_sc)
        cv.addLayout(opt_row)
        left_col.addWidget(cfg_card)

        # 自訂籤庫卡片
        deck_card = make_card_frame()
        dv = QVBoxLayout(deck_card)
        dv.setContentsMargins(14, 12, 14, 12)
        dv.setSpacing(8)
        d_top = QHBoxLayout()
        self.lbl_deck = QLabel("自訂籤詩題庫")
        self.lbl_deck.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {TEXT_PRIMARY};")
        d_top.addWidget(self.lbl_deck)
        d_top.addStretch()
        b_reset_sess = QPushButton(" 重置本場抽籤紀錄")
        b_reset_sess.setFixedHeight(26)
        b_reset_sess.clicked.connect(self._on_reset_session)
        b_reset_deck = QPushButton(" 還原預設籤庫")
        b_reset_deck.setFixedHeight(26)
        b_reset_deck.clicked.connect(self._on_reset_deck)
        d_top.addWidget(b_reset_sess)
        d_top.addWidget(b_reset_deck)
        dv.addLayout(d_top)

        self.list_deck = QListWidget()
        self.list_deck.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list_deck.currentRowChanged.connect(self._on_deck_row_selected)
        dv.addWidget(self.list_deck, 1)

        # 新增／編輯單張籤詩
        ed_r1 = QHBoxLayout()
        ed_r1.setSpacing(6)
        self.cmb_tier = QComboBox()
        for tname, _fg, _bg in FORTUNE_TIERS:
            self.cmb_tier.addItem(tname, tname)
        self.cmb_tier.setFixedWidth(92)
        self.in_verse = QLineEdit()
        self.in_verse.setPlaceholderText("輸入專屬籤詩內文（可融入你的台梗）...")
        ed_r1.addWidget(self.cmb_tier)
        ed_r1.addWidget(self.in_verse, 1)
        dv.addLayout(ed_r1)

        ed_r2 = QHBoxLayout()
        ed_r2.setSpacing(6)
        lbl_do = QLabel("宜：")
        lbl_do.setStyleSheet("font-size: 12px; font-weight: bold; color: #546e62;")
        self.in_do = QLineEdit()
        self.in_do.setPlaceholderText("例如：點一首慢歌")
        lbl_dont = QLabel("忌：")
        lbl_dont.setStyleSheet("font-size: 12px; font-weight: bold; color: #8c585a;")
        self.in_dont = QLineEdit()
        self.in_dont.setPlaceholderText("例如：偷睡覺被點名")
        ed_r2.addWidget(lbl_do)
        ed_r2.addWidget(self.in_do, 1)
        ed_r2.addSpacing(4)
        ed_r2.addWidget(lbl_dont)
        ed_r2.addWidget(self.in_dont, 1)
        dv.addLayout(ed_r2)

        ed_btns = QHBoxLayout()
        ed_btns.setSpacing(6)
        b_add = QPushButton(" 新增至籤庫")
        b_add.setIcon(get_duotone_icon("plus", 14, "green"))
        b_add.setFixedHeight(30)
        b_add.setStyleSheet(SUCCESS_BTN_STYLE)
        b_add.clicked.connect(self._on_add_fortune)

        b_upd = QPushButton(" 更新選取籤")
        b_upd.setIcon(get_duotone_icon("edit", 14, "blue"))
        b_upd.setFixedHeight(30)
        b_upd.clicked.connect(self._on_update_fortune)

        b_del = QPushButton(" 刪除")
        b_del.setIcon(get_duotone_icon("trash", 14, "rose"))
        b_del.setFixedHeight(30)
        b_del.clicked.connect(self._on_delete_fortune)

        ed_btns.addWidget(b_add, 1)
        ed_btns.addWidget(b_upd, 1)
        ed_btns.addWidget(b_del)
        dv.addLayout(ed_btns)

        left_col.addWidget(deck_card, 1)

        # 右欄：即時籤詩預覽 ＋ 試抽按鈕
        right_card = make_card_frame()
        rv = QVBoxLayout(right_card)
        rv.setContentsMargins(14, 12, 14, 12)
        rv.setSpacing(8)
        rl = QLabel("籤詩樣貌預覽（點選左側籤詩即時預覽）")
        rl.setStyleSheet(f"font-size: 12px; font-weight: bold; color: {TEXT_PRIMARY};")
        rv.addWidget(rl)

        self.preview = _FortunePreviewWidget(self.engine, self)
        rv.addWidget(self.preview, 1)

        t_btns = QHBoxLayout()
        t_btns.setSpacing(8)
        b_try = QPushButton(" 試抽一般籤 (OBS)")
        b_try.setIcon(get_duotone_icon("sparkle", 14, "cyan"))
        b_try.setFixedHeight(34)
        b_try.setStyleSheet(CYAN_BTN_STYLE)
        b_try.clicked.connect(lambda: self._try_draw(is_golden=False))

        b_gold = QPushButton(" 試抽金箔特等籤")
        b_gold.setIcon(get_duotone_icon("crown", 14, "amber"))
        b_gold.setFixedHeight(34)
        b_gold.setStyleSheet(AMBER_BTN_STYLE)
        b_gold.clicked.connect(lambda: self._try_draw(is_golden=True))
        t_btns.addWidget(b_try, 1)
        t_btns.addWidget(b_gold, 1)
        rv.addLayout(t_btns)

        body.addLayout(left_col, 13)
        body.addWidget(right_card, 9)
        root.addLayout(body, 1)

    def _load_cfg(self) -> None:
        cfg = self.engine.cfg()
        self.chk_enabled.setChecked(bool(cfg.get("enabled", True)))
        self.in_cmd.setText(str(cfg.get("command", "!抽籤, !運勢")))
        self.spn_disp.setValue(int(cfg.get("display_seconds", 7) or 7))
        self.in_title.setText(str(cfg.get("shrine_title", "今日命運籤詩亭")))
        fi = self.cmb_frame.findData(str(cfg.get("frame_style", "ed_gallery")))
        if fi >= 0:
            self.cmb_frame.setCurrentIndex(fi)
        self.chk_once.setChecked(bool(cfg.get("once_per_session", True)))
        self.chk_daily.setChecked(bool(cfg.get("deterministic_daily", True)))
        self.chk_sc.setChecked(bool(cfg.get("sc_golden_fortune", True)))

    def _save(self, *_args) -> None:
        if self._loading:
            return
        cfg = self.engine.cfg()
        cfg["enabled"] = self.chk_enabled.isChecked()
        cfg["command"] = self.in_cmd.text().strip() or "!抽籤"
        cfg["display_seconds"] = int(self.spn_disp.value())
        cfg["shrine_title"] = self.in_title.text().strip() or "今日命運籤詩亭"
        cfg["frame_style"] = str(self.cmb_frame.currentData() or "ed_gallery")
        cfg["once_per_session"] = self.chk_once.isChecked()
        cfg["deterministic_daily"] = self.chk_daily.isChecked()
        cfg["sc_golden_fortune"] = self.chk_sc.isChecked()
        self.preview.update()
        self.engine.config_changed.emit()
        if self.main_app and hasattr(self.main_app, "save_config"):
            self.main_app.save_config()

    def _refresh_deck_list(self, sel_row: int = 0) -> None:
        deck = self.engine.cfg().get("custom_deck") or []
        self.lbl_deck.setText(f"自訂籤詩題庫（共 {len(deck)} 支籤）")
        self.list_deck.clear()
        for idx, item in enumerate(deck):
            tier = str(item.get("tier", "大吉"))
            verse = str(item.get("verse", ""))
            if len(verse) > 32:
                verse = verse[:32] + "..."
            self.list_deck.addItem(QListWidgetItem(f"[{tier}] {verse}"))
        if deck:
            self.list_deck.setCurrentRow(max(0, min(len(deck) - 1, sel_row)))

    def _on_deck_row_selected(self, row: int) -> None:
        deck = self.engine.cfg().get("custom_deck") or []
        if 0 <= row < len(deck):
            item = deck[row]
            ti = self.cmb_tier.findData(str(item.get("tier", "大吉")))
            if ti >= 0:
                self.cmb_tier.setCurrentIndex(ti)
            self.in_verse.setText(str(item.get("verse", "")))
            self.in_verse.setCursorPosition(0)
            self.in_do.setText(str(item.get("do", "")))
            self.in_do.setCursorPosition(0)
            self.in_dont.setText(str(item.get("dont", "")))
            self.in_dont.setCursorPosition(0)
            self.preview.set_sample(item, is_golden=(item.get("tier") == "特大吉"))

    def _on_add_fortune(self) -> None:
        verse = self.in_verse.text().strip()
        if not verse:
            return
        deck = self.engine.cfg().setdefault("custom_deck", [])
        deck.append({
            "tier": str(self.cmb_tier.currentData() or "大吉"),
            "verse": verse,
            "do": self.in_do.text().strip() or "開心看台",
            "dont": self.in_dont.text().strip() or "忘記喝水",
        })
        self._save()
        self._refresh_deck_list(sel_row=len(deck) - 1)

    def _on_update_fortune(self) -> None:
        row = self.list_deck.currentRow()
        deck = self.engine.cfg().get("custom_deck") or []
        if not (0 <= row < len(deck)):
            return
        verse = self.in_verse.text().strip()
        if not verse:
            return
        deck[row] = {
            "tier": str(self.cmb_tier.currentData() or "大吉"),
            "verse": verse,
            "do": self.in_do.text().strip() or "開心看台",
            "dont": self.in_dont.text().strip() or "忘記喝水",
        }
        self._save()
        self._refresh_deck_list(sel_row=row)

    def _on_delete_fortune(self) -> None:
        row = self.list_deck.currentRow()
        deck = self.engine.cfg().get("custom_deck") or []
        if len(deck) <= 1 or not (0 <= row < len(deck)):
            return
        deck.pop(row)
        self._save()
        self._refresh_deck_list(sel_row=max(0, row - 1))

    def _on_reset_deck(self) -> None:
        self.engine.cfg()["custom_deck"] = copy.deepcopy(DEFAULT_FORTUNE_DECK)
        self._save()
        self._refresh_deck_list(0)

    def _on_reset_session(self) -> None:
        self.engine.reset_session_draws()
        if self.main_app and hasattr(self.main_app, "show_toast"):
            self.main_app.show_toast("已重置本場觀眾抽籤紀錄，觀眾可重新抽籤")

    def _try_draw(self, is_golden: bool = False) -> None:
        if not (getattr(self.main_app, "fortune_obs_window", None) and self.main_app.fortune_obs_window.isVisible()):
            self.main_app.toggle_fortune_obs()
        d = self.engine.draw_for_viewer("demo_fortune", "星光旅人", is_member=True, is_golden=is_golden, force_preview=True)
        self.preview.set_sample(d, is_golden=is_golden)

    def update_obs_btn_state(self, is_open: bool) -> None:
        if is_open:
            self.btn_obs.setText(" 關閉籤詩浮窗 (OBS)")
            self.btn_obs.setIcon(get_duotone_icon("stop", 15, "rose"))
            self.btn_obs.setProperty("_ytsc_dark_qss", STOP_BTN_STYLE)
            self.btn_obs.setStyleSheet(remap_stylesheet_for_theme(STOP_BTN_STYLE))
        else:
            self.btn_obs.setText(" 開啟籤詩浮窗 (OBS)")
            self.btn_obs.setIcon(get_duotone_icon("play", 15, "purple"))
            self.btn_obs.setProperty("_ytsc_dark_qss", PURPLE_BTN_STYLE)
            self.btn_obs.setStyleSheet(remap_stylesheet_for_theme(PURPLE_BTN_STYLE))
