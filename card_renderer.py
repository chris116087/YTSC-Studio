import os
import re
from typing import Any, List, Optional, Tuple

from PyQt5.QtCore import QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap

from preset_styles import draw_jp_card_frame
from utils import (
    BoundedLRUCache,
    get_cached_badge,
    get_cached_bg,
    get_local_emote_path,
    get_rounded_rect_avatar,
    is_image_ready,
)

# 獨立文字換行排版、貼圖與單卡快取（讓 OBS 瀑布流每幀只需 blit，60 FPS 絲滑不卡頓）
_text_layout_cache = BoundedLRUCache(maxsize=512)
_card_emote_cache = BoundedLRUCache(maxsize=256)
_card_pixmap_cache = BoundedLRUCache(maxsize=64)
_card_cache_version = 0
_EMOJI_TOKEN_RE = re.compile(r"\[\[EMOJI:(.*?)\|(.*?)\]\]")


def _get_card_emote_pixmap(url: str, size: int) -> Optional[QPixmap]:
    """非同步取得瀑布流內嵌貼圖 QPixmap（不阻塞主執行緒繪圖）"""
    if not url:
        return None
    sz = max(14, int(size))
    cache_key = (url, sz)
    cached = _card_emote_cache.get(cache_key)
    if cached is not None:
        return cached

    local_path: Optional[str] = None
    if url.startswith("http://") or url.startswith("https://"):
        local_path = get_local_emote_path(url)
    elif os.path.exists(url):
        local_path = url

    if not local_path or not os.path.exists(local_path):
        return None

    pix = QPixmap(local_path)
    if pix.isNull():
        return None
    scaled = pix.scaled(sz, sz, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    _card_emote_cache.set(cache_key, scaled)
    return scaled


def _apply_gradient_or_solid_pen(
    painter, rect: QRectF, enable_gradient: bool, stops: list, fallback_color: QColor
) -> None:
    if enable_gradient and stops:
        grad = QLinearGradient(rect.topLeft(), rect.topRight())
        for pos, col in stops:
            grad.setColorAt(max(0.0, min(1.0, float(pos))), QColor(col))
        painter.setPen(QPen(grad, 1))
    else:
        painter.setPen(fallback_color)


class CardRenderer:
    @staticmethod
    def _merge_line_items(items: List[Tuple[Any, ...]], fm: QFontMetrics, base_line_h: int) -> Tuple[List[Tuple[Any, ...]], int, int]:
        """將逐字元素合併為連續文字段與貼圖段，回傳 (segments, total_w, line_h)"""
        segments: List[Tuple[Any, ...]] = []
        buf: List[str] = []
        line_h = base_line_h

        def _flush_buf():
            if buf:
                s = "".join(buf)
                segments.append(("text", s, fm.horizontalAdvance(s)))
                buf.clear()

        for it in items:
            if it[0] == "char":
                buf.append(it[1])
            else:
                _flush_buf()
                # ("emote", url, fallback_txt, draw_size, is_ready, item_w)
                _, e_url, e_txt, e_sz, is_ready, item_w = it
                segments.append(("emote", e_url, e_txt, e_sz, is_ready, item_w))
                if is_ready and e_sz > line_h:
                    line_h = e_sz

        _flush_buf()
        total_w = sum(seg[-1] for seg in segments)
        return segments, total_w, line_h

    @staticmethod
    def _wrap_rich_lines(
        full_text: str,
        fm: QFontMetrics,
        text_w_safe: int,
        body_h: int,
        base_line_h: int,
        line_spacing: int,
        auto_wrap: bool,
        font_family: str,
        body_size: int,
    ) -> List[Tuple[List[Tuple[Any, ...]], int, int]]:
        """支援 [[EMOJI:url|txt]] 內嵌貼圖與文字混排自動換行與高度裁切"""
        has_tokens = "[[EMOJI:" in full_text
        emote_sz = max(16, int(base_line_h * 1.18))
        sticker_sz = min(44, max(emote_sz, int(base_line_h * 1.75)))

        cache_key = ("rich", full_text, text_w_safe, body_h, body_size, auto_wrap, font_family, line_spacing)
        cached = _text_layout_cache.get(cache_key)
        if cached is not None:
            return cached

        all_emotes_ready = True
        raw_lines: List[List[Tuple[Any, ...]]] = []

        for para in full_text.split("\n"):
            if not para:
                raw_lines.append([])
                continue

            # 拆解為原子單位：單字元或貼圖 token
            atoms: List[Tuple[Any, ...]] = []
            if has_tokens:
                last_end = 0
                for m in _EMOJI_TOKEN_RE.finditer(para):
                    if m.start() > last_end:
                        for ch in para[last_end : m.start()]:
                            atoms.append(("char", ch))
                    e_url, e_txt = m.group(1), m.group(2)
                    draw_sz = sticker_sz if e_txt == "[貼圖]" else emote_sz
                    pix = _get_card_emote_pixmap(e_url, draw_sz)
                    is_ready = pix is not None
                    if not is_ready:
                        all_emotes_ready = False
                    item_w = (draw_sz + 2) if is_ready else fm.horizontalAdvance(e_txt)
                    atoms.append(("emote", e_url, e_txt, draw_sz, is_ready, item_w))
                    last_end = m.end()
                if last_end < len(para):
                    for ch in para[last_end:]:
                        atoms.append(("char", ch))
            else:
                atoms = [("char", ch) for ch in para]

            if not auto_wrap:
                raw_lines.append(atoms)
                continue

            cur_items: List[Tuple[Any, ...]] = []
            cur_text_run = ""
            cur_w = 0
            for atom in atoms:
                if atom[0] == "char":
                    ch = atom[1]
                    next_run = cur_text_run + ch
                    delta_w = fm.horizontalAdvance(next_run) - fm.horizontalAdvance(cur_text_run)
                    if cur_w + delta_w > text_w_safe and cur_items:
                        raw_lines.append(cur_items)
                        cur_items = [atom]
                        cur_text_run = ch
                        cur_w = fm.horizontalAdvance(ch)
                    else:
                        cur_items.append(atom)
                        cur_text_run = next_run
                        cur_w += delta_w
                else:
                    ew = atom[5]
                    if cur_w + ew > text_w_safe and cur_items:
                        raw_lines.append(cur_items)
                        cur_items = [atom]
                        cur_text_run = ""
                        cur_w = ew
                    else:
                        cur_items.append(atom)
                        cur_text_run = ""
                        cur_w += ew
            if cur_items:
                raw_lines.append(cur_items)

        # 依實際高度裁切超過 body_h 的行數
        measured = [CardRenderer._merge_line_items(ln, fm, base_line_h) for ln in raw_lines]
        fitted: List[Tuple[List[Tuple[Any, ...]], int, int]] = []
        used_h = 0
        has_overflow = False
        for idx, entry in enumerate(measured):
            lh = entry[2]
            add_h = lh if idx == 0 else (line_spacing + lh)
            if idx == 0 or (used_h + add_h <= body_h):
                fitted.append(entry)
                used_h += add_h
            else:
                has_overflow = True
                break

        if has_overflow and fitted:
            dots = "..."
            dots_w = fm.horizontalAdvance(dots)
            last_segs, last_w, last_lh = fitted[-1]
            # 確保加上 ... 後不超出 text_w_safe
            segs_copy = list(last_segs)
            cur_total = last_w
            while segs_copy and (cur_total + dots_w > text_w_safe):
                tail = segs_copy.pop()
                cur_total -= tail[-1]
                if tail[0] == "text":
                    txt = tail[1]
                    while txt and (cur_total + fm.horizontalAdvance(txt) + dots_w > text_w_safe):
                        txt = txt[:-1]
                    if txt:
                        tw = fm.horizontalAdvance(txt)
                        segs_copy.append(("text", txt, tw))
                        cur_total += tw
                        break
            segs_copy.append(("text", dots, dots_w))
            fitted[-1] = (segs_copy, cur_total + dots_w, last_lh)

        if all_emotes_ready:
            _text_layout_cache.set(cache_key, fitted)
        return fitted

    @staticmethod
    def draw_single_card(
        painter,
        x: float,
        y: float,
        w: int,
        h: int,
        card_data: dict,
        config: dict,
        shimmer_phase: float = -1.0,
    ) -> None:
        font_family = config.get("font_family", "源樣明體月 H")
        is_high_tier = card_data.get("is_high_tier", False)

        if is_high_tier:
            enable_gradient = config.get("high_enable_gradient", True)
            title_stops = config.get("high_title_gradient_stops", [[0.0, "#ffe066"], [1.0, "#ff5500"]])
            body_stops = config.get("high_body_gradient_stops", [[0.0, "#fff0a6"], [1.0, "#ff7733"]])
            title_color1 = QColor(config.get("high_title_color", "#ffd23f"))
            body_color1 = QColor(config.get("high_body_color", "#ff5376"))
            title_size = config.get("high_title_size", 13)
            body_size = config.get("high_body_size", 12)
        else:
            enable_gradient = config.get("enable_gradient", True)
            title_stops = config.get("title_gradient_stops", [[0.0, "#99e5ff"], [1.0, "#ff99ff"]])
            body_stops = config.get("body_gradient_stops", [[0.0, "#7c68ee"], [1.0, "#ffbb55"]])
            title_color1 = QColor(config.get("title_color", "#99e5ff"))
            body_color1 = QColor(config.get("body_color", "#7c68ee"))
            title_size = config.get("title_size", 15)
            body_size = config.get("body_size", 11)

        white_opacity = config.get("white_bg_opacity", 49) / 100.0
        bg_opacity = config.get("bg_opacity", 100) / 100.0
        corner_radius = config.get("corner_radius", 7)

        title_x = config.get("title_x", 169)
        title_y = config.get("title_y", 11)
        title_center = config.get("title_center", False)

        body_x = config.get("body_x", 140)
        body_y = config.get("body_y", 54)
        body_w = config.get("body_w", 249)
        body_h = config.get("body_h", 99)
        line_spacing = config.get("line_spacing", 6)

        avatar_x = config.get("avatar_x", 33)
        avatar_y = config.get("avatar_y", 53)
        avatar_size = config.get("avatar_size", 72)

        enable_shadow = config.get("enable_shadow", False)
        shadow_color = QColor(config.get("shadow_color", "#000000"))
        shadow_color.setAlpha(config.get("shadow_alpha", 160))
        shadow_offset_x = config.get("shadow_offset_x", 1)
        shadow_offset_y = config.get("shadow_offset_y", 1)
        auto_wrap = config.get("auto_wrap", True)

        painter.save()
        painter.translate(x, y)

        # 1. 底色與背景圖（若套用藝廊 ed_* 風格且無自訂背景圖，繪製藝廊畫冊極簡紙卡）
        outer_path = QPainterPath()
        outer_path.addRoundedRect(0, 0, w, h, corner_radius, corner_radius)

        bg_path = card_data.get("bg_path") or ""
        if not bg_path:
            if is_high_tier and config.get("high_bg_path"):
                bg_path = config.get("high_bg_path")
            else:
                bg_list = config.get("bg_list", [])
                bg_path = bg_list[0] if bg_list else ""

        cached_bg = get_cached_bg(bg_path, w, h)
        fstyle = (config.get("frame_style") or "").strip().lower()

        if (not cached_bg) and fstyle.startswith("ed_"):
            draw_jp_card_frame(
                painter,
                QRectF(0, 0, w, h),
                frame_style=fstyle,
                bg_color=config.get("bg_color", "#f2f1ef"),
                bg_alpha=int(round(246 * max(0.0, min(1.0, bg_opacity)))),
                border_color=config.get("border_color", "#c2bfba"),
                border_width=0.9,
                corner_radius=float(corner_radius),
                accent_color=config.get("accent_color", "#1f1f23"),
                title_tag="HIGH TIER" if is_high_tier else "SUPER CHAT",
                compact=False,
            )
        elif white_opacity > 0:
            painter.fillPath(outer_path, QColor(255, 255, 255, int(255 * white_opacity)))

        if cached_bg:
            painter.save()
            painter.setClipPath(outer_path)
            painter.setOpacity(bg_opacity)
            painter.drawPixmap(0, 0, cached_bg)
            painter.restore()

        # 2. 裝飾貼紙
        for st in config.get("stickers", []):
            p = st.get("path", "")
            if not p or (st.get("only_high", False) and not is_high_tier):
                continue
            st_size = int(st.get("size", 96))
            st_x = int(st.get("x", 320))
            st_y = int(st.get("y", 10))
            scaled_pix = get_cached_badge(p, st_size, st_size)
            if scaled_pix and not scaled_pix.isNull():
                painter.drawPixmap(st_x, st_y, scaled_pix)

        # 3. 標題
        card_title = card_data.get("title")
        if not card_title:
            ev_type = card_data.get("event_type")
            if ev_type == "raid":
                card_title = config.get("raid_title", "揪團降落")
            elif is_high_tier:
                card_title = config.get("high_title", "特別感謝")
            elif ev_type == "milestone":
                card_title = config.get("milestone_title", "會員續訂")
            elif ev_type == "gift":
                card_title = config.get("gift_title", "贈送會員")
            else:
                card_title = config.get("title", "感謝贊助")

        title_font = QFont(font_family, title_size, QFont.Bold)
        painter.setFont(title_font)
        fm_t = QFontMetrics(title_font)
        tw = fm_t.horizontalAdvance(card_title)
        t_draw_x = max(0, (w - tw) // 2) if title_center else title_x
        t_rect = QRectF(t_draw_x, title_y, tw + 4, title_size + 10)
        t_align = Qt.AlignLeft | Qt.AlignVCenter

        if enable_shadow:
            painter.setPen(shadow_color)
            painter.drawText(t_rect.translated(shadow_offset_x, shadow_offset_y), t_align, card_title)

        _apply_gradient_or_solid_pen(painter, t_rect, enable_gradient, title_stops, title_color1)
        painter.drawText(t_rect, t_align, card_title)

        # 4. 頭像
        avatar_radius = int(avatar_size * 0.24)
        avatar_pix = get_rounded_rect_avatar(card_data.get("avatar", ""), size=avatar_size, radius=avatar_radius)
        painter.drawPixmap(int(avatar_x), int(avatar_y), avatar_pix)

        # 5. 內文（支援文字 + YouTube / Twitch 內嵌貼圖與超級貼圖混排渲染）
        body_font = QFont(font_family, body_size, QFont.Bold)
        painter.setFont(body_font)
        fm = QFontMetrics(body_font)
        base_line_h = fm.height()

        text_w_safe = max(40, int(body_w))
        full_text = card_data.get("text", "")
        rendered_lines = CardRenderer._wrap_rich_lines(
            full_text, fm, text_w_safe, body_h, base_line_h, line_spacing, auto_wrap, font_family, body_size
        )

        current_y = float(body_y)
        for segments, total_w, line_h in rendered_lines:
            if not segments:
                current_y += base_line_h + line_spacing
                continue

            line_rect = QRectF(body_x, current_y, max(4.0, total_w + 4.0), line_h)
            text_y = current_y + (line_h - base_line_h) / 2.0
            cur_x = float(body_x)

            for seg in segments:
                if seg[0] == "text":
                    seg_str, seg_w = seg[1], seg[2]
                    seg_rect = QRectF(cur_x, text_y, seg_w + 4.0, base_line_h)
                    if enable_shadow:
                        painter.setPen(shadow_color)
                        painter.drawText(
                            seg_rect.translated(shadow_offset_x, shadow_offset_y),
                            Qt.AlignLeft | Qt.AlignTop,
                            seg_str,
                        )
                    _apply_gradient_or_solid_pen(painter, line_rect, enable_gradient, body_stops, body_color1)
                    painter.drawText(seg_rect, Qt.AlignLeft | Qt.AlignTop, seg_str)
                    cur_x += seg_w
                else:
                    _, e_url, e_txt, e_sz, _is_ready, item_w = seg
                    pix = _get_card_emote_pixmap(e_url, e_sz)
                    if pix is not None and not pix.isNull():
                        ex = cur_x + 1.0 + (e_sz - pix.width()) / 2.0
                        ey = current_y + (line_h - pix.height()) / 2.0
                        painter.drawPixmap(int(round(ex)), int(round(ey)), pix)
                    elif e_txt:
                        fb_rect = QRectF(cur_x, text_y, item_w + 4.0, base_line_h)
                        if enable_shadow:
                            painter.setPen(shadow_color)
                            painter.drawText(
                                fb_rect.translated(shadow_offset_x, shadow_offset_y),
                                Qt.AlignLeft | Qt.AlignTop,
                                e_txt,
                            )
                        _apply_gradient_or_solid_pen(painter, line_rect, enable_gradient, body_stops, body_color1)
                        painter.drawText(fb_rect, Qt.AlignLeft | Qt.AlignTop, e_txt)
                    cur_x += item_w

            current_y += line_h + line_spacing

        # 6. 大額卡片專屬柔和斜向流光掃描 (High-Tier Shimmer Sweep)
        if is_high_tier and 0.0 <= shimmer_phase <= 1.0:
            CardRenderer.draw_shimmer_overlay(painter, 0.0, 0.0, w, h, corner_radius, shimmer_phase)

        painter.restore()

    @staticmethod
    def draw_shimmer_overlay(
        painter,
        x: float,
        y: float,
        w: int,
        h: int,
        corner_radius: int,
        shimmer_phase: float,
    ) -> None:
        if not (0.0 <= shimmer_phase <= 1.0):
            return
        painter.save()
        painter.translate(x, y)
        outer_path = QPainterPath()
        outer_path.addRoundedRect(0, 0, w, h, corner_radius, corner_radius)
        painter.setClipPath(outer_path)
        sweep_x = -w * 0.35 + (w * 1.70) * shimmer_phase
        band_w = max(56.0, w * 0.24)
        shimmer_grad = QLinearGradient(sweep_x - band_w, 0.0, sweep_x + band_w, float(h))
        shimmer_grad.setColorAt(0.0, QColor(255, 246, 218, 0))
        shimmer_grad.setColorAt(0.38, QColor(255, 246, 218, 34))
        shimmer_grad.setColorAt(0.50, QColor(255, 250, 232, 62))
        shimmer_grad.setColorAt(0.62, QColor(255, 246, 218, 34))
        shimmer_grad.setColorAt(1.0, QColor(255, 246, 218, 0))
        painter.fillRect(QRectF(0, 0, w, h), shimmer_grad)
        painter.restore()

    @staticmethod
    def clear_card_cache() -> None:
        global _card_cache_version
        _card_cache_version += 1
        _card_pixmap_cache.clear()

    @staticmethod
    def _is_card_media_ready(card_data: dict, config: dict, w: int, h: int) -> bool:
        """檢查卡片所需的非同步網路頭像、背景與貼圖是否已下載完成（零 toImage 轉檔，安全高效）"""
        av = card_data.get("avatar") or ""
        if av and not is_image_ready(av):
            return False

        bg_path = card_data.get("bg_path") or ""
        if bg_path and not is_image_ready(bg_path):
            return False

        txt = card_data.get("text") or ""
        if "[[EMOJI:" in txt:
            for m in _EMOJI_TOKEN_RE.finditer(txt):
                e_url = m.group(1)
                if e_url.startswith(("http://", "https://")) and get_local_emote_path(e_url) is None:
                    return False
        return True

    @staticmethod
    def _compute_sticker_padding(card_data: dict, config: dict, w: int, h: int) -> Tuple[int, int, int, int]:
        """計算裝飾貼紙／外框超出卡片本體的上下左右安全邊距，確保外框絕不被裁切"""
        is_high_tier = bool(card_data.get("is_high_tier", False))
        pad_l = pad_t = pad_r = pad_b = 0
        for st in config.get("stickers", []):
            p = st.get("path", "")
            if not p or (st.get("only_high", False) and not is_high_tier):
                continue
            st_size = max(1, int(st.get("size", 96)))
            st_x = int(st.get("x", 320))
            st_y = int(st.get("y", 10))
            pix = get_cached_badge(p, st_size, st_size)
            sw = pix.width() if (pix and not pix.isNull()) else st_size
            sh = pix.height() if (pix and not pix.isNull()) else st_size
            if st_x < 0:
                pad_l = max(pad_l, -st_x)
            if st_y < 0:
                pad_t = max(pad_t, -st_y)
            if st_x + sw > w:
                pad_r = max(pad_r, (st_x + sw) - w)
            if st_y + sh > h:
                pad_b = max(pad_b, (st_y + sh) - h)
        # 一併納入頭像超出卡片本體的邊界（例如大頭像或負座標設計）
        av_x = int(config.get("avatar_x", 24))
        av_y = int(config.get("avatar_y", 27))
        av_sz = max(1, int(config.get("avatar_size", 96)))
        if av_x < 0:
            pad_l = max(pad_l, -av_x)
        if av_y < 0:
            pad_t = max(pad_t, -av_y)
        if av_x + av_sz > w:
            pad_r = max(pad_r, (av_x + av_sz) - w)
        if av_y + av_sz > h:
            pad_b = max(pad_b, (av_y + av_sz) - h)
        # 加上 2px 抗鋸齒安全緩衝
        return (
            pad_l + (2 if pad_l else 0),
            pad_t + (2 if pad_t else 0),
            pad_r + (2 if pad_r else 0),
            pad_b + (2 if pad_b else 0),
        )

    @staticmethod
    def get_cached_card_pixmap(
        card_data: dict,
        config: dict,
        w: int,
        h: int,
        dpr: float = 1.0,
    ) -> Tuple[QPixmap, int, int]:
        """取得預渲染的單張卡片高解析透明 QPixmap（含超出邊界的外框貼紙）回傳 (pixmap, pad_left, pad_top)"""
        safe_dpr = max(1.0, min(2.5, float(dpr or 1.0)))
        cache_key = (
            _card_cache_version,
            w,
            h,
            round(safe_dpr, 2),
            card_data.get("title") or "",
            card_data.get("name") or "",
            card_data.get("text") or "",
            card_data.get("avatar") or "",
            card_data.get("bg_path") or "",
            bool(card_data.get("is_high_tier", False)),
            card_data.get("event_type") or "",
        )
        cached = _card_pixmap_cache.get(cache_key)
        if cached is not None:
            return cached

        pad_l, pad_t, pad_r, pad_b = CardRenderer._compute_sticker_padding(card_data, config, w, h)
        total_w = w + pad_l + pad_r
        total_h = h + pad_t + pad_b

        pw = max(1, int(round(total_w * safe_dpr)))
        ph = max(1, int(round(total_h * safe_dpr)))
        pix = QPixmap(pw, ph)
        pix.setDevicePixelRatio(safe_dpr)
        pix.fill(Qt.transparent)

        p = QPainter(pix)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        CardRenderer.draw_single_card(p, float(pad_l), float(pad_t), w, h, card_data, config, shimmer_phase=-1.0)
        p.end()

        result = (pix, pad_l, pad_t)
        if CardRenderer._is_card_media_ready(card_data, config, w, h):
            _card_pixmap_cache.set(cache_key, result)
        return result
