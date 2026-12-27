import os
import re
import threading
import weakref

from PyQt5.QtCore import QEasingCurve, QPoint, QPropertyAnimation, QRectF, Qt, QTimer, pyqtSignal, pyqtSlot
from PyQt5.QtGui import (
    QColor,
    QIcon,
    QImage,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PyQt5.QtWidgets import (
    QColorDialog,
    QDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QSpinBox,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from card_renderer import CardRenderer
from config import ICON_FILE
from ui_animations import is_animations_enabled
from utils import BoundedLRUCache, get_http_session, get_pretty_test_avatar

_thumb_cache = BoundedLRUCache(maxsize=250)


class NoFocusItemDelegate(QStyledItemDelegate):
    """移除表格與清單選取時的虛線焦點外框（解決圖一選取出現虛線框問題）"""

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        opt.state &= ~QStyle.State_HasFocus
        super().paint(painter, opt, index)


class ViewerNameDelegate(QStyledItemDelegate):
    """觀眾清單名稱渲染器：主名稱亮色在前，會員顯示質感標籤膠囊，備註以較淡顏色跟在後方，且無選取虛線框"""

    REMARK_ROLE = Qt.UserRole + 10
    MEMBER_ROLE = Qt.UserRole + 11
    MEMBER_TIER_ROLE = Qt.UserRole + 12
    TAGS_ROLE = Qt.UserRole + 13

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        opt.state &= ~QStyle.State_HasFocus
        self.initStyleOption(opt, index)

        name_text = opt.text
        remark_text = (index.data(self.REMARK_ROLE) or "").strip()
        is_member = bool(index.data(self.MEMBER_ROLE))
        member_tier = (index.data(self.MEMBER_TIER_ROLE) or "").strip()
        tags_data = index.data(self.TAGS_ROLE) or []

        # 先讓 Qt 繪製背景（含 hover 與選取高亮）但跳過預設文字
        opt.text = ""
        style = opt.widget.style() if opt.widget else None
        if style:
            style.drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = opt.rect.adjusted(8, 0, -8, 0)
        font = opt.font
        painter.setFont(font)
        fm = painter.fontMetrics()

        is_selected = bool(opt.state & QStyle.State_Selected)
        try:
            from theme import is_light_theme, remap_tag_colors_for_theme
            light = is_light_theme()
        except Exception:
            light = False
            remap_tag_colors_for_theme = None

        if light:
            name_color = QColor("#14171d") if is_selected else QColor("#1b1d22")
            remark_color = QColor("#4d5360") if is_selected else QColor("#6b6f78")
        else:
            name_color = QColor("#eef3fc") if is_selected else QColor("#d6deeb")
            remark_color = QColor("#b0bdd6") if is_selected else QColor("#8a98b5")

        # 預估會員標籤寬度（去掉刺眼皇冠 Emoji，改用極簡柔和綠點 + 細緻膠囊）
        badge_text = ""
        badge_w = 0
        badge_font = opt.font
        if is_member:
            short_tier = member_tier if (member_tier and member_tier not in ("會員", "Member") and len(member_tier) <= 8) else "會員"
            badge_text = short_tier
            badge_font = opt.font.__class__(opt.font)
            badge_font.setPointSize(max(8, opt.font.pointSize() - 2))
            badge_font.setBold(True)
            painter.setFont(badge_font)
            bfm = painter.fontMetrics()
            badge_w = bfm.horizontalAdvance(badge_text) + 22
            painter.setFont(font)

        cur_x = rect.x()
        right_edge = rect.right()

        # 1. 畫主名稱
        reserve_right = (badge_w + 8 if is_member else 0) + (min(fm.horizontalAdvance(f"  {remark_text}"), rect.width() // 3) if remark_text else 0)
        avail_name_w = max(48, (right_edge - cur_x) - reserve_right)
        elided_name = fm.elidedText(name_text, Qt.ElideRight, avail_name_w)
        name_w = fm.horizontalAdvance(elided_name)

        painter.setPen(name_color)
        painter.drawText(cur_x, rect.y(), name_w + 4, rect.height(), Qt.AlignLeft | Qt.AlignVCenter, elided_name)
        cur_x += name_w + 6

        # 2. 若為會員，緊跟名稱後畫出極簡 0px 直角線框標籤
        if is_member and (right_edge - cur_x) >= badge_w:
            bh = min(19, max(16, rect.height() - 12))
            by = rect.y() + (rect.height() - bh) / 2.0
            b_rect = QRectF(cur_x, by, badge_w, bh)
            painter.setPen(QPen(QColor("#89b29a" if light else "#436352"), 1))
            painter.setBrush(QColor("#e3f0e8" if light else "#1a2620"))
            painter.drawRect(b_rect)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#2a6b47" if light else "#90b09b"))
            painter.drawRect(QRectF(cur_x + 6, by + (bh - 4) / 2.0, 4, 4))
            painter.setFont(badge_font)
            painter.setPen(QColor("#1e5938" if light else "#b8d4c2"))
            painter.drawText(QRectF(cur_x + 13, by, badge_w - 17, bh), Qt.AlignCenter, badge_text)
            painter.setFont(font)
            cur_x += badge_w + 5

        # 2.5. 觀眾標籤（0px 直角線框，最多顯示前 2 個避免擠壓）
        if tags_data:
            tag_font = opt.font.__class__(opt.font)
            tag_font.setPointSize(max(8, opt.font.pointSize() - 2))
            tag_font.setBold(False)
            bh = min(19, max(15, rect.height() - 11))
            by = rect.y() + (rect.height() - bh) / 2.0
            for t_item in list(tags_data)[:2]:
                if isinstance(t_item, (list, tuple)) and len(t_item) == 4:
                    t_label, t_bg, t_bd, t_fg = t_item
                else:
                    t_label, t_bg, t_bd, t_fg = str(t_item), "#1e2025", "#3c414d", "#c8c6c2"
                if light and remap_tag_colors_for_theme is not None:
                    t_bg, t_bd, t_fg = remap_tag_colors_for_theme(t_bg, t_bd, t_fg, "light")
                painter.setFont(tag_font)
                tw = painter.fontMetrics().horizontalAdvance(t_label) + 12
                if (right_edge - cur_x) < tw + 4:
                    break
                t_rect = QRectF(cur_x, by, tw, bh)
                painter.setPen(QPen(QColor(t_bd), 1))
                painter.setBrush(QColor(t_bg))
                painter.drawRect(t_rect)
                painter.setPen(QColor(t_fg))
                painter.drawText(t_rect, Qt.AlignCenter, t_label)
                cur_x += tw + 4
            painter.setFont(font)

        # 3. 備註以較淡顏色跟在後方
        if remark_text:
            rem_avail = max(0, right_edge - cur_x)
            if rem_avail > 14:
                remark_display = f" {remark_text}"
                elided_rem = fm.elidedText(remark_display, Qt.ElideRight, rem_avail)
                painter.setPen(remark_color)
                painter.drawText(cur_x, rect.y(), rem_avail, rect.height(), Qt.AlignLeft | Qt.AlignVCenter, elided_rem)

        painter.restore()


class AsyncThumbnailLabel(QLabel):
    """非同步網路圖片縮圖元件（具 LRU 快取與銷毀保護，避免關閉視窗後崩潰）"""

    image_data_loaded = pyqtSignal(str, bytes)

    def __init__(self, w: int, h: int, radius: int = 6, parent=None):
        super().__init__(parent)
        self.setFixedSize(w, h)
        self.setStyleSheet(
            f"background-color: #16181c; border: 1px solid #2b2f36; border-radius: {radius}px;"
        )
        self.target_w = w
        self.target_h = h
        self.radius = radius
        self._current_url = ""
        self._alive = True
        self.destroyed.connect(self._on_destroyed)
        self.image_data_loaded.connect(self.set_image_from_bytes)

    def _on_destroyed(self) -> None:
        self._alive = False

    def load_image(self, url: str) -> None:
        if not url:
            return
        self._current_url = url
        cache_key = f"{url}_{self.target_w}_{self.target_h}_{self.radius}"
        cached = _thumb_cache.get(cache_key)
        if cached is not None:
            self.setPixmap(cached)
            return

        self_ref = weakref.ref(self)

        def _fetch_task():
            try:
                r = get_http_session().get(url, timeout=5)
                if r.status_code == 200 and r.content:
                    inst = self_ref()
                    if inst is not None and inst._alive:
                        try:
                            inst.image_data_loaded.emit(url, r.content)
                        except RuntimeError:
                            pass
            except Exception:
                pass

        threading.Thread(target=_fetch_task, daemon=True).start()

    @pyqtSlot(str, bytes)
    def set_image_from_bytes(self, url: str, data: bytes) -> None:
        if not self._alive or url != self._current_url:
            return
        cache_key = f"{url}_{self.target_w}_{self.target_h}_{self.radius}"
        pix = _thumb_cache.get(cache_key)
        if pix is None:
            img = QImage()
            if img.loadFromData(data):
                src_pix = QPixmap.fromImage(img).scaled(
                    self.target_w,
                    self.target_h,
                    Qt.KeepAspectRatioByExpanding,
                    Qt.SmoothTransformation,
                )
                out_pix = QPixmap(self.target_w, self.target_h)
                out_pix.fill(Qt.transparent)
                painter = QPainter(out_pix)
                painter.setRenderHint(QPainter.Antialiasing, True)
                painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
                path = QPainterPath()
                path.addRoundedRect(0, 0, self.target_w, self.target_h, self.radius, self.radius)
                painter.setClipPath(path)
                x_off = (self.target_w - src_pix.width()) // 2
                y_off = (self.target_h - src_pix.height()) // 2
                painter.drawPixmap(x_off, y_off, src_pix)
                painter.end()
                _thumb_cache.set(cache_key, out_pix)
                pix = out_pix

        if pix is not None:
            try:
                self.setPixmap(pix)
            except RuntimeError:
                pass


_TOAST_LEADING_EMOJI_RE = re.compile(r"^[✅🎉🚀📦⚠️❌⚪🟢🟡🔴🗑️👑💬🌱✨📌🔔]+\s*")


def _parse_toast_tone_and_text(raw_text: str):
    """根據原始訊息自動辨識低飽和色調，並精簡掉多餘的開頭符號"""
    s = (raw_text or "").strip()
    tone = "info"
    if s.startswith(("❌", "🔴")):
        tone = "error"
    elif s.startswith(("⚠️", "🟡")):
        tone = "warn"
    elif s.startswith(("✅", "🎉", "🟢", "👑")):
        tone = "success"
    cleaned = _TOAST_LEADING_EMOJI_RE.sub("", s).strip() or s
    return tone, cleaned


class ToastNotification(QLabel):
    """極簡柔和莫蘭迪單軌提示框：自動替換不疊滿畫面、低亮度邊框、滑入淡出動畫"""

    active_toasts = []
    _TONE_BARS = {
        "info": "#c8b9a6",
        "success": "#90b09b",
        "warn": "#cbb899",
        "error": "#b8828b",
    }

    def __init__(self, text: str, parent=None, duration_ms: int = 2200, replace: bool = True):
        tone, clean_text = _parse_toast_tone_and_text(text)

        # 單軌防洗版：若同一個父視窗已有顯示中的提示框，直接平滑更新文字並重設計時，不疊加大量彈窗
        if replace and parent is not None:
            alive = []
            reused = None
            for t in ToastNotification.active_toasts:
                try:
                    if t.parent() is parent and t.isVisible() and not getattr(t, "_closing", False):
                        if reused is None:
                            reused = t
                        alive.append(t)
                except RuntimeError:
                    pass
            ToastNotification.active_toasts = alive
            if reused is not None:
                super().__init__(parent)
                self.hide()
                self.deleteLater()
                reused.update_toast(clean_text, tone=tone, duration_ms=duration_ms)
                return

        super().__init__(clean_text, parent)
        self._closing = False
        self._in_anim_pos = None
        self._in_anim_op = None
        self._out_anim = None
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.close_toast)

        self.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._apply_style(tone)
        self.adjustSize()
        self._reposition(parent)

        ToastNotification.active_toasts.append(self)

        self._opacity_eff = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._opacity_eff)

        if is_animations_enabled():
            target_pos = self.pos()
            self._opacity_eff.setOpacity(0.0)
            self.move(target_pos.x() + 14, target_pos.y())
            self.show()
            self.raise_()

            self._in_anim_pos = QPropertyAnimation(self, b"pos", self)
            self._in_anim_pos.setDuration(190)
            self._in_anim_pos.setEasingCurve(QEasingCurve.OutCubic)
            self._in_anim_pos.setStartValue(self.pos())
            self._in_anim_pos.setEndValue(target_pos)

            self._in_anim_op = QPropertyAnimation(self._opacity_eff, b"opacity", self)
            self._in_anim_op.setDuration(190)
            self._in_anim_op.setEasingCurve(QEasingCurve.OutCubic)
            self._in_anim_op.setStartValue(0.0)
            self._in_anim_op.setEndValue(1.0)

            self._in_anim_pos.start()
            self._in_anim_op.start()
        else:
            self._opacity_eff.setOpacity(1.0)
            self.show()
            self.raise_()

        self._hide_timer.start(max(1200, int(duration_ms)))

    def _apply_style(self, tone: str) -> None:
        bar_col = self._TONE_BARS.get(tone, "#627aa8")
        try:
            from theme import is_light_theme
            light = is_light_theme()
        except Exception:
            light = False
        if light:
            self.setStyleSheet(
                f"""
                background-color: rgba(255, 255, 255, 248);
                color: #1b1d22;
                font-size: 13px;
                font-weight: 600;
                padding: 8px 16px;
                border-radius: 0px;
                border: 1px solid #cbc6ba;
                border-left: 3px solid {bar_col};
                """
            )
        else:
            self.setStyleSheet(
                f"""
                background-color: rgba(22, 25, 37, 238);
                color: #d6deeb;
                font-size: 13px;
                font-weight: 600;
                padding: 8px 16px;
                border-radius: 0px;
                border: 1px solid #30343d;
                border-left: 3px solid {bar_col};
                """
            )

    def _reposition(self, parent) -> None:
        if not parent:
            return
        max_w = max(200, min(460, parent.width() - 48))
        self.setMaximumWidth(max_w)
        self.adjustSize()
        x_pos = max(12, parent.width() - self.width() - 24)
        y_pos = max(12, parent.height() - self.height() - 22)
        self.move(x_pos, y_pos)

    def update_toast(self, clean_text: str, tone: str = "info", duration_ms: int = 2200) -> None:
        self._closing = False
        if self._out_anim is not None:
            try:
                self._out_anim.stop()
            except RuntimeError:
                pass
            self._out_anim = None
        self._apply_style(tone)
        self.setText(clean_text)
        self._reposition(self.parent())
        if hasattr(self, "_opacity_eff") and self._opacity_eff is not None:
            self._opacity_eff.setOpacity(1.0)
        self.show()
        self.raise_()
        self._hide_timer.start(max(1200, int(duration_ms)))

    def close_toast(self) -> None:
        if self._closing:
            return
        self._closing = True
        self._hide_timer.stop()

        def _finalize():
            if self in ToastNotification.active_toasts:
                ToastNotification.active_toasts.remove(self)
            try:
                self.close()
                self.deleteLater()
            except RuntimeError:
                pass

        if is_animations_enabled() and hasattr(self, "_opacity_eff") and self._opacity_eff is not None:
            self._out_anim = QPropertyAnimation(self._opacity_eff, b"opacity", self)
            self._out_anim.setDuration(200)
            self._out_anim.setEasingCurve(QEasingCurve.OutCubic)
            self._out_anim.setStartValue(self._opacity_eff.opacity())
            self._out_anim.setEndValue(0.0)
            self._out_anim.finished.connect(_finalize)
            self._out_anim.start()
        else:
            _finalize()


class LabeledSliderWidget(QWidget):
    valueChanged = pyqtSignal(int)

    def __init__(self, label_text: str, min_val: int, max_val: int, default_val: int):
        super().__init__()
        self.setObjectName("ytsc_labeled_slider")
        self.setStyleSheet("#ytsc_labeled_slider { background: transparent; }")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        top_layout = QHBoxLayout()
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(8)
        self.label = QLabel(label_text)
        self.label.setStyleSheet("color: #a8a6a1; font-weight: 500; font-size: 12px; background: transparent;")

        self.spin = QSpinBox()
        self.spin.setRange(min_val, max_val)
        self.spin.setValue(int(default_val))
        self.spin.setKeyboardTracking(True)
        self.spin.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.spin.setFixedHeight(26)
        w_spin = 90 if (abs(max_val) >= 1000 or abs(min_val) >= 1000) else 78
        self.spin.setFixedWidth(w_spin)

        top_layout.addWidget(self.label)
        top_layout.addStretch(1)
        top_layout.addWidget(self.spin)

        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(min_val, max_val)
        self.slider.setValue(int(default_val))
        self.slider.setFixedHeight(16)

        layout.addLayout(top_layout)
        layout.addWidget(self.slider)

        self.slider.valueChanged.connect(self.spin.setValue)
        self.spin.valueChanged.connect(self.slider.setValue)
        self.spin.valueChanged.connect(self.valueChanged.emit)

    def value(self) -> int:
        return self.spin.value()

    def setValue(self, val) -> None:
        safe_val = int(float(val))
        self.spin.blockSignals(True)
        self.slider.blockSignals(True)
        self.spin.setValue(safe_val)
        self.slider.setValue(safe_val)
        self.spin.blockSignals(False)
        self.slider.blockSignals(False)


class GradientBarWidget(QWidget):
    gradientChanged = pyqtSignal(list)
    MARGIN = 8

    def __init__(self, stops=None, parent=None):
        super().__init__(parent)
        self.setFixedHeight(38)
        self.setMinimumWidth(180)
        raw = stops if stops else [[0.0, "#99e5ff"], [1.0, "#ff99ff"]]
        self.stops = sorted([[float(p), str(c)] for p, c in raw], key=lambda x: x[0])
        self.dragging_index = -1

    def set_stops(self, stops) -> None:
        if stops:
            self.stops = sorted([[float(p), str(c)] for p, c in stops], key=lambda x: x[0])
            self.update()

    def get_stops(self) -> list:
        return [[p, c] for p, c in self.stops]

    def _x_to_ratio(self, x: float) -> float:
        span = max(1, self.width() - self.MARGIN * 2)
        return max(0.0, min(1.0, (x - self.MARGIN) / span))

    def _ratio_to_x(self, ratio: float) -> float:
        span = max(1, self.width() - self.MARGIN * 2)
        return self.MARGIN + ratio * span

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        w = self.width()
        bar_rect = QRectF(self.MARGIN, 6, max(1, w - self.MARGIN * 2), 18)
        grad = QLinearGradient(bar_rect.topLeft(), bar_rect.topRight())
        for pos, col in self.stops:
            grad.setColorAt(max(0.0, min(1.0, pos)), QColor(col))
        painter.setPen(Qt.NoPen)
        painter.setBrush(grad)
        painter.drawRoundedRect(bar_rect, 4, 4)
        painter.setPen(QPen(QColor("#ffffff"), 1))
        painter.drawRoundedRect(bar_rect, 4, 4)

        for i, (pos, col) in enumerate(self.stops):
            px = self._ratio_to_x(pos)
            py = 26
            marker_rect = QRectF(px - 5, py - 2, 10, 10)
            painter.setBrush(QColor(col))
            painter.setPen(QPen(QColor("#ffff00"), 2) if i == self.dragging_index else QPen(QColor("#ffffff"), 1))
            painter.drawRect(marker_rect)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        x, y = event.pos().x(), event.pos().y()
        pos_ratio = self._x_to_ratio(x)
        for i, (pos, _col) in enumerate(self.stops):
            px = self._ratio_to_x(pos)
            if abs(x - px) <= 8 and y >= 22:
                if event.button() == Qt.RightButton and len(self.stops) > 2:
                    self.stops.pop(i)
                    self.gradientChanged.emit(self.get_stops())
                elif event.button() == Qt.LeftButton:
                    self.dragging_index = i
                self.update()
                return

        if 4 <= y <= 36 and event.button() == Qt.LeftButton:
            default_col = self.stops[0][1] if self.stops else "#ffffff"
            c = QColorDialog.getColor(QColor(default_col), self, "選擇漸層色標顏色")
            if c.isValid():
                self.stops.append([pos_ratio, c.name()])
                self.stops.sort(key=lambda s: s[0])
                self.gradientChanged.emit(self.get_stops())
                self.update()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        x, y = event.pos().x(), event.pos().y()
        for i, (pos, col) in enumerate(self.stops):
            px = self._ratio_to_x(pos)
            if abs(x - px) <= 10 and y >= 20:
                c = QColorDialog.getColor(QColor(col), self, "雙擊更改色標顏色")
                if c.isValid():
                    self.stops[i][1] = c.name()
                    self.gradientChanged.emit(self.get_stops())
                    self.update()
                return

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self.dragging_index != -1 and (event.buttons() & Qt.LeftButton):
            pos_ratio = self._x_to_ratio(event.pos().x())
            target_stop = self.stops[self.dragging_index]
            target_stop[0] = pos_ratio
            self.stops.sort(key=lambda s: s[0])
            self.dragging_index = self.stops.index(target_stop)
            self.gradientChanged.emit(self.get_stops())
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self.dragging_index = -1


class InfoHelpButton(QPushButton):
    """低飽和莫蘭迪語法說明按鈕（點擊彈出精緻深色變數指南視窗）"""

    def __init__(self, main_app):
        super().__init__("?")
        self.main_app = main_app
        self.setFixedSize(24, 24)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("點擊查看範本可用變數與範例")
        self.setStyleSheet(
            """
            QPushButton {
                background-color: #1c2030;
                color: #9cb8f0;
                border: 1px solid #353d56;
                border-radius: 0px;
                font-weight: bold;
                font-size: 12px;
                padding: 0px;
            }
            QPushButton:hover {
                background-color: #29334d;
                border-color: #5b74a3;
                color: #e6eefc;
            }
            """
        )
        self.clicked.connect(self.show_dialog)

    def show_dialog(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle(f"[設定] {self.main_app.get_text('syntax_title')}")
        dlg.setFixedWidth(380)
        if os.path.exists(ICON_FILE):
            dlg.setWindowIcon(QIcon(ICON_FILE))
        dlg.setStyleSheet(
            "QDialog { background-color: #17191d; color: #d6deeb; }"
            "QLabel { background: transparent; border: none; }"
        )

        root = QVBoxLayout(dlg)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        lbl_h = QLabel("範本可用變數指南")
        lbl_h.setStyleSheet("font-size: 15px; font-weight: bold; color: #eef3fc;")
        lbl_sub = QLabel("在文案範本中放入以下變數，系統會自動帶入實際資料：")
        lbl_sub.setStyleSheet("font-size: 12px; color: #8c9ab5;")
        root.addWidget(lbl_h)
        root.addWidget(lbl_sub)

        box = QFrame()
        box.setStyleSheet(
            "QFrame { background-color: #14161a; border: 1px solid #2b2f36; border-radius: 0px; }"
        )
        bv = QVBoxLayout(box)
        bv.setContentsMargins(12, 10, 12, 10)
        bv.setSpacing(8)

        items = [
            ("{name}", "觀眾暱稱", "#9cb8f0"),
            ("{amount}", "贊助金額／贈訂份數", "#e8cf94"),
            ("{msg}", "觀眾留言內容（含貼圖）", "#8fd4ae"),
            ("{time}", "會員續訂或訂閱時長", "#c7b3eb"),
        ]
        for code, desc, col in items:
            row = QHBoxLayout()
            row.setSpacing(10)
            chip = QLabel(code)
            chip.setFixedWidth(78)
            chip.setAlignment(Qt.AlignCenter)
            chip.setStyleSheet(
                f"background-color: #1c2030; color: {col}; border: 1px solid #2f3750; "
                "border-radius: 0px; padding: 3px 6px; font-family: Consolas, monospace; "
                "font-size: 12px; font-weight: bold;"
            )
            dl = QLabel(desc)
            dl.setStyleSheet("color: #cfd8e8; font-size: 12px;")
            row.addWidget(chip)
            row.addWidget(dl, 1)
            bv.addLayout(row)
        root.addWidget(box)

        ex_box = QFrame()
        ex_box.setStyleSheet(
            "QFrame { background-color: #1e2025; border: 1px solid #2a3147; border-radius: 0px; }"
        )
        ev = QVBoxLayout(ex_box)
        ev.setContentsMargins(12, 9, 12, 9)
        ev.setSpacing(4)
        ex_t = QLabel("範例寫法（按 Enter 直接換行）")
        ex_t.setStyleSheet("font-size: 11px; font-weight: bold; color: #8c9ab5;")
        ex_c = QLabel("感謝 {name} 贊助 {amount}\n{msg}")
        ex_c.setStyleSheet("font-size: 12px; color: #dce5f5; font-family: 'Microsoft JhengHei UI';")
        ev.addWidget(ex_t)
        ev.addWidget(ex_c)
        root.addWidget(ex_box)

        btn_ok = QPushButton("知道了")
        btn_ok.setFixedHeight(32)
        btn_ok.setCursor(Qt.PointingHandCursor)
        btn_ok.setStyleSheet(
            "QPushButton { background-color: #2c3b57; color: #dce7ff; border: 1px solid #445980; "
            "border-radius: 0px; font-weight: bold; font-size: 12px; }"
            "QPushButton:hover { background-color: #364869; }"
        )
        btn_ok.clicked.connect(dlg.accept)
        root.addWidget(btn_ok)
        dlg.exec_()


class CardPreviewCanvasWidget(QWidget):
    def __init__(self, main_app, is_high_tier_preview: bool = False, compact: bool = False):
        super().__init__()
        self.main_app = main_app
        self.is_high_tier_preview = is_high_tier_preview
        self.compact = compact
        self.dragging_target = None
        self.drag_start_pos = QPoint(0, 0)
        self.update_size()

    def get_offsets(self):
        cfg = self.main_app.get_active_profile()
        card_w = cfg.get("card_width", 440)
        card_h = cfg.get("card_height", 150)
        return (self.width() - card_w) / 2, (self.height() - card_h) / 2

    def update_size(self) -> None:
        cfg = self.main_app.get_active_profile()
        cw = int(cfg.get("card_width", 440))
        ch = int(cfg.get("card_height", 150))
        pad_l, pad_t, pad_r, pad_b = CardRenderer._compute_sticker_padding(
            {"is_high_tier": self.is_high_tier_preview}, cfg, cw, ch
        )
        base_pad_w = 120 if self.compact else 200
        base_pad_h = 40 if self.compact else 200
        pad_w = max(base_pad_w, min(360, 2 * max(pad_l, pad_r) + 20))
        pad_h = max(base_pad_h, min(320, 2 * max(pad_t, pad_b) + 20))
        self.setFixedSize(cw + pad_w, ch + pad_h)

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.LeftButton:
            return
        offset_x, offset_y = self.get_offsets()
        cx = event.pos().x() - offset_x
        cy = event.pos().y() - offset_y
        cfg = self.main_app.get_active_profile()

        stickers = cfg.get("stickers", [])
        for i in reversed(range(len(stickers))):
            st = stickers[i]
            if (st.get("only_high") and not self.is_high_tier_preview) or st.get("locked", False):
                continue
            sz = st.get("size", 96)
            rect = QRectF(st.get("x", 320), st.get("y", 10), sz, sz)
            if rect.contains(cx, cy):
                self.dragging_target = ("sticker", i)
                self.drag_start_pos = QPoint(int(cx - st.get("x", 320)), int(cy - st.get("y", 10)))
                self.main_app.select_sticker_row_safe(i)
                return

        avatar_rect = QRectF(
            cfg.get("avatar_x", 33),
            cfg.get("avatar_y", 53),
            cfg.get("avatar_size", 72),
            cfg.get("avatar_size", 72),
        )
        title_rect = QRectF(cfg.get("title_x", 169), cfg.get("title_y", 11), 150, 30)
        body_rect = QRectF(
            cfg.get("body_x", 140),
            cfg.get("body_y", 54),
            cfg.get("body_w", 249),
            cfg.get("body_h", 99),
        )

        if avatar_rect.contains(cx, cy):
            self.dragging_target = "avatar"
            self.drag_start_pos = QPoint(int(cx - cfg.get("avatar_x", 33)), int(cy - cfg.get("avatar_y", 53)))
        elif title_rect.contains(cx, cy):
            self.dragging_target = "title"
            self.drag_start_pos = QPoint(int(cx - cfg.get("title_x", 169)), int(cy - cfg.get("title_y", 11)))
        elif body_rect.contains(cx, cy):
            self.dragging_target = "body"
            self.drag_start_pos = QPoint(int(cx - cfg.get("body_x", 140)), int(cy - cfg.get("body_y", 54)))
        else:
            self.dragging_target = None

    def mouseMoveEvent(self, event) -> None:
        if not self.dragging_target or not (event.buttons() & Qt.LeftButton):
            return
        offset_x, offset_y = self.get_offsets()
        cx = event.pos().x() - offset_x
        cy = event.pos().y() - offset_y
        cfg = self.main_app.get_active_profile()

        if isinstance(self.dragging_target, tuple) and self.dragging_target[0] == "sticker":
            idx = self.dragging_target[1]
            stickers = cfg.get("stickers", [])
            if 0 <= idx < len(stickers) and not stickers[idx].get("locked", False):
                stickers[idx]["x"] = int(cx - self.drag_start_pos.x())
                stickers[idx]["y"] = int(cy - self.drag_start_pos.y())
                self.main_app.sync_sticker_sliders_safe(stickers[idx]["x"], stickers[idx]["y"])
        elif self.dragging_target == "avatar":
            cfg["avatar_x"] = max(0, int(cx - self.drag_start_pos.x()))
            cfg["avatar_y"] = max(0, int(cy - self.drag_start_pos.y()))
            self.main_app.sync_sliders_from_config()
        elif self.dragging_target == "title":
            cfg["title_x"] = int(cx - self.drag_start_pos.x())
            cfg["title_y"] = max(0, int(cy - self.drag_start_pos.y()))
            self.main_app.sync_sliders_from_config()
        elif self.dragging_target == "body":
            cfg["body_x"] = max(0, int(cx - self.drag_start_pos.x()))
            cfg["body_y"] = max(0, int(cy - self.drag_start_pos.y()))
            self.main_app.sync_sliders_from_config()

        self.main_app.refresh_all_previews()

    def mouseReleaseEvent(self, event) -> None:
        if self.dragging_target is not None:
            self.dragging_target = None
            self.main_app.save_config()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        cfg = self.main_app.get_active_profile()
        card_w = cfg.get("card_width", 440)
        card_h = cfg.get("card_height", 150)

        bg_list = cfg.get("bg_list", [])
        use_default = cfg.get("use_default_avatar", False)
        default_avatar = cfg.get("default_avatar_path", "")
        avatar_to_use = (
            default_avatar
            if (use_default and default_avatar)
            else get_pretty_test_avatar(1 if self.is_high_tier_preview else 0)
        )

        is_editor_canvas = (
            (hasattr(self.main_app, "preview_canvas") and self is self.main_app.preview_canvas)
            or (
                hasattr(self.main_app, "dialog_preview_canvas")
                and self is self.main_app.dialog_preview_canvas
                and not self.is_high_tier_preview
            )
        )
        selected_row = (
            self.main_app.card_list_widget.currentRow()
            if hasattr(self.main_app, "card_list_widget")
            else -1
        )

        if (
            hasattr(self.main_app, "preview_canvas")
            and self is self.main_app.preview_canvas
            and getattr(self.main_app, "_preview_template_mode", False)
            and hasattr(self.main_app, "build_preview_card_for_current_template")
        ):
            card = self.main_app.build_preview_card_for_current_template(avatar_to_use)
        elif is_editor_canvas and 0 <= selected_row < len(self.main_app.cards):
            card = self.main_app.cards[selected_row]
            av_cur = str(card.get("avatar") or "").strip()
            av_missing = (not av_cur) or (
                not av_cur.startswith(("http://", "https://"))
                and "test_avatars/" not in av_cur.replace("\\", "/")
                and not os.path.exists(av_cur)
            )
            if (use_default and default_avatar) or av_missing:
                card = {**card, "avatar": avatar_to_use}
        elif self.is_high_tier_preview:
            tpl = cfg.get("high_template", "感謝 {name} 大額贊助 {amount}\n{msg}")
            sample_name = "觀眾名稱" if self.main_app.current_lang == "zh" else "Sponsor Name"
            sample_msg = "感謝今天的直播！" if self.main_app.current_lang == "zh" else "Thank you for the great stream!"
            card = {
                "title": "",
                "name": sample_name,
                "text": tpl.replace("{name}", sample_name).replace("{msg}", sample_msg).replace("{amount}", "1,000 TWD"),
                "avatar": avatar_to_use,
                "bg_path": cfg.get("high_bg_path", bg_list[0] if bg_list else ""),
                "is_high_tier": True,
                "event_type": "sc",
            }
        else:
            tpl = cfg.get("template", self.main_app.get_text("default_tpl"))
            sample_name = "觀眾名稱" if self.main_app.current_lang == "zh" else "Viewer"
            sample_msg = "直播辛苦了！" if self.main_app.current_lang == "zh" else "Great stream!"
            card = {
                "title": "",
                "name": sample_name,
                "text": tpl.replace("{name}", sample_name).replace("{msg}", sample_msg).replace("{amount}", "150 TWD"),
                "avatar": avatar_to_use,
                "bg_path": bg_list[0] if bg_list else "",
                "is_high_tier": False,
                "event_type": "sc",
            }

        offset_x, offset_y = self.get_offsets()
        CardRenderer.draw_single_card(painter, offset_x, offset_y, card_w, card_h, card, cfg)
