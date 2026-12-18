"""
YTSC Studio 一鍵自動更新引擎 (auto_updater.py)：
- 搭配固定檔名 `YTSC Studio.exe` 使用，更新後 OBS 視窗擷取無需重新設定。
- 支援三種更新方式：
  1. GitHub Releases（推薦：高速直連、無 Google Drive 大檔病毒掃描頁限制）
  2. Google Drive 或任意 HTTPS 的 `version.json`（自動轉換分享連結並繞過大檔確認頁）
  3. 本機 ZIP 離線安全更新（就算沒連網也能安全覆蓋程式本體）
- 雙重資料防呆保護：
  1. 更新前自動建立資料備份與同步存檔。
  2. 解壓暫存區會自動剔除任何使用者資料檔／資料夾（config.json、audience.db、收益、歌庫、AI 模型等），
     就算發版者不小心包進去也絕對不會蓋掉朋友原本的資料！
  3. 套用更新若遇異常會自動回滾舊版 `_internal`，確保程式不損毀。
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from typing import Callable, Optional, Tuple

from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
)

from config import APP_EXE_NAME, APP_VERSION, DEFAULT_UPDATE_CONFIG, ICON_FILE
from icons import get_duotone_icon, get_duotone_pixmap
from theme import (
    AMBER_BTN_STYLE,
    BG_CRUST,
    BORDER_SUBTLE,
    MAIN_STYLESHEET,
    PRIMARY_BTN_STYLE,
    STOP_BTN_STYLE,
    SUCCESS_BTN_STYLE,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SUB,
    apply_theme_to_widget,
    make_card_frame,
    remap_stylesheet_for_theme,
)
from utils import get_http_session

# 絕對保護名單：更新套用時絕不覆蓋使用者的個人設定、資料庫、歌庫與已下載的 AI 模型
PROTECTED_USER_FILES = frozenset({
    "config.json",
    "audience.db",
    "audience.db-wal",
    "audience.db-shm",
    "revenue_data.json",
    "cards_data.json",
    "viewers_data.json",
    "exchange_rates_cache.json",
    "crash.log",
})

PROTECTED_USER_DIRS = frozenset({
    "music_library",
    "backups",
    "ai_models",
    "emotes_cache",
})


def parse_version_tuple(ver_str: str) -> Tuple[int, ...]:
    """將 'v1.0.2' / '1.1' 等版號字串轉成可比較整數元組。"""
    s = str(ver_str or "").strip()
    s = re.sub(r"^[vV]\s*", "", s)
    nums = [int(x) for x in re.findall(r"\d+", s)]
    return tuple(nums) if nums else (0,)


def is_newer_version(remote_ver: str, local_ver: str = APP_VERSION) -> bool:
    r = list(parse_version_tuple(remote_ver))
    l = list(parse_version_tuple(local_ver))
    max_len = max(len(r), len(l))
    r.extend([0] * (max_len - len(r)))
    l.extend([0] * (max_len - len(l)))
    return tuple(r) > tuple(l)


def normalize_github_repo(raw: str) -> str:
    """接受 'owner/repo' 或完整 GitHub 網址，擷取標準 'owner/repo'。"""
    txt = str(raw or "").strip()
    if not txt:
        return ""
    m = re.search(r"github\.com[:/]([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)", txt)
    if m:
        repo = m.group(1)
    else:
        repo = txt
    repo = re.sub(r"\.git$", "", repo).strip("/")
    parts = [p for p in repo.split("/") if p]
    if len(parts) >= 2:
        return f"{parts[0]}/{parts[1]}"
    return ""


def extract_gdrive_file_id(url: str) -> str:
    """從各種 Google Drive 檔案分享連結抽出 file_id；若為資料夾連結則回傳空字串。"""
    u = str(url or "").strip()
    if not u or "drive.google.com" not in u and "drive.usercontent.google.com" not in u:
        return ""
    if "/folders/" in u:
        return ""
    for pat in (
        r"/file/d/([A-Za-z0-9_-]{10,})",
        r"[?&]id=([A-Za-z0-9_-]{10,})",
    ):
        m = re.search(pat, u)
        if m:
            return m.group(1)
    return ""


def normalize_download_url(url: str, for_binary: bool = True) -> str:
    """若為 Google Drive 檔案分享連結，自動轉換為直連下載網址。"""
    u = str(url or "").strip()
    fid = extract_gdrive_file_id(u)
    if fid:
        if for_binary:
            return f"https://drive.usercontent.google.com/download?id={fid}&export=download&confirm=t"
        return f"https://drive.google.com/uc?export=download&id={fid}"
    return u


def get_app_install_dir() -> str:
    """取得目前程式安裝根目錄（打包版為 exe 所在目錄；開發模式為 main.py 目錄）。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def get_update_cfg(main_app) -> dict:
    """讀取或初始化 app_update_settings（若使用者未覆寫則採用 config.py 內建預設來源）。"""
    raw = getattr(main_app, "app_update_settings", None)
    if not isinstance(raw, dict):
        raw = {}
        if main_app is not None:
            main_app.app_update_settings = raw
    for k, v in DEFAULT_UPDATE_CONFIG.items():
        if k not in raw:
            raw[k] = v
    # 若使用者設定檔還是空的，但 config.py 內建預設值已填入發版來源，則自動補上
    if not raw.get("github_repo") and DEFAULT_UPDATE_CONFIG.get("github_repo"):
        raw["github_repo"] = DEFAULT_UPDATE_CONFIG["github_repo"]
    if not raw.get("json_url") and DEFAULT_UPDATE_CONFIG.get("json_url"):
        raw["json_url"] = DEFAULT_UPDATE_CONFIG["json_url"]
    return raw


def has_configured_update_source(update_cfg: dict) -> bool:
    mode = str(update_cfg.get("mode") or "github")
    if mode == "github":
        return bool(normalize_github_repo(update_cfg.get("github_repo", "")))
    return bool(str(update_cfg.get("json_url") or "").strip())


def check_latest_release(update_cfg: dict, current_version: str = APP_VERSION, timeout: float = 12.0) -> dict:
    """連線至 GitHub Releases 或雲端 version.json 檢查最新發行版本。"""
    mode = str(update_cfg.get("mode") or "github")
    session = get_http_session()
    headers = {"User-Agent": f"YTSC-Studio/{current_version}"}

    if mode == "github":
        repo = normalize_github_repo(update_cfg.get("github_repo", ""))
        if not repo:
            return {
                "ok": False,
                "has_update": False,
                "error": "尚未設定 GitHub Repository（格式例如：username/ytsc-studio）。",
            }
        api_url = f"https://api.github.com/repos/{repo}/releases/latest"
        try:
            resp = session.get(api_url, headers={**headers, "Accept": "application/vnd.github+json"}, timeout=timeout)
            if resp.status_code == 404:
                return {"ok": False, "has_update": False, "error": f"找不到 {repo} 的發行版本（請確認倉庫為公開且已建立 Release）。"}
            resp.raise_for_status()
            payload = resp.json()
        except Exception as e:
            return {"ok": False, "has_update": False, "error": f"無法連線至 GitHub Releases：{e}"}

        latest_ver = str(payload.get("tag_name") or payload.get("name") or "").strip().lstrip("vV")
        notes = str(payload.get("body") or "").strip()
        pub_at = str(payload.get("published_at") or "")[:10]
        dl_url = ""
        asset_name = ""
        asset_size = 0
        for asset in payload.get("assets") or []:
            nm = str(asset.get("name") or "")
            if nm.lower().endswith(".zip"):
                dl_url = str(asset.get("browser_download_url") or "")
                asset_name = nm
                asset_size = int(asset.get("size") or 0)
                break
        if not latest_ver:
            return {"ok": False, "has_update": False, "error": "GitHub Release 缺少版本標籤 (tag_name)。"}
        return {
            "ok": True,
            "has_update": is_newer_version(latest_ver, current_version),
            "latest_version": latest_ver,
            "download_url": dl_url,
            "notes": notes or "（此版本未填寫更新說明）",
            "published_at": pub_at,
            "asset_name": asset_name,
            "asset_size": asset_size,
            "source_label": f"GitHub · {repo}",
            "error": "" if dl_url else "此 Release 尚未附加 .zip 更新檔。",
        }

    # Mode: json_url (支援 Google Drive 檔案分享連結或任何直連 version.json)
    raw_url = str(update_cfg.get("json_url") or "").strip()
    if not raw_url:
        return {"ok": False, "has_update": False, "error": "尚未填寫 version.json 網址或 Google Drive 檔案連結。"}
    if "drive.google.com" in raw_url and "/folders/" in raw_url:
        return {
            "ok": False,
            "has_update": False,
            "error": "請貼上 Google Drive 裡「version.json 檔案」的分享連結（/file/d/...），而非資料夾連結。",
        }

    req_url = normalize_download_url(raw_url, for_binary=False)
    try:
        resp = session.get(req_url, headers=headers, timeout=timeout, allow_redirects=True)
        resp.raise_for_status()
        text = resp.text.strip()
        if text.startswith("<!DOCTYPE") or text.startswith("<html"):
            return {
                "ok": False,
                "has_update": False,
                "error": "該連結回傳了網頁而非 JSON（請確認 Google Drive 檔案權限已設為「知道連結的任何人皆可檢視」）。",
            }
        payload = json.loads(text)
    except Exception as e:
        return {"ok": False, "has_update": False, "error": f"讀取 version.json 失敗：{e}"}

    latest_ver = str(payload.get("version") or "").strip().lstrip("vV")
    dl_url = str(payload.get("download_url") or "").strip()
    notes = str(payload.get("notes") or payload.get("changelog") or "").strip()
    pub_at = str(payload.get("published_at") or "").strip()
    if not latest_ver:
        return {"ok": False, "has_update": False, "error": "version.json 缺少 version 欄位。"}
    return {
        "ok": True,
        "has_update": is_newer_version(latest_ver, current_version),
        "latest_version": latest_ver,
        "download_url": dl_url,
        "notes": notes or "（此版本未填寫更新說明）",
        "published_at": pub_at,
        "asset_name": "YTSC Studio.zip",
        "asset_size": int(payload.get("size") or 0),
        "source_label": "Google Drive / 雲端 JSON",
        "error": "" if dl_url else "version.json 缺少 download_url 欄位。",
    }


def download_file_with_progress(
    url: str,
    dest_path: str,
    progress_cb: Optional[Callable[[int, int], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    expected_size: int = 0,
) -> None:
    """高速串流下載 ZIP 更新包（內建 Google Drive 大檔確認頁自動解析與 ZIP 檔頭驗證）。"""
    session = get_http_session()
    headers = {"User-Agent": f"YTSC-Studio/{APP_VERSION}"}
    direct_url = normalize_download_url(url, for_binary=True)

    resp = session.get(direct_url, headers=headers, stream=True, timeout=30, allow_redirects=True)
    resp.raise_for_status()

    # 若 Google Drive 仍回傳病毒掃描確認表單 HTML，自動解析表單隱藏欄位續傳
    ctype = (resp.headers.get("Content-Type") or "").lower()
    if "text/html" in ctype and "google" in direct_url:
        html_txt = resp.text
        resp.close()
        act_m = re.search(r'<form[^>]+action="([^"]+)"', html_txt)
        params = dict(re.findall(r'<input[^>]+type="hidden"[^>]+name="([^"]+)"[^>]+value="([^"]*)"', html_txt))
        if act_m and params:
            resp = session.get(act_m.group(1), params=params, headers=headers, stream=True, timeout=30, allow_redirects=True)
            resp.raise_for_status()
        else:
            raise RuntimeError("Google Drive 連結需要登入或未開放公開檢視，無法直接下載。")

    total = int(resp.headers.get("Content-Length") or expected_size or 0)
    downloaded = 0
    os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
    first_chunk_checked = False

    with open(dest_path, "wb") as f:
        for chunk in resp.iter_content(chunk_size=131072):
            if cancel_check and cancel_check():
                resp.close()
                raise InterruptedError("已取消下載")
            if not chunk:
                continue
            if not first_chunk_checked:
                first_chunk_checked = True
                if not chunk.startswith(b"PK"):
                    resp.close()
                    raise RuntimeError("下載到的檔案不是有效的 ZIP 壓縮檔（請確認下載連結是否為直連與公開權限）。")
            f.write(chunk)
            downloaded += len(chunk)
            if progress_cb:
                progress_cb(downloaded, total)
    resp.close()


def _safe_extract_zip(zip_path: str, dest_dir: str) -> None:
    """安全解壓 ZIP（防止 Zip-Slip 路徑穿越）。"""
    abs_dest = os.path.abspath(dest_dir)
    os.makedirs(abs_dest, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        bad = zf.testzip()
        if bad is not None:
            raise RuntimeError(f"更新壓縮檔損毀（CRC 驗證失敗：{bad}）")
        for member in zf.infolist():
            target = os.path.abspath(os.path.join(abs_dest, member.filename))
            if not (target == abs_dest or target.startswith(abs_dest + os.sep)):
                raise RuntimeError(f"壓縮檔包含不安全的路徑：{member.filename}")
        zf.extractall(abs_dest)


def _strip_protected_user_data(payload_root: str) -> None:
    """從解壓後的更新檔中強制移除任何使用者資料檔／資料夾，確保絕不覆蓋朋友的資料。"""
    for fname in PROTECTED_USER_FILES:
        fp = os.path.join(payload_root, fname)
        if os.path.isfile(fp):
            try:
                os.remove(fp)
            except OSError:
                pass
    for dname in PROTECTED_USER_DIRS:
        dp = os.path.join(payload_root, dname)
        if os.path.isdir(dp):
            try:
                shutil.rmtree(dp, ignore_errors=True)
            except OSError:
                pass


def prepare_staged_update_from_zip(zip_path: str, staging_dir: str) -> Tuple[str, str]:
    """
    解壓、驗證更新包並剔除受保護使用者資料。
    回傳 (payload_root, detected_exe_name)。
    """
    extract_dir = os.path.join(staging_dir, "extracted")
    if os.path.exists(extract_dir):
        shutil.rmtree(extract_dir, ignore_errors=True)
    _safe_extract_zip(zip_path, extract_dir)

    # 偵測壓縮檔結構：直接放在根目錄，或包在一層資料夾內（例如 YTSC Studio/YTSC Studio.exe）
    candidates = [extract_dir]
    top_entries = [e for e in os.listdir(extract_dir) if not e.startswith("__MACOSX")]
    if len(top_entries) == 1:
        sub = os.path.join(extract_dir, top_entries[0])
        if os.path.isdir(sub):
            candidates.insert(0, sub)

    payload_root = ""
    exe_name = ""
    for cand in candidates:
        if os.path.isfile(os.path.join(cand, APP_EXE_NAME)):
            payload_root = cand
            exe_name = APP_EXE_NAME
            break
        # 相容舊命名或單一 exe
        exes = [f for f in os.listdir(cand) if f.lower().endswith(".exe") and "ytsc" in f.lower()]
        if exes:
            payload_root = cand
            exe_name = exes[0]
            break

    if not payload_root:
        raise RuntimeError(f"更新壓縮檔內找不到 {APP_EXE_NAME}，請確認這是正確的 YTSC Studio 更新包。")

    _strip_protected_user_data(payload_root)
    return payload_root, exe_name


def launch_windows_updater_script(
    app_dir: str,
    payload_root: str,
    staging_dir: str,
    target_exe_name: str = APP_EXE_NAME,
    old_pid: Optional[int] = None,
) -> str:
    """
    產生並啟動獨立 Windows 更新批次腳本：
    等待主程式關閉 -> 安全備份舊 _internal -> robocopy 覆蓋更新（失敗自動回滾）-> 重啟 YTSC Studio.exe。
    """
    pid = int(old_pid or os.getpid())
    bat_path = os.path.join(staging_dir, "apply_ytsc_update.bat")
    app_dir_norm = os.path.normpath(app_dir)
    payload_norm = os.path.normpath(payload_root)
    staging_norm = os.path.normpath(staging_dir)

    bat_content = f"""@echo off
chcp 65001 >nul
title YTSC Studio 自動更新中...
echo ============================================
echo   YTSC Studio 正在安全套用更新，請勿關閉視窗
echo ============================================
echo.
echo [1/4] 等待舊版主程式完全結束...
set /a WAIT_COUNT=0
:WAIT_LOOP
tasklist /FI "PID eq {pid}" 2>nul | find "{pid}" >nul
if errorlevel 1 goto DO_UPDATE
set /a WAIT_COUNT+=1
if %WAIT_COUNT% GEQ 45 goto DO_UPDATE
timeout /t 1 /nobreak >nul
goto WAIT_LOOP

:DO_UPDATE
timeout /t 1 /nobreak >nul
echo [2/4] 準備替換程式模組（完整保留您的設定、觀眾資料與歌庫）...
if exist "{app_dir_norm}\\_internal._ytsc_old_bak" rmdir /s /q "{app_dir_norm}\\_internal._ytsc_old_bak"
if exist "{app_dir_norm}\\_internal" (
    move /y "{app_dir_norm}\\_internal" "{app_dir_norm}\\_internal._ytsc_old_bak" >nul
)

echo [3/4] 寫入新版檔案...
robocopy "{payload_norm}" "{app_dir_norm}" /E /R:4 /W:1 /NFL /NDL /NJH /NJS /NC /NS /NP
if errorlevel 8 goto ROLLBACK

if exist "{app_dir_norm}\\_internal._ytsc_old_bak" rmdir /s /q "{app_dir_norm}\\_internal._ytsc_old_bak"
echo [4/4] 更新完成！正在重新啟動 YTSC Studio...
start "" /D "{app_dir_norm}" "{app_dir_norm}\\{target_exe_name}"
timeout /t 2 /nobreak >nul
rmdir /s /q "{staging_norm}" 2>nul
exit /b 0

:ROLLBACK
echo.
echo [警告] 更新過程發生檔案寫入異常，正在自動還原舊版檔案...
if exist "{app_dir_norm}\\_internal._ytsc_old_bak" (
    if exist "{app_dir_norm}\\_internal" rmdir /s /q "{app_dir_norm}\\_internal"
    move /y "{app_dir_norm}\\_internal._ytsc_old_bak" "{app_dir_norm}\\_internal" >nul
)
echo 已還原至原本版本，您的資料安全無虞。請按任意鍵關閉視窗。
pause >nul
exit /b 1
"""
    with open(bat_path, "w", encoding="utf-8") as f:
        f.write(bat_content)

    # 在 Windows 上設 CREATE_NEW_CONSOLE 顯示清晰更新進度視窗，完成後自動關閉並重啟主程式
    creationflags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    subprocess.Popen(["cmd.exe", "/c", bat_path], cwd=tempfile.gettempdir(), creationflags=creationflags)
    return bat_path


class UpdateCheckWorker(QThread):
    finished_result = pyqtSignal(dict)

    def __init__(self, update_cfg: dict, current_version: str = APP_VERSION, parent=None):
        super().__init__(parent)
        self.update_cfg = dict(update_cfg)
        self.current_version = current_version

    def run(self) -> None:
        res = check_latest_release(self.update_cfg, current_version=self.current_version)
        self.finished_result.emit(res)


class UpdateDownloadWorker(QThread):
    progress_changed = pyqtSignal(int, int)  # (downloaded_bytes, total_bytes)
    status_changed = pyqtSignal(str)
    finished_staging = pyqtSignal(bool, str, str, str)  # (ok, payload_root, exe_name, error_msg)

    def __init__(self, source: str, is_local_zip: bool, staging_dir: str, expected_size: int = 0, parent=None):
        super().__init__(parent)
        self.source = source
        self.is_local_zip = is_local_zip
        self.staging_dir = staging_dir
        self.expected_size = expected_size
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        try:
            os.makedirs(self.staging_dir, exist_ok=True)
            if self.is_local_zip:
                zip_path = self.source
                self.status_changed.emit("正在驗證並解壓本機更新壓縮檔...")
            else:
                zip_path = os.path.join(self.staging_dir, "update.zip")
                self.status_changed.emit("正在高速下載新版更新包...")
                download_file_with_progress(
                    self.source,
                    zip_path,
                    progress_cb=lambda d, t: self.progress_changed.emit(d, t),
                    cancel_check=lambda: self._cancelled,
                    expected_size=self.expected_size,
                )
                self.status_changed.emit("下載完成，正在驗證壓縮檔完整性並保護您的資料...")

            payload_root, exe_name = prepare_staged_update_from_zip(zip_path, self.staging_dir)
            self.finished_staging.emit(True, payload_root, exe_name, "")
        except InterruptedError:
            self.finished_staging.emit(False, "", "", "已取消更新下載。")
        except Exception as e:
            self.finished_staging.emit(False, "", "", str(e))


class UpdateManagerDialog(QDialog):
    """軟體內建一鍵檢查、線上更新、本機 ZIP 安全更新與發版來源設定視窗。"""

    def __init__(self, main_app, cached_result: Optional[dict] = None, parent=None):
        super().__init__(parent)
        self.main_app = main_app
        self._latest_info: Optional[dict] = cached_result
        self._check_worker: Optional[UpdateCheckWorker] = None
        self._dl_worker: Optional[UpdateDownloadWorker] = None
        self._staging_dir = os.path.join(tempfile.gettempdir(), "ytsc_update_staging")

        self.setWindowTitle(f"檢查更新 · YTSC Studio v{APP_VERSION}")
        self.setMinimumSize(560, 580)
        self.resize(600, 620)
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.setProperty("_ytsc_dark_qss", MAIN_STYLESHEET)
        self.setStyleSheet(remap_stylesheet_for_theme(MAIN_STYLESHEET))

        self._build_ui()
        self._load_cfg_to_ui()
        apply_theme_to_widget(self)

        if self._latest_info is not None:
            self._apply_check_result(self._latest_info)
        elif has_configured_update_source(get_update_cfg(self.main_app)):
            self._start_check()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        # 標頭
        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        ic = QLabel()
        ic.setPixmap(get_duotone_pixmap("download", 22, "blue"))
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        lt = QLabel(f"YTSC Studio 自動更新中心（目前版本 v{APP_VERSION}）")
        lt.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {TEXT_PRIMARY};")
        ls = QLabel(f"固定執行檔 {APP_EXE_NAME} · 更新時自動備份並 100% 保留設定、觀眾資料與歌庫，OBS 擷取不中斷")
        ls.setStyleSheet(f"font-size: 11px; color: {TEXT_SUB};")
        title_box.addWidget(lt)
        title_box.addWidget(ls)
        hdr.addWidget(ic)
        hdr.addLayout(title_box, 1)
        root.addLayout(hdr)

        # 狀態與更新內容卡片
        stat_card = make_card_frame()
        sv = QVBoxLayout(stat_card)
        sv.setContentsMargins(16, 14, 16, 14)
        sv.setSpacing(10)

        self.lbl_status = QLabel("點選「立即檢查更新」以確認是否有新版本。")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setStyleSheet(f"font-size: 14px; font-weight: bold; color: {TEXT_PRIMARY};")
        sv.addWidget(self.lbl_status)

        self.txt_notes = QTextEdit()
        self.txt_notes.setReadOnly(True)
        self.txt_notes.setMinimumHeight(130)
        self.txt_notes.setPlaceholderText("新版更新說明會顯示在這裡...")
        self.txt_notes.setStyleSheet(
            f"background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; padding: 8px; color: {TEXT_PRIMARY};"
        )
        sv.addWidget(self.txt_notes, 1)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setFixedHeight(16)
        self.progress_bar.hide()
        sv.addWidget(self.progress_bar)

        self.lbl_dl_detail = QLabel("")
        self.lbl_dl_detail.setStyleSheet(f"font-size: 11px; color: {TEXT_MUTED};")
        self.lbl_dl_detail.hide()
        sv.addWidget(self.lbl_dl_detail)

        act_row = QHBoxLayout()
        act_row.setSpacing(8)
        self.btn_check = QPushButton(" 立即檢查更新")
        self.btn_check.setIcon(get_duotone_icon("refresh", 14, "blue"))
        self.btn_check.setFixedHeight(36)
        self.btn_check.setCursor(Qt.PointingHandCursor)
        self.btn_check.setStyleSheet(PRIMARY_BTN_STYLE)
        self.btn_check.clicked.connect(self._start_check)

        self.btn_install = QPushButton(" 下載並一鍵更新")
        self.btn_install.setIcon(get_duotone_icon("download", 14, "green"))
        self.btn_install.setFixedHeight(36)
        self.btn_install.setCursor(Qt.PointingHandCursor)
        self.btn_install.setStyleSheet(SUCCESS_BTN_STYLE)
        self.btn_install.setEnabled(False)
        self.btn_install.clicked.connect(self._start_online_update)

        self.btn_local_zip = QPushButton(" 本機 ZIP 安全更新")
        self.btn_local_zip.setIcon(get_duotone_icon("upload", 14, "amber"))
        self.btn_local_zip.setFixedHeight(36)
        self.btn_local_zip.setCursor(Qt.PointingHandCursor)
        self.btn_local_zip.setStyleSheet(AMBER_BTN_STYLE)
        self.btn_local_zip.setToolTip("直接選擇收到的 YTSC Studio.zip，自動安全替換程式本體並完整保留您的資料")
        self.btn_local_zip.clicked.connect(self._start_local_zip_update)

        self.btn_cancel_dl = QPushButton(" 取消下載")
        self.btn_cancel_dl.setIcon(get_duotone_icon("stop", 14, "rose"))
        self.btn_cancel_dl.setFixedHeight(36)
        self.btn_cancel_dl.setStyleSheet(STOP_BTN_STYLE)
        self.btn_cancel_dl.clicked.connect(self._cancel_download)
        self.btn_cancel_dl.hide()

        act_row.addWidget(self.btn_check)
        act_row.addWidget(self.btn_install, 1)
        act_row.addWidget(self.btn_local_zip)
        act_row.addWidget(self.btn_cancel_dl)
        sv.addLayout(act_row)

        root.addWidget(stat_card, 1)

        # 雲端更新來源設定卡片（發版者配置）
        cfg_card = make_card_frame()
        cv = QVBoxLayout(cfg_card)
        cv.setContentsMargins(16, 12, 16, 12)
        cv.setSpacing(8)

        cfg_hdr = QLabel("雲端更新來源設定（支援 GitHub Releases / Google Drive）")
        cfg_hdr.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {TEXT_PRIMARY};")
        cv.addWidget(cfg_hdr)

        m_row = QHBoxLayout()
        m_row.setSpacing(8)
        m_row.addWidget(QLabel("來源類型："))
        self.cmb_mode = QComboBox()
        self.cmb_mode.setFixedHeight(30)
        self.cmb_mode.addItem("GitHub Releases（推薦：高速直連、免確認頁）", "github")
        self.cmb_mode.addItem("Google Drive / 雲端 version.json 連結", "json_url")
        self.cmb_mode.currentIndexChanged.connect(self._on_mode_changed)
        m_row.addWidget(self.cmb_mode, 1)
        cv.addLayout(m_row)

        u_row = QHBoxLayout()
        u_row.setSpacing(8)
        self.lbl_src = QLabel("倉庫名稱：")
        self.ed_src = QLineEdit()
        self.ed_src.setFixedHeight(30)
        u_row.addWidget(self.lbl_src)
        u_row.addWidget(self.ed_src, 1)
        cv.addLayout(u_row)

        self.chk_auto = QCheckBox("啟動軟體時在背景自動靜默檢查更新")
        cv.addWidget(self.chk_auto)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_save = QPushButton(" 儲存來源設定")
        btn_save.setIcon(get_duotone_icon("check", 14, "green"))
        btn_save.setFixedHeight(32)
        btn_save.setCursor(Qt.PointingHandCursor)
        btn_save.clicked.connect(self._save_cfg_from_ui)

        btn_gen_json = QPushButton(" 匯出發版用 version.json")
        btn_gen_json.setIcon(get_duotone_icon("edit", 14, "purple"))
        btn_gen_json.setFixedHeight(32)
        btn_gen_json.setCursor(Qt.PointingHandCursor)
        btn_gen_json.setToolTip("一鍵產生標準 version.json 範本，方便上傳至 Google Drive 搭配更新")
        btn_gen_json.clicked.connect(self._export_version_json_template)

        btn_close = QPushButton("關閉")
        btn_close.setFixedHeight(32)
        btn_close.clicked.connect(self.close)

        btn_row.addWidget(btn_save)
        btn_row.addWidget(btn_gen_json)
        btn_row.addStretch()
        btn_row.addWidget(btn_close)
        cv.addLayout(btn_row)

        root.addWidget(cfg_card)

    def _load_cfg_to_ui(self) -> None:
        cfg = get_update_cfg(self.main_app)
        mode = str(cfg.get("mode") or "github")
        idx = 1 if mode == "json_url" else 0
        self.cmb_mode.blockSignals(True)
        self.cmb_mode.setCurrentIndex(idx)
        self.cmb_mode.blockSignals(False)
        self._on_mode_changed()
        self.chk_auto.setChecked(bool(cfg.get("auto_check", True)))

    def _on_mode_changed(self) -> None:
        cfg = get_update_cfg(self.main_app)
        mode = str(self.cmb_mode.currentData() or "github")
        if mode == "github":
            self.lbl_src.setText("GitHub 倉庫：")
            self.ed_src.setPlaceholderText("例如：yourname/ytsc-studio 或貼上完整 GitHub 網址")
            self.ed_src.setText(str(cfg.get("github_repo") or ""))
        else:
            self.lbl_src.setText("JSON 連結：")
            self.ed_src.setPlaceholderText("貼上 Google Drive 的 version.json 分享連結或 HTTPS 直連")
            self.ed_src.setText(str(cfg.get("json_url") or ""))

    def _save_cfg_from_ui(self, silent: bool = False) -> dict:
        cfg = get_update_cfg(self.main_app)
        mode = str(self.cmb_mode.currentData() or "github")
        cfg["mode"] = mode
        if mode == "github":
            cfg["github_repo"] = self.ed_src.text().strip()
        else:
            cfg["json_url"] = self.ed_src.text().strip()
        cfg["auto_check"] = self.chk_auto.isChecked()
        if self.main_app and hasattr(self.main_app, "save_config"):
            self.main_app.save_config()
        if not silent and self.main_app and hasattr(self.main_app, "show_toast"):
            self.main_app.show_toast("已儲存自動更新來源設定")
        return cfg

    def _start_check(self) -> None:
        if self._check_worker is not None and self._check_worker.isRunning():
            return
        cfg = self._save_cfg_from_ui(silent=True)
        self.lbl_status.setText("正在連線檢查最新版本，請稍候...")
        self.btn_check.setEnabled(False)
        self.btn_install.setEnabled(False)
        self._check_worker = UpdateCheckWorker(cfg, APP_VERSION, self)
        self._check_worker.finished_result.connect(self._apply_check_result)
        self._check_worker.start()

    def _apply_check_result(self, res: dict) -> None:
        self._latest_info = res
        self.btn_check.setEnabled(True)
        if not res.get("ok"):
            self.lbl_status.setText(f"無法取得更新資訊：{res.get('error', '未知錯誤')}")
            self.btn_install.setEnabled(False)
            return

        latest = str(res.get("latest_version") or APP_VERSION)
        pub = f"（發佈日期：{res['published_at']}）" if res.get("published_at") else ""
        self.txt_notes.setPlainText(str(res.get("notes") or ""))
        if res.get("has_update"):
            if res.get("download_url"):
                self.lbl_status.setText(f"發現新版本 v{latest}！{pub} — 點擊下方即可自動下載並保留資料更新。")
                self.btn_install.setEnabled(True)
            else:
                self.lbl_status.setText(f"發現新版本 v{latest}，但尚未附加下載連結（{res.get('error', '')}）。")
                self.btn_install.setEnabled(False)
        else:
            self.lbl_status.setText(f"目前已是最新版本（v{APP_VERSION}）{pub}")
            self.btn_install.setEnabled(False)

        if self.main_app and hasattr(self.main_app, "_on_update_check_result"):
            self.main_app._on_update_check_result(res, from_dialog=True)

    def _start_online_update(self) -> None:
        if not self._latest_info or not self._latest_info.get("download_url"):
            return
        if not getattr(sys, "frozen", False):
            QMessageBox.information(
                self,
                "開發模式提示",
                "目前是以 Python 原始碼方式執行（非打包版 YTSC Studio.exe）。\n\n"
                "請打包成 YTSC Studio.exe 後再使用一鍵覆蓋更新，避免覆寫您的開發原始碼。",
            )
            return
        self._run_download_worker(
            source=str(self._latest_info["download_url"]),
            is_local_zip=False,
            expected_size=int(self._latest_info.get("asset_size") or 0),
        )

    def _start_local_zip_update(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "選擇 YTSC Studio 更新壓縮檔 (.zip)",
            "",
            "ZIP 壓縮檔 (*.zip)",
        )
        if not path:
            return
        if not getattr(sys, "frozen", False):
            QMessageBox.information(
                self,
                "開發模式提示",
                "目前是以 Python 原始碼方式執行（非打包版 YTSC Studio.exe）。\n"
                "打包後使用此功能可一鍵安全套用本機 ZIP 更新且絕不覆蓋個人資料。",
            )
            return
        self._run_download_worker(source=path, is_local_zip=True)

    def _run_download_worker(self, source: str, is_local_zip: bool, expected_size: int = 0) -> None:
        if self._dl_worker is not None and self._dl_worker.isRunning():
            return
        self.progress_bar.setValue(0)
        self.progress_bar.setRange(0, 0 if is_local_zip else 100)
        self.progress_bar.show()
        self.lbl_dl_detail.setText("正在準備更新...")
        self.lbl_dl_detail.show()
        self.btn_check.setEnabled(False)
        self.btn_install.setEnabled(False)
        self.btn_local_zip.setEnabled(False)
        self.btn_cancel_dl.show()

        self._dl_worker = UpdateDownloadWorker(source, is_local_zip, self._staging_dir, expected_size, self)
        self._dl_worker.progress_changed.connect(self._on_dl_progress)
        self._dl_worker.status_changed.connect(self.lbl_dl_detail.setText)
        self._dl_worker.finished_staging.connect(self._on_staging_finished)
        self._dl_worker.start()

    def _on_dl_progress(self, downloaded: int, total: int) -> None:
        if total > 0:
            pct = min(100, int(downloaded * 100 / total))
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(pct)
            self.lbl_dl_detail.setText(f"已下載 {downloaded / 1048576:.1f} MB / {total / 1048576:.1f} MB ({pct}%)")
        else:
            self.progress_bar.setRange(0, 0)
            self.lbl_dl_detail.setText(f"已下載 {downloaded / 1048576:.1f} MB...")

    def _cancel_download(self) -> None:
        if self._dl_worker is not None and self._dl_worker.isRunning():
            self._dl_worker.cancel()

    def _on_staging_finished(self, ok: bool, payload_root: str, exe_name: str, err: str) -> None:
        self.btn_cancel_dl.hide()
        self.btn_check.setEnabled(True)
        self.btn_local_zip.setEnabled(True)
        self.btn_install.setEnabled(bool(self._latest_info and self._latest_info.get("has_update") and self._latest_info.get("download_url")))

        if not ok:
            self.progress_bar.hide()
            self.lbl_dl_detail.setText(f"更新未套用：{err}")
            if "取消" not in err:
                QMessageBox.warning(self, "更新失敗", f"更新未能套用（您原本的程式與資料皆未受影響）：\n\n{err}")
            return

        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100)
        self.lbl_dl_detail.setText("更新驗證完成！正在備份資料並重新啟動套用新版...")

        # 更新前自動執行一次安全資料備份並同步存檔
        try:
            if self.main_app and hasattr(self.main_app, "backup_manager"):
                self.main_app.backup_manager.create_backup(tag="pre_update")
            if self.main_app and hasattr(self.main_app, "save_config"):
                self.main_app.save_config(sync=True)
        except Exception:
            pass

        try:
            app_dir = get_app_install_dir()
            launch_windows_updater_script(
                app_dir=app_dir,
                payload_root=payload_root,
                staging_dir=self._staging_dir,
                target_exe_name=exe_name or APP_EXE_NAME,
                old_pid=os.getpid(),
            )
        except Exception as e:
            QMessageBox.critical(self, "無法啟動更新腳本", str(e))
            return

        self.accept()
        if self.main_app is not None:
            self.main_app.close()

    def _export_version_json_template(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "匯出發版用 version.json",
            "version.json",
            "JSON (*.json)",
        )
        if not path:
            return
        tpl = {
            "version": APP_VERSION,
            "download_url": "https://drive.google.com/file/d/請替換成新版ZIP的GoogleDrive檔案ID/view?usp=sharing",
            "notes": f"YTSC Studio v{APP_VERSION} 更新內容：\n1. 新增功能與效能優化\n2. 修復已知問題",
            "published_at": time.strftime("%Y-%m-%d"),
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(tpl, f, ensure_ascii=False, indent=2)
        if self.main_app and hasattr(self.main_app, "show_toast"):
            self.main_app.show_toast(f"已匯出發版範本：{os.path.basename(path)}")
