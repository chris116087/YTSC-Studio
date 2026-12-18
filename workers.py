from collections import OrderedDict
from datetime import datetime
import hashlib
import json
import random
import re
import socket
import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple

import httpx
import pytchat
from pytchat.processors.default.processor import DefaultProcessor
from pytchat.processors.default.renderer.base import BaseRenderer
from pytchat.processors.default.renderer.textmessage import LiveChatTextMessageRenderer
import requests
import yt_dlp
from PyQt5.QtCore import QObject, pyqtSignal

from utils import (
    BoundedLRUCache,
    clean_author_name,
    fetch_youtube_membership_tiers,
    fetch_youtube_video_title,
    get_http_session,
    get_local_emote_path,
    parse_and_format_amount,
    resolve_youtube_target,
)


class BoundedIDSet:
    """執行緒安全、有上限的去重集合（FIFO 淘汰最舊 ID，避免記憶體無上限增長或清空導致重複）"""

    def __init__(self, maxsize: int = 2000):
        self.maxsize = max(10, maxsize)
        self._store: "OrderedDict[str, None]" = OrderedDict()
        self._lock = threading.Lock()

    def add_if_new(self, item_id: str) -> bool:
        """若為新 ID 則加入並回傳 True；已存在則回傳 False"""
        if not item_id:
            return True
        with self._lock:
            if item_id in self._store:
                return False
            self._store[item_id] = None
            while len(self._store) > self.maxsize:
                self._store.popitem(last=False)
            return True

    def __contains__(self, item_id: str) -> bool:
        with self._lock:
            return item_id in self._store


class BaseWorker(QObject):
    """所有背景監聽器共用基底類別：提供安全可中斷休眠與標準化停止介面"""

    def __init__(self):
        super().__init__()
        self.is_running = True
        self.processed_ids = BoundedIDSet(maxsize=2000)

    def stop(self) -> None:
        self.is_running = False

    def _safe_sleep(self, seconds: float, step: float = 0.2) -> bool:
        end_time = time.monotonic() + max(0.0, seconds)
        while self.is_running and time.monotonic() < end_time:
            time.sleep(min(step, max(0.0, end_time - time.monotonic())))
        return self.is_running


def _select_card_bg(cfg: dict, is_high: bool) -> str:
    bg_list = cfg.get("bg_list", [])
    std_bg = random.choice(bg_list) if bg_list else ""
    if is_high and cfg.get("high_bg_path"):
        return cfg.get("high_bg_path", std_bg)
    return std_bg


def _format_tpl(tpl: str, name: str = "", amount: str = "", msg: str = "", time_str: str = "") -> str:
    return (
        tpl.replace("{name}", name)
        .replace("{amount}", amount)
        .replace("{msg}", msg)
        .replace("{time}", time_str)
    )


def _now_ts() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ===============================================
# 綠界 ECPay 監聽器
# ===============================================
class ECPayWorker(BaseWorker):
    sc_received = pyqtSignal(dict)
    status_changed = pyqtSignal(str, str)

    def __init__(self, token: str, get_cfg_func: Callable[[], dict]):
        super().__init__()
        self.token = token
        self.get_cfg_func = get_cfg_func

    def run(self):
        self.status_changed.emit("🟡 Connecting ECPay...", "#c9b37d")
        api_url = f"https://payment.ecpay.com.tw/Broadcaster/CheckDonate/{self.token}"
        headers = {"X-Requested-With": "XMLHttpRequest"}
        session = get_http_session()
        self.status_changed.emit("🟢 ECPay Active", "#7eb898")

        while self.is_running:
            try:
                resp = session.get(api_url, headers=headers, timeout=5)
                if resp.status_code == 200:
                    try:
                        res_data = resp.json()
                        if isinstance(res_data, list):
                            items = res_data
                        elif isinstance(res_data, dict):
                            items = res_data.get("data") or res_data.get("lstDonate") or []
                        else:
                            items = []

                        cfg = self.get_cfg_func()
                        for item in items:
                            if not self.is_running:
                                break
                            donate_id = str(item.get("donate_id") or item.get("ID") or item.get("TradeNo") or "")
                            if not donate_id:
                                donate_id = hashlib.md5(json.dumps(item, sort_keys=True).encode("utf-8")).hexdigest()

                            if not self.processed_ids.add_if_new(donate_id):
                                continue

                            author = clean_author_name(item.get("name") or item.get("Name") or "Viewer")
                            amt_str, twd_val = parse_and_format_amount(
                                str(item.get("amount") or item.get("Amount") or 100)
                            )
                            msg = item.get("msg") or item.get("Msg") or item.get("message") or ""

                            is_high = twd_val >= cfg.get("high_threshold", 1000)
                            default_tpl = cfg.get("template", "感謝 {name} 贊助 {amount}\n{msg}")
                            tpl = cfg.get("high_template", default_tpl) if is_high else cfg.get("ecpay_template", default_tpl)

                            self.sc_received.emit(
                                {
                                    "msg_id": donate_id,
                                    "title": "",
                                    "name": author,
                                    "text": _format_tpl(tpl, name=author, amount=amt_str, msg=msg),
                                    "avatar": cfg.get("default_avatar_path", ""),
                                    "bg_path": _select_card_bg(cfg, is_high),
                                    "is_high_tier": is_high,
                                    "raw_amount_str": amt_str,
                                    "raw_msg": msg,
                                    "event_type": "ecpay",
                                    "source": "ECPay",
                                    "est_twd": twd_val,
                                    "timestamp": _now_ts(),
                                    "is_test": False,
                                }
                            )
                    except Exception:
                        pass
                elif resp.status_code in (401, 403, 404):
                    self.status_changed.emit("🔴 Invalid Token / URL", "#c98590")
                    break
            except Exception:
                pass
            if not self._safe_sleep(2.5):
                break


# ===============================================
# 增強版 pytchat 處理器：補齊會員里程碑、升級、贈訂、領訂與會員徽章偵測
# ===============================================
def _yt_runs_to_text(node: Any) -> str:
    if isinstance(node, str):
        return node
    if isinstance(node, dict):
        if "simpleText" in node:
            return str(node["simpleText"])
        runs = node.get("runs")
        if isinstance(runs, list):
            parts = []
            for r in runs:
                if not isinstance(r, dict):
                    continue
                if r.get("emoji"):
                    shortcuts = r["emoji"].get("shortcuts") or []
                    parts.append(shortcuts[0] if shortcuts else "")
                else:
                    parts.append(str(r.get("text", "")))
            return "".join(parts)
    return ""


def _parse_member_months(text: str) -> int:
    if not text:
        return 0
    m_yr = re.search(r"(\d+)\s*(?:年|years?|yr)", text, re.I)
    if m_yr:
        return max(1, int(m_yr.group(1)) * 12)
    m_mo = re.search(r"(\d+)\s*(?:個月|months?|mo)", text, re.I)
    if m_mo:
        return max(1, int(m_mo.group(1)))
    if any(k in text.lower() for k in ("new member", "新會員", "welcome")):
        return 1
    return 0


def _extract_tier_name(primary: str, subtext: str) -> str:
    """從 YouTube 會員事件標題／副標萃取出乾淨的會員等級名稱"""
    combined = f"{primary} {subtext}".strip()
    patterns = (
        r"Welcome to\s+(.+?)!?\s*$",
        r"Upgraded membership to\s+(.+?)!?\s*$",
        r"歡迎加入[「『【]?\s*(.+?)\s*[」』】!]?$",
        r"已升級為[「『【]?\s*(.+?)\s*[」』】!]?$",
        r"升級為[「『【]?\s*(.+?)\s*[」』】!]?$",
    )
    for txt in (subtext, primary, combined):
        t = (txt or "").strip()
        if not t:
            continue
        for pat in patterns:
            m = re.search(pat, t, re.I)
            if m:
                cand = m.group(1).strip(" !！。:：「」『』【】")
                if cand and cand.lower() not in ("new member", "member", "會員"):
                    return cand
    # 里程碑事件中，headerPrimaryText 通常是 "Member for 6 months"，headerSubtext 就是純等級名稱！
    if primary and subtext and _parse_member_months(primary) > 0:
        clean_sub = subtext.strip(" !！。")
        if clean_sub and len(clean_sub) <= 40:
            return clean_sub
    return ""


def _extract_badge_tooltip(renderer_item: dict) -> Tuple[bool, str]:
    """從 authorBadges 偵測會員徽章與其 tooltip（如 'Member (6 months)' / '會員 (3 個月)'）"""
    badges = renderer_item.get("authorBadges") or []
    for b in badges:
        r = b.get("liveChatAuthorBadgeRenderer") if isinstance(b, dict) else None
        if not isinstance(r, dict):
            continue
        if r.get("customThumbnail"):
            return True, str(r.get("tooltip") or "")
    return False, ""


class _EnhancedTextRenderer(LiveChatTextMessageRenderer):
    def get_authordetails(self):
        super().get_authordetails()
        is_mem, tip = _extract_badge_tooltip(self.item)
        if is_mem:
            self.chat.author.isChatSponsor = True
        self.chat.author.memberBadgeTooltip = tip


class _EnhancedMembershipRenderer(BaseRenderer):
    """完整解析新加入會員、會員續訂里程碑與等級升級，保留真實留言與等級名稱"""

    def settype(self):
        primary = _yt_runs_to_text(self.item.get("headerPrimaryText"))
        subtext = _yt_runs_to_text(self.item.get("headerSubtext"))
        combined = f"{primary} {subtext}".lower()
        if "upgrad" in combined or "升級" in combined:
            self.chat.type = "membershipUpgrade"
        elif primary and (_parse_member_months(primary) > 0 or "milestone" in combined or "已成為會員" in combined or "member for" in combined):
            self.chat.type = "membershipMilestone"
        else:
            self.chat.type = "newSponsor"

    def get_snippet(self):
        super().get_snippet()
        primary = _yt_runs_to_text(self.item.get("headerPrimaryText"))
        subtext = _yt_runs_to_text(self.item.get("headerSubtext"))
        self.chat.header = primary
        self.chat.subtext = subtext
        self.chat.member_tier = _extract_tier_name(primary, subtext)
        self.chat.milestone_months = max(1, _parse_member_months(primary) or _parse_member_months(subtext))
        if not self.chat.message:
            fallback = primary or subtext or "Welcome New Member!"
            self.chat.message = fallback
            self.chat.messageEx = [fallback]

    def get_authordetails(self):
        super().get_authordetails()
        self.chat.author.isChatSponsor = True
        _is_mem, tip = _extract_badge_tooltip(self.item)
        self.chat.author.memberBadgeTooltip = tip


class _GiftPurchaseRenderer(BaseRenderer):
    """修復原生 pytchat 遺漏：攔截 YouTube 贈送會員事件 (liveChatSponsorshipsGiftPurchaseAnnouncementRenderer)"""

    def settype(self):
        self.chat.type = "membershipGift"

    def get_snippet(self):
        self.chat.id = self.item.get("id", "")
        ts_usec = int(self.item.get("timestampUsec", 0) or 0)
        self.chat.timestamp = int(ts_usec / 1000)
        self.chat.elapsedTime = ""
        self.chat.datetime = self.get_datetime(ts_usec) if ts_usec else _now_ts()
        hdr = (self.item.get("header") or {}).get("liveChatSponsorshipsHeaderRenderer") or {}
        primary = _yt_runs_to_text(hdr.get("primaryText"))
        self.chat.header = primary
        self.chat.subtext = ""
        self.chat.message = primary or "Gifted memberships"
        self.chat.messageEx = [self.chat.message]
        m_cnt = re.search(r"(\d+)", primary)
        self.chat.gift_count = int(m_cnt.group(1)) if m_cnt else 1
        self.chat.amountValue = 0.0
        self.chat.amountString = ""
        self.chat.currency = ""
        self.chat.bgColor = 0

    def get_authordetails(self):
        hdr = (self.item.get("header") or {}).get("liveChatSponsorshipsHeaderRenderer") or {}
        self.chat.author.badgeUrl = ""
        self.chat.author.isVerified = False
        self.chat.author.isChatOwner = False
        self.chat.author.isChatSponsor = True
        self.chat.author.isChatModerator = False
        self.chat.author.type = "MEMBER"
        self.chat.author.channelId = self.item.get("authorExternalChannelId") or ""
        self.chat.author.channelUrl = f"http://www.youtube.com/channel/{self.chat.author.channelId}"
        self.chat.author.name = _yt_runs_to_text(hdr.get("authorName")) or "Viewer"
        thumbs = (hdr.get("authorPhoto") or {}).get("thumbnails") or []
        self.chat.author.imageUrl = thumbs[-1].get("url", "") if thumbs else ""
        _is_mem, tip = _extract_badge_tooltip(hdr)
        self.chat.author.memberBadgeTooltip = tip


class _GiftRedemptionRenderer(BaseRenderer):
    """攔截收到贈送會員的觀眾 (liveChatSponsorshipsGiftRedemptionAnnouncementRenderer)，自動標記為會員"""

    def settype(self):
        self.chat.type = "membershipGiftRedeem"

    def get_snippet(self):
        super().get_snippet()
        self.chat.header = _yt_runs_to_text(self.item.get("message"))
        self.chat.subtext = ""
        self.chat.member_tier = "贈送會員"
        self.chat.milestone_months = 1

    def get_authordetails(self):
        super().get_authordetails()
        self.chat.author.isChatSponsor = True
        _is_mem, tip = _extract_badge_tooltip(self.item)
        self.chat.author.memberBadgeTooltip = tip


class EnhancedChatProcessor(DefaultProcessor):
    """擴充版 pytchat Processor：完整支援所有 YouTube 會員、升級、贈訂與領訂事件"""

    def __init__(self):
        super().__init__()
        self.renderers["liveChatTextMessageRenderer"] = _EnhancedTextRenderer()
        self.renderers["liveChatMembershipItemRenderer"] = _EnhancedMembershipRenderer()
        self.renderers["liveChatSponsorshipsGiftPurchaseAnnouncementRenderer"] = _GiftPurchaseRenderer()
        self.renderers["liveChatSponsorshipsGiftRedemptionAnnouncementRenderer"] = _GiftRedemptionRenderer()


def _match_member_tier_price(member_tiers: dict, combined_text: str, base_price: int) -> Tuple[str, int]:
    """依最長等級名稱比對會員方案價格，回傳 (matched_tier_name, price_twd)"""
    if not member_tiers:
        return "", base_price
    low = (combined_text or "").lower()
    # 長名稱優先，避免短詞誤中
    for t_name, t_price in sorted(member_tiers.items(), key=lambda kv: len(str(kv[0])), reverse=True):
        if t_name and str(t_name).lower() in low:
            return str(t_name), int(t_price)
    return "", base_price


def _normalize_media_url(url: str) -> str:
    """修正部分 pytchat 貼圖網址可能重複前綴 (https:https://) 或缺少協定 (//...) 的問題"""
    u = (url or "").strip()
    if not u:
        return ""
    if u.startswith("https:https://"):
        return u[6:]
    if u.startswith("https:http://"):
        return u[6:]
    if u.startswith("//"):
        return "https:" + u
    return u


def _extract_rich_message(c: Any) -> str:
    """萃取 pytchat 訊息中的文字與頻道自訂／標準貼圖為 [[EMOJI:url|txt]] 並觸發背景快取下載"""
    msg_ex = getattr(c, "messageEx", None)
    if isinstance(msg_ex, list) and msg_ex:
        parts = []
        for seg in msg_ex:
            if isinstance(seg, dict) and seg.get("url"):
                e_url = _normalize_media_url(seg["url"])
                e_txt = seg.get("txt", "")
                if e_url:
                    get_local_emote_path(e_url)
                    parts.append(f"[[EMOJI:{e_url}|{e_txt}]]")
                elif e_txt:
                    parts.append(e_txt)
            elif isinstance(seg, str):
                parts.append(seg)
        return "".join(parts)
    return getattr(c, "message", "") or ""


# ===============================================
# YouTube 卡片共用解析函式 (Live & VOD 共用)
# ===============================================
def extract_youtube_card(c: Any, cfg: dict, member_tiers: dict, base_price: int, author: str, avatar_to_use: str) -> Optional[dict]:
    msg_id = getattr(c, "id", "")
    raw_type = (getattr(c, "type", "") or "").lower()

    raw_amount_str = (
        getattr(c, "amount_string", None)
        or getattr(c, "amountString", None)
        or getattr(c, "purchaseAmount", None)
        or getattr(c, "purchaseAmountText", None)
    )
    if not raw_amount_str and hasattr(c, "amountValue") and c.amountValue:
        raw_amount_str = str(c.amountValue)

    hidden_currency = str(getattr(c, "currency", "") or "").strip()

    if raw_amount_str:
        orig_amount_str = str(raw_amount_str).strip()
        msg = _extract_rich_message(c)
        # 支援 YouTube Super Sticker 超級貼圖抓取並嵌入瀑布流卡片
        sticker_url = _normalize_media_url(str(getattr(c, "sticker", "") or ""))
        if sticker_url:
            get_local_emote_path(sticker_url)
            sticker_tok = f"[[EMOJI:{sticker_url}|[貼圖]]]"
            msg = f"{msg} {sticker_tok}".strip() if msg else sticker_tok
        amt_str, twd_val = parse_and_format_amount(
            orig_amount_str,
            default_currency="TWD",
            currency_hint=hidden_currency,
            bare_dollar_currency="USD",
        )
        is_high = twd_val >= cfg.get("high_threshold", 1000)
        default_sc_tpl = "感謝 {name} 大額贊助 {amount}\n{msg}" if is_high else "感謝 {name} 贊助 {amount}\n{msg}"
        tpl = cfg.get("high_template" if is_high else "template", default_sc_tpl)
        return {
            "msg_id": msg_id,
            "title": "",
            "name": author,
            "text": _format_tpl(tpl, name=author, amount=amt_str, msg=msg),
            "avatar": avatar_to_use,
            "bg_path": _select_card_bg(cfg, is_high),
            "is_high_tier": is_high,
            "raw_amount_str": amt_str,
            "orig_amount_str": orig_amount_str,
            "raw_msg": msg,
            "event_type": "sc",
            "source": "YouTube",
            "est_twd": twd_val,
            "is_test": False,
        }

    # 1. 新加入會員 / 會員等級升級
    if "newsponsor" in raw_type or "membershipupgrade" in raw_type:
        is_upgrade = "upgrade" in raw_type
        msg = _extract_rich_message(c)
        plain_msg = getattr(c, "message", "") or ""
        header = getattr(c, "header", "") or ""
        subtext = getattr(c, "subtext", "") or ""
        tier_name = getattr(c, "member_tier", "") or ""
        combined_text = f"{tier_name} {header} {subtext} {plain_msg}"
        matched_tier, joined_tier_price = _match_member_tier_price(member_tiers, combined_text, base_price)
        final_tier = matched_tier or tier_name

        if is_upgrade:
            time_label = f"升級為「{final_tier}」會員" if final_tier else "會員等級升級"
        else:
            time_label = f"加入「{final_tier}」會員" if final_tier else "新加入會員"

        is_high = joined_tier_price >= cfg.get("high_threshold", 1000)
        tpl = cfg.get("milestone_template", "感謝 {name} {time}\n{msg}")
        return {
            "msg_id": msg_id,
            "title": "",
            "name": author,
            "text": _format_tpl(tpl, name=author, time_str=time_label, msg=msg),
            "avatar": avatar_to_use,
            "bg_path": _select_card_bg(cfg, is_high),
            "is_high_tier": is_high,
            "milestone_months": int(getattr(c, "milestone_months", 1) or 1),
            "member_tier": final_tier,
            "raw_time": time_label,
            "raw_amount_str": f"TWD {joined_tier_price}",
            "raw_msg": msg,
            "event_type": "milestone",
            "source": "YouTube",
            "est_twd": joined_tier_price,
            "is_test": False,
        }

    # 2. 會員續訂里程碑 (2 個月以上)
    if "milestone" in raw_type or (hasattr(c, "header") and "member" in raw_type and "gift" not in raw_type):
        msg = _extract_rich_message(c)
        plain_msg = getattr(c, "message", "") or ""
        header = getattr(c, "header", "") or ""
        subtext = getattr(c, "subtext", "") or ""
        tier_name = getattr(c, "member_tier", "") or ""
        months_val = int(getattr(c, "milestone_months", 0) or 0) or _parse_member_months(f"{header} {subtext} {plain_msg}") or 1

        combined_text = f"{tier_name} {header} {subtext} {plain_msg}"
        matched_tier, tier_price = _match_member_tier_price(member_tiers, combined_text, base_price)
        final_tier = matched_tier or tier_name

        tier_suffix = f" ({final_tier})" if final_tier else ""
        time_text = f"已成為會員 {months_val} 個月{tier_suffix}"
        is_high = tier_price >= cfg.get("high_threshold", 1000)
        tpl = cfg.get("milestone_template", "感謝 {name} {time}\n{msg}")
        return {
            "msg_id": msg_id,
            "title": "",
            "name": author,
            "text": _format_tpl(tpl, name=author, time_str=time_text, msg=msg),
            "avatar": avatar_to_use,
            "bg_path": _select_card_bg(cfg, is_high),
            "is_high_tier": is_high,
            "milestone_months": months_val,
            "member_tier": final_tier,
            "raw_time": time_text,
            "raw_amount_str": f"TWD {tier_price}",
            "raw_msg": msg,
            "event_type": "milestone",
            "source": "YouTube",
            "est_twd": tier_price,
            "is_test": False,
        }

    # 3. 贈送會員 (不包含「被贈送領取」以免重複計算金額)
    if ("gift" in raw_type or "sponsorship" in raw_type) and "redeem" not in raw_type:
        gift_count_val = int(getattr(c, "gift_count", 0) or 0)
        if gift_count_val <= 0:
            g_match = re.search(r"(\d+)", getattr(c, "header", "") or getattr(c, "message", "") or "")
            gift_count_val = int(g_match.group(1)) if g_match else 1
        gift_count = str(gift_count_val)
        est_val = gift_count_val * base_price
        is_high = est_val >= cfg.get("high_threshold", 1000)
        tpl = cfg.get("gift_template", "感謝 {name} 贈送 {amount} 份會員")
        return {
            "msg_id": msg_id,
            "title": "",
            "name": author,
            "text": _format_tpl(tpl, name=author, amount=gift_count),
            "avatar": avatar_to_use,
            "bg_path": _select_card_bg(cfg, is_high),
            "is_high_tier": is_high,
            "gift_count": gift_count,
            "raw_amount_str": f"贈送 {gift_count} 份會員",
            "event_type": "gift",
            "source": "YouTube",
            "est_twd": est_val,
            "is_test": False,
        }

    return None


# ===============================================
# YouTube Live 監聽器 (含 Incoming Raid 副線雷達)
# ===============================================
class ChatWorker(BaseWorker):
    sc_received = pyqtSignal(dict)
    status_changed = pyqtSignal(str, str)
    member_price_detected = pyqtSignal(dict)
    chat_message_received = pyqtSignal(dict)
    viewer_seen = pyqtSignal(dict)

    def __init__(
        self,
        raw_input: str,
        get_cfg_func: Callable[[], dict],
        get_member_tiers_func: Callable[[], dict],
        get_cookies_path_func: Optional[Callable[[], str]] = None,
    ):
        super().__init__()
        self.raw_input = raw_input
        self.get_cfg_func = get_cfg_func
        self.get_member_tiers_func = get_member_tiers_func
        self.get_cookies_path_func = get_cookies_path_func or (lambda: "")
        self.active_raid_vid: Optional[str] = None
        self._active_chat: Any = None

    def stop(self) -> None:
        super().stop()
        self.active_raid_vid = None
        chat = self._active_chat
        if chat is not None:
            try:
                chat.terminate()
            except Exception:
                pass

    def _raid_radar_loop(self, video_id: str) -> None:
        """副線雷達：專門攔截 YouTube 揪團降落橫幅 (Incoming Raid)"""
        session = get_http_session()
        try:
            r = session.get(f"https://www.youtube.com/live_chat?v={video_id}", timeout=10)
            api_m = re.search(r'"INNERTUBE_API_KEY":"([^"]+)"', r.text)
            cont_m = re.search(r'"continuation":"([^"]+)"', r.text)
            if not api_m or not cont_m:
                return
            api_key, continuation = api_m.group(1), cont_m.group(1)
            api_url = f"https://www.youtube.com/youtubei/v1/live_chat/get_live_chat?key={api_key}"

            while self.is_running and self.active_raid_vid == video_id and continuation:
                payload = {
                    "context": {
                        "client": {
                            "clientName": "WEB",
                            "clientVersion": "2.20240313.05.00",
                            "hl": "zh-TW",
                            "gl": "TW",
                        }
                    },
                    "continuation": continuation,
                }
                resp = session.post(api_url, json=payload, timeout=10)
                if resp.status_code != 200:
                    break
                data = resp.json()
                cont_contents = data.get("continuationContents", {}).get("liveChatContinuation", {})

                continuation = None
                sleep_ms = 3000
                for c in cont_contents.get("continuations", []):
                    for v in c.values():
                        if isinstance(v, dict) and "continuation" in v:
                            continuation = v["continuation"]
                            sleep_ms = max(2500, v.get("timeoutMs", 3000))
                            break
                    if continuation:
                        break

                for act in cont_contents.get("actions", []):
                    if "addBannerToLiveChatCommand" not in act:
                        continue
                    b_renderer = (
                        act["addBannerToLiveChatCommand"]
                        .get("bannerRenderer", {})
                        .get("liveChatBannerRenderer", {})
                    )
                    redirect = b_renderer.get("contents", {}).get("liveChatBannerRedirectRenderer", {})
                    if not redirect:
                        continue

                    action_id = b_renderer.get("actionId") or f"yt_raid_{int(time.time())}"
                    if not self.processed_ids.add_if_new(action_id):
                        continue

                    runs = redirect.get("bannerMessage", {}).get("runs", [])
                    full_msg = "".join(run.get("text", "") for run in runs)

                    btn_cmd = redirect.get("inlineActionButton", {}).get("buttonRenderer", {}).get("command", {})
                    outgoing_keywords = ("千萬別錯過", "一起收看", "Don't miss out", "Keep watching")
                    if "watchEndpoint" in btn_cmd or any(kw in full_msg for kw in outgoing_keywords):
                        continue

                    raider_name = clean_author_name(runs[1].get("text", "YouTube頻道")) if len(runs) > 1 else "YouTube 實況主"
                    thumbs = redirect.get("authorPhoto", {}).get("thumbnails", [])
                    avatar_url = thumbs[-1].get("url", "") if thumbs else ""
                    if "=s" in avatar_url:
                        avatar_url = re.sub(r'=s\d+[^"]*', "=s256-c-k-c0x00ffffff-no-rj", avatar_url)

                    cfg = self.get_cfg_func()
                    if (cfg.get("use_default_avatar", False) and cfg.get("default_avatar_path", "")) or not avatar_url:
                        avatar_url = cfg.get("default_avatar_path", "")

                    tpl = cfg.get("raid_template", "感謝 {name} 帶隊前來\n{msg}")
                    self.sc_received.emit(
                        {
                            "msg_id": action_id,
                            "title": "揪團降落",
                            "name": raider_name,
                            "text": _format_tpl(tpl, name=raider_name, msg=full_msg),
                            "avatar": avatar_url,
                            "bg_path": _select_card_bg(cfg, True),
                            "is_high_tier": True,
                            "raw_amount_str": "揪團降落",
                            "raw_msg": full_msg,
                            "event_type": "raid",
                            "source": "YouTube",
                            "est_twd": 0,
                            "timestamp": _now_ts(),
                            "is_test": False,
                        }
                    )

                if not self._safe_sleep(sleep_ms / 1000.0):
                    break
        except Exception:
            pass

    @staticmethod
    def _extract_rich_message(c: Any) -> str:
        return _extract_rich_message(c)

    def run(self):
        last_video_id = None
        while self.is_running:
            self.status_changed.emit("🟡 尋找頻道直播中...", "#c9b37d")
            video_id = resolve_youtube_target(self.raw_input)

            if not video_id or len(video_id) != 11:
                self.status_changed.emit("⚪ 現在沒有直播，15秒後重新偵測...", "#7d8ba8")
                if not self._safe_sleep(15):
                    break
                continue

            cookies_path = self.get_cookies_path_func()
            fetched_tiers = fetch_youtube_membership_tiers(self.raw_input, cookies_path=cookies_path)
            if fetched_tiers:
                self.member_price_detected.emit(fetched_tiers)

            self.status_changed.emit(f"🟡 嘗試連線 (ID: {video_id})...", "#c9b37d")
            chat = None
            try:
                # 每次連線建立獨立 httpx.Client，徹底避開 pytchat 全域共用 client 的鎖死與關閉 Bug
                chat = pytchat.create(
                    video_id=video_id,
                    interruptable=False,
                    processor=EnhancedChatProcessor(),
                    client=httpx.Client(http2=True, headers={"Accept-Language": "en-US,en;q=0.9"}),
                )
                self._active_chat = chat
                if not self._safe_sleep(1.0):
                    break
                if not chat.is_alive():
                    self.status_changed.emit("⚪ 現在沒有直播，15秒後重新偵測...", "#7d8ba8")
                    if not self._safe_sleep(15):
                        break
                    continue

                self.status_changed.emit(f"🟢 YouTube 監聽中 (ID: {video_id})", "#7eb898")
                last_video_id = video_id
                last_patrol_time = time.monotonic()

                self.active_raid_vid = video_id
                threading.Thread(target=self._raid_radar_loop, args=(video_id,), daemon=True).start()

                while self.is_running and chat.is_alive():
                    now_m = time.monotonic()
                    if now_m - last_patrol_time > 15:
                        last_patrol_time = now_m
                        new_vid = resolve_youtube_target(self.raw_input)
                        if new_vid and len(new_vid) == 11 and new_vid != last_video_id:
                            self.active_raid_vid = None
                            chat.terminate()
                            break

                    data = chat.get()
                    items = data.items if hasattr(data, "items") and data.items else []
                    if not items and hasattr(data, "sync_items"):
                        items = data.sync_items()

                    cfg = self.get_cfg_func()
                    member_tiers = self.get_member_tiers_func()
                    base_price = min(member_tiers.values()) if member_tiers else 75

                    for c in items:
                        if not self.is_running:
                            break
                        msg_id = getattr(c, "id", None)
                        if msg_id and not self.processed_ids.add_if_new(msg_id):
                            continue

                        author_obj = getattr(c, "author", None)
                        author = clean_author_name(getattr(author_obj, "name", "Viewer") if author_obj else "Viewer")
                        raw_avatar = getattr(author_obj, "imageUrl", "") if author_obj else ""
                        avatar_to_use = (
                            cfg.get("default_avatar_path", "")
                            if cfg.get("use_default_avatar", False)
                            else raw_avatar
                        )
                        yt_channel_id = getattr(author_obj, "channelId", "") if author_obj else ""
                        now_ts = _now_ts()

                        card = extract_youtube_card(c, cfg, member_tiers, base_price, author, avatar_to_use)
                        if card:
                            card["timestamp"] = now_ts
                            self.sc_received.emit(card)

                        # 若聊天室偵測到尚未記錄的會員等級名稱，自動學習加入清單（不覆蓋既有價格）
                        spotted_tier = (getattr(c, "member_tier", "") or (card.get("member_tier", "") if card else "")).strip()
                        if spotted_tier and spotted_tier not in ("贈送會員", "會員", "Member"):
                            known_low = {k.lower() for k in member_tiers.keys()}
                            if spotted_tier.lower() not in known_low:
                                learned = dict(member_tiers)
                                learned[spotted_tier] = base_price
                                self.member_price_detected.emit(learned)

                        if yt_channel_id:
                            raw_msg = self._extract_rich_message(c) or (card.get("raw_msg", "") if card else "")
                            raw_ctype = (getattr(c, "type", "") or "").lower()
                            badge_tip = getattr(author_obj, "memberBadgeTooltip", "") if author_obj else ""
                            is_member = bool(
                                (author_obj and getattr(author_obj, "isChatSponsor", False))
                                or raw_ctype in ("newsponsor", "membershipupgrade", "membershipmilestone", "membershipgiftredeem")
                                or (card and card.get("event_type") == "milestone")
                            )
                            mem_tier = spotted_tier or ("會員" if is_member else "")
                            mem_months = int(
                                (card.get("milestone_months", 0) if card else 0)
                                or getattr(c, "milestone_months", 0)
                                or _parse_member_months(badge_tip)
                                or (1 if is_member else 0)
                            )

                            is_don = False
                            ev_type = "chat"
                            amt_str = ""
                            est_twd = 0
                            if card:
                                ev_type = card.get("event_type", "sc")
                                est_twd = card.get("est_twd", 0)
                                is_don = ev_type in ("sc", "gift") or est_twd > 0
                                amt_str = card.get("raw_amount_str", "")
                                if ev_type == "gift":
                                    amt_str = f"贈送 {card.get('gift_count', 1)} 份會員"
                                elif ev_type == "milestone":
                                    amt_str = card.get("raw_time", "會員里程碑")
                            self.chat_message_received.emit(
                                {
                                    "platform": "YouTube",
                                    "viewer_id": yt_channel_id,
                                    "name": author,
                                    "avatar": raw_avatar,
                                    "timestamp": now_ts,
                                    "message": raw_msg,
                                    "is_donation": is_don,
                                    "event_type": ev_type,
                                    "amount_str": amt_str,
                                    "est_twd": est_twd,
                                    "is_member": is_member,
                                    "member_tier": mem_tier,
                                    "member_months": mem_months,
                                }
                            )

                    if not self._safe_sleep(0.4, step=0.1):
                        break
            except Exception as e:
                if self.is_running:
                    self.status_changed.emit(f"🔴 連線失敗，15秒後重試: {e}", "#c98590")
                    if not self._safe_sleep(15):
                        break
            finally:
                self.active_raid_vid = None
                if chat is not None:
                    try:
                        chat.terminate()
                    except Exception:
                        pass
                self._active_chat = None


# ===============================================
# VOD 補漏爬蟲 (高速直連 YouTube Replay API，不與直播監聽互鎖)
# ===============================================
class VODRecoveryWorker(BaseWorker):
    status_changed = pyqtSignal(str, str)
    finished = pyqtSignal(str, str, list, list)

    def __init__(
        self,
        video_id: str,
        get_cfg_func: Callable[[], dict],
        get_member_tiers_func: Callable[[], dict],
        include_chat: bool = True,
    ):
        super().__init__()
        self.video_id = video_id
        self.get_cfg_func = get_cfg_func
        self.get_member_tiers_func = get_member_tiers_func
        self.include_chat = bool(include_chat)
        self._session: Optional[requests.Session] = None

    def stop(self) -> None:
        super().stop()
        sess = self._session
        if sess is not None:
            try:
                sess.close()
            except Exception:
                pass

    @staticmethod
    def _find_live_chat_renderer(obj: Any) -> Optional[dict]:
        if isinstance(obj, dict):
            if "liveChatRenderer" in obj and isinstance(obj["liveChatRenderer"], dict):
                return obj["liveChatRenderer"]
            for v in obj.values():
                res = VODRecoveryWorker._find_live_chat_renderer(v)
                if res is not None:
                    return res
        elif isinstance(obj, list):
            for x in obj:
                res = VODRecoveryWorker._find_live_chat_renderer(x)
                if res is not None:
                    return res
        return None

    def run(self):
        if not self.video_id or len(self.video_id) != 11:
            self.status_changed.emit("🔴 無效的網址，無法補爬", "#c98590")
            self.finished.emit("", "", [], [])
            return

        self.status_changed.emit(f"🟡 VOD ({self.video_id}) 高速掃描中...", "#c9b37d")
        recovered_cards = []
        recovered_chats = []
        seen_msg_ids = set()
        video_title = fetch_youtube_video_title(self.video_id) or f"YouTube VOD ({self.video_id})"

        # 使用獨立 Session 與 en-US 語系（確保台幣固定回傳 NT$、美金固定 $，零幣別歧義且絕不和直播監聽互卡）
        session = requests.Session()
        session.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
                ),
                "Accept-Language": "en-US,en;q=0.9",
            }
        )
        self._session = session

        try:
            watch_resp = session.get(f"https://www.youtube.com/watch?v={self.video_id}", timeout=12)
            if watch_resp.status_code != 200:
                self.status_changed.emit(f"🔴 無法開啟影片頁面 (HTTP {watch_resp.status_code})", "#c98590")
                self.finished.emit(self.video_id, video_title, [], [])
                return

            # 排除尚未開播的待機室 / 週表預告室
            m_vd_up = re.search(
                r'"videoDetails"\s*:\s*\{[^}]*?"videoId"\s*:\s*"' + re.escape(self.video_id) + r'"[^}]*?\}',
                watch_resp.text,
            )
            if m_vd_up and '"isUpcoming":true' in m_vd_up.group(0):
                self.status_changed.emit("⚪ 此為尚未開播的待機室，已自動略過", "#7d8ba8")
                self.finished.emit(self.video_id, video_title, [], [])
                return

            api_m = re.search(r'"INNERTUBE_API_KEY":"([^"]+)"', watch_resp.text)
            cv_m = re.search(r'"INNERTUBE_CLIENT_VERSION":"([^"]+)"', watch_resp.text)
            init_m = re.search(r"var ytInitialData = (\{.*?\});</script>", watch_resp.text)

            if not (api_m and init_m):
                self.status_changed.emit("⚠️ 無法解析影片聊天室資訊", "#c9a679")
                self.finished.emit(self.video_id, video_title, [], [])
                return

            api_key = api_m.group(1)
            client_ver = cv_m.group(1) if cv_m else "2.20241101.00.00"
            init_data = json.loads(init_m.group(1))
            lcr = self._find_live_chat_renderer(init_data)

            cont = None
            if lcr:
                for c_obj in lcr.get("continuations", []):
                    for v in c_obj.values():
                        if isinstance(v, dict) and v.get("continuation"):
                            cont = v["continuation"]
                            break
                    if cont:
                        break

            if not cont:
                self.status_changed.emit(f"⚪ ({self.video_id}) 此影片無聊天室重播紀錄", "#7d8ba8")
                self.finished.emit(self.video_id, video_title, [], [])
                return

            api_url = f"https://www.youtube.com/youtubei/v1/live_chat/get_live_chat_replay?key={api_key}"
            processor = EnhancedChatProcessor()
            cfg = self.get_cfg_func()
            member_tiers = self.get_member_tiers_func()
            base_price = min(member_tiers.values()) if member_tiers else 75

            seen_conts = set()
            switched_to_all = False
            pages = 0
            total_msgs = 0

            while self.is_running and cont and cont not in seen_conts and pages < 2000:
                seen_conts.add(cont)
                resp = session.post(
                    api_url,
                    json={
                        "context": {
                            "client": {
                                "clientName": "WEB",
                                "clientVersion": client_ver,
                                "hl": "en",
                                "gl": "US",
                            }
                        },
                        "continuation": cont,
                    },
                    timeout=12,
                )
                if resp.status_code != 200:
                    break

                lcc = resp.json().get("continuationContents", {}).get("liveChatContinuation", {})

                # 第一頁先切換成「所有聊天訊息」(All Chat)，避免熱門聊天過濾掉任何 SC 或會員事件
                if not switched_to_all:
                    switched_to_all = True
                    sub_items = (
                        lcc.get("header", {})
                        .get("liveChatHeaderRenderer", {})
                        .get("viewSelector", {})
                        .get("sortFilterSubMenuRenderer", {})
                        .get("subMenuItems", [])
                    )
                    if len(sub_items) >= 2:
                        all_c = sub_items[1].get("continuation", {}).get("reloadContinuationData", {}).get("continuation")
                        if all_c and all_c not in seen_conts:
                            cont = all_c
                            continue

                pages += 1
                for act in lcc.get("actions", []):
                    if not self.is_running:
                        break
                    sub_acts = act.get("replayChatItemAction", {}).get("actions", [act])
                    for sa in sub_acts:
                        item = (sa.get("addChatItemAction") or {}).get("item")
                        if not item:
                            continue
                        c = processor._parse(item)
                        if not c:
                            continue
                        total_msgs += 1
                        mid = getattr(c, "id", "")
                        if mid and mid in seen_msg_ids:
                            continue
                        if mid:
                            seen_msg_ids.add(mid)

                        author_obj = getattr(c, "author", None)
                        author = clean_author_name(getattr(author_obj, "name", "Viewer") if author_obj else "Viewer")
                        raw_avatar = getattr(author_obj, "imageUrl", "") if author_obj else ""
                        avatar_to_use = (
                            cfg.get("default_avatar_path", "")
                            if cfg.get("use_default_avatar", False)
                            else raw_avatar
                        )
                        msg_ts = getattr(c, "datetime", _now_ts())
                        card = extract_youtube_card(c, cfg, member_tiers, base_price, author, avatar_to_use)
                        if card:
                            card["timestamp"] = msg_ts
                            recovered_cards.append(card)

                        # 若勾選同時寫入觀眾管理，順便收集該場所有聊天室留言與會員資訊
                        if self.include_chat and author_obj:
                            yt_cid = getattr(author_obj, "channelId", "") or ""
                            if yt_cid:
                                raw_msg = _extract_rich_message(c) or (card.get("raw_msg", "") if card else "")
                                raw_ctype = (getattr(c, "type", "") or "").lower()
                                badge_tip = getattr(author_obj, "memberBadgeTooltip", "") or ""
                                is_member = bool(
                                    getattr(author_obj, "isChatSponsor", False)
                                    or raw_ctype in ("newsponsor", "membershipupgrade", "membershipmilestone", "membershipgiftredeem")
                                    or (card and card.get("event_type") == "milestone")
                                )
                                spotted_tier = (getattr(c, "member_tier", "") or (card.get("member_tier", "") if card else "")).strip()
                                mem_tier = spotted_tier or ("會員" if is_member else "")
                                mem_months = int(
                                    (card.get("milestone_months", 0) if card else 0)
                                    or getattr(c, "milestone_months", 0)
                                    or _parse_member_months(badge_tip)
                                    or (1 if is_member else 0)
                                )
                                is_don = False
                                ev_type = "chat"
                                amt_str = ""
                                est_twd = 0
                                if card:
                                    ev_type = card.get("event_type", "sc")
                                    est_twd = int(card.get("est_twd", 0) or 0)
                                    is_don = ev_type in ("sc", "gift") or est_twd > 0
                                    amt_str = card.get("raw_amount_str", "")
                                    if ev_type == "gift":
                                        amt_str = f"贈送 {card.get('gift_count', 1)} 份會員"
                                    elif ev_type == "milestone":
                                        amt_str = card.get("raw_time", "會員里程碑")
                                recovered_chats.append(
                                    {
                                        "platform": "YouTube",
                                        "viewer_id": yt_cid,
                                        "name": author,
                                        "avatar": raw_avatar,
                                        "timestamp": msg_ts,
                                        "message": raw_msg,
                                        "is_donation": is_don,
                                        "event_type": ev_type,
                                        "amount_str": amt_str,
                                        "est_twd": est_twd,
                                        "is_member": is_member,
                                        "member_tier": mem_tier,
                                        "member_months": mem_months,
                                    }
                                )

                if pages % 8 == 0:
                    self.status_changed.emit(
                        f"🟡 VOD 掃描中 ({self.video_id})：已掃 {total_msgs:,} 則訊息 / 找到 {len(recovered_cards)} 筆贊助",
                        "#c9b37d",
                    )

                next_c = None
                for c_obj in lcc.get("continuations", []):
                    if "liveChatReplayContinuationData" in c_obj:
                        next_c = c_obj["liveChatReplayContinuationData"].get("continuation")
                        break
                cont = next_c
        except Exception as e:
            if self.is_running:
                self.status_changed.emit(f"🔴 掃描中斷: {e}", "#c98590")
        finally:
            try:
                session.close()
            except Exception:
                pass
            self._session = None

        self.finished.emit(self.video_id, video_title, recovered_cards, recovered_chats)


# ===============================================
# HiveBee 蜂巢贊助監聽器
# ===============================================
class HiveBeeWorker(BaseWorker):
    sc_received = pyqtSignal(dict)
    status_changed = pyqtSignal(str, str)

    def __init__(self, token: str, get_cfg_func: Callable[[], dict]):
        super().__init__()
        self.token = token
        self.get_cfg_func = get_cfg_func

    def run(self):
        self.status_changed.emit("🟡 Connecting HiveBee...", "#c9b37d")
        api_url = f"https://www.hivebee.com.tw/api/Widget/CardHaveTimeNew?token={self.token}"
        session = get_http_session()
        self.status_changed.emit("🟢 HiveBee Active", "#7eb898")

        while self.is_running:
            try:
                resp = session.get(api_url, timeout=5)
                if resp.status_code == 200:
                    try:
                        cards = resp.json().get("data", {}).get("new_cards", [])
                        cfg = self.get_cfg_func()
                        for item in cards:
                            if not self.is_running:
                                break
                            donate_id = str(item.get("id") or item.get("uuid") or item.get("order_id") or "")
                            if not donate_id:
                                donate_id = hashlib.md5(json.dumps(item, sort_keys=True).encode("utf-8")).hexdigest()

                            if not self.processed_ids.add_if_new(donate_id):
                                continue

                            author = clean_author_name(
                                item.get("name") or item.get("nickname") or item.get("userName") or "Viewer"
                            )
                            amt_str, twd_val = parse_and_format_amount(
                                str(item.get("amount") or item.get("price") or item.get("total") or 100)
                            )
                            msg = item.get("message") or item.get("msg") or item.get("content") or item.get("text") or ""

                            is_high = twd_val >= cfg.get("high_threshold", 1000)
                            default_tpl = cfg.get("template", "感謝{name}貢獻了{amount}!\n{msg}")
                            tpl = cfg.get("high_template", default_tpl) if is_high else cfg.get("hivebee_template", default_tpl)

                            self.sc_received.emit(
                                {
                                    "msg_id": donate_id,
                                    "title": "",
                                    "name": author,
                                    "text": _format_tpl(tpl, name=author, amount=amt_str, msg=msg),
                                    "avatar": cfg.get("default_avatar_path", ""),
                                    "bg_path": _select_card_bg(cfg, is_high),
                                    "is_high_tier": is_high,
                                    "raw_amount_str": amt_str,
                                    "raw_msg": msg,
                                    "event_type": "hivebee",
                                    "source": "HiveBee",
                                    "est_twd": twd_val,
                                    "timestamp": _now_ts(),
                                    "is_test": False,
                                }
                            )
                    except Exception:
                        pass
                elif resp.status_code in (401, 403, 404):
                    self.status_changed.emit("🔴 Invalid Token / URL", "#c98590")
                    break
            except Exception:
                pass
            if not self._safe_sleep(3.0):
                break


# ===============================================
# yt-dlp 頻道 VOD 掃描器
# ===============================================
class ChannelScanWorker(BaseWorker):
    status_changed = pyqtSignal(str, str)
    finished = pyqtSignal(list)

    def __init__(self, channel_url: str, max_results: int = 30):
        super().__init__()
        self.channel_url = channel_url
        self.max_results = max_results

    def run(self):
        self.status_changed.emit("🔍 正在解析頻道清單，請稍候...", "#c9b37d")
        ydl_opts = {
            "extract_flat": "in_playlist",
            "quiet": True,
            "playlistend": self.max_results,
            "skip_download": True,
        }
        results = []
        try:
            url = self.channel_url
            if (
                any(x in url for x in ["@", "/channel/", "/c/", "/user/"])
                and "/streams" not in url
                and "/videos" not in url
            ):
                url = url.rstrip("/") + "/streams"

            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=False)
                if info and "entries" in info:
                    for entry in info["entries"]:
                        if entry and entry.get("id"):
                            # 略過尚未開播的排程待機室 / 週表自由聊天室
                            live_st = str(entry.get("live_status") or "").lower()
                            if live_st == "is_upcoming":
                                continue
                            if entry.get("duration") is None and live_st not in ("is_live", "was_live", "post_live"):
                                continue
                            vid = entry["id"]
                            results.append(
                                {
                                    "id": vid,
                                    "title": entry.get("title") or vid,
                                    "thumb": f"https://img.youtube.com/vi/{vid}/mqdefault.jpg",
                                }
                            )
            self.status_changed.emit("✅ 頻道掃描完成！", "#7eb898")
        except Exception as e:
            self.status_changed.emit(f"🔴 掃描失敗: {e}", "#c98590")

        self.finished.emit(results)


# ===============================================
# Buy Me a Coffee (BMAC) 監聽器
# ===============================================
class BMACWorker(BaseWorker):
    status_changed = pyqtSignal(str, str)
    sc_received = pyqtSignal(dict)

    def __init__(self, token: str, get_profile_func: Callable[[], dict]):
        super().__init__()
        self.token = token.strip()
        self.get_profile = get_profile_func
        self.is_first_fetch = True

    def run(self):
        self.status_changed.emit("🟡 正在連線至 Buy Me a Coffee...", "#c9b37d")
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/json",
        }
        url = "https://developers.buymeacoffee.com/api/v1/supporters"
        session = get_http_session()

        while self.is_running:
            try:
                r = session.get(url, headers=headers, timeout=10)
                if r.status_code == 200:
                    data = r.json()
                    supporters = data.get("data")
                    if isinstance(supporters, list):
                        if self.is_first_fetch:
                            for item in supporters:
                                sid = item.get("support_id")
                                if sid:
                                    self.processed_ids.add_if_new(str(sid))
                            self.is_first_fetch = False
                            self.status_changed.emit("🟢 BMAC 監聽中 (等待新咖啡...)", "#7eb898")
                        else:
                            for item in reversed(supporters):
                                sid = item.get("support_id")
                                if sid and self.processed_ids.add_if_new(str(sid)):
                                    self.process_donation(item)
                    else:
                        self.status_changed.emit("🟢 BMAC 監聽中 (目前無紀錄)", "#7eb898")
                        self.is_first_fetch = False
                elif r.status_code == 401:
                    self.status_changed.emit("🔴 無效的 BMAC Token (驗證失敗)", "#c98590")
                    self.is_running = False
                    break
                else:
                    self.status_changed.emit(f"🟡 BMAC 回應異常 ({r.status_code})", "#c9a679")
            except Exception:
                self.status_changed.emit("🟡 BMAC 網路連線重試中...", "#c9a679")

            if not self._safe_sleep(10.0):
                break

    def process_donation(self, item: dict) -> None:
        cfg = self.get_profile()
        name = clean_author_name(item.get("supporter_name") or item.get("payer_name") or "Anonymous")
        msg = item.get("support_note") or ""
        coffees = int(item.get("support_coffees", 1))
        unit_price = float(item.get("support_coffee_price", 5.0))
        currency = item.get("currency", "USD")

        total_amt = coffees * unit_price
        amt_val_str = f"{int(total_amt)}" if total_amt.is_integer() else f"{total_amt:.2f}"
        raw_amt_str = f"{amt_val_str} {currency}"

        fmt_amt_str, est_twd = parse_and_format_amount(
            raw_amt_str,
            default_currency="USD",
            currency_hint=currency,
            bare_dollar_currency="USD",
        )
        if est_twd == 0:
            est_twd = int(round(total_amt * 32.2))

        is_high = est_twd >= cfg.get("high_threshold", 1000)
        if is_high:
            tpl = cfg.get("high_template", "感謝 {name} 大額贊助 {amount}\n{msg}")
            title = cfg.get("high_title", "特別感謝")
        else:
            default_tpl = cfg.get("template", "感謝 {name} 贊助 {amount}\n{msg}")
            tpl = cfg.get("bmac_template", default_tpl)
            title = ""

        self.sc_received.emit(
            {
                "msg_id": f"bmac_{item.get('support_id')}",
                "title": title,
                "name": name,
                "text": _format_tpl(tpl, name=name, amount=raw_amt_str, msg=msg),
                "avatar": cfg.get("default_avatar_path", ""),
                "bg_path": _select_card_bg(cfg, is_high),
                "is_high_tier": is_high,
                "raw_amount_str": raw_amt_str,
                "raw_msg": msg,
                "event_type": "bmac",
                "source": "BMAC",
                "est_twd": est_twd,
                "timestamp": _now_ts(),
                "is_test": False,
            }
        )


# ===============================================
# Twitch 免登入匿名監聽器 (IRC Socket 直連)
# ===============================================
class TwitchWorker(BaseWorker):
    sc_received = pyqtSignal(dict)
    status_changed = pyqtSignal(str, str)
    chat_message_received = pyqtSignal(dict)
    viewer_avatar_ready = pyqtSignal(str, str, str)

    def __init__(self, raw_input: str, get_cfg_func: Callable[[], dict]):
        super().__init__()
        self.raw_input = raw_input.strip()
        self.get_cfg_func = get_cfg_func
        self.avatar_cache = BoundedLRUCache(maxsize=500)
        self._fetching_lock = threading.Lock()
        self.fetching_avatars: set = set()
        self._active_sock: Optional[socket.socket] = None

    def stop(self) -> None:
        super().stop()
        sock = self._active_sock
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass

    @staticmethod
    def _extract_channel(text: str) -> str:
        text = text.strip().rstrip("/")
        m = re.search(r"twitch\.tv/([a-zA-Z0-9_]+)", text, re.I)
        if m:
            return m.group(1).lower()
        return re.sub(r"[^a-zA-Z0-9_]", "", text).lower()

    def _get_twitch_avatar(self, username: str, cfg: dict) -> str:
        if cfg.get("use_default_avatar", False) and cfg.get("default_avatar_path", ""):
            return cfg.get("default_avatar_path", "")
        if not username:
            return cfg.get("default_avatar_path", "")
        cached = self.avatar_cache.get(username)
        if cached:
            return cached
        try:
            r = get_http_session().get(f"https://decapi.me/twitch/avatar/{username}", timeout=3)
            if r.status_code == 200 and r.text.startswith("http"):
                url = r.text.strip()
                self.avatar_cache.set(username, url)
                return url
        except Exception:
            pass
        return cfg.get("default_avatar_path", "")

    def _ensure_twitch_avatar_async(self, username: str) -> None:
        if not username or self.avatar_cache.get(username):
            return
        with self._fetching_lock:
            if username in self.fetching_avatars:
                return
            self.fetching_avatars.add(username)

        def _task():
            try:
                r = get_http_session().get(f"https://decapi.me/twitch/avatar/{username}", timeout=4)
                if r.status_code == 200 and r.text.startswith("http"):
                    url = r.text.strip()
                    self.avatar_cache.set(username, url)
                    self.viewer_avatar_ready.emit("Twitch", username, url)
            except Exception:
                pass
            finally:
                with self._fetching_lock:
                    self.fetching_avatars.discard(username)

        threading.Thread(target=_task, daemon=True).start()

    @staticmethod
    def _unescape_irc_tag(val: str) -> str:
        return (
            val.replace("\\s", " ")
            .replace("\\:", ";")
            .replace("\\\\", "\\")
            .replace("\\r", "")
            .replace("\\n", "")
        )

    @staticmethod
    def _inject_twitch_emotes(msg_text: str, emotes_tag: str) -> str:
        """將 Twitch IRC 的 emotes 標籤轉換為 [[EMOJI:url|code]] 並觸發背景快取下載"""
        if not msg_text or not emotes_tag:
            return msg_text
        spans = []
        for entry in emotes_tag.split("/"):
            if ":" not in entry:
                continue
            emote_id, ranges_str = entry.split(":", 1)
            emote_id = emote_id.strip()
            if not emote_id:
                continue
            for rng in ranges_str.split(","):
                if "-" not in rng:
                    continue
                try:
                    s_str, e_str = rng.split("-", 1)
                    s_idx, e_idx = int(s_str), int(e_str)
                    if 0 <= s_idx <= e_idx < len(msg_text):
                        spans.append((s_idx, e_idx, emote_id))
                except ValueError:
                    continue
        if not spans:
            return msg_text
        spans.sort(key=lambda x: x[0])
        parts = []
        cursor = 0
        for s_idx, e_idx, emote_id in spans:
            if s_idx < cursor:
                continue
            if s_idx > cursor:
                parts.append(msg_text[cursor:s_idx])
            code = msg_text[s_idx : e_idx + 1]
            url = f"https://static-cdn.jtvnw.net/emoticons/v2/{emote_id}/default/dark/2.0"
            get_local_emote_path(url)
            parts.append(f"[[EMOJI:{url}|{code}]]")
            cursor = e_idx + 1
        if cursor < len(msg_text):
            parts.append(msg_text[cursor:])
        return "".join(parts)

    def run(self):
        channel = self._extract_channel(self.raw_input)
        if not channel:
            self.status_changed.emit("🔴 請輸入有效的 Twitch 頻道網址或 ID", "#c98590")
            return

        while self.is_running:
            self.status_changed.emit(f"🟡 正在連線至 Twitch ({channel})...", "#c9b37d")
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(15.0)
            self._active_sock = sock
            try:
                sock.connect(("irc.chat.twitch.tv", 6667))
                sock.sendall(b"CAP REQ :twitch.tv/tags twitch.tv/commands\r\n")
                anon_nick = f"justinfan{random.randint(10000, 99999)}"
                sock.sendall(f"NICK {anon_nick}\r\n".encode("utf-8"))
                sock.sendall(f"JOIN #{channel}\r\n".encode("utf-8"))

                self.status_changed.emit(f"🟢 Twitch 監聽中 (ID: {channel})", "#a491c9")
                buffer = ""

                while self.is_running:
                    try:
                        data = sock.recv(4096).decode("utf-8", errors="ignore")
                        if not data:
                            break
                        buffer += data
                        while "\r\n" in buffer:
                            line, buffer = buffer.split("\r\n", 1)
                            if line.startswith("PING"):
                                sock.sendall(b"PONG :tmi.twitch.tv\r\n")
                                continue
                            self._parse_irc_line(line)
                    except socket.timeout:
                        sock.sendall(b"PING :tmi.twitch.tv\r\n")
                        continue
            except Exception:
                if not self.is_running:
                    break
                self.status_changed.emit("🔴 Twitch 斷線，10秒後重連...", "#c98590")
                if not self._safe_sleep(10.0):
                    break
            finally:
                self._active_sock = None
                try:
                    sock.close()
                except Exception:
                    pass

    def _parse_irc_line(self, line: str) -> None:
        if not line.startswith("@"):
            return
        try:
            parts = line.split(" ", 3)
            if len(parts) < 3:
                return
            tags: Dict[str, str] = {}
            for kv in parts[0][1:].split(";"):
                if "=" in kv:
                    k, v = kv.split("=", 1)
                    tags[k] = self._unescape_irc_tag(v)

            msg_id = tags.get("id", "")
            if msg_id and not self.processed_ids.add_if_new(msg_id):
                return

            cmd = parts[2]
            raw_msg_text = parts[3].split(":", 1)[1] if len(parts) == 4 and ":" in parts[3] else ""
            msg_text = self._inject_twitch_emotes(raw_msg_text, tags.get("emotes", ""))

            prefix = parts[1]
            login_user = prefix.split("!")[0].lstrip(":") if "!" in prefix else tags.get("login", "")
            display_name = clean_author_name(tags.get("display-name") or login_user or "TwitchViewer")
            cfg = self.get_cfg_func()
            std_bg = _select_card_bg(cfg, False)
            default_tpl = cfg.get("template", "感謝 {name} 贊助 {amount}\n{msg}")
            now_ts = _now_ts()

            # 1. 小奇點 (Bits / Cheers)
            if cmd == "PRIVMSG" and "bits" in tags:
                bits_count = int(tags["bits"])
                est_twd = max(1, int(round(bits_count * 0.45)))
                amt_str = f"{bits_count} 小奇點"
                is_high = est_twd >= cfg.get("high_threshold", 1000)

                tpl = cfg.get("high_template", default_tpl) if is_high else cfg.get("twitch_template", default_tpl)
                avatar = self._get_twitch_avatar(login_user, cfg)

                self.sc_received.emit(
                    {
                        "msg_id": msg_id or f"tw_bits_{time.time()}",
                        "title": cfg.get("high_title", "特別感謝") if is_high else "",
                        "name": display_name,
                        "text": _format_tpl(tpl, name=display_name, amount=amt_str, msg=msg_text),
                        "avatar": avatar,
                        "bg_path": _select_card_bg(cfg, is_high),
                        "is_high_tier": is_high,
                        "raw_amount_str": amt_str,
                        "raw_msg": msg_text,
                        "event_type": "twitch_bits",
                        "source": "Twitch",
                        "est_twd": est_twd,
                        "timestamp": now_ts,
                        "is_test": False,
                    }
                )
                self.chat_message_received.emit(
                    {
                        "platform": "Twitch",
                        "viewer_id": login_user,
                        "name": display_name,
                        "avatar": self.avatar_cache.get(login_user, ""),
                        "timestamp": now_ts,
                        "message": msg_text,
                        "is_donation": True,
                        "event_type": "twitch_bits",
                        "amount_str": amt_str,
                        "est_twd": est_twd,
                    }
                )
                return

            # 1.5 一般 Twitch 聊天發言
            if cmd == "PRIVMSG" and "bits" not in tags:
                if login_user and not login_user.startswith("justinfan"):
                    self._ensure_twitch_avatar_async(login_user)
                    is_tw_sub = tags.get("subscriber") == "1"
                    self.chat_message_received.emit(
                        {
                            "platform": "Twitch",
                            "viewer_id": login_user,
                            "name": display_name,
                            "avatar": self.avatar_cache.get(login_user, ""),
                            "timestamp": now_ts,
                            "message": msg_text,
                            "is_donation": False,
                            "event_type": "chat",
                            "amount_str": "",
                            "est_twd": 0,
                            "is_member": is_tw_sub,
                            "member_tier": "Twitch 訂閱" if is_tw_sub else "",
                            "member_months": 1 if is_tw_sub else 0,
                        }
                    )
                return

            # 2. 訂閱 / 續訂 / 贈訂 / 降落 (USERNOTICE)
            if cmd == "USERNOTICE":
                notice_type = tags.get("msg-id", "")

                if notice_type in ("sub", "resub"):
                    months = int(tags.get("msg-param-cumulative-months") or tags.get("msg-param-months") or 1)
                    plan = tags.get("msg-param-sub-plan", "1000")
                    tier_price = 385 if plan == "3000" else (155 if plan == "2000" else 77)
                    time_text = f"已訂閱 {months} 個月" if months > 1 else "新加入訂閱"
                    tpl = cfg.get("twitch_sub_template", cfg.get("milestone_template", "感謝 {name} {time}\n{msg}"))
                    avatar = self._get_twitch_avatar(login_user, cfg)

                    self.sc_received.emit(
                        {
                            "msg_id": msg_id or f"tw_sub_{time.time()}",
                            "title": cfg.get("milestone_title", "會員續訂"),
                            "name": display_name,
                            "text": _format_tpl(tpl, name=display_name, time_str=time_text, msg=msg_text),
                            "avatar": avatar,
                            "bg_path": std_bg,
                            "is_high_tier": False,
                            "milestone_months": months,
                            "raw_time": time_text,
                            "raw_msg": msg_text,
                            "event_type": "milestone",
                            "source": "Twitch",
                            "est_twd": tier_price,
                            "timestamp": now_ts,
                            "is_test": False,
                        }
                    )
                    self.chat_message_received.emit(
                        {
                            "platform": "Twitch",
                            "viewer_id": login_user,
                            "name": display_name,
                            "avatar": self.avatar_cache.get(login_user, ""),
                            "timestamp": now_ts,
                            "message": msg_text,
                            "is_donation": True,
                            "event_type": "milestone",
                            "amount_str": f"訂閱 ({time_text})",
                            "est_twd": tier_price,
                            "is_member": True,
                            "member_tier": f"Twitch Tier {plan[0]}" if plan and plan[0].isdigit() else "Twitch 訂閱",
                            "member_months": months,
                        }
                    )

                elif notice_type in ("submysterygift", "subgift"):
                    if notice_type == "subgift" and tags.get("msg-param-origin-id"):
                        return
                    gift_count = int(tags.get("msg-param-mass-gift-count") or 1)
                    plan = tags.get("msg-param-sub-plan", "1000")
                    tier_price = 385 if plan == "3000" else (155 if plan == "2000" else 77)
                    tpl = cfg.get("twitch_gift_template", cfg.get("gift_template", "感謝 {name} 贈送 {amount} 份訂閱"))
                    avatar = self._get_twitch_avatar(login_user, cfg)

                    self.sc_received.emit(
                        {
                            "msg_id": msg_id or f"tw_gift_{time.time()}",
                            "title": cfg.get("gift_title", "贈送會員"),
                            "name": display_name,
                            "text": _format_tpl(tpl, name=display_name, amount=str(gift_count)),
                            "avatar": avatar,
                            "bg_path": std_bg,
                            "is_high_tier": False,
                            "gift_count": str(gift_count),
                            "event_type": "gift",
                            "source": "Twitch",
                            "est_twd": gift_count * tier_price,
                            "timestamp": now_ts,
                            "is_test": False,
                        }
                    )
                    self.chat_message_received.emit(
                        {
                            "platform": "Twitch",
                            "viewer_id": login_user,
                            "name": display_name,
                            "avatar": self.avatar_cache.get(login_user, ""),
                            "timestamp": now_ts,
                            "message": "",
                            "is_donation": True,
                            "event_type": "gift",
                            "amount_str": f"贈送 {gift_count} 份訂閱",
                            "est_twd": gift_count * tier_price,
                        }
                    )

                elif notice_type == "raid":
                    viewer_count = tags.get("msg-param-viewerCount", "1")
                    raider_name = clean_author_name(tags.get("msg-param-displayName") or display_name)
                    avatar = self._get_twitch_avatar(login_user, cfg)
                    raw_msg = f"帶著 {viewer_count} 位觀眾前來"
                    tpl = cfg.get("raid_template", "感謝 {name} 帶隊前來\n{msg}")

                    self.sc_received.emit(
                        {
                            "msg_id": msg_id or f"tw_raid_{time.time()}",
                            "title": "揪團降落",
                            "name": raider_name,
                            "text": _format_tpl(tpl, name=raider_name, msg=raw_msg),
                            "avatar": avatar,
                            "bg_path": _select_card_bg(cfg, True),
                            "is_high_tier": True,
                            "raw_amount_str": f"{viewer_count} 人降落",
                            "raw_msg": raw_msg,
                            "event_type": "raid",
                            "source": "Twitch",
                            "est_twd": 0,
                            "timestamp": now_ts,
                            "is_test": False,
                        }
                    )
        except Exception as e:
            print(f"[Twitch] IRC 解析錯誤: {e}")
