"""
極簡雙色向量圖示庫 (Duotone Vector Icons)
- 零外部相依，透過 QPainter 即時繪製高解析抗鋸齒雙色圖示並快取
- 搭配 Obsidian Slate 柔霧色票：淡霧底色填滿 + 乾淨線條描邊
"""

from PyQt5.QtCore import QPointF, QRectF, QSize, Qt
from PyQt5.QtGui import QColor, QIcon, QIconEngine, QPainter, QPainterPath, QPen, QPixmap

from utils import BoundedLRUCache

_icon_cache = BoundedLRUCache(maxsize=256)
_pixmap_cache_dark = BoundedLRUCache(maxsize=256)
_pixmap_cache_light = BoundedLRUCache(maxsize=256)
_PIXMAP_CACHE_KEY_TO_SPEC: dict = {}

# 預設雙色組合（深色藝廊低飽和莫蘭迪色票：線條色, 柔和填滿底色）
DUOTONE_PRESETS = {
    "blue": ("#b0becf", "#333a45"),
    "green": ("#9db8a6", "#2a3830"),
    "purple": ("#bfb0c2", "#38303b"),
    "amber": ("#d4c2a3", "#42392c"),
    "rose": ("#c4959e", "#422d31"),
    "cyan": ("#a6bfc4", "#2b383b"),
    "slate": ("#c8c6c0", "#36383e"),
}

# 淺色畫冊象牙紙專用高對比雙色組合（深邃墨線 + 淡雅水彩填色，白底與象牙紙底均銳利清晰）
DUOTONE_PRESETS_LIGHT = {
    "blue": ("#294c73", "#bdd1e6"),
    "green": ("#1f5939", "#bce0cb"),
    "purple": ("#573b73", "#d6c7e6"),
    "amber": ("#855814", "#edd7b4"),
    "rose": ("#8c2e40", "#edc5cd"),
    "cyan": ("#1d5563", "#badce3"),
    "slate": ("#2f323a", "#d4d0c7"),
}

_ICON_THEME_MODE = "dark"


def set_icon_theme_mode(mode: str) -> None:
    """切換圖示配色模式 ('dark' | 'light')：所有動態圖示引擎會自動依此模式重繪。"""
    global _ICON_THEME_MODE
    _ICON_THEME_MODE = "light" if str(mode or "").lower() == "light" else "dark"


def refresh_label_pixmap(lbl) -> bool:
    """若 QLabel 正顯示由 get_duotone_pixmap 產生的圖示，依目前主題立即換為對應深／淺圖示。"""
    try:
        pm = lbl.pixmap()
        if pm is None or pm.isNull():
            return False
        spec = _PIXMAP_CACHE_KEY_TO_SPEC.get(int(pm.cacheKey()))
        if spec is None:
            return False
        new_pm = get_duotone_pixmap(*spec)
        if int(new_pm.cacheKey()) != int(pm.cacheKey()):
            lbl.setPixmap(new_pm)
            return True
    except Exception:
        pass
    return False


def make_swatch_icon(hex_color: str, size: int = 14) -> QIcon:
    """共用色票方塊圖示（統一供簽到、轉盤、外觀設定等色票按鈕呼叫，免重複實作）。"""
    sz = max(10, int(size))
    pix = QPixmap(sz, sz)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing, True)
    border_c = QColor(0, 0, 0, 65) if _ICON_THEME_MODE == "light" else QColor(255, 255, 255, 75)
    p.setPen(QPen(border_c, 1.0))
    p.setBrush(QColor(hex_color or "#f2f1ef"))
    p.drawRoundedRect(1, 1, sz - 2, sz - 2, 3, 3)
    p.end()
    return QIcon(pix)


def _draw_icon_shape(painter: QPainter, name: str, s: float, primary: QColor, secondary: QColor) -> None:
    """在 24x24 邏輯座標系上繪製指定雙色向量圖示"""
    scale = s / 24.0
    painter.scale(scale, scale)

    fill_col = QColor(secondary)
    fill_col.setAlpha(155 if _ICON_THEME_MODE == "light" else 135)
    stroke_w = 1.65 if _ICON_THEME_MODE == "light" else 1.55
    stroke_pen = QPen(primary, stroke_w, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)

    def _fill_and_stroke(path_or_rect, kind="path", r=0.0):
        painter.setPen(stroke_pen)
        painter.setBrush(fill_col)
        if kind == "path":
            painter.drawPath(path_or_rect)
        elif kind == "rrect":
            painter.drawRoundedRect(path_or_rect, r, r)
        elif kind == "ellipse":
            painter.drawEllipse(path_or_rect)

    def _stroke_only(p1, p2):
        painter.setPen(stroke_pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawLine(QPointF(*p1), QPointF(*p2))

    if name == "home":
        # 控制台儀表格 (4 格簡約設計)
        _fill_and_stroke(QRectF(3.5, 3.5, 7, 7), "rrect", 2)
        _fill_and_stroke(QRectF(13.5, 13.5, 7, 7), "rrect", 2)
        painter.setPen(stroke_pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(QRectF(13.5, 3.5, 7, 7), 2, 2)
        painter.drawRoundedRect(QRectF(3.5, 13.5, 7, 7), 2, 2)

    elif name == "waterfall":
        # SC 瀑布卡片層疊
        _fill_and_stroke(QRectF(4, 3.5, 16, 6.5), "rrect", 2)
        _fill_and_stroke(QRectF(4, 13.5, 16, 6.5), "rrect", 2)
        _stroke_only((7.5, 6.7), (13.5, 6.7))
        _stroke_only((7.5, 16.7), (15.5, 16.7))

    elif name == "tools":
        # 實況小工具 (積木 / 模組)
        _fill_and_stroke(QRectF(3.5, 12.5, 8, 8), "rrect", 2)
        _fill_and_stroke(QRectF(12.5, 3.5, 8, 8), "rrect", 2)
        painter.setPen(stroke_pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(QRectF(3.5, 3.5, 8, 8), 2, 2)
        painter.drawEllipse(QRectF(13, 13, 7, 7))

    elif name == "audience":
        # 觀眾群組
        _fill_and_stroke(QRectF(5.5, 4.5, 6.5, 6.5), "ellipse")
        body = QPainterPath()
        body.moveTo(3, 19.5)
        body.quadTo(3, 14, 8.75, 14)
        body.quadTo(14.5, 14, 14.5, 19.5)
        body.closeSubpath()
        _fill_and_stroke(body, "path")
        painter.setPen(stroke_pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(QRectF(14.2, 6, 4.8, 4.8))
        arc = QPainterPath()
        arc.moveTo(16, 14.3)
        arc.quadTo(20.5, 14.6, 21, 19.2)
        painter.drawPath(arc)

    elif name == "revenue":
        # 收益統計柱狀圖
        _fill_and_stroke(QRectF(4, 12, 4.2, 8), "rrect", 1.3)
        _fill_and_stroke(QRectF(9.9, 8, 4.2, 12), "rrect", 1.3)
        _fill_and_stroke(QRectF(15.8, 4, 4.2, 16), "rrect", 1.3)
        _stroke_only((3, 20.5), (21, 20.5))

    elif name == "goal":
        # 目標進度環 / 標靶
        _fill_and_stroke(QRectF(3.5, 3.5, 17, 17), "ellipse")
        painter.setPen(stroke_pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(QRectF(7.5, 7.5, 9, 9))
        painter.setBrush(primary)
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(QRectF(10.5, 10.5, 3, 3))

    elif name == "counter":
        # 關鍵字計數器 (# 徽章)
        _fill_and_stroke(QRectF(3.5, 3.5, 17, 17), "rrect", 4.5)
        _stroke_only((9.5, 7.5), (8.5, 16.5))
        _stroke_only((15.5, 7.5), (14.5, 16.5))
        _stroke_only((7, 10.2), (17, 10.2))
        _stroke_only((6.5, 13.8), (16.5, 13.8))

    elif name == "chat":
        # 即時聊天室氣泡
        p = QPainterPath()
        p.addRoundedRect(QRectF(3.5, 4.5, 17, 12.5), 3.5, 3.5)
        tail = QPainterPath()
        tail.moveTo(7.5, 17)
        tail.lineTo(5.5, 20.5)
        tail.lineTo(11, 17)
        p = p.united(tail)
        _fill_and_stroke(p, "path")
        _stroke_only((7.5, 9.2), (16.5, 9.2))
        _stroke_only((7.5, 12.6), (13.5, 12.6))

    elif name == "crown":
        # 會員 / 大額皇冠
        p = QPainterPath()
        p.moveTo(3.5, 17.5)
        p.lineTo(4.8, 8)
        p.lineTo(9.2, 11.8)
        p.lineTo(12, 6)
        p.lineTo(14.8, 11.8)
        p.lineTo(19.2, 8)
        p.lineTo(20.5, 17.5)
        p.closeSubpath()
        _fill_and_stroke(p, "path")
        _stroke_only((4.5, 20), (19.5, 20))

    elif name == "settings":
        # 滑桿控制 (外觀設定)
        _stroke_only((4, 7), (20, 7))
        _stroke_only((4, 12), (20, 12))
        _stroke_only((4, 17), (20, 17))
        _fill_and_stroke(QRectF(7, 4.8, 4.4, 4.4), "ellipse")
        _fill_and_stroke(QRectF(13.5, 9.8, 4.4, 4.4), "ellipse")
        _fill_and_stroke(QRectF(8.5, 14.8, 4.4, 4.4), "ellipse")

    elif name == "palette":
        # 畫盤 (編輯外觀)
        p = QPainterPath()
        p.addEllipse(QRectF(3.5, 3.5, 17, 17))
        _fill_and_stroke(p, "path")
        painter.setPen(Qt.NoPen)
        painter.setBrush(primary)
        for cx, cy in ((8.5, 9.5), (12.5, 7.5), (16, 10.5), (9.5, 14.5)):
            painter.drawEllipse(QPointF(cx, cy), 1.35, 1.35)

    elif name == "play":
        # 開啟 / 播放懸浮窗
        p = QPainterPath()
        p.moveTo(6.5, 4.8)
        p.lineTo(19, 12)
        p.lineTo(6.5, 19.2)
        p.closeSubpath()
        _fill_and_stroke(p, "path")

    elif name == "stop":
        # 關閉 / 停止
        _fill_and_stroke(QRectF(5.5, 5.5, 13, 13), "rrect", 2.5)

    elif name == "sparkle":
        # 測試 / 套用特效
        p = QPainterPath()
        p.moveTo(12, 3)
        p.quadTo(12.5, 11.5, 21, 12)
        p.quadTo(12.5, 12.5, 12, 21)
        p.quadTo(11.5, 12.5, 3, 12)
        p.quadTo(11.5, 11.5, 12, 3)
        p.closeSubpath()
        _fill_and_stroke(p, "path")

    elif name == "globe":
        # 語言切換
        _fill_and_stroke(QRectF(3.5, 3.5, 17, 17), "ellipse")
        painter.setPen(stroke_pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(QRectF(8.2, 3.5, 7.6, 17))
        _stroke_only((4, 12), (20, 12))

    elif name == "currency":
        # 即時匯率雙向箭頭 + 圓幣
        _fill_and_stroke(QRectF(4.5, 4.5, 15, 15), "ellipse")
        _stroke_only((12, 7.5), (12, 16.5))
        p = QPainterPath()
        p.moveTo(14.5, 9.5)
        p.cubicTo(14.5, 8, 9.5, 8, 9.5, 10)
        p.cubicTo(9.5, 12, 14.5, 12, 14.5, 14)
        p.cubicTo(14.5, 16, 9.5, 16, 9.5, 14.5)
        painter.setPen(stroke_pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(p)

    elif name == "download":
        # 匯出 / 下載
        _fill_and_stroke(QRectF(4, 15.5, 16, 4.5), "rrect", 1.5)
        _stroke_only((12, 4), (12, 13.5))
        _stroke_only((8.5, 10.5), (12, 14))
        _stroke_only((15.5, 10.5), (12, 14))

    elif name == "upload":
        # 匯入 / 上傳
        _fill_and_stroke(QRectF(4, 15.5, 16, 4.5), "rrect", 1.5)
        _stroke_only((12, 13.5), (12, 4.5))
        _stroke_only((8.5, 8), (12, 4.5))
        _stroke_only((15.5, 8), (12, 4.5))

    elif name == "check":
        # 柔綠勾選確認（按鈕即時回饋用）
        _fill_and_stroke(QRectF(4, 4, 16, 16), "ellipse")
        p = QPainterPath()
        p.moveTo(8.2, 12.2)
        p.lineTo(10.8, 14.8)
        p.lineTo(16.0, 9.4)
        painter.setPen(stroke_pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(p)

    elif name == "plus":
        _fill_and_stroke(QRectF(4, 4, 16, 16), "rrect", 4)
        _stroke_only((12, 8), (12, 16))
        _stroke_only((8, 12), (16, 12))

    elif name == "edit":
        p = QPainterPath()
        p.moveTo(15.5, 4.5)
        p.lineTo(19.5, 8.5)
        p.lineTo(9.2, 18.8)
        p.lineTo(4.5, 19.5)
        p.lineTo(5.2, 14.8)
        p.closeSubpath()
        _fill_and_stroke(p, "path")

    elif name == "trash":
        _fill_and_stroke(QRectF(6, 7.5, 12, 12.5), "rrect", 2)
        _stroke_only((4, 7.5), (20, 7.5))
        _stroke_only((9.5, 4.5), (14.5, 4.5))
        _stroke_only((10, 11), (10, 16.5))
        _stroke_only((14, 11), (14, 16.5))

    elif name == "refresh":
        painter.setPen(stroke_pen)
        painter.setBrush(fill_col)
        painter.drawEllipse(QRectF(4.5, 4.5, 15, 15))
        painter.setBrush(Qt.NoBrush)
        _stroke_only((16.5, 6), (19.5, 6))
        _stroke_only((19.5, 6), (19.5, 9.5))

    elif name == "back":
        _fill_and_stroke(QRectF(3.5, 4.5, 17, 15), "rrect", 4)
        _stroke_only((15.5, 12), (8.5, 12))
        _stroke_only((11.5, 8.8), (8.2, 12))
        _stroke_only((11.5, 15.2), (8.2, 12))

    elif name == "calendar":
        _fill_and_stroke(QRectF(3.5, 5.5, 17, 15), "rrect", 2.5)
        _stroke_only((3.5, 10), (20.5, 10))
        _stroke_only((8, 3.5), (8, 6.5))
        _stroke_only((16, 3.5), (16, 6.5))

    elif name == "alert":
        # 動畫 / 通知鈴鐺
        p = QPainterPath()
        p.moveTo(6, 16.5)
        p.lineTo(6, 11)
        p.quadTo(6, 5, 12, 5)
        p.quadTo(18, 5, 18, 11)
        p.lineTo(18, 16.5)
        p.lineTo(20, 18)
        p.lineTo(4, 18)
        p.closeSubpath()
        _fill_and_stroke(p, "path")
        _stroke_only((10, 20.5), (14, 20.5))

    elif name == "chevron_left":
        _stroke_only((14.5, 6), (8.5, 12))
        _stroke_only((8.5, 12), (14.5, 18))

    elif name == "chevron_right":
        _stroke_only((9.5, 6), (15.5, 12))
        _stroke_only((15.5, 12), (9.5, 18))

    elif name == "chevron_down":
        _fill_and_stroke(QRectF(3.5, 3.5, 17, 17), "rrect", 5)
        _stroke_only((8, 10), (12, 14.5))
        _stroke_only((12, 14.5), (16, 10))

    elif name == "chevron_up":
        _fill_and_stroke(QRectF(3.5, 3.5, 17, 17), "rrect", 5)
        _stroke_only((8, 14), (12, 9.5))
        _stroke_only((12, 9.5), (16, 14))

    elif name == "layers":
        p1 = QPainterPath()
        p1.moveTo(12, 4)
        p1.lineTo(20, 8.5)
        p1.lineTo(12, 13)
        p1.lineTo(4, 8.5)
        p1.closeSubpath()
        _fill_and_stroke(p1, "path")

    elif name == "music":
        # 雙八分音符（歌回控制台）
        _fill_and_stroke(QRectF(4.2, 14.8, 5.2, 4.2), "ellipse")
        _fill_and_stroke(QRectF(14.0, 13.0, 5.2, 4.2), "ellipse")
        _stroke_only((9.2, 16.5), (9.2, 6.2))
        _stroke_only((19.0, 14.8), (19.0, 4.5))
        _stroke_only((9.2, 6.2), (19.0, 4.5))
        _stroke_only((9.2, 9.6), (19.0, 7.9))

    elif name == "mic":
        # 麥克風（演唱 / 伴奏）
        _fill_and_stroke(QRectF(8.5, 3.5, 7, 10.5), "rrect", 3.5)
        p = QPainterPath()
        p.moveTo(5.8, 11.5)
        p.quadTo(5.8, 17.5, 12, 17.5)
        p.quadTo(18.2, 17.5, 18.2, 11.5)
        painter.setPen(stroke_pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(p)
        _stroke_only((12, 17.5), (12, 20.5))
        _stroke_only((8.8, 20.5), (15.2, 20.5))

    elif name == "pause":
        _fill_and_stroke(QRectF(6.5, 5, 4, 14), "rrect", 1.2)
        _fill_and_stroke(QRectF(13.5, 5, 4, 14), "rrect", 1.2)

    elif name == "skip_prev":
        _stroke_only((6, 6), (6, 18))
        p = QPainterPath()
        p.moveTo(18, 6.2)
        p.lineTo(9.2, 12)
        p.lineTo(18, 17.8)
        p.closeSubpath()
        _fill_and_stroke(p, "path")

    elif name == "skip_next":
        _stroke_only((18, 6), (18, 18))
        p = QPainterPath()
        p.moveTo(6, 6.2)
        p.lineTo(14.8, 12)
        p.lineTo(6, 17.8)
        p.closeSubpath()
        _fill_and_stroke(p, "path")

    elif name == "volume":
        # 喇叭與雙聲波（BGM / 音量控制）
        p = QPainterPath()
        p.moveTo(4.2, 9.2)
        p.lineTo(8.2, 9.2)
        p.lineTo(13.2, 5.2)
        p.lineTo(13.2, 18.8)
        p.lineTo(8.2, 14.8)
        p.lineTo(4.2, 14.8)
        p.closeSubpath()
        _fill_and_stroke(p, "path")
        painter.setPen(stroke_pen)
        painter.setBrush(Qt.NoBrush)
        w1 = QPainterPath()
        w1.moveTo(16.0, 9.2)
        w1.quadTo(18.0, 12.0, 16.0, 14.8)
        painter.drawPath(w1)
        w2 = QPainterPath()
        w2.moveTo(18.4, 6.8)
        w2.quadTo(21.4, 12.0, 18.4, 17.2)
        painter.drawPath(w2)

    elif name == "copy":
        _fill_and_stroke(QRectF(8.5, 8.5, 11, 11.5), "rrect", 2.2)
        p = QPainterPath()
        p.moveTo(15.5, 8.5)
        p.lineTo(15.5, 5.8)
        p.quadTo(15.5, 4.5, 14.2, 4.5)
        p.lineTo(5.8, 4.5)
        p.quadTo(4.5, 4.5, 4.5, 5.8)
        p.lineTo(4.5, 14.2)
        p.quadTo(4.5, 15.5, 5.8, 15.5)
        p.lineTo(8.5, 15.5)
        painter.setPen(stroke_pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(p)
        painter.setPen(stroke_pen)
        painter.setBrush(Qt.NoBrush)
        p2 = QPainterPath()
        p2.moveTo(4, 13)
        p2.lineTo(12, 17.5)
        p2.lineTo(20, 13)
        painter.drawPath(p2)

    elif name == "sun":
        # 淺色模式太陽圖示
        _fill_and_stroke(QRectF(7.5, 7.5, 9, 9), "ellipse")
        for p1, p2 in (
            ((12, 2.8), (12, 5.0)),
            ((12, 19.0), (12, 21.2)),
            ((2.8, 12), (5.0, 12)),
            ((19.0, 12), (21.2, 12)),
            ((5.5, 5.5), (7.0, 7.0)),
            ((17.0, 17.0), (18.5, 18.5)),
            ((18.5, 5.5), (17.0, 7.0)),
            ((7.0, 17.0), (5.5, 18.5)),
        ):
            _stroke_only(p1, p2)

    elif name == "moon":
        # 深色模式弦月圖示
        mp = QPainterPath()
        mp.moveTo(15.2, 4.2)
        mp.cubicTo(9.8, 4.6, 5.8, 9.2, 6.2, 14.5)
        mp.cubicTo(6.6, 19.3, 11.1, 22.0, 15.9, 20.6)
        mp.cubicTo(17.9, 20.0, 19.5, 18.7, 20.4, 17.0)
        mp.cubicTo(16.2, 17.6, 12.2, 14.7, 11.7, 10.4)
        mp.cubicTo(11.4, 7.9, 12.7, 5.6, 15.2, 4.2)
        mp.closeSubpath()
        _fill_and_stroke(mp, "path")

    else:
        _fill_and_stroke(QRectF(4, 4, 16, 16), "ellipse")


def get_duotone_pixmap(
    name: str,
    size: int = 20,
    tone: str = "blue",
    primary: str = "",
    secondary: str = "",
) -> QPixmap:
    orig_primary = primary
    orig_secondary = secondary
    mode = _ICON_THEME_MODE
    if not primary or not secondary:
        table = DUOTONE_PRESETS_LIGHT if mode == "light" else DUOTONE_PRESETS
        p_def, s_def = table.get(tone, table["blue"])
        primary = primary or p_def
        secondary = secondary or s_def

    cache = _pixmap_cache_light if mode == "light" else _pixmap_cache_dark
    key = f"{mode}_{name}_{size}_{primary}_{secondary}"
    cached = cache.get(key)
    if cached is not None:
        _PIXMAP_CACHE_KEY_TO_SPEC[int(cached.cacheKey())] = (name, size, tone, orig_primary, orig_secondary)
        return cached

    # 以 2x 超取樣繪製確保高 DPI 螢幕邊緣極度銳利
    hi = max(24, int(size) * 2)
    pix = QPixmap(hi, hi)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing, True)
    _draw_icon_shape(painter, name, float(hi), QColor(primary), QColor(secondary))
    painter.end()

    out = pix.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    cache.set(key, out)
    _PIXMAP_CACHE_KEY_TO_SPEC[int(out.cacheKey())] = (name, size, tone, orig_primary, orig_secondary)
    return out


class _ThemeAwareDuotoneIconEngine(QIconEngine):
    """自適應深／淺主題的向量圖示引擎：每次繪製自動取用當下主題色票，切換介面即時換色。"""

    def __init__(self, name: str, size: int, tone: str, primary: str = "", secondary: str = ""):
        super().__init__()
        self._name = name
        self._size = max(10, int(size))
        self._tone = tone
        self._primary = primary
        self._secondary = secondary

    def clone(self) -> QIconEngine:
        return _ThemeAwareDuotoneIconEngine(self._name, self._size, self._tone, self._primary, self._secondary)

    def pixmap(self, size: QSize, mode: QIcon.Mode, state: QIcon.State) -> QPixmap:
        side = max(10, min(size.width(), size.height()) if (size.width() > 0 and size.height() > 0) else self._size)
        base = get_duotone_pixmap(
            self._name,
            size=side,
            tone=self._tone,
            primary=self._primary,
            secondary=self._secondary,
        )
        if mode == QIcon.Disabled:
            faded = QPixmap(base.size())
            faded.fill(Qt.transparent)
            p = QPainter(faded)
            p.setOpacity(0.42)
            p.drawPixmap(0, 0, base)
            p.end()
            return faded
        return base

    def paint(self, painter: QPainter, rect, mode: QIcon.Mode, state: QIcon.State) -> None:
        side = max(10, min(rect.width(), rect.height()))
        pm = self.pixmap(QSize(side, side), mode, state)
        x = rect.x() + (rect.width() - pm.width()) // 2
        y = rect.y() + (rect.height() - pm.height()) // 2
        painter.drawPixmap(x, y, pm)


def get_duotone_icon(
    name: str,
    size: int = 20,
    tone: str = "blue",
    primary: str = "",
    secondary: str = "",
) -> QIcon:
    key = f"dyn_ic_{name}_{size}_{tone}_{primary}_{secondary}"
    cached = _icon_cache.get(key)
    if cached is not None:
        return cached
    icon = QIcon(_ThemeAwareDuotoneIconEngine(name, size, tone, primary, secondary))
    _icon_cache.set(key, icon)
    return icon
