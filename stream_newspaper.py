"""
《實況日報》— 下播自動排版日系復古報紙頭版產生器 (YTSC Studio v1.0)：
- 整合本場聊天室發言、流行關鍵字排行、尖峰高能時刻、簽到頭香與里程碑、轉盤 SSR 歐皇、歌回歌單與 SC 讀者投書
- 提供 3 種藝廊紙感版面（和紙特刊／藝廊純白／深夜號外），支援挑選歷史場次或即時套用範例
- 一鍵複製圖片至剪貼簿或匯出高解析 900×1260 報紙頭版 PNG，適合分享至 X / Threads / Discord / YouTube 社群
"""
from collections import Counter
from datetime import datetime
import os
import re
from typing import Dict, List, Optional, Tuple

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QPainter,
    QPen,
    QPixmap,
)
from PyQt5.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from config import ICON_FILE
from icons import get_duotone_icon, get_duotone_pixmap
from preset_styles import resolve_bundled_default_font
from theme import (
    BORDER_SUBTLE,
    MAIN_STYLESHEET,
    PRIMARY_BTN_STYLE,
    SUCCESS_BTN_STYLE,
    TEXT_MUTED,
    TEXT_PRIMARY,
    make_card_frame,
)
from utils import format_display_name

# 報紙紙感配色方案
NEWSPAPER_EDITIONS: Dict[str, dict] = {
    "washi": {
        "label": "和紙特刊（復古米紙）",
        "paper": "#f4efe4",
        "paper_alt": "#ebe4d4",
        "ink": "#1c1b18",
        "sub": "#4f4b42",
        "muted": "#7d776b",
        "rule": "#2a2722",
        "rule_soft": "#bfb7a6",
        "stamp": "#9e3329",
        "accent": "#8f5b22",
    },
    "gallery": {
        "label": "藝廊純白（現代畫報）",
        "paper": "#f7f6f2",
        "paper_alt": "#eeece6",
        "ink": "#16171a",
        "sub": "#4a4d54",
        "muted": "#7a7c82",
        "rule": "#1f2126",
        "rule_soft": "#c8c5bd",
        "stamp": "#963b4b",
        "accent": "#34597d",
    },
    "midnight": {
        "label": "深夜號外（炭墨特版）",
        "paper": "#181a1f",
        "paper_alt": "#20232a",
        "ink": "#f2efe8",
        "sub": "#bab6ac",
        "muted": "#87837a",
        "rule": "#d9b566",
        "rule_soft": "#383c47",
        "stamp": "#d46a6a",
        "accent": "#d9b566",
    },
}

_STOPWORDS = frozenset({
    "的", "了", "是", "在", "我", "你", "他", "她", "它", "們", "就", "都", "也", "很", "不", "有",
    "這", "那", "嗎", "呢", "吧", "啊", "啦", "喔", "哦", "欸", "耶", "好", "來", "去", "說", "看",
    "要", "會", "能", "可以", "真的", "怎麼", "什麼", "沒有", "一個", "一下", "這樣", "那個",
    "the", "and", "for", "you", "are", "that", "this", "with", "have", "not", "but", "was", "www",
    "http", "https", "com", "youtube", "twitch", "emoji", "yt3", "ggpht", "googleusercontent",
    "w24", "h24", "w48", "h48", "png", "jpg", "webp", "gif",
})

_EMOTE_STRIP_RE = re.compile(r"\[\[EMOJI:[^\]]*\]\]|\[EMOJI[^\]]*\]|:[^:\s]{1,40}:|https?://\S+", re.IGNORECASE)
_HEADLINE_EMOJI_RE = re.compile(r"[\U00010000-\U0010ffff\u2600-\u27bf\ufe0f]+")
_TRAILING_TAG_RE = re.compile(r"(?:\s+#\S+)+$")
_WORD_RE = re.compile(r"[\u4e00-\u9fff]{2,4}|[a-zA-Z0-9]{2,12}|888+|666+|草+|笑死|安安|晚安|早安|好聽|可愛|神回|拍手|安可")


def _extract_buzzwords(messages: List[str], top_k: int = 5) -> List[Tuple[str, int]]:
    cnt: Counter = Counter()
    for raw in messages:
        clean = _EMOTE_STRIP_RE.sub(" ", str(raw or "")).strip()
        if not clean:
            continue
        # 先統計常見短語與高頻口頭禪
        for tok in _WORD_RE.findall(clean):
            low = tok.lower()
            if low in _STOPWORDS or len(low) < 1:
                continue
            # 合併連續 8888 / 草草草
            if set(low) == {"8"} and len(low) >= 3:
                norm = "888"
            elif set(low) == {"6"} and len(low) >= 3:
                norm = "666"
            elif set(low) == {"草"}:
                norm = "草"
            elif set(low) == {"w"} and len(low) >= 2:
                norm = "www"
            else:
                norm = tok
            cnt[norm] += 1
    return cnt.most_common(top_k)


def build_demo_newspaper_data() -> dict:
    """無直播紀錄時可一鍵預覽的豐富範例報紙資料。"""
    return {
        "paper_name": "實 況 日 報",
        "issue_no": "第 042 號",
        "date_str": datetime.now().strftime("%Y 年 %m 月 %d 日"),
        "weather": "爆笑雷陣雨 · 峰值 48 則/分",
        "headline": "今夜聊天室全體破防！神回歌回加碼安可三連發",
        "subhead": "觀眾狂刷「888」與「神回」洗版，幸運轉盤驚見連抽雙 SSR 歐皇奇蹟",
        "total_msgs": 1842,
        "unique_viewers": 146,
        "checkin_count": 68,
        "peak_bpm": 48,
        "peak_time": "21:42",
        "buzzwords": [
            ("888", 214),
            ("神回", 138),
            ("好聽", 112),
            ("草", 96),
            ("安可", 74),
        ],
        "highlights": [
            ("21:18", "開場即暴衝 · 聊天室熱度飆升（34 則/分）"),
            ("21:42", "爆笑雷陣雨峰值 · 單分鐘湧入 48 則留言"),
            ("22:15", "神回高潮 · 安可聲浪洗版不間斷"),
        ],
        "letters": [
            ("測試觀眾 A", "NT$ 1,500", "今天這首副歌直接唱進心裡，辛苦主播了，記得多喝溫水！"),
            ("測試觀眾 B", "NT$ 300", "本來準備要睡了結果聽到這首直接清醒，安可拜託！！"),
            ("測試觀眾 C", "聊天室金句", "這根本是 CD 吞下去現場版吧，耳朵懷孕了 888888"),
        ],
        "honors": [
            ("本場頭香簽到", "測試觀眾 A（連續簽到 14 場）"),
            ("新解鎖里程碑", "測試觀眾 B · 榮耀稱號「資深常客」"),
            ("轉盤歐洲人", "測試觀眾 D 抽中 ★ SSR 超級大獎"),
        ],
        "setlist": [
            ("01", "範例曲目一 — 測試歌手", "原 Key"),
            ("02", "範例曲目二 — 測試歌手", "+1 Key"),
            ("03", "範例曲目三 — 測試歌手", "原 Key"),
            ("04", "範例曲目四 — 測試歌手", "-1 Key"),
            ("05", "範例曲目五 — 測試歌手", "原 Key"),
        ],
        "top_chatters": [
            ("測試觀眾 A", 128),
            ("測試觀眾 B", 96),
            ("測試觀眾 C", 84),
            ("測試觀眾 D", 72),
            ("測試觀眾 E", 65),
        ],
    }


def collect_newspaper_data(main_app, session_id: str = "") -> dict:
    """從主程式資料庫與各互動引擎匯整本場／指定場次的《實況日報》真實內容。"""
    db = getattr(main_app, "audience_db", None)
    cur_sid = getattr(main_app, "current_session_id", "") or datetime.now().strftime("%Y-%m-%d")
    is_current_session = (not session_id) or (session_id == cur_sid)
    sid = session_id or cur_sid
    sess_title = getattr(main_app, "current_session_title", "") or "今夜實況特別號"
    sess_date = datetime.now().strftime("%Y 年 %m 月 %d 日")
    issue_num = 1

    rows = []
    if db is not None:
        try:
            all_sess = db.get_recent_sessions(365) or []
            total_sess = max(1, len(all_sess))
            issue_num = total_sess
            for idx_s, s in enumerate(all_sess):
                if s.get("session_id") == sid:
                    issue_num = max(1, total_sess - idx_s)
                    sess_title = s.get("title") or sess_title
                    st_raw = str(s.get("start_time") or "")[:10]
                    if len(st_raw) == 10:
                        y, m, d = st_raw.split("-")
                        sess_date = f"{y} 年 {int(m):02d} 月 {int(d):02d} 日"
                    break
            rows = db.get_session_messages(sid) if hasattr(db, "get_session_messages") else []
        except Exception:
            rows = []

    # 直接以 SQLite 補撈該場次聊天訊息（確保即使 AudienceDatabase 無此方法也能 100% 讀取）
    if not rows and db is not None and hasattr(db, "conn"):
        try:
            cur = db.conn.cursor()
            cur.execute(
                """
                SELECT m.timestamp, m.message, m.is_donation, m.amount_str, m.est_twd,
                       COALESCE(v.latest_name, m.viewer_key) AS latest_name
                FROM messages m
                LEFT JOIN viewers v ON m.viewer_key = v.viewer_key
                WHERE m.session_id = ?
                ORDER BY m.id ASC
                """,
                (sid,),
            )
            rows = [
                {
                    "timestamp": r[0] or "",
                    "message": r[1] or "",
                    "is_donation": bool(r[2]),
                    "amount_str": r[3] or "",
                    "est_twd": int(r[4] or 0),
                    "latest_name": str(r[5] or "觀眾"),
                }
                for r in cur.fetchall()
            ]
        except Exception:
            rows = []

    def _row_display_name(row: dict) -> str:
        raw = row.get("name") or row.get("latest_name") or row.get("viewer_name") or row.get("viewer_key") or "觀眾"
        return format_display_name(str(raw))

    total_msgs = len(rows)
    viewer_counts = Counter(_row_display_name(r) for r in rows)
    unique_viewers = len(viewer_counts)
    top_chatters = viewer_counts.most_common(5)

    # 計算每分鐘發言峰值
    min_buckets: Counter = Counter()
    all_texts: List[str] = []
    don_letters: List[Tuple[str, str, str, int]] = []
    quote_candidates: List[Tuple[str, str]] = []

    for r in rows:
        disp = _row_display_name(r)
        ts = str(r.get("timestamp") or "")
        hhmm = ts[11:16] if len(ts) >= 16 else ""
        if hhmm:
            min_buckets[hhmm] += 1
        msg = _EMOTE_STRIP_RE.sub("", str(r.get("message") or "")).strip()
        if msg:
            all_texts.append(msg)
            if r.get("is_donation") or int(r.get("est_twd", 0) or 0) > 0:
                amt = r.get("amount_str") or f"NT$ {int(r.get('est_twd', 0)):,}"
                don_letters.append((disp, amt, msg, int(r.get("est_twd", 0) or 0)))
            elif 8 <= len(msg) <= 46:
                quote_candidates.append((disp, msg))

    peak_time, peak_bpm = ("--:--", 0)
    if min_buckets:
        peak_time, peak_bpm = min_buckets.most_common(1)[0]

    buzzwords = _extract_buzzwords(all_texts, top_k=5)

    # 情緒高能時刻（本場優先取 VibeSeismographEngine 的紀錄，歷史場次取每分鐘峰值前 3）
    highlights: List[Tuple[str, str]] = []
    vibe_eng = getattr(main_app, "vibe_engine", None) if is_current_session else None
    weather_txt = "微風晴朗 · 溫馨閒聊"
    if vibe_eng is not None:
        try:
            weather_txt = f"{vibe_eng.current_weather_name} · 峰值 {max(peak_bpm, int(vibe_eng.peak_rate_per_min))} 則/分"
            for bm in list(vibe_eng.bookmarks)[:3]:
                highlights.append((str(bm.get("clock_str") or bm.get("vod_str") or ""), str(bm.get("label") or "")))
        except Exception:
            pass
    if not highlights and min_buckets:
        for hhmm, cnt in min_buckets.most_common(3):
            highlights.append((hhmm, f"聊天室熱度高峰 · 單分鐘湧入 {cnt} 則發言"))
    if peak_bpm >= 35 and "微風晴朗" in weather_txt:
        weather_txt = f"爆笑雷陣雨 · 峰值 {peak_bpm} 則/分"
    elif peak_bpm >= 15 and "微風晴朗" in weather_txt:
        weather_txt = f"熱絡晴空 · 峰值 {peak_bpm} 則/分"

    # 讀者來信（優先高金額 SC，不足則由聊天室金句補齊至 3 則）
    don_letters.sort(key=lambda x: x[3], reverse=True)
    letters: List[Tuple[str, str, str]] = [(n, a, m) for n, a, m, _ in don_letters[:3]]
    if len(letters) < 3 and quote_candidates:
        step = max(1, len(quote_candidates) // max(1, 3 - len(letters)))
        for idx in range(0, len(quote_candidates), step):
            if len(letters) >= 3:
                break
            nm, qt = quote_candidates[idx]
            letters.append((nm, "聊天室金句", qt))

    # 榮譽榜（簽到頭香 + 轉盤 SSR + 本場最熱絡讀者）
    honors: List[Tuple[str, str]] = []
    chk_count = 0
    if is_current_session:
        chk_eng = getattr(main_app, "checkin_engine", None)
        if chk_eng is not None:
            try:
                sess_rows = chk_eng.get_session_list()
                chk_count = len(sess_rows)
                if sess_rows:
                    first = sess_rows[0]
                    honors.append(("本場頭香簽到", f"{first.get('display_name', '')}（連續 {first.get('streak', 1)} 場）"))
            except Exception:
                pass
    elif db is not None and hasattr(db, "get_session_checkins"):
        try:
            sess_rows = db.get_session_checkins(sid) or []
            chk_count = len(sess_rows)
            if sess_rows:
                first = sess_rows[0]
                fn = format_display_name(str(first.get("display_name") or first.get("latest_name") or "觀眾"))
                honors.append(("本場頭香簽到", f"{fn}（連續 {first.get('streak', 1)} 場）"))
        except Exception:
            pass
    if chk_count == 0 and unique_viewers > 0:
        chk_count = unique_viewers

    if is_current_session:
        wh_eng = getattr(main_app, "wheel_engine", None)
        if wh_eng is not None:
            try:
                for rec in list(wh_eng.history):
                    for r in rec.get("results") or []:
                        if r.get("is_rare") or r.get("tier") == "SSR":
                            who = rec.get("trigger_by") or "本場幸運得主"
                            honors.append(("轉盤 SSR 歐皇", f"{who} 抽中 ★ {r.get('name', '')}"))
                            break
                    if len(honors) >= 2:
                        break
            except Exception:
                pass

    if top_chatters:
        honors.append(("最熱絡讀者", f"{top_chatters[0][0]}（貢獻 {top_chatters[0][1]} 則發言）"))
    if len(honors) < 3 and len(top_chatters) >= 2:
        honors.append(("人氣陪伴讀者", f"{top_chatters[1][0]}（貢獻 {top_chatters[1][1]} 則發言）"))
    if len(honors) < 3 and don_letters:
        honors.append(("頭號贊助讀者", f"{don_letters[0][0]}（{don_letters[0][1]}）"))

    # 歌回歌單（若有）
    setlist: List[Tuple[str, str, str]] = []
    kp = (getattr(main_app, "page_karaoke", None) or getattr(main_app, "karaoke_page", None)) if is_current_session else None
    if kp is not None and hasattr(kp, "session_setlist"):
        try:
            for i, item in enumerate(list(kp.session_setlist)[:8], 1):
                t = str(item.get("title") or "")
                a = str(item.get("artist") or "")
                pitch = int(item.get("pitch", 0) or 0)
                k_str = f"{pitch:+d} Key" if pitch != 0 else "原 Key"
                setlist.append((f"{i:02d}", f"{t} — {a}" if a else t, k_str))
        except Exception:
            pass

    # 自動生成頭版主標與副標（清除直播標題尾端 hashtag 與易破字彩色 emoji）
    top_bw = buzzwords[0][0] if buzzwords else ""
    clean_title = _HEADLINE_EMOJI_RE.sub("", str(sess_title or "")).strip()
    clean_title = _TRAILING_TAG_RE.sub("", clean_title).strip() or "今夜實況特別報導"
    headline = clean_title if len(clean_title) <= 28 else clean_title[:27] + "…"
    sub_parts = []
    if total_msgs > 0:
        sub_parts.append(f"全場共累積 {total_msgs:,} 則熱烈發言")
    if top_bw:
        sub_parts.append(f"流行語「{top_bw}」強勢洗版 {buzzwords[0][1]} 次")
    if setlist:
        sub_parts.append(f"獻唱 {len(setlist)} 首精選曲目")
    subhead = "，".join(sub_parts) if sub_parts else "感謝今晚每一位走進直播間陪伴的觀眾與讀者"

    return {
        "paper_name": "實 況 日 報",
        "issue_no": f"第 {issue_num:03d} 號",
        "date_str": sess_date,
        "weather": weather_txt,
        "headline": headline,
        "subhead": subhead,
        "total_msgs": total_msgs,
        "unique_viewers": unique_viewers,
        "checkin_count": chk_count,
        "peak_bpm": peak_bpm,
        "peak_time": peak_time,
        "buzzwords": buzzwords,
        "highlights": highlights,
        "letters": letters,
        "honors": honors,
        "setlist": setlist,
        "top_chatters": top_chatters,
    }


def render_newspaper_pixmap(data: dict, edition_key: str = "washi", font_family: str = "") -> QPixmap:
    """繪製高解析 900×1260 日系藝廊報紙頭版（2x 銳利排版，無任何外部素材相依）。"""
    ed = NEWSPAPER_EDITIONS.get(edition_key, NEWSPAPER_EDITIONS["washi"])
    fam = font_family or resolve_bundled_default_font()

    W, H = 900, 1260
    pix = QPixmap(W, H)
    pix.fill(QColor(ed["paper"]))

    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)

    ink = QColor(ed["ink"])
    sub = QColor(ed["sub"])
    mut = QColor(ed["muted"])
    rule = QColor(ed["rule"])
    rule_soft = QColor(ed["rule_soft"])
    stamp = QColor(ed["stamp"])
    accent = QColor(ed["accent"])
    paper_alt = QColor(ed["paper_alt"])

    def _f(pt: int, bold: bool = False) -> QFont:
        f = QFont(fam, pt)
        f.setBold(bold)
        return f

    # 1. 外圍印刷雙線邊框（報紙版心 40px 留白）
    margin = 40.0
    inner = QRectF(margin, margin, W - margin * 2, H - margin * 2)
    p.setPen(QPen(rule, 2.2))
    p.setBrush(Qt.NoBrush)
    p.drawRect(inner)
    p.setPen(QPen(rule_soft, 1.0))
    p.drawRect(inner.adjusted(5.0, 5.0, -5.0, -5.0))

    lx = inner.x() + 26.0
    rx = inner.right() - 26.0
    cw = rx - lx
    y = inner.y() + 22.0

    # 2. 報頭資訊條（日期 / 刊號 / 現場氣象）
    p.setFont(_f(10, bold=False))
    p.setPen(mut)
    p.drawText(QRectF(lx, y, cw * 0.45, 22.0), Qt.AlignLeft | Qt.AlignVCenter, f"{data.get('date_str', '')}  ·  {data.get('issue_no', '第 001 號')}")
    p.drawText(QRectF(lx + cw * 0.45, y, cw * 0.55, 22.0), Qt.AlignRight | Qt.AlignVCenter, f"現場氣象：{data.get('weather', '微風晴朗')}")
    y += 28.0
    p.setPen(QPen(rule, 1.2))
    p.drawLine(QPointF(lx, y), QPointF(rx, y))
    y += 14.0

    # 3. 報紙主刊頭（《 實 況 日 報 》＋ 紅色朱印方章）
    paper_name = str(data.get("paper_name") or "實 況 日 報").strip()
    p.setFont(_f(42, bold=True))
    p.setPen(ink)
    p.drawText(QRectF(lx, y, cw, 68.0), Qt.AlignCenter, paper_name)

    # 左側微型發行耳報盒
    ear_l = QRectF(lx, y + 6.0, 148.0, 52.0)
    p.setPen(QPen(rule_soft, 1.0))
    p.setBrush(paper_alt)
    p.drawRect(ear_l)
    p.setFont(_f(7, bold=True))
    p.setPen(mut)
    p.drawText(ear_l.adjusted(6, 6, -6, -26), Qt.AlignCenter, "THE STREAMER DAILY")
    p.setFont(_f(10, bold=True))
    p.setPen(ink)
    p.drawText(ear_l.adjusted(6, 24, -6, -4), Qt.AlignCenter, "直播限定紀念版")

    # 右側朱紅方印章（特刊）
    seal_r = QRectF(rx - 54.0, y + 7.0, 52.0, 52.0)
    p.setPen(QPen(stamp, 2.0))
    p.setBrush(Qt.NoBrush)
    p.drawRect(seal_r)
    p.setPen(QPen(stamp, 0.9))
    p.drawRect(seal_r.adjusted(3.5, 3.5, -3.5, -3.5))
    p.setFont(_f(14, bold=True))
    p.setPen(stamp)
    p.drawText(seal_r, Qt.AlignCenter, "特刊")

    y += 76.0
    # 經典報紙粗細雙橫線
    p.setPen(QPen(rule, 3.0))
    p.drawLine(QPointF(lx, y), QPointF(rx, y))
    p.setPen(QPen(rule, 1.0))
    p.drawLine(QPointF(lx, y + 5.0), QPointF(rx, y + 5.0))
    y += 22.0

    # 4. 頭版大標與副標
    hl_txt = str(data.get("headline") or "今夜實況特別報導")
    hl_pt = 22 if len(hl_txt) > 18 else 26
    hl_font = _f(hl_pt, bold=True)
    p.setFont(hl_font)
    p.setPen(ink)
    hl_rect = QRectF(lx, y, cw, 64.0)
    p.drawText(hl_rect, Qt.AlignHCenter | Qt.AlignVCenter | Qt.TextWordWrap, hl_txt)
    y += 68.0

    sub_txt = str(data.get("subhead") or "")
    if sub_txt:
        p.setFont(_f(12, bold=False))
        p.setPen(sub)
        p.drawText(QRectF(lx + 16.0, y, cw - 32.0, 38.0), Qt.AlignHCenter | Qt.AlignVCenter | Qt.TextWordWrap, sub_txt)
        y += 44.0

    # 5. 四格核心數據報眉條
    kpi_h = 64.0
    kpi_rect = QRectF(lx, y, cw, kpi_h)
    p.setBrush(paper_alt)
    p.setPen(QPen(rule_soft, 1.0))
    p.drawRect(kpi_rect)
    kpis = [
        ("TOTAL MESSAGES", f"{int(data.get('total_msgs', 0)):,} 則"),
        ("UNIQUE VIEWERS", f"{int(data.get('unique_viewers', 0)):,} 位"),
        ("CHECK-INS", f"{int(data.get('checkin_count', 0)):,} 位"),
        ("PEAK VELOCITY", f"{int(data.get('peak_bpm', 0))} 則/分" if int(data.get("peak_bpm", 0)) > 0 else "—"),
    ]
    cell_w = cw / 4.0
    for i, (k_lbl, k_val) in enumerate(kpis):
        cx0 = lx + i * cell_w
        if i > 0:
            p.setPen(QPen(rule_soft, 1.0))
            p.drawLine(QPointF(cx0, y + 10.0), QPointF(cx0, y + kpi_h - 10.0))
        p.setFont(_f(8, bold=True))
        p.setPen(mut)
        p.drawText(QRectF(cx0, y + 9.0, cell_w, 16.0), Qt.AlignCenter, k_lbl)
        p.setFont(_f(16, bold=True))
        p.setPen(accent if i == 3 else ink)
        p.drawText(QRectF(cx0, y + 26.0, cell_w, 30.0), Qt.AlignCenter, k_val)

    y += kpi_h + 24.0

    # 6. 雙欄報紙主文區（左欄 58% 主報導與讀者來信｜右欄 39% 榮譽榜與歌單／活耀榜）
    col_gap = 24.0
    left_w = cw * 0.58
    right_x = lx + left_w + col_gap
    right_w = rx - right_x
    body_bottom = inner.bottom() - 62.0

    # 中間垂直報紙分欄線
    mid_x = lx + left_w + col_gap * 0.5
    p.setPen(QPen(rule_soft, 1.0))
    p.drawLine(QPointF(mid_x, y), QPointF(mid_x, body_bottom))

    def _draw_section_header(x0: float, y0: float, width: float, tag: str, title: str) -> float:
        p.setPen(QPen(rule, 1.6))
        p.drawLine(QPointF(x0, y0), QPointF(x0 + width, y0))
        p.setFont(_f(8, bold=True))
        p.setPen(stamp)
        p.drawText(QRectF(x0, y0 + 5.0, width, 15.0), Qt.AlignLeft | Qt.AlignVCenter, tag)
        p.setFont(_f(14, bold=True))
        p.setPen(ink)
        p.drawText(QRectF(x0, y0 + 20.0, width, 26.0), Qt.AlignLeft | Qt.AlignVCenter, title)
        p.setPen(QPen(rule_soft, 0.9))
        p.drawLine(QPointF(x0, y0 + 49.0), QPointF(x0 + width, y0 + 49.0))
        return y0 + 58.0

    # === 左欄 A：今夜流行語排行 ===
    ly = _draw_section_header(lx, y, left_w, "TRENDING KEYWORDS", "今夜聊天室流行語排行")
    buzzwords = data.get("buzzwords") or []
    if buzzwords:
        max_cnt = max(1, max(c for _, c in buzzwords))
        for idx, (word, cnt) in enumerate(buzzwords[:5], 1):
            p.setFont(_f(11, bold=True))
            p.setPen(stamp if idx == 1 else mut)
            p.drawText(QRectF(lx, ly, 26.0, 24.0), Qt.AlignLeft | Qt.AlignVCenter, f"{idx:02d}")
            p.setPen(ink)
            p.drawText(QRectF(lx + 28.0, ly, 120.0, 24.0), Qt.AlignLeft | Qt.AlignVCenter, str(word))

            bar_x = lx + 152.0
            bar_max_w = max(60.0, left_w - 220.0)
            bar_w = max(8.0, bar_max_w * (cnt / float(max_cnt)))
            p.setPen(Qt.NoPen)
            p.setBrush(paper_alt)
            p.drawRect(QRectF(bar_x, ly + 8.0, bar_max_w, 8.0))
            p.setBrush(stamp if idx == 1 else accent)
            p.drawRect(QRectF(bar_x, ly + 8.0, bar_w, 8.0))

            p.setFont(_f(10, bold=True))
            p.setPen(sub)
            p.drawText(QRectF(lx + left_w - 64.0, ly, 64.0, 24.0), Qt.AlignRight | Qt.AlignVCenter, f"{cnt} 次")
            ly += 30.0
    else:
        p.setFont(_f(11))
        p.setPen(mut)
        p.drawText(QRectF(lx, ly, left_w, 28.0), Qt.AlignLeft | Qt.AlignVCenter, "本場尚無足夠發言統計流行語（可點「載入範例」預覽版面）")
        ly += 34.0

    ly += 12.0

    # === 左欄 B：高能高潮時刻 ===
    highlights = data.get("highlights") or []
    ly = _draw_section_header(lx, ly, left_w, "HIGHLIGHT TIMESTAMPS", "本場高能時刻紀錄")
    if highlights:
        for t_str, desc in highlights[:3]:
            p.setFont(_f(10, bold=True))
            p.setPen(accent)
            p.drawText(QRectF(lx, ly, 64.0, 24.0), Qt.AlignLeft | Qt.AlignVCenter, f"[{t_str}]")
            p.setFont(_f(11, bold=False))
            p.setPen(ink)
            fm_h = QFontMetrics(_f(11))
            el = fm_h.elidedText(str(desc), Qt.ElideRight, int(left_w - 70.0))
            p.drawText(QRectF(lx + 68.0, ly, left_w - 68.0, 24.0), Qt.AlignLeft | Qt.AlignVCenter, el)
            ly += 28.0
    else:
        p.setFont(_f(11))
        p.setPen(mut)
        p.drawText(QRectF(lx, ly, left_w, 26.0), Qt.AlignLeft | Qt.AlignVCenter, "開播後將自動捕捉聊天室峰值高潮時刻")
        ly += 30.0

    ly += 14.0

    # === 左欄 C：讀者來信與金句精選 ===
    ly = _draw_section_header(lx, ly, left_w, "READERS' LETTERS & QUOTES", "讀者投書 · SC 與金句精選")
    letters = data.get("letters") or []
    if letters:
        for nm, badge, quote in letters[:3]:
            if ly + 74.0 > body_bottom:
                break
            q_box = QRectF(lx, ly, left_w, 68.0)
            p.setBrush(paper_alt)
            p.setPen(QPen(rule_soft, 0.9))
            p.drawRect(q_box)
            p.setPen(Qt.NoPen)
            p.setBrush(stamp if "NT$" in str(badge) or "$" in str(badge) else accent)
            p.drawRect(QRectF(lx, ly, 3.5, 68.0))

            p.setFont(_f(11, bold=False))
            p.setPen(ink)
            p.drawText(q_box.adjusted(14, 8, -12, -26), Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap, f"「{quote}」")

            p.setFont(_f(9, bold=True))
            p.setPen(mut)
            p.drawText(q_box.adjusted(14, 42, -12, -6), Qt.AlignRight | Qt.AlignVCenter, f"—— {nm}  ·  {badge}")
            ly += 76.0
    else:
        p.setFont(_f(11))
        p.setPen(mut)
        p.drawText(QRectF(lx, ly, left_w, 26.0), Qt.AlignLeft | Qt.AlignVCenter, "尚無本場 SC 或精選金句")

    # === 右欄 A：頭號讀者與歐皇榮譽榜 ===
    ry = _draw_section_header(right_x, y, right_w, "HONOR ROLL", "今夜榮譽榜")
    honors = data.get("honors") or []
    if honors:
        for h_tag, h_val in honors[:4]:
            box = QRectF(right_x, ry, right_w, 54.0)
            p.setBrush(paper_alt)
            p.setPen(QPen(rule_soft, 0.9))
            p.drawRect(box)
            p.setFont(_f(9, bold=True))
            p.setPen(stamp)
            p.drawText(box.adjusted(10, 6, -10, -30), Qt.AlignLeft | Qt.AlignVCenter, str(h_tag))
            p.setFont(_f(11, bold=True))
            p.setPen(ink)
            fm_v = QFontMetrics(_f(11, bold=True))
            p.drawText(box.adjusted(10, 24, -10, -6), Qt.AlignLeft | Qt.AlignVCenter, fm_v.elidedText(str(h_val), Qt.ElideRight, int(right_w - 20)))
            ry += 62.0
    else:
        p.setFont(_f(10))
        p.setPen(mut)
        p.drawText(QRectF(right_x, ry, right_w, 26.0), Qt.AlignLeft | Qt.AlignVCenter, "尚未產生簽到或抽獎紀錄")
        ry += 32.0

    ry += 14.0

    # === 右欄 B：今夜歌單專欄（若無歌單則顯示最熱絡讀者榜） ===
    setlist = data.get("setlist") or []
    top_chatters = data.get("top_chatters") or []
    if setlist:
        ry = _draw_section_header(right_x, ry, right_w, "TONIGHT'S SETLIST", "今夜歌回演出曲目")
        for num, song_lbl, key_lbl in setlist[:8]:
            if ry + 28.0 > body_bottom:
                break
            p.setFont(_f(10, bold=True))
            p.setPen(accent)
            p.drawText(QRectF(right_x, ry, 26.0, 24.0), Qt.AlignLeft | Qt.AlignVCenter, num)
            p.setFont(_f(10, bold=False))
            p.setPen(ink)
            fm_s = QFontMetrics(_f(10))
            p.drawText(QRectF(right_x + 26.0, ry, right_w - 78.0, 24.0), Qt.AlignLeft | Qt.AlignVCenter, fm_s.elidedText(song_lbl, Qt.ElideRight, int(right_w - 82.0)))
            p.setFont(_f(9, bold=True))
            p.setPen(mut)
            p.drawText(QRectF(right_x + right_w - 50.0, ry, 50.0, 24.0), Qt.AlignRight | Qt.AlignVCenter, key_lbl)
            p.setPen(QPen(rule_soft, 0.7, Qt.DotLine))
            p.drawLine(QPointF(right_x, ry + 26.0), QPointF(right_x + right_w, ry + 26.0))
            ry += 30.0
    else:
        ry = _draw_section_header(right_x, ry, right_w, "ACTIVE READERS", "本場最熱絡讀者")
        if top_chatters:
            for idx, (nm, cnt) in enumerate(top_chatters[:6], 1):
                if ry + 28.0 > body_bottom:
                    break
                p.setFont(_f(10, bold=True))
                p.setPen(stamp if idx == 1 else mut)
                p.drawText(QRectF(right_x, ry, 24.0, 24.0), Qt.AlignLeft | Qt.AlignVCenter, f"#{idx}")
                p.setFont(_f(11, bold=True if idx == 1 else False))
                p.setPen(ink)
                fm_n = QFontMetrics(_f(11, bold=(idx == 1)))
                p.drawText(QRectF(right_x + 26.0, ry, right_w - 92.0, 24.0), Qt.AlignLeft | Qt.AlignVCenter, fm_n.elidedText(str(nm), Qt.ElideRight, int(right_w - 96.0)))
                p.setFont(_f(10, bold=False))
                p.setPen(sub)
                p.drawText(QRectF(right_x + right_w - 64.0, ry, 64.0, 24.0), Qt.AlignRight | Qt.AlignVCenter, f"{cnt} 則")
                p.setPen(QPen(rule_soft, 0.7, Qt.DotLine))
                p.drawLine(QPointF(right_x, ry + 26.0), QPointF(right_x + right_w, ry + 26.0))
                ry += 30.0
        else:
            p.setFont(_f(10))
            p.setPen(mut)
            p.drawText(QRectF(right_x, ry, right_w, 26.0), Qt.AlignLeft | Qt.AlignVCenter, "尚無發言名單")

    # 7. 底部報紙版權頁尾
    foot_y = inner.bottom() - 44.0
    p.setPen(QPen(rule, 1.4))
    p.drawLine(QPointF(lx, foot_y), QPointF(rx, foot_y))
    p.setFont(_f(9, bold=False))
    p.setPen(mut)
    p.drawText(QRectF(lx, foot_y + 8.0, cw * 0.65, 22.0), Qt.AlignLeft | Qt.AlignVCenter, "YTSC STUDIO v1.0  ·  THE STREAMER DAILY EDITION")
    p.drawText(QRectF(lx + cw * 0.65, foot_y + 8.0, cw * 0.35, 22.0), Qt.AlignRight | Qt.AlignVCenter, "感謝每一位在場的觀眾")

    p.end()
    return pix


class StreamNewspaperDialog(QDialog):
    """《實況日報》預覽、自訂頭標與高解析輸出視窗。"""

    def __init__(self, main_app, session_id: str = "", parent=None):
        super().__init__(parent)
        self.main_app = main_app
        self._edition = "washi"
        self._data: dict = collect_newspaper_data(main_app, session_id=session_id)
        if self._data.get("total_msgs", 0) == 0 and not self._data.get("setlist"):
            self._data = build_demo_newspaper_data()
            self._is_demo = True
        else:
            self._is_demo = False
        self._rendered_pix: Optional[QPixmap] = None

        self.setWindowTitle("《實況日報》— 下播報紙頭版產生器")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.resize(980, 760)
        self.setMinimumSize(820, 620)
        self.setStyleSheet(MAIN_STYLESHEET)

        self._build_ui()
        self._sync_inputs_from_data()
        self._refresh_preview()

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(14)

        # === 左側：報紙編輯控制欄 ===
        left = QVBoxLayout()
        left.setSpacing(10)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        ico = QLabel()
        ico.setPixmap(get_duotone_pixmap("sparkle", 20, "amber"))
        t = QLabel("《實況日報》頭版編輯室")
        t.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {TEXT_PRIMARY};")
        hdr.addWidget(ico)
        hdr.addWidget(t)
        hdr.addStretch()
        left.addLayout(hdr)

        card = make_card_frame()
        cv = QVBoxLayout(card)
        cv.setContentsMargins(14, 12, 14, 12)
        cv.setSpacing(9)

        cv.addWidget(QLabel("資料來源場次："))
        self.cmb_session = QComboBox()
        self.cmb_session.setFixedHeight(30)
        self.cmb_session.addItem("本場即時資料", "")
        db = getattr(self.main_app, "audience_db", None)
        if db is not None:
            try:
                for s in (db.get_recent_sessions(20) or []):
                    sid = str(s.get("session_id") or "")
                    dt = str(s.get("start_time") or "")[:10]
                    st = str(s.get("title") or sid)[:26]
                    self.cmb_session.addItem(f"{dt} · {st}", sid)
            except Exception:
                pass
        self.cmb_session.currentIndexChanged.connect(self._on_session_changed)
        cv.addWidget(self.cmb_session)

        cv.addWidget(QLabel("報紙紙感版型："))
        self.cmb_edition = QComboBox()
        self.cmb_edition.setFixedHeight(30)
        for k, meta in NEWSPAPER_EDITIONS.items():
            self.cmb_edition.addItem(meta["label"], k)
        self.cmb_edition.currentIndexChanged.connect(self._on_edition_changed)
        cv.addWidget(self.cmb_edition)

        cv.addWidget(QLabel("報紙刊名："))
        self.ed_paper = QLineEdit()
        self.ed_paper.setFixedHeight(30)
        self.ed_paper.textChanged.connect(self._on_text_edited)
        cv.addWidget(self.ed_paper)

        cv.addWidget(QLabel("刊號："))
        self.ed_issue = QLineEdit()
        self.ed_issue.setFixedHeight(30)
        self.ed_issue.textChanged.connect(self._on_text_edited)
        cv.addWidget(self.ed_issue)

        cv.addWidget(QLabel("頭版大標："))
        self.ed_headline = QLineEdit()
        self.ed_headline.setFixedHeight(30)
        self.ed_headline.textChanged.connect(self._on_text_edited)
        cv.addWidget(self.ed_headline)

        cv.addWidget(QLabel("副標題："))
        self.ed_subhead = QLineEdit()
        self.ed_subhead.setFixedHeight(30)
        self.ed_subhead.textChanged.connect(self._on_text_edited)
        cv.addWidget(self.ed_subhead)

        btn_demo = QPushButton(" 載入範例頭版")
        btn_demo.setIcon(get_duotone_icon("sparkle", 14, "purple"))
        btn_demo.setFixedHeight(32)
        btn_demo.setCursor(Qt.PointingHandCursor)
        btn_demo.clicked.connect(self._load_demo)
        cv.addWidget(btn_demo)

        left.addWidget(card)
        left.addStretch()

        self.lbl_hint = QLabel("自動彙整本場聊天室流行語、高能峰值、簽到頭香、轉盤歐皇與歌單，一鍵存成高解析 900×1260 紀念圖。")
        self.lbl_hint.setWordWrap(True)
        self.lbl_hint.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
        left.addWidget(self.lbl_hint)

        btn_copy = QPushButton(" 複製報紙圖片至剪貼簿")
        btn_copy.setIcon(get_duotone_icon("copy", 15, "blue"))
        btn_copy.setFixedHeight(36)
        btn_copy.setCursor(Qt.PointingHandCursor)
        btn_copy.setStyleSheet(PRIMARY_BTN_STYLE)
        btn_copy.clicked.connect(self._copy_image)
        left.addWidget(btn_copy)

        btn_save = QPushButton(" 匯出高解析 PNG")
        btn_save.setIcon(get_duotone_icon("download", 15, "green"))
        btn_save.setFixedHeight(38)
        btn_save.setCursor(Qt.PointingHandCursor)
        btn_save.setStyleSheet(SUCCESS_BTN_STYLE)
        btn_save.clicked.connect(self._export_png)
        left.addWidget(btn_save)

        left_w = QWidget()
        left_w.setFixedWidth(300)
        left_w.setLayout(left)
        root.addWidget(left_w)

        # === 右側：即時報紙頭版預覽 ===
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet(f"QScrollArea {{ border: 1px solid {BORDER_SUBTLE}; background: transparent; }}")
        self.lbl_preview = QLabel()
        self.lbl_preview.setAlignment(Qt.AlignCenter)
        self.lbl_preview.setProperty("_ytsc_skip_theme", True)
        scroll.setWidget(self.lbl_preview)
        root.addWidget(scroll, 1)

    def _sync_inputs_from_data(self) -> None:
        self._syncing = True
        try:
            self.ed_paper.setText(str(self._data.get("paper_name") or "實 況 日 報"))
            self.ed_issue.setText(str(self._data.get("issue_no") or "第 001 號"))
            self.ed_headline.setText(str(self._data.get("headline") or ""))
            self.ed_subhead.setText(str(self._data.get("subhead") or ""))
        finally:
            self._syncing = False

    def _on_session_changed(self) -> None:
        sid = str(self.cmb_session.currentData() or "")
        self._data = collect_newspaper_data(self.main_app, session_id=sid)
        self._sync_inputs_from_data()
        self._refresh_preview()

    def _on_edition_changed(self) -> None:
        self._edition = str(self.cmb_edition.currentData() or "washi")
        self._refresh_preview()

    def _on_text_edited(self) -> None:
        if getattr(self, "_syncing", False):
            return
        self._data["paper_name"] = self.ed_paper.text().strip() or "實 況 日 報"
        self._data["issue_no"] = self.ed_issue.text().strip() or "第 001 號"
        self._data["headline"] = self.ed_headline.text().strip()
        self._data["subhead"] = self.ed_subhead.text().strip()
        self._refresh_preview()

    def _load_demo(self) -> None:
        self._data = build_demo_newspaper_data()
        self._sync_inputs_from_data()
        self._refresh_preview()

    def _refresh_preview(self) -> None:
        self._rendered_pix = render_newspaper_pixmap(self._data, edition_key=self._edition)
        scaled = self._rendered_pix.scaledToWidth(610, Qt.SmoothTransformation)
        self.lbl_preview.setPixmap(scaled)

    def _copy_image(self) -> None:
        if self._rendered_pix is None:
            return
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setPixmap(self._rendered_pix)
        if self.main_app and hasattr(self.main_app, "show_toast"):
            self.main_app.show_toast("已複製《實況日報》頭版圖片至剪貼簿")

    def _export_png(self) -> None:
        if self._rendered_pix is None:
            return
        default_name = f"實況日報_{datetime.now().strftime('%Y%m%d_%H%M')}.png"
        path, _ = QFileDialog.getSaveFileName(self, "匯出《實況日報》PNG", default_name, "PNG 圖片 (*.png)")
        if path:
            self._rendered_pix.save(path, "PNG")
            if self.main_app and hasattr(self.main_app, "show_toast"):
                self.main_app.show_toast(f"已匯出報紙頭版：{os.path.basename(path)}")
