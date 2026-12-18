import os
import shutil
import tempfile
import zipfile
from datetime import datetime
from typing import Dict, List, Optional

from PyQt5.QtCore import Qt, QUrl
from PyQt5.QtGui import QDesktopServices, QIcon
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from config import AUDIENCE_DB_FILE, CONFIG_FILE, ICON_FILE
from database import AudienceDatabase
from icons import get_duotone_icon, get_duotone_pixmap
from theme import (
    ACCENT_BLUE,
    ACCENT_GREEN,
    AMBER_BTN_STYLE,
    DANGER_BTN_STYLE,
    MAIN_STYLESHEET,
    SUCCESS_BTN_STYLE,
    TEXT_MUTED,
    TEXT_SUB,
    make_card_frame,
)
from widgets_common import NoFocusItemDelegate


class BackupManager:
    """自動定時本機備份與一鍵還原管理器（使用 SQLite Online Backup API 確保零毀損）"""

    def __init__(self, main_app, backup_dir: Optional[str] = None):
        self.main_app = main_app
        base_dir = os.path.dirname(os.path.abspath(CONFIG_FILE)) if os.path.isabs(CONFIG_FILE) else os.getcwd()
        self.backup_dir = backup_dir or os.path.join(base_dir, "backups")
        os.makedirs(self.backup_dir, exist_ok=True)

    def _get_target_files(self) -> List[tuple]:
        """回傳目前實際生效的資料檔清單 [(archive_name, abs_path)]"""
        import config as cfg_mod

        return [
            ("config.json", cfg_mod.CONFIG_FILE),
            ("cards_data.json", cfg_mod.DATA_FILE),
            ("revenue_data.json", cfg_mod.REVENUE_FILE),
            ("audience.db", cfg_mod.AUDIENCE_DB_FILE),
        ]

    def get_settings(self) -> dict:
        s = getattr(self.main_app, "backup_settings", None)
        if not isinstance(s, dict):
            s = {
                "enabled": True,
                "interval_minutes": 60,
                "backup_on_exit": True,
                "max_keep": 10,
                "last_backup_ts": "",
            }
            self.main_app.backup_settings = s
        s.setdefault("enabled", True)
        s.setdefault("interval_minutes", 60)
        s.setdefault("backup_on_exit", True)
        s.setdefault("max_keep", 10)
        s.setdefault("last_backup_ts", "")
        return s

    def create_backup(self, tag: str = "auto") -> str:
        """建立帶時間戳的 zip 備份檔並自動修剪過舊備份，回傳 zip 路徑"""
        os.makedirs(self.backup_dir, exist_ok=True)
        now = datetime.now()
        safe_tag = "".join(ch for ch in tag if ch.isalnum() or ch in ("_", "-")) or "auto"
        zip_name = f"ytsc_backup_{now.strftime('%Y%m%d_%H%M%S')}_{safe_tag}.zip"
        zip_path = os.path.join(self.backup_dir, zip_name)

        # 先同步確保設定與背景檔案都已落盤
        if hasattr(self.main_app, "storage"):
            self.main_app.storage.wait_all(timeout=2.0)

        tmp_dir = tempfile.mkdtemp(prefix="ytsc_bak_")
        try:
            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for arc_name, src_path in self._get_target_files():
                    if arc_name == "audience.db" and getattr(self.main_app, "audience_db", None):
                        tmp_db = os.path.join(tmp_dir, "audience.db")
                        try:
                            self.main_app.audience_db.backup_to_file(tmp_db)
                            if os.path.exists(tmp_db):
                                zf.write(tmp_db, arcname="audience.db")
                                continue
                        except Exception:
                            pass
                    if src_path and os.path.exists(src_path):
                        zf.write(src_path, arcname=arc_name)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

        s = self.get_settings()
        s["last_backup_ts"] = now.strftime("%Y-%m-%d %H:%M:%S")
        self.prune_old_backups(int(s.get("max_keep", 10)))
        return zip_path

    def prune_old_backups(self, max_keep: int = 10) -> None:
        keep = max(3, int(max_keep or 10))
        items = self.list_backups()
        for old in items[keep:]:
            try:
                os.remove(old["path"])
            except OSError:
                pass

    def list_backups(self) -> List[Dict]:
        if not os.path.isdir(self.backup_dir):
            return []
        out = []
        for fn in os.listdir(self.backup_dir):
            if not (fn.startswith("ytsc_backup_") and fn.endswith(".zip")):
                continue
            fp = os.path.join(self.backup_dir, fn)
            try:
                st = os.stat(fp)
                with zipfile.ZipFile(fp, "r") as zf:
                    names = zf.namelist()
                out.append(
                    {
                        "filename": fn,
                        "path": fp,
                        "size_bytes": st.st_size,
                        "mtime": st.st_mtime,
                        "time_str": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                        "files": names,
                    }
                )
            except (OSError, zipfile.BadZipFile):
                continue
        out.sort(key=lambda x: x["mtime"], reverse=True)
        return out

    def maybe_run_scheduled_backup(self, tag: str = "auto") -> Optional[str]:
        s = self.get_settings()
        if not s.get("enabled", True):
            return None
        interval_min = max(10, int(s.get("interval_minutes", 60) or 60))
        last_ts = (s.get("last_backup_ts") or "").strip()
        should_run = True
        if last_ts:
            try:
                dt = datetime.strptime(last_ts[:19], "%Y-%m-%d %H:%M:%S")
                elapsed = (datetime.now() - dt).total_seconds() / 60.0
                if elapsed < interval_min:
                    should_run = False
            except ValueError:
                pass
        if should_run:
            return self.create_backup(tag=tag)
        return None

    def restore_backup(self, zip_path: str) -> bool:
        """還原指定備份：還原前先自動建立一份 pre_restore 安全快照"""
        if not zip_path or not os.path.exists(zip_path):
            return False

        # 還原前先保底備份現況
        try:
            self.create_backup(tag="pre_restore")
        except Exception:
            pass

        if hasattr(self.main_app, "storage"):
            self.main_app.storage.wait_all(timeout=3.0)

        # 暫時關閉 SQLite 連線以便覆寫 audience.db
        db = getattr(self.main_app, "audience_db", None)
        db_path = db.db_path if db else AUDIENCE_DB_FILE
        if db is not None:
            db.close()

        target_map = dict(self._get_target_files())
        tmp_dir = tempfile.mkdtemp(prefix="ytsc_rst_")
        try:
            with zipfile.ZipFile(zip_path, "r") as zf:
                zf.extractall(tmp_dir)
            for arc_name, dest_path in target_map.items():
                src_f = os.path.join(tmp_dir, arc_name)
                if os.path.exists(src_f) and dest_path:
                    # 清除 WAL / SHM 殘留檔避免舊交易覆蓋還原後的 DB
                    if arc_name == "audience.db":
                        for suffix in ("-wal", "-shm"):
                            wal_p = dest_path + suffix
                            if os.path.exists(wal_p):
                                try:
                                    os.remove(wal_p)
                                except OSError:
                                    pass
                    shutil.copy2(src_f, dest_path)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

        # 重新開啟資料庫並重載所有資料與 UI
        self.main_app.audience_db = AudienceDatabase(db_path)
        self.main_app.load_config()
        self.main_app.load_cards()
        self.main_app.load_revenue()
        if hasattr(self.main_app, "refresh_audience_list"):
            self.main_app.refresh_audience_list()
        if hasattr(self.main_app, "refresh_all_previews"):
            self.main_app.refresh_all_previews()
        return True

    def delete_backup(self, zip_path: str) -> bool:
        try:
            if zip_path and os.path.exists(zip_path):
                os.remove(zip_path)
                return True
        except OSError:
            pass
        return False


class BackupManagerDialog(QDialog):
    """自動備份與一鍵還原管理視窗"""

    def __init__(self, manager: BackupManager, parent=None):
        super().__init__(parent)
        self.manager = manager
        self.backups_cache: List[Dict] = []

        self.setWindowTitle("自動備份與資料還原 (Backup & Restore)")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.resize(680, 560)
        self.setStyleSheet(MAIN_STYLESHEET)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 16)
        root.setSpacing(12)

        # 1. 自動備份規則設定卡
        cfg_card = make_card_frame()
        cv = QVBoxLayout(cfg_card)
        cv.setContentsMargins(14, 12, 14, 12)
        cv.setSpacing(10)

        h1 = QHBoxLayout()
        h1.setSpacing(8)
        ico = QLabel()
        ico.setPixmap(get_duotone_pixmap("download", 18, "green"))
        lbl_t = QLabel("自動定時本機備份設定")
        lbl_t.setStyleSheet(f"font-size: 14px; font-weight: bold; color: {ACCENT_GREEN};")
        self.lbl_last = QLabel("")
        self.lbl_last.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
        h1.addWidget(ico)
        h1.addWidget(lbl_t)
        h1.addStretch()
        h1.addWidget(self.lbl_last)
        cv.addLayout(h1)

        s = self.manager.get_settings()
        r1 = QHBoxLayout()
        r1.setSpacing(12)
        self.chk_enabled = QCheckBox("啟用定時自動備份")
        self.chk_enabled.setChecked(bool(s.get("enabled", True)))
        self.chk_enabled.stateChanged.connect(self._save_settings)

        self.chk_exit = QCheckBox("關閉程式時自動備份")
        self.chk_exit.setChecked(bool(s.get("backup_on_exit", True)))
        self.chk_exit.stateChanged.connect(self._save_settings)

        r1.addWidget(self.chk_enabled)
        r1.addWidget(self.chk_exit)
        r1.addStretch()
        cv.addLayout(r1)

        r2 = QHBoxLayout()
        r2.setSpacing(10)
        r2.addWidget(QLabel("定時間隔："))
        self.combo_interval = QComboBox()
        for mins, label in ((30, "每 30 分鐘"), (60, "每 1 小時"), (360, "每 6 小時"), (1440, "每天一次")):
            self.combo_interval.addItem(label, mins)
        cur_i = self.combo_interval.findData(int(s.get("interval_minutes", 60) or 60))
        self.combo_interval.setCurrentIndex(cur_i if cur_i >= 0 else 1)
        self.combo_interval.setFixedSize(116, 30)
        self.combo_interval.currentIndexChanged.connect(self._save_settings)

        r2.addWidget(self.combo_interval)
        r2.addSpacing(8)
        r2.addWidget(QLabel("最多保留份數："))
        self.spin_keep = QSpinBox()
        self.spin_keep.setRange(3, 50)
        self.spin_keep.setValue(int(s.get("max_keep", 10) or 10))
        self.spin_keep.setSuffix(" 份")
        self.spin_keep.setFixedSize(84, 30)
        self.spin_keep.valueChanged.connect(self._save_settings)
        r2.addWidget(self.spin_keep)
        r2.addStretch()
        cv.addLayout(r2)

        lbl_scope = QLabel("備份內容包含：audience.db（觀眾備註 / 標籤 / 歷史留言）、revenue_data.json、config.json、cards_data.json")
        lbl_scope.setStyleSheet(f"font-size: 11px; color: {TEXT_SUB};")
        lbl_scope.setWordWrap(True)
        cv.addWidget(lbl_scope)
        root.addWidget(cfg_card)

        # 2. 備份歷史清單卡
        list_card = make_card_frame()
        lv = QVBoxLayout(list_card)
        lv.setContentsMargins(14, 12, 14, 12)
        lv.setSpacing(8)

        lh = QHBoxLayout()
        lbl_l = QLabel("本機備份存檔清單")
        lbl_l.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {ACCENT_BLUE};")
        btn_open_dir = QPushButton(" 開啟備份資料夾")
        btn_open_dir.setIcon(get_duotone_icon("layers", 14, "slate"))
        btn_open_dir.setFixedHeight(28)
        btn_open_dir.setStyleSheet("font-size: 12px; padding: 2px 10px;")
        btn_open_dir.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self.manager.backup_dir)))
        lh.addWidget(lbl_l)
        lh.addStretch()
        lh.addWidget(btn_open_dir)
        lv.addLayout(lh)

        self.list_widget = QListWidget()
        self.list_widget.setItemDelegate(NoFocusItemDelegate(self.list_widget))
        self.list_widget.setFocusPolicy(Qt.NoFocus)
        lv.addWidget(self.list_widget, 1)

        btn_h = QHBoxLayout()
        btn_h.setSpacing(8)
        btn_now = QPushButton(" 立即備份")
        btn_now.setIcon(get_duotone_icon("download", 15, "green"))
        btn_now.setFixedHeight(36)
        btn_now.setStyleSheet(SUCCESS_BTN_STYLE)
        btn_now.clicked.connect(self._do_manual_backup)

        btn_restore = QPushButton(" 還原選取備份")
        btn_restore.setIcon(get_duotone_icon("refresh", 15, "amber"))
        btn_restore.setFixedHeight(36)
        btn_restore.setStyleSheet(AMBER_BTN_STYLE)
        btn_restore.clicked.connect(self._do_restore)

        btn_del = QPushButton(" 刪除")
        btn_del.setIcon(get_duotone_icon("trash", 15, "rose"))
        btn_del.setFixedHeight(36)
        btn_del.setStyleSheet(DANGER_BTN_STYLE)
        btn_del.clicked.connect(self._do_delete)

        btn_h.addWidget(btn_now, 2)
        btn_h.addWidget(btn_restore, 2)
        btn_h.addWidget(btn_del, 1)
        lv.addLayout(btn_h)
        root.addWidget(list_card, 1)

        self.refresh_list()

    def _save_settings(self) -> None:
        s = self.manager.get_settings()
        s["enabled"] = self.chk_enabled.isChecked()
        s["backup_on_exit"] = self.chk_exit.isChecked()
        s["interval_minutes"] = int(self.combo_interval.currentData() or 60)
        s["max_keep"] = self.spin_keep.value()
        if hasattr(self.manager.main_app, "save_config"):
            self.manager.main_app.save_config()

    def refresh_list(self) -> None:
        self.backups_cache = self.manager.list_backups()
        self.list_widget.clear()
        s = self.manager.get_settings()
        last_ts = s.get("last_backup_ts") or "尚未建立"
        self.lbl_last.setText(f"上次備份：{last_ts}")

        for b in self.backups_cache:
            kb = b["size_bytes"] / 1024.0
            sz_txt = f"{kb / 1024.0:.2f} MB" if kb >= 1024 else f"{kb:.1f} KB"
            self.list_widget.addItem(f"{b['time_str']}   |   {b['filename']}   ({sz_txt} · {len(b['files'])} 檔)")

    def _do_manual_backup(self) -> None:
        path = self.manager.create_backup(tag="manual")
        if hasattr(self.manager.main_app, "save_config"):
            self.manager.main_app.save_config()
        self.refresh_list()
        if hasattr(self.manager.main_app, "show_toast"):
            self.manager.main_app.show_toast(f"備份完成：{os.path.basename(path)}")

    def _do_restore(self) -> None:
        row = self.list_widget.currentRow()
        if not (0 <= row < len(self.backups_cache)):
            return
        b = self.backups_cache[row]
        reply = QMessageBox.question(
            self,
            "確認還原備份",
            f"確定要還原「{b['filename']}」嗎？\n\n（系統會先自動備份目前資料一份再執行還原）",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply == QMessageBox.Yes:
            ok = self.manager.restore_backup(b["path"])
            self.refresh_list()
            if ok and hasattr(self.manager.main_app, "show_toast"):
                self.manager.main_app.show_toast("已成功還原所選備份並重新載入資料！")

    def _do_delete(self) -> None:
        row = self.list_widget.currentRow()
        if not (0 <= row < len(self.backups_cache)):
            return
        b = self.backups_cache[row]
        if self.manager.delete_backup(b["path"]):
            self.refresh_list()
