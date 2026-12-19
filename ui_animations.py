import math
import re
import weakref
from typing import Optional

from PyQt5.QtCore import QEasingCurve, QEvent, QObject, QPoint, QPropertyAnimation, QRectF, Qt, QTimer, QVariantAnimation
from PyQt5.QtGui import QColor, QPainter, QPen
from PyQt5.QtWidgets import QFrame, QGraphicsOpacityEffect, QLabel, QProgressBar, QPushButton, QWidget

# ==========================================
# 全域介面動畫開關（可於設定切換，關閉時零耗能直接到位）
# ==========================================
_ANIMATIONS_ENABLED: bool = True


def is_animations_enabled() -> bool:
    return _ANIMATIONS_ENABLED


def set_animations_enabled(enabled: bool) -> None:
    global _ANIMATIONS_ENABLED
    _ANIMATIONS_ENABLED = bool(enabled)


# ==========================================
# 1. 左側導覽列滑動發光指示條 (Sliding Pill Indicator)
# ==========================================
class SidebarNavIndicator(QWidget):
    """附著於側邊欄左側的圓角滑動指示條，切換分頁時以 OutCubic 平滑移動與換色"""

    def __init__(self, parent: QWidget, color: str = "#ecebe8"):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self._color = QColor(color)
        self.setFixedSize(3, 24)
        self._anim: Optional[QPropertyAnimation] = None
        self._target_btn: Optional[QWidget] = None
        self.hide()

    def move_to_button(self, btn: QWidget, color_hex: Optional[str] = None, animate: bool = True) -> None:
        if btn is None:
            return
        self._target_btn = btn
        if color_hex:
            self._color = QColor(color_hex)
            self.update()

        btn_pos = btn.pos()
        target_h = max(18, min(26, btn.height() - 16))
        self.setFixedHeight(target_h)
        target_x = btn_pos.x() + 1
        target_y = btn_pos.y() + (btn.height() - target_h) // 2
        target_pt = QPoint(target_x, target_y)

        if self._anim is not None:
            try:
                self._anim.stop()
            except RuntimeError:
                pass
            self._anim = None

        if not self.isVisible() or not animate or not _ANIMATIONS_ENABLED:
            self.move(target_pt)
            self.show()
            self.raise_()
            return

        self.show()
        self.raise_()
        anim = QPropertyAnimation(self, b"pos", self)
        anim.setDuration(220)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.setStartValue(self.pos())
        anim.setEndValue(target_pt)
        self._anim = anim
        anim.start()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        p.setPen(Qt.NoPen)
        p.setBrush(self._color)
        p.drawRect(QRectF(0, 0, self.width(), self.height()))


# ==========================================
# 2. 分頁淡入轉場（播完自動卸除 Effect 維持字體銳利）
# ==========================================
def animate_page_fade(widget: QWidget, duration_ms: int = 190) -> None:
    if widget is None or not _ANIMATIONS_ENABLED:
        return
    try:
        old_anim = getattr(widget, "_fade_anim", None)
        if old_anim is not None:
            try:
                old_anim.stop()
            except RuntimeError:
                pass
        eff = QGraphicsOpacityEffect(widget)
        eff.setOpacity(0.18)
        widget.setGraphicsEffect(eff)

        anim = QPropertyAnimation(eff, b"opacity", widget)
        anim.setDuration(duration_ms)
        anim.setStartValue(0.18)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.OutCubic)

        w_ref = weakref.ref(widget)

        def _cleanup():
            w = w_ref()
            if w is not None:
                try:
                    if w.graphicsEffect() is eff:
                        w.setGraphicsEffect(None)
                except RuntimeError:
                    pass

        anim.finished.connect(_cleanup)
        widget._fade_anim = anim
        anim.start()
    except RuntimeError:
        pass


# ==========================================
# 3. 手風琴平滑展開 / 收合動畫
# ==========================================
def animate_accordion_toggle(container: QWidget, expand: bool, duration_ms: int = 210) -> None:
    if container is None:
        return
    old_anim = getattr(container, "_acc_anim", None)
    if old_anim is not None:
        try:
            old_anim.stop()
        except RuntimeError:
            pass
        container._acc_anim = None

    if not _ANIMATIONS_ENABLED:
        container.setMaximumHeight(16777215 if expand else 0)
        container.setVisible(expand)
        return

    if expand:
        container.setMaximumHeight(16777215)
        container.setVisible(True)
        container.adjustSize()
        target_h = max(1, container.sizeHint().height())
        container.setMaximumHeight(0)
        start_h, end_h = 0, target_h
    else:
        start_h = max(1, container.height())
        end_h = 0

    anim = QPropertyAnimation(container, b"maximumHeight", container)
    anim.setDuration(duration_ms)
    anim.setEasingCurve(QEasingCurve.OutCubic)
    anim.setStartValue(start_h)
    anim.setEndValue(end_h)

    c_ref = weakref.ref(container)

    def _on_done():
        c = c_ref()
        if c is None:
            return
        try:
            if expand:
                c.setMaximumHeight(16777215)
            else:
                c.setVisible(False)
                c.setMaximumHeight(16777215)
        except RuntimeError:
            pass

    anim.finished.connect(_on_done)
    container._acc_anim = anim
    anim.start()


# ==========================================
# 4. 通用數字滾動（Count-Up）與進度條平滑滑動
# ==========================================
_PRIMARY_NUM_RE = re.compile(r"^([^\d\-]*)(-?[\d,]+(?:\.(\d+))?)(.*)$")


def animate_metric_text(
    label: QLabel,
    target_text: str,
    duration_ms: int = 420,
    from_zero: bool = True,
) -> None:
    """讓任何含主數值的 QLabel（如 'NT$ 12,340'、'85% (6/7 場)'、'144 則'）以 OutCubic 平滑跳動"""
    if label is None:
        return
    old_anim = getattr(label, "_num_anim", None)
    if old_anim is not None:
        try:
            old_anim.stop()
        except RuntimeError:
            pass
        label._num_anim = None

    if not _ANIMATIONS_ENABLED or not target_text:
        label.setText(target_text)
        return

    m = _PRIMARY_NUM_RE.match(target_text.strip())
    if not m:
        label.setText(target_text)
        return

    prefix, num_str, dec_part, suffix = m.groups()
    try:
        target_val = float(num_str.replace(",", ""))
    except ValueError:
        label.setText(target_text)
        return

    if abs(target_val) < 1e-9:
        label.setText(target_text)
        return

    decimals = len(dec_part) if dec_part else 0
    has_comma = "," in num_str
    start_val = 0.0 if from_zero else float(getattr(label, "_last_anim_val", 0.0))
    label._last_anim_val = target_val

    anim = QVariantAnimation(label)
    anim.setDuration(duration_ms)
    anim.setEasingCurve(QEasingCurve.OutCubic)
    anim.setStartValue(start_val)
    anim.setEndValue(target_val)

    lbl_ref = weakref.ref(label)

    def _on_val(val):
        lbl = lbl_ref()
        if lbl is None:
            return
        try:
            fval = float(val)
            if decimals > 0:
                fmt = f"{{:,.{decimals}f}}" if has_comma else f"{{:.{decimals}f}}"
                lbl.setText(f"{prefix}{fmt.format(fval)}{suffix}")
            else:
                iv = int(round(fval))
                n_txt = f"{iv:,}" if has_comma else str(iv)
                lbl.setText(f"{prefix}{n_txt}{suffix}")
        except RuntimeError:
            pass

    def _on_fin():
        lbl = lbl_ref()
        if lbl is not None:
            try:
                lbl.setText(target_text)
            except RuntimeError:
                pass

    anim.valueChanged.connect(_on_val)
    anim.finished.connect(_on_fin)
    label._num_anim = anim
    anim.start()


def animate_progress_value(
    bar: QProgressBar,
    target_val: int,
    start_val: int = 0,
    duration_ms: int = 440,
) -> None:
    """讓 QProgressBar 從 start_val 平滑滑動到 target_val"""
    if bar is None:
        return
    old_anim = getattr(bar, "_prog_anim", None)
    if old_anim is not None:
        try:
            old_anim.stop()
        except RuntimeError:
            pass
        bar._prog_anim = None

    target_i = max(bar.minimum(), min(bar.maximum(), int(target_val)))
    if not _ANIMATIONS_ENABLED or target_i == start_val:
        bar.setValue(target_i)
        return

    bar.setValue(start_val)
    anim = QVariantAnimation(bar)
    anim.setDuration(duration_ms)
    anim.setEasingCurve(QEasingCurve.OutCubic)
    anim.setStartValue(int(start_val))
    anim.setEndValue(target_i)

    b_ref = weakref.ref(bar)

    def _on_val(v):
        b = b_ref()
        if b is not None:
            try:
                b.setValue(int(round(float(v))))
            except RuntimeError:
                pass

    anim.valueChanged.connect(_on_val)
    bar._prog_anim = anim
    anim.start()


# ==========================================
# 5. 監聽狀態呼吸光暈圓點 (Breathing Pulse Dot)
# ==========================================
class BreathingStatusDot(QWidget):
    """平時靜止低耗能；連線監聽中時柔和呼吸脈動的小狀態圓點"""

    def __init__(self, color: str = "#64708a", active: bool = False, size: int = 14, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._color = QColor(color)
        self._active = False
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(40)  # ~25 FPS 輕量繪製
        self._timer.timeout.connect(self._tick)
        self.set_state(color, active)

    def set_state(self, color: str, active: bool) -> None:
        self._color = QColor(color)
        self._active = bool(active)
        if self._active and _ANIMATIONS_ENABLED:
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()
            self._phase = 0.0
        self.update()

    def _tick(self) -> None:
        if not _ANIMATIONS_ENABLED or not self._active:
            self._timer.stop()
            self._phase = 0.0
            self.update()
            return
        self._phase = (self._phase + 0.11) % (math.pi * 2.0)
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        cx, cy = self.width() / 2.0, self.height() / 2.0

        if self._active and _ANIMATIONS_ENABLED:
            wave = 0.5 + 0.5 * math.sin(self._phase)  # 0.0 .. 1.0
            halo_r = 3.6 + wave * 3.0
            halo_col = QColor(self._color)
            halo_col.setAlpha(int(18 + (1.0 - wave) * 62))
            p.setBrush(halo_col)
            p.drawEllipse(QRectF(cx - halo_r, cy - halo_r, halo_r * 2, halo_r * 2))

        core_r = 3.4
        p.setBrush(self._color)
        p.drawEllipse(QRectF(cx - core_r, cy - core_r, core_r * 2, core_r * 2))


# ==========================================
# 6. 監看聊天室新訊息邊框柔和亮起再淡回 (Flash Highlight)
# ==========================================
def animate_card_border_flash(
    card: QFrame,
    object_name: str,
    bg_hex: str,
    rest_border_hex: str,
    flash_border_hex: str,
    duration_ms: int = 680,
    left_border_hex: Optional[str] = None,
    radius: int = 0,
) -> None:
    if card is None or not _ANIMATIONS_ENABLED:
        return
    c_start = QColor(flash_border_hex)
    c_end = QColor(rest_border_hex)

    anim = QVariantAnimation(card)
    anim.setDuration(duration_ms)
    anim.setEasingCurve(QEasingCurve.OutCubic)
    anim.setStartValue(0.0)
    anim.setEndValue(1.0)

    c_ref = weakref.ref(card)

    def _on_step(val):
        w = c_ref()
        if w is None:
            return
        t = max(0.0, min(1.0, float(val)))
        r = int(c_start.red() + (c_end.red() - c_start.red()) * t)
        g = int(c_start.green() + (c_end.green() - c_start.green()) * t)
        b = int(c_start.blue() + (c_end.blue() - c_start.blue()) * t)
        cur_hex = f"#{r:02x}{g:02x}{b:02x}"
        left_css = f" border-left: 3px solid {left_border_hex};" if left_border_hex else ""
        try:
            w.setStyleSheet(
                f"QFrame#{object_name} {{ background-color: {bg_hex}; border: 1px solid {cur_hex};{left_css} border-radius: {radius}px; }}"
                "QLabel { border: none; background: transparent; }"
            )
        except RuntimeError:
            pass

    anim.valueChanged.connect(_on_step)
    card._flash_anim = anim
    anim.start()


# ==========================================
# 7. 按鈕內即時小勾勾回饋 (Inline Checkmark Feedback)
# ==========================================
def flash_button_success(
    btn: QPushButton,
    done_text: str = " 已完成",
    duration_ms: int = 1250,
    icon_size: int = 15,
) -> None:
    """點擊儲存／複製／備份成功時，按鈕內直接短暫亮出柔綠小勾勾與完成文字，1.25 秒後恢復原狀"""
    if btn is None:
        return
    try:
        from icons import get_duotone_icon

        # 若連點多次，保留最初的原始文字與圖示，不覆寫成「已完成」
        if not hasattr(btn, "_orig_btn_state"):
            btn._orig_btn_state = (btn.text(), btn.icon(), btn.styleSheet())

        orig_text, orig_icon, orig_ss = btn._orig_btn_state

        old_timer = getattr(btn, "_flash_btn_timer", None)
        if old_timer is not None:
            try:
                old_timer.stop()
            except RuntimeError:
                pass

        btn.setText(done_text)
        btn.setIcon(get_duotone_icon("check", icon_size, "green"))
        btn.setStyleSheet(
            "QPushButton { background-color: #1f2b24; color: #c8decf; "
            "border: 1px solid #496656; border-radius: 0px; padding: 6px 12px; font-weight: 500; }"
        )

        btn_ref = weakref.ref(btn)
        timer = QTimer(btn)
        timer.setSingleShot(True)

        def _restore():
            b = btn_ref()
            if b is None:
                return
            try:
                b.setText(orig_text)
                b.setIcon(orig_icon)
                b.setStyleSheet(orig_ss)
                if hasattr(b, "_orig_btn_state"):
                    delattr(b, "_orig_btn_state")
            except RuntimeError:
                pass

        timer.timeout.connect(_restore)
        btn._flash_btn_timer = timer
        timer.start(max(600, int(duration_ms)))
    except RuntimeError:
        pass


# ==========================================
# 8. 卡片懸停邊框與底色平滑漸亮 (Smooth Hover Glow)
# ==========================================
class _CardHoverGlowFilter(QObject):
    def __init__(
        self,
        card: QFrame,
        object_name: str,
        base_bg: str,
        hover_bg: str,
        base_border: str,
        hover_border: str,
        radius: int = 12,
        extra_css: str = "QLabel { border: none; background: transparent; }",
    ):
        super().__init__(card)
        self._card_ref = weakref.ref(card)
        self._obj = object_name
        self._raw_base_bg = base_bg.lower()
        self._c_bg0 = QColor(base_bg)
        self._c_bg1 = QColor(hover_bg)
        self._c_bd0 = QColor(base_border)
        self._c_bd1 = QColor(hover_border)
        self._radius = radius
        self._extra = extra_css
        self._t = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(155)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._apply_t)

    def refresh_theme(self) -> None:
        self._apply_t(self._t)

    def _apply_t(self, val) -> None:
        card = self._card_ref()
        if card is None:
            return
        self._t = max(0.0, min(1.0, float(val)))
        t = self._t

        try:
            from theme import is_light_theme
            light = is_light_theme()
        except Exception:
            light = False

        if light:
            is_crust = self._raw_base_bg in ("#121417", "#131518", "#16181c", "#17191d")
            c_bg0 = QColor("#f7f5f0" if is_crust else "#ffffff")
            c_bg1 = QColor("#efece4" if is_crust else "#f6f3ec")
            c_bd0 = QColor("#d6d2c8")
            c_bd1 = QColor("#999386")
        else:
            c_bg0 = self._c_bg0
            c_bg1 = self._c_bg1
            c_bd0 = self._c_bd0
            c_bd1 = self._c_bd1

        def _mix(c0: QColor, c1: QColor) -> str:
            r = int(c0.red() + (c1.red() - c0.red()) * t)
            g = int(c0.green() + (c1.green() - c0.green()) * t)
            b = int(c0.blue() + (c1.blue() - c0.blue()) * t)
            return f"#{r:02x}{g:02x}{b:02x}"

        bg_hex = _mix(c_bg0, c_bg1)
        bd_hex = _mix(c_bd0, c_bd1)
        try:
            card.setStyleSheet(
                f"QFrame#{self._obj} {{ background-color: {bg_hex}; border: 1px solid {bd_hex}; "
                f"border-radius: {self._radius}px; }} {self._extra}"
            )
        except RuntimeError:
            pass

    def eventFilter(self, obj, event) -> bool:
        et = event.type()
        if et == QEvent.Enter:
            self._anim.stop()
            if _ANIMATIONS_ENABLED:
                self._anim.setStartValue(self._t)
                self._anim.setEndValue(1.0)
                self._anim.start()
            else:
                self._apply_t(1.0)
        elif et == QEvent.Leave:
            self._anim.stop()
            if _ANIMATIONS_ENABLED:
                self._anim.setStartValue(self._t)
                self._anim.setEndValue(0.0)
                self._anim.start()
            else:
                self._apply_t(0.0)
        return False


def install_hover_glow(
    card: QFrame,
    object_name: str,
    base_bg: str = "#1e2025",
    hover_bg: str = "#24272e",
    base_border: str = "#2b2f36",
    hover_border: str = "#4b515e",
    radius: int = 0,
    extra_css: str = "QLabel { border: none; background: transparent; }",
) -> None:
    """為 QFrame 卡片安裝 155ms 平滑懸停邊框與底色漸亮微互動（藝廊 0px 直角風格）"""
    if card is None:
        return
    card.setObjectName(object_name)
    # 統一覆寫舊藍色系預設值與圓角，確保全程式保持藝廊畫冊極簡直角
    _remapped_bg = {"#1c1f2e": "#1e2025", "#161822": "#17191d", "#11131b": "#131518"}
    _remapped_hov = {"#222638": "#24272e", "#1e2233": "#22252b", "#202436": "#24272e"}
    _remapped_bd = {"#262b3d": "#2b2f36", "#23283a": "#2b2f36", "#455378": "#4b515e"}
    base_bg = _remapped_bg.get(base_bg.lower(), base_bg)
    hover_bg = _remapped_hov.get(hover_bg.lower(), hover_bg)
    base_border = _remapped_bd.get(base_border.lower(), base_border)
    hover_border = _remapped_bd.get(hover_border.lower(), hover_border)
    flt = _CardHoverGlowFilter(card, object_name, base_bg, hover_bg, base_border, hover_border, 0, extra_css)
    card.installEventFilter(flt)
    card._hover_glow_filter = flt
    flt._apply_t(0.0)


# ==========================================
# 9. 分段控制滑動指示塊 (Segmented Sliding Block)
# ==========================================
class SegmentedSlidingPill(QWidget):
    """附著於分段按鈕列底層的滑動選中直角塊，點擊日／月／年時平滑橫向滑動"""

    def __init__(
        self,
        parent: QWidget,
        bg_hex: str = "#262930",
        border_hex: str = "#4a4f5c",
        radius: int = 0,
    ):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self._bg = QColor("#262930" if bg_hex.lower() == "#2c3b57" else bg_hex)
        self._border = QColor("#4a4f5c" if border_hex.lower() == "#465b82" else border_hex)
        self._radius = 0
        self._anim: Optional[QPropertyAnimation] = None
        self._target_btn: Optional[QWidget] = None
        self.lower()
        self.hide()

    def move_to_button(self, btn: QWidget, animate: bool = True) -> None:
        if btn is None:
            return
        self._target_btn = btn
        target_geo = btn.geometry()
        if target_geo.width() <= 0 or target_geo.height() <= 0:
            return

        if self._anim is not None:
            try:
                self._anim.stop()
            except RuntimeError:
                pass
            self._anim = None

        if not self.isVisible() or not animate or not _ANIMATIONS_ENABLED:
            self.setGeometry(target_geo)
            self.lower()
            self.show()
            return

        self.lower()
        self.show()
        anim = QPropertyAnimation(self, b"geometry", self)
        anim.setDuration(200)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.setStartValue(self.geometry())
        anim.setEndValue(target_geo)
        self._anim = anim
        anim.start()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        try:
            from theme import is_light_theme
            light = is_light_theme()
        except Exception:
            light = False
        bg = QColor("#e2dfd6") if light else self._bg
        bd = QColor("#b8b3a8") if light else self._border
        p.setBrush(bg)
        p.setPen(QPen(bd, 1.0))
        p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0), self._radius, self._radius)
