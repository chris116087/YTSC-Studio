import os
import threading
from datetime import datetime

from PyQt5.QtCore import QPointF, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import (
    QColor,
    QFont,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from config import ICON_FILE
from icons import get_duotone_icon
from theme import (
    BG_CRUST,
    MAIN_STYLESHEET,
    PRIMARY_BTN_STYLE,
    SUCCESS_BTN_STYLE,
    make_card_frame,
)
from ui_animations import flash_button_success
from utils import get_http_session


def render_stream_summary_pixmap(
    stats: dict,
    total_twd: int = 0,
    don_count: int = 0,
    show_revenue: bool = False,
    show_top_chatters: bool = True,
    footer_note: str = "謝謝今天前來收看的大家，下次直播見。",
    thumb_pixmap: QPixmap = None,
) -> QPixmap:
    """繪製 1200x675 16:9 高解析深色莫蘭迪『下播戰報卡』圖片"""
    W, H = 1200, 675
    pix = QPixmap(W, H)
    pix.fill(QColor("#11131d"))

    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)

    # 1. 背景柔和極光漸層光暈
    g1 = QRadialGradient(QPointF(180, 110), 420)
    g1.setColorAt(0.0, QColor(124, 158, 224, 42))
    g1.setColorAt(1.0, QColor(17, 19, 29, 0))
    p.fillRect(0, 0, W, H, g1)

    g2 = QRadialGradient(QPointF(1030, 560), 460)
    g2.setColorAt(0.0, QColor(186, 152, 224, 36))
    g2.setColorAt(1.0, QColor(17, 19, 29, 0))
    p.fillRect(0, 0, W, H, g2)

    # 2. 主外框卡片
    outer_r = QRectF(28, 28, W - 56, H - 56)
    p.setBrush(QColor(24, 27, 40, 232))
    p.setPen(QPen(QColor("#2f3650"), 1.5))
    p.drawRoundedRect(outer_r, 22, 22)

    # 3. 頂部標題與縮圖區
    hx, hy = 56, 52
    thumb_w, thumb_h = 224, 126
    thumb_r = QRectF(hx, hy, thumb_w, thumb_h)
    p.save()
    tpath = QPainterPath()
    tpath.addRoundedRect(thumb_r, 14, 14)
    p.setClipPath(tpath)
    if thumb_pixmap and not thumb_pixmap.isNull():
        scaled = thumb_pixmap.scaled(thumb_w, thumb_h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        sx = (scaled.width() - thumb_w) // 2
        sy = (scaled.height() - thumb_h) // 2
        p.drawPixmap(int(hx), int(hy), scaled, sx, sy, thumb_w, thumb_h)
    else:
        tg = QLinearGradient(hx, hy, hx + thumb_w, hy + thumb_h)
        tg.setColorAt(0.0, QColor("#242c44"))
        tg.setColorAt(1.0, QColor("#1b1f30"))
        p.fillRect(thumb_r, tg)
        p.setFont(QFont("Microsoft JhengHei", 15, QFont.Bold))
        p.setPen(QColor("#8eaee8"))
        p.drawText(thumb_r, Qt.AlignCenter, "LIVE RECAP")
    p.restore()
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor("#3c4666"), 1.2))
    p.drawRoundedRect(thumb_r, 14, 14)

    tx = hx + thumb_w + 26
    tw = W - 56 - tx
    # 頂部膠囊
    badge_r = QRectF(tx, hy, 186, 24)
    p.setBrush(QColor("#232c45"))
    p.setPen(QPen(QColor("#445785"), 1))
    p.drawRoundedRect(badge_r, 12, 12)
    p.setFont(QFont("Microsoft JhengHei", 10, QFont.Bold))
    p.setPen(QColor("#9cb8f0"))
    p.drawText(badge_r, Qt.AlignCenter, "STREAM RECAP · 下播戰報")

    # 場次標題（依字數自動微調字級與充足兩行高度，絕不裁切字尾）
    title_str = str(stats.get("title") or "直播場次總結")
    title_pt = 16 if len(title_str) > 22 else (18 if len(title_str) > 14 else 20)
    title_font = QFont("Microsoft JhengHei", title_pt, QFont.Bold)
    p.setFont(title_font)
    p.setPen(QColor("#edf2fb"))
    p.drawText(QRectF(tx, hy + 30, tw, 72), Qt.AlignLeft | Qt.AlignVCenter | Qt.TextWordWrap, title_str)

    # 日期與開播時長
    start_str = (stats.get("start_time") or datetime.now().strftime("%Y-%m-%d"))[:10]
    dur = int(stats.get("duration_mins") or 0)
    if dur >= 60:
        dur_txt = f"約 {dur // 60} 小時 {dur % 60} 分"
    elif dur > 0:
        dur_txt = f"約 {dur} 分鐘"
    else:
        dur_txt = "本場直播"
    meta_txt = f"{start_str}   ·   互動紀錄時長 {dur_txt}"
    p.setFont(QFont("Microsoft JhengHei", 11))
    p.setPen(QColor("#92a0bd"))
    p.drawText(QRectF(tx, hy + 105, tw, 22), Qt.AlignLeft | Qt.AlignVCenter, meta_txt)

    # 4. 四張 KPI 數據卡
    ky = hy + thumb_h + 24
    k_gap = 18
    k_w = (W - 112 - k_gap * 3) / 4.0
    k_h = 98

    if show_revenue:
        kpis = [
            ("本場總留言", f"{int(stats.get('total_msgs', 0)):,}", "#9cb8f0"),
            ("互動觀眾數", f"{int(stats.get('unique_viewers', 0)):,} 人", "#c7b3eb"),
            ("新初見觀眾", f"{int(stats.get('new_viewers', 0)):,} 位", "#8fd4ae"),
            ("預估收益 (TWD)", f"NT$ {int(total_twd):,}", "#e8cf94"),
        ]
    else:
        kpis = [
            ("本場總留言", f"{int(stats.get('total_msgs', 0)):,}", "#9cb8f0"),
            ("互動觀眾數", f"{int(stats.get('unique_viewers', 0)):,} 人", "#c7b3eb"),
            ("新初見觀眾", f"{int(stats.get('new_viewers', 0)):,} 位", "#8fd4ae"),
            ("參與會員數", f"{int(stats.get('member_viewers', 0)):,} 位", "#e8cf94"),
        ]

    for idx, (k_lbl, k_val, accent) in enumerate(kpis):
        kx = 56 + idx * (k_w + k_gap)
        kr = QRectF(kx, ky, k_w, k_h)
        p.setBrush(QColor("#141724"))
        p.setPen(QPen(QColor("#293047"), 1.2))
        p.drawRoundedRect(kr, 14, 14)

        # 頂部細色條
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(accent))
        p.drawRoundedRect(QRectF(kx + 18, ky, k_w - 36, 3.2), 1.6, 1.6)

        p.setFont(QFont("Microsoft JhengHei", 11, QFont.Bold))
        p.setPen(QColor("#8e9db8"))
        p.drawText(QRectF(kx + 16, ky + 16, k_w - 32, 22), Qt.AlignLeft | Qt.AlignVCenter, k_lbl)

        p.setFont(QFont("Microsoft JhengHei", 24, QFont.Bold))
        p.setPen(QColor("#eef3fc"))
        p.drawText(QRectF(kx + 16, ky + 42, k_w - 32, 42), Qt.AlignLeft | Qt.AlignVCenter, k_val)

    # 5. 下半部：左側聊天熱度曲線 + 右側活躍觀眾/感謝卡
    by = ky + k_h + 22
    bh = H - 56 - by - 46
    chart_w = 665 if show_top_chatters else (W - 112)
    chart_r = QRectF(56, by, chart_w, bh)

    p.setBrush(QColor("#141724"))
    p.setPen(QPen(QColor("#293047"), 1.2))
    p.drawRoundedRect(chart_r, 14, 14)

    p.setFont(QFont("Microsoft JhengHei", 12, QFont.Bold))
    p.setPen(QColor("#d6deeb"))
    p.drawText(QRectF(chart_r.x() + 18, chart_r.y() + 12, 260, 24), Qt.AlignLeft | Qt.AlignVCenter, "聊天室熱度時間曲線")

    peak_min = str(stats.get("peak_minute") or "")
    peak_cnt = int(stats.get("peak_count") or 0)
    if peak_min and peak_cnt > 0:
        peak_txt = f"最高峰 {peak_min[11:16]} · {peak_cnt} 則/分"
        p.setFont(QFont("Microsoft JhengHei", 10, QFont.Bold))
        p.setPen(QColor("#e8cf94"))
        p.drawText(QRectF(chart_r.right() - 260, chart_r.y() + 12, 242, 24), Qt.AlignRight | Qt.AlignVCenter, peak_txt)

    series = stats.get("minute_series") or []
    plot_r = QRectF(chart_r.x() + 20, chart_r.y() + 46, chart_r.width() - 40, chart_r.height() - 68)
    # 背景格線
    p.setPen(QPen(QColor("#23293d"), 1, Qt.DashLine))
    for gi in range(3):
        gy = plot_r.y() + plot_r.height() * (gi / 2.0)
        p.drawLine(QPointF(plot_r.x(), gy), QPointF(plot_r.right(), gy))

    if len(series) >= 2:
        # 若分鐘數太多則均勻取樣至 48 點讓曲線柔順
        pts_src = series
        if len(pts_src) > 48:
            step = len(pts_src) / 48.0
            pts_src = [pts_src[int(i * step)] for i in range(48)]
        max_v = max(1, max(v for _k, v in pts_src))
        pts = []
        peak_pt = None
        best_v = -1
        for i, (_mk, val) in enumerate(pts_src):
            px = plot_r.x() + plot_r.width() * (i / max(1, len(pts_src) - 1))
            py = plot_r.bottom() - plot_r.height() * (val / max_v) * 0.92
            pt = QPointF(px, py)
            pts.append(pt)
            if val > best_v:
                best_v = val
                peak_pt = pt

        # 漸層面積填充
        area = QPainterPath()
        area.moveTo(plot_r.x(), plot_r.bottom())
        for pt in pts:
            area.lineTo(pt)
        area.lineTo(plot_r.right(), plot_r.bottom())
        area.closeSubpath()
        ag = QLinearGradient(0, plot_r.y(), 0, plot_r.bottom())
        ag.setColorAt(0.0, QColor(142, 174, 232, 95))
        ag.setColorAt(1.0, QColor(142, 174, 232, 6))
        p.setPen(Qt.NoPen)
        p.setBrush(ag)
        p.drawPath(area)

        # 主曲線
        line = QPainterPath()
        line.moveTo(pts[0])
        for pt in pts[1:]:
            line.lineTo(pt)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor("#9cb8f0"), 2.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(line)

        if peak_pt is not None:
            p.setPen(QPen(QColor("#141724"), 2))
            p.setBrush(QColor("#e8cf94"))
            p.drawEllipse(peak_pt, 5.5, 5.5)

        # 頭尾時間標記
        p.setFont(QFont("Microsoft JhengHei", 9))
        p.setPen(QColor("#7d8ba8"))
        p.drawText(QRectF(plot_r.x(), plot_r.bottom() + 4, 90, 16), Qt.AlignLeft, pts_src[0][0][11:16])
        p.drawText(QRectF(plot_r.right() - 90, plot_r.bottom() + 4, 90, 16), Qt.AlignRight, pts_src[-1][0][11:16])
    else:
        p.setFont(QFont("Microsoft JhengHei", 11))
        p.setPen(QColor("#697591"))
        p.drawText(plot_r, Qt.AlignCenter, "本場聊天時間軸資料較少，持續累積後會自動繪製波峰曲線")

    # 右側 Top 活躍觀眾卡
    if show_top_chatters:
        rx = chart_r.right() + 18
        rw = W - 56 - rx
        top_r = QRectF(rx, by, rw, bh)
        p.setBrush(QColor("#141724"))
        p.setPen(QPen(QColor("#293047"), 1.2))
        p.drawRoundedRect(top_r, 14, 14)

        p.setFont(QFont("Microsoft JhengHei", 12, QFont.Bold))
        p.setPen(QColor("#d6deeb"))
        p.drawText(QRectF(rx + 18, by + 12, rw - 36, 24), Qt.AlignLeft | Qt.AlignVCenter, "本場最熱絡觀眾 Top 5")

        top_list = stats.get("top_chatters") or []
        rank_cols = ["#e8cf94", "#c9d4e8", "#d9a98b", "#8eaee8", "#a898cc"]
        if top_list:
            row_h = min(36, (bh - 52) / max(1, len(top_list)))
            for idx, (nm, cnt) in enumerate(top_list[:5]):
                ry = by + 44 + idx * row_h
                p.setFont(QFont("Microsoft JhengHei", 11, QFont.Bold))
                p.setPen(QColor(rank_cols[idx % len(rank_cols)]))
                p.drawText(QRectF(rx + 18, ry, 28, row_h), Qt.AlignLeft | Qt.AlignVCenter, f"#{idx + 1}")
                p.setPen(QColor("#d6deeb"))
                elided = p.fontMetrics().elidedText(nm, Qt.ElideRight, int(rw - 124))
                p.drawText(QRectF(rx + 48, ry, rw - 124, row_h), Qt.AlignLeft | Qt.AlignVCenter, elided)
                p.setPen(QColor("#8e9db8"))
                p.drawText(QRectF(rx + rw - 82, ry, 64, row_h), Qt.AlignRight | Qt.AlignVCenter, f"{cnt} 則")
        else:
            p.setFont(QFont("Microsoft JhengHei", 11))
            p.setPen(QColor("#697591"))
            p.drawText(QRectF(rx + 16, by + 46, rw - 32, bh - 60), Qt.AlignCenter, "尚無發言名單")

    # 6. 底部感謝語 + 品牌簽名
    fy = H - 56 - 30
    p.setFont(QFont("Microsoft JhengHei", 12, QFont.Bold))
    p.setPen(QColor("#b8c5de"))
    p.drawText(QRectF(56, fy, W - 260, 26), Qt.AlignLeft | Qt.AlignVCenter, footer_note or "")

    p.setFont(QFont("Microsoft JhengHei", 10, QFont.Bold))
    p.setPen(QColor("#62708f"))
    p.drawText(QRectF(W - 220, fy, 164, 26), Qt.AlignRight | Qt.AlignVCenter, "YTSC Studio")

    p.end()
    return pix


class StreamSummaryDialog(QDialog):
    """下播戰報卡預覽與匯出對話框（一鍵複製圖片 / 存檔 PNG / 金額隱私切換）"""

    thumb_ready = pyqtSignal(bytes)

    def __init__(self, stats: dict, total_twd: int = 0, don_count: int = 0, parent=None):
        super().__init__(parent)
        self.stats = stats
        self.total_twd = total_twd
        self.don_count = don_count
        self.thumb_pixmap = None
        self.rendered_pixmap = None

        self.setWindowTitle("下播戰報卡生成器 (Stream Recap Poster)")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.resize(920, 660)
        self.setStyleSheet(MAIN_STYLESHEET)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 16)
        root.setSpacing(12)

        # 預覽圖框
        prev_card = make_card_frame()
        pv = QVBoxLayout(prev_card)
        pv.setContentsMargins(12, 12, 12, 12)
        self.lbl_preview = QLabel()
        self.lbl_preview.setAlignment(Qt.AlignCenter)
        self.lbl_preview.setMinimumSize(820, 462)
        self.lbl_preview.setStyleSheet(f"background-color: {BG_CRUST}; border-radius: 10px;")
        pv.addWidget(self.lbl_preview)
        root.addWidget(prev_card, 1)

        # 控制選項列
        ctrl_card = make_card_frame()
        cv = QVBoxLayout(ctrl_card)
        cv.setContentsMargins(14, 10, 14, 12)
        cv.setSpacing(10)

        opt_h = QHBoxLayout()
        opt_h.setSpacing(14)
        self.chk_show_rev = QCheckBox("顯示本場收益金額（預設隱藏以保護隱私）")
        self.chk_show_rev.setChecked(False)
        self.chk_show_rev.stateChanged.connect(self.rebuild_poster)

        self.chk_show_top = QCheckBox("顯示活躍觀眾 Top 5")
        self.chk_show_top.setChecked(True)
        self.chk_show_top.stateChanged.connect(self.rebuild_poster)

        opt_h.addWidget(self.chk_show_rev)
        opt_h.addWidget(self.chk_show_top)
        opt_h.addStretch()
        cv.addLayout(opt_h)

        foot_h = QHBoxLayout()
        foot_h.setSpacing(10)
        foot_h.addWidget(QLabel("感謝結語："))
        self.edit_footer = QLineEdit("謝謝今天前來收看的大家，下次直播見。")
        self.edit_footer.setFixedHeight(32)
        self.edit_footer.textChanged.connect(self.rebuild_poster)

        self.btn_copy = QPushButton(" 複製圖片到剪貼簿")
        self.btn_copy.setIcon(get_duotone_icon("layers", 15, "blue"))
        self.btn_copy.setIconSize(QSize(15, 15))
        self.btn_copy.setFixedHeight(34)
        self.btn_copy.setStyleSheet(PRIMARY_BTN_STYLE)
        self.btn_copy.setCursor(Qt.PointingHandCursor)
        self.btn_copy.clicked.connect(self.copy_to_clipboard)

        self.btn_save = QPushButton(" 儲存 PNG 圖片")
        self.btn_save.setIcon(get_duotone_icon("download", 15, "green"))
        self.btn_save.setIconSize(QSize(15, 15))
        self.btn_save.setFixedHeight(34)
        self.btn_save.setStyleSheet(SUCCESS_BTN_STYLE)
        self.btn_save.setCursor(Qt.PointingHandCursor)
        self.btn_save.clicked.connect(self.save_png)

        foot_h.addWidget(self.edit_footer, 1)
        foot_h.addWidget(self.btn_copy)
        foot_h.addWidget(self.btn_save)
        cv.addLayout(foot_h)
        root.addWidget(ctrl_card)

        self.thumb_ready.connect(self._on_thumb_loaded)
        self.rebuild_poster()

        t_url = (stats.get("thumb_url") or "").strip()
        if t_url:
            threading.Thread(target=self._fetch_thumb, args=(t_url,), daemon=True).start()

    def _fetch_thumb(self, url: str) -> None:
        try:
            resp = get_http_session().get(url, timeout=6)
            if resp.status_code == 200 and resp.content:
                self.thumb_ready.emit(resp.content)
        except Exception:
            pass

    def _on_thumb_loaded(self, data: bytes) -> None:
        pm = QPixmap()
        if pm.loadFromData(data):
            self.thumb_pixmap = pm
            self.rebuild_poster()

    def rebuild_poster(self) -> None:
        self.rendered_pixmap = render_stream_summary_pixmap(
            self.stats,
            total_twd=self.total_twd,
            don_count=self.don_count,
            show_revenue=self.chk_show_rev.isChecked(),
            show_top_chatters=self.chk_show_top.isChecked(),
            footer_note=self.edit_footer.text().strip(),
            thumb_pixmap=self.thumb_pixmap,
        )
        scaled = self.rendered_pixmap.scaled(860, 484, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.lbl_preview.setPixmap(scaled)

    def copy_to_clipboard(self) -> None:
        if self.rendered_pixmap:
            QApplication.clipboard().setPixmap(self.rendered_pixmap)
            flash_button_success(self.btn_copy, " 已複製圖片", duration_ms=1300, icon_size=15)

    def save_png(self) -> None:
        if not self.rendered_pixmap:
            return
        d_tag = (self.stats.get("start_time") or datetime.now().strftime("%Y-%m-%d"))[:10].replace("-", "")
        default_name = f"StreamRecap_{d_tag}.png"
        path, _ = QFileDialog.getSaveFileName(self, "儲存下播戰報卡", default_name, "PNG Image (*.png)")
        if path:
            self.rendered_pixmap.save(path, "PNG")
            flash_button_success(self.btn_save, " 已儲存 PNG", duration_ms=1300, icon_size=15)
