"""
歌回離線 AI 人聲分離引擎（UVR MDX-Net ONNX + 純 NumPy STFT/ISTFT）。
設計原則：
1. 100% 本機離線運算，完全無需外接 API、無需 PyTorch（僅用 onnxruntime + numpy + soundfile + ffmpeg）。
2. 首次使用自動下載 UVR-MDX-NET-Inst_HQ_4.onnx（約 56 MB）至 music_library/models/，後續永遠離線秒載。
3. 每首歌分離後的純伴奏自動無損快取至 music_library/instrumental/，下次開歌直接秒切零等待。
4. 嚴格執行緒隔離（QThread 背景運算＋進度回報＋隨時取消），絕不卡住直播主畫面或播放音訊。
"""
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from typing import Callable, Dict, Optional, Tuple

import numpy as np

# 獨立子程序 CLI 執行時不載入 PyQt5，徹底避免 Windows msvcp140.dll 與 onnxruntime 衝突
if __name__ != "__main__":
    from PyQt5.QtCore import QThread, pyqtSignal
else:
    QThread = object  # type: ignore
    pyqtSignal = None  # type: ignore

BASE_DIR = (
    os.path.dirname(sys.executable)
    if getattr(sys, "frozen", False)
    else os.path.dirname(os.path.abspath(__file__))
)
KARAOKE_DIR = os.path.join(BASE_DIR, "music_library")

# 延後載入 onnxruntime（直到實際執行離線 AI 人聲分離時才載入，避免啟動白佔 ~360 MB 記憶體）
ort = None
_ORT_LOAD_TRIED = False


def _ensure_ort():
    global ort, _ORT_LOAD_TRIED
    if ort is not None:
        return ort
    if not _ORT_LOAD_TRIED:
        _ORT_LOAD_TRIED = True
        try:
            import onnxruntime as _ort_mod
            ort = _ort_mod
        except Exception:
            ort = None
    return ort


def release_onnx_session() -> None:
    """關閉程式前主動釋放快取的 DirectML/ONNX Session，避免結束時 GPU 資源殘留。"""
    global _CACHED_SESSION
    with _SESSION_LOCK:
        _CACHED_SESSION = None

try:
    import soundfile as sf
except Exception:
    sf = None


KARAOKE_MODELS_DIR = os.path.join(KARAOKE_DIR, "models")
KARAOKE_INST_DIR = os.path.join(KARAOKE_DIR, "instrumental")

DEFAULT_MODEL_NAME = "UVR-MDX-NET-Inst_HQ_4.onnx"
DEFAULT_MODEL_URLS = (
    "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/UVR-MDX-NET-Inst_HQ_4.onnx",
)
MODEL_MIN_BYTES = 45_000_000

# 預設 MDX-Net Inst HQ 4 參數（載入模型時會以 UVR Hash + ONNX 張量維度自動校驗）
KNOWN_MDX_CONFIGS: Dict[str, dict] = {
    # UVR-MDX-NET-Inst_HQ_4.onnx / Inst_HQ_3.onnx 精準參數表（由 UVR5 model_data_new.json 校驗）
    "default_inst_hq_4": {
        "n_fft": 5120,
        "hop": 1024,
        "dim_f": 2560,
        "dim_t": 256,
        "compensate": 1.019,
        "primary_stem": "Instrumental",
    },
    "0f2a6bc5b49d87d64728ee40e23bceb1": {
        "n_fft": 5120,
        "hop": 1024,
        "dim_f": 2560,
        "dim_t": 256,
        "compensate": 1.019,
        "primary_stem": "Instrumental",
    },
    "cb790d0c913647ced70fc6b38f5bea1a": {
        "n_fft": 5120,
        "hop": 1024,
        "dim_f": 2560,
        "dim_t": 256,
        "compensate": 1.010,
        "primary_stem": "Instrumental",
    },
    "55657dd70583b0fedfba5f67df11d711": {
        "n_fft": 6144,
        "hop": 1024,
        "dim_f": 3072,
        "dim_t": 256,
        "compensate": 1.022,
        "primary_stem": "Instrumental",
    },
}

_SESSION_LOCK = threading.Lock()
_CACHED_SESSION: Optional[Tuple[str, object, dict]] = None  # (model_path, ort.InferenceSession, params)


def is_ai_vocal_available() -> bool:
    if ort is not None:
        return True
    try:
        return importlib.util.find_spec("onnxruntime") is not None
    except Exception:
        return False


def get_model_path() -> str:
    os.makedirs(KARAOKE_MODELS_DIR, exist_ok=True)
    return os.path.join(KARAOKE_MODELS_DIR, DEFAULT_MODEL_NAME)


def is_model_downloaded() -> bool:
    p = get_model_path()
    return os.path.exists(p) and os.path.getsize(p) >= MODEL_MIN_BYTES


def get_cached_instrumental_path(source_audio_path: str) -> str:
    """根據原始音檔路徑與大小產生穩定快取路徑，確保每首歌只需 AI 分離一次。"""
    os.makedirs(KARAOKE_INST_DIR, exist_ok=True)
    abs_p = os.path.abspath(source_audio_path or "")
    try:
        sz = os.path.getsize(abs_p) if os.path.exists(abs_p) else 0
    except OSError:
        sz = 0
    sig = hashlib.sha1(f"{abs_p}|{sz}|inst_hq4".encode("utf-8", errors="ignore")).hexdigest()[:10]
    stem = os.path.splitext(os.path.basename(abs_p))[0] or "track"
    safe_stem = re.sub(r'[\\/*?:"<>|\s]+', "_", stem).strip("_")[:48] or "track"
    return os.path.join(KARAOKE_INST_DIR, f"{safe_stem}_{sig}_inst.flac")


def find_cached_instrumental(source_audio_path: str) -> Optional[str]:
    if not source_audio_path or not os.path.exists(source_audio_path):
        return None
    cand = get_cached_instrumental_path(source_audio_path)
    if os.path.exists(cand) and os.path.getsize(cand) > 10_000:
        return cand
    wav_cand = os.path.splitext(cand)[0] + ".wav"
    if os.path.exists(wav_cand) and os.path.getsize(wav_cand) > 10_000:
        return wav_cand
    return None


def extract_vocals_16k_wav(
    source_audio_path: str,
    out_wav_path: str,
    progress_cb: Optional[Callable[[int, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> str:
    """
    透過「原曲 − AI 純伴奏 = 純人聲」取得乾淨 16 kHz 單聲道純人聲 WAV，供 Whisper 精準對拍。
    若尚未分離過純伴奏，會順便以 RTX GPU 分離並永久快取純伴奏（一舉兩得）。
    """
    inst_path = find_cached_instrumental(source_audio_path)
    if not inst_path:
        inst_path = separate_instrumental_onnx(
            source_audio_path,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
        )
    if cancel_event and cancel_event.is_set():
        raise RuntimeError("已取消純人聲提取")

    if progress_cb:
        progress_cb(98, "正在合成 16 kHz 純人聲軌供歌詞對拍...")

    mix = _decode_44k_stereo(source_audio_path)  # (2, N)
    inst = _decode_44k_stereo(inst_path)         # (2, M)
    n = min(mix.shape[1], inst.shape[1])
    vocals_stereo = mix[:, :n] - inst[:, :n]
    vocals_mono_44k = np.mean(vocals_stereo, axis=0).astype(np.float32)

    # 正規化音量讓輕聲吟唱也能清楚辨識
    peak = float(np.max(np.abs(vocals_mono_44k))) if vocals_mono_44k.size else 0.0
    if peak > 1e-4:
        vocals_mono_44k = vocals_mono_44k * (0.90 / peak)

    # 高品質降取樣 44.1 kHz -> 16 kHz（優先 ffmpeg，否則線性內插）
    os.makedirs(os.path.dirname(os.path.abspath(out_wav_path)), exist_ok=True)
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        cmd = [
            ffmpeg,
            "-v", "error",
            "-y",
            "-f", "f32le",
            "-ar", "44100",
            "-ac", "1",
            "-i", "pipe:0",
            "-ar", "16000",
            "-ac", "1",
            "-c:a", "pcm_s16le",
            out_wav_path,
        ]
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        proc = subprocess.run(
            cmd,
            input=np.ascontiguousarray(vocals_mono_44k, dtype=np.float32).tobytes(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=creationflags,
        )
        if proc.returncode == 0 and os.path.exists(out_wav_path) and os.path.getsize(out_wav_path) > 1000:
            return out_wav_path

    # Fallback: NumPy 線性重取樣 + soundfile 寫出 16 kHz WAV
    n_16k = max(1, int(round(n * 16000.0 / 44100.0)))
    x_old = np.linspace(0.0, 1.0, n, dtype=np.float64)
    x_new = np.linspace(0.0, 1.0, n_16k, dtype=np.float64)
    mono_16k = np.interp(x_new, x_old, vocals_mono_44k).astype(np.float32)
    if sf is not None:
        sf.write(out_wav_path, mono_16k, 16000, format="WAV", subtype="PCM_16")
        return out_wav_path
    raise RuntimeError("無法寫入 16 kHz 純人聲暫存檔")


def _compute_uvr_hash(model_path: str) -> str:
    with open(model_path, "rb") as f:
        size = os.path.getsize(model_path)
        tail = min(size, 10000 * 1024)
        f.seek(-tail, os.SEEK_END)
        return hashlib.md5(f.read()).hexdigest()


def download_mdx_model(
    progress_cb: Optional[Callable[[int, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> str:
    """以 12 連線並行 Range 下載器高速下載離線 AI 去人聲模型（56 MB），含即時速度回報與取消支援。"""
    target = get_model_path()
    if is_model_downloaded():
        return target

    from karaoke_ai_lrc import download_file_parallel

    urls = list(DEFAULT_MODEL_URLS)
    return download_file_parallel(
        url=urls[0],
        dst=target,
        min_bytes=MODEL_MIN_BYTES,
        est_mb=56.3,
        label="高速下載離線 AI 去人聲模型",
        progress_cb=progress_cb,
        cancel_event=cancel_event,
        workers=12,
        fallback_urls=urls[1:],
    )


def _get_onnx_session(model_path: str) -> Tuple[object, dict]:
    global _CACHED_SESSION
    _ort = _ensure_ort()
    if _ort is None:
        raise RuntimeError("系統未安裝 onnxruntime，無法執行離線 AI 人聲分離")

    with _SESSION_LOCK:
        if _CACHED_SESSION is not None and _CACHED_SESSION[0] == model_path:
            return _CACHED_SESSION[1], _CACHED_SESSION[2]

        opts = ort.SessionOptions()
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        cpu_cnt = os.cpu_count() or 4
        opts.intra_op_num_threads = max(1, min(8, cpu_cnt))
        opts.inter_op_num_threads = 1

        avail = ort.get_available_providers()
        accel_label = "CPU"
        sess = None
        if "DmlExecutionProvider" in avail:
            # DirectML 官方最佳化設定（關閉 mem_pattern 並使用 SEQUENTIAL 避免顯存碎片與停頓）
            dml_opts = ort.SessionOptions()
            dml_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            dml_opts.enable_mem_pattern = False
            dml_opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
            try:
                sess = ort.InferenceSession(
                    model_path,
                    sess_options=dml_opts,
                    providers=[("DmlExecutionProvider", {"device_id": 0}), "CPUExecutionProvider"],
                )
                accel_label = "GPU 加速"
            except Exception:
                sess = None
        elif "CUDAExecutionProvider" in avail:
            try:
                sess = ort.InferenceSession(
                    model_path,
                    sess_options=opts,
                    providers=["CUDAExecutionProvider", "CPUExecutionProvider"],
                )
                accel_label = "CUDA GPU 加速"
            except Exception:
                sess = None

        if sess is None:
            sess = ort.InferenceSession(model_path, sess_options=opts, providers=["CPUExecutionProvider"])
            accel_label = "CPU"

        inp = sess.get_inputs()[0]
        inp_shape = list(inp.shape)

        h = _compute_uvr_hash(model_path)
        params = dict(KNOWN_MDX_CONFIGS.get(h, KNOWN_MDX_CONFIGS["default_inst_hq_4"]))
        # 以模型實際張量維度為最終準則，確保絕對不發生形狀錯誤
        if len(inp_shape) == 4:
            if isinstance(inp_shape[2], int) and inp_shape[2] > 0:
                params["dim_f"] = int(inp_shape[2])
            if isinstance(inp_shape[3], int) and inp_shape[3] > 0:
                params["dim_t"] = int(inp_shape[3])
        params["input_name"] = inp.name
        params["accel_label"] = accel_label
        _CACHED_SESSION = (model_path, sess, params)
        return sess, params


def _decode_44k_stereo(path: str) -> np.ndarray:
    """將任意音檔解碼為 44,100 Hz float32 立體聲 shape=(2, N)。"""
    if not path or not os.path.exists(path):
        raise FileNotFoundError(f"找不到音檔：{path}")

    if sf is not None:
        try:
            data, sr = sf.read(path, dtype="float32", always_2d=True)
            if int(sr) == 44100 and data.shape[0] > 0:
                if data.shape[1] == 1:
                    stereo = np.repeat(data, 2, axis=1)
                else:
                    stereo = data[:, :2]
                return np.ascontiguousarray(stereo.T, dtype=np.float32)
        except Exception:
            pass

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("找不到 ffmpeg，無法重取樣至 44.1 kHz")

    cmd = [
        ffmpeg,
        "-v", "error",
        "-i", path,
        "-f", "f32le",
        "-acodec", "pcm_f32le",
        "-ac", "2",
        "-ar", "44100",
        "pipe:1",
    ]
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=creationflags)
    if proc.returncode != 0 or not proc.stdout:
        err = proc.stderr.decode("utf-8", errors="ignore").strip()
        raise RuntimeError(f"ffmpeg 音檔解碼失敗：{err or '空白輸出'}")

    raw = np.frombuffer(proc.stdout, dtype=np.float32)
    n_frames = len(raw) // 2
    if n_frames <= 0:
        raise RuntimeError("音檔沒有有效音訊資料")
    stereo = raw[: n_frames * 2].reshape(n_frames, 2)
    return np.ascontiguousarray(stereo.T, dtype=np.float32)


def _stft_mdx(wave_2xn: np.ndarray, n_fft: int, hop: int, dim_f: int, window: np.ndarray) -> np.ndarray:
    """與 PyTorch torch.stft(..., center=True, pad_mode='reflect', window=hann_periodic) 完全等價的純 NumPy 實作。"""
    pad = n_fft // 2
    padded = np.pad(wave_2xn, ((0, 0), (pad, pad)), mode="reflect")
    # sliding_window_view -> (2, num_samples - n_fft + 1, n_fft) -> stride by hop
    frames = np.lib.stride_tricks.sliding_window_view(padded, window_shape=n_fft, axis=1)[:, ::hop, :]
    windowed = frames * window[np.newaxis, np.newaxis, :]
    spec = np.fft.rfft(windowed, n=n_fft, axis=-1)[:, :, :dim_f]  # (2, T, F)
    spec = np.transpose(spec, (0, 2, 1))  # (2, F, T)
    out = np.empty((1, 4, dim_f, spec.shape[2]), dtype=np.float32)
    out[0, 0] = spec[0].real
    out[0, 1] = spec[0].imag
    out[0, 2] = spec[1].real
    out[0, 3] = spec[1].imag
    return out


def _build_istft_norm(n_fft: int, hop: int, n_frames: int, window: np.ndarray) -> np.ndarray:
    out_len = n_fft + hop * (n_frames - 1)
    w_sum = np.zeros(out_len, dtype=np.float32)
    win_sq = window * window
    for t_idx in range(n_frames):
        pos = t_idx * hop
        w_sum[pos : pos + n_fft] += win_sq
    w_sum[w_sum <= 1e-8] = 1.0
    return w_sum


def _istft_mdx(
    spec_4xfxt: np.ndarray,
    n_fft: int,
    hop: int,
    target_len: int,
    window: np.ndarray,
    w_sum_precomp: Optional[np.ndarray] = None,
) -> np.ndarray:
    """與 PyTorch torch.istft(..., center=True, window=hann_periodic) 完全等價的 COLA 重建。"""
    dim_f = spec_4xfxt.shape[1]
    n_frames = spec_4xfxt.shape[2]
    n_bins = n_fft // 2 + 1
    full_spec = np.zeros((2, n_bins, n_frames), dtype=np.complex64)
    full_spec[0, :dim_f, :] = spec_4xfxt[0] + 1j * spec_4xfxt[1]
    full_spec[1, :dim_f, :] = spec_4xfxt[2] + 1j * spec_4xfxt[3]

    # irfft 沿頻率軸還原每個時間幀 -> (2, n_fft, n_frames)
    time_frames = np.fft.irfft(full_spec, n=n_fft, axis=1).astype(np.float32)
    time_frames *= window[np.newaxis, :, np.newaxis]

    pad = n_fft // 2
    out_len = n_fft + hop * (n_frames - 1)
    y = np.zeros((2, out_len), dtype=np.float32)
    for t_idx in range(n_frames):
        pos = t_idx * hop
        y[:, pos : pos + n_fft] += time_frames[:, :, t_idx]

    w_sum = w_sum_precomp if w_sum_precomp is not None else _build_istft_norm(n_fft, hop, n_frames, window)
    y /= w_sum[np.newaxis, :]
    return y[:, pad : pad + target_len]


def separate_instrumental_onnx(
    source_audio_path: str,
    progress_cb: Optional[Callable[[int, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    force_recompute: bool = False,
) -> str:
    """
    以離線 UVR MDX-Net ONNX 模型分離出純伴奏並無損快取，回傳純伴奏檔案路徑。
    """
    if not force_recompute:
        cached = find_cached_instrumental(source_audio_path)
        if cached:
            if progress_cb:
                progress_cb(100, "已載入快取的 AI 純伴奏")
            return cached

    if not is_model_downloaded():
        def _dl_prog(pct: int, msg: str):
            if progress_cb:
                progress_cb(int(pct * 0.25), msg)

        model_path = download_mdx_model(progress_cb=_dl_prog, cancel_event=cancel_event)
    else:
        model_path = get_model_path()

    if cancel_event and cancel_event.is_set():
        raise RuntimeError("已取消 AI 人聲分離")

    if progress_cb:
        progress_cb(26, "載入離線 AI 模型與解碼音檔...")

    sess, params = _get_onnx_session(model_path)
    n_fft = int(params["n_fft"])
    hop = int(params["hop"])
    dim_f = int(params["dim_f"])
    dim_t = int(params["dim_t"])
    compensate = float(params["compensate"])
    primary_stem = str(params.get("primary_stem", "Instrumental"))
    input_name = str(params["input_name"])
    accel_label = str(params.get("accel_label", "CPU"))

    mix = _decode_44k_stereo(source_audio_path)  # (2, N)
    n_samples = int(mix.shape[1])

    # 與 UVR5 完全一致的 periodic Hann 窗與分塊無縫拼接
    window = np.hanning(n_fft + 1)[:-1].astype(np.float32)
    w_sum_precomp = _build_istft_norm(n_fft, hop, dim_t, window)
    chunk_size = hop * (dim_t - 1)
    trim = n_fft // 2
    gen_size = chunk_size - 2 * trim
    if gen_size <= 0:
        raise RuntimeError("MDX 模型分塊參數異常")

    pad_right = gen_size - (n_samples % gen_size)
    mix_padded = np.concatenate(
        [
            np.zeros((2, trim), dtype=np.float32),
            mix,
            np.zeros((2, pad_right + trim), dtype=np.float32),
        ],
        axis=1,
    )

    n_chunks = (n_samples + pad_right) // gen_size
    out_chunks = []

    for i in range(n_chunks):
        if cancel_event and cancel_event.is_set():
            raise RuntimeError("已取消 AI 人聲分離")

        start = i * gen_size
        chunk = mix_padded[:, start : start + chunk_size]
        x = _stft_mdx(chunk, n_fft, hop, dim_f, window)
        y = sess.run(None, {input_name: x})[0]  # (1, 4, dim_f, dim_t)
        tar_wave = _istft_mdx(y[0], n_fft, hop, chunk_size, window, w_sum_precomp=w_sum_precomp)
        out_chunks.append(tar_wave[:, trim : trim + gen_size])

        if progress_cb:
            pct = 28 + int(((i + 1) / max(1, n_chunks)) * 68)
            progress_cb(min(96, pct), f"AI 去人聲 [{accel_label}] ({i + 1}/{n_chunks} 段，{min(96, pct)}%)...")

    primary = np.concatenate(out_chunks, axis=1)[:, :n_samples]
    if primary_stem.lower() == "instrumental":
        inst = primary * compensate
    else:
        inst = mix - primary * compensate

    # 防破音安全正規化（僅在峰值超過 0.99 時微幅壓回）
    peak = float(np.max(np.abs(inst))) if inst.size else 0.0
    if peak > 0.99:
        inst = inst * (0.99 / peak)

    if progress_cb:
        progress_cb(97, "正在無損儲存純伴奏快取...")

    out_path = get_cached_instrumental_path(source_audio_path)
    tmp_path = out_path + ".tmp"
    stereo_out = np.ascontiguousarray(inst.T, dtype=np.float32)

    if sf is not None:
        try:
            sf.write(tmp_path, stereo_out, 44100, format="FLAC", subtype="PCM_16")
            os.replace(tmp_path, out_path)
            if progress_cb:
                progress_cb(100, "AI 純伴奏分離完成！")
            return out_path
        except Exception:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            # 退回無損 WAV
            wav_path = os.path.splitext(out_path)[0] + ".wav"
            wav_tmp = wav_path + ".tmp"
            sf.write(wav_tmp, stereo_out, 44100, format="WAV", subtype="PCM_16")
            os.replace(wav_tmp, wav_path)
            if progress_cb:
                progress_cb(100, "AI 純伴奏分離完成！")
            return wav_path

    raise RuntimeError("找不到 soundfile 套件，無法寫入純伴奏檔案")


class AIVocalSeparationWorker(QThread):
    """背景執行離線 AI 人聲分離（未打包時以隔離無 PyQt5 子程序運行，徹底零 DLL 衝突與完整釋放記憶體）。"""

    if pyqtSignal is not None:
        progress = pyqtSignal(int, str)
        finished_result = pyqtSignal(bool, str, str)  # (ok, inst_path, error_msg)

    def __init__(self, source_audio_path: str, song_id: int = 0, parent=None):
        super().__init__(parent)
        self.source_audio_path = source_audio_path
        self.song_id = int(song_id or 0)
        self._cancel_event = threading.Event()
        self._proc: Optional[subprocess.Popen] = None

    def request_cancel(self) -> None:
        self._cancel_event.set()
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass

    def _run_subprocess(self) -> None:
        script_path = os.path.abspath(__file__)
        cmd = [sys.executable, "-u", script_path, "--separate", self.source_audio_path]
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        # 移除 PyQt5\Qt5\bin，避免子程序優先載入 PyQt5 內附舊版 msvcp140.dll 影響 onnxruntime
        if "PATH" in env:
            parts = [p for p in env["PATH"].split(os.pathsep) if "pyqt5" not in p.lower()]
            env["PATH"] = os.pathsep.join(parts)
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creationflags,
            env=env,
        )
        self._proc = proc
        done_path = ""
        err_msg = ""
        try:
            if proc.stdout is not None:
                for raw_line in proc.stdout:
                    if self._cancel_event.is_set():
                        try:
                            proc.kill()
                        except Exception:
                            pass
                        self.finished_result.emit(False, "", "已取消 AI 人聲分離")
                        return
                    line = raw_line.strip()
                    if not line.startswith("{"):
                        continue
                    try:
                        ev = json.loads(line)
                    except Exception:
                        continue
                    kind = ev.get("type")
                    if kind == "progress":
                        self.progress.emit(int(ev.get("pct", 0)), str(ev.get("msg", "")))
                    elif kind == "done":
                        done_path = str(ev.get("path", ""))
                    elif kind == "error":
                        err_msg = str(ev.get("msg", ""))
            proc.wait(timeout=10)
        finally:
            self._proc = None

        if self._cancel_event.is_set():
            self.finished_result.emit(False, "", "已取消 AI 人聲分離")
            return
        if done_path and os.path.exists(done_path):
            self.finished_result.emit(True, done_path, "")
        else:
            if not err_msg and proc.stderr is not None:
                try:
                    err_msg = proc.stderr.read().strip()
                except Exception:
                    pass
            self.finished_result.emit(False, "", err_msg or "AI 人聲分離程序異常結束")

    def run(self) -> None:
        try:
            # 未打包成單檔 exe 時，一律透過隔離子程序執行（避免 PyQt5 DLL 衝突、完成後 100% 釋放記憶體）
            if not getattr(sys, "frozen", False):
                self._run_subprocess()
                return
            out_path = separate_instrumental_onnx(
                self.source_audio_path,
                progress_cb=lambda pct, msg: self.progress.emit(int(pct), str(msg)),
                cancel_event=self._cancel_event,
            )
            self.finished_result.emit(True, out_path, "")
        except Exception as e:
            self.finished_result.emit(False, "", str(e))


def _cli_main() -> int:
    if len(sys.argv) >= 3 and sys.argv[1] == "--separate":
        src = sys.argv[2]
        force = "--force" in sys.argv[3:]
        try:
            out_p = separate_instrumental_onnx(
                src,
                progress_cb=lambda pct, msg: print(
                    json.dumps({"type": "progress", "pct": int(pct), "msg": str(msg)}, ensure_ascii=False),
                    flush=True,
                ),
                force_recompute=force,
            )
            print(json.dumps({"type": "done", "path": out_p}, ensure_ascii=False), flush=True)
            return 0
        except Exception as e:
            print(json.dumps({"type": "error", "msg": str(e)}, ensure_ascii=False), flush=True)
            return 1
    return 2


if __name__ == "__main__":
    sys.exit(_cli_main())
