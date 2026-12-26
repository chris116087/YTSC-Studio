"""
《實況日報》— 下播自動排版日系復古報紙頭版產生器 (YTSC Studio v1.0)：
- 整合頭版焦點寫真（自動帶入直播封面或自訂截圖＋報紙印刷濾鏡）、今夜洗版表情包 TOP 4、
  全場熱度折線圖（高能峰值標記）、觀眾圓形頭像榮譽榜與讀者投書、流行關鍵字與歌回歌單
- 提供 3 種藝廊紙感版面（和紙特刊／藝廊純白／深夜號外）與 3 種報紙圖片印刷風格（報紙柔印／復古網點／柔和原色）
- 一鍵複製圖片至剪貼簿或匯出高解析 900×1500 報紙頭版 PNG，適合分享至 X / Threads / Discord / YouTube 社群
"""
from collections import Counter
from datetime import datetime
import hashlib
import math
import os
import re
import threading
from typing import Dict, List, Optional, Tuple

import numpy as np
from PyQt5.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QImage,
    QPainter,
    QPainterPath,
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
from utils import EMOTE_CACHE_DIR, format_display_name, get_http_session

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
        "is_dark": False,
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
        "is_dark": False,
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
        "is_dark": True,
    },
}

# 圖片印刷風格（讓照片、貼圖與頭像自然融入報紙紙感）
PHOTO_STYLE_MODES: Dict[str, str] = {
    "editorial": "報紙柔印（低飽和融紙 · 推薦）",
    "halftone": "復古網點（黑白印刷寫真）",
    "soft": "柔和原色（畫報微調色）",
}

_STOPWORDS = frozenset({
    "的", "了", "是", "在", "我", "你", "他", "她", "它", "們", "就", "都", "也", "很", "不", "有",
    "這", "那", "嗎", "呢", "吧", "啊", "啦", "喔", "哦", "欸", "耶", "好", "來", "去", "說", "看",
    "要", "會", "能", "可以", "真的", "怎麼", "什麼", "沒有", "一個", "一下", "這樣", "那個",
    "the", "and", "for", "you", "are", "that", "this", "with", "have", "not", "but", "was", "www",
    "http", "https", "com", "youtube", "twitch", "emoji", "yt3", "ggpht", "googleusercontent",
    "w24", "h24", "w48", "h48", "png", "jpg", "webp", "gif",
})

_EMOTE_URL_RE = re.compile(r"\[\[EMOJI:(https?://[^\]|\s]+)(?:\|[^\]]*)?\]\]", re.IGNORECASE)
_EMOTE_STRIP_RE = re.compile(r"\[\[EMOJI:[^\]]*\]\]|\[EMOJI[^\]]*\]|:[^:\s]{1,40}:|https?://\S+", re.IGNORECASE)
_HEADLINE_EMOJI_RE = re.compile(r"[\U00010000-\U0010ffff\u2600-\u27bf\ufe0f]+")
_TRAILING_TAG_RE = re.compile(r"(?:\s+#\S+)+$")
_WORD_RE = re.compile(r"[\u4e00-\u9fff]{2,4}|[a-zA-Z0-9]{2,12}|888+|666+|草+|笑死|安安|晚安|早安|好聽|可愛|神回|拍手|安可")

_NEWSPAPER_MEDIA_DIR = os.path.join(EMOTE_CACHE_DIR, "newspaper_media")


def _extract_buzzwords(messages: List[str], top_k: int = 5) -> List[Tuple[str, int]]:
    cnt: Counter = Counter()
    for raw in messages:
        clean = _EMOTE_STRIP_RE.sub(" ", str(raw or "")).strip()
        if not clean:
            continue
        for tok in _WORD_RE.findall(clean):
            low = tok.lower()
            if low in _STOPWORDS or len(low) < 1:
                continue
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


def _hd_emote_url(url: str) -> str:
    """將 YouTube 24px 小貼圖網址升級為 96px 高畫質版（供報紙印刷清晰呈現）。"""
    if "=w24-h24" in url:
        return url.replace("=w24-h24", "=w96-h96")
    if "=w48-h48" in url:
        return url.replace("=w48-h48", "=w96-h96")
    return url


def _cached_media_path(url: str) -> Optional[str]:
    """檢查遠端圖片是否已有本地快取（優先取 96px 高清快取，次取 emotes_cache 既有快取）。"""
    if not url or not str(url).startswith(("http://", "https://")):
        return None
    hd_u = _hd_emote_url(url)
    for cand in ((hd_u, url) if hd_u != url else (url,)):
        h = hashlib.md5(cand.encode("utf-8")).hexdigest()
        p2 = os.path.join(_NEWSPAPER_MEDIA_DIR, f"{h}.img")
        if os.path.isfile(p2) and os.path.getsize(p2) > 64:
            return p2
        p1 = os.path.join(EMOTE_CACHE_DIR, f"{h}.png")
        if os.path.isfile(p1) and os.path.getsize(p1) > 64:
            return p1
    return None


def _download_media_to_cache(url: str) -> Optional[str]:
    """同步下載圖片至本地快取（僅供背景執行緒呼叫；貼圖自動優先抓 96px 高畫質）。"""
    if not url or not str(url).startswith(("http://", "https://")):
        return None
    dl_url = _hd_emote_url(url)
    h = hashlib.md5(dl_url.encode("utf-8")).hexdigest()
    dst = os.path.join(_NEWSPAPER_MEDIA_DIR, f"{h}.img")
    if os.path.isfile(dst) and os.path.getsize(dst) > 64:
        return dst
    try:
        os.makedirs(_NEWSPAPER_MEDIA_DIR, exist_ok=True)
        resp = get_http_session().get(dl_url, timeout=6)
        if (resp.status_code != 200 or not resp.content or len(resp.content) <= 64) and dl_url != url:
            resp = get_http_session().get(url, timeout=6)
        if resp.status_code == 200 and resp.content and len(resp.content) > 64:
            tmp = dst + ".tmp"
            with open(tmp, "wb") as f:
                f.write(resp.content)
            os.replace(tmp, dst)
            return dst
    except Exception:
        pass
    return _cached_media_path(url)


def _load_pixmap_source(src: str) -> Optional[QPixmap]:
    """從本地檔案路徑或已快取 URL 載入 QPixmap。"""
    if not src:
        return None
    path = src
    if src.startswith(("http://", "https://")):
        path = _cached_media_path(src) or ""
    if not path or not os.path.isfile(path):
        return None
    pm = QPixmap(path)
    return pm if not pm.isNull() else None


def _stylize_editorial_pixmap(
    pix: QPixmap,
    ed: dict,
    photo_style: str = "editorial",
    is_emote: bool = False,
) -> QPixmap:
    """
    將照片／頭像／貼圖套用報紙印刷色調，使其自然融入紙張質感：
    - editorial: 降低數位高飽和並融入當期紙色與油墨色階，加入極細微紙纖維顆粒
    - halftone : 經典復古單色印刷網點（45° 網屏），深夜版以柔金墨印刷呈現
    - soft     : 保留原色活力並微調對比與紙色融合度
    """
    if pix is None or pix.isNull():
        return pix

    img = pix.toImage().convertToFormat(QImage.Format_RGBA8888)
    w, h = img.width(), img.height()
    if w <= 0 or h <= 0:
        return pix

    ptr = img.bits()
    ptr.setsize(h * img.bytesPerLine())
    raw = np.frombuffer(ptr, dtype=np.uint8).reshape((h, img.bytesPerLine()))
    arr = raw[:, : w * 4].reshape((h, w, 4)).astype(np.float32)

    rgb = arr[:, :, :3]
    alpha = arr[:, :, 3:4]

    paper_c = QColor(ed["paper"])
    ink_c = QColor(ed["ink"])
    is_dark = bool(ed.get("is_dark", False))
    paper_rgb = np.array([paper_c.red(), paper_c.green(), paper_c.blue()], dtype=np.float32)
    ink_rgb = np.array([ink_c.red(), ink_c.green(), ink_c.blue()], dtype=np.float32)

    # 計算亮度（Rec. 709）
    luma = rgb[:, :, 0:1] * 0.2126 + rgb[:, :, 1:2] * 0.7152 + rgb[:, :, 2:3] * 0.0722

    if photo_style == "halftone":
        # 經典復古報紙網點（貼圖稍微保留原彩 25% 讓細節不糊）
        lum_n = np.clip((luma / 255.0 - 0.5) * 1.18 + 0.52, 0.0, 1.0)
        if not is_emote:
            yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
            # 45° 印刷網點（細膩 4px 節距）
            u = (xx + yy) * 0.785
            v = (xx - yy) * 0.785
            dots = (np.cos(u) * np.cos(v)) * 0.075
            lum_n = np.clip(lum_n + dots[:, :, None], 0.0, 1.0)
        if is_dark:
            # 深夜號外：炭底＋暖金白高光印刷
            dark_tone = np.array([28.0, 31.0, 38.0], dtype=np.float32)
            light_tone = np.array([232.0, 221.0, 196.0], dtype=np.float32)
            out_rgb = dark_tone * (1.0 - lum_n) + light_tone * lum_n
        else:
            # 和紙／藝廊：油墨暗部＋紙張高光
            out_rgb = ink_rgb * (1.0 - lum_n) + paper_rgb * lum_n
        if is_emote:
            out_rgb = out_rgb * 0.72 + rgb * 0.28

    elif photo_style == "soft":
        # 柔和原色：輕微降飽和＋微幅紙張濾色，保留鮮明度又不刺眼
        sat = 0.86 if not is_emote else 0.90
        out_rgb = luma * (1.0 - sat) + rgb * sat
        tint = 0.07 if not is_dark else 0.05
        out_rgb = out_rgb * (1.0 - tint) + paper_rgb * tint

    else:
        # editorial（預設報紙柔印）：低飽和油墨質感＋紙色調和＋細緻紙紋
        sat = 0.54 if not is_emote else 0.72
        desat = luma * (1.0 - sat) + rgb * sat
        if is_dark:
            # 深夜炭墨：微提對比＋柔金紙調
            desat = np.clip((desat - 128.0) * 1.06 + 122.0, 14.0, 242.0)
            tint_rgb = np.array([217.0, 194.0, 146.0], dtype=np.float32)
            out_rgb = desat * 0.88 + tint_rgb * 0.12
        else:
            # 和紙／純白：抬升死黑成油墨黑，高光融入紙張底色
            desat = np.clip((desat - 128.0) * 1.04 + 130.0, 24.0, 248.0)
            tint_w = 0.16 if not is_emote else 0.10
            out_rgb = desat * (1.0 - tint_w) + paper_rgb * tint_w

        # 加入輕微確定性紙張微顆粒（僅對照片／頭像，不影響小貼圖清晰度）
        if not is_emote and w >= 64 and h >= 64:
            yy, xx = np.mgrid[0:h, 0:w]
            grain = (((xx * 131 + yy * 353) ^ (xx * 17 + yy * 97)) & 31).astype(np.float32) - 15.5
            out_rgb = out_rgb + grain[:, :, None] * 0.30

    out = np.empty((h, w, 4), dtype=np.uint8)
    out[:, :, :3] = np.clip(out_rgb, 0.0, 255.0).astype(np.uint8)
    out[:, :, 3:4] = np.clip(alpha, 0.0, 255.0).astype(np.uint8)
    res_img = QImage(out.data, w, h, w * 4, QImage.Format_RGBA8888).copy()
    return QPixmap.fromImage(res_img)


def _draw_weather_glyph(p: QPainter, rect: QRectF, weather_txt: str, ink: QColor, accent: QColor) -> None:
    """在報頭氣象欄旁繪製極簡報紙線條氣象小插畫。"""
    p.save()
    cx, cy = rect.center().x(), rect.center().y()
    r = min(rect.width(), rect.height()) * 0.38
    w_str = str(weather_txt or "")
    p.setBrush(Qt.NoBrush)

    if any(k in w_str for k in ("雷", "雨", "暴", "震")):
        # 簡約線條雲朵＋閃電
        p.setPen(QPen(ink, 1.25))
        p.drawRoundedRect(QRectF(cx - r * 1.05, cy - r * 0.72, r * 2.1, r * 1.05), r * 0.5, r * 0.5)
        p.setPen(QPen(accent, 1.35))
        p.drawLine(QPointF(cx + 0.5, cy + r * 0.3), QPointF(cx - 2.0, cy + r * 0.95))
        p.drawLine(QPointF(cx - 2.0, cy + r * 0.95), QPointF(cx + 1.5, cy + r * 0.95))
        p.drawLine(QPointF(cx + 1.5, cy + r * 0.95), QPointF(cx - 0.8, cy + r * 1.55))
    elif any(k in w_str for k in ("夜", "月", "星", "晚", "歌")):
        # 彎月＋微星
        p.setPen(QPen(accent, 1.3))
        p.drawArc(QRectF(cx - r, cy - r, r * 2.0, r * 2.0), 40 * 16, 230 * 16)
        p.setPen(Qt.NoPen)
        p.setBrush(ink)
        p.drawEllipse(QPointF(cx + r * 0.55, cy - r * 0.45), 1.4, 1.4)
    else:
        # 晴朗太陽線稿
        p.setPen(QPen(accent, 1.25))
        p.drawEllipse(QPointF(cx, cy), r * 0.65, r * 0.65)
        for deg in range(0, 360, 45):
            rad = math.radians(deg)
            p.drawLine(
                QPointF(cx + math.cos(rad) * r * 0.95, cy + math.sin(rad) * r * 0.95),
                QPointF(cx + math.cos(rad) * r * 1.35, cy + math.sin(rad) * r * 1.35),
            )
    p.restore()


def _draw_demo_hero_illustration(p: QPainter, rect: QRectF, ed: dict) -> None:
    """無直播封面時的日系藝廊版畫風頭版插畫（與報紙紙色油墨完全一致）。"""
    p.save()
    p.setClipRect(rect)
    paper = QColor(ed["paper"])
    paper_alt = QColor(ed["paper_alt"])
    ink = QColor(ed["ink"])
    mut = QColor(ed["muted"])
    accent = QColor(ed["accent"])
    stamp = QColor(ed["stamp"])

    p.fillRect(rect, paper_alt)
    x0, y0, w, h = rect.x(), rect.y(), rect.width(), rect.height()

    # 細膩橫向版畫網線
    line_c = QColor(mut)
    line_c.setAlpha(28)
    p.setPen(QPen(line_c, 0.7))
    yy = y0 + 10.0
    while yy < y0 + h:
        p.drawLine(QPointF(x0, yy), QPointF(x0 + w, yy))
        yy += 8.0

    # 遠景柔光拱圓（舞台聚光燈感）
    glow_c = QColor(accent)
    glow_c.setAlpha(38)
    p.setPen(Qt.NoPen)
    p.setBrush(glow_c)
    p.drawEllipse(QPointF(x0 + w * 0.50, y0 + h * 0.56), h * 0.46, h * 0.46)

    # 簡約雙拱線與山丘輪廓
    arch_c = QColor(ink)
    arch_c.setAlpha(55)
    p.setPen(QPen(arch_c, 1.1))
    p.setBrush(Qt.NoBrush)
    p.drawArc(QRectF(x0 + w * 0.14, y0 + h * 0.14, w * 0.72, h * 1.15), 15 * 16, 150 * 16)

    hill = QPainterPath()
    hill.moveTo(x0, y0 + h)
    hill.lineTo(x0, y0 + h * 0.74)
    hill.cubicTo(
        x0 + w * 0.28, y0 + h * 0.62,
        x0 + w * 0.62, y0 + h * 0.84,
        x0 + w, y0 + h * 0.68,
    )
    hill.lineTo(x0 + w, y0 + h)
    hill.closeSubpath()
    hill_c = QColor(ink)
    hill_c.setAlpha(26)
    p.setPen(Qt.NoPen)
    p.setBrush(hill_c)
    p.drawPath(hill)

    # 中央復古麥克風線稿剪影
    mx, my = x0 + w * 0.50, y0 + h * 0.44
    p.setPen(QPen(ink, 1.8))
    p.setBrush(paper)
    p.drawRoundedRect(QRectF(mx - 14.0, my - 26.0, 28.0, 44.0), 14.0, 14.0)
    # 麥克風網格線
    p.setPen(QPen(mut, 1.0))
    for dy in (-14.0, -6.0, 2.0):
        p.drawLine(QPointF(mx - 10.0, my + dy), QPointF(mx + 10.0, my + dy))
    # 支架 U 弧與底座
    p.setPen(QPen(ink, 1.8))
    p.setBrush(Qt.NoBrush)
    p.drawArc(QRectF(mx - 22.0, my - 10.0, 44.0, 38.0), 180 * 16, 180 * 16)
    p.drawLine(QPointF(mx, my + 28.0), QPointF(mx, my + 46.0))
    p.drawLine(QPointF(mx - 18.0, my + 46.0), QPointF(mx + 18.0, my + 46.0))

    # 兩側聲波音符線條與星芒
    wave_c = QColor(stamp)
    wave_c.setAlpha(155)
    p.setPen(QPen(wave_c, 1.4))
    for side in (-1, 1):
        for r_idx, rad in enumerate((34.0, 48.0)):
            p.drawArc(
                QRectF(mx - rad, my - rad * 0.72, rad * 2.0, rad * 1.44),
                (-28 if side == 1 else 152) * 16,
                56 * 16,
            )

    # 點綴星塵
    p.setPen(Qt.NoPen)
    for sx, sy, sr, col in [
        (0.22, 0.28, 3.0, accent),
        (0.78, 0.25, 3.2, stamp),
        (0.28, 0.56, 2.2, mut),
        (0.74, 0.54, 2.4, accent),
    ]:
        p.setBrush(col)
        p.drawEllipse(QPointF(x0 + w * sx, y0 + h * sy), sr, sr)

    p.restore()


def _draw_demo_emote_stamp(p: QPainter, rect: QRectF, kind: str, ed: dict) -> None:
    """無外部貼圖時繪製報紙風格極簡印章小插畫（clap / star / note / heart）。"""
    p.save()
    cx, cy = rect.center().x(), rect.center().y()
    r = min(rect.width(), rect.height()) * 0.34
    ink = QColor(ed["ink"])
    accent = QColor(ed["accent"])
    stamp = QColor(ed["stamp"])

    p.setBrush(Qt.NoBrush)
    if kind == "star":
        # 四角閃耀星芒（神回）
        path = QPainterPath()
        pts = [
            (cx, cy - r * 1.15),
            (cx + r * 0.32, cy - r * 0.32),
            (cx + r * 1.15, cy),
            (cx + r * 0.32, cy + r * 0.32),
            (cx, cy + r * 1.15),
            (cx - r * 0.32, cy + r * 0.32),
            (cx - r * 1.15, cy),
            (cx - r * 0.32, cy - r * 0.32),
        ]
        path.moveTo(*pts[0])
        for px, py in pts[1:]:
            path.lineTo(px, py)
        path.closeSubpath()
        fill = QColor(accent)
        fill.setAlpha(60)
        p.setBrush(fill)
        p.setPen(QPen(accent, 1.6))
        p.drawPath(path)
    elif kind == "note":
        # 雙八分音符（好聽）
        p.setPen(QPen(ink, 1.8))
        p.drawLine(QPointF(cx - r * 0.35, cy + r * 0.45), QPointF(cx - r * 0.35, cy - r * 0.72))
        p.drawLine(QPointF(cx + r * 0.55, cy + r * 0.30), QPointF(cx + r * 0.55, cy - r * 0.85))
        p.drawLine(QPointF(cx - r * 0.35, cy - r * 0.72), QPointF(cx + r * 0.55, cy - r * 0.85))
        p.setBrush(ink)
        p.drawEllipse(QPointF(cx - r * 0.58, cy + r * 0.48), r * 0.28, r * 0.21)
        p.drawEllipse(QPointF(cx + r * 0.32, cy + r * 0.33), r * 0.28, r * 0.21)
    elif kind == "heart":
        # 報紙朱印愛心（感謝）
        path = QPainterPath()
        path.moveTo(cx, cy + r * 0.92)
        path.cubicTo(cx - r * 1.35, cy + r * 0.15, cx - r * 1.15, cy - r * 0.95, cx, cy - r * 0.25)
        path.cubicTo(cx + r * 1.15, cy - r * 0.95, cx + r * 1.35, cy + r * 0.15, cx, cy + r * 0.92)
        fill = QColor(stamp)
        fill.setAlpha(65)
        p.setBrush(fill)
        p.setPen(QPen(stamp, 1.6))
        p.drawPath(path)
    else:
        # 雙手拍手／火花（888）
        fill = QColor(stamp)
        fill.setAlpha(45)
        p.setBrush(fill)
        p.setPen(QPen(ink, 1.6))
        p.drawEllipse(QPointF(cx, cy + r * 0.1), r * 0.68, r * 0.68)
        p.setPen(QPen(stamp, 1.6))
        for deg in (-135, -90, -45):
            rad = math.radians(deg)
            p.drawLine(
                QPointF(cx + math.cos(rad) * r * 0.88, cy + math.sin(rad) * r * 0.88),
                QPointF(cx + math.cos(rad) * r * 1.25, cy + math.sin(rad) * r * 1.25),
            )
    p.restore()


def _draw_circular_portrait(
    p: QPainter,
    rect: QRectF,
    name: str,
    avatar_src: str,
    ed: dict,
    photo_style: str,
    fam: str,
) -> None:
    """繪製融入報紙紙感的圓形專欄頭像（若無頭像則繪製古典印刷字首圓印）。"""
    p.save()
    paper = QColor(ed["paper"])
    paper_alt = QColor(ed["paper_alt"])
    ink = QColor(ed["ink"])
    rule_soft = QColor(ed["rule_soft"])
    accent = QColor(ed["accent"])

    clip_path = QPainterPath()
    clip_path.addEllipse(rect)

    pm = _load_pixmap_source(avatar_src)
    if pm is not None:
        sz = max(32, int(rect.width() * 2))
        sq = pm.scaled(sz, sz, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        # 置中裁切成正方形
        if sq.width() != sz or sq.height() != sz:
            sq = sq.copy((sq.width() - sz) // 2, (sq.height() - sz) // 2, sz, sz)
        toned = _stylize_editorial_pixmap(sq, ed, photo_style=photo_style, is_emote=False)
        p.save()
        p.setClipPath(clip_path)
        p.drawPixmap(rect.toRect(), toned)
        p.restore()
    else:
        # 古典報紙專欄字首圓印
        p.setPen(Qt.NoPen)
        p.setBrush(paper)
        p.drawEllipse(rect)
        inner_c = QColor(accent)
        inner_c.setAlpha(28)
        p.setBrush(inner_c)
        p.drawEllipse(rect.adjusted(2.0, 2.0, -2.0, -2.0))

        ch = (str(name or "讀").strip() or "讀")[0].upper()
        f = QFont(fam, max(8, int(rect.width() * 0.36)))
        f.setBold(True)
        p.setFont(f)
        p.setPen(ink)
        p.drawText(rect, Qt.AlignCenter, ch)

    # 外圈印刷細線環
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(rule_soft, 1.25))
    p.drawEllipse(rect)
    p.restore()


def build_demo_newspaper_data() -> dict:
    """無直播紀錄時可一鍵預覽的豐富範例報紙資料（零真實觀眾資料）。"""
    demo_heat = [
        ("20:00", 8), ("20:05", 14), ("20:10", 19), ("20:15", 26),
        ("20:20", 34), ("20:25", 22), ("20:30", 18), ("20:35", 24),
        ("20:40", 29), ("20:45", 20), ("20:50", 17), ("20:55", 27),
        ("21:00", 31), ("21:05", 25), ("21:10", 21), ("21:15", 36),
        ("21:20", 30), ("21:25", 26), ("21:30", 33), ("21:35", 39),
        ("21:42", 48), ("21:48", 35), ("21:55", 28), ("22:00", 24),
        ("22:08", 32), ("22:15", 44), ("22:22", 37), ("22:30", 22),
    ]
    return {
        "paper_name": "實 況 日 報",
        "issue_no": "第 042 號",
        "date_str": datetime.now().strftime("%Y 年 %m 月 %d 日"),
        "weather": "爆笑雷陣雨 · 峰值 48 則/分",
        "headline": "今夜聊天室全體破防！神回歌回加碼安可三連發",
        "subhead": "觀眾狂刷「888」與「神回」洗版，幸運轉盤驚見連抽雙 SSR 歐皇奇蹟",
        "hero_photo": "",
        "hero_caption": "FIG. 01 · 今夜實況頭版特寫（點左側「更換頭版照片」可換上本場截圖）",
        "total_msgs": 1842,
        "unique_viewers": 146,
        "checkin_count": 68,
        "peak_bpm": 48,
        "peak_time": "21:42",
        "heat_series": demo_heat,
        "top_emotes": [
            {"url": "", "demo_kind": "clap", "label": "拍手", "count": 214},
            {"url": "", "demo_kind": "star", "label": "神回", "count": 168},
            {"url": "", "demo_kind": "note", "label": "好聽", "count": 132},
            {"url": "", "demo_kind": "heart", "label": "感謝", "count": 96},
        ],
        "buzzwords": [
            ("888", 214),
            ("神回", 138),
            ("好聽", 112),
            ("草", 96),
            ("安可", 74),
        ],
        "highlights": [
            ("20:20", "開場即暴衝 · 聊天室熱度飆升（34 則/分）"),
            ("21:42", "爆笑雷陣雨峰值 · 單分鐘湧入 48 則留言"),
            ("22:15", "神回高潮 · 安可聲浪洗版不間斷"),
        ],
        "letters": [
            {"name": "測試觀眾 A", "badge": "NT$ 1,500", "quote": "今天這首副歌直接唱進心裡，辛苦主播了，記得多喝溫水！", "avatar": ""},
            {"name": "測試觀眾 B", "badge": "NT$ 300", "quote": "本來準備要睡了結果聽到這首直接清醒，安可拜託！！", "avatar": ""},
            {"name": "測試觀眾 C", "badge": "聊天室金句", "quote": "這根本是 CD 吞下去現場版吧，耳朵懷孕了 888888", "avatar": ""},
        ],
        "honors": [
            {"tag": "本場頭香簽到", "name": "測試觀眾 A", "detail": "測試觀眾 A（連續簽到 14 場）", "avatar": ""},
            {"tag": "新解鎖里程碑", "name": "測試觀眾 B", "detail": "測試觀眾 B · 榮耀稱號「資深常客」", "avatar": ""},
            {"tag": "轉盤歐洲人", "name": "測試觀眾 D", "detail": "測試觀眾 D 抽中 ★ SSR 超級大獎", "avatar": ""},
        ],
        "setlist": [
            ("01", "範例曲目一 — 測試歌手", "原 Key"),
            ("02", "範例曲目二 — 測試歌手", "+1 Key"),
            ("03", "範例曲目三 — 測試歌手", "原 Key"),
            ("04", "範例曲目四 — 測試歌手", "-1 Key"),
            ("05", "範例曲目五 — 測試歌手", "原 Key"),
        ],
        "top_chatters": [
            {"name": "測試觀眾 A", "count": 128, "avatar": ""},
            {"name": "測試觀眾 B", "count": 96, "avatar": ""},
            {"name": "測試觀眾 C", "count": 84, "avatar": ""},
            {"name": "測試觀眾 D", "count": 72, "avatar": ""},
            {"name": "測試觀眾 E", "count": 65, "avatar": ""},
        ],
    }


def _downsample_heat_series(min_buckets: Counter, max_pts: int = 36) -> List[Tuple[str, int]]:
    if not min_buckets:
        return []
    ordered = sorted(min_buckets.items(), key=lambda kv: kv[0])
    if len(ordered) <= max_pts:
        return ordered
    # 保留峰值且均勻取樣
    step = len(ordered) / float(max_pts)
    out: List[Tuple[str, int]] = []
    for i in range(max_pts):
        s_idx = int(i * step)
        e_idx = max(s_idx + 1, int((i + 1) * step))
        chunk = ordered[s_idx:e_idx]
        best = max(chunk, key=lambda kv: kv[1])
        out.append(best)
    return out


def collect_newspaper_data(main_app, session_id: str = "") -> dict:
    """從主程式資料庫與各互動引擎匯整本場／指定場次的《實況日報》真實內容與圖片素材。"""
    db = getattr(main_app, "audience_db", None)
    cur_sid = getattr(main_app, "current_session_id", "") or datetime.now().strftime("%Y-%m-%d")
    is_current_session = (not session_id) or (session_id == cur_sid)
    sid = session_id or cur_sid
    sess_title = getattr(main_app, "current_session_title", "") or "今夜實況特別號"
    sess_thumb = getattr(main_app, "current_session_thumb", "") or ""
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
                    sess_thumb = s.get("thumb_url") or sess_thumb
                    st_raw = str(s.get("start_time") or "")[:10]
                    if len(st_raw) == 10:
                        y, m, d = st_raw.split("-")
                        sess_date = f"{y} 年 {int(m):02d} 月 {int(d):02d} 日"
                    break
            rows = db.get_session_messages(sid) if hasattr(db, "get_session_messages") else []
        except Exception:
            rows = []

    if not rows and db is not None and hasattr(db, "conn"):
        try:
            cur = db.conn.cursor()
            cur.execute(
                """
                SELECT m.timestamp, m.message, m.is_donation, m.amount_str, m.est_twd,
                       COALESCE(v.latest_name, m.viewer_key) AS latest_name,
                       COALESCE(v.avatar_url, '') AS avatar_url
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
                    "avatar_url": str(r[6] or ""),
                }
                for r in cur.fetchall()
            ]
        except Exception:
            rows = []

    def _row_display_name(row: dict) -> str:
        raw = row.get("name") or row.get("latest_name") or row.get("viewer_name") or row.get("viewer_key") or "觀眾"
        return format_display_name(str(raw))

    total_msgs = len(rows)
    viewer_counts: Counter = Counter()
    viewer_avatars: Dict[str, str] = {}
    emote_counts: Counter = Counter()
    min_buckets: Counter = Counter()
    all_texts: List[str] = []
    don_letters: List[Tuple[str, str, str, int, str]] = []
    quote_candidates: List[Tuple[str, str, str]] = []

    for r in rows:
        disp = _row_display_name(r)
        av = str(r.get("avatar_url") or "").strip()
        viewer_counts[disp] += 1
        if av and disp not in viewer_avatars:
            viewer_avatars[disp] = av

        ts = str(r.get("timestamp") or "")
        hhmm = ts[11:16] if len(ts) >= 16 else ""
        if hhmm:
            min_buckets[hhmm] += 1

        raw_msg = str(r.get("message") or "")
        for em_url in _EMOTE_URL_RE.findall(raw_msg):
            emote_counts[em_url] += 1

        msg = _EMOTE_STRIP_RE.sub("", raw_msg).strip()
        if msg:
            all_texts.append(msg)
            if r.get("is_donation") or int(r.get("est_twd", 0) or 0) > 0:
                amt = r.get("amount_str") or f"NT$ {int(r.get('est_twd', 0)):,}"
                don_letters.append((disp, amt, msg, int(r.get("est_twd", 0) or 0), av))
            elif 8 <= len(msg) <= 46:
                quote_candidates.append((disp, msg, av))

    unique_viewers = len(viewer_counts)
    top_chatters = [
        {"name": nm, "count": cnt, "avatar": viewer_avatars.get(nm, "")}
        for nm, cnt in viewer_counts.most_common(6)
    ]

    top_emotes = [
        {"url": u, "demo_kind": "", "label": f"TOP {i}", "count": c}
        for i, (u, c) in enumerate(emote_counts.most_common(4), 1)
    ]

    peak_time, peak_bpm = ("--:--", 0)
    if min_buckets:
        peak_time, peak_bpm = min_buckets.most_common(1)[0]
    heat_series = _downsample_heat_series(min_buckets, max_pts=36)

    buzzwords = _extract_buzzwords(all_texts, top_k=5)

    # 情緒高能時刻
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

    # 讀者來信（優先高金額 SC，不足由聊天室金句補齊至 3 則）
    don_letters.sort(key=lambda x: x[3], reverse=True)
    letters: List[dict] = [
        {"name": n, "badge": a, "quote": m, "avatar": av or viewer_avatars.get(n, "")}
        for n, a, m, _, av in don_letters[:3]
    ]
    if len(letters) < 3 and quote_candidates:
        step = max(1, len(quote_candidates) // max(1, 3 - len(letters)))
        for idx in range(0, len(quote_candidates), step):
            if len(letters) >= 3:
                break
            nm, qt, av = quote_candidates[idx]
            letters.append({"name": nm, "badge": "聊天室金句", "quote": qt, "avatar": av or viewer_avatars.get(nm, "")})

    # 榮譽榜（附觀眾頭像）
    honors: List[dict] = []
    chk_count = 0
    if is_current_session:
        chk_eng = getattr(main_app, "checkin_engine", None)
        if chk_eng is not None:
            try:
                sess_rows = chk_eng.get_session_list()
                chk_count = len(sess_rows)
                if sess_rows:
                    first = sess_rows[0]
                    fn = str(first.get("display_name") or "觀眾")
                    honors.append({
                        "tag": "本場頭香簽到",
                        "name": fn,
                        "detail": f"{fn}（連續 {first.get('streak', 1)} 場）",
                        "avatar": str(first.get("avatar_url") or "") or viewer_avatars.get(fn, ""),
                    })
            except Exception:
                pass
    elif db is not None and hasattr(db, "get_session_checkins"):
        try:
            sess_rows = db.get_session_checkins(sid) or []
            chk_count = len(sess_rows)
            if sess_rows:
                first = sess_rows[0]
                fn = format_display_name(str(first.get("display_name") or first.get("latest_name") or "觀眾"))
                honors.append({
                    "tag": "本場頭香簽到",
                    "name": fn,
                    "detail": f"{fn}（連續 {first.get('streak', 1)} 場）",
                    "avatar": str(first.get("avatar_url") or "") or viewer_avatars.get(fn, ""),
                })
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
                            honors.append({
                                "tag": "轉盤 SSR 歐皇",
                                "name": who,
                                "detail": f"{who} 抽中 ★ {r.get('name', '')}",
                                "avatar": viewer_avatars.get(who, ""),
                            })
                            break
                    if len(honors) >= 2:
                        break
            except Exception:
                pass

    if top_chatters:
        tc0 = top_chatters[0]
        honors.append({
            "tag": "最熱絡讀者",
            "name": tc0["name"],
            "detail": f"{tc0['name']}（貢獻 {tc0['count']} 則發言）",
            "avatar": tc0.get("avatar", ""),
        })
    if len(honors) < 3 and len(top_chatters) >= 2:
        tc1 = top_chatters[1]
        honors.append({
            "tag": "人氣陪伴讀者",
            "name": tc1["name"],
            "detail": f"{tc1['name']}（貢獻 {tc1['count']} 則發言）",
            "avatar": tc1.get("avatar", ""),
        })
    if len(honors) < 3 and don_letters:
        dl0 = don_letters[0]
        honors.append({
            "tag": "頭號贊助讀者",
            "name": dl0[0],
            "detail": f"{dl0[0]}（{dl0[1]}）",
            "avatar": dl0[4] or viewer_avatars.get(dl0[0], ""),
        })

    # 歌回歌單（若有）
    setlist: List[Tuple[str, str, str]] = []
    kp = (getattr(main_app, "page_karaoke", None) or getattr(main_app, "karaoke_page", None)) if is_current_session else None
    if kp is not None and hasattr(kp, "session_setlist"):
        try:
            for i, item in enumerate(list(kp.session_setlist)[:7], 1):
                t = str(item.get("title") or "")
                a = str(item.get("artist") or "")
                pitch = int(item.get("pitch", 0) or 0)
                k_str = f"{pitch:+d} Key" if pitch != 0 else "原 Key"
                setlist.append((f"{i:02d}", f"{t} — {a}" if a else t, k_str))
        except Exception:
            pass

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
        "hero_photo": sess_thumb,
        "hero_caption": f"FIG. 01 · {clean_title[:30]}",
        "total_msgs": total_msgs,
        "unique_viewers": unique_viewers,
        "checkin_count": chk_count,
        "peak_bpm": peak_bpm,
        "peak_time": peak_time,
        "heat_series": heat_series,
        "top_emotes": top_emotes,
        "buzzwords": buzzwords,
        "highlights": highlights,
        "letters": letters,
        "honors": honors,
        "setlist": setlist,
        "top_chatters": top_chatters,
    }


def _collect_remote_urls(data: dict) -> List[str]:
    """收集一份報紙資料中尚未快取的所有遠端圖片 URL（封面、貼圖、觀眾頭像）。"""
    urls: List[str] = []
    seen = set()

    def _add(u: str) -> None:
        if u and u.startswith(("http://", "https://")) and u not in seen:
            if not _cached_media_path(u):
                seen.add(u)
                urls.append(u)

    _add(str(data.get("hero_photo") or ""))
    for em in (data.get("top_emotes") or [])[:4]:
        if isinstance(em, dict):
            _add(str(em.get("url") or ""))
    for h in (data.get("honors") or [])[:4]:
        if isinstance(h, dict):
            _add(str(h.get("avatar") or ""))
    for lt in (data.get("letters") or [])[:3]:
        if isinstance(lt, dict):
            _add(str(lt.get("avatar") or ""))
    for tc in (data.get("top_chatters") or [])[:6]:
        if isinstance(tc, dict):
            _add(str(tc.get("avatar") or ""))
    return urls


def render_newspaper_pixmap(
    data: dict,
    edition_key: str = "washi",
    photo_style: str = "editorial",
    font_family: str = "",
) -> QPixmap:
    """繪製高解析 900×1500 日系藝廊圖文報紙頭版（報紙印刷色調整合照片、貼圖、波形圖與頭像）。"""
    ed = NEWSPAPER_EDITIONS.get(edition_key, NEWSPAPER_EDITIONS["washi"])
    fam = font_family or resolve_bundled_default_font()

    W, H = 900, 1500
    pix = QPixmap(W, H)
    pix.fill(QColor(ed["paper"]))

    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)

    ink = QColor(ed["ink"])
    sub = QColor(ed["sub"])
    mut = QColor(ed["muted"])
    rule = QColor(ed["rule"])
    rule_soft = QColor(ed["rule_soft"])
    stamp = QColor(ed["stamp"])
    accent = QColor(ed["accent"])
    paper_alt = QColor(ed["paper_alt"])
    paper = QColor(ed["paper"])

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
    y = inner.y() + 20.0

    # 2. 報頭資訊條（日期 / 刊號 / 極簡氣象插畫＋現場氣象）
    p.setFont(_f(10, bold=False))
    p.setPen(mut)
    p.drawText(
        QRectF(lx, y, cw * 0.44, 22.0),
        Qt.AlignLeft | Qt.AlignVCenter,
        f"{data.get('date_str', '')}  ·  {data.get('issue_no', '第 001 號')}",
    )
    weather_txt = str(data.get("weather") or "微風晴朗")
    weather_label = f"現場氣象：{weather_txt}"
    fm_w = QFontMetrics(_f(10))
    w_txt_w = min(cw * 0.50, fm_w.horizontalAdvance(weather_label) + 4)
    _draw_weather_glyph(p, QRectF(rx - w_txt_w - 22.0, y + 2.0, 18.0, 18.0), weather_txt, ink, accent)
    p.setFont(_f(10, bold=False))
    p.setPen(mut)
    p.drawText(QRectF(rx - w_txt_w, y, w_txt_w, 22.0), Qt.AlignRight | Qt.AlignVCenter, weather_label)

    y += 26.0
    p.setPen(QPen(rule, 1.2))
    p.drawLine(QPointF(lx, y), QPointF(rx, y))
    y += 12.0

    # 3. 報紙主刊頭（《 實 況 日 報 》＋ 紅色朱印方章）
    paper_name = str(data.get("paper_name") or "實 況 日 報").strip()
    p.setFont(_f(40, bold=True))
    p.setPen(ink)
    p.drawText(QRectF(lx, y, cw, 64.0), Qt.AlignCenter, paper_name)

    ear_l = QRectF(lx, y + 5.0, 148.0, 50.0)
    p.setPen(QPen(rule_soft, 1.0))
    p.setBrush(paper_alt)
    p.drawRect(ear_l)
    p.setFont(_f(7, bold=True))
    p.setPen(mut)
    p.drawText(ear_l.adjusted(6, 5, -6, -25), Qt.AlignCenter, "THE STREAMER DAILY")
    p.setFont(_f(10, bold=True))
    p.setPen(ink)
    p.drawText(ear_l.adjusted(6, 23, -6, -4), Qt.AlignCenter, "直播限定紀念版")

    seal_r = QRectF(rx - 52.0, y + 5.0, 50.0, 50.0)
    p.setPen(QPen(stamp, 2.0))
    p.setBrush(Qt.NoBrush)
    p.drawRect(seal_r)
    p.setPen(QPen(stamp, 0.9))
    p.drawRect(seal_r.adjusted(3.5, 3.5, -3.5, -3.5))
    p.setFont(_f(14, bold=True))
    p.setPen(stamp)
    p.drawText(seal_r, Qt.AlignCenter, "特刊")

    y += 70.0
    p.setPen(QPen(rule, 3.0))
    p.drawLine(QPointF(lx, y), QPointF(rx, y))
    p.setPen(QPen(rule, 1.0))
    p.drawLine(QPointF(lx, y + 5.0), QPointF(rx, y + 5.0))
    y += 18.0

    # 4. 頭版大標與副標
    hl_txt = str(data.get("headline") or "今夜實況特別報導")
    hl_pt = 21 if len(hl_txt) > 18 else 25
    p.setFont(_f(hl_pt, bold=True))
    p.setPen(ink)
    p.drawText(QRectF(lx, y, cw, 58.0), Qt.AlignHCenter | Qt.AlignVCenter | Qt.TextWordWrap, hl_txt)
    y += 60.0

    sub_txt = str(data.get("subhead") or "")
    if sub_txt:
        p.setFont(_f(11, bold=False))
        p.setPen(sub)
        p.drawText(QRectF(lx + 16.0, y, cw - 32.0, 32.0), Qt.AlignHCenter | Qt.AlignVCenter | Qt.TextWordWrap, sub_txt)
        y += 38.0

    # 5. 四格核心數據報眉條
    kpi_h = 58.0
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
            p.drawLine(QPointF(cx0, y + 9.0), QPointF(cx0, y + kpi_h - 9.0))
        p.setFont(_f(8, bold=True))
        p.setPen(mut)
        p.drawText(QRectF(cx0, y + 7.0, cell_w, 15.0), Qt.AlignCenter, k_lbl)
        p.setFont(_f(15, bold=True))
        p.setPen(accent if i == 3 else ink)
        p.drawText(QRectF(cx0, y + 23.0, cell_w, 28.0), Qt.AlignCenter, k_val)

    y += kpi_h + 20.0

    # 6. 雙欄報紙主文區（左欄 58% 圖文主報導｜右欄 39% 表情包＋榮譽榜＋高能＋歌單）
    col_gap = 24.0
    left_w = cw * 0.58
    right_x = lx + left_w + col_gap
    right_w = rx - right_x
    body_bottom = inner.bottom() - 56.0

    mid_x = lx + left_w + col_gap * 0.5
    p.setPen(QPen(rule_soft, 1.0))
    p.drawLine(QPointF(mid_x, y), QPointF(mid_x, body_bottom))

    def _draw_section_header(x0: float, y0: float, width: float, tag: str, title: str) -> float:
        p.setPen(QPen(rule, 1.5))
        p.drawLine(QPointF(x0, y0), QPointF(x0 + width, y0))
        p.setFont(_f(7, bold=True))
        p.setPen(stamp)
        p.drawText(QRectF(x0, y0 + 4.0, width, 14.0), Qt.AlignLeft | Qt.AlignVCenter, tag)
        p.setFont(_f(13, bold=True))
        p.setPen(ink)
        p.drawText(QRectF(x0, y0 + 18.0, width, 24.0), Qt.AlignLeft | Qt.AlignVCenter, title)
        p.setPen(QPen(rule_soft, 0.9))
        p.drawLine(QPointF(x0, y0 + 44.0), QPointF(x0 + width, y0 + 44.0))
        return y0 + 52.0

    # ==========================================================
    # === 左欄 A：頭版焦點寫真（直播封面／自訂截圖＋報紙相框與濾鏡）===
    # ==========================================================
    ly = _draw_section_header(lx, y, left_w, "FRONT-PAGE PHOTOGRAPH", "頭版焦點寫真")
    frame_h = 222.0
    frame_rect = QRectF(lx, ly, left_w, frame_h)
    p.setBrush(paper_alt)
    p.setPen(QPen(rule, 1.2))
    p.drawRect(frame_rect)
    img_rect = frame_rect.adjusted(5.0, 5.0, -5.0, -5.0)

    hero_src = str(data.get("hero_photo") or "").strip()
    hero_pm = _load_pixmap_source(hero_src)
    if hero_pm is not None:
        tw, th = int(img_rect.width() * 2), int(img_rect.height() * 2)
        scaled = hero_pm.scaled(tw, th, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        if scaled.width() > tw or scaled.height() > th:
            scaled = scaled.copy((scaled.width() - tw) // 2, (scaled.height() - th) // 2, tw, th)
        toned = _stylize_editorial_pixmap(scaled, ed, photo_style=photo_style, is_emote=False)
        p.save()
        p.setClipRect(img_rect)
        p.drawPixmap(img_rect.toRect(), toned)
        p.restore()
    else:
        _draw_demo_hero_illustration(p, img_rect, ed)

    # 照片內細框＋右下角報紙小圖章
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(rule_soft, 0.9))
    p.drawRect(img_rect)

    badge_txt = "SPECIAL PHOTO"
    badge_font = _f(7, bold=True)
    badge_w = max(96.0, float(QFontMetrics(badge_font).horizontalAdvance(badge_txt)) + 16.0)
    badge_r = QRectF(img_rect.right() - badge_w - 8.0, img_rect.top() + 8.0, badge_w, 18.0)
    b_bg = QColor(paper)
    b_bg.setAlpha(215)
    p.setBrush(b_bg)
    p.setPen(QPen(rule_soft, 0.8))
    p.drawRect(badge_r)
    p.setFont(badge_font)
    p.setPen(stamp)
    p.drawText(badge_r, Qt.AlignCenter, badge_txt)

    ly += frame_h + 6.0
    cap_txt = str(data.get("hero_caption") or "FIG. 01 · 今夜實況頭版寫真").strip()
    p.setFont(_f(9, bold=False))
    p.setPen(mut)
    fm_cap = QFontMetrics(_f(9))
    p.drawText(
        QRectF(lx, ly, left_w, 18.0),
        Qt.AlignLeft | Qt.AlignVCenter,
        "▲ " + fm_cap.elidedText(cap_txt, Qt.ElideRight, int(left_w - 18)),
    )
    ly += 26.0

    # ==========================================================
    # === 左欄 B：全場熱度折線圖（氣象紙風格曲線＋高能峰值標記）===
    # ==========================================================
    ly = _draw_section_header(lx, ly, left_w, "CHAT HEATWAVE CHART", "全場熱度波形圖")
    chart_h = 114.0
    chart_box = QRectF(lx, ly, left_w, chart_h)
    p.setBrush(paper_alt)
    p.setPen(QPen(rule_soft, 0.9))
    p.drawRect(chart_box)

    heat_series = data.get("heat_series") or []
    plot_r = chart_box.adjusted(14.0, 22.0, -14.0, -24.0)

    # 水平虛線格線
    p.setPen(QPen(rule_soft, 0.7, Qt.DotLine))
    for frac in (0.0, 0.5, 1.0):
        gy = plot_r.top() + plot_r.height() * frac
        p.drawLine(QPointF(plot_r.left(), gy), QPointF(plot_r.right(), gy))

    if len(heat_series) >= 2:
        vals = [max(0, int(v)) for _, v in heat_series]
        max_v = max(1, max(vals))
        n_pts = len(heat_series)
        pts: List[QPointF] = []
        peak_i = 0
        for i, (_, v) in enumerate(heat_series):
            px = plot_r.left() + (plot_r.width() * i / float(max(1, n_pts - 1)))
            py = plot_r.bottom() - (plot_r.height() * (max(0, int(v)) / float(max_v)))
            pts.append(QPointF(px, py))
            if int(v) >= vals[peak_i]:
                peak_i = i

        # 面積底色填充（低不透明度融入紙色）
        area = QPainterPath()
        area.moveTo(pts[0].x(), plot_r.bottom())
        for pt in pts:
            area.lineTo(pt)
        area.lineTo(pts[-1].x(), plot_r.bottom())
        area.closeSubpath()
        fill_c = QColor(accent)
        fill_c.setAlpha(44)
        p.setPen(Qt.NoPen)
        p.setBrush(fill_c)
        p.drawPath(area)

        # 油墨主折線
        line_path = QPainterPath()
        line_path.moveTo(pts[0])
        for pt in pts[1:]:
            line_path.lineTo(pt)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(ink, 1.85, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(line_path)

        # 峰值朱紅標記與垂直虛線
        pk_pt = pts[peak_i]
        pk_time, pk_val = heat_series[peak_i]
        p.setPen(QPen(stamp, 1.0, Qt.DashLine))
        p.drawLine(QPointF(pk_pt.x(), pk_pt.y()), QPointF(pk_pt.x(), plot_r.bottom()))
        p.setPen(QPen(paper, 1.5))
        p.setBrush(stamp)
        p.drawEllipse(pk_pt, 4.2, 4.2)

        tag_txt = f"▲ 峰值 {pk_time} · {pk_val} 則/分"
        p.setFont(_f(8, bold=True))
        p.setPen(stamp)
        p.drawText(QRectF(chart_box.left() + 12.0, chart_box.top() + 3.0, chart_box.width() - 24.0, 16.0), Qt.AlignRight | Qt.AlignVCenter, tag_txt)

        # 底部起迄時間刻度
        p.setFont(_f(8, bold=False))
        p.setPen(mut)
        t_start = str(heat_series[0][0])
        t_mid = str(heat_series[len(heat_series) // 2][0])
        t_end = str(heat_series[-1][0])
        p.drawText(QRectF(plot_r.left(), plot_r.bottom() + 4.0, 70.0, 16.0), Qt.AlignLeft | Qt.AlignVCenter, t_start)
        p.drawText(QRectF(plot_r.center().x() - 35.0, plot_r.bottom() + 4.0, 70.0, 16.0), Qt.AlignCenter, t_mid)
        p.drawText(QRectF(plot_r.right() - 70.0, plot_r.bottom() + 4.0, 70.0, 16.0), Qt.AlignRight | Qt.AlignVCenter, t_end)
    else:
        p.setFont(_f(10))
        p.setPen(mut)
        p.drawText(chart_box, Qt.AlignCenter, "尚無足夠時間軸資料，開播後將自動繪製全場熱度曲線")

    ly += chart_h + 16.0

    # ==========================================================
    # === 左欄 C：今夜流行語排行 ===
    # ==========================================================
    ly = _draw_section_header(lx, ly, left_w, "TRENDING KEYWORDS", "今夜聊天室流行語排行")
    buzzwords = data.get("buzzwords") or []
    if buzzwords:
        max_cnt = max(1, max(c for _, c in buzzwords))
        for idx, (word, cnt) in enumerate(buzzwords[:5], 1):
            p.setFont(_f(10, bold=True))
            p.setPen(stamp if idx == 1 else mut)
            p.drawText(QRectF(lx, ly, 24.0, 22.0), Qt.AlignLeft | Qt.AlignVCenter, f"{idx:02d}")
            p.setPen(ink)
            p.drawText(QRectF(lx + 26.0, ly, 114.0, 22.0), Qt.AlignLeft | Qt.AlignVCenter, str(word))

            bar_x = lx + 144.0
            bar_max_w = max(60.0, left_w - 206.0)
            bar_w = max(8.0, bar_max_w * (cnt / float(max_cnt)))
            p.setPen(Qt.NoPen)
            p.setBrush(paper_alt)
            p.drawRect(QRectF(bar_x, ly + 7.0, bar_max_w, 7.5))
            p.setBrush(stamp if idx == 1 else accent)
            p.drawRect(QRectF(bar_x, ly + 7.0, bar_w, 7.5))

            p.setFont(_f(9, bold=True))
            p.setPen(sub)
            p.drawText(QRectF(lx + left_w - 58.0, ly, 58.0, 22.0), Qt.AlignRight | Qt.AlignVCenter, f"{cnt} 次")
            ly += 25.0
    else:
        p.setFont(_f(10))
        p.setPen(mut)
        p.drawText(QRectF(lx, ly, left_w, 24.0), Qt.AlignLeft | Qt.AlignVCenter, "本場尚無足夠發言統計流行語")
        ly += 28.0

    ly += 12.0

    # ==========================================================
    # === 左欄 D：讀者投書與金句精選（附圓形專欄頭像）===
    # ==========================================================
    ly = _draw_section_header(lx, ly, left_w, "READERS' LETTERS & QUOTES", "讀者投書 · SC 與金句精選")
    letters = data.get("letters") or []
    if letters:
        for item in letters[:3]:
            if ly + 70.0 > body_bottom:
                break
            if isinstance(item, dict):
                nm = str(item.get("name") or "觀眾")
                badge = str(item.get("badge") or "聊天室金句")
                quote = str(item.get("quote") or "")
                av = str(item.get("avatar") or "")
            else:
                nm, badge, quote = item[0], item[1], item[2]
                av = ""

            q_box = QRectF(lx, ly, left_w, 66.0)
            p.setBrush(paper_alt)
            p.setPen(QPen(rule_soft, 0.9))
            p.drawRect(q_box)
            p.setPen(Qt.NoPen)
            p.setBrush(stamp if ("NT$" in badge or "$" in badge) else accent)
            p.drawRect(QRectF(lx, ly, 3.5, 66.0))

            # 左側圓形專欄頭像
            _draw_circular_portrait(
                p, QRectF(lx + 12.0, ly + 15.0, 36.0, 36.0), nm, av, ed, photo_style, fam
            )

            p.setFont(_f(10, bold=False))
            p.setPen(ink)
            p.drawText(
                QRectF(lx + 56.0, ly + 7.0, left_w - 66.0, 36.0),
                Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap,
                f"「{quote}」",
            )
            p.setFont(_f(8, bold=True))
            p.setPen(mut)
            p.drawText(
                QRectF(lx + 56.0, ly + 44.0, left_w - 66.0, 16.0),
                Qt.AlignRight | Qt.AlignVCenter,
                f"—— {nm}  ·  {badge}",
            )
            ly += 73.0
    else:
        p.setFont(_f(10))
        p.setPen(mut)
        p.drawText(QRectF(lx, ly, left_w, 24.0), Qt.AlignLeft | Qt.AlignVCenter, "尚無本場 SC 或精選金句")

    # ==========================================================
    # === 右欄 A：今夜洗版表情包 TOP 4（郵票框印刷風）===
    # ==========================================================
    ry = _draw_section_header(right_x, y, right_w, "TOP EMOTES SHOWCASE", "今夜洗版表情包")
    top_emotes = data.get("top_emotes") or []
    tile_gap = 8.0
    tile_w = (right_w - tile_gap * 3.0) / 4.0
    tile_h = 92.0

    if top_emotes:
        for i, em in enumerate(top_emotes[:4]):
            tx = right_x + i * (tile_w + tile_gap)
            t_rect = QRectF(tx, ry, tile_w, tile_h)
            p.setBrush(paper_alt)
            p.setPen(QPen(rule_soft, 0.9))
            p.drawRect(t_rect)
            # 郵票內線框
            p.setPen(QPen(rule_soft, 0.6, Qt.DotLine))
            p.setBrush(Qt.NoBrush)
            p.drawRect(t_rect.adjusted(3.0, 3.0, -3.0, -3.0))

            # 頂部名次小字
            p.setFont(_f(7, bold=True))
            p.setPen(stamp if i == 0 else mut)
            p.drawText(QRectF(tx, ry + 5.0, tile_w, 12.0), Qt.AlignCenter, f"NO.{i + 1}")

            # 貼圖本體（套用融紙濾鏡）
            em_box = QRectF(tx + (tile_w - 42.0) * 0.5, ry + 20.0, 42.0, 42.0)
            em_url = str(em.get("url") or "") if isinstance(em, dict) else ""
            em_pm = _load_pixmap_source(em_url)
            if em_pm is not None:
                sc = em_pm.scaled(84, 84, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                toned_em = _stylize_editorial_pixmap(sc, ed, photo_style=photo_style, is_emote=True)
                # 置中貼入
                dw = em_box.width() * (toned_em.width() / 84.0)
                dh = em_box.height() * (toned_em.height() / 84.0)
                draw_r = QRectF(
                    em_box.center().x() - dw * 0.5,
                    em_box.center().y() - dh * 0.5,
                    dw,
                    dh,
                )
                p.drawPixmap(draw_r.toRect(), toned_em)
            else:
                dk = str(em.get("demo_kind") or ("clap", "star", "note", "heart")[i % 4]) if isinstance(em, dict) else "star"
                _draw_demo_emote_stamp(p, em_box, dk, ed)

            # 底部次數徽章
            cnt_v = int(em.get("count", 0)) if isinstance(em, dict) else 0
            p.setFont(_f(9, bold=True))
            p.setPen(ink)
            p.drawText(QRectF(tx, ry + 68.0, tile_w, 18.0), Qt.AlignCenter, f"×{cnt_v}")
        ry += tile_h + 18.0
    else:
        empty_r = QRectF(right_x, ry, right_w, 54.0)
        p.setBrush(paper_alt)
        p.setPen(QPen(rule_soft, 0.9))
        p.drawRect(empty_r)
        p.setFont(_f(9))
        p.setPen(mut)
        p.drawText(empty_r, Qt.AlignCenter, "本場尚無頻道表符紀錄")
        ry += 68.0

    # ==========================================================
    # === 右欄 B：今夜榮譽榜（附圓形觀眾頭像）===
    # ==========================================================
    ry = _draw_section_header(right_x, ry, right_w, "HONOR ROLL", "今夜榮譽榜")
    honors = data.get("honors") or []
    if honors:
        for item in honors[:3]:
            if isinstance(item, dict):
                h_tag = str(item.get("tag") or "")
                h_name = str(item.get("name") or "")
                h_val = str(item.get("detail") or h_name)
                h_av = str(item.get("avatar") or "")
            else:
                h_tag, h_val = str(item[0]), str(item[1])
                h_name = h_val
                h_av = ""

            box = QRectF(right_x, ry, right_w, 58.0)
            p.setBrush(paper_alt)
            p.setPen(QPen(rule_soft, 0.9))
            p.drawRect(box)

            _draw_circular_portrait(
                p, QRectF(right_x + 10.0, ry + 11.0, 36.0, 36.0), h_name, h_av, ed, photo_style, fam
            )
            p.setFont(_f(8, bold=True))
            p.setPen(stamp)
            p.drawText(QRectF(right_x + 54.0, ry + 7.0, right_w - 62.0, 16.0), Qt.AlignLeft | Qt.AlignVCenter, h_tag)
            p.setFont(_f(10, bold=True))
            p.setPen(ink)
            fm_v = QFontMetrics(_f(10, bold=True))
            p.drawText(
                QRectF(right_x + 54.0, ry + 25.0, right_w - 62.0, 24.0),
                Qt.AlignLeft | Qt.AlignVCenter,
                fm_v.elidedText(h_val, Qt.ElideRight, int(right_w - 64)),
            )
            ry += 65.0
    else:
        p.setFont(_f(10))
        p.setPen(mut)
        p.drawText(QRectF(right_x, ry, right_w, 24.0), Qt.AlignLeft | Qt.AlignVCenter, "尚未產生簽到或抽獎紀錄")
        ry += 28.0

    ry += 12.0

    # ==========================================================
    # === 右欄 C：本場高能時刻 ===
    # ==========================================================
    ry = _draw_section_header(right_x, ry, right_w, "HIGHLIGHT TIMESTAMPS", "本場高能時刻")
    highlights = data.get("highlights") or []
    if highlights:
        for t_str, desc in highlights[:3]:
            if ry + 26.0 > body_bottom - 130.0:
                break
            p.setFont(_f(9, bold=True))
            p.setPen(accent)
            p.drawText(QRectF(right_x, ry, 52.0, 22.0), Qt.AlignLeft | Qt.AlignVCenter, f"[{t_str}]")
            p.setFont(_f(10, bold=False))
            p.setPen(ink)
            fm_h = QFontMetrics(_f(10))
            p.drawText(
                QRectF(right_x + 54.0, ry, right_w - 54.0, 22.0),
                Qt.AlignLeft | Qt.AlignVCenter,
                fm_h.elidedText(str(desc), Qt.ElideRight, int(right_w - 56)),
            )
            ry += 25.0
    else:
        p.setFont(_f(10))
        p.setPen(mut)
        p.drawText(QRectF(right_x, ry, right_w, 24.0), Qt.AlignLeft | Qt.AlignVCenter, "開播後自動捕捉高潮時刻")
        ry += 26.0

    ry += 14.0

    # ==========================================================
    # === 右欄 D：今夜歌回演出曲目（無歌單時改顯示本場最熱絡讀者＋小頭像）===
    # ==========================================================
    setlist = data.get("setlist") or []
    top_chatters = data.get("top_chatters") or []
    if setlist:
        ry = _draw_section_header(right_x, ry, right_w, "TONIGHT'S SETLIST", "今夜歌回演出曲目")
        for num, song_lbl, key_lbl in setlist[:7]:
            if ry + 28.0 > body_bottom:
                break
            p.setFont(_f(9, bold=True))
            p.setPen(accent)
            p.drawText(QRectF(right_x, ry, 24.0, 22.0), Qt.AlignLeft | Qt.AlignVCenter, num)
            p.setFont(_f(10, bold=False))
            p.setPen(ink)
            fm_s = QFontMetrics(_f(10))
            p.drawText(
                QRectF(right_x + 24.0, ry, right_w - 74.0, 22.0),
                Qt.AlignLeft | Qt.AlignVCenter,
                fm_s.elidedText(song_lbl, Qt.ElideRight, int(right_w - 76)),
            )
            p.setFont(_f(8, bold=True))
            p.setPen(mut)
            p.drawText(QRectF(right_x + right_w - 48.0, ry, 48.0, 22.0), Qt.AlignRight | Qt.AlignVCenter, key_lbl)
            p.setPen(QPen(rule_soft, 0.7, Qt.DotLine))
            p.drawLine(QPointF(right_x, ry + 24.0), QPointF(right_x + right_w, ry + 24.0))
            ry += 28.0
    else:
        ry = _draw_section_header(right_x, ry, right_w, "ACTIVE READERS", "本場最熱絡讀者")
        if top_chatters:
            for idx, tc in enumerate(top_chatters[:6], 1):
                if ry + 30.0 > body_bottom:
                    break
                if isinstance(tc, dict):
                    nm, cnt, av = str(tc.get("name") or ""), int(tc.get("count", 0)), str(tc.get("avatar") or "")
                else:
                    nm, cnt, av = str(tc[0]), int(tc[1]), ""

                p.setFont(_f(9, bold=True))
                p.setPen(stamp if idx == 1 else mut)
                p.drawText(QRectF(right_x, ry, 22.0, 24.0), Qt.AlignLeft | Qt.AlignVCenter, f"#{idx}")
                _draw_circular_portrait(
                    p, QRectF(right_x + 24.0, ry + 2.0, 20.0, 20.0), nm, av, ed, photo_style, fam
                )
                p.setFont(_f(10, bold=(idx == 1)))
                p.setPen(ink)
                fm_n = QFontMetrics(_f(10, bold=(idx == 1)))
                p.drawText(
                    QRectF(right_x + 50.0, ry, right_w - 110.0, 24.0),
                    Qt.AlignLeft | Qt.AlignVCenter,
                    fm_n.elidedText(nm, Qt.ElideRight, int(right_w - 112)),
                )
                p.setFont(_f(9, bold=False))
                p.setPen(sub)
                p.drawText(QRectF(right_x + right_w - 58.0, ry, 58.0, 24.0), Qt.AlignRight | Qt.AlignVCenter, f"{cnt} 則")
                p.setPen(QPen(rule_soft, 0.7, Qt.DotLine))
                p.drawLine(QPointF(right_x, ry + 26.0), QPointF(right_x + right_w, ry + 26.0))
                ry += 30.0
        else:
            p.setFont(_f(10))
            p.setPen(mut)
            p.drawText(QRectF(right_x, ry, right_w, 24.0), Qt.AlignLeft | Qt.AlignVCenter, "尚無發言名單")

    # 7. 底部報紙版權頁尾
    foot_y = inner.bottom() - 40.0
    p.setPen(QPen(rule, 1.4))
    p.drawLine(QPointF(lx, foot_y), QPointF(rx, foot_y))
    p.setFont(_f(9, bold=False))
    p.setPen(mut)
    p.drawText(QRectF(lx, foot_y + 7.0, cw * 0.65, 22.0), Qt.AlignLeft | Qt.AlignVCenter, "YTSC STUDIO  ·  THE STREAMER DAILY EDITION")
    p.drawText(QRectF(lx + cw * 0.65, foot_y + 7.0, cw * 0.35, 22.0), Qt.AlignRight | Qt.AlignVCenter, "感謝每一位在場的觀眾")

    p.end()
    return pix


class StreamNewspaperDialog(QDialog):
    """《實況日報》預覽、照片印刷濾鏡調整與高解析輸出視窗。"""

    media_ready = pyqtSignal(int)

    def __init__(self, main_app, session_id: str = "", parent=None):
        super().__init__(parent)
        self.main_app = main_app
        self._edition = "washi"
        self._photo_style = "editorial"
        self._fetch_gen = 0
        self._default_hero_photo = ""
        self._data: dict = collect_newspaper_data(main_app, session_id=session_id)
        if self._data.get("total_msgs", 0) == 0 and not self._data.get("setlist"):
            self._data = build_demo_newspaper_data()
            self._is_demo = True
        else:
            self._is_demo = False
        self._default_hero_photo = str(self._data.get("hero_photo") or "")
        self._rendered_pix: Optional[QPixmap] = None

        self.setWindowTitle("[設定] 《實況日報》頭版產生器")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.resize(1060, 800)
        self.setMinimumSize(860, 640)
        self.setStyleSheet(MAIN_STYLESHEET)

        self.media_ready.connect(self._on_media_ready)
        self._build_ui()
        self._sync_inputs_from_data()
        self._refresh_preview()
        self._kick_media_fetch()

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(14)

        # === 左側：報紙編輯控制欄（嚴格鎖定無橫向捲軸，精簡排版一點開就能全部看到）===
        left = QVBoxLayout()
        left.setSpacing(8)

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

        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        left_scroll.setFrameShape(QScrollArea.NoFrame)
        left_scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")

        card = make_card_frame()
        cv = QVBoxLayout(card)
        cv.setContentsMargins(12, 10, 12, 10)
        cv.setSpacing(6)

        def _setup_combo(cmb: QComboBox) -> QComboBox:
            cmb.setFixedHeight(28)
            cmb.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            cmb.setMinimumContentsLength(8)
            return cmb

        cv.addWidget(QLabel("資料來源場次："))
        self.cmb_session = _setup_combo(QComboBox())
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
        self.cmb_edition = _setup_combo(QComboBox())
        for k, meta in NEWSPAPER_EDITIONS.items():
            self.cmb_edition.addItem(meta["label"], k)
        self.cmb_edition.currentIndexChanged.connect(self._on_edition_changed)
        cv.addWidget(self.cmb_edition)

        cv.addWidget(QLabel("圖片印刷風格（照片 / 貼圖 / 頭像）："))
        self.cmb_photo_style = _setup_combo(QComboBox())
        for k, lbl in PHOTO_STYLE_MODES.items():
            self.cmb_photo_style.addItem(lbl, k)
        self.cmb_photo_style.currentIndexChanged.connect(self._on_photo_style_changed)
        cv.addWidget(self.cmb_photo_style)

        # 頭版照片更換按鈕列
        photo_row = QHBoxLayout()
        photo_row.setSpacing(6)
        btn_pick_photo = QPushButton(" 更換頭版照片")
        btn_pick_photo.setIcon(get_duotone_icon("upload", 13, "cyan"))
        btn_pick_photo.setFixedHeight(28)
        btn_pick_photo.setCursor(Qt.PointingHandCursor)
        btn_pick_photo.clicked.connect(self._pick_hero_photo)
        photo_row.addWidget(btn_pick_photo, 1)

        btn_reset_photo = QPushButton(" 恢復封面")
        btn_reset_photo.setIcon(get_duotone_icon("refresh", 12, "amber"))
        btn_reset_photo.setFixedHeight(28)
        btn_reset_photo.setCursor(Qt.PointingHandCursor)
        btn_reset_photo.clicked.connect(self._reset_hero_photo)
        photo_row.addWidget(btn_reset_photo)
        cv.addLayout(photo_row)

        cv.addWidget(QLabel("頭版照片圖說："))
        self.ed_caption = QLineEdit()
        self.ed_caption.setFixedHeight(30)
        self.ed_caption.textChanged.connect(self._on_text_edited)
        cv.addWidget(self.ed_caption)

        # 報紙刊名＋刊號合併為一列，精省空間免捲動
        name_row = QHBoxLayout()
        name_row.setSpacing(6)
        c_nm = QVBoxLayout()
        c_nm.setSpacing(3)
        c_nm.addWidget(QLabel("報紙刊名："))
        self.ed_paper = QLineEdit()
        self.ed_paper.setFixedHeight(30)
        self.ed_paper.textChanged.connect(self._on_text_edited)
        c_nm.addWidget(self.ed_paper)
        c_is = QVBoxLayout()
        c_is.setSpacing(3)
        c_is.addWidget(QLabel("刊號："))
        self.ed_issue = QLineEdit()
        self.ed_issue.setFixedHeight(30)
        self.ed_issue.setFixedWidth(96)
        self.ed_issue.textChanged.connect(self._on_text_edited)
        c_is.addWidget(self.ed_issue)
        name_row.addLayout(c_nm, 1)
        name_row.addLayout(c_is)
        cv.addLayout(name_row)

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
        btn_demo.setIcon(get_duotone_icon("sparkle", 13, "purple"))
        btn_demo.setFixedHeight(28)
        btn_demo.setCursor(Qt.PointingHandCursor)
        btn_demo.clicked.connect(self._load_demo)
        cv.addWidget(btn_demo)
        cv.addStretch()

        left_scroll.setWidget(card)
        left.addWidget(left_scroll, 1)

        self.lbl_hint = QLabel("自動套用報紙印刷濾鏡整合直播封面、洗版表情包、熱度折線圖與觀眾頭像，匯出 900×1500 高解析頭版。")
        self.lbl_hint.setWordWrap(True)
        self.lbl_hint.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
        left.addWidget(self.lbl_hint)

        btn_copy = QPushButton(" 複製報紙圖片至剪貼簿")
        btn_copy.setIcon(get_duotone_icon("copy", 15, "blue"))
        btn_copy.setFixedHeight(35)
        btn_copy.setCursor(Qt.PointingHandCursor)
        btn_copy.setStyleSheet(PRIMARY_BTN_STYLE)
        btn_copy.clicked.connect(self._copy_image)
        left.addWidget(btn_copy)

        btn_save = QPushButton(" 匯出高解析 PNG")
        btn_save.setIcon(get_duotone_icon("download", 15, "green"))
        btn_save.setFixedHeight(37)
        btn_save.setCursor(Qt.PointingHandCursor)
        btn_save.setStyleSheet(SUCCESS_BTN_STYLE)
        btn_save.clicked.connect(self._export_png)
        left.addWidget(btn_save)

        left_w = QWidget()
        left_w.setFixedWidth(330)
        left_w.setLayout(left)
        root.addWidget(left_w)

        # === 右側：自適應寬度報紙頭版預覽（絕無橫向拉軌）===
        self._preview_scroll = QScrollArea()
        self._preview_scroll.setWidgetResizable(True)
        self._preview_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._preview_scroll.setStyleSheet(f"QScrollArea {{ border: 1px solid {BORDER_SUBTLE}; background: transparent; }}")
        self.lbl_preview = QLabel()
        self.lbl_preview.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.lbl_preview.setProperty("_ytsc_skip_theme", True)
        self._preview_scroll.setWidget(self.lbl_preview)
        root.addWidget(self._preview_scroll, 1)

    def _sync_inputs_from_data(self) -> None:
        self._syncing = True
        try:
            self.ed_paper.setText(str(self._data.get("paper_name") or "實 況 日 報"))
            self.ed_issue.setText(str(self._data.get("issue_no") or "第 001 號"))
            self.ed_headline.setText(str(self._data.get("headline") or ""))
            self.ed_headline.setCursorPosition(0)
            self.ed_subhead.setText(str(self._data.get("subhead") or ""))
            self.ed_subhead.setCursorPosition(0)
            self.ed_caption.setText(str(self._data.get("hero_caption") or ""))
            self.ed_caption.setCursorPosition(0)
        finally:
            self._syncing = False

    def _kick_media_fetch(self) -> None:
        urls = _collect_remote_urls(self._data)
        if not urls:
            return
        self._fetch_gen += 1
        gen = self._fetch_gen

        def _worker():
            any_ok = False
            for u in urls:
                if _download_media_to_cache(u):
                    any_ok = True
            if any_ok:
                try:
                    self.media_ready.emit(gen)
                except RuntimeError:
                    pass

        threading.Thread(target=_worker, daemon=True).start()

    def _on_media_ready(self, gen: int) -> None:
        if gen == self._fetch_gen:
            self._refresh_preview()

    def _on_session_changed(self) -> None:
        sid = str(self.cmb_session.currentData() or "")
        self._data = collect_newspaper_data(self.main_app, session_id=sid)
        self._default_hero_photo = str(self._data.get("hero_photo") or "")
        self._sync_inputs_from_data()
        self._refresh_preview()
        self._kick_media_fetch()

    def _on_edition_changed(self) -> None:
        self._edition = str(self.cmb_edition.currentData() or "washi")
        self._refresh_preview()

    def _on_photo_style_changed(self) -> None:
        self._photo_style = str(self.cmb_photo_style.currentData() or "editorial")
        self._refresh_preview()

    def _pick_hero_photo(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "選擇頭版焦點照片（自動套用報紙印刷風格）",
            "",
            "圖片檔案 (*.png *.jpg *.jpeg *.webp *.bmp)",
        )
        if path:
            self._data["hero_photo"] = path
            self._refresh_preview()

    def _reset_hero_photo(self) -> None:
        self._data["hero_photo"] = self._default_hero_photo
        self._refresh_preview()
        self._kick_media_fetch()

    def _on_text_edited(self) -> None:
        if getattr(self, "_syncing", False):
            return
        self._data["paper_name"] = self.ed_paper.text().strip() or "實 況 日 報"
        self._data["issue_no"] = self.ed_issue.text().strip() or "第 001 號"
        self._data["headline"] = self.ed_headline.text().strip()
        self._data["subhead"] = self.ed_subhead.text().strip()
        self._data["hero_caption"] = self.ed_caption.text().strip()
        self._refresh_preview()

    def _load_demo(self) -> None:
        self._data = build_demo_newspaper_data()
        self._default_hero_photo = ""
        self._sync_inputs_from_data()
        self._refresh_preview()

    def _update_preview_pixmap(self) -> None:
        if self._rendered_pix is None:
            return
        vp_w = self._preview_scroll.viewport().width() if hasattr(self, "_preview_scroll") else 640
        target_w = max(360, min(900, (vp_w - 22) if vp_w > 120 else 640))
        scaled = self._rendered_pix.scaledToWidth(target_w, Qt.SmoothTransformation)
        self.lbl_preview.setPixmap(scaled)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_preview_pixmap()

    def _refresh_preview(self) -> None:
        self._rendered_pix = render_newspaper_pixmap(
            self._data,
            edition_key=self._edition,
            photo_style=self._photo_style,
        )
        self._update_preview_pixmap()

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
