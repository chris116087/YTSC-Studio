"""
開台 BGM 播放器與伴奏自動連動系統：
1. BgmAudioEngine — 雙軌等功率交叉淡入淡出音訊引擎（固定 44100 Hz float32 混音）：
   - 支援 MP3 / WAV / FLAC / M4A / OGG / AAC / OPUS / WMA（沿用 soundfile + 內建 ffmpeg，零新增相依）
   - 啟動漸入 (Fade-In)、停止／暫停漸出 (Fade-Out)、多曲切換同時雙軌漸入漸出 (Equal-Power Crossfade)
   - 平滑防爆音主音量控制、列表循環／單曲循環／隨機播放、背景非同步解碼與 LRU 快取
   - 與歌回伴奏引擎自動連動：播伴奏時平滑漸出關閉 BGM，伴奏結束／暫停後防誤觸延遲並平滑漸入恢復
2. BgmManagerDialog — 完整 BGM 管理與漸入漸出設定視窗（支援多選與拖曳匯入）
3. SidebarBgmMiniCard — 側邊欄全域常駐迷你 BGM 控制器（任一分頁皆可一秒控音／切歌／開關）
"""
from collections import OrderedDict, deque
import math
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Dict, List, Optional, Tuple

import numpy as np
from PyQt5.QtCore import QSize, Qt, QTimer, pyqtSignal, QObject
from PyQt5.QtGui import QColor, QDragEnterEvent, QDropEvent, QIcon
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSlider,
    QVBoxLayout,
)

from config import ICON_FILE
from icons import get_duotone_icon, get_duotone_pixmap
from karaoke_audio import list_output_devices
from theme import (
    ACCENT_BLUE,
    ACCENT_CYAN,
    ACCENT_GREEN,
    ACCENT_PURPLE,
    ACCENT_YELLOW,
    AMBER_BTN_STYLE,
    BG_BASE,
    BG_CRUST,
    BG_ELEVATED,
    BORDER_SUBTLE,
    DANGER_BTN_STYLE,
    MAIN_STYLESHEET,
    PRIMARY_BTN_STYLE,
    STOP_BTN_STYLE,
    SUCCESS_BTN_STYLE,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SUB,
    make_card_frame,
)

try:
    import sounddevice as sd
except Exception:
    sd = None

try:
    import soundfile as sf
except Exception:
    sf = None


BGM_AUDIO_EXTS = (".mp3", ".wav", ".flac", ".m4a", ".ogg", ".aac", ".opus", ".wma")
BGM_TARGET_SR = 44100

DEFAULT_BGM_SETTINGS: Dict[str, object] = {
    "tracks": [],                    # List[{"path": str, "title": str, "duration_ms": int}]
    "current_index": 0,
    "volume": 35,                    # 0 ~ 100 (%)
    "fade_in_sec": 2.0,              # 啟動／恢復漸入時間（秒）
    "fade_out_sec": 1.5,             # 停止／伴奏暫避漸出時間（秒）
    "crossfade_sec": 2.0,            # 切換 BGM 漸入漸出時間（秒）
    "loop_mode": "loop_all",         # "loop_all" | "loop_one" | "shuffle"
    "auto_pause_on_karaoke": True,   # 播放伴奏時自動漸出關閉 BGM
    "auto_resume_after_karaoke": True,  # 伴奏停止／結束後自動漸入恢復 BGM
    "output_device_name": "",        # 空字串＝系統預設輸出裝置
}


def format_bgm_ms(ms: int) -> str:
    ms = max(0, int(ms or 0))
    total_sec = ms // 1000
    m = total_sec // 60
    s = total_sec % 60
    return f"{m:02d}:{s:02d}"


def _resample_stereo_linear(stereo: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    if src_sr == dst_sr or stereo.shape[0] <= 1:
        return np.ascontiguousarray(stereo, dtype=np.float32)
    src_n = int(stereo.shape[0])
    dst_n = max(1, int(round(src_n * float(dst_sr) / float(src_sr))))
    x_old = np.linspace(0.0, float(src_n - 1), src_n, dtype=np.float64)
    x_new = np.linspace(0.0, float(src_n - 1), dst_n, dtype=np.float64)
    ch0 = np.interp(x_new, x_old, stereo[:, 0]).astype(np.float32)
    ch1 = np.interp(x_new, x_old, stereo[:, 1]).astype(np.float32)
    return np.ascontiguousarray(np.column_stack((ch0, ch1)), dtype=np.float32)


def _resolve_ffmpeg_bin() -> Optional[str]:
    """尋找可用的 ffmpeg 執行檔（優先查系統 PATH，其次查程式同層 bin/ffmpeg.exe）。"""
    found = shutil.which("ffmpeg")
    if found:
        return found
    roots = [
        os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__)),
        os.path.abspath("."),
    ]
    for r in roots:
        for rel in (os.path.join("bin", "ffmpeg.exe"), "ffmpeg.exe"):
            cand = os.path.join(r, rel)
            if os.path.isfile(cand):
                return cand
    return None


def decode_bgm_to_44100_f32(path: str) -> Tuple[np.ndarray, int]:
    """將任意 BGM 音檔解碼並統一取樣率為 44100 Hz float32 立體聲，支援無縫雙軌交叉淡入淡出。"""
    if not path or not os.path.exists(path):
        raise FileNotFoundError(f"找不到 BGM 音檔：{path}")

    if sf is not None:
        try:
            data, sr = sf.read(path, dtype="float32", always_2d=True)
            if data.shape[0] > 0:
                if data.shape[1] == 1:
                    stereo = np.repeat(data, 2, axis=1)
                else:
                    stereo = data[:, :2]
                if int(sr) != BGM_TARGET_SR:
                    stereo = _resample_stereo_linear(stereo, int(sr), BGM_TARGET_SR)
                return np.ascontiguousarray(stereo, dtype=np.float32), BGM_TARGET_SR
        except Exception:
            pass

    ffmpeg = _resolve_ffmpeg_bin()
    if not ffmpeg:
        raise RuntimeError("無法解碼此音訊格式（找不到 ffmpeg）")

    cmd = [
        ffmpeg,
        "-v", "error",
        "-i", path,
        "-f", "f32le",
        "-acodec", "pcm_f32le",
        "-ac", "2",
        "-ar", str(BGM_TARGET_SR),
        "pipe:1",
    ]
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=creationflags)
    if proc.returncode != 0 or not proc.stdout:
        err = proc.stderr.decode("utf-8", errors="ignore").strip()
        raise RuntimeError(f"ffmpeg 解碼 BGM 失敗：{err or '空白輸出'}")

    raw = np.frombuffer(proc.stdout, dtype=np.float32)
    n_frames = len(raw) // 2
    if n_frames <= 0:
        raise RuntimeError("BGM 音檔沒有有效音訊資料")
    stereo = raw[: n_frames * 2].reshape(n_frames, 2)
    return np.ascontiguousarray(stereo, dtype=np.float32), BGM_TARGET_SR


def probe_bgm_duration_ms(path: str) -> int:
    """毫秒級快速偵測音檔總長度（絕不整首解碼，10 小時音檔同樣 ~20ms 完成）。"""
    if not path or not os.path.exists(path):
        return 0
    if sf is not None:
        try:
            info = sf.info(path)
            if info.frames > 0 and info.samplerate > 0:
                return int(round(info.frames * 1000.0 / float(info.samplerate)))
        except Exception:
            pass

    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        try:
            proc = subprocess.run(
                [
                    ffprobe,
                    "-v", "error",
                    "-show_entries", "format=duration",
                    "-of", "default=noprint_wrappers=1:nokey=1",
                    path,
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=4,
                creationflags=creationflags,
            )
            txt = proc.stdout.decode("utf-8", errors="ignore").strip()
            if txt:
                sec = float(txt.splitlines()[0].strip())
                if sec > 0:
                    return int(round(sec * 1000.0))
        except Exception:
            pass

    ffmpeg = _resolve_ffmpeg_bin()
    if ffmpeg:
        try:
            proc = subprocess.run(
                [ffmpeg, "-hide_banner", "-i", path],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=4,
                creationflags=creationflags,
            )
            err = proc.stderr.decode("utf-8", errors="ignore")
            m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
            if m:
                sec = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
                if sec > 0:
                    return int(round(sec * 1000.0))
        except Exception:
            pass
    return 0


class _BgmDeck:
    """單一 BGM 音軌播放槽：支援 ffmpeg 即時串流環形緩衝（長音檔毫秒開播、記憶體 < 5MB）與記憶體回退雙模式。"""

    MAX_BUFFER_FRAMES = BGM_TARGET_SR * 3       # 最多預讀 3 秒 PCM（約 1 MB RAM）
    PREBUFFER_FRAMES = int(BGM_TARGET_SR * 0.14)  # 緩衝 0.14 秒即可立即出聲
    READ_CHUNK_BYTES = 65536                    # 每次向 ffmpeg 讀 64KB（約 0.185 秒立體聲 f32）

    def __init__(
        self,
        audio: Optional[np.ndarray],
        track_idx: int,
        path: str,
        start_sample: int = 0,
        gain: float = 0.0,
        target_gain: float = 1.0,
        fade_sec: float = 0.0,
        loop_self: bool = True,
        stop_on_zero: bool = False,
        total_samples: int = 0,
        streaming: bool = False,
    ):
        self.audio = audio
        self.streaming = bool(streaming and audio is None)
        if audio is not None:
            self.total = int(audio.shape[0])
        else:
            self.total = max(0, int(total_samples))
        self.pos = max(0, int(start_sample))
        if self.total > 0:
            self.pos = min(max(0, self.total - 1), self.pos)
        self.track_idx = int(track_idx)
        self.path = path
        self.loop_self = bool(loop_self)
        self.gain = float(max(0.0, min(1.0, gain)))
        self.target_gain = float(max(0.0, min(1.0, target_gain)))
        self.stop_on_zero = bool(stop_on_zero)
        self.auto_next_triggered = False
        self.fade_step = 0.0
        self.set_fade(self.target_gain, fade_sec, stop_on_zero=stop_on_zero)

        # 串流模式專屬狀態
        self._buf_lock = threading.Lock()
        self._buf_cond = threading.Condition(self._buf_lock)
        self._chunks: "deque[np.ndarray]" = deque()
        self._chunk_offset: int = 0
        self._buffered_frames: int = 0
        self._eof: bool = False
        self._closed: bool = False
        self._stream_err: str = ""
        self._proc: Optional[subprocess.Popen] = None
        self._reader_thread: Optional[threading.Thread] = None
        self._ready_event = threading.Event()

    def start_stream(self, ffmpeg_bin: str) -> bool:
        """背景啟動 ffmpeg 即時串流解碼並等待前 ~0.14 秒就緒（不等待整首解完）。"""
        if not self.streaming:
            self._ready_event.set()
            return True

        start_sec = max(0.0, float(self.pos) / float(BGM_TARGET_SR))

        def _spawn(seek_sec: float) -> Optional[subprocess.Popen]:
            cmd = [ffmpeg_bin, "-v", "error"]
            if seek_sec > 0.05:
                # Input-side fast seek：即使是 2 小時音檔也能 O(1) 毫秒跳轉
                cmd.extend(["-ss", f"{seek_sec:.3f}"])
            cmd.extend([
                "-i", self.path,
                "-f", "f32le",
                "-acodec", "pcm_f32le",
                "-ac", "2",
                "-ar", str(BGM_TARGET_SR),
                "pipe:1",
            ])
            creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            return subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=self.READ_CHUNK_BYTES,
                creationflags=creationflags,
            )

        def _reader():
            cur_seek = start_sec
            first_pass = True
            leftover = b""
            try:
                while not self._closed:
                    proc = _spawn(cur_seek)
                    with self._buf_lock:
                        if self._closed:
                            try:
                                proc.terminate()
                            except Exception:
                                pass
                            return
                        self._proc = proc

                    leftover = b""
                    got_any_frames = False
                    stdout = proc.stdout
                    while not self._closed and stdout is not None:
                        data = stdout.read(self.READ_CHUNK_BYTES)
                        if not data:
                            break
                        if leftover:
                            data = leftover + data
                        valid_bytes = (len(data) // 8) * 8  # 2 channels * 4 bytes float32
                        leftover = data[valid_bytes:]
                        if valid_bytes <= 0:
                            continue
                        arr = np.frombuffer(data[:valid_bytes], dtype=np.float32).reshape(-1, 2).copy()
                        n_f = int(arr.shape[0])
                        got_any_frames = True
                        with self._buf_cond:
                            while not self._closed and self._buffered_frames >= self.MAX_BUFFER_FRAMES:
                                self._buf_cond.wait(timeout=0.05)
                            if self._closed:
                                break
                            self._chunks.append(arr)
                            self._buffered_frames += n_f
                            if not self._ready_event.is_set() and self._buffered_frames >= self.PREBUFFER_FRAMES:
                                self._ready_event.set()

                    # 清理本次 ffmpeg 子行程
                    err_txt = ""
                    try:
                        if proc.stderr is not None and not got_any_frames:
                            err_txt = proc.stderr.read().decode("utf-8", errors="ignore").strip()
                    except Exception:
                        pass
                    try:
                        if proc.poll() is None:
                            proc.terminate()
                        proc.wait(timeout=1.0)
                    except Exception:
                        try:
                            proc.kill()
                        except Exception:
                            pass
                    with self._buf_lock:
                        if self._proc is proc:
                            self._proc = None

                    if self._closed:
                        break
                    if not got_any_frames:
                        if first_pass and cur_seek > 0.05:
                            # 續播秒數若超出檔尾，自動重頭播
                            cur_seek = 0.0
                            first_pass = False
                            continue
                        if not self._ready_event.is_set():
                            self._stream_err = err_txt or "ffmpeg 未輸出有效音訊資料"
                        break

                    first_pass = False
                    if self.loop_self and not self.stop_on_zero:
                        cur_seek = 0.0
                        continue
                    break
            except Exception as exc:
                self._stream_err = str(exc)
            finally:
                with self._buf_cond:
                    self._eof = True
                    self._ready_event.set()
                    self._buf_cond.notify_all()

        self._reader_thread = threading.Thread(target=_reader, daemon=True)
        self._reader_thread.start()
        self._ready_event.wait(timeout=8.0)
        if self._closed:
            return False
        if self._stream_err and self._buffered_frames <= 0:
            raise RuntimeError(self._stream_err)
        return self._buffered_frames > 0 or not self._eof

    def read_frames(self, frames: int) -> Tuple[np.ndarray, int]:
        """從串流緩衝區或記憶體陣列讀取 frames 格立體聲 PCM（非阻塞、供音訊回呼高速呼叫）。"""
        buf = np.zeros((frames, 2), dtype=np.float32)
        filled = 0
        if not self.streaming:
            if self.audio is None or self.total <= 0:
                return buf, 0
            while filled < frames:
                rem = frames - filled
                avail = self.total - self.pos
                if avail <= 0:
                    if self.loop_self:
                        self.pos = 0
                        avail = self.total
                    else:
                        break
                take = min(rem, avail)
                buf[filled : filled + take] = self.audio[self.pos : self.pos + take]
                self.pos += take
                filled += take
                if self.pos >= self.total:
                    if self.loop_self:
                        self.pos = 0
                    else:
                        break
            return buf, filled

        # 串流模式：從環形 deque 取出立體聲 PCM
        with self._buf_cond:
            while filled < frames and self._chunks:
                head = self._chunks[0]
                avail = head.shape[0] - self._chunk_offset
                take = min(frames - filled, avail)
                buf[filled : filled + take] = head[self._chunk_offset : self._chunk_offset + take]
                filled += take
                self._chunk_offset += take
                self._buffered_frames = max(0, self._buffered_frames - take)
                if self._chunk_offset >= head.shape[0]:
                    self._chunks.popleft()
                    self._chunk_offset = 0
            if filled > 0:
                self._buf_cond.notify_all()

        self.pos += filled
        if self.total > 0 and self.pos >= self.total and self.loop_self:
            self.pos %= self.total
        return buf, filled

    def is_stream_exhausted(self) -> bool:
        if not self.streaming:
            return (not self.loop_self) and self.pos >= self.total
        with self._buf_lock:
            return self._eof and self._buffered_frames <= 0

    def close(self) -> None:
        """安全關閉背景 ffmpeg 串流並釋放緩衝區（由主執行緒呼叫，絕不於 audio callback 呼叫）。"""
        if self._closed:
            return
        self._closed = True
        proc = None
        with self._buf_cond:
            proc = self._proc
            self._proc = None
            self._chunks.clear()
            self._buffered_frames = 0
            self._buf_cond.notify_all()
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.terminate()
            except Exception:
                pass
            try:
                if proc.stdout:
                    proc.stdout.close()
            except Exception:
                pass
            try:
                if proc.stderr:
                    proc.stderr.close()
            except Exception:
                pass

    def set_fade(self, target_gain: float, fade_sec: float, stop_on_zero: bool = False) -> None:
        self.target_gain = float(max(0.0, min(1.0, target_gain)))
        self.stop_on_zero = bool(stop_on_zero)
        diff = self.target_gain - self.gain
        dur = max(0.0, float(fade_sec))
        if dur <= 0.005 or abs(diff) <= 1e-6:
            self.gain = self.target_gain
            self.fade_step = 0.0
        else:
            samples = max(1.0, dur * float(BGM_TARGET_SR))
            self.fade_step = diff / samples


class BgmAudioEngine(QObject):
    """開台 BGM 雙軌交叉淡入淡出播放引擎（嚴格主執行緒管控硬體串流，callback 零 Qt 呼叫）。"""

    state_changed = pyqtSignal()         # 狀態、曲目、漸變或暫避狀態變更
    playlist_changed = pyqtSignal()      # 曲目清單變更
    settings_changed = pyqtSignal()      # 音量／秒數／伴奏連動設定變更
    toast_requested = pyqtSignal(str)    # 給主視窗的提示訊息
    _decode_ready = pyqtSignal(int, str, bool, object, str, str)  # (gen, path, ok, audio, err, action_tag)

    BLOCK_SIZE = 2048
    CACHE_MAX_TRACKS = 4

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lock = threading.RLock()
        self._settings: Dict[str, object] = {
            k: (list(v) if isinstance(v, list) else v) for k, v in DEFAULT_BGM_SETTINGS.items()
        }

        # 解碼快取（path -> float32 (N, 2) @ 44100 Hz）
        self._pcm_cache: "OrderedDict[str, np.ndarray]" = OrderedDict()
        self._load_gen: int = 0
        self._loading_path: str = ""

        # 播放與雙軌狀態
        self._state: str = "stopped"  # "stopped" | "loading" | "fading_in" | "playing" | "crossfading" | "fading_out" | "ducked"
        self._active_deck: Optional[_BgmDeck] = None
        self._fading_decks: List[_BgmDeck] = []
        self._dead_decks: List[_BgmDeck] = []
        self._paused_track_idx: int = 0
        self._paused_sample: int = 0

        # 伴奏連動狀態
        self._karaoke_playing: bool = False
        self._paused_by_karaoke: bool = False
        self._resume_grace_timer = QTimer(self)
        self._resume_grace_timer.setSingleShot(True)
        self._resume_grace_timer.timeout.connect(self._on_karaoke_resume_grace_timeout)

        # 主音量與輸出裝置
        self._target_volume: float = float(self._settings["volume"]) / 100.0
        self._cur_volume: float = self._target_volume
        self._device_id: Optional[int] = None

        # 硬體串流與虛擬時鐘降級
        self._stream = None
        self._virtual_mode: bool = False
        self._last_virtual_mono: float = time.monotonic()

        # Callback 通知旗標（於主執行緒 _poll_tick 安全處理）
        self._pending_all_stopped: bool = False
        self._pending_auto_next: bool = False
        self._pending_fade_in_done: bool = False

        self._decode_ready.connect(self._on_decode_ready)

        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self._poll_tick)
        self._poll_timer.start(30)

    # ------------------------------------------
    # 設定讀取與持久化
    # ------------------------------------------
    def export_settings(self) -> dict:
        tracks_clean = []
        for tr in self.tracks:
            tracks_clean.append({
                "path": str(tr.get("path", "")),
                "title": str(tr.get("title", "")),
                "duration_ms": int(tr.get("duration_ms", 0) or 0),
            })
        return {
            "tracks": tracks_clean,
            "current_index": int(self._settings.get("current_index", 0) or 0),
            "volume": int(self._settings.get("volume", 35) or 0),
            "fade_in_sec": round(float(self._settings.get("fade_in_sec", 2.0)), 2),
            "fade_out_sec": round(float(self._settings.get("fade_out_sec", 1.5)), 2),
            "crossfade_sec": round(float(self._settings.get("crossfade_sec", 2.0)), 2),
            "loop_mode": str(self._settings.get("loop_mode", "loop_all")),
            "auto_pause_on_karaoke": bool(self._settings.get("auto_pause_on_karaoke", True)),
            "auto_resume_after_karaoke": bool(self._settings.get("auto_resume_after_karaoke", True)),
            "output_device_name": str(self._settings.get("output_device_name", "")),
        }

    def load_settings(self, data: Optional[dict]) -> None:
        if not isinstance(data, dict):
            return
        raw_tracks = data.get("tracks")
        if isinstance(raw_tracks, list):
            cleaned = []
            for item in raw_tracks:
                if isinstance(item, dict) and item.get("path"):
                    p = str(item["path"])
                    title = str(item.get("title") or os.path.splitext(os.path.basename(p))[0])
                    dur = int(item.get("duration_ms", 0) or 0)
                    cleaned.append({"path": p, "title": title, "duration_ms": dur})
            self._settings["tracks"] = cleaned
        if isinstance(data.get("current_index"), int):
            self._settings["current_index"] = max(0, int(data["current_index"]))
        if isinstance(data.get("volume"), (int, float)):
            vol = max(0, min(100, int(data["volume"])))
            self._settings["volume"] = vol
            self._target_volume = vol / 100.0
            self._cur_volume = self._target_volume
        for key, lo, hi, default_v in (
            ("fade_in_sec", 0.0, 10.0, 2.0),
            ("fade_out_sec", 0.0, 10.0, 1.5),
            ("crossfade_sec", 0.0, 10.0, 2.0),
        ):
            if isinstance(data.get(key), (int, float)):
                self._settings[key] = round(max(lo, min(hi, float(data[key]))), 2)
            else:
                self._settings.setdefault(key, default_v)
        lm = str(data.get("loop_mode", "loop_all"))
        if lm in ("loop_all", "loop_one", "shuffle"):
            self._settings["loop_mode"] = lm
        if isinstance(data.get("auto_pause_on_karaoke"), bool):
            self._settings["auto_pause_on_karaoke"] = data["auto_pause_on_karaoke"]
        if isinstance(data.get("auto_resume_after_karaoke"), bool):
            self._settings["auto_resume_after_karaoke"] = data["auto_resume_after_karaoke"]
        if isinstance(data.get("output_device_name"), str):
            self._settings["output_device_name"] = data["output_device_name"]
            self._resolve_device_id_from_name(data["output_device_name"])
        self._clamp_current_index()
        self.playlist_changed.emit()
        self.settings_changed.emit()
        self.state_changed.emit()

    def _resolve_device_id_from_name(self, dev_name: str) -> None:
        if not dev_name:
            self._device_id = None
            return
        for did, label in list_output_devices():
            if label == dev_name:
                self._device_id = did
                return
        self._device_id = None

    @property
    def tracks(self) -> List[dict]:
        return self._settings["tracks"]  # type: ignore[return-value]

    @property
    def current_index(self) -> int:
        self._clamp_current_index()
        return int(self._settings.get("current_index", 0) or 0)

    @property
    def volume_percent(self) -> int:
        return int(self._settings.get("volume", 35) or 0)

    @property
    def fade_in_sec(self) -> float:
        return float(self._settings.get("fade_in_sec", 2.0))

    @property
    def fade_out_sec(self) -> float:
        return float(self._settings.get("fade_out_sec", 1.5))

    @property
    def crossfade_sec(self) -> float:
        return float(self._settings.get("crossfade_sec", 2.0))

    @property
    def loop_mode(self) -> str:
        return str(self._settings.get("loop_mode", "loop_all"))

    @property
    def auto_pause_on_karaoke(self) -> bool:
        return bool(self._settings.get("auto_pause_on_karaoke", True))

    @property
    def auto_resume_after_karaoke(self) -> bool:
        return bool(self._settings.get("auto_resume_after_karaoke", True))

    @property
    def output_device_name(self) -> str:
        return str(self._settings.get("output_device_name", ""))

    @property
    def state(self) -> str:
        return self._state

    @property
    def is_active(self) -> bool:
        return self._state in ("loading", "fading_in", "playing", "crossfading")

    @property
    def is_audible(self) -> bool:
        return self._state in ("fading_in", "playing", "crossfading", "fading_out")

    @property
    def is_ducked_by_karaoke(self) -> bool:
        return self._paused_by_karaoke

    def current_track(self) -> Optional[dict]:
        trs = self.tracks
        if not trs:
            return None
        idx = self.current_index
        if 0 <= idx < len(trs):
            return trs[idx]
        return None

    def current_title(self) -> str:
        tr = self.current_track()
        return str(tr.get("title", "")) if tr else ""

    def current_position_ms(self) -> Tuple[int, int]:
        with self._lock:
            dk = self._active_deck
            if dk is not None and dk.total > 0:
                return int(dk.pos * 1000 // BGM_TARGET_SR), int(dk.total * 1000 // BGM_TARGET_SR)
        tr = self.current_track()
        dur = int(tr.get("duration_ms", 0) or 0) if tr else 0
        pos = int(self._paused_sample * 1000 // BGM_TARGET_SR) if self._paused_track_idx == self.current_index else 0
        return min(pos, dur) if dur > 0 else pos, dur

    def _clamp_current_index(self) -> None:
        trs = self.tracks
        if not trs:
            self._settings["current_index"] = 0
        else:
            cur = int(self._settings.get("current_index", 0) or 0)
            self._settings["current_index"] = max(0, min(len(trs) - 1, cur))

    # ------------------------------------------
    # 參數設定（即時套用）
    # ------------------------------------------
    def set_volume(self, percent: int) -> None:
        val = max(0, min(100, int(percent)))
        self._settings["volume"] = val
        self._target_volume = val / 100.0
        self.settings_changed.emit()

    def set_fade_in_sec(self, sec: float) -> None:
        self._settings["fade_in_sec"] = round(max(0.0, min(10.0, float(sec))), 2)
        self.settings_changed.emit()

    def set_fade_out_sec(self, sec: float) -> None:
        self._settings["fade_out_sec"] = round(max(0.0, min(10.0, float(sec))), 2)
        self.settings_changed.emit()

    def set_crossfade_sec(self, sec: float) -> None:
        self._settings["crossfade_sec"] = round(max(0.0, min(10.0, float(sec))), 2)
        self.settings_changed.emit()

    def set_loop_mode(self, mode: str) -> None:
        if mode not in ("loop_all", "loop_one", "shuffle"):
            return
        self._settings["loop_mode"] = mode
        with self._lock:
            if self._active_deck is not None:
                self._active_deck.loop_self = self._should_deck_loop_self()
                self._active_deck.auto_next_triggered = False
        self.settings_changed.emit()

    def set_auto_pause_on_karaoke(self, enabled: bool) -> None:
        self._settings["auto_pause_on_karaoke"] = bool(enabled)
        if enabled and self._karaoke_playing and self.is_active:
            self.on_karaoke_state_changed(True)
        elif not enabled and self._paused_by_karaoke:
            self._paused_by_karaoke = False
            self._resume_grace_timer.stop()
            if self._state == "ducked":
                self._state = "stopped"
            self.state_changed.emit()
        self.settings_changed.emit()

    def set_auto_resume_after_karaoke(self, enabled: bool) -> None:
        self._settings["auto_resume_after_karaoke"] = bool(enabled)
        if not enabled:
            self._resume_grace_timer.stop()
        self.settings_changed.emit()

    def set_output_device(self, device_id: Optional[int], device_name: str = "") -> None:
        self._settings["output_device_name"] = device_name or ""
        if self._device_id == device_id:
            self.settings_changed.emit()
            return
        self._device_id = device_id
        if self._stream is not None:
            self._close_stream()
            if self.is_audible:
                self._ensure_stream_running()
        self.settings_changed.emit()

    # ------------------------------------------
    # 曲目清單管理（多檔匯入、排序、移除）
    # ------------------------------------------
    def add_tracks(self, file_paths: List[str]) -> int:
        existing = {os.path.normcase(os.path.abspath(str(t.get("path", "")))) for t in self.tracks}
        added = 0
        for raw_p in file_paths or []:
            if not raw_p:
                continue
            p = os.path.abspath(raw_p)
            if not os.path.isfile(p):
                continue
            ext = os.path.splitext(p)[1].lower()
            if ext not in BGM_AUDIO_EXTS:
                continue
            norm = os.path.normcase(p)
            if norm in existing:
                continue
            existing.add(norm)
            title = os.path.splitext(os.path.basename(p))[0]
            self.tracks.append({"path": p, "title": title, "duration_ms": 0})
            added += 1
        if added > 0:
            self._clamp_current_index()
            with self._lock:
                if self._active_deck is not None:
                    self._active_deck.loop_self = self._should_deck_loop_self()
            self.playlist_changed.emit()
            self.settings_changed.emit()
            self.state_changed.emit()
        return added

    def remove_track(self, index: int) -> bool:
        trs = self.tracks
        if not (0 <= index < len(trs)):
            return False
        cur = self.current_index
        removed_path = trs[index].get("path", "")
        trs.pop(index)
        self._pcm_cache.pop(removed_path, None)

        if not trs:
            self.stop_immediate()
            self._settings["current_index"] = 0
        else:
            if index < cur:
                self._settings["current_index"] = cur - 1
            elif index == cur:
                self._settings["current_index"] = min(cur, len(trs) - 1)
                if self.is_active:
                    self.switch_to_track(self.current_index, use_crossfade=True)
                else:
                    self._paused_sample = 0
            with self._lock:
                if self._active_deck is not None:
                    if self._active_deck.track_idx > index:
                        self._active_deck.track_idx -= 1
                    self._active_deck.loop_self = self._should_deck_loop_self()
        self.playlist_changed.emit()
        self.settings_changed.emit()
        self.state_changed.emit()
        return True

    def move_track(self, index: int, delta: int) -> int:
        trs = self.tracks
        target = index + delta
        if not (0 <= index < len(trs)) or not (0 <= target < len(trs)):
            return index
        trs[index], trs[target] = trs[target], trs[index]
        cur = self.current_index
        if cur == index:
            self._settings["current_index"] = target
        elif cur == target:
            self._settings["current_index"] = index
        with self._lock:
            if self._active_deck is not None:
                if self._active_deck.track_idx == index:
                    self._active_deck.track_idx = target
                elif self._active_deck.track_idx == target:
                    self._active_deck.track_idx = index
        self.playlist_changed.emit()
        self.settings_changed.emit()
        return target

    # ------------------------------------------
    # 播放、漸入、漸出與雙軌切歌控制
    # ------------------------------------------
    def _should_deck_loop_self(self) -> bool:
        return self.loop_mode == "loop_one" or len(self.tracks) <= 1

    def _pick_next_index(self, step: int = 1) -> int:
        n = len(self.tracks)
        if n <= 1:
            return 0
        cur = self.current_index
        if self.loop_mode == "shuffle":
            cands = [i for i in range(n) if i != cur]
            return random.choice(cands)
        return (cur + step) % n

    def play(self, fade_in_sec: Optional[float] = None, resume_pos: bool = True) -> bool:
        """啟動或恢復播放目前 BGM（平滑漸入）。"""
        if not self.tracks:
            self.toast_requested.emit("請先匯入至少一首 BGM 音檔")
            return False

        self._resume_grace_timer.stop()
        self._paused_by_karaoke = False

        dur = self.fade_in_sec if fade_in_sec is None else max(0.0, float(fade_in_sec))
        idx = self.current_index

        # 若目前正在漸出同一首曲目，直接原地平順反轉漸入（零重啟、零跳針）
        with self._lock:
            if (
                self._active_deck is not None
                and self._active_deck.track_idx == idx
                and self._state == "fading_out"
            ):
                self._active_deck.set_fade(1.0, dur, stop_on_zero=False)
                self._active_deck.loop_self = self._should_deck_loop_self()
                self._state = "fading_in" if dur > 0.005 else "playing"
                self._pending_all_stopped = False
                self._ensure_stream_running()
                self.state_changed.emit()
                return True

        start_sample = self._paused_sample if (resume_pos and self._paused_track_idx == idx) else 0
        return self._start_track(idx, start_sample=start_sample, fade_sec=dur, is_crossfade=False)

    def pause_or_stop(self, fade_out_sec: Optional[float] = None, by_karaoke: bool = False) -> None:
        """平滑漸出並暫停目前 BGM（記住播放位置）。"""
        if not by_karaoke:
            self._resume_grace_timer.stop()
            self._paused_by_karaoke = False

        dur = self.fade_out_sec if fade_out_sec is None else max(0.0, float(fade_out_sec))

        # 若還在背景解碼尚未出聲，直接取消載入
        if self._state == "loading":
            self._load_gen += 1
            self._loading_path = ""
            self._state = "ducked" if by_karaoke else "stopped"
            self.state_changed.emit()
            return

        with self._lock:
            if self._active_deck is None and not self._fading_decks:
                self._state = "ducked" if by_karaoke else "stopped"
                self.state_changed.emit()
                return

            if self._active_deck is not None:
                self._paused_track_idx = self._active_deck.track_idx
                self._paused_sample = self._active_deck.pos
                self._active_deck.set_fade(0.0, dur, stop_on_zero=True)
            for dk in self._fading_decks:
                dk.set_fade(0.0, min(dur, 0.5) if dur > 0 else 0.0, stop_on_zero=True)

            if dur <= 0.005:
                if self._active_deck is not None:
                    self._dead_decks.append(self._active_deck)
                self._dead_decks.extend(self._fading_decks)
                self._active_deck = None
                self._fading_decks.clear()
                self._pending_all_stopped = False
                self._close_stream()
                self._reap_dead_decks()
                self._state = "ducked" if by_karaoke else "stopped"
                self.state_changed.emit()
                return

            self._state = "fading_out"
        self.state_changed.emit()

    def _reap_dead_decks(self) -> None:
        with self._lock:
            dead = list(self._dead_decks)
            self._dead_decks.clear()
        for dk in dead:
            try:
                dk.close()
            except Exception:
                pass

    def stop_immediate(self) -> None:
        """立即停止並釋放音訊串流（關閉程式或清空清單用）。"""
        self._resume_grace_timer.stop()
        self._load_gen += 1
        self._loading_path = ""
        self._paused_by_karaoke = False
        with self._lock:
            if self._active_deck is not None:
                self._dead_decks.append(self._active_deck)
            self._dead_decks.extend(self._fading_decks)
            self._active_deck = None
            self._fading_decks.clear()
            self._pending_all_stopped = False
            self._pending_auto_next = False
            self._pending_fade_in_done = False
        self._close_stream()
        self._reap_dead_decks()
        self._state = "stopped"
        self.state_changed.emit()

    def toggle_play_pause(self) -> None:
        if self.is_active:
            self.pause_or_stop(by_karaoke=False)
        else:
            self.play(resume_pos=True)

    def switch_to_track(self, index: int, use_crossfade: bool = True) -> bool:
        """切換至指定曲目：若正在播放中則雙軌平滑漸入漸出，否則平滑漸入啟動。"""
        trs = self.tracks
        if not (0 <= index < len(trs)):
            return False
        self._resume_grace_timer.stop()
        self._paused_by_karaoke = False
        self._settings["current_index"] = int(index)
        self._paused_track_idx = int(index)
        self._paused_sample = 0

        has_live_audio = False
        with self._lock:
            has_live_audio = self._active_deck is not None and self._active_deck.gain > 0.001

        if use_crossfade and has_live_audio:
            ok = self._start_track(index, start_sample=0, fade_sec=self.crossfade_sec, is_crossfade=True)
        else:
            ok = self._start_track(index, start_sample=0, fade_sec=self.fade_in_sec, is_crossfade=False)
        self.settings_changed.emit()
        return ok

    def next_track(self) -> bool:
        if not self.tracks:
            return False
        nxt = self._pick_next_index(step=1)
        if self.is_active or self._state == "fading_out":
            return self.switch_to_track(nxt, use_crossfade=True)
        self._settings["current_index"] = nxt
        self._paused_track_idx = nxt
        self._paused_sample = 0
        self.settings_changed.emit()
        self.state_changed.emit()
        return True

    def prev_track(self) -> bool:
        if not self.tracks:
            return False
        prv = self._pick_next_index(step=-1)
        if self.is_active or self._state == "fading_out":
            return self.switch_to_track(prv, use_crossfade=True)
        self._settings["current_index"] = prv
        self._paused_track_idx = prv
        self._paused_sample = 0
        self.settings_changed.emit()
        self.state_changed.emit()
        return True

    def _start_track(self, index: int, start_sample: int, fade_sec: float, is_crossfade: bool) -> bool:
        trs = self.tracks
        if not (0 <= index < len(trs)):
            return False
        tr = trs[index]
        path = str(tr.get("path", ""))
        if not path or not os.path.exists(path):
            self.toast_requested.emit(f"找不到 BGM 檔案：{tr.get('title', path)}")
            return False

        cached = self._pcm_cache.get(path)
        if cached is not None:
            self._pcm_cache.move_to_end(path)
            self._activate_pcm(index, path, cached, start_sample, fade_sec, is_crossfade)
            return True

        # 背景瞬時串流啟動（ffmpeg 邊解邊播 ~0.15s 出聲、不整首載入 RAM；無 ffmpeg 時才回退整首解碼）
        self._load_gen += 1
        gen = self._load_gen
        self._loading_path = path
        tag = f"{index}|{start_sample}|{fade_sec:.4f}|{1 if is_crossfade else 0}"
        known_dur_ms = int(tr.get("duration_ms", 0) or 0)
        loop_self = self._should_deck_loop_self()
        if not self.is_audible:
            self._state = "loading"
            self.state_changed.emit()

        def _worker():
            try:
                ffmpeg_bin = _resolve_ffmpeg_bin()
                if ffmpeg_bin:
                    dur_ms = known_dur_ms if known_dur_ms > 0 else probe_bgm_duration_ms(path)
                    tot_samples = int(round(dur_ms * BGM_TARGET_SR / 1000.0)) if dur_ms > 0 else 0
                    dur_f = max(0.0, float(fade_sec))
                    deck = _BgmDeck(
                        audio=None,
                        track_idx=index,
                        path=path,
                        start_sample=start_sample,
                        gain=0.0 if dur_f > 0.005 else 1.0,
                        target_gain=1.0,
                        fade_sec=dur_f,
                        loop_self=loop_self,
                        stop_on_zero=False,
                        total_samples=tot_samples,
                        streaming=True,
                    )
                    ok_s = deck.start_stream(ffmpeg_bin)
                    if not ok_s:
                        deck.close()
                        raise RuntimeError("無法讀取 BGM 音訊串流")
                    self._decode_ready.emit(gen, path, True, ("stream", deck, dur_ms), "", tag)
                else:
                    pcm, _sr = decode_bgm_to_44100_f32(path)
                    self._decode_ready.emit(gen, path, True, ("pcm", pcm, 0), "", tag)
            except Exception as e:
                self._decode_ready.emit(gen, path, False, None, str(e), tag)

        threading.Thread(target=_worker, daemon=True).start()
        return True

    def _on_decode_ready(self, gen: int, path: str, ok: bool, payload, err: str, tag: str) -> None:
        if gen != self._load_gen:
            if isinstance(payload, tuple) and len(payload) >= 2 and payload[0] == "stream":
                try:
                    payload[1].close()
                except Exception:
                    pass
            return
        self._loading_path = ""
        if not ok or payload is None:
            self.toast_requested.emit(f"載入 BGM 失敗：{err}")
            if self._state == "loading":
                self._state = "stopped"
                self.state_changed.emit()
            return

        parts = tag.split("|")
        idx = int(parts[0])
        start_sample = int(parts[1])
        fade_sec = float(parts[2])
        is_crossfade = parts[3] == "1"
        if not (0 <= idx < len(self.tracks)):
            if isinstance(payload, tuple) and len(payload) >= 2 and payload[0] == "stream":
                payload[1].close()
            return

        if isinstance(payload, tuple) and payload[0] == "stream":
            _, deck, dur_ms = payload
            if dur_ms > 0:
                for tr in self.tracks:
                    if tr.get("path") == path and int(tr.get("duration_ms", 0) or 0) != dur_ms:
                        tr["duration_ms"] = dur_ms
                        self.playlist_changed.emit()
                        self.settings_changed.emit()
            self._activate_deck(deck, fade_sec, is_crossfade)
            return

        pcm = payload[1] if isinstance(payload, tuple) else payload
        # 更新 LRU 快取與曲目時長（僅在無 ffmpeg 回退模式）
        self._pcm_cache[path] = pcm
        self._pcm_cache.move_to_end(path)
        while len(self._pcm_cache) > self.CACHE_MAX_TRACKS:
            self._pcm_cache.popitem(last=False)

        dur_ms = int(pcm.shape[0] * 1000 // BGM_TARGET_SR)
        for tr in self.tracks:
            if tr.get("path") == path and int(tr.get("duration_ms", 0) or 0) != dur_ms:
                tr["duration_ms"] = dur_ms
                self.playlist_changed.emit()
                self.settings_changed.emit()

        self._activate_pcm(idx, path, pcm, start_sample, fade_sec, is_crossfade)

    def _activate_deck(self, new_deck: _BgmDeck, fade_sec: float, is_crossfade: bool) -> None:
        dur = max(0.0, float(fade_sec))
        new_deck.loop_self = self._should_deck_loop_self()
        with self._lock:
            if is_crossfade and self._active_deck is not None:
                old = self._active_deck
                old.set_fade(0.0, dur, stop_on_zero=True)
                if dur > 0.005 and old.gain > 0.001:
                    self._fading_decks.append(old)
                else:
                    self._dead_decks.append(old)
            else:
                if self._active_deck is not None:
                    self._dead_decks.append(self._active_deck)
                if not is_crossfade:
                    self._dead_decks.extend(self._fading_decks)
                    self._fading_decks.clear()

            self._active_deck = new_deck
            self._pending_all_stopped = False
            self._pending_auto_next = False

            if is_crossfade and dur > 0.005:
                self._state = "crossfading"
            elif dur > 0.005:
                self._state = "fading_in"
            else:
                self._state = "playing"

        self._reap_dead_decks()
        self._ensure_stream_running()
        self.state_changed.emit()

    def _activate_pcm(
        self,
        index: int,
        path: str,
        pcm: np.ndarray,
        start_sample: int,
        fade_sec: float,
        is_crossfade: bool,
    ) -> None:
        dur = max(0.0, float(fade_sec))
        new_deck = _BgmDeck(
            audio=pcm,
            track_idx=index,
            path=path,
            start_sample=start_sample,
            gain=0.0 if dur > 0.005 else 1.0,
            target_gain=1.0,
            fade_sec=dur,
            loop_self=self._should_deck_loop_self(),
            stop_on_zero=False,
        )
        self._activate_deck(new_deck, dur, is_crossfade)

    # ------------------------------------------
    # 伴奏連動：播伴奏自動漸出關閉，停伴奏自動漸入恢復
    # ------------------------------------------
    def on_karaoke_loading(self) -> None:
        """歌回切換至下一首並準備自動播放時呼叫，防止解碼空檔誤觸 BGM 恢復。"""
        if not self.auto_pause_on_karaoke:
            return
        self._resume_grace_timer.stop()
        if self.is_active:
            self._paused_by_karaoke = True
            self.pause_or_stop(fade_out_sec=self.fade_out_sec, by_karaoke=True)

    def on_karaoke_state_changed(self, karaoke_playing: bool) -> None:
        self._karaoke_playing = bool(karaoke_playing)
        if not self.auto_pause_on_karaoke:
            return

        if karaoke_playing:
            self._resume_grace_timer.stop()
            if self.is_active:
                self._paused_by_karaoke = True
                self.pause_or_stop(fade_out_sec=self.fade_out_sec, by_karaoke=True)
        else:
            if self._paused_by_karaoke and self.auto_resume_after_karaoke:
                # 1.2 秒防誤觸延遲：歌回連續切歌／熱切換 AI 純伴奏時不會瞬間漏出 BGM
                self._resume_grace_timer.start(1200)

    def _on_karaoke_resume_grace_timeout(self) -> None:
        if self._karaoke_playing or not self._paused_by_karaoke:
            return
        if not self.auto_pause_on_karaoke or not self.auto_resume_after_karaoke:
            self._paused_by_karaoke = False
            return
        if not self.tracks:
            self._paused_by_karaoke = False
            return
        self._paused_by_karaoke = False
        self.play(fade_in_sec=self.fade_in_sec, resume_pos=True)

    # ------------------------------------------
    # 音訊串流與混音 Callback（無任何 Qt 呼叫）
    # ------------------------------------------
    def _ensure_stream_running(self) -> None:
        if self._stream is not None:
            return
        if sd is not None:
            try:
                self._stream = sd.OutputStream(
                    samplerate=BGM_TARGET_SR,
                    channels=2,
                    dtype="float32",
                    blocksize=self.BLOCK_SIZE,
                    device=self._device_id,
                    callback=self._audio_callback,
                )
                self._stream.start()
                self._virtual_mode = False
                return
            except Exception as e:
                print(f"[BgmAudio] 開啟音訊輸出失敗，切換至虛擬計時模式: {e}")
                self._stream = None
        self._virtual_mode = True
        self._last_virtual_mono = time.monotonic()

    def _close_stream(self) -> None:
        st = self._stream
        self._stream = None
        if st is not None:
            try:
                st.stop()
            except Exception:
                pass
            try:
                st.close()
            except Exception:
                pass
        self._virtual_mode = False

    def _render_deck_into(self, dk: _BgmDeck, frames: int, out_mix: np.ndarray, is_active_deck: bool) -> bool:
        """將單個 Deck 混入 out_mix，回傳 True 表示該 Deck 仍存活，False 表示已淡出結束。"""
        if not dk.streaming and dk.total <= 0:
            return False

        buf, filled = dk.read_frames(frames)

        # 逐樣本等功率增益包絡：sin(g * pi / 2)
        if abs(dk.fade_step) > 0.0:
            idx_arr = np.arange(1, frames + 1, dtype=np.float32)
            g_lin = dk.gain + dk.fade_step * idx_arr
            if dk.fade_step > 0.0:
                np.minimum(g_lin, dk.target_gain, out=g_lin)
            else:
                np.maximum(g_lin, dk.target_gain, out=g_lin)
            np.clip(g_lin, 0.0, 1.0, out=g_lin)
            dk.gain = float(g_lin[-1])
            if (dk.fade_step > 0.0 and dk.gain >= dk.target_gain - 1e-6) or (
                dk.fade_step < 0.0 and dk.gain <= dk.target_gain + 1e-6
            ):
                dk.gain = dk.target_gain
                dk.fade_step = 0.0
                if is_active_deck and dk.target_gain >= 0.999:
                    self._pending_fade_in_done = True
            eq_gain = np.sin(g_lin * (0.5 * math.pi)).astype(np.float32)
            out_mix += buf * eq_gain[:, np.newaxis]
        else:
            if dk.gain > 1e-5:
                eq_scalar = math.sin(dk.gain * 0.5 * math.pi)
                out_mix += buf * float(eq_scalar)

        # 多曲自動接歌／交叉淡入淡出觸發點（同時支援預估時長提前淡入與串流提早 EOF 兜底，絕不卡停）
        exhausted = (filled < frames and dk.is_stream_exhausted())
        if is_active_deck and not dk.stop_on_zero and not dk.auto_next_triggered:
            if not dk.loop_self:
                should_trigger = False
                if dk.total > 0:
                    xf_samples = int(min(self.crossfade_sec, max(0.0, (dk.total / BGM_TARGET_SR) * 0.25)) * BGM_TARGET_SR)
                    if (dk.total - dk.pos) <= max(self.BLOCK_SIZE * 2, xf_samples):
                        should_trigger = True
                if exhausted:
                    should_trigger = True
                if should_trigger:
                    dk.auto_next_triggered = True
                    self._pending_auto_next = True
            elif exhausted:
                # 單曲循環兜底：若 ffmpeg 意外提早結束串流，自動重播本曲而不停播
                dk.auto_next_triggered = True
                self._pending_auto_next = True

        if dk.stop_on_zero and dk.gain <= 1e-5:
            return False
        if filled == 0 and dk.is_stream_exhausted():
            return False
        return True

    def _audio_callback(self, outdata, frames, _time_info, _status) -> None:
        mix = np.zeros((frames, 2), dtype=np.float32)
        with self._lock:
            alive_fading = []
            for dk in self._fading_decks:
                if self._render_deck_into(dk, frames, mix, is_active_deck=False):
                    alive_fading.append(dk)
                else:
                    self._dead_decks.append(dk)
            self._fading_decks = alive_fading

            if self._active_deck is not None:
                alive = self._render_deck_into(self._active_deck, frames, mix, is_active_deck=True)
                if not alive:
                    self._paused_track_idx = self._active_deck.track_idx
                    # 若是播到檔尾自然結束，重設續播位置為 0（避免之後按播放卡在曲尾）
                    self._paused_sample = self._active_deck.pos if self._active_deck.stop_on_zero else 0
                    self._dead_decks.append(self._active_deck)
                    self._active_deck = None

            if (
                self._active_deck is None
                and not self._fading_decks
                and not self._pending_auto_next
                and not self._loading_path
            ):
                self._pending_all_stopped = True

        # 主音量逐樣本平滑（杜絕拖曳音量滑桿爆音）
        target_v = self._target_volume
        cur_v = self._cur_volume
        if abs(target_v - cur_v) > 1e-4:
            ramp = np.linspace(cur_v, target_v, frames, dtype=np.float32)[:, np.newaxis]
            mix *= ramp
            self._cur_volume = target_v
        else:
            mix *= float(target_v)
            self._cur_volume = target_v

        np.clip(mix, -1.0, 1.0, out=mix)
        outdata[:] = mix

    def _step_virtual_clock(self) -> None:
        now = time.monotonic()
        dt = max(0.0, min(0.25, now - self._last_virtual_mono))
        self._last_virtual_mono = now
        frames = int(dt * BGM_TARGET_SR)
        if frames <= 0:
            return
        dummy = np.zeros((frames, 2), dtype=np.float32)
        with self._lock:
            alive_fading = []
            for dk in self._fading_decks:
                if self._render_deck_into(dk, frames, dummy, is_active_deck=False):
                    alive_fading.append(dk)
                else:
                    self._dead_decks.append(dk)
            self._fading_decks = alive_fading
            if self._active_deck is not None:
                alive = self._render_deck_into(self._active_deck, frames, dummy, is_active_deck=True)
                if not alive:
                    self._paused_track_idx = self._active_deck.track_idx
                    self._paused_sample = self._active_deck.pos if self._active_deck.stop_on_zero else 0
                    self._dead_decks.append(self._active_deck)
                    self._active_deck = None
            if (
                self._active_deck is None
                and not self._fading_decks
                and not self._pending_auto_next
                and not self._loading_path
            ):
                self._pending_all_stopped = True

    def _poll_tick(self) -> None:
        is_busy = bool(
            self._active_deck is not None
            or self._fading_decks
            or self._loading_path
            or self._dead_decks
            or self._pending_auto_next
            or self._pending_all_stopped
            or self._pending_fade_in_done
        )
        want_iv = 30 if is_busy else 250
        if self._poll_timer.interval() != want_iv:
            self._poll_timer.setInterval(want_iv)
        if not is_busy:
            return

        if self._virtual_mode and self.is_audible:
            self._step_virtual_clock()

        if self._dead_decks:
            self._reap_dead_decks()

        # 優先處理自動接下一首／循環（避免舊軌剛好於 30ms 內播完而被 _pending_all_stopped 誤殺停播！）
        if self._pending_auto_next:
            self._pending_auto_next = False
            self._pending_all_stopped = False
            if self.tracks and not self._paused_by_karaoke and self._state not in ("stopped", "ducked", "fading_out"):
                if self._should_deck_loop_self():
                    nxt = self.current_index
                else:
                    nxt = self._pick_next_index(step=1)
                has_tail = False
                with self._lock:
                    has_tail = self._active_deck is not None and self._active_deck.gain > 0.001
                self.switch_to_track(nxt, use_crossfade=(has_tail and self.crossfade_sec > 0.05))
                return

        if self._pending_all_stopped:
            self._pending_all_stopped = False
            # 若下一首正在背景解碼中，切勿提前關閉串流或切為 stopped
            if self._loading_path:
                if self._state != "loading":
                    self._state = "loading"
                    self.state_changed.emit()
                return
            self._close_stream()
            self._state = "ducked" if self._paused_by_karaoke else "stopped"
            self.state_changed.emit()
            return

        if self._pending_fade_in_done:
            self._pending_fade_in_done = False
            if self._state in ("fading_in", "crossfading") and not self._fading_decks:
                self._state = "playing"
                self.state_changed.emit()

    def shutdown(self) -> None:
        self._poll_timer.stop()
        self._resume_grace_timer.stop()
        self.stop_immediate()
        self._pcm_cache.clear()


# ==========================================
# 支援拖放匯入的 BGM 曲目清單元件
# ==========================================
class _DroppableBgmList(QListWidget):
    files_dropped = pyqtSignal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        if event.mimeData().hasUrls():
            paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
            if paths:
                self.files_dropped.emit(paths)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)


# ==========================================
# 側邊欄全域常駐迷你 BGM 控制卡片
# ==========================================
class SidebarBgmMiniCard(QFrame):
    """常駐於左側邊欄的極簡 BGM 迷你控制器：隨時查看曲名、切換播放／上下曲、調整音量與開啟設定。"""

    def __init__(self, engine: BgmAudioEngine, on_open_manager, parent=None):
        super().__init__(parent)
        self.engine = engine
        self._on_open_manager = on_open_manager

        self.setStyleSheet(
            f"QFrame {{ background-color: {BG_BASE}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; }}"
            "QLabel { border: none; background: transparent; }"
        )
        v = QVBoxLayout(self)
        v.setContentsMargins(10, 9, 10, 9)
        v.setSpacing(6)

        # 標頭列：BGM 標籤 + 管理按鈕
        hdr = QHBoxLayout()
        hdr.setContentsMargins(0, 0, 0, 0)
        hdr.setSpacing(5)
        ico = QLabel()
        ico.setPixmap(get_duotone_pixmap("volume", 13, "cyan"))
        self.lbl_head = QLabel("BGM · 背景音樂")
        self.lbl_head.setStyleSheet(f"font-size: 10px; font-weight: 600; letter-spacing: 0.7px; color: {TEXT_MUTED};")

        self.btn_open_mgr = QPushButton("管理")
        self.btn_open_mgr.setFixedHeight(20)
        self.btn_open_mgr.setCursor(Qt.PointingHandCursor)
        self.btn_open_mgr.setStyleSheet(
            f"QPushButton {{ background-color: {BG_CRUST}; color: {TEXT_SUB}; border: 1px solid {BORDER_SUBTLE}; "
            "border-radius: 0px; font-size: 10px; padding: 0px 6px; }"
            f"QPushButton:hover {{ border-color: {ACCENT_CYAN}; color: {TEXT_PRIMARY}; }}"
        )
        self.btn_open_mgr.clicked.connect(self._on_open_manager)

        hdr.addWidget(ico)
        hdr.addWidget(self.lbl_head, 1)
        hdr.addWidget(self.btn_open_mgr)
        v.addLayout(hdr)

        # 曲名與狀態
        self.lbl_track = QLabel("尚未匯入 BGM")
        self.lbl_track.setStyleSheet(f"font-size: 12px; font-weight: bold; color: {TEXT_PRIMARY};")
        self.lbl_status = QLabel("點「管理」匯入多首 BGM")
        self.lbl_status.setStyleSheet(f"font-size: 10px; color: {TEXT_MUTED};")
        v.addWidget(self.lbl_track)
        v.addWidget(self.lbl_status)

        # 播放控制鍵（上一首 / 播放停止 / 下一首）
        ctrl = QHBoxLayout()
        ctrl.setContentsMargins(0, 0, 0, 0)
        ctrl.setSpacing(4)

        self.btn_prev = QPushButton()
        self.btn_prev.setIcon(get_duotone_icon("skip_prev", 13, "slate"))
        self.btn_prev.setIconSize(QSize(13, 13))
        self.btn_prev.setFixedSize(28, 26)
        self.btn_prev.setCursor(Qt.PointingHandCursor)
        self.btn_prev.setToolTip("上一首 BGM（漸入漸出切換）")
        self.btn_prev.clicked.connect(self.engine.prev_track)

        self.btn_play = QPushButton(" 播放")
        self.btn_play.setIcon(get_duotone_icon("play", 13, "green"))
        self.btn_play.setIconSize(QSize(13, 13))
        self.btn_play.setFixedHeight(26)
        self.btn_play.setCursor(Qt.PointingHandCursor)
        self.btn_play.setStyleSheet("font-size: 11px; padding: 0px 6px;")
        self.btn_play.clicked.connect(self.engine.toggle_play_pause)

        self.btn_next = QPushButton()
        self.btn_next.setIcon(get_duotone_icon("skip_next", 13, "slate"))
        self.btn_next.setIconSize(QSize(13, 13))
        self.btn_next.setFixedSize(28, 26)
        self.btn_next.setCursor(Qt.PointingHandCursor)
        self.btn_next.setToolTip("下一首 BGM（漸入漸出切換）")
        self.btn_next.clicked.connect(self.engine.next_track)

        ctrl.addWidget(self.btn_prev)
        ctrl.addWidget(self.btn_play, 1)
        ctrl.addWidget(self.btn_next)
        v.addLayout(ctrl)

        # 迷你音量滑桿
        vol_row = QHBoxLayout()
        vol_row.setContentsMargins(0, 0, 0, 0)
        vol_row.setSpacing(5)
        self.vol_slider = QSlider(Qt.Horizontal)
        self.vol_slider.setRange(0, 100)
        self.vol_slider.setValue(self.engine.volume_percent)
        self.vol_slider.setFixedHeight(16)
        self.vol_slider.setToolTip("即時調整 BGM 音量")
        self.vol_slider.valueChanged.connect(self._on_vol_changed)
        self.lbl_vol = QLabel(f"{self.engine.volume_percent}%")
        self.lbl_vol.setFixedWidth(30)
        self.lbl_vol.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lbl_vol.setStyleSheet(f"font-size: 10px; font-family: Consolas; color: {TEXT_SUB};")
        vol_row.addWidget(self.vol_slider, 1)
        vol_row.addWidget(self.lbl_vol)
        v.addLayout(vol_row)

        self.engine.state_changed.connect(self.refresh_ui)
        self.engine.playlist_changed.connect(self.refresh_ui)
        self.engine.settings_changed.connect(self.refresh_ui)
        self.refresh_ui()

    def _on_vol_changed(self, val: int) -> None:
        self.lbl_vol.setText(f"{val}%")
        if self.engine.volume_percent != val:
            self.engine.set_volume(val)

    def refresh_ui(self) -> None:
        vol = self.engine.volume_percent
        if self.vol_slider.value() != vol:
            self.vol_slider.blockSignals(True)
            self.vol_slider.setValue(vol)
            self.vol_slider.blockSignals(False)
        self.lbl_vol.setText(f"{vol}%")

        trs = self.engine.tracks
        if not trs:
            self.lbl_track.setText("尚未匯入 BGM")
            self.lbl_status.setText("點「管理」匯入多首 BGM")
            self.lbl_status.setStyleSheet(f"font-size: 10px; color: {TEXT_MUTED};")
        else:
            title = self.engine.current_title() or "未命名"
            fm = self.lbl_track.fontMetrics()
            self.lbl_track.setText(fm.elidedText(title, Qt.ElideRight, 152))
            self.lbl_track.setToolTip(title)
            st = self.engine.state
            idx_txt = f"{self.engine.current_index + 1}/{len(trs)}"
            if st == "playing":
                self.lbl_status.setText(f"● 播放中 ({idx_txt})")
                self.lbl_status.setStyleSheet(f"font-size: 10px; color: {ACCENT_GREEN};")
            elif st == "fading_in":
                self.lbl_status.setText(f"↗ 漸入中 ({idx_txt})")
                self.lbl_status.setStyleSheet(f"font-size: 10px; color: {ACCENT_CYAN};")
            elif st == "crossfading":
                self.lbl_status.setText(f"⇄ 切歌漸變 ({idx_txt})")
                self.lbl_status.setStyleSheet(f"font-size: 10px; color: {ACCENT_PURPLE};")
            elif st == "fading_out":
                lbl_s = "↘ 伴奏暫避淡出..." if self.engine.is_ducked_by_karaoke else "↘ 漸出停止中..."
                self.lbl_status.setText(lbl_s)
                self.lbl_status.setStyleSheet(f"font-size: 10px; color: {ACCENT_YELLOW};")
            elif st == "ducked" or self.engine.is_ducked_by_karaoke:
                self.lbl_status.setText("⏸ 伴奏播放中 · 已暫避")
                self.lbl_status.setStyleSheet(f"font-size: 10px; color: {ACCENT_YELLOW};")
            elif st == "loading":
                self.lbl_status.setText("◌ 載入音檔中...")
                self.lbl_status.setStyleSheet(f"font-size: 10px; color: {ACCENT_BLUE};")
            else:
                self.lbl_status.setText(f"○ 已暫停 ({idx_txt})")
                self.lbl_status.setStyleSheet(f"font-size: 10px; color: {TEXT_MUTED};")

        if self.engine.is_active:
            self.btn_play.setText(" 停止")
            self.btn_play.setIcon(get_duotone_icon("pause", 13, "amber"))
            self.btn_play.setStyleSheet(AMBER_BTN_STYLE + " QPushButton { font-size: 11px; padding: 0px 6px; }")
        else:
            self.btn_play.setText(" 播放")
            self.btn_play.setIcon(get_duotone_icon("play", 13, "green"))
            self.btn_play.setStyleSheet(SUCCESS_BTN_STYLE + " QPushButton { font-size: 11px; padding: 0px 6px; }")


# ==========================================
# 完整「開台 BGM 播放器與漸入設定」視窗
# ==========================================
class BgmManagerDialog(QDialog):
    """非模態 BGM 控制與設定視窗：多曲匯入排序、音量、漸入／漸出／切歌秒數與伴奏自動連動。"""

    def __init__(self, main_app, engine: BgmAudioEngine, parent=None):
        super().__init__(parent)
        self.main_app = main_app
        self.engine = engine

        self.setWindowTitle("[設定] 開台 BGM 播放器與伴奏自動連動")
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))
        self.resize(860, 590)
        self.setMinimumSize(780, 520)
        self.setStyleSheet(MAIN_STYLESHEET)

        self._build_ui()
        self._sync_all_controls()

        self.engine.state_changed.connect(self._sync_playback_ui)
        self.engine.playlist_changed.connect(self._refresh_track_list)
        self.engine.settings_changed.connect(self._sync_settings_ui)

        self._pos_timer = QTimer(self)
        self._pos_timer.timeout.connect(self._tick_time_label)
        self._pos_timer.start(250)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(14)

        # 頂部標題列
        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        ico = QLabel()
        ico.setFixedSize(36, 36)
        ico.setAlignment(Qt.AlignCenter)
        ico.setPixmap(get_duotone_pixmap("volume", 20, "cyan"))
        ico.setStyleSheet(
            f"background-color: {BG_ELEVATED}; border: 1px solid {BORDER_SUBTLE}; border-radius: 0px;"
        )
        t_col = QVBoxLayout()
        t_col.setSpacing(2)
        lbl_t = QLabel("開台 BGM 播放器與漸入漸出控制")
        lbl_t.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {TEXT_PRIMARY};")
        lbl_s = QLabel("匯入多首開台背景音樂 · 切換曲目平滑漸入漸出 · 播放歌回伴奏自動關閉並恢復")
        lbl_s.setStyleSheet(f"font-size: 12px; color: {TEXT_MUTED};")
        t_col.addWidget(lbl_t)
        t_col.addWidget(lbl_s)

        self.lbl_state_pill = QLabel("待機中")
        self.lbl_state_pill.setStyleSheet(
            f"font-size: 11px; font-weight: bold; color: {TEXT_MUTED}; background-color: {BG_CRUST}; "
            f"border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; padding: 4px 10px;"
        )
        hdr.addWidget(ico)
        hdr.addLayout(t_col, 1)
        hdr.addWidget(self.lbl_state_pill)
        root.addLayout(hdr)

        # 主體左右兩欄
        body = QHBoxLayout()
        body.setSpacing(14)

        # === 左欄：BGM 多曲播放清單 ===
        left_card = make_card_frame()
        lv = QVBoxLayout(left_card)
        lv.setContentsMargins(14, 14, 14, 14)
        lv.setSpacing(10)

        l_hdr = QHBoxLayout()
        l_hdr.setSpacing(6)
        l_ico = QLabel()
        l_ico.setPixmap(get_duotone_pixmap("music", 16, "purple"))
        lbl_list = QLabel("BGM 播放清單（可多選匯入或拖曳音檔）")
        lbl_list.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {TEXT_PRIMARY};")
        self.lbl_count = QLabel("0 首")
        self.lbl_count.setStyleSheet(
            f"font-size: 11px; color: {TEXT_MUTED}; background-color: {BG_CRUST}; "
            f"border: 1px solid {BORDER_SUBTLE}; padding: 1px 7px;"
        )
        l_hdr.addWidget(l_ico)
        l_hdr.addWidget(lbl_list, 1)
        l_hdr.addWidget(self.lbl_count)
        lv.addLayout(l_hdr)

        self.track_list = _DroppableBgmList()
        self.track_list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.track_list.setFocusPolicy(Qt.NoFocus)
        self.track_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.track_list.setTextElideMode(Qt.ElideRight)
        self.track_list.setStyleSheet(
            f"QListWidget {{ background-color: {BG_CRUST}; border: 1px solid {BORDER_SUBTLE}; "
            f"border-radius: 0px; padding: 4px; color: {TEXT_PRIMARY}; font-size: 12px; }}"
            "QListWidget::item { padding: 7px 8px; border-bottom: 1px solid #1d2130; }"
            f"QListWidget::item:selected {{ background-color: {BG_ELEVATED}; color: {TEXT_PRIMARY}; }}"
        )
        self.track_list.setToolTip("雙擊曲目即可直接漸入漸出切換播放；支援拖曳 MP3/WAV/FLAC/M4A/OGG 匯入")
        self.track_list.itemDoubleClicked.connect(self._on_track_double_clicked)
        self.track_list.files_dropped.connect(self._on_files_dropped)
        lv.addWidget(self.track_list, 1)

        # 清單操作區（分兩排留白，徹底避免窄視窗文字擠壓截斷）
        list_btn_row1 = QHBoxLayout()
        list_btn_row1.setSpacing(8)

        self.btn_import = QPushButton(" 匯入 BGM（多選）")
        self.btn_import.setIcon(get_duotone_icon("plus", 14, "blue"))
        self.btn_import.setFixedHeight(34)
        self.btn_import.setCursor(Qt.PointingHandCursor)
        self.btn_import.setStyleSheet(PRIMARY_BTN_STYLE + " QPushButton { font-size: 12px; padding: 0 10px; }")
        self.btn_import.clicked.connect(self._import_files)

        self.btn_switch_sel = QPushButton(" 切換播放")
        self.btn_switch_sel.setIcon(get_duotone_icon("play", 13, "green"))
        self.btn_switch_sel.setFixedHeight(34)
        self.btn_switch_sel.setCursor(Qt.PointingHandCursor)
        self.btn_switch_sel.setStyleSheet("font-size: 12px; padding: 0 10px;")
        self.btn_switch_sel.setToolTip("將目前選取的 BGM 以漸入漸出切換播放")
        self.btn_switch_sel.clicked.connect(self._play_selected_track)

        list_btn_row1.addWidget(self.btn_import, 1)
        list_btn_row1.addWidget(self.btn_switch_sel, 1)
        lv.addLayout(list_btn_row1)

        list_btn_row2 = QHBoxLayout()
        list_btn_row2.setSpacing(8)

        self.btn_move_up = QPushButton(" 上移")
        self.btn_move_up.setIcon(get_duotone_icon("chevron_up", 13, "slate"))
        self.btn_move_up.setFixedHeight(30)
        self.btn_move_up.setCursor(Qt.PointingHandCursor)
        self.btn_move_up.setStyleSheet("font-size: 12px; padding: 0 8px;")
        self.btn_move_up.setToolTip("上移曲目順序")
        self.btn_move_up.clicked.connect(lambda: self._move_selected(-1))

        self.btn_move_dn = QPushButton(" 下移")
        self.btn_move_dn.setIcon(get_duotone_icon("chevron_down", 13, "slate"))
        self.btn_move_dn.setFixedHeight(30)
        self.btn_move_dn.setCursor(Qt.PointingHandCursor)
        self.btn_move_dn.setStyleSheet("font-size: 12px; padding: 0 8px;")
        self.btn_move_dn.setToolTip("下移曲目順序")
        self.btn_move_dn.clicked.connect(lambda: self._move_selected(1))

        self.btn_remove = QPushButton(" 移除選取")
        self.btn_remove.setIcon(get_duotone_icon("trash", 13, "rose"))
        self.btn_remove.setFixedHeight(30)
        self.btn_remove.setCursor(Qt.PointingHandCursor)
        self.btn_remove.setStyleSheet(DANGER_BTN_STYLE + " QPushButton { font-size: 12px; padding: 0 8px; }")
        self.btn_remove.clicked.connect(self._remove_selected)

        list_btn_row2.addWidget(self.btn_move_up, 1)
        list_btn_row2.addWidget(self.btn_move_dn, 1)
        list_btn_row2.addWidget(self.btn_remove, 1)
        lv.addLayout(list_btn_row2)

        body.addWidget(left_card, 11)

        # === 右欄：播放控台 + 漸入漸出時間 + 伴奏連動 ===
        right_col = QVBoxLayout()
        right_col.setSpacing(12)

        # 1. 播放與音量卡片
        play_card = make_card_frame()
        pv = QVBoxLayout(play_card)
        pv.setContentsMargins(14, 12, 14, 12)
        pv.setSpacing(10)

        now_row = QHBoxLayout()
        now_row.setSpacing(8)
        self.lbl_now_playing = QLabel("尚未選擇 BGM")
        self.lbl_now_playing.setStyleSheet(f"font-size: 14px; font-weight: bold; color: {TEXT_PRIMARY};")
        self.lbl_time = QLabel("00:00 / 00:00")
        self.lbl_time.setStyleSheet(f"font-family: Consolas; font-size: 11px; color: {TEXT_MUTED};")
        now_row.addWidget(self.lbl_now_playing, 1)
        now_row.addWidget(self.lbl_time)
        pv.addLayout(now_row)

        trans_row = QHBoxLayout()
        trans_row.setSpacing(6)
        self.btn_prev = QPushButton(" 上一首")
        self.btn_prev.setIcon(get_duotone_icon("skip_prev", 14, "slate"))
        self.btn_prev.setFixedHeight(34)
        self.btn_prev.setCursor(Qt.PointingHandCursor)
        self.btn_prev.clicked.connect(self.engine.prev_track)

        self.btn_play_pause = QPushButton(" 播放 BGM")
        self.btn_play_pause.setIcon(get_duotone_icon("play", 15, "green"))
        self.btn_play_pause.setFixedHeight(34)
        self.btn_play_pause.setCursor(Qt.PointingHandCursor)
        self.btn_play_pause.setStyleSheet(SUCCESS_BTN_STYLE)
        self.btn_play_pause.clicked.connect(self.engine.toggle_play_pause)

        self.btn_next = QPushButton(" 下一首")
        self.btn_next.setIcon(get_duotone_icon("skip_next", 14, "slate"))
        self.btn_next.setFixedHeight(34)
        self.btn_next.setCursor(Qt.PointingHandCursor)
        self.btn_next.clicked.connect(self.engine.next_track)

        trans_row.addWidget(self.btn_prev, 1)
        trans_row.addWidget(self.btn_play_pause, 2)
        trans_row.addWidget(self.btn_next, 1)
        pv.addLayout(trans_row)

        # 音量拉桿
        vol_row = QHBoxLayout()
        vol_row.setSpacing(8)
        lbl_v = QLabel("BGM 音量")
        lbl_v.setStyleSheet(f"font-size: 12px; color: {TEXT_SUB}; font-weight: bold;")
        self.vol_slider = QSlider(Qt.Horizontal)
        self.vol_slider.setRange(0, 100)
        self.vol_slider.valueChanged.connect(self._on_volume_changed)
        self.lbl_vol_val = QLabel("35%")
        self.lbl_vol_val.setFixedWidth(38)
        self.lbl_vol_val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lbl_vol_val.setStyleSheet(f"font-family: Consolas; font-size: 12px; font-weight: bold; color: {ACCENT_CYAN};")
        vol_row.addWidget(lbl_v)
        vol_row.addWidget(self.vol_slider, 1)
        vol_row.addWidget(self.lbl_vol_val)
        pv.addLayout(vol_row)

        # 循環模式
        loop_row = QHBoxLayout()
        loop_row.setSpacing(8)
        lbl_loop = QLabel("播放模式")
        lbl_loop.setStyleSheet(f"font-size: 12px; color: {TEXT_SUB};")
        self.cmb_loop_mode = QComboBox()
        self.cmb_loop_mode.addItem("列表循環（播畢自動漸變下一首）", "loop_all")
        self.cmb_loop_mode.addItem("單曲無縫循環", "loop_one")
        self.cmb_loop_mode.addItem("隨機輪播（自動漸變切歌）", "shuffle")
        self.cmb_loop_mode.setFixedHeight(30)
        self.cmb_loop_mode.currentIndexChanged.connect(self._on_loop_mode_changed)
        loop_row.addWidget(lbl_loop)
        loop_row.addWidget(self.cmb_loop_mode, 1)
        pv.addLayout(loop_row)

        right_col.addWidget(play_card)

        # 2. 漸入漸出時間設定卡片
        fade_card = make_card_frame()
        fv = QVBoxLayout(fade_card)
        fv.setContentsMargins(14, 12, 14, 12)
        fv.setSpacing(9)

        f_hdr = QHBoxLayout()
        f_hdr.setSpacing(6)
        f_ico = QLabel()
        f_ico.setPixmap(get_duotone_pixmap("settings", 15, "cyan"))
        lbl_f = QLabel("漸入漸出時間設定（秒）")
        lbl_f.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {ACCENT_CYAN};")
        f_hdr.addWidget(f_ico)
        f_hdr.addWidget(lbl_f, 1)
        fv.addLayout(f_hdr)

        def _make_sec_row(label_text: str, tip: str, on_change):
            row = QHBoxLayout()
            row.setSpacing(8)
            lbl = QLabel(label_text)
            lbl.setFixedWidth(104)
            lbl.setStyleSheet(f"font-size: 12px; color: {TEXT_SUB};")
            lbl.setToolTip(tip)

            sld = QSlider(Qt.Horizontal)
            sld.setRange(0, 100)  # 0.0s ~ 10.0s (每格 0.1s)
            sld.setToolTip(tip)

            spn = QDoubleSpinBox()
            spn.setRange(0.0, 10.0)
            spn.setSingleStep(0.5)
            spn.setDecimals(1)
            spn.setSuffix(" 秒")
            spn.setFixedSize(76, 28)
            spn.setToolTip(tip)

            def _from_slider(val: int):
                sec = round(val / 10.0, 1)
                if abs(spn.value() - sec) > 1e-4:
                    spn.blockSignals(True)
                    spn.setValue(sec)
                    spn.blockSignals(False)
                on_change(sec)

            def _from_spin(sec: float):
                iv = int(round(sec * 10))
                if sld.value() != iv:
                    sld.blockSignals(True)
                    sld.setValue(iv)
                    sld.blockSignals(False)
                on_change(round(sec, 2))

            sld.valueChanged.connect(_from_slider)
            spn.valueChanged.connect(_from_spin)
            row.addWidget(lbl)
            row.addWidget(sld, 1)
            row.addWidget(spn)
            fv.addLayout(row)
            return sld, spn

        self.sld_fade_in, self.spn_fade_in = _make_sec_row(
            "啟動／恢復漸入",
            "開啟 BGM 或伴奏結束恢復 BGM 時，從無聲推起至目標音量的秒數",
            self._on_fade_in_changed,
        )
        self.sld_fade_out, self.spn_fade_out = _make_sec_row(
            "關閉／暫避漸出",
            "手動停止 BGM 或播放伴奏自動關閉 BGM 時，淡出至無聲的秒數",
            self._on_fade_out_changed,
        )
        self.sld_crossfade, self.spn_crossfade = _make_sec_row(
            "切換 BGM 漸變",
            "切換不同 BGM 時，舊曲漸出與新曲漸入同時重疊的交叉秒數（設 0 為立即切換）",
            self._on_crossfade_changed,
        )

        right_col.addWidget(fade_card)

        # 3. 伴奏自動連動與輸出裝置卡片
        link_card = make_card_frame()
        kv = QVBoxLayout(link_card)
        kv.setContentsMargins(14, 12, 14, 12)
        kv.setSpacing(8)

        k_hdr = QHBoxLayout()
        k_hdr.setSpacing(6)
        k_ico = QLabel()
        k_ico.setPixmap(get_duotone_pixmap("mic", 15, "amber"))
        lbl_k = QLabel("歌回伴奏連動與輸出裝置")
        lbl_k.setStyleSheet(f"font-size: 13px; font-weight: bold; color: {ACCENT_YELLOW};")
        k_hdr.addWidget(k_ico)
        k_hdr.addWidget(lbl_k, 1)
        kv.addLayout(k_hdr)

        self.chk_auto_pause = QCheckBox("播放伴奏時自動漸出關閉 BGM")
        self.chk_auto_pause.setToolTip("當歌回控制台開始播放伴奏時，自動以「關閉／暫避漸出」秒數平滑關閉 BGM")
        self.chk_auto_pause.stateChanged.connect(self._on_auto_pause_changed)
        kv.addWidget(self.chk_auto_pause)

        self.chk_auto_resume = QCheckBox("伴奏結束／暫停後自動漸入恢復 BGM")
        self.chk_auto_resume.setToolTip("伴奏結束或暫停約 1.2 秒後（避開連續切歌空檔），自動漸入恢復播放 BGM")
        self.chk_auto_resume.stateChanged.connect(self._on_auto_resume_changed)
        kv.addWidget(self.chk_auto_resume)

        dev_row = QHBoxLayout()
        dev_row.setSpacing(8)
        lbl_dev = QLabel("輸出裝置")
        lbl_dev.setStyleSheet(f"font-size: 12px; color: {TEXT_SUB};")
        self.cmb_device = QComboBox()
        self.cmb_device.setFixedHeight(30)
        self._populate_devices()
        self.cmb_device.currentIndexChanged.connect(self._on_device_changed)
        dev_row.addWidget(lbl_dev)
        dev_row.addWidget(self.cmb_device, 1)
        kv.addLayout(dev_row)

        right_col.addWidget(link_card)
        right_col.addStretch()

        body.addLayout(right_col, 10)
        root.addLayout(body, 1)

    def _populate_devices(self) -> None:
        self.cmb_device.blockSignals(True)
        self.cmb_device.clear()
        saved_name = self.engine.output_device_name
        sel_idx = 0
        for i, (did, label) in enumerate(list_output_devices()):
            self.cmb_device.addItem(label, did)
            if saved_name and label == saved_name:
                sel_idx = i
        self.cmb_device.setCurrentIndex(sel_idx)
        self.cmb_device.blockSignals(False)

    def _sync_all_controls(self) -> None:
        self._refresh_track_list()
        self._sync_settings_ui()
        self._sync_playback_ui()

    def _refresh_track_list(self) -> None:
        sel_row = self.track_list.currentRow()
        self.track_list.clear()
        trs = self.engine.tracks
        cur_idx = self.engine.current_index
        self.lbl_count.setText(f"{len(trs)} 首")

        for i, tr in enumerate(trs):
            title = str(tr.get("title") or "未命名")
            dur = int(tr.get("duration_ms", 0) or 0)
            dur_txt = f"  [{format_bgm_ms(dur)}]" if dur > 0 else ""
            prefix = "▶ " if (i == cur_idx and self.engine.is_active) else ("⏸ " if (i == cur_idx and self.engine.is_ducked_by_karaoke) else f"{i + 1:02d}. ")
            it = QListWidgetItem(f"{prefix}{title}{dur_txt}")
            it.setToolTip(str(tr.get("path", "")))
            from theme import theme_hex
            if i == cur_idx and self.engine.is_active:
                it.setData(Qt.UserRole + 99, ACCENT_GREEN)
                it.setForeground(QColor(theme_hex(ACCENT_GREEN)))
            elif i == cur_idx and self.engine.is_ducked_by_karaoke:
                it.setData(Qt.UserRole + 99, ACCENT_YELLOW)
                it.setForeground(QColor(theme_hex(ACCENT_YELLOW)))
            self.track_list.addItem(it)

        if trs:
            target_row = sel_row if 0 <= sel_row < len(trs) else cur_idx
            self.track_list.setCurrentRow(target_row)

    def _sync_settings_ui(self) -> None:
        vol = self.engine.volume_percent
        if self.vol_slider.value() != vol:
            self.vol_slider.blockSignals(True)
            self.vol_slider.setValue(vol)
            self.vol_slider.blockSignals(False)
        self.lbl_vol_val.setText(f"{vol}%")

        for sld, spn, val in (
            (self.sld_fade_in, self.spn_fade_in, self.engine.fade_in_sec),
            (self.sld_fade_out, self.spn_fade_out, self.engine.fade_out_sec),
            (self.sld_crossfade, self.spn_crossfade, self.engine.crossfade_sec),
        ):
            iv = int(round(val * 10))
            if sld.value() != iv:
                sld.blockSignals(True)
                sld.setValue(iv)
                sld.blockSignals(False)
            if abs(spn.value() - val) > 1e-4:
                spn.blockSignals(True)
                spn.setValue(val)
                spn.blockSignals(False)

        lm_idx = self.cmb_loop_mode.findData(self.engine.loop_mode)
        if lm_idx >= 0 and self.cmb_loop_mode.currentIndex() != lm_idx:
            self.cmb_loop_mode.blockSignals(True)
            self.cmb_loop_mode.setCurrentIndex(lm_idx)
            self.cmb_loop_mode.blockSignals(False)

        ap = self.engine.auto_pause_on_karaoke
        if self.chk_auto_pause.isChecked() != ap:
            self.chk_auto_pause.blockSignals(True)
            self.chk_auto_pause.setChecked(ap)
            self.chk_auto_pause.blockSignals(False)

        ar = self.engine.auto_resume_after_karaoke
        if self.chk_auto_resume.isChecked() != ar:
            self.chk_auto_resume.blockSignals(True)
            self.chk_auto_resume.setChecked(ar)
            self.chk_auto_resume.blockSignals(False)
        self.chk_auto_resume.setEnabled(ap)

    def _sync_playback_ui(self) -> None:
        self._refresh_track_list()
        title = self.engine.current_title()
        if title:
            fm = self.lbl_now_playing.fontMetrics()
            self.lbl_now_playing.setText(fm.elidedText(title, Qt.ElideRight, 240))
            self.lbl_now_playing.setToolTip(title)
        else:
            self.lbl_now_playing.setText("尚未選擇 BGM")
            self.lbl_now_playing.setToolTip("")

        st = self.engine.state
        pill_map = {
            "playing": ("● 播放中", ACCENT_GREEN),
            "fading_in": ("↗ 漸入中...", ACCENT_CYAN),
            "crossfading": ("⇄ 雙軌漸入漸出切換中...", ACCENT_PURPLE),
            "fading_out": ("↘ 伴奏暫避淡出中..." if self.engine.is_ducked_by_karaoke else "↘ 漸出停止中...", ACCENT_YELLOW),
            "ducked": ("⏸ 伴奏播放中 · BGM 已暫避", ACCENT_YELLOW),
            "loading": ("◌ 載入音檔中...", ACCENT_BLUE),
            "stopped": ("○ 待機中", TEXT_MUTED),
        }
        p_txt, p_col = pill_map.get(st, ("○ 待機中", TEXT_MUTED))
        self.lbl_state_pill.setText(p_txt)
        self.lbl_state_pill.setStyleSheet(
            f"font-size: 11px; font-weight: bold; color: {p_col}; background-color: {BG_CRUST}; "
            f"border: 1px solid {BORDER_SUBTLE}; border-radius: 0px; padding: 4px 10px;"
        )

        if self.engine.is_active:
            self.btn_play_pause.setText(" 漸出停止")
            self.btn_play_pause.setIcon(get_duotone_icon("stop", 14, "rose"))
            self.btn_play_pause.setStyleSheet(STOP_BTN_STYLE)
        else:
            self.btn_play_pause.setText(" 漸入播放")
            self.btn_play_pause.setIcon(get_duotone_icon("play", 15, "green"))
            self.btn_play_pause.setStyleSheet(SUCCESS_BTN_STYLE)

        self._tick_time_label()

    def _tick_time_label(self) -> None:
        pos_ms, dur_ms = self.engine.current_position_ms()
        self.lbl_time.setText(f"{format_bgm_ms(pos_ms)} / {format_bgm_ms(dur_ms)}")

    def _import_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "匯入開台 BGM 音檔（可一次多選）",
            "",
            "音訊檔案 (*.mp3 *.wav *.flac *.m4a *.ogg *.aac *.opus *.wma);;所有檔案 (*.*)",
        )
        if not paths:
            return
        added = self.engine.add_tracks(paths)
        if added > 0 and self.main_app and hasattr(self.main_app, "show_toast"):
            self.main_app.show_toast(f"已匯入 {added} 首 BGM 至播放清單")

    def _on_files_dropped(self, paths: list) -> None:
        added = self.engine.add_tracks(paths)
        if added > 0 and self.main_app and hasattr(self.main_app, "show_toast"):
            self.main_app.show_toast(f"已拖曳匯入 {added} 首 BGM")

    def _on_track_double_clicked(self, item: QListWidgetItem) -> None:
        row = self.track_list.row(item)
        if row >= 0:
            self.engine.switch_to_track(row, use_crossfade=True)

    def _play_selected_track(self) -> None:
        row = self.track_list.currentRow()
        if row < 0 and self.engine.tracks:
            row = 0
        if row >= 0:
            self.engine.switch_to_track(row, use_crossfade=True)

    def _move_selected(self, delta: int) -> None:
        row = self.track_list.currentRow()
        if row < 0:
            return
        new_row = self.engine.move_track(row, delta)
        if 0 <= new_row < self.track_list.count():
            self.track_list.setCurrentRow(new_row)

    def _remove_selected(self) -> None:
        row = self.track_list.currentRow()
        if row >= 0:
            self.engine.remove_track(row)

    def _on_volume_changed(self, val: int) -> None:
        self.lbl_vol_val.setText(f"{val}%")
        if self.engine.volume_percent != val:
            self.engine.set_volume(val)

    def _on_fade_in_changed(self, sec: float) -> None:
        self.engine.set_fade_in_sec(sec)

    def _on_fade_out_changed(self, sec: float) -> None:
        self.engine.set_fade_out_sec(sec)

    def _on_crossfade_changed(self, sec: float) -> None:
        self.engine.set_crossfade_sec(sec)

    def _on_loop_mode_changed(self, _idx: int) -> None:
        mode = str(self.cmb_loop_mode.currentData() or "loop_all")
        self.engine.set_loop_mode(mode)

    def _on_auto_pause_changed(self, state: int) -> None:
        en = state == Qt.Checked
        self.chk_auto_resume.setEnabled(en)
        self.engine.set_auto_pause_on_karaoke(en)

    def _on_auto_resume_changed(self, state: int) -> None:
        self.engine.set_auto_resume_after_karaoke(state == Qt.Checked)

    def _on_device_changed(self, idx: int) -> None:
        did = self.cmb_device.itemData(idx)
        name = self.cmb_device.itemText(idx) if idx > 0 else ""
        self.engine.set_output_device(did, name)

    def closeEvent(self, event) -> None:
        self._pos_timer.stop()
        super().closeEvent(event)
