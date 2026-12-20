"""
「聊天室共鬥魔王／SC 競標點歌台」雙模式互動浮窗 (YTSC Studio v1.0)：
1. RaidAuctionEngine    — 支援「共鬥挑戰血條 (Boss Raid)」與「SC 限時競標點歌 (Live Auction)」雙模式
2. OBSRaidAuctionWindow — 藝廊極簡互動浮窗（draw_jp_card_frame，浮動傷害字、MVP 榜、CLEARED / SOLD 印章）
3. RaidAuctionDialog    — 雙分頁控制面板、血量／倒數／關鍵字設定與一鍵現場模擬測試
"""
import copy
import math
import os
import random
import time
from typing import Dict, List, Optional

from PyQt5.QtCore import QObject, QPoint, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QPainter,
    QPen,
)
from PyQt5.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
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
    make_card_frame,
    remap_stylesheet_for_theme,
)
from utils import format_display_name


def get_raid_auction_cfg(main_app) -> dict:
    prof = (
        main_app.get_active_profile()
        if main_app and hasattr(main_app, "get_active_profile") and hasattr(main_app, "active_slot")
        else {}
    )
    cfg = prof.setdefault("raid_auction_cfg", {})
    defaults = {
        "mode": "raid",  # "raid" | "auction"
        "boss_title": "今日高音挑戰魔王",
        "boss_max_hp": 500,
        "raid_keyword": "!應援",
        "raid_chat_dmg": 10,
        "raid_sc_dmg_per_10": 5,
        "auction_title": "下一首插播指定點歌",
        "auction_duration_sec": 60,
        "frame_style": "ed_gallery",
        "bg_color": "#f2f1ef",
        "border_color": "#c2bfba",
        "accent_color": "#1c1d20",
        "text_color": "#18181b",
        "muted_color": "#7a7772",
        "font_family": resolve_bundled_default_font(),
        "bg_opacity": 94,
    }
    for k, v in defaults.items():
        if k not in cfg:
            cfg[k] = copy.deepcopy(v)
    return cfg


class RaidAuctionEngine(QObject):
    """共鬥挑戰魔王與 SC 競標點歌台雙模式核心引擎。"""

    updated = pyqtSignal()
    config_changed = pyqtSignal()

    def __init__(self, main_app, parent=None):
        super().__init__(parent)
        self.main_app = main_app

        # === 共鬥狀態 ===
        self.raid_active: bool = True
        self.boss_max_hp: int = 500
        self.boss_cur_hp: int = 500
        self.boss_display_hp: float = 500.0
        self.boss_cleared_mono: float = 0.0
        self.raid_damage_map: Dict[str, int] = {}
        self.float_hits: List[dict] = []  # {text, crit, born, rx}

        # === 競標狀態 ===
        self.auction_running: bool = False
        self.auction_finished: bool = False
        self.auction_end_mono: float = 0.0
        self.auction_remaining_sec: float = 60.0
        self.auction_bids: Dict[str, dict] = {}  # name -> {name, total_twd, note, last_t}

        self._sync_from_cfg()

        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(33)
        self._tick_timer.timeout.connect(self._on_tick)
        self._tick_timer.start()

    def cfg(self) -> dict:
        return get_raid_auction_cfg(self.main_app)

    def save(self) -> None:
        if self.main_app and hasattr(self.main_app, "save_config"):
            self.main_app.save_config()
        self.config_changed.emit()

    def _sync_from_cfg(self) -> None:
        c = self.cfg()
        self.boss_max_hp = max(10, int(c.get("boss_max_hp", 500) or 500))
        self.boss_cur_hp = min(self.boss_cur_hp, self.boss_max_hp)
        if self.boss_display_hp > self.boss_max_hp:
            self.boss_display_hp = float(self.boss_max_hp)
        if not self.auction_running and not self.auction_finished:
            self.auction_remaining_sec = float(max(10, int(c.get("auction_duration_sec", 60) or 60)))

    @property
    def mode(self) -> str:
        return "auction" if str(self.cfg().get("mode") or "raid") == "auction" else "raid"

    def set_mode(self, mode: str) -> None:
        self.cfg()["mode"] = "auction" if mode == "auction" else "raid"
        self.save()
        self.updated.emit()

    # --- 共鬥挑戰操作 ---
    def reset_raid(self) -> None:
        c = self.cfg()
        self.boss_max_hp = max(10, int(c.get("boss_max_hp", 500) or 500))
        self.boss_cur_hp = self.boss_max_hp
        self.boss_display_hp = float(self.boss_max_hp)
        self.boss_cleared_mono = 0.0
        self.raid_damage_map.clear()
        self.float_hits.clear()
        self.raid_active = True
        self.updated.emit()

    def deal_raid_damage(self, viewer_name: str, dmg: int, is_crit: bool = False) -> None:
        if not self.raid_active or self.boss_cur_hp <= 0 or dmg <= 0:
            return
        nm = format_display_name(viewer_name or "觀眾")
        self.boss_cur_hp = max(0, self.boss_cur_hp - int(dmg))
        self.raid_damage_map[nm] = self.raid_damage_map.get(nm, 0) + int(dmg)
        self.float_hits.append({
            "text": f"★ CRIT -{dmg} {nm}" if is_crit else f"-{dmg} {nm}",
            "crit": bool(is_crit),
            "born": time.monotonic(),
            "rx": random.uniform(0.18, 0.82),
        })
        if len(self.float_hits) > 12:
            self.float_hits = self.float_hits[-12:]
        if self.boss_cur_hp <= 0:
            self.boss_cleared_mono = time.monotonic()
        self.updated.emit()

    def top_raid_mvps(self, k: int = 3) -> List[tuple]:
        return sorted(self.raid_damage_map.items(), key=lambda kv: kv[1], reverse=True)[:k]

    # --- SC 競標操作 ---
    def start_auction(self) -> None:
        c = self.cfg()
        dur = float(max(10, int(c.get("auction_duration_sec", 60) or 60)))
        self.auction_bids.clear()
        self.auction_finished = False
        self.auction_running = True
        self.auction_remaining_sec = dur
        self.auction_end_mono = time.monotonic() + dur
        self.updated.emit()

    def stop_auction(self) -> None:
        self.auction_running = False
        self.auction_finished = True
        self.auction_remaining_sec = 0.0
        self.updated.emit()

    def reset_auction(self) -> None:
        c = self.cfg()
        self.auction_running = False
        self.auction_finished = False
        self.auction_bids.clear()
        self.auction_remaining_sec = float(max(10, int(c.get("auction_duration_sec", 60) or 60)))
        self.updated.emit()

    def place_bid(self, bidder_name: str, amount_twd: int, note: str = "") -> None:
        if not self.auction_running or amount_twd <= 0:
            return
        nm = format_display_name(bidder_name or "競標觀眾")
        rec = self.auction_bids.get(nm)
        clean_note = (note or "").strip()[:28]
        if rec is None:
            self.auction_bids[nm] = {
                "name": nm,
                "total_twd": int(amount_twd),
                "note": clean_note,
                "last_t": time.monotonic(),
            }
        else:
            rec["total_twd"] += int(amount_twd)
            if clean_note:
                rec["note"] = clean_note
            rec["last_t"] = time.monotonic()
        # 最後 5 秒內有人加價自動延長 5 秒防偷秒（經典拍賣防搶標機制）
        now = time.monotonic()
        if (self.auction_end_mono - now) < 5.0:
            self.auction_end_mono = now + 5.0
        self.updated.emit()

    def top_bidders(self, k: int = 3) -> List[dict]:
        return sorted(self.auction_bids.values(), key=lambda r: (-r["total_twd"], r["last_t"]))[:k]

    # --- 聊天室與 SC 自動連動掛鉤 ---
    def handle_chat_message(self, display_name: str, message: str, is_member: bool = False) -> None:
        c = self.cfg()
        if self.mode == "raid" and self.raid_active and self.boss_cur_hp > 0:
            kw = str(c.get("raid_keyword") or "!應援").strip()
            if kw and kw in str(message or ""):
                base = max(1, int(c.get("raid_chat_dmg", 10) or 10))
                dmg = base * 2 if is_member else base
                self.deal_raid_damage(display_name, dmg, is_crit=is_member)

    def handle_donation(self, donor_name: str, est_twd: int, message: str = "") -> None:
        twd = max(0, int(est_twd or 0))
        if twd <= 0:
            return
        c = self.cfg()
        if self.mode == "raid" and self.raid_active and self.boss_cur_hp > 0:
            rate = max(1, int(c.get("raid_sc_dmg_per_10", 5) or 5))
            dmg = max(rate, int(round((twd / 10.0) * rate)))
            self.deal_raid_damage(donor_name, dmg, is_crit=True)
        elif self.mode == "auction" and self.auction_running:
            self.place_bid(donor_name, twd, note=message)

    def _on_tick(self) -> None:
        now = time.monotonic()
        dirty = False

        # 平滑血條緩動
        diff = self.boss_cur_hp - self.boss_display_hp
        if abs(diff) > 0.25:
            self.boss_display_hp += diff * 0.22
            dirty = True
        elif self.boss_display_hp != float(self.boss_cur_hp):
            self.boss_display_hp = float(self.boss_cur_hp)
            dirty = True

        # 清理過期浮動傷害字
        if self.float_hits:
            alive = [h for h in self.float_hits if (now - h["born"]) < 1.25]
            if len(alive) != len(self.float_hits) or alive:
                self.float_hits = alive
                dirty = True

        # 競標倒數
        if self.auction_running:
            rem = max(0.0, self.auction_end_mono - now)
            self.auction_remaining_sec = rem
            if rem <= 0.0:
                self.auction_running = False
                self.auction_finished = True
            dirty = True

        if dirty:
            self.updated.emit()

    def shutdown(self) -> None:
        self._tick_timer.stop()


class OBSRaidAuctionWindow(QWidget):
    """藝廊極簡「共鬥魔王／SC 競標點歌台」OBS 透明浮窗。"""

    def __init__(self, main_app, engine: RaidAuctionEngine):
        super().__init__()
        self.main_app = main_app
        self.engine = engine
        self._drag_pos: Optional[QPoint] = None

        self.setWindowTitle("OBS 共鬥魔王 / 競標台")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.resize(430, 224)
        self.setMinimumSize(340, 190)

        self.engine.updated.connect(self.update)
        self.engine.config_changed.connect(self.update)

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
        bg_alpha = int(round(max(15, min(100, int(c.get("bg_opacity", 94) or 94))) * 2.55))
        fam = str(c.get("font_family") or resolve_bundled_default_font())

        is_auction = self.engine.mode == "auction"
        card_rect = QRectF(8.0, 8.0, w - 16.0, h - 16.0)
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
            title_tag="LIVE AUCTION" if is_auction else "CO-OP RAID",
            compact=False,
        )

        lx = card_rect.x() + 18.0
        rx = card_rect.right() - 18.0
        cw = rx - lx
        now = time.monotonic()
        stamp_red = QColor("#c45247" if is_dark else "#a33329")
        gold = QColor("#d9b468" if is_dark else "#9c7328")

        if not is_auction:
            # === Mode A：共鬥挑戰魔王 ===
            title = str(c.get("boss_title") or "今日高音挑戰魔王")
            p.setFont(QFont(fam, 14, QFont.Bold))
            p.setPen(ink)
            p.drawText(QRectF(lx, card_rect.y() + 24.0, cw * 0.68, 26.0), Qt.AlignLeft | Qt.AlignVCenter, title)

            hp_txt = f"HP {self.engine.boss_cur_hp:,} / {self.engine.boss_max_hp:,}"
            p.setFont(QFont(fam, 10, QFont.Bold))
            p.setPen(stamp_red if self.engine.boss_cur_hp > 0 else gold)
            p.drawText(QRectF(lx + cw * 0.55, card_rect.y() + 26.0, cw * 0.45, 22.0), Qt.AlignRight | Qt.AlignVCenter, hp_txt)

            # 精密極簡血條
            bar_y = card_rect.y() + 58.0
            bar_r = QRectF(lx, bar_y, cw, 18.0)
            p.setBrush(QColor(255, 255, 255, 18) if is_dark else QColor(24, 24, 27, 16))
            p.setPen(QPen(bd, 1.0))
            p.drawRect(bar_r)

            ratio = max(0.0, min(1.0, self.engine.boss_display_hp / float(max(1, self.engine.boss_max_hp))))
            if ratio > 0.001:
                fill_r = QRectF(bar_r.x() + 1.0, bar_r.y() + 1.0, (bar_r.width() - 2.0) * ratio, bar_r.height() - 2.0)
                p.setPen(Qt.NoPen)
                p.setBrush(stamp_red if ratio > 0.25 else QColor("#d46a3c"))
                p.drawRect(fill_r)

            p.setFont(QFont(fam, 9))
            p.setPen(mut)
            kw = str(c.get("raid_keyword") or "!應援")
            p.drawText(QRectF(lx, bar_y + 22.0, cw, 18.0), Qt.AlignLeft | Qt.AlignVCenter, f"聊天室輸入「{kw}」造成傷害  ·  SC 觸發爆擊")

            # MVP 輸出榜
            mvp_y = bar_y + 46.0
            p.setPen(QPen(QColor(bd.red(), bd.green(), bd.blue(), 130), 0.9))
            p.drawLine(QPointF(lx, mvp_y), QPointF(rx, mvp_y))
            mvps = self.engine.top_raid_mvps(3)
            if mvps:
                ry = mvp_y + 8.0
                for idx, (nm, dmg) in enumerate(mvps, 1):
                    p.setFont(QFont(fam, 10, QFont.Bold if idx == 1 else QFont.Normal))
                    p.setPen(gold if idx == 1 else mut)
                    p.drawText(QRectF(lx, ry, 34.0, 20.0), Qt.AlignLeft | Qt.AlignVCenter, f"MVP" if idx == 1 else f"#{idx}")
                    p.setPen(ink)
                    p.drawText(QRectF(lx + 38.0, ry, cw - 110.0, 20.0), Qt.AlignLeft | Qt.AlignVCenter, nm)
                    p.setPen(stamp_red if idx == 1 else mut)
                    p.drawText(QRectF(lx + cw - 80.0, ry, 80.0, 20.0), Qt.AlignRight | Qt.AlignVCenter, f"-{dmg:,} HP")
                    ry += 22.0
            else:
                p.setFont(QFont(fam, 10))
                p.setPen(mut)
                p.drawText(QRectF(lx, mvp_y + 14.0, cw, 44.0), Qt.AlignCenter, "等待聊天室勇者出手應援…")

            # 浮動傷害數字（錯開高度並加上極淡紙面襯底，避免同時多擊重疊）
            for h_idx, hit in enumerate(self.engine.float_hits[-4:]):
                age = max(0.0, now - hit["born"])
                t_u = min(1.0, age / 1.25)
                alpha = int(255 * max(0.0, 1.0 - t_u * t_u))
                hx = lx + cw * (0.24 + ((h_idx * 0.23 + hit["rx"] * 0.35) % 0.54))
                hy = bar_y - 2.0 - t_u * 26.0 - (h_idx % 2) * 16.0
                hc = QColor(gold if hit["crit"] else stamp_red)
                hc.setAlpha(alpha)
                pill_bg = QColor(bg_hex)
                pill_bg.setAlpha(int(alpha * 0.88))
                p.setFont(QFont(fam, 10 if hit["crit"] else 9, QFont.Bold))
                pill_r = QRectF(hx - 80.0, hy - 10.0, 160.0, 20.0)
                p.setPen(Qt.NoPen)
                p.setBrush(pill_bg)
                p.drawRoundedRect(pill_r, 4.0, 4.0)
                p.setPen(hc)
                p.drawText(pill_r, Qt.AlignCenter, hit["text"])

            # 擊倒蓋上藝廊朱紅「CLEARED」印章（落於中下留白區，不遮擋右側傷害數值）
            if self.engine.boss_cur_hp <= 0:
                p.save()
                p.translate(card_rect.center().x() + 8.0, card_rect.bottom() - 40.0)
                p.rotate(-10.0)
                st_r = QRectF(-56.0, -18.0, 112.0, 36.0)
                p.setBrush(QColor(bg_hex))
                p.setPen(QPen(stamp_red, 2.0))
                p.drawRect(st_r)
                p.setPen(QPen(stamp_red, 0.9))
                p.drawRect(st_r.adjusted(3.0, 3.0, -3.0, -3.0))
                p.setFont(QFont(fam, 13, QFont.Bold))
                p.setPen(stamp_red)
                p.drawText(st_r, Qt.AlignCenter, "CLEARED")
                p.restore()

        else:
            # === Mode B：SC 競標點歌台 ===
            title = str(c.get("auction_title") or "下一首插播指定點歌")
            p.setFont(QFont(fam, 14, QFont.Bold))
            p.setPen(ink)
            p.drawText(QRectF(lx, card_rect.y() + 24.0, cw * 0.72, 26.0), Qt.AlignLeft | Qt.AlignVCenter, title)

            rem = max(0, int(math.ceil(self.engine.auction_remaining_sec)))
            mm, ss = rem // 60, rem % 60
            is_urgent = self.engine.auction_running and rem <= 10
            p.setFont(QFont(fam, 13, QFont.Bold))
            p.setPen(stamp_red if is_urgent else (gold if self.engine.auction_finished else ink))
            timer_txt = "已結標" if self.engine.auction_finished else f"{mm:02d}:{ss:02d}"
            p.drawText(QRectF(lx + cw * 0.70, card_rect.y() + 24.0, cw * 0.30, 26.0), Qt.AlignRight | Qt.AlignVCenter, timer_txt)

            div_y = card_rect.y() + 56.0
            p.setPen(QPen(QColor(bd.red(), bd.green(), bd.blue(), 145), 1.0))
            p.drawLine(QPointF(lx, div_y), QPointF(rx, div_y))

            bidders = self.engine.top_bidders(3)
            if bidders:
                ry = div_y + 10.0
                for idx, b in enumerate(bidders, 1):
                    row_r = QRectF(lx, ry, cw, 34.0)
                    if idx == 1:
                        p.setBrush(QColor(gold.red(), gold.green(), gold.blue(), 34))
                        p.setPen(QPen(gold, 1.0))
                        p.drawRect(row_r)
                    p.setFont(QFont(fam, 11, QFont.Bold if idx == 1 else QFont.Normal))
                    p.setPen(gold if idx == 1 else mut)
                    p.drawText(QRectF(lx + 8.0, ry, 28.0, 34.0), Qt.AlignLeft | Qt.AlignVCenter, f"#{idx}")

                    p.setPen(ink)
                    note_part = f" · {b['note']}" if b.get("note") else ""
                    nm_disp = f"{b['name']}{note_part}"
                    fm = QFontMetrics(p.font())
                    p.drawText(QRectF(lx + 38.0, ry, cw - 135.0, 34.0), Qt.AlignLeft | Qt.AlignVCenter, fm.elidedText(nm_disp, Qt.ElideRight, int(cw - 140.0)))

                    p.setFont(QFont(fam, 11, QFont.Bold))
                    p.setPen(gold if idx == 1 else ink)
                    p.drawText(QRectF(lx + cw - 96.0, ry, 88.0, 34.0), Qt.AlignRight | Qt.AlignVCenter, f"NT$ {b['total_twd']:,}")
                    ry += 38.0
            else:
                p.setFont(QFont(fam, 11))
                p.setPen(mut)
                hint_txt = "發送 SC 並附上指定內容即可加入競標" if self.engine.auction_running else "點擊控制面板「開始倒數競標」啟動拍賣"
                p.drawText(QRectF(lx, div_y + 18.0, cw, 92.0), Qt.AlignCenter, hint_txt)

            if self.engine.auction_finished and bidders:
                p.save()
                p.translate(card_rect.right() - 84.0, card_rect.bottom() - 38.0)
                p.rotate(-10.0)
                st_r = QRectF(-56.0, -18.0, 112.0, 36.0)
                p.setBrush(QColor(bg_hex))
                p.setPen(QPen(gold, 2.0))
                p.drawRect(st_r)
                p.setFont(QFont(fam, 12, QFont.Bold))
                p.setPen(gold)
                p.drawText(st_r, Qt.AlignCenter, "SOLD · 得標")
                p.restore()

        p.end()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._drag_pos = event.globalPos() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_pos is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPos() - self._drag_pos)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self._drag_pos = None

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        act_hit = menu.addAction("模擬共鬥爆擊 (-60 HP)")
        act_bid = menu.addAction("模擬 SC 競標 (+NT$ 150)")
        menu.addSeparator()
        act_close = menu.addAction("關閉共鬥 / 競標浮窗")
        chosen = menu.exec_(event.globalPos())
        if chosen == act_hit:
            self.engine.set_mode("raid")
            self.engine.deal_raid_damage("測試勇者", 60, is_crit=True)
        elif chosen == act_bid:
            self.engine.set_mode("auction")
            if not self.engine.auction_running:
                self.engine.start_auction()
            self.engine.place_bid("測試大戶", 150, note="特別的人")
        elif chosen == act_close:
            self.close()

    def closeEvent(self, event) -> None:
        if self.main_app and hasattr(self.main_app, "on_raid_obs_closed"):
            self.main_app.on_raid_obs_closed()
        super().closeEvent(event)


class RaidAuctionDialog(QDialog):
    """「聊天室共鬥魔王／SC 競標點歌台」管理控制面板。"""

    def __init__(self, main_app, engine: RaidAuctionEngine, parent=None):
        super().__init__(parent)
        self.main_app = main_app
        self.engine = engine

        self.setWindowTitle("聊天室共鬥魔王 / SC 競標點歌台")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.resize(740, 520)
        self.setMinimumSize(620, 440)
        self.setStyleSheet(MAIN_STYLESHEET)

        self._build_ui()
        self._load_cfg()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        ico = QLabel()
        ico.setPixmap(get_duotone_pixmap("crown", 20, "amber"))
        tv = QVBoxLayout()
        tv.setSpacing(2)
        t = QLabel("聊天室共鬥魔王 · SC 競標點歌台")
        t.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {TEXT_PRIMARY};")
        sub = QLabel("切換分頁即切換 OBS 顯示模式，支援關鍵字集氣扣血、SC 爆擊與限時拍賣插播")
        sub.setStyleSheet(f"font-size: 12px; color: {TEXT_SUB};")
        tv.addWidget(t)
        tv.addWidget(sub)

        self.btn_obs_toggle = QPushButton(" 開啟 OBS 互動板")
        self.btn_obs_toggle.setIcon(get_duotone_icon("play", 14, "green"))
        self.btn_obs_toggle.setFixedHeight(34)
        self.btn_obs_toggle.setCursor(Qt.PointingHandCursor)
        self.btn_obs_toggle.setStyleSheet(SUCCESS_BTN_STYLE)
        self.btn_obs_toggle.clicked.connect(self._toggle_obs)

        hdr.addWidget(ico)
        hdr.addLayout(tv, 1)
        hdr.addWidget(self.btn_obs_toggle)
        root.addLayout(hdr)

        self.tabs = QTabWidget()
        self.tabs.currentChanged.connect(self._on_tab_changed)

        # === Tab 1: 共鬥挑戰魔王 ===
        t_raid = QWidget()
        rv = QVBoxLayout(t_raid)
        rv.setContentsMargins(10, 12, 10, 10)
        rv.setSpacing(10)

        rcard = make_card_frame()
        rcv = QVBoxLayout(rcard)
        rcv.setContentsMargins(14, 12, 14, 12)
        rcv.setSpacing(9)

        r1 = QHBoxLayout()
        r1.setSpacing(8)
        self.ed_boss_title = QLineEdit()
        self.ed_boss_title.setFixedHeight(30)
        self.ed_boss_title.textChanged.connect(self._on_cfg_changed)
        self.spn_boss_hp = QSpinBox()
        self.spn_boss_hp.setRange(50, 100000)
        self.spn_boss_hp.setSingleStep(100)
        self.spn_boss_hp.setPrefix("HP ")
        self.spn_boss_hp.setFixedSize(120, 30)
        self.spn_boss_hp.valueChanged.connect(self._on_cfg_changed)
        r1.addWidget(QLabel("挑戰標題："))
        r1.addWidget(self.ed_boss_title, 1)
        r1.addWidget(QLabel("總血量："))
        r1.addWidget(self.spn_boss_hp)
        rcv.addLayout(r1)

        r2 = QHBoxLayout()
        r2.setSpacing(8)
        self.ed_raid_kw = QLineEdit()
        self.ed_raid_kw.setFixedSize(120, 30)
        self.ed_raid_kw.textChanged.connect(self._on_cfg_changed)
        self.spn_chat_dmg = QSpinBox()
        self.spn_chat_dmg.setRange(1, 500)
        self.spn_chat_dmg.setSuffix(" 傷")
        self.spn_chat_dmg.setFixedSize(88, 30)
        self.spn_chat_dmg.valueChanged.connect(self._on_cfg_changed)
        self.spn_sc_dmg = QSpinBox()
        self.spn_sc_dmg.setRange(1, 500)
        self.spn_sc_dmg.setSuffix(" 傷/10元")
        self.spn_sc_dmg.setFixedSize(116, 30)
        self.spn_sc_dmg.valueChanged.connect(self._on_cfg_changed)
        r2.addWidget(QLabel("攻擊關鍵字："))
        r2.addWidget(self.ed_raid_kw)
        r2.addWidget(QLabel("留言傷害："))
        r2.addWidget(self.spn_chat_dmg)
        r2.addWidget(QLabel("SC 爆擊率："))
        r2.addWidget(self.spn_sc_dmg)
        r2.addStretch()
        rcv.addLayout(r2)
        rv.addWidget(rcard)

        rb = QHBoxLayout()
        rb.setSpacing(8)
        btn_atk = QPushButton(" 模擬聊天室應援 (-15)")
        btn_atk.setIcon(get_duotone_icon("sparkle", 14, "blue"))
        btn_atk.setFixedHeight(34)
        btn_atk.setCursor(Qt.PointingHandCursor)
        btn_atk.setStyleSheet(PRIMARY_BTN_STYLE)
        btn_atk.clicked.connect(lambda: self.engine.deal_raid_damage(random.choice(["測試觀眾 A", "測試觀眾 B", "測試觀眾 C"]), 15, is_crit=False))

        btn_crit = QPushButton(" 模擬 SC 爆擊 (-120)")
        btn_crit.setIcon(get_duotone_icon("crown", 14, "amber"))
        btn_crit.setFixedHeight(34)
        btn_crit.setCursor(Qt.PointingHandCursor)
        btn_crit.setStyleSheet(AMBER_BTN_STYLE)
        btn_crit.clicked.connect(lambda: self.engine.deal_raid_damage(random.choice(["測試觀眾 A", "測試觀眾 D", "測試觀眾 E"]), 120, is_crit=True))

        btn_reset_raid = QPushButton(" 重滿血量開新場")
        btn_reset_raid.setIcon(get_duotone_icon("refresh", 14, "green"))
        btn_reset_raid.setFixedHeight(34)
        btn_reset_raid.setCursor(Qt.PointingHandCursor)
        btn_reset_raid.clicked.connect(self.engine.reset_raid)

        rb.addWidget(btn_atk)
        rb.addWidget(btn_crit)
        rb.addStretch()
        rb.addWidget(btn_reset_raid)
        rv.addLayout(rb)
        rv.addStretch()

        # === Tab 2: SC 競標點歌台 ===
        t_auc = QWidget()
        av = QVBoxLayout(t_auc)
        av.setContentsMargins(10, 12, 10, 10)
        av.setSpacing(10)

        acard = make_card_frame()
        acv = QVBoxLayout(acard)
        acv.setContentsMargins(14, 12, 14, 12)
        acv.setSpacing(9)

        a1 = QHBoxLayout()
        a1.setSpacing(8)
        self.ed_auc_title = QLineEdit()
        self.ed_auc_title.setFixedHeight(30)
        self.ed_auc_title.textChanged.connect(self._on_cfg_changed)
        self.spn_auc_sec = QSpinBox()
        self.spn_auc_sec.setRange(15, 600)
        self.spn_auc_sec.setSingleStep(15)
        self.spn_auc_sec.setSuffix(" 秒")
        self.spn_auc_sec.setFixedSize(96, 30)
        self.spn_auc_sec.valueChanged.connect(self._on_cfg_changed)
        a1.addWidget(QLabel("拍賣主題："))
        a1.addWidget(self.ed_auc_title, 1)
        a1.addWidget(QLabel("倒數秒數："))
        a1.addWidget(self.spn_auc_sec)
        acv.addLayout(a1)

        lbl_ah = QLabel("拍賣期間收到的 SC 會自動計入競標金額並擷取留言當作指定曲目；最後 5 秒內出價會自動加時 5 秒防偷秒。")
        lbl_ah.setWordWrap(True)
        lbl_ah.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
        acv.addWidget(lbl_ah)
        av.addWidget(acard)

        ab = QHBoxLayout()
        ab.setSpacing(8)
        btn_start_auc = QPushButton(" 開始倒數競標")
        btn_start_auc.setIcon(get_duotone_icon("play", 14, "green"))
        btn_start_auc.setFixedHeight(34)
        btn_start_auc.setCursor(Qt.PointingHandCursor)
        btn_start_auc.setStyleSheet(SUCCESS_BTN_STYLE)
        btn_start_auc.clicked.connect(self.engine.start_auction)

        btn_sim_bid = QPushButton(" 模擬 SC 加價")
        btn_sim_bid.setIcon(get_duotone_icon("sparkle", 14, "purple"))
        btn_sim_bid.setFixedHeight(34)
        btn_sim_bid.setCursor(Qt.PointingHandCursor)
        btn_sim_bid.setStyleSheet(PURPLE_BTN_STYLE)
        btn_sim_bid.clicked.connect(self._sim_bid)

        btn_end_auc = QPushButton(" 立即結標")
        btn_end_auc.setIcon(get_duotone_icon("stop", 14, "rose"))
        btn_end_auc.setFixedHeight(34)
        btn_end_auc.setCursor(Qt.PointingHandCursor)
        btn_end_auc.clicked.connect(self.engine.stop_auction)

        btn_rst_auc = QPushButton(" 重置拍賣")
        btn_rst_auc.setIcon(get_duotone_icon("refresh", 14, "slate"))
        btn_rst_auc.setFixedHeight(34)
        btn_rst_auc.setCursor(Qt.PointingHandCursor)
        btn_rst_auc.clicked.connect(self.engine.reset_auction)

        ab.addWidget(btn_start_auc)
        ab.addWidget(btn_sim_bid)
        ab.addWidget(btn_end_auc)
        ab.addStretch()
        ab.addWidget(btn_rst_auc)
        av.addLayout(ab)
        av.addStretch()

        self.tabs.addTab(t_raid, get_duotone_icon("sparkle", 14, "rose"), " 共鬥挑戰魔王")
        self.tabs.addTab(t_auc, get_duotone_icon("crown", 14, "amber"), " SC 競標點歌台")
        root.addWidget(self.tabs, 1)

        # 底部通用展框版型列
        f_row = QHBoxLayout()
        f_row.setSpacing(8)
        self.cmb_frame = QComboBox()
        self.cmb_frame.setFixedHeight(28)
        for code, lbl in FRAME_STYLE_OPTIONS:
            self.cmb_frame.addItem(lbl, code)
        self.cmb_frame.currentIndexChanged.connect(self._on_cfg_changed)
        attach_frame_style_hover_preview(self.cmb_frame, get_colors_fn=self.engine.cfg)
        f_row.addWidget(QLabel("OBS 展框版型（連動首頁全工具 6 套主題）："))
        f_row.addWidget(self.cmb_frame, 1)
        root.addLayout(f_row)

    def update_obs_btn_state(self, is_open: bool) -> None:
        if is_open:
            self.btn_obs_toggle.setText(" 關閉 OBS 互動板")
            self.btn_obs_toggle.setIcon(get_duotone_icon("stop", 14, "rose"))
            self.btn_obs_toggle.setProperty("_ytsc_dark_qss", STOP_BTN_STYLE)
            self.btn_obs_toggle.setStyleSheet(remap_stylesheet_for_theme(STOP_BTN_STYLE))
        else:
            self.btn_obs_toggle.setText(" 開啟 OBS 互動板")
            self.btn_obs_toggle.setIcon(get_duotone_icon("play", 14, "green"))
            self.btn_obs_toggle.setProperty("_ytsc_dark_qss", SUCCESS_BTN_STYLE)
            self.btn_obs_toggle.setStyleSheet(remap_stylesheet_for_theme(SUCCESS_BTN_STYLE))

    def _toggle_obs(self) -> None:
        if self.main_app and hasattr(self.main_app, "toggle_raid_obs"):
            self.main_app.toggle_raid_obs()

    def _on_tab_changed(self, idx: int) -> None:
        if getattr(self, "_loading", False):
            return
        self.engine.set_mode("auction" if idx == 1 else "raid")

    def _sim_bid(self) -> None:
        if not self.engine.auction_running:
            self.engine.start_auction()
        nm = random.choice(["測試觀眾 A", "測試觀眾 B", "測試觀眾 C", "測試觀眾 D"])
        amt = random.choice([75, 150, 300, 500])
        song = random.choice(["特別的人", "行星", "大海 Ocean", "擱淺", "嘉賓"])
        self.engine.place_bid(nm, amt, note=song)

    def _load_cfg(self) -> None:
        c = self.engine.cfg()
        self._loading = True
        try:
            self.ed_boss_title.setText(str(c.get("boss_title") or "今日高音挑戰魔王"))
            self.spn_boss_hp.setValue(int(c.get("boss_max_hp", 500) or 500))
            self.ed_raid_kw.setText(str(c.get("raid_keyword") or "!應援"))
            self.spn_chat_dmg.setValue(int(c.get("raid_chat_dmg", 10) or 10))
            self.spn_sc_dmg.setValue(int(c.get("raid_sc_dmg_per_10", 5) or 5))
            self.ed_auc_title.setText(str(c.get("auction_title") or "下一首插播指定點歌"))
            self.spn_auc_sec.setValue(int(c.get("auction_duration_sec", 60) or 60))
            fi = self.cmb_frame.findData(str(c.get("frame_style") or "ed_gallery"))
            if fi >= 0:
                self.cmb_frame.setCurrentIndex(fi)
            self.tabs.setCurrentIndex(1 if self.engine.mode == "auction" else 0)
        finally:
            self._loading = False

    def _on_cfg_changed(self, *_args) -> None:
        if getattr(self, "_loading", False):
            return
        c = self.engine.cfg()
        c["boss_title"] = self.ed_boss_title.text().strip() or "今日高音挑戰魔王"
        c["boss_max_hp"] = int(self.spn_boss_hp.value())
        c["raid_keyword"] = self.ed_raid_kw.text().strip() or "!應援"
        c["raid_chat_dmg"] = int(self.spn_chat_dmg.value())
        c["raid_sc_dmg_per_10"] = int(self.spn_sc_dmg.value())
        c["auction_title"] = self.ed_auc_title.text().strip() or "下一首插播指定點歌"
        c["auction_duration_sec"] = int(self.spn_auc_sec.value())
        c["frame_style"] = str(self.cmb_frame.currentData() or "ed_gallery")
        self.engine._sync_from_cfg()
        self.engine.save()
