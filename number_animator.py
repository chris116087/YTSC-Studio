import math
import re
import time
from typing import Optional, Tuple

from PyQt5.QtCore import QRectF, Qt, QTimer
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QPainter
from PyQt5.QtWidgets import QLabel

ANIM_STYLE_OPTIONS = [
    ("roll", "滾輪翻轉"),
    ("bounce", "彈跳縮放 (+飄字)"),
    ("count", "數字跳動累加"),
    ("none", "關閉動畫"),
]

ANIM_STYLE_DURATIONS = {
    "roll": 0.46,
    "bounce": 0.54,
    "count": 0.52,
    "none": 0.0,
}


def ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


class AnimatedNumberState:
    """管理單一數值的動畫狀態（支援滾輪翻轉、彈跳縮放、數字累加，無動畫時零耗能）"""

    def __init__(self, initial_value: int = 0):
        self.initialized = False
        self.old_value = int(initial_value)
        self.target_value = int(initial_value)
        self.current_float = float(initial_value)
        self.delta = 0
        self.progress = 1.0
        self.is_animating = False
        self.start_time = 0.0
        self.duration = 0.45

    def set_target(self, new_val: int, style: str = "roll", force_replay: bool = False) -> bool:
        """更新目標值；若需要啟動動畫則回傳 True"""
        new_val = int(new_val)
        if not self.initialized:
            self.initialized = True
            self.old_value = new_val
            self.target_value = new_val
            self.current_float = float(new_val)
            self.delta = 0
            self.progress = 1.0
            self.is_animating = False
            return False

        if new_val == self.target_value and not force_replay:
            return self.is_animating

        dur = ANIM_STYLE_DURATIONS.get(style, 0.45)
        if style == "none" or dur <= 0:
            self.old_value = new_val
            self.target_value = new_val
            self.current_float = float(new_val)
            self.delta = 0
            self.progress = 1.0
            self.is_animating = False
            return False

        # 若連續快速觸發（例如聊天室刷早安），從當前視覺數值無縫銜接
        if force_replay:
            if style == "count":
                step = max(5, abs(self.delta) or 5)
            else:
                step = max(1, abs(self.delta) or 1)
            if new_val > 0:
                self.old_value = max(0, new_val - step)
                self.target_value = new_val
            else:
                # 當計數為 0 時預覽，改以虛擬增量示範跳動／翻轉效果（結束後自動回到 0）
                self.old_value = 0
                self.target_value = step
                self._replay_snap_back = 0
                self.delta = self.target_value - self.old_value
                self.duration = dur
                self.start_time = time.monotonic()
                self.progress = 0.0
                self.is_animating = True
                return True
        else:
            self._replay_snap_back = None
            self.old_value = int(round(self.current_float)) if style == "count" else self.target_value

        self._replay_snap_back = None
        self.target_value = new_val
        self.delta = self.target_value - self.old_value
        self.duration = dur
        self.start_time = time.monotonic()
        self.progress = 0.0
        self.is_animating = True
        return True

    def tick(self) -> bool:
        """推進一幀動畫；動畫仍在進行時回傳 True，結束時回傳 False"""
        if not self.is_animating:
            return False
        elapsed = time.monotonic() - self.start_time
        if elapsed >= self.duration:
            snap = getattr(self, "_replay_snap_back", None)
            if snap is not None:
                self.target_value = int(snap)
                self._replay_snap_back = None
            self.progress = 1.0
            self.current_float = float(self.target_value)
            self.old_value = self.target_value
            self.is_animating = False
            return False

        self.progress = max(0.0, min(1.0, elapsed / self.duration))
        eased = ease_out_cubic(self.progress)
        self.current_float = self.old_value + (self.target_value - self.old_value) * eased
        return True

    def display_int(self) -> int:
        if not self.is_animating:
            return self.target_value
        return int(round(self.current_float))


def _format_num(val: int, use_commas: bool) -> str:
    return f"{val:,}" if use_commas else str(val)


def _draw_text_with_shadow(
    painter: QPainter,
    rect: QRectF,
    align: int,
    text: str,
    text_color: QColor,
    enable_shadow: bool,
    shadow_offset: Tuple[int, int] = (2, 2),
) -> None:
    if enable_shadow:
        shadow_col = QColor(0, 0, 0, text_color.alpha())
        painter.setPen(shadow_col)
        painter.drawText(rect.translated(shadow_offset[0], shadow_offset[1]), align, text)
    painter.setPen(text_color)
    painter.drawText(rect, align, text)


def draw_animated_number(
    painter: QPainter,
    rect: QRectF,
    state: AnimatedNumberState,
    style: str,
    font: QFont,
    text_color: QColor,
    prefix: str = "",
    suffix: str = "",
    use_commas: bool = False,
    align_center: bool = False,
    enable_shadow: bool = True,
) -> None:
    """
    在指定矩形內繪製帶動畫效果的「前綴 + 數字 + 後綴」文字。
    支援 roll（逐位數滾輪翻轉）、bounce（彈跳縮放 + 飄字）、count（平滑累加）、none（無動畫）。
    """
    painter.save()
    painter.setFont(font)
    fm = QFontMetrics(font)
    line_h = fm.height()

    # 非動畫狀態或關閉動畫：直接繪製最終文字
    if not state.is_animating or style == "none":
        full_text = f"{prefix}{_format_num(state.target_value, use_commas)}{suffix}"
        align = Qt.AlignCenter if align_center else (Qt.AlignLeft | Qt.AlignVCenter)
        _draw_text_with_shadow(painter, rect, align, full_text, text_color, enable_shadow)
        painter.restore()
        return

    t = state.progress

    # ==========================================================
    # 風格 1：數字跳動累加 (count) — 數字累加同時帶俐落向上跳躍與柔和微亮強調，即使 +1 也清晰可見
    # ==========================================================
    if style == "count":
        cur_num_str = _format_num(state.display_int(), use_commas)
        pre_w = fm.horizontalAdvance(prefix)
        num_w = fm.horizontalAdvance(cur_num_str)
        suf_w = fm.horizontalAdvance(suffix)
        total_w = pre_w + num_w + suf_w

        start_x = rect.x() + (rect.width() - total_w) / 2.0 if align_center else rect.x()
        base_y = rect.y() + (rect.height() - line_h) / 2.0

        if prefix:
            _draw_text_with_shadow(
                painter, QRectF(start_x, base_y, pre_w + 4, line_h), Qt.AlignLeft | Qt.AlignVCenter, prefix, text_color, enable_shadow
            )
        if suffix:
            _draw_text_with_shadow(
                painter,
                QRectF(start_x + pre_w + num_w, base_y, suf_w + 4, line_h),
                Qt.AlignLeft | Qt.AlignVCenter,
                suffix,
                text_color,
                enable_shadow,
            )

        # 阻尼彈跳弧線：起跳明確、落地回彈俐落（無論 +1 或 +100 都明顯跳動）
        hop_env = math.sin(math.pi * min(1.0, t * 1.15)) if t < 0.87 else -0.18 * math.sin(math.pi * (t - 0.87) / 0.13)
        jump_px = max(7.0, line_h * 0.28) * hop_env
        stretch_y = 1.0 + 0.10 * max(0.0, hop_env)
        squash_x = 1.0 - 0.04 * max(0.0, hop_env)

        # 跳動瞬間微幅提亮數字顏色增加視覺回饋
        flash = max(0.0, 1.0 - t * 1.6)
        num_col = QColor(
            min(255, int(text_color.red() + (255 - text_color.red()) * 0.28 * flash)),
            min(255, int(text_color.green() + (255 - text_color.green()) * 0.28 * flash)),
            min(255, int(text_color.blue() + (255 - text_color.blue()) * 0.20 * flash)),
            text_color.alpha(),
        )

        cx = start_x + pre_w + num_w * 0.5
        cy = base_y + line_h * 0.5 - jump_px
        painter.save()
        painter.translate(cx, cy)
        painter.scale(squash_x, stretch_y)
        num_rect = QRectF(-num_w * 0.5, -line_h * 0.5, num_w + 6, line_h)
        _draw_text_with_shadow(painter, num_rect, Qt.AlignLeft | Qt.AlignVCenter, cur_num_str, num_col, enable_shadow)
        painter.restore()
        painter.restore()
        return

    # ==========================================================
    # 風格 2：彈跳縮放 + 飄出 +delta 特效 (bounce)
    # ==========================================================
    if style == "bounce":
        num_str = _format_num(state.target_value, use_commas)
        pre_w = fm.horizontalAdvance(prefix)
        num_w = fm.horizontalAdvance(num_str)
        suf_w = fm.horizontalAdvance(suffix)
        total_w = pre_w + num_w + suf_w

        start_x = rect.x() + (rect.width() - total_w) / 2.0 if align_center else rect.x()
        base_y = rect.y() + (rect.height() - line_h) / 2.0

        # 前綴與後綴靜態繪製
        if prefix:
            _draw_text_with_shadow(
                painter, QRectF(start_x, base_y, pre_w + 4, line_h), Qt.AlignLeft | Qt.AlignVCenter, prefix, text_color, enable_shadow
            )
        if suffix:
            _draw_text_with_shadow(
                painter,
                QRectF(start_x + pre_w + num_w, base_y, suf_w + 4, line_h),
                Qt.AlignLeft | Qt.AlignVCenter,
                suffix,
                text_color,
                enable_shadow,
            )

        # 數字本體彈跳縮放（先放大 1.32 倍再回彈）
        scale = 1.0 + 0.32 * math.sin(math.pi * ease_out_cubic(t))
        cx = start_x + pre_w + num_w / 2.0
        cy = base_y + line_h / 2.0

        painter.save()
        painter.translate(cx, cy)
        painter.scale(scale, scale)
        num_rect = QRectF(-num_w / 2.0, -line_h / 2.0, num_w + 6, line_h)
        _draw_text_with_shadow(painter, num_rect, Qt.AlignLeft | Qt.AlignVCenter, num_str, text_color, enable_shadow)
        painter.restore()

        # 飄出 +1 / +金額 浮字
        if state.delta != 0:
            sign = "+" if state.delta > 0 else "-"
            delta_txt = f"{sign}{_format_num(abs(state.delta), use_commas)}"
            delta_font = QFont(font.family(), max(11, int(font.pointSize() * 0.62)), QFont.Bold)
            painter.setFont(delta_font)
            dfm = QFontMetrics(delta_font)
            dw = dfm.horizontalAdvance(delta_txt) + 6
            dh = dfm.height()

            alpha = int(255 * max(0.0, 1.0 - (t ** 1.4)))
            rise = ease_out_cubic(t) * max(22.0, line_h * 0.75)
            dx = start_x + pre_w + num_w + 4
            dy = base_y - rise * 0.65 - dh * 0.15

            delta_col = QColor("#a6e3a1" if state.delta > 0 else "#f38ba8")
            delta_col.setAlpha(alpha)
            _draw_text_with_shadow(
                painter, QRectF(dx, dy, dw, dh), Qt.AlignLeft | Qt.AlignVCenter, delta_txt, delta_col, enable_shadow, (1, 1)
            )

        painter.restore()
        return

    # ==========================================================
    # 風格 3：逐位數滾輪翻轉 (roll / Odometer)
    # ==========================================================
    old_str = _format_num(state.old_value, use_commas)
    new_str = _format_num(state.target_value, use_commas)
    eased = ease_out_cubic(t)
    direction = -1.0 if state.target_value >= state.old_value else 1.0

    pre_w = fm.horizontalAdvance(prefix)
    new_num_w = fm.horizontalAdvance(new_str)
    suf_w = fm.horizontalAdvance(suffix)
    total_w = pre_w + new_num_w + suf_w

    start_x = rect.x() + (rect.width() - total_w) / 2.0 if align_center else rect.x()
    base_y = rect.y() + (rect.height() - line_h) / 2.0

    # 1. 前綴與後綴
    if prefix:
        _draw_text_with_shadow(
            painter, QRectF(start_x, base_y, pre_w + 4, line_h), Qt.AlignLeft | Qt.AlignVCenter, prefix, text_color, enable_shadow
        )
    if suffix:
        _draw_text_with_shadow(
            painter,
            QRectF(start_x + pre_w + new_num_w, base_y, suf_w + 4, line_h),
            Qt.AlignLeft | Qt.AlignVCenter,
            suffix,
            text_color,
            enable_shadow,
        )

    # 2. 右對齊逐位數比對：只滾動有變動的位數！
    max_len = max(len(old_str), len(new_str))
    old_padded = old_str.rjust(max_len, " ")
    new_padded = new_str.rjust(max_len, " ")

    clip_rect = QRectF(start_x + pre_w - 4, base_y - 2, new_num_w + 12, line_h + 4)
    painter.save()
    painter.setClipRect(clip_rect)

    cur_x = start_x + pre_w
    travel = line_h * 0.92
    for ch_old, ch_new in zip(old_padded, new_padded):
        if ch_new == " ":
            continue
        cw = fm.horizontalAdvance(ch_new)
        if ch_old == ch_new:
            _draw_text_with_shadow(
                painter, QRectF(cur_x, base_y, cw + 4, line_h), Qt.AlignLeft | Qt.AlignVCenter, ch_new, text_color, enable_shadow
            )
        else:
            # 舊字元滑出並淡出
            if ch_old != " ":
                old_col = QColor(text_color)
                old_col.setAlpha(int(text_color.alpha() * max(0.0, 1.0 - eased)))
                old_y = base_y + direction * travel * eased
                _draw_text_with_shadow(
                    painter, QRectF(cur_x, old_y, cw + 4, line_h), Qt.AlignLeft | Qt.AlignVCenter, ch_old, old_col, enable_shadow
                )
            # 新字元從反方向滑入並淡入
            new_col = QColor(text_color)
            new_col.setAlpha(int(text_color.alpha() * min(1.0, eased * 1.15)))
            new_y = base_y - direction * travel * (1.0 - eased)
            _draw_text_with_shadow(
                painter, QRectF(cur_x, new_y, cw + 4, line_h), Qt.AlignLeft | Qt.AlignVCenter, ch_new, new_col, enable_shadow
            )
        cur_x += cw

    painter.restore()
    painter.restore()


# ==========================================================
# 首頁頻道儀表板專用：支援「萬 / K / M / 千分位」的平滑跳動數字標籤
# ==========================================================
def parse_formatted_metric(text: str) -> Optional[Tuple[str, float, int, bool, str]]:
    """
    解析類似 '1.23萬'、'12,345'、'580'、'2.4K' 的字串。
    回傳 (prefix, numeric_val, decimals, has_comma, suffix)，若無法解析則回傳 None。
    """
    if not text:
        return None
    m = re.match(r"^([^\d\-]*)([\d,]+(?:\.(\d+))?)(.*)$", text.strip())
    if not m:
        return None
    prefix, num_str, dec_part, suffix = m.groups()
    try:
        val = float(num_str.replace(",", ""))
    except ValueError:
        return None
    decimals = len(dec_part) if dec_part else 0
    has_comma = "," in num_str
    return prefix, val, decimals, has_comma, suffix


class AnimatedMetricLabel(QLabel):
    """首頁儀表板專用的平滑滾動數字 QLabel（載入或更新頻道統計時自動從舊值滾動到新值）"""

    def __init__(self, initial_text: str = "-", parent=None):
        super().__init__(initial_text, parent)
        self._start_val = 0.0
        self._target_val = 0.0
        self._has_value = False
        self._prefix = ""
        self._suffix = ""
        self._decimals = 0
        self._has_comma = False
        self._start_time = 0.0
        self._duration = 0.75

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._on_tick)
        self._raw_text = initial_text

    def set_animated_text(self, text: str, force_from_zero: bool = False) -> None:
        self._raw_text = text
        try:
            from ui_animations import is_animations_enabled
            anim_on = is_animations_enabled()
        except Exception:
            anim_on = True

        parsed = parse_formatted_metric(text)
        if parsed is None or not anim_on:
            self._timer.stop()
            self._has_value = parsed is not None
            if parsed is not None:
                self._prefix, self._target_val, self._decimals, self._has_comma, self._suffix = parsed
            self.setText(text)
            return

        prefix, target_val, decimals, has_comma, suffix = parsed
        self._prefix = prefix
        self._suffix = suffix
        self._decimals = decimals
        self._has_comma = has_comma

        if self._has_value and abs(target_val - self._target_val) < 1e-6 and not force_from_zero:
            self.setText(text)
            return

        self._start_val = 0.0 if (force_from_zero or not self._has_value) else self._target_val
        self._target_val = target_val
        self._has_value = True
        self._start_time = time.monotonic()

        if not self._timer.isActive():
            self._timer.start(16)
        self._on_tick()

    def replay(self) -> None:
        """切換分頁回到本頁時，讓數字從 0 重新輕快跳動一次"""
        if self._has_value and self._raw_text and self._raw_text != "-":
            self.set_animated_text(self._raw_text, force_from_zero=True)

    def _format_current(self, val: float) -> str:
        if self._decimals > 0:
            fmt = f"{{:,.{self._decimals}f}}" if self._has_comma else f"{{:.{self._decimals}f}}"
            return f"{self._prefix}{fmt.format(val)}{self._suffix}"
        iv = int(round(val))
        num_str = f"{iv:,}" if self._has_comma else str(iv)
        return f"{self._prefix}{num_str}{self._suffix}"

    def _on_tick(self) -> None:
        elapsed = time.monotonic() - self._start_time
        if elapsed >= self._duration:
            self._timer.stop()
            self.setText(self._format_current(self._target_val))
            return
        t = ease_out_cubic(elapsed / self._duration)
        cur = self._start_val + (self._target_val - self._start_val) * t
        self.setText(self._format_current(cur))
