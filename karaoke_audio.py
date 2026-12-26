"""
歌回即時伴奏播放引擎（樣本級精準時鐘 + ffmpeg RubberBand 即時 ±6 半音升降 Key + 平滑淡出收歌）。
設計原則：
1. 絕不載入 pedalboard/JUCE（徹底杜絕 Windows 上與 PyQt5 的 C++ DLL 存取違規崩潰）。
2. 所有 sounddevice.OutputStream 建立／關閉與 Qt 訊號皆嚴格於主執行緒執行（杜絕切歌跨執行緒崩潰）。
3. 即時升降 Key 採用隔離的 ffmpeg rubberband 串流管線（~70ms 首塊回應、音長 1:1 零跑拍）。
"""
import os
import queue
import shutil
import subprocess
import threading
import time
from typing import List, Optional, Tuple

import numpy as np
from PyQt5.QtCore import QObject, QTimer, pyqtSignal

try:
    import sounddevice as sd
except Exception:
    sd = None

try:
    import soundfile as sf
except Exception:
    sf = None


def list_output_devices() -> List[Tuple[Optional[int], str]]:
    """回傳可用音訊輸出裝置清單：[(device_id_or_None, display_name), ...]"""
    devices: List[Tuple[Optional[int], str]] = [(None, "系統預設輸出裝置")]
    if sd is None:
        return devices
    try:
        hostapis = sd.query_hostapis()
        all_devs = sd.query_devices()
        seen_names = set()
        for idx, dev in enumerate(all_devs):
            if int(dev.get("max_output_channels", 0)) <= 0:
                continue
            name = str(dev.get("name", f"Device {idx}")).strip()
            api_idx = int(dev.get("hostapi", 0))
            api_name = hostapis[api_idx]["name"] if 0 <= api_idx < len(hostapis) else ""
            if "WASAPI" in api_name or "DirectSound" in api_name or "MME" in api_name:
                short_api = "WASAPI" if "WASAPI" in api_name else ("DS" if "DirectSound" in api_name else "MME")
                key = (name, short_api)
                if key in seen_names:
                    continue
                seen_names.add(key)
                devices.append((idx, f"{name} ({short_api})"))
    except Exception:
        pass
    return devices


def decode_audio_to_stereo_f32(path: str) -> Tuple[np.ndarray, int]:
    """
    將任意音檔解碼為連續 float32 立體聲陣列 shape=(N, 2)（frames x channels）與取樣率 sr。
    100% 執行緒安全：優先 soundfile (libsndfile)，其餘格式由隔離 ffmpeg 子程序解碼。
    """
    if not path or not os.path.exists(path):
        raise FileNotFoundError(f"找不到伴奏音檔：{path}")

    if sf is not None:
        try:
            data, sr = sf.read(path, dtype="float32", always_2d=True)
            if data.shape[0] > 0:
                if data.shape[1] == 1:
                    stereo = np.repeat(data, 2, axis=1)
                else:
                    stereo = data[:, :2]
                return np.ascontiguousarray(stereo, dtype=np.float32), int(sr)
        except Exception:
            pass

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("無法解碼此音訊格式（找不到 ffmpeg）")

    sr = 44100
    cmd = [
        ffmpeg,
        "-v", "error",
        "-i", path,
        "-f", "f32le",
        "-acodec", "pcm_f32le",
        "-ac", "2",
        "-ar", str(sr),
        "pipe:1",
    ]
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=creationflags)
    if proc.returncode != 0 or not proc.stdout:
        err = proc.stderr.decode("utf-8", errors="ignore").strip()
        raise RuntimeError(f"ffmpeg 解碼失敗：{err or '空白輸出'}")

    raw = np.frombuffer(proc.stdout, dtype=np.float32)
    n_frames = len(raw) // 2
    if n_frames <= 0:
        raise RuntimeError("音檔沒有有效音訊資料")
    stereo = raw[: n_frames * 2].reshape(n_frames, 2)
    return np.ascontiguousarray(stereo, dtype=np.float32), sr


class _RealtimeVocalRemoverDSP:
    """
    即時零延遲頻段自適應 Mid/Side 人聲消除器（50% 重疊 Hann STFT Overlap-Add）：
    - 保留 < 170 Hz 低頻（大鼓／貝斯不消失）與 > 6 kHz 空氣感高頻（鈸聲不發悶）
    - 針對 220 Hz ~ 5.5 kHz 中置人聲頻段進行頻譜自適應壓抑，輸出維持自然立體聲
    - 支援播歌途中即時無爆音切換開關與調整強度（30% ~ 100%）
    """

    N_FFT = 2048
    HOP = 1024

    def __init__(self, sr: int = 44100):
        self._sr = 0
        self._window = np.hanning(self.N_FFT).astype(np.float32)
        self._vocal_band = None
        self._in_tail = np.zeros((self.HOP, 2), dtype=np.float32)
        self._ola_tail = np.zeros((self.HOP, 2), dtype=np.float32)
        self._prev_wet = 0.0
        self.configure(sr)

    def configure(self, sr: int) -> None:
        safe_sr = max(8000, int(sr or 44100))
        if safe_sr == self._sr and self._vocal_band is not None:
            return
        self._sr = safe_sr
        freqs = np.fft.rfftfreq(self.N_FFT, d=1.0 / float(safe_sr)).astype(np.float32)

        # 低頻保留斜坡：<= 140 Hz 為 0（保護貝斯與大鼓），140~240 Hz 平滑升至 1
        low_ramp = np.clip((freqs - 140.0) / 100.0, 0.0, 1.0)
        low_ramp = 0.5 - 0.5 * np.cos(np.pi * low_ramp)

        # 高頻保留斜坡：<= 5200 Hz 為 1，5200~8800 Hz 平滑降至 0.25（保留鈸與高頻空氣感）
        high_t = np.clip((freqs - 5200.0) / 3600.0, 0.0, 1.0)
        high_ramp = 1.0 - 0.75 * (0.5 - 0.5 * np.cos(np.pi * high_t))

        self._vocal_band = (low_ramp * high_ramp).astype(np.float32)
        self.reset()

    def reset(self) -> None:
        self._in_tail.fill(0.0)
        self._ola_tail.fill(0.0)

    def _process_frame(self, frame: np.ndarray, strength: float) -> np.ndarray:
        """處理單個 (N_FFT, 2) 加窗立體聲幀並回傳加窗輸出 (N_FFT, 2)。"""
        w = self._window
        fl = np.fft.rfft(frame[:, 0] * w)
        fr = np.fft.rfft(frame[:, 1] * w)

        mid = 0.5 * (fl + fr)
        side = 0.5 * (fl - fr)

        mid_p = mid.real * mid.real + mid.imag * mid.imag
        side_p = side.real * side.real + side.imag * side.imag

        # 頻譜中置優勢度（0=純側邊樂器，1=純中置人聲）
        center_dom = mid_p / (mid_p + side_p + 1e-10)
        # 在人聲頻段內，中置能量越集中壓抑越深；立體聲樂器區則柔和保留
        adaptive = np.clip((center_dom - 0.18) / 0.52, 0.0, 1.0)
        atten = 1.0 - (strength * self._vocal_band * (0.35 + 0.65 * adaptive))
        atten = np.clip(atten, 0.04, 1.0)

        mid_clean = mid * atten
        # 適度補償中置消除後的響度，同時保留自然真立體聲
        makeup = 1.0 + 0.14 * strength
        out_l = np.fft.irfft(mid_clean + side, n=self.N_FFT).astype(np.float32) * makeup
        out_r = np.fft.irfft(mid_clean - side, n=self.N_FFT).astype(np.float32) * makeup
        return np.column_stack((out_l, out_r))

    def process_block(self, block: np.ndarray, enabled: bool, strength: float) -> np.ndarray:
        """
        輸入 (N, 2) float32 區塊（N 通常為 2048），回傳平滑處理後的 (N, 2)。
        開關切換時自動以一個區塊平滑淡入／淡出，確保零爆音。
        """
        target_wet = 1.0 if enabled else 0.0
        prev_wet = self._prev_wet
        n = int(block.shape[0])

        if target_wet == 0.0 and prev_wet == 0.0:
            # 關閉狀態僅更新最後 HOP 尾端，零 FFT 運算開銷，隨時開啟立刻無縫銜接
            if n >= self.HOP:
                self._in_tail[:] = block[-self.HOP :]
            return block

        s = max(0.0, min(1.0, float(strength)))
        hop = self.HOP
        if n <= 0 or (n % hop) != 0:
            return block

        # 串接上一段尾端，進行 50% 重疊 STFT Overlap-Add（對稱 Hann 窗總和恆為 1.0）
        ext = np.concatenate((self._in_tail, block), axis=0)
        out = np.empty_like(block)
        ola = self._ola_tail.copy()
        num_hops = n // hop
        for i in range(num_hops):
            seg = ext[i * hop : i * hop + self.N_FFT]
            proc = self._process_frame(seg, s)
            out[i * hop : (i + 1) * hop] = ola + proc[:hop]
            ola = proc[hop:]

        self._in_tail[:] = block[-hop:]
        self._ola_tail[:] = ola

        # 輕量軟限幅，防止極端動態峰值破音
        np.clip(out, -1.0, 1.0, out=out)

        if target_wet != prev_wet:
            ramp = np.linspace(prev_wet, target_wet, n, dtype=np.float32)[:, np.newaxis]
            self._prev_wet = target_wet
            return block * (1.0 - ramp) + out * ramp
        return out


class KaraokeAudioEngine(QObject):
    """樣本級精準伴奏播放與零崩潰即時升降 Key 引擎"""

    loaded = pyqtSignal(bool, int, str)  # (ok, duration_ms, error_msg)
    playback_finished = pyqtSignal()
    fade_out_finished = pyqtSignal()
    state_changed = pyqtSignal(bool)     # is_playing
    _async_decode_done = pyqtSignal(int, bool, object, int, str, bool, int)  # internal main-thread handoff

    BLOCK_SIZE = 2048
    QUEUE_BLOCKS = 6  # ~278ms 緩衝，確保 ffmpeg rubberband 串流零斷音

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lock = threading.RLock()
        self._audio: Optional[np.ndarray] = None  # shape (N, 2) float32
        self._sr: int = 44100
        self._total_samples: int = 0
        self._audio_path: str = ""

        # 播放與 DSP 狀態
        self._is_playing: bool = False
        self._play_sample: int = 0
        self._pitch_semitones: int = 0
        self._volume: float = 0.80
        self._device_id: Optional[int] = None
        self._vocal_remove: bool = False
        self._vocal_remove_strength: float = 0.85
        self._vocal_dsp = _RealtimeVocalRemoverDSP(44100)
        self._dsp_reset_req: int = 0
        self._dsp_reset_ack: int = 0

        # 串流與執行緒世代控制（切歌／變調／跳轉時嚴格隔離舊執行緒與舊 ffmpeg）
        self._stream = None
        self._virtual_mode: bool = False
        self._virtual_anchor_time: float = 0.0
        self._virtual_anchor_sample: int = 0

        self._block_queue: "queue.Queue[Tuple[int, np.ndarray, int, bool]]" = queue.Queue(maxsize=self.QUEUE_BLOCKS)
        self._load_gen: int = 0
        self._stream_gen: int = 0
        self._active_ffmpeg: Optional[subprocess.Popen] = None

        # 由音訊 callback 設定、由 Qt 主執行緒安全派發訊號的旗標（callback 零 Qt 呼叫！）
        self._pending_eof_signal: bool = False
        self._pending_fade_signal: bool = False

        # 平滑淡出狀態
        self._fading_out: bool = False
        self._fade_samples_total: int = 0
        self._fade_samples_done: int = 0
        self._fade_virtual_end_t: float = 0.0

        # 即時 5 條平滑音頻能量
        self._spectrum_bars: List[float] = [0.10, 0.12, 0.14, 0.12, 0.10]

        self._async_decode_done.connect(self._on_async_decode_done)

        # 主執行緒輕量輪詢器（安全派發 EOF / FadeOut 訊號並回收串流）
        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self._poll_callback_flags)
        self._poll_timer.start(25)

    @property
    def is_playing(self) -> bool:
        return self._is_playing

    @property
    def duration_ms(self) -> int:
        if self._total_samples <= 0 or self._sr <= 0:
            return 0
        return int(self._total_samples * 1000 // self._sr)

    @property
    def pitch_semitones(self) -> int:
        return self._pitch_semitones

    @property
    def volume_percent(self) -> int:
        return int(round(self._volume * 100))

    @property
    def audio_path(self) -> str:
        return self._audio_path

    def has_audio(self) -> bool:
        return self._audio is not None and self._total_samples > 0

    def position_ms(self) -> int:
        """回傳目前伴奏實際播放毫秒位置"""
        if self._total_samples <= 0 or self._sr <= 0:
            return 0
        if self._virtual_mode and self._is_playing:
            now_m = time.monotonic()
            if self._fading_out and now_m >= self._fade_virtual_end_t:
                self._fading_out = False
                self._is_playing = False
                self._pending_fade_signal = True
            else:
                dt = max(0.0, now_m - self._virtual_anchor_time)
                cur = min(self._total_samples, self._virtual_anchor_sample + int(dt * self._sr))
                self._play_sample = cur
                if cur >= self._total_samples:
                    self._is_playing = False
                    self._pending_eof_signal = True
        return int(min(self._total_samples, max(0, self._play_sample)) * 1000 // self._sr)

    def get_spectrum_bars(self) -> List[float]:
        if not self._is_playing:
            return [0.12, 0.15, 0.12, 0.15, 0.12]
        if self._virtual_mode:
            t = time.monotonic() * 6.5
            return [0.28 + 0.25 * abs(np.sin(t + i * 0.9)) for i in range(5)]
        return list(self._spectrum_bars)

    def _poll_callback_flags(self) -> None:
        want_iv = 25 if (self._is_playing or self._fading_out or self._pending_fade_signal or self._pending_eof_signal) else 250
        if self._poll_timer.interval() != want_iv:
            self._poll_timer.setInterval(want_iv)
        if self._pending_fade_signal:
            self._pending_fade_signal = False
            self._stop_stream_and_producer()
            self.state_changed.emit(False)
            self.fade_out_finished.emit()
            return
        if self._pending_eof_signal:
            self._pending_eof_signal = False
            self._stop_stream_and_producer()
            self.state_changed.emit(False)
            self.playback_finished.emit()

    def load_audio_async(self, path: str, auto_play: bool = False, start_ms: int = 0) -> None:
        """背景解碼音檔，完成後回到 Qt 主執行緒安全啟動播放（支援指定起始毫秒無縫熱切換）"""
        self.stop(reset_pos=True)
        self._load_gen += 1
        gen = self._load_gen
        self._audio_path = path or ""
        safe_start = max(0, int(start_ms or 0))

        def _worker():
            try:
                audio, sr = decode_audio_to_stereo_f32(path)
                self._async_decode_done.emit(gen, True, audio, sr, "", bool(auto_play), safe_start)
            except Exception as e:
                self._async_decode_done.emit(gen, False, None, 44100, str(e), False, 0)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_async_decode_done(
        self, gen: int, ok: bool, audio, sr: int, err: str, auto_play: bool, start_ms: int = 0
    ) -> None:
        # 保證在 Qt 主執行緒執行
        if gen != self._load_gen:
            return
        if ok and audio is not None:
            self._audio = audio
            self._sr = int(sr)
            self._total_samples = int(audio.shape[0])
            target_sample = max(0, min(self._total_samples, int(start_ms * self._sr // 1000))) if start_ms > 0 else 0
            self._play_sample = target_sample
            self._virtual_anchor_sample = target_sample
            self._pending_eof_signal = False
            self._pending_fade_signal = False
            dur = self.duration_ms
            self.loaded.emit(True, dur, "")
            if auto_play:
                self.play()
        else:
            self._audio = None
            self._total_samples = 0
            self.loaded.emit(False, 0, err)

    def set_volume(self, percent: int) -> None:
        self._volume = max(0.0, min(1.0, float(percent) / 100.0))

    def set_vocal_remove(self, enabled: bool, strength_percent: Optional[int] = None) -> None:
        """即時切換零延遲 DSP 去人聲開關與強度（30% ~ 100%），播歌途中免重啟串流"""
        self._vocal_remove = bool(enabled)
        if strength_percent is not None:
            self._vocal_remove_strength = max(0.30, min(1.0, float(strength_percent) / 100.0))

    def set_pitch(self, semitones: int) -> None:
        """即時切換升降 Key（-6 ~ +6 半音），以獨立 ffmpeg rubberband 串流重啟，零崩潰零跑拍"""
        clamped = max(-6, min(6, int(semitones)))
        if clamped == self._pitch_semitones:
            return
        self._pitch_semitones = clamped
        if self._is_playing and not self._virtual_mode:
            self._restart_producer_from(self._play_sample)

    def set_output_device(self, device_id: Optional[int]) -> None:
        was_playing = self._is_playing
        cur_ms = self.position_ms()
        self.pause()
        self._device_id = device_id
        self._close_stream()
        if was_playing:
            self.seek_ms(cur_ms)
            self.play()

    def seek_ms(self, ms: int) -> None:
        if self._total_samples <= 0:
            return
        target_sample = max(0, min(self._total_samples, int(ms * self._sr // 1000)))
        self._play_sample = target_sample
        self._pending_eof_signal = False
        self._pending_fade_signal = False
        self._fading_out = False
        self._virtual_anchor_sample = target_sample
        self._virtual_anchor_time = time.monotonic()
        if self._is_playing and not self._virtual_mode:
            self._restart_producer_from(target_sample)

    def play(self) -> bool:
        """必須於 Qt 主執行緒呼叫：啟動硬體輸出並從目前樣本點開始串流"""
        if self._audio is None or self._total_samples <= 0:
            return False
        if self._play_sample >= self._total_samples:
            self._play_sample = 0

        self._stop_stream_and_producer()
        self._pending_eof_signal = False
        self._pending_fade_signal = False
        self._fading_out = False
        self._fade_samples_done = 0
        self._is_playing = True

        if not self._start_hardware_stream():
            self._virtual_mode = True
            self._virtual_anchor_sample = self._play_sample
            self._virtual_anchor_time = time.monotonic()
        else:
            self._virtual_mode = False
            self._restart_producer_from(self._play_sample)

        self.state_changed.emit(True)
        return True

    def pause(self) -> None:
        if not self._is_playing:
            return
        if self._virtual_mode:
            dt = max(0.0, time.monotonic() - self._virtual_anchor_time)
            self._play_sample = min(self._total_samples, self._virtual_anchor_sample + int(dt * self._sr))
        self._is_playing = False
        self._fading_out = False
        self._stop_stream_and_producer()
        self.state_changed.emit(False)

    def fade_out_and_stop(self, duration_ms: int = 2000) -> bool:
        if not self._is_playing:
            return False
        dur_s = max(0.25, min(6.0, float(duration_ms) / 1000.0))
        self._fading_out = True
        self._fade_samples_total = max(1, int(self._sr * dur_s))
        self._fade_samples_done = 0
        self._fade_virtual_end_t = time.monotonic() + dur_s
        return True

    def stop(self, reset_pos: bool = True) -> None:
        was_playing = self._is_playing
        self._is_playing = False
        self._fading_out = False
        self._fade_samples_done = 0
        self._pending_eof_signal = False
        self._pending_fade_signal = False
        self._stop_stream_and_producer()
        if reset_pos:
            self._play_sample = 0
            self._virtual_anchor_sample = 0
        if was_playing:
            self.state_changed.emit(False)

    def shutdown(self) -> None:
        self._poll_timer.stop()
        self.stop(reset_pos=True)
        self._audio = None
        self._total_samples = 0

    # --- 內部串流與隔離 ffmpeg rubberband 管線 ---
    def _kill_active_ffmpeg(self) -> None:
        with self._lock:
            proc = self._active_ffmpeg
            self._active_ffmpeg = None
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                if proc.stdin:
                    proc.stdin.close()
            except Exception:
                pass
            try:
                if proc.stdout:
                    proc.stdout.close()
            except Exception:
                pass
            try:
                proc.wait(timeout=0.5)
            except Exception:
                pass

    def _drain_queue(self) -> None:
        while True:
            try:
                self._block_queue.get_nowait()
            except queue.Empty:
                break

    def _stop_stream_and_producer(self) -> None:
        self._stream_gen += 1
        self._dsp_reset_req += 1
        self._kill_active_ffmpeg()
        self._close_stream()
        self._drain_queue()

    def _start_hardware_stream(self) -> bool:
        if sd is None:
            return False
        self._close_stream()
        try:
            self._stream = sd.OutputStream(
                samplerate=self._sr,
                channels=2,
                dtype="float32",
                blocksize=self.BLOCK_SIZE,
                device=self._device_id,
                callback=self._audio_callback,
            )
            self._stream.start()
            return True
        except Exception as e:
            print(f"[KaraokeAudio] 開啟音訊輸出失敗，切換至靜音計時模式: {e}")
            self._stream = None
            return False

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

    def _restart_producer_from(self, start_sample: int) -> None:
        self._stream_gen += 1
        self._dsp_reset_req += 1
        gen = self._stream_gen
        self._kill_active_ffmpeg()
        self._drain_queue()

        audio_ref = self._audio
        if audio_ref is None:
            return
        sr = self._sr
        pitch = self._pitch_semitones
        t = threading.Thread(
            target=self._producer_loop,
            args=(gen, audio_ref, sr, max(0, int(start_sample)), pitch),
            daemon=True,
        )
        t.start()

    def _put_block(self, gen: int, block: np.ndarray, end_sample: int, is_eof: bool) -> bool:
        while self._stream_gen == gen and self._is_playing:
            try:
                self._block_queue.put((gen, block, end_sample, is_eof), timeout=0.04)
                return True
            except queue.Full:
                continue
        return False

    def _producer_loop(self, gen: int, audio_ref: np.ndarray, sr: int, start_sample: int, pitch: int) -> None:
        total = int(audio_ref.shape[0])
        bs = self.BLOCK_SIZE

        # 1. 原 Key (pitch == 0)：零額外開銷直接切片輸出
        if pitch == 0:
            cur = start_sample
            while self._stream_gen == gen and self._is_playing:
                if cur >= total:
                    self._put_block(gen, np.zeros((bs, 2), dtype=np.float32), total, True)
                    return
                end = min(total, cur + bs)
                chunk = audio_ref[cur:end]
                is_eof = (end >= total)
                if chunk.shape[0] < bs:
                    padded = np.zeros((bs, 2), dtype=np.float32)
                    padded[: chunk.shape[0]] = chunk
                    out_block = padded
                else:
                    out_block = np.ascontiguousarray(chunk, dtype=np.float32)
                if not self._put_block(gen, out_block, end, is_eof):
                    return
                cur = end
                if is_eof:
                    return
            return

        # 2. 升降 Key (pitch != 0)：透過隔離 ffmpeg rubberband 子程序即時串流變調（零崩潰、音長 1:1）
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            # 找不到 ffmpeg 時安全降級回原 Key，絕不崩潰
            self._producer_loop(gen, audio_ref, sr, start_sample, 0)
            return

        ratio = 2.0 ** (float(pitch) / 12.0)
        cmd = [
            ffmpeg,
            "-v", "error",
            "-f", "f32le",
            "-ar", str(sr),
            "-ac", "2",
            "-i", "pipe:0",
            "-af", f"rubberband=pitch={ratio:.6f}:formant=preserved",
            "-f", "f32le",
            "-ar", str(sr),
            "-ac", "2",
            "pipe:1",
        ]
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
            )
        except Exception:
            self._producer_loop(gen, audio_ref, sr, start_sample, 0)
            return

        with self._lock:
            if self._stream_gen != gen:
                try:
                    proc.kill()
                except Exception:
                    pass
                return
            self._active_ffmpeg = proc

        def _feeder() -> None:
            feed_cur = start_sample
            feed_step = 4096
            try:
                while self._stream_gen == gen and self._is_playing and feed_cur < total:
                    feed_end = min(total, feed_cur + feed_step)
                    data_bytes = np.ascontiguousarray(audio_ref[feed_cur:feed_end], dtype=np.float32).tobytes()
                    proc.stdin.write(data_bytes)
                    proc.stdin.flush()
                    feed_cur = feed_end
            except Exception:
                pass
            finally:
                try:
                    if proc.stdin:
                        proc.stdin.close()
                except Exception:
                    pass

        threading.Thread(target=_feeder, daemon=True).start()

        chunk_bytes = bs * 2 * 4  # 2048 frames * 2 ch * 4 bytes (float32)
        out_sample = start_sample
        try:
            buf = bytearray()
            while self._stream_gen == gen and self._is_playing:
                need = chunk_bytes - len(buf)
                raw = proc.stdout.read(need)
                if not raw:
                    if buf:
                        n_valid = len(buf) // 8
                        arr = np.frombuffer(bytes(buf[: n_valid * 8]), dtype=np.float32).reshape(n_valid, 2)
                        padded = np.zeros((bs, 2), dtype=np.float32)
                        padded[:n_valid] = arr
                        out_sample = min(total, out_sample + n_valid)
                        self._put_block(gen, padded, total, True)
                    else:
                        self._put_block(gen, np.zeros((bs, 2), dtype=np.float32), total, True)
                    break
                buf.extend(raw)
                if len(buf) >= chunk_bytes:
                    block = np.frombuffer(bytes(buf[:chunk_bytes]), dtype=np.float32).reshape(bs, 2).copy()
                    del buf[:chunk_bytes]
                    out_sample = min(total, out_sample + bs)
                    is_eof = (out_sample >= total)
                    if not self._put_block(gen, block, out_sample, is_eof):
                        break
                    if is_eof:
                        break
        except Exception:
            pass
        finally:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                if proc.stdin:
                    proc.stdin.close()
            except Exception:
                pass
            try:
                if proc.stdout:
                    proc.stdout.close()
            except Exception:
                pass
            try:
                proc.wait(timeout=0.5)
            except Exception:
                pass
            with self._lock:
                if self._active_ffmpeg is proc:
                    self._active_ffmpeg = None

    def _audio_callback(self, outdata, frames, _time_info, _status) -> None:
        """純計算即時音訊回呼：零鎖、零 Qt 訊號、零外部 C++ 呼叫"""
        if not self._is_playing:
            outdata.fill(0.0)
            return

        cur_gen = self._stream_gen
        block = None
        end_sample = self._play_sample
        is_eof = False
        while True:
            try:
                b_gen, b_data, b_end, b_eof = self._block_queue.get_nowait()
            except queue.Empty:
                outdata.fill(0.0)
                return
            if b_gen == cur_gen:
                block, end_sample, is_eof = b_data, b_end, b_eof
                break

        if self._dsp_reset_ack != self._dsp_reset_req:
            self._vocal_dsp.configure(self._sr)
            self._vocal_dsp.reset()
            self._dsp_reset_ack = self._dsp_reset_req

        # 即時頻段自適應去人聲 DSP（關閉時零 FFT 開銷；開啟／關閉間平滑淡入淡出零爆音）
        try:
            if self._vocal_remove or self._vocal_dsp._prev_wet > 0.0:
                if self._vocal_dsp._sr != self._sr:
                    self._vocal_dsp.configure(self._sr)
                block = self._vocal_dsp.process_block(block, self._vocal_remove, self._vocal_remove_strength)
            else:
                self._vocal_dsp.process_block(block, False, self._vocal_remove_strength)
        except Exception:
            pass

        vol = self._volume
        fade_completed = False
        if self._fading_out and self._fade_samples_total > 0:
            done = self._fade_samples_done
            tot = self._fade_samples_total
            idx_arr = np.arange(done, done + frames, dtype=np.float32)
            t_norm = np.clip(idx_arr / float(tot), 0.0, 1.0)
            ramp = (0.5 * (1.0 + np.cos(np.pi * t_norm))) * vol
            self._fade_samples_done = done + frames
            if self._fade_samples_done >= tot:
                fade_completed = True
            if block.shape[0] == frames:
                outdata[:] = block * ramp[:, np.newaxis]
            else:
                n = min(frames, block.shape[0])
                outdata[:n] = block[:n] * ramp[:n, np.newaxis]
                if n < frames:
                    outdata[n:].fill(0.0)
        else:
            if block.shape[0] == frames:
                np.multiply(block, vol, out=outdata)
            else:
                n = min(frames, block.shape[0])
                outdata[:n] = block[:n] * vol
                if n < frames:
                    outdata[n:].fill(0.0)

        self._play_sample = end_sample

        if fade_completed:
            self._fading_out = False
            self._is_playing = False
            self._pending_fade_signal = True
            return

        # 輕量 5 段即時能量柱
        try:
            mono = (outdata[:, 0] + outdata[:, 1]) * 0.5
            seg = max(1, frames // 5)
            new_bars = []
            for i in range(5):
                part = mono[i * seg : (i + 1) * seg]
                rms = float(np.sqrt(np.mean(part * part) + 1e-8))
                val = min(1.0, max(0.08, rms * 3.8))
                prev = self._spectrum_bars[i]
                new_bars.append(prev * 0.55 + val * 0.45)
            self._spectrum_bars = new_bars
        except Exception:
            pass

        if is_eof:
            self._is_playing = False
            self._pending_eof_signal = True
