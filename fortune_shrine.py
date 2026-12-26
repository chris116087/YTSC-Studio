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
from utils import format_display_name

FORTUNE_TIERS: List[Tuple[str, str, str]] = [
    ("特大吉", "#b5862b", "#fff5d6"),
    ("大吉", "#a8383b", "#fce8e8"),
    ("中吉", "#386655", "#e4f2ec"),
    ("小吉", "#3b5d85", "#e5eef7"),
    ("末吉", "#6d597a", "#f0eaf5"),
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
        return "#b5862b", "#fff5d6"
    for name, fg, bg in FORTUNE_TIERS:
        if name == tier:
            return fg, bg
    return "#a8383b", "#fce8e8"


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

    def __init__(self, main_app):
        super().__init__(main_app if isinstance(main_app, QObject) else None)
        self.main_app = main_app
        self.active_draw: Optional[dict] = None
        self.pending_queue: List[dict] = []
        self.recent_draws: List[dict] = []
        self._drawn_viewers_session = set()
        self._seq = 0

    def cfg(self) -> dict:
        return get_fortune_cfg(self.main_app)

    def _build_history_note(self, viewer_key: str, is_member: bool = False, is_golden: bool = False) -> str:
        db = getattr(self.main_app, "audience_db", None)
        info = None
        if db is not None and viewer_key:
            try:
                info = db.get_viewer_history_summary(viewer_key)
            except Exception:
                info = None

        parts: List[str] = []
        if info and info.get("found"):
            sess = int(info.get("total_sessions", 0) or 0)
            msgs = int(info.get("msg_count", 0) or 0)
            streak = int(info.get("current_streak", 0) or 0)
            mem = bool(is_member or info.get("is_member", False))
            if sess <= 1:
                parts.append("初遇星光・第 1 場邂逅")
            else:
                parts.append(f"陪伴本台第 {sess} 場")
            if streak >= 2:
                parts.append(f"連簽 {streak} 場")
            elif msgs >= 10:
                parts.append(f"累積 {msgs} 則留言")
            if mem:
                parts.append("會員氣場加持")
        else:
            if is_member:
                parts.append("頻道會員專屬氣場加持")
            else:
                parts.append("今晚限定邂逅籤")

        if is_golden:
            parts.append("SC 金箔特等祈願")
        return " · ".join(parts)

    def draw_for_viewer(
        self,
        viewer_key: str,
        display_name: str,
        is_member: bool = False,
        is_golden: bool = False,
        force_preview: bool = False,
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
        note = self._build_history_note(viewer_key, is_member=is_member, is_golden=is_golden)

        draw = {
            "seq": self._seq,
            "slip_no": slip_no,
            "viewer_key": str(viewer_key or display_name),
            "display_name": format_display_name(str(display_name or "觀眾")),
            "tier": tier,
            "verse": str(chosen.get("verse", "")),
            "do": str(chosen.get("do", "")),
            "dont": str(chosen.get("dont", "")),
            "history_note": note,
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

    def handle_chat_message(self, viewer_key: str, display_name: str, message: str, is_member: bool = False) -> bool:
        cfg = self.cfg()
        if not cfg.get("enabled", True):
            return False
        if not _matches_fortune_cmd(message, str(cfg.get("command", "!抽籤, !運勢"))):
            return False
        vkey = str(viewer_key or display_name)
        if cfg.get("once_per_session", True) and vkey in self._drawn_viewers_session:
            return False
        self._drawn_viewers_session.add(vkey)
        self.draw_for_viewer(vkey, display_name, is_member=is_member, is_golden=False)
        return True

    def handle_donation(self, display_name: str) -> None:
        cfg = self.cfg()
        if not cfg.get("enabled", True) or not cfg.get("sc_golden_fortune", True):
            return
        self.draw_for_viewer(f"sc_{display_name}", display_name, is_member=True, is_golden=True)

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


def _draw_woodblock_back(p: QPainter, r: QRectF, accent_hex: str, bg_hex: str, is_golden: bool, font_family: str) -> None:
    ac = QColor("#b8892c" if is_golden else accent_hex)
    bg = QColor("#24201b" if is_golden else "#1d222b")
    p.setPen(QPen(ac, 2.0))
    p.setBrush(bg)
    p.drawRect(r)

    inner = r.adjusted(10, 10, -10, -10)
    p.setPen(QPen(ac, 1.0))
    p.setBrush(Qt.NoBrush)
    p.drawRect(inner)
    p.drawRect(inner.adjusted(5, 5, -5, -5))

    # 版畫幾何菱形星紋
    cx, cy = r.center().x(), r.center().y()
    for rad in (46.0, 32.0):
        diamond = QPolygonF([
            QPointF(cx, cy - rad * 1.45),
            QPointF(cx + rad * 0.9, cy),
            QPointF(cx, cy + rad * 1.45),
            QPointF(cx - rad * 0.9, cy),
        ])
        p.drawPolygon(diamond)

    p.setPen(ac)
    p.setFont(QFont(font_family, 13, QFont.Bold))
    p.drawText(r, Qt.AlignCenter, "運\n勢\n籤\n詩")


def render_fortune_slip(
    p: QPainter,
    rect: QRectF,
    draw: Optional[dict],
    cfg: dict,
    now_t: float,
    show_idle_placeholder: bool = False,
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
    enter_t = min(1.0, elapsed / 0.38)
    enter_e = 1.0 - (1.0 - enter_t) ** 3
    exit_a = 1.0 if elapsed < total_dur - 0.55 else max(0.0, (total_dur - elapsed) / 0.55)
    alpha = max(0.0, min(1.0, enter_e * exit_a))
    if alpha <= 0.01:
        return

    # 3D 水平翻牌動畫（0.35s ~ 1.05s）
    flip_progress = max(0.0, min(1.0, (elapsed - 0.35) / 0.70))
    flip_e = 0.5 - 0.5 * math.cos(flip_progress * math.pi)
    cos_val = math.cos(flip_e * math.pi)  # 1 -> 0 -> -1
    show_back = cos_val > 0.0
    scale_x = max(0.03, abs(cos_val))

    slide_y = (1.0 - enter_e) * 28.0 + (1.0 - exit_a) * 20.0
    is_golden = bool(draw.get("is_golden", False))
    tier = str(draw.get("tier", "大吉"))
    tier_fg, tier_bg = _tier_colors(tier, is_golden=is_golden)

    p.save()
    p.setOpacity(alpha)
    cx = rect.center().x()
    cy = rect.center().y() + slide_y
    p.translate(cx, cy)
    p.scale(scale_x, 1.0)
    local_r = QRectF(-rect.width() * 0.5 + 14, -rect.height() * 0.5 + 14, rect.width() - 28, rect.height() - 28)

    if show_back:
        _draw_woodblock_back(p, local_r, tier_fg, bg_hex, is_golden, font_family)
        p.restore()
        return

    # 正面：版畫神籤紙卡
    card_bg = "#faf5e6" if is_golden else bg_hex
    card_bd = "#c49a3f" if is_golden else bd_hex
    card_acc = "#b5862b" if is_golden else tier_fg
    draw_jp_card_frame(p, local_r, frame_style=frame_style, bg_color=card_bg, bg_alpha=int(bg_op * 2.55), border_color=card_bd, accent_color=card_acc)

    inner = local_r.adjusted(12, 12, -12, -12)
    p.setPen(QPen(QColor(card_acc if is_golden else card_bd), 1.2 if is_golden else 0.9))
    p.setBrush(Qt.NoBrush)
    p.drawRect(inner)

    sc = max(0.75, min(1.3, inner.height() / 490.0))

    # 頂部神籤編號與亭名
    slip_no = int(draw.get("slip_no", 7) or 7)
    top_label = f"第 {slip_no:02d} 番  ·  {shrine_title}"
    if is_golden:
        top_label = f"★ 金箔特等  ·  第 {slip_no:02d} 番"
    p.setPen(QColor(card_acc))
    p.setFont(QFont(font_family, max(8, int(9 * sc)), QFont.Bold))
    p.drawText(QRectF(inner.left() + 14, inner.top() + 12 * sc, inner.width() - 28, 22 * sc), Qt.AlignCenter, top_label)

    # 觀眾名
    p.setPen(QColor(txt_hex))
    p.setFont(QFont(font_family, max(11, int(13 * sc)), QFont.Bold))
    p.drawText(QRectF(inner.left() + 14, inner.top() + 36 * sc, inner.width() - 28, 28 * sc), Qt.AlignCenter, f"{draw.get('display_name', '觀眾')} 之運勢")

    # 中央印章式吉凶主視覺
    seal_r = 46.0 * sc
    seal_c = QPointF(inner.center().x(), inner.top() + 124 * sc)
    p.setPen(QPen(QColor(tier_fg), 2.2))
    p.setBrush(QColor(tier_bg))
    p.drawEllipse(seal_c, seal_r, seal_r)
    p.setPen(QPen(QColor(tier_fg), 0.9))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(seal_c, seal_r - 5.0 * sc, seal_r - 5.0 * sc)

    p.setPen(QColor(tier_fg))
    tier_font_sz = max(14, int((17 if len(tier) >= 3 else 23) * sc))
    p.setFont(QFont(font_family, tier_font_sz, QFont.Bold))
    p.drawText(QRectF(seal_c.x() - seal_r, seal_c.y() - seal_r, seal_r * 2, seal_r * 2), Qt.AlignCenter, tier)

    # 金箔掃光微效（僅特等籤）
    if is_golden and flip_progress >= 1.0:
        shimmer_t = ((elapsed - 1.05) % 2.4) / 2.4
        sx = inner.left() + inner.width() * shimmer_t
        sg = QLinearGradient(sx - 35, inner.top(), sx + 35, inner.bottom())
        sg.setColorAt(0.0, QColor(255, 245, 200, 0))
        sg.setColorAt(0.5, QColor(255, 245, 200, 58))
        sg.setColorAt(1.0, QColor(255, 245, 200, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(sg)
        p.drawRect(inner)

    # 細線
    sep1_y = inner.top() + 188 * sc
    p.setPen(QPen(QColor(card_bd), 0.9))
    p.drawLine(QPointF(inner.left() + 24, sep1_y), QPointF(inner.right() - 24, sep1_y))

    # 籤詩正文
    verse_r = QRectF(inner.left() + 24, sep1_y + 12 * sc, inner.width() - 48, 112 * sc)
    p.setPen(QColor(txt_hex))
    p.setFont(QFont(font_family, max(10, int(11 * sc))))
    p.drawText(verse_r, Qt.AlignHCenter | Qt.AlignVCenter | Qt.TextWordWrap, str(draw.get("verse", "")))

    # 宜 / 忌 雙欄小卡
    box_top = inner.bottom() - 142 * sc
    box_h = 68 * sc
    half_w = (inner.width() - 44) * 0.5
    do_r = QRectF(inner.left() + 18, box_top, half_w, box_h)
    dont_r = QRectF(do_r.right() + 8, box_top, half_w, box_h)

    for br, label, col_hex, content in (
        (do_r, "宜", "#346952", str(draw.get("do", ""))),
        (dont_r, "忌", "#9c3b40", str(draw.get("dont", ""))),
    ):
        bc = QColor(col_hex)
        p.setPen(QPen(QColor(bc.red(), bc.green(), bc.blue(), 110), 1.0))
        p.setBrush(QColor(bc.red(), bc.green(), bc.blue(), 16))
        p.drawRect(br)
        p.setPen(bc)
        p.setFont(QFont(font_family, max(8, int(9 * sc)), QFont.Bold))
        p.drawText(br.adjusted(6, 5, -6, -br.height() + 24 * sc), Qt.AlignCenter, label)
        p.setPen(QColor(txt_hex))
        p.setFont(QFont(font_family, max(8, int(9 * sc))))
        p.drawText(br.adjusted(8, 24 * sc, -8, -4), Qt.AlignCenter | Qt.TextWordWrap, content)

    # 底部觀眾履歷專屬註記
    hist_r = QRectF(inner.left() + 16, inner.bottom() - 60 * sc, inner.width() - 32, 32 * sc)
    p.setPen(QColor(card_acc))
    p.setFont(QFont(font_family, max(8, int(9 * sc)), QFont.Bold))
    p.drawText(hist_r, Qt.AlignCenter | Qt.TextWordWrap, str(draw.get("history_note", "")))

    p.setPen(QColor(mut_hex))
    p.setFont(QFont(font_family, max(7, int(8 * sc))))
    p.drawText(QRectF(inner.left() + 16, inner.bottom() - 26 * sc, inner.width() - 32, 18 * sc), Qt.AlignCenter, f"{draw.get('date_str', '')}  ·  YTSC OMIKUJI")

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

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(16)

        self.engine.queue_updated.connect(self.update)
        self.engine.config_changed.connect(self.update)

    def _tick(self) -> None:
        self.engine.advance_if_done()
        if self.engine.active_draw is not None or self._hover_in:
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
        render_fortune_slip(
            p,
            QRectF(0, 0, self.width(), self.height()),
            self.engine.active_draw,
            self.engine.cfg(),
            time.monotonic(),
            show_idle_placeholder=self._hover_in,
        )
        if self._hover_in:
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
        self.in_do = QLineEdit()
        self.in_do.setPlaceholderText("宜：例如 點一首慢歌")
        self.in_dont = QLineEdit()
        self.in_dont.setPlaceholderText("忌：例如 偷睡覺被點名")
        ed_r2.addWidget(self.in_do, 1)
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
            self.in_do.setText(str(item.get("do", "")))
            self.in_dont.setText(str(item.get("dont", "")))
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
            self.btn_obs.setStyleSheet(STOP_BTN_STYLE)
        else:
            self.btn_obs.setText(" 開啟籤詩浮窗 (OBS)")
            self.btn_obs.setIcon(get_duotone_icon("play", 15, "purple"))
            self.btn_obs.setStyleSheet(PURPLE_BTN_STYLE)
