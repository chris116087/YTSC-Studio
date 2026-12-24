import math
import os
import re
import sys
import time
import urllib.parse

from PyQt5.QtCore import QEasingCurve, QPointF, QPropertyAnimation, QRect, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QFont, QIcon, QMovie, QPainter, QTextDocument, QTextOption
from PyQt5.QtWidgets import QGraphicsOpacityEffect, QLabel, QMenu, QVBoxLayout, QWidget

from card_renderer import CardRenderer
from config import ICON_FILE
from ui_animations import is_animations_enabled

try:
    import vlc
except Exception:
    vlc = None


class OBSWaterfallWindow(QWidget):
    """OBS 透明 SC 瀑布流懸浮視窗（零每幀 Pixmap 分配 + O(可見卡片數) 渲染最佳化）"""

    EDGE_MARGIN = 10

    def __init__(self, main_app):
        super().__init__()
        self.main_app = main_app
        self.setWindowTitle("[OBS 畫面] SC 瀑布流")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))

        cfg = self.main_app.get_active_profile()
        self.resize(cfg.get("out_width", 480), cfg.get("out_height", 700))
        self.setMinimumSize(200, 100)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAutoFillBackground(False)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setMouseTracking(True)

        self.scroll_pos = 0.0
        self.last_update_time = time.monotonic()
        self._smooth_dt = 0.016
        self._idle_tick_counter = 0
        self._card_enter_times = {self._card_uid(c): self.last_update_time - 5.0 for c in self.main_app.cards}
        self.drag_position = None
        self.drag_edge = None
        self.origin_geo = None

        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self.advance_scroll)
        self.timer.start(16)

    @staticmethod
    def _card_uid(card: dict) -> str:
        mid = card.get("msg_id")
        return str(mid) if mid else f"obj_{id(card)}"

    def _current_shimmer_phase(self, now: float) -> float:
        if not is_animations_enabled():
            return -1.0
        cycle = now % 4.4
        if cycle <= 1.15:
            t = cycle / 1.15
            return 1.0 - (1.0 - t) ** 3
        return -1.0

    def _draw_card_with_fx(
        self,
        painter: QPainter,
        draw_x: float,
        draw_y: float,
        card_w: int,
        card_h: int,
        card: dict,
        cfg: dict,
        now: float,
        shimmer_phase: float,
    ) -> None:
        uid = self._card_uid(card)
        enter_t = self._card_enter_times.get(uid)
        if enter_t is None:
            enter_t = now
            self._card_enter_times[uid] = enter_t
            if len(self._card_enter_times) > 120:
                self._card_enter_times = {
                    self._card_uid(c): self._card_enter_times.get(self._card_uid(c), now - 5.0)
                    for c in self.main_app.cards
                }

        dpr = float(self.devicePixelRatioF() or 1.0)
        card_pix, pad_l, pad_t = CardRenderer.get_cached_card_pixmap(card, cfg, card_w, card_h, dpr=dpr)
        corner_radius = int(cfg.get("corner_radius", 7))
        is_high = bool(card.get("is_high_tier", False))

        age = now - enter_t
        if is_animations_enabled() and 0.0 <= age < 0.28:
            t = age / 0.28
            eased = 1.0 - (1.0 - t) ** 3
            scale = 0.94 + 0.06 * eased
            dy = (1.0 - eased) * 14.0
            cx = draw_x + card_w / 2.0
            cy = draw_y + card_h / 2.0 + dy
            painter.save()
            painter.setOpacity(max(0.05, eased))
            painter.translate(cx, cy)
            painter.scale(scale, scale)
            painter.drawPixmap(QPointF(-card_w / 2.0 - pad_l, -card_h / 2.0 - pad_t), card_pix)
            if is_high and shimmer_phase >= 0.0:
                CardRenderer.draw_shimmer_overlay(
                    painter, -card_w / 2.0, -card_h / 2.0, card_w, card_h, corner_radius, shimmer_phase
                )
            painter.restore()
            return

        painter.drawPixmap(QPointF(draw_x - pad_l, draw_y - pad_t), card_pix)
        if is_high and shimmer_phase >= 0.0:
            CardRenderer.draw_shimmer_overlay(painter, draw_x, draw_y, card_w, card_h, corner_radius, shimmer_phase)

    def advance_scroll(self) -> None:
        now = time.monotonic()
        raw_dt = now - self.last_update_time
        self.last_update_time = now
        if raw_dt <= 0.0 or raw_dt > 0.08:
            raw_dt = 0.016
        # 指數平滑時間步長，消除 Windows 排程偶發抖動，捲動如絲滑順
        self._smooth_dt = self._smooth_dt * 0.65 + raw_dt * 0.35
        dt = self._smooth_dt

        cards = self.main_app.cards
        cfg = self.main_app.get_active_profile()
        trigger_count = cfg.get("scroll_trigger", 3)
        mode = cfg.get("scroll_mode", "horizontal")
        card_w = cfg.get("card_width", 440)
        card_h = cfg.get("card_height", 150)
        card_gap = cfg.get("card_gap", 20)
        is_sticky = cfg.get("sticky_latest", True)

        rolling_count = (len(cards) - 1) if (is_sticky and len(cards) > 0) else len(cards)
        if rolling_count <= trigger_count:
            if self.scroll_pos != 0.0:
                self.scroll_pos = 0.0
                self.update()
            else:
                # 若有新卡片進場動畫，或大額卡片正在播斜向流光掃描，維持 60 FPS；其餘降頻至 3 FPS 省 CPU
                has_active_fx = False
                if cards and is_animations_enabled():
                    if any(
                        (self._card_uid(c) not in self._card_enter_times)
                        or (now - self._card_enter_times[self._card_uid(c)] < 0.32)
                        for c in cards
                    ):
                        has_active_fx = True
                    elif self._current_shimmer_phase(now) >= 0.0 and any(c.get("is_high_tier", False) for c in cards):
                        has_active_fx = True

                if has_active_fx:
                    self.update()
                else:
                    self._idle_tick_counter += 1
                    if self._idle_tick_counter >= 20:
                        self._idle_tick_counter = 0
                        if cards:
                            self.update()
            return

        stride = max(1, (card_w if mode == "horizontal" else card_h) + card_gap)
        single_loop = rolling_count * stride
        pixels_per_sec = cfg.get("scroll_speed", 30) * 1.875
        self.scroll_pos = (self.scroll_pos + pixels_per_sec * dt) % single_loop
        self.update()

    def get_edge(self, pos):
        w, h, x, y, m = self.width(), self.height(), pos.x(), pos.y(), self.EDGE_MARGIN
        left, right, top, bottom = x < m, x > w - m, y < m, y > h - m
        if top and left:
            return "top_left"
        if top and right:
            return "top_right"
        if bottom and left:
            return "bottom_left"
        if bottom and right:
            return "bottom_right"
        if left:
            return "left"
        if right:
            return "right"
        if top:
            return "top"
        if bottom:
            return "bottom"
        return None

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.drag_edge = self.get_edge(event.pos())
            self.drag_position = event.globalPos()
            self.origin_geo = self.geometry()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self.drag_edge and self.origin_geo is not None and event.buttons() == Qt.LeftButton:
            diff = event.globalPos() - self.drag_position
            new_geo = QRect(self.origin_geo)
            if "right" in self.drag_edge:
                new_geo.setWidth(max(self.minimumWidth(), self.origin_geo.width() + diff.x()))
            if "bottom" in self.drag_edge:
                new_geo.setHeight(max(self.minimumHeight(), self.origin_geo.height() + diff.y()))
            if "left" in self.drag_edge:
                new_geo.setLeft(self.origin_geo.left() + min(diff.x(), self.origin_geo.width() - self.minimumWidth()))
            if "top" in self.drag_edge:
                new_geo.setTop(self.origin_geo.top() + min(diff.y(), self.origin_geo.height() - self.minimumHeight()))
            self.setGeometry(new_geo)
            self.main_app.get_active_profile().update({"out_width": self.width(), "out_height": self.height()})
            self.main_app.refresh_all_previews()
            event.accept()
            return

        if event.buttons() == Qt.LeftButton and not self.drag_edge and self.origin_geo is not None:
            self.move(self.origin_geo.topLeft() + (event.globalPos() - self.drag_position))
            event.accept()
            return

        edge = self.get_edge(event.pos())
        if edge in ("top_left", "bottom_right"):
            self.setCursor(Qt.SizeFDiagCursor)
        elif edge in ("top_right", "bottom_left"):
            self.setCursor(Qt.SizeBDiagCursor)
        elif edge in ("left", "right"):
            self.setCursor(Qt.SizeHorCursor)
        elif edge in ("top", "bottom"):
            self.setCursor(Qt.SizeVerCursor)
        else:
            self.setCursor(Qt.ArrowCursor)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.main_app.get_active_profile().update({"out_width": self.width(), "out_height": self.height()})
            self.main_app.save_config()
            self.main_app.refresh_all_previews()
            self.drag_edge = None
            self.drag_position = None
            self.origin_geo = None
            self.setCursor(Qt.ArrowCursor)
            event.accept()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.fillRect(self.rect(), Qt.transparent)
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        cards = self.main_app.cards
        if not cards:
            return

        w, h = self.width(), self.height()
        cfg = self.main_app.get_active_profile()
        mode = cfg.get("scroll_mode", "horizontal")
        trigger_count = cfg.get("scroll_trigger", 3)
        card_w = cfg.get("card_width", 440)
        card_h = cfg.get("card_height", 150)
        card_gap = cfg.get("card_gap", 20)
        is_sticky = cfg.get("sticky_latest", True)

        pad_l, pad_t, pad_r, pad_b = CardRenderer._compute_sticker_padding(
            {"is_high_tier": True}, cfg, card_w, card_h
        )
        center_x = max(pad_l + 8, (w - card_w) // 2 - 15)
        safe_y = max(50, pad_t + 8)
        center_y = max(pad_t + 8, (h - card_h) // 2)

        if is_sticky and len(cards) > 0:
            sticky_card = cards[-1]
            rolling_cards = cards[:-1]
        else:
            sticky_card = None
            rolling_cards = cards

        n_roll = len(rolling_cards)
        now = time.monotonic()
        shimmer_phase = self._current_shimmer_phase(now)

        if mode == "horizontal":
            roll_start_x = 0
            sticky_x = max(40.0, float(pad_l + 8))
            if sticky_card:
                self._draw_card_with_fx(painter, sticky_x, float(center_y), card_w, card_h, sticky_card, cfg, now, shimmer_phase)
                roll_start_x = int(sticky_x + card_w + card_gap)

            if n_roll > 0:
                stride = max(1, card_w + card_gap)
                clip_x = max(0, roll_start_x - pad_l) if sticky_card else 0
                roll_w = w - roll_start_x
                if (w - clip_x) > 0 and h > 0:
                    painter.save()
                    painter.setClipRect(clip_x, 0, w - clip_x, h)
                    painter.translate(roll_start_x, 0)
                    if n_roll <= trigger_count:
                        for i, card in enumerate(rolling_cards):
                            draw_x = (i * stride) if sticky_card else (sticky_x + i * stride)
                            self._draw_card_with_fx(painter, float(draw_x), float(center_y), card_w, card_h, card, cfg, now, shimmer_phase)
                    else:
                        # 直接數學算出畫面內可見的循環索引範圍，零多餘繪製
                        base_x = self.scroll_pos - (n_roll * stride)
                        i_start = math.floor((-card_w - pad_r - base_x) / stride)
                        i_end = math.ceil((roll_w + card_w + pad_l - base_x) / stride)
                        for i in range(i_start, i_end + 1):
                            draw_x = base_x + i * stride
                            card = rolling_cards[i % n_roll]
                            self._draw_card_with_fx(painter, float(draw_x), float(center_y), card_w, card_h, card, cfg, now, shimmer_phase)
                    painter.restore()
        else:
            roll_start_y = 0
            if sticky_card:
                sticky_y = float(safe_y)
                self._draw_card_with_fx(painter, float(center_x), sticky_y, card_w, card_h, sticky_card, cfg, now, shimmer_phase)
                roll_start_y = int(sticky_y + card_h + card_gap)

            if n_roll > 0:
                stride = max(1, card_h + card_gap)
                clip_y = max(0, roll_start_y - pad_t) if sticky_card else 0
                roll_h = h - roll_start_y
                if w > 0 and (h - clip_y) > 0:
                    painter.save()
                    painter.setClipRect(0, clip_y, w, h - clip_y)
                    painter.translate(0, roll_start_y)
                    if n_roll <= trigger_count:
                        for i, card in enumerate(rolling_cards):
                            draw_y = (i * stride) if sticky_card else (safe_y + i * stride)
                            self._draw_card_with_fx(painter, float(center_x), float(draw_y), card_w, card_h, card, cfg, now, shimmer_phase)
                    else:
                        base_y = self.scroll_pos - (n_roll * stride)
                        i_start = math.floor((-card_h - pad_b - base_y) / stride)
                        i_end = math.ceil((roll_h + card_h + pad_t - base_y) / stride)
                        for i in range(i_start, i_end + 1):
                            draw_y = base_y + i * stride
                            card = rolling_cards[i % n_roll]
                            self._draw_card_with_fx(painter, float(center_x), float(draw_y), card_w, card_h, card, cfg, now, shimmer_phase)
                    painter.restore()

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        act_test = menu.addAction("💸 發送測試卡片")
        act_clear = menu.addAction("🧹 清空畫面卡片")
        menu.addSeparator()
        act_close = menu.addAction("❌ 關閉瀑布流視窗")
        chosen = menu.exec_(event.globalPos())
        if chosen == act_test:
            if hasattr(self.main_app, "inject_selected_test_event"):
                self.main_app.inject_selected_test_event()
        elif chosen == act_clear:
            if hasattr(self.main_app, "clear_all_cards"):
                self.main_app.clear_all_cards()
        elif chosen == act_close:
            self.close()

    def closeEvent(self, event) -> None:
        self.timer.stop()
        self.main_app.update_obs_button_state(False)
        self.main_app.obs_window = None
        event.accept()


class AlertTextLabel(QWidget):
    """專為透明動畫彈窗設計的自繪陰影富文本元件"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.html_text = ""
        self.font_family = "微軟正黑體"
        self.font_size = 36
        self.enable_shadow = True
        self.shadow_color = "#000000"
        self.shadow_x = 2
        self.shadow_y = 2
        self.setMinimumHeight(140)
        self.setAttribute(Qt.WA_TranslucentBackground, True)

    def set_alert_text(
        self,
        html_text: str,
        font_family: str,
        font_size: int,
        enable_shadow: bool,
        shadow_color: str = "#000000",
        shadow_x: int = 2,
        shadow_y: int = 2,
    ) -> None:
        self.html_text = html_text
        self.font_family = font_family
        self.font_size = font_size
        self.enable_shadow = enable_shadow
        self.shadow_color = shadow_color
        self.shadow_x = shadow_x
        self.shadow_y = shadow_y
        self.update()

    def paintEvent(self, event) -> None:
        if not self.html_text:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        doc = QTextDocument()
        doc.setDefaultFont(QFont(self.font_family, self.font_size, QFont.Bold))
        doc.setTextWidth(self.width())
        opt = QTextOption(Qt.AlignHCenter)
        opt.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        doc.setDefaultTextOption(opt)

        if self.enable_shadow:
            shadow_html = re.sub(
                r"color:\s*#[0-9a-fA-F]{3,6};?",
                f"color: {self.shadow_color};",
                self.html_text,
            )
            doc.setHtml(
                f"<div align='center' style=\"font-family:'{self.font_family}'; "
                f"font-size:{self.font_size}px; font-weight:bold; color:{self.shadow_color};\">{shadow_html}</div>"
            )
            painter.save()
            painter.translate(self.shadow_x, self.shadow_y)
            painter.setOpacity(0.85)
            doc.drawContents(painter)
            painter.restore()

        doc.setHtml(
            f"<div align='center' style=\"font-family:'{self.font_family}'; "
            f"font-size:{self.font_size}px; font-weight:bold;\">{self.html_text}</div>"
        )
        doc.drawContents(painter)


class OBSAlertWindow(QWidget):
    """長駐 OBS 透明 GIF + 音效動畫視窗（含安全 VLC 降級與完整關閉回收）"""

    alert_finished = pyqtSignal()

    def __init__(self, main_app):
        super().__init__()
        self.main_app = main_app
        self.setWindowTitle("[OBS 畫面] SC 彈跳動畫通知")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.resize(800, 650)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.container = QWidget()
        self.container.setStyleSheet(
            "background-color: rgba(17, 20, 28, 175); "
            "border: 2px dashed rgba(130, 165, 235, 145); "
            "border-radius: 14px;"
        )
        container_layout = QVBoxLayout(self.container)
        container_layout.setContentsMargins(15, 15, 15, 15)
        container_layout.setSpacing(10)

        self.gif_label = QLabel()
        self.gif_label.setAlignment(Qt.AlignCenter)
        self.gif_label.setFixedSize(770, 420)

        self.text_label = AlertTextLabel(self.container)
        self.text_label.setFixedWidth(770)

        self.placeholder_label = QLabel(
            "透明動畫預留區（拖曳此處調整位置）\n\n"
            "於 OBS 新增「視窗擷取」並選擇此視窗\n"
            "首次播放動畫後將自動轉為全透明背景"
        )
        self.placeholder_label.setStyleSheet(
            "color: #dce5f5; font-size: 16px; font-weight: bold; "
            "background: transparent; border: none;"
        )
        self.placeholder_label.setAlignment(Qt.AlignCenter)

        container_layout.addWidget(self.placeholder_label)
        container_layout.addWidget(self.gif_label, 0, Qt.AlignHCenter)
        container_layout.addWidget(self.text_label, 0, Qt.AlignHCenter)
        layout.addWidget(self.container)

        self.vlc_instance = None
        self.player = None
        if vlc is not None:
            try:
                self.vlc_instance = vlc.Instance()
                self.player = self.vlc_instance.media_player_new()
                self.hidden_vlc_widget = QWidget(self)
                self.hidden_vlc_widget.resize(1, 1)
                self.hidden_vlc_widget.hide()
                if sys.platform == "win32":
                    self.player.set_hwnd(int(self.hidden_vlc_widget.winId()))
            except Exception as e:
                print(f"[Alert] VLC 初始化失敗，將以靜音模式運行: {e}")
                self.vlc_instance = None
                self.player = None

        self.hold_timer = QTimer(self)
        self.hold_timer.setSingleShot(True)
        self.hold_timer.timeout.connect(self.start_fade_out)

        self.audio_timer = QTimer(self)
        self.audio_timer.timeout.connect(self.process_audio_fade)

        self.opacity_effect = QGraphicsOpacityEffect(self.container)
        self.container.setGraphicsEffect(self.opacity_effect)
        self.opacity_effect.setOpacity(1.0)

        self.anim_in = QPropertyAnimation(self.opacity_effect, b"opacity")
        self.anim_in.setEasingCurve(QEasingCurve.OutQuad)

        self.anim_out = QPropertyAnimation(self.opacity_effect, b"opacity")
        self.anim_out.setEasingCurve(QEasingCurve.InQuad)
        self.anim_out.finished.connect(self.finish_alert)

        self.drag_position = None
        self.movie = None
        self.target_volume = 100
        self.fade_out_duration = 500
        self.current_vol = 0.0
        self.vol_step = 5.0

    def _safe_set_volume(self, vol: int) -> None:
        if self.player is not None:
            try:
                self.player.audio_set_volume(int(vol))
            except Exception:
                pass

    def play_alert(
        self,
        gif_path,
        audio_path,
        text_content,
        font_family,
        font_size,
        font_color,
        fade_in,
        fade_out,
        duration,
        volume,
        enable_shadow=True,
        shadow_color="#000000",
        shadow_x=2,
        shadow_y=2,
    ) -> None:
        self.hold_timer.stop()
        self.audio_timer.stop()
        self.anim_in.stop()
        self.anim_out.stop()

        if self.player is not None:
            try:
                self.player.stop()
                self.player.set_media(None)
            except Exception:
                pass

        if self.movie:
            self.movie.stop()
            self.movie.deleteLater()
            self.movie = None
        self.gif_label.clear()

        self.fade_out_duration = fade_out
        self.target_volume = volume

        self.placeholder_label.hide()
        self.container.setStyleSheet("background-color: transparent; border: none;")

        self.movie = QMovie(os.path.abspath(gif_path))
        self.movie.setCacheMode(QMovie.CacheAll)
        self.gif_label.setMovie(self.movie)
        self.movie.frameChanged.connect(self.container.update)

        self.text_label.set_alert_text(
            text_content, font_family, font_size, enable_shadow, shadow_color, shadow_x, shadow_y
        )
        self.text_label.show()

        if self.player is not None and self.vlc_instance is not None and audio_path and os.path.exists(audio_path):
            safe_path = os.path.abspath(audio_path).replace("\\", "/")
            file_url = f"file:///{urllib.parse.quote(safe_path)}"
            media = self.vlc_instance.media_new(file_url)
            self.player.set_media(media)

        self.anim_in.setDuration(fade_in)
        self.anim_in.setStartValue(0.0)
        self.anim_in.setEndValue(1.0)

        self.anim_out.setDuration(fade_out)
        self.anim_out.setStartValue(1.0)
        self.anim_out.setEndValue(0.0)

        self.show()
        self.movie.start()

        if self.player is not None and self.player.get_media():
            self.player.play()
            self._safe_set_volume(self.target_volume)
            QTimer.singleShot(150, lambda: self._safe_set_volume(self.target_volume))
            QTimer.singleShot(500, lambda: self._safe_set_volume(self.target_volume))

        self.anim_in.start()
        self.hold_timer.start(fade_in + duration)

    def start_fade_out(self) -> None:
        self.anim_out.start()
        if self.player is not None and self.player.get_media() and self.fade_out_duration > 0:
            fade_steps = 20
            self.current_vol = float(self.player.audio_get_volume())
            if self.current_vol > 0:
                self.vol_step = self.current_vol / fade_steps
                self.audio_timer.start(max(10, self.fade_out_duration // fade_steps))

    def process_audio_fade(self) -> None:
        self.current_vol -= self.vol_step
        if self.current_vol <= 0:
            self._safe_set_volume(0)
            self.audio_timer.stop()
        else:
            self._safe_set_volume(int(self.current_vol))

    def finish_alert(self) -> None:
        self.hold_timer.stop()
        self.audio_timer.stop()
        if self.player is not None and self.player.get_media():
            try:
                self.player.stop()
            except Exception:
                pass
        if self.movie:
            self.movie.stop()
        self.alert_finished.emit()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.drag_position = event.globalPos() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if event.buttons() == Qt.LeftButton and self.drag_position:
            self.move(event.globalPos() - self.drag_position)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self.drag_position = None
        event.accept()

    def _trigger_test_alert(self) -> None:
        alerts = []
        if hasattr(self.main_app, "get_active_profile"):
            alerts = self.main_app.get_active_profile().get("alerts", []) or []

        target = None
        if hasattr(self.main_app, "alert_list_widget"):
            row = self.main_app.alert_list_widget.currentRow()
            if 0 <= row < len(alerts) and os.path.exists(alerts[row].get("path", "")):
                target = alerts[row]
        if target is None:
            for item in alerts:
                if os.path.exists(item.get("path", "")):
                    target = item
                    break

        if target is not None and hasattr(self.main_app, "_enqueue_alert"):
            self.main_app._enqueue_alert(
                target.get("path", ""),
                target.get("audio", ""),
                "觀眾名稱",
                "1,000 TWD",
                "感謝今天的直播，辛苦了！",
            )
        elif hasattr(self.main_app, "preview_selected_alert"):
            self.main_app.preview_selected_alert()
        elif hasattr(self.main_app, "show_toast"):
            self.main_app.show_toast("尚未設定任何動畫素材，請先至動畫通知頁面新增")

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        act_test = menu.addAction("🎬 播放測試動畫")
        act_stop = menu.addAction("⏹ 停止目前動畫")
        menu.addSeparator()
        act_close = menu.addAction("❌ 關閉動畫視窗")
        chosen = menu.exec_(event.globalPos())
        if chosen == act_test:
            self._trigger_test_alert()
        elif chosen == act_stop:
            self.finish_alert()
        elif chosen == act_close:
            self.close()

    def closeEvent(self, event) -> None:
        self.hold_timer.stop()
        self.audio_timer.stop()
        self.anim_in.stop()
        self.anim_out.stop()
        if self.player is not None:
            try:
                self.player.stop()
            except Exception:
                pass
        if self.movie:
            self.movie.stop()
            self.movie.deleteLater()
            self.movie = None
        if hasattr(self.main_app, "on_obs_alert_window_closed"):
            self.main_app.on_obs_alert_window_closed()
        event.accept()
