"""
歌回離線 AI 自動對拍與 LRC 歌詞生成引擎（UVR 純人聲前處理 ＋ faster-whisper ＋ 動態序列對齊）。
設計原則：
1. 100% 本機離線運算、免 API、免付費、免安裝 2GB+ PyTorch。
2. 先以 RTX GPU（或 CPU）從原曲提取純人聲軌（原曲 − 純伴奏），過濾鼓聲與伴奏干擾，大幅提升唱歌辨識與對拍準度。
3. 雙模式自動支援：
   - 【貼入純文字歌詞 → 強制對拍】：零錯字，將正確歌詞精準對齊至毫秒級 [mm:ss.xx -> mm:ss.xx] 起訖時間軸。
   - 【無歌詞 → AI 直接聽歌生成】：支援中／日／英／韓，逐句辨識歌詞並標註 [mm:ss.xx -> mm:ss.xx] 起訖時間軸。
4. 以無 PyQt5 隔離子程序運行，零 DLL 衝突、不卡直播 UI、可隨時一鍵取消。
"""
import difflib
import hashlib
import importlib.util
import json
import math
import os
import re
import site
import subprocess
import sys
import tempfile
import threading
import unicodedata
from typing import Callable, List, Optional, Tuple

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
WHISPER_MODELS_DIR = os.path.join(KARAOKE_DIR, "models", "whisper")
VOCALS_16K_CACHE_DIR = os.path.join(KARAOKE_DIR, "vocals_16k")
DEFAULT_WHISPER_SIZE = "small"
_CUDA_DLL_HANDLES: List[object] = []
_CUDA_DLLS_REGISTERED = False

_WHISPER_MODEL_SPECS = {
    "small": {
        "bin_repo": "rhasspy/faster-whisper-small-int8",
        "meta_repo": "Systran/faster-whisper-small",
        "min_bin_bytes": 225_000_000,
        "est_mb": 242.3,
    },
}
_WHISPER_REQUIRED_FILES = ("config.json", "tokenizer.json", "vocabulary.txt", "model.bin")

_LRC_TS_PREFIX_RE = re.compile(
    r"^(?:\[\d{1,3}:\d{2}(?:[.:]\d{1,3})?(?:\s*(?:->|→|~|～|-)\s*\d{1,3}:\d{2}(?:[.:]\d{1,3})?)?\]\s*)+"
)
_LRC_META_LINE_RE = re.compile(r"^\[(?:ti|ar|al|by|offset|length|re|ve):.*\]$", re.IGNORECASE)
_CLEAN_MATCH_RE = re.compile(r"[^\w\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+")

# 高頻歌詞繁→簡對照表（以空白分隔 2 字元組確保零錯位，讓 Whisper 簡體輸出與台灣繁體歌詞 100% 正確配對）
_TRAD_TO_SIMP_TOKENS = (
    "應应 記记 喚唤 無无 觸触 絕绝 對对 離离 軌轨 圍围 繞绕 遠远 習习 慣惯 裡里 裏里 遊游 戲戏 棄弃 時时 間间 轉转 過过 發发 著着 樣样 靜静 遺遗 "
    "愛爱 夢梦 風风 箏筝 陰阴 淺浅 還还 溫温 聲声 聽听 見见 開开 關关 飛飞 雲云 淚泪 願愿 這这 個个 們们 來来 說说 會会 讓让 給给 為为 麼么 "
    "沒没 點点 經经 動动 現现 實实 頭头 長长 問问 題题 邊边 連连 帶带 當当 終终 結结 變变 輕轻 傷伤 難难 誰谁 總总 錯错 認认 覺觉 許许 獨独 "
    "擁拥 裝装 滿满 畫画 寫写 讀读 歡欢 樂乐 氣气 雙双 臉脸 龐庞 紅红 藍蓝 綠绿 黃黄 歲岁 華华 麗丽 燦灿 爛烂 閃闪 爍烁 墜坠 飄飘 蕩荡 響响 "
    "徹彻 舊旧 憶忆 億亿 萬万 與与 從从 進进 選选 擇择 決决 確确 盡尽 雖虽 卻却 並并 僅仅 隻只 嗎吗 嘆叹 嗚呜 燈灯 燒烧 熱热 燙烫 煙烟 霧雾 "
    "電电 銀银 鐵铁 鎖锁 鑰钥 鏡镜 鐘钟 錶表 針针 線线 織织 縫缝 紙纸 頁页 書书 筆笔 詞词 詩诗 謠谣 調调 譜谱 彈弹 躍跃 趕赶 尋寻 歸归 駐驻 "
    "護护 緊紧 牽牵 捨舍 訴诉 講讲 談谈 語语 話话 曉晓 識识 學学 練练 試试 驗验 證证 瞭了 濁浊 純纯 淨净 髒脏 亂乱 雜杂 齊齐 圓圆 殘残 斷断 "
    "續续 綁绑 繫系 啟启 釋释 鬆松 強强 軟软 涼凉 乾干 濕湿 濃浓 醜丑 壞坏 虛虚 東东 體体 陽阳 灣湾 島岛 灘滩 湧涌 鳥鸟 魚鱼 樹树 葉叶 綻绽 "
    "謝谢 節节 晝昼 塵尘 國国 鄉乡 橋桥 牆墙 樓楼 閣阁 廳厅 燭烛 韻韵 圖图 緻致 視视 緒绪 懷怀 戀恋 惱恼 懼惧 驚惊 淒凄 悅悦 灑洒 脫脱 瀟潇 "
    "堅坚 韌韧 執执 奮奋 鬥斗 戰战 勝胜 敗败 輸输 贏赢 禱祷 緣缘 運运 輪轮 迴回 換换 遷迁 擺摆 盪荡 顫颤 耀耀 輝辉 絢绚 滅灭 鳴鸣 嘯啸 瘋疯 "
    "癲癫 癡痴 聰聪 穎颖 靈灵 脈脉 臟脏 髮发 絲丝 跡迹 蹤踪 軀躯 態态 舉举 顏颜 妝妆 飾饰 襪袜 傘伞 櫃柜 車车 機机 臺台 張张 箋笺 郵邮 "
    "號号 碼码 數数 冊册 輯辑 錄录 盤盘 組组 隊队 層层 級级 階阶 場场 齣出 劇剧 員员 導导 編编 創创 藝艺 術术 設设 計计 構构 築筑 製制 產产 "
    "業业 務务 勞劳 師师 課课 績绩 獎奖 勵励 譽誉 稱称 標标 誌志 幟帜 紋纹 騰腾 龍龙 鳳凤 鶴鹤 鷹鹰 鷗鸥 鴿鸽 貓猫 馬马 豬猪 雞鸡 鴨鸭 鵝鹅 "
    "鯨鲸 鯊鲨 龜龟 蟲虫 蟻蚁 螢萤 蟬蝉 櫻樱 蘭兰 蓮莲 楓枫 檸柠 蘋苹 鹽盐 鹹咸 鮮鲜 睏困 癢痒 暈晕 癒愈 醫医 藥药 劑剂 幫帮 衛卫 爭争 軍军 "
    "劍剑 槍枪 砲炮 鎧铠 後后 眾众 親亲 鄰邻 賓宾 僕仆 隸隶 賊贼 盜盗 俠侠 義义 禮礼 惡恶 罰罚 審审 獄狱 籠笼 網网 羅罗 險险 災灾 禍祸 論论 "
    "規规 準准 繩绳 權权 勢势 頻频 頂顶 彎弯 環环 塊块 團团 顆颗 疊叠 複复 單单 倆俩 兩两 貳贰 參参 陸陆 幾几 額额 價价 費费 錢钱 幣币 "
    "銅铜 鋼钢 鋁铝 錫锡 鉛铅 鑽钻 寶宝 瑪玛 磚砖 燼烬 燉炖 釀酿 滾滚 凍冻 毀毁 殞陨 隕陨 潑泼 澆浇 滲渗 潤润 漲涨 銹锈 鏽锈 蝕蚀 駁驳 "
    "親亲 彎弯 綻绽 藍蓝 飄飘 飄飘 獨独 盤盘 隱隐 約约 閃闪 爍烁 纏缠 綿绵 猶犹 豫豫 徬彷 徨徨 恍恍 惚惚 徬彷 違违 揹背 託托 禱祷 贖赎"
)
_T2S_MAP = str.maketrans({tok[0]: tok[1] for tok in _TRAD_TO_SIMP_TOKENS.split() if len(tok) == 2 and tok[0] != tok[1]})


def is_ai_lrc_available() -> bool:
    return importlib.util.find_spec("faster_whisper") is not None


def get_whisper_local_dir(model_size: str = DEFAULT_WHISPER_SIZE) -> str:
    sz = model_size if model_size in _WHISPER_MODEL_SPECS else DEFAULT_WHISPER_SIZE
    return os.path.join(WHISPER_MODELS_DIR, sz)


def is_whisper_model_downloaded(model_size: str = DEFAULT_WHISPER_SIZE) -> bool:
    sz = model_size if model_size in _WHISPER_MODEL_SPECS else DEFAULT_WHISPER_SIZE
    spec = _WHISPER_MODEL_SPECS[sz]
    d = get_whisper_local_dir(sz)
    for fn in _WHISPER_REQUIRED_FILES:
        fp = os.path.join(d, fn)
        if not os.path.exists(fp):
            return False
    return os.path.getsize(os.path.join(d, "model.bin")) >= int(spec["min_bin_bytes"])


def download_file_parallel(
    url: str,
    dst: str,
    min_bytes: int = 10,
    est_mb: float = 0.0,
    label: str = "下載檔案",
    progress_cb: Optional[Callable[[int, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    workers: int = 12,
    chunk_bytes: int = 2 * 1024 * 1024,
    fallback_urls: Optional[List[str]] = None,
) -> str:
    """
    高速 12 連線 HTTP Range 分段並行下載器（附單塊自動重試、即時 MB/s 顯示、隨時取消與單線退回）：
    實測可把跨國單線下載速度提升 2.5x ~ 10x，徹底改善下載緩慢問題。
    """
    import concurrent.futures
    import shutil
    import time as _time
    import urllib.request

    urls = [url] + list(fallback_urls or [])
    tmp = dst + ".part"
    last_err = "未知下載錯誤"

    for cur_url in urls:
        if cancel_event and cancel_event.is_set():
            raise RuntimeError(f"已取消{label}")
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass

        # 1) 探測最終 CDN 重導向位址與是否支援 206 Range 分段下載
        final_url = cur_url
        total_size = 0
        supports_range = False
        try:
            probe_req = urllib.request.Request(
                cur_url,
                headers={"User-Agent": "YTSC-Studio/1.1.0", "Range": "bytes=0-0"},
            )
            with urllib.request.urlopen(probe_req, timeout=20) as pr:
                final_url = pr.geturl()
                status = getattr(pr, "status", 200)
                cr = pr.headers.get("Content-Range") or ""
                m_cr = re.search(r"/(\d+)\s*$", cr)
                if status == 206 and m_cr:
                    total_size = int(m_cr.group(1))
                    supports_range = total_size >= 4 * 1024 * 1024
                elif pr.headers.get("Content-Length"):
                    total_size = int(pr.headers.get("Content-Length") or 0)
        except Exception as e:
            last_err = str(e)
            continue

        # 2) 多連線分段並行下載（主要高速通道）
        if supports_range and total_size > 0:
            try:
                with open(tmp, "wb") as f_init:
                    f_init.truncate(total_size)

                ranges: List[Tuple[int, int]] = []
                off = 0
                while off < total_size:
                    end = min(total_size - 1, off + chunk_bytes - 1)
                    ranges.append((off, end))
                    off = end + 1

                lock = threading.Lock()
                state = {"done": 0, "last_cb": 0.0, "t0": _time.monotonic()}
                tot_mb = total_size / (1024 * 1024)

                def _fetch_chunk(span: Tuple[int, int]) -> None:
                    s_pos, e_pos = span
                    expected_len = e_pos - s_pos + 1
                    for attempt in range(4):
                        if cancel_event and cancel_event.is_set():
                            raise RuntimeError(f"已取消{label}")
                        chunk_got = 0
                        try:
                            creq = urllib.request.Request(
                                final_url,
                                headers={
                                    "User-Agent": "YTSC-Studio/1.1.0",
                                    "Range": f"bytes={s_pos}-{e_pos}",
                                },
                            )
                            with urllib.request.urlopen(creq, timeout=25) as cresp, open(tmp, "r+b") as fout:
                                fout.seek(s_pos)
                                while True:
                                    if cancel_event and cancel_event.is_set():
                                        raise RuntimeError(f"已取消{label}")
                                    buf = cresp.read(131072)
                                    if not buf:
                                        break
                                    fout.write(buf)
                                    n_b = len(buf)
                                    chunk_got += n_b
                                    with lock:
                                        state["done"] += n_b
                                        now_m = _time.monotonic()
                                        if progress_cb and (now_m - state["last_cb"]) >= 0.25:
                                            state["last_cb"] = now_m
                                            cur_mb = state["done"] / (1024 * 1024)
                                            spd = cur_mb / max(0.1, now_m - state["t0"])
                                            pct = min(99, int(state["done"] * 100.0 / total_size))
                                            progress_cb(
                                                pct,
                                                f"{label} {cur_mb:.1f} / {tot_mb:.0f} MB ({pct}% · {spd:.1f} MB/s)...",
                                            )
                            if chunk_got == expected_len:
                                return
                            raise IOError(f"chunk incomplete {chunk_got}/{expected_len}")
                        except Exception:
                            if chunk_got > 0:
                                with lock:
                                    state["done"] = max(0, state["done"] - chunk_got)
                            if cancel_event and cancel_event.is_set():
                                raise RuntimeError(f"已取消{label}")
                            if attempt == 3:
                                raise
                            threading.Event().wait(0.6 * (attempt + 1))

                n_workers = max(2, min(int(workers), len(ranges)))
                with concurrent.futures.ThreadPoolExecutor(max_workers=n_workers) as pool:
                    futs = [pool.submit(_fetch_chunk, sp) for sp in ranges]
                    for fu in concurrent.futures.as_completed(futs):
                        fu.result()

                if os.path.exists(tmp) and os.path.getsize(tmp) >= max(min_bytes, total_size):
                    os.replace(tmp, dst)
                    return dst
                last_err = "並行下載檔案不完整"
            except Exception as e:
                last_err = str(e)
                if os.path.exists(tmp):
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
                if cancel_event and cancel_event.is_set():
                    raise RuntimeError(f"已取消{label}")

        # 3) 退回單線 curl.exe 或 urllib 串流（適用小檔或不支援 Range 的伺服器）
        curl = shutil.which("curl.exe") or shutil.which("curl")
        if curl and max(total_size, int(est_mb * 1024 * 1024)) >= 2 * 1024 * 1024:
            try:
                creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
                proc = subprocess.Popen(
                    [curl, "-L", "--fail", "--silent", "--connect-timeout", "20", "--max-time", "1200", "-o", tmp, cur_url],
                    creationflags=creationflags,
                )
                t0 = _time.monotonic()
                tot_est_mb = max(1.0, (total_size / (1024 * 1024)) if total_size > 0 else float(est_mb or 100.0))
                while proc.poll() is None:
                    if cancel_event and cancel_event.is_set():
                        proc.kill()
                        raise RuntimeError(f"已取消{label}")
                    if progress_cb and os.path.exists(tmp):
                        cur_mb = os.path.getsize(tmp) / (1024 * 1024)
                        spd = cur_mb / max(0.1, _time.monotonic() - t0)
                        pct = min(99, int(cur_mb * 100.0 / tot_est_mb))
                        progress_cb(pct, f"{label} {cur_mb:.1f} / {tot_est_mb:.0f} MB ({pct}% · {spd:.1f} MB/s)...")
                    threading.Event().wait(0.4)
                if proc.returncode == 0 and os.path.exists(tmp) and os.path.getsize(tmp) >= min_bytes:
                    os.replace(tmp, dst)
                    return dst
                last_err = f"curl 下載失敗 (code={proc.returncode})"
            except Exception as e:
                last_err = str(e)
                if cancel_event and cancel_event.is_set():
                    raise RuntimeError(f"已取消{label}")
        else:
            try:
                req = urllib.request.Request(cur_url, headers={"User-Agent": "YTSC-Studio/1.1.0"})
                with urllib.request.urlopen(req, timeout=45) as resp, open(tmp, "wb") as f:
                    while True:
                        if cancel_event and cancel_event.is_set():
                            raise RuntimeError(f"已取消{label}")
                        buf = resp.read(131072)
                        if not buf:
                            break
                        f.write(buf)
                if os.path.exists(tmp) and os.path.getsize(tmp) >= min_bytes:
                    os.replace(tmp, dst)
                    return dst
                last_err = "串流下載檔案不完整"
            except Exception as e:
                last_err = str(e)
                if cancel_event and cancel_event.is_set():
                    raise RuntimeError(f"已取消{label}")

        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass

    raise RuntimeError(f"{label}失敗：{last_err}")


def ensure_whisper_local_model(
    model_size: str = DEFAULT_WHISPER_SIZE,
    progress_cb: Optional[Callable[[int, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> str:
    """
    以 12 連線並行 Range 下載器下載離線 faster-whisper INT8 精簡模型至平坦本機資料夾，
    自動支援亞洲鏡像站備援，徹底避開單線限速與 huggingface_hub 卡頓。
    """
    sz = model_size if model_size in _WHISPER_MODEL_SPECS else DEFAULT_WHISPER_SIZE
    spec = _WHISPER_MODEL_SPECS[sz]
    target_dir = get_whisper_local_dir(sz)
    os.makedirs(target_dir, exist_ok=True)
    if is_whisper_model_downloaded(sz):
        return target_dir

    bin_repo = spec["bin_repo"]
    meta_repo = spec["meta_repo"]
    est_mb = float(spec["est_mb"])

    for fn in _WHISPER_REQUIRED_FILES:
        if cancel_event and cancel_event.is_set():
            raise RuntimeError("已取消下載 Whisper 模型")
        dst = os.path.join(target_dir, fn)
        min_sz = int(spec["min_bin_bytes"]) if fn == "model.bin" else 10
        if os.path.exists(dst) and os.path.getsize(dst) >= min_sz:
            continue
        # model.bin 取自 INT8 量化精簡版（體積直接減半）；config.json(含 alignment_heads) / tokenizer / vocab 取自 Systran 官方
        use_repo = bin_repo if fn == "model.bin" else meta_repo
        primary_url = f"https://huggingface.co/{use_repo}/resolve/main/{fn}"
        mirror_url = f"https://hf-mirror.com/{use_repo}/resolve/main/{fn}"
        download_file_parallel(
            url=primary_url,
            dst=dst,
            min_bytes=min_sz,
            est_mb=est_mb if fn == "model.bin" else 1.0,
            label=f"高速下載離線 Whisper ({sz})" if fn == "model.bin" else f"下載設定檔 ({fn})",
            progress_cb=progress_cb if fn == "model.bin" else None,
            cancel_event=cancel_event,
            workers=12,
            fallback_urls=[mirror_url],
        )

    return target_dir


def strip_lrc_timestamps_to_plain(lrc_text: str) -> str:
    """將現有 LRC 歌詞去掉時間軸與中繼標籤，轉成乾淨純文字方便使用者確認或重新對拍。"""
    out: List[str] = []
    for raw in (lrc_text or "").splitlines():
        s = raw.strip()
        if not s or _LRC_META_LINE_RE.match(s):
            continue
        cleaned = _LRC_TS_PREFIX_RE.sub("", s).strip()
        # 移除行內雙語／特效標籤（僅保留主歌詞供對拍，保留原顯示文字）
        if cleaned:
            out.append(cleaned)
    return "\n".join(out)


def _format_lrc_body(sec: float) -> str:
    safe = max(0.0, float(sec))
    total_cs = int(round(safe * 100.0))
    mins = total_cs // 6000
    secs = (total_cs % 6000) // 100
    cs = total_cs % 100
    return f"{mins:02d}:{secs:02d}.{cs:02d}"


def _format_lrc_range(start_sec: float, end_sec: float) -> str:
    s0 = max(0.0, float(start_sec))
    e0 = max(s0 + 0.30, float(end_sec))
    return f"[{_format_lrc_body(s0)} -> {_format_lrc_body(e0)}]"


def _normalize_for_align(text: str) -> str:
    """正規化中／日／英／韓字元，繁體統一轉簡體並去除標點與空白，確保與 Whisper 輸出精準匹配。"""
    s = unicodedata.normalize("NFKC", text or "").lower()
    # 移除括號內備註如 (合音) / [Chorus]
    s = re.sub(r"[\(\[（【][^\)\]）】]{0,20}[\)\]）】]", "", s)
    s = s.translate(_T2S_MAP)
    s = _CLEAN_MATCH_RE.sub("", s)
    return s


def _filter_hallucinated_words(words: List[Tuple[str, float, float]]) -> List[Tuple[str, float, float]]:
    """
    過濾 Whisper 在長音或 30 秒分塊交界處偶發的「零秒幻覺連發迴圈」（例如 0.2 秒內塞滿數十個 0.00s 重複字），
    避免把後續正常歌詞吸進幻覺時間點造成壓扁重疊。
    """
    if not words:
        return []
    # 先依開始時間穩定排序，修正分塊邊界偶發的時間倒退
    ordered = sorted(enumerate(words), key=lambda kv: (float(kv[1][1]), kv[0]))
    sorted_words = [(str(w[0]), max(0.0, float(w[1])), max(float(w[1]), float(w[2]))) for _, w in ordered]

    n = len(sorted_words)
    keep = [True] * n
    i = 0
    while i < n:
        st_i, ed_i = sorted_words[i][1], sorted_words[i][2]
        if (ed_i - st_i) <= 0.025:
            j = i
            while j < n and (sorted_words[j][2] - sorted_words[j][1]) <= 0.04 and (sorted_words[j][1] - st_i) <= 0.60:
                j += 1
            # 若 0.6 秒內連續出現 >= 5 個近零長度字詞，幾乎必然是 Whisper 解碼重複幻覺，整段剔除
            if (j - i) >= 5:
                for k in range(i, j):
                    keep[k] = False
                i = j
                continue
        i += 1

    return [w for w, ok in zip(sorted_words, keep) if ok]


def _build_asr_char_timeline(words: List[Tuple[str, float, float]]) -> Tuple[str, List[Tuple[float, float]]]:
    """將 Whisper word timestamps 濾除幻覺雜訊後展開成逐字時間表 (norm_str, [(start_s, end_s), ...])。"""
    clean_words = _filter_hallucinated_words(words)
    chars: List[str] = []
    times: List[Tuple[float, float]] = []
    for w_txt, st, ed in clean_words:
        norm = _normalize_for_align(w_txt)
        if not norm:
            continue
        s0 = max(0.0, float(st))
        e0 = max(s0 + 0.04, float(ed))
        n = len(norm)
        step = (e0 - s0) / float(n)
        for i, ch in enumerate(norm):
            chars.append(ch)
            times.append((s0 + i * step, s0 + (i + 1) * step))
    return "".join(chars), times


def _dp_global_char_align(user_str: str, asr_str: str) -> List[Optional[int]]:
    """
    全域最佳化 Needleman-Wunsch 動態規劃序列對齊（帶柔和時間順序先驗）：
    相較於 difflib 貪婪抓最長子串，DP 會最大化整首歌所有段落的總分，
    徹底解決「重複副歌時第 1 次副歌被誤抓到第 2 次副歌時間」的跳段問題。
    回傳 mapping[u_idx] = a_idx 或 None。
    """
    import numpy as np

    u_len = len(user_str)
    a_len = len(asr_str)
    mapping: List[Optional[int]] = [None] * u_len
    if u_len == 0 or a_len == 0:
        return mapping

    # 限制超大文字（防極端異常輸入記憶體爆掉）
    if u_len * a_len > 4_000_000:
        matcher = difflib.SequenceMatcher(None, user_str, asr_str, autojunk=False)
        for blk in matcher.get_matching_blocks():
            for k in range(blk.size):
                mapping[blk.a + k] = blk.b + k
        return mapping

    # 分數表：精準匹配 +3.0（附帶微量位置一致偏好，避免重複副歌誤配到後面），不匹配 -1.2，跳字 -0.9
    gap_u = -0.9
    gap_a = -0.9
    u_arr = np.fromiter((ord(c) for c in user_str), dtype=np.int32, count=u_len)
    a_arr = np.fromiter((ord(c) for c in asr_str), dtype=np.int32, count=a_len)
    a_frac = np.linspace(0.0, 1.0, a_len, dtype=np.float32)

    dp = np.zeros((u_len + 1, a_len + 1), dtype=np.float32)
    # 0=diag, 1=up (skip user char), 2=left (skip asr char)
    bt = np.zeros((u_len + 1, a_len + 1), dtype=np.uint8)
    dp[1:, 0] = np.arange(1, u_len + 1, dtype=np.float32) * gap_u
    bt[1:, 0] = 1
    dp[0, 1:] = np.arange(1, a_len + 1, dtype=np.float32) * gap_a
    bt[0, 1:] = 2

    inv_u = 1.0 / max(1.0, float(u_len - 1))
    for i in range(1, u_len + 1):
        u_ch = u_arr[i - 1]
        u_f = (i - 1) * inv_u
        eq = a_arr == u_ch
        # 向量化計算該列所有 diag / up 分數
        pos_pen = 0.22 * np.abs(a_frac - u_f)
        sub_score = np.where(eq, 3.0 - pos_pen, -1.2)
        diag_row = dp[i - 1, :-1] + sub_score
        up_row = dp[i - 1, 1:] + gap_u

        # 結合 diag 與 up，再單趟掃描 left（O(A) 極快）
        best = np.maximum(diag_row, up_row)
        dir_row = np.where(diag_row >= up_row, np.uint8(0), np.uint8(1))

        cur_row = dp[i]
        cur_bt = bt[i]
        left_val = float(cur_row[0])
        best_list = best.tolist()
        dir_list = dir_row.tolist()
        for j in range(1, a_len + 1):
            cand_left = left_val + gap_a
            b_val = best_list[j - 1]
            if cand_left > b_val:
                left_val = cand_left
                cur_row[j] = cand_left
                cur_bt[j] = 2
            else:
                left_val = b_val
                cur_row[j] = b_val
                cur_bt[j] = dir_list[j - 1]

    # 回溯最佳路徑（只保留字元真正相同的可靠錨點）
    i, j = u_len, a_len
    while i > 0 and j > 0:
        d = int(bt[i, j])
        if d == 0:
            if u_arr[i - 1] == a_arr[j - 1]:
                mapping[i - 1] = j - 1
            i -= 1
            j -= 1
        elif d == 1:
            i -= 1
        else:
            j -= 1
    return mapping


def _extract_clean_plain_lines(plain_lyrics: str) -> List[str]:
    raw_lines: List[str] = []
    for line in (plain_lyrics or "").splitlines():
        s = _LRC_TS_PREFIX_RE.sub("", line.strip()).strip()
        if not s or _LRC_META_LINE_RE.match(s):
            continue
        raw_lines.append(s)
    return raw_lines


def _compute_dp_line_anchors(
    raw_lines: List[str],
    words: List[Tuple[str, float, float]],
) -> Tuple[List[Tuple[int, int, str]], List[Optional[float]], List[Optional[float]], List[Tuple[float, float]], float]:
    """對使用者純文字歌詞執行全域 DP 對齊並回傳逐行可靠起訖錨點（未匹配行為 None）。"""
    asr_str, asr_times = _build_asr_char_timeline(words)
    line_spans: List[Tuple[int, int, str]] = []
    user_chars: List[str] = []
    for ln in raw_lines:
        norm = _normalize_for_align(ln)
        start_i = len(user_chars)
        user_chars.extend(norm)
        end_i = len(user_chars)
        line_spans.append((start_i, end_i, ln))
    user_str = "".join(user_chars)

    n_lines = len(line_spans)
    line_starts: List[Optional[float]] = [None] * n_lines
    line_ends: List[Optional[float]] = [None] * n_lines
    if not asr_times:
        return line_spans, line_starts, line_ends, asr_times, 0.28

    char_start_map: List[Optional[float]] = [None] * len(user_str)
    char_end_map: List[Optional[float]] = [None] * len(user_str)
    if user_str and asr_str:
        dp_map = _dp_global_char_align(user_str, asr_str)
        for ui, ai in enumerate(dp_map):
            if ai is not None:
                char_start_map[ui] = asr_times[ai][0]
                char_end_map[ui] = asr_times[ai][1]

    avg_sec_per_char = (asr_times[-1][1] - asr_times[0][0]) / max(1.0, float(len(user_str) or 1))
    avg_sec_per_char = max(0.10, min(0.55, avg_sec_per_char))

    # 記錄每行匹配字數比例，供後續衝突淘汰使用
    line_conf: List[float] = [0.0] * n_lines

    for idx, (s_i, e_i, _ln) in enumerate(line_spans):
        line_len = max(1, e_i - s_i)
        matched_indices = [u for u in range(s_i, e_i) if char_start_map[u] is not None]
        # 嚴格錨點門檻：長句必須滿足足夠字數與比例，杜絕「只對到 2~3 個常見字（如『你說』『大海阿』）就搶走前句位置」
        if line_len <= 3:
            min_need = 1
        elif line_len <= 6:
            min_need = max(3, int(math.ceil(line_len * 0.50)))
        else:
            min_need = max(3, int(math.ceil(line_len * 0.38)))
        if len(matched_indices) >= min_need:
            # 抗離群點聚類：避免單一常見字跨段誤配拉長該句時間範圍
            max_line_span = max(8.5, line_len * 1.15)
            cluster = matched_indices
            if (
                len(matched_indices) >= 3
                and (float(char_end_map[matched_indices[-1]]) - float(char_start_map[matched_indices[0]])) > max_line_span
            ):
                best_cluster = matched_indices[:1]
                r = 0
                for l in range(len(matched_indices)):
                    while r < len(matched_indices) and (
                        float(char_end_map[matched_indices[r]]) - float(char_start_map[matched_indices[l]]) <= max_line_span
                    ):
                        r += 1
                    if (r - l) > len(best_cluster):
                        best_cluster = matched_indices[l:r]
                if len(best_cluster) >= min_need:
                    cluster = best_cluster
                else:
                    continue

            first_u = cluster[0]
            last_u = cluster[-1]
            span_sec = float(char_end_map[last_u]) - float(char_start_map[first_u])
            # 若多字句被極端壓縮在極短時間內（殘留幻覺點），捨棄此錨點改由補救／內插
            if len(cluster) >= 4 and span_sec < max(0.32, len(cluster) * 0.06):
                continue
            lead_miss = first_u - s_i
            trail_miss = (e_i - 1) - last_u
            est_start = max(0.0, float(char_start_map[first_u]) - min(2.0, lead_miss * avg_sec_per_char * 0.72))
            est_end = float(char_end_map[last_u]) + min(1.8, trail_miss * avg_sec_per_char * 0.72)
            line_starts[idx] = est_start
            line_ends[idx] = max(est_start + 0.45, est_end)
            line_conf[idx] = len(cluster) / float(line_len)

    # 空間擠壓衝突過濾：若兩個錨點之間夾了 k 句未匹配行，但時間空檔遠不足以容納（< k * 1.1s），
    # 淘汰信心度較低的那個假錨點，交給二階段補聽重新定位，避免把中間句子硬壓扁成 0.5 秒
    changed = True
    while changed:
        changed = False
        anchored = [i for i in range(n_lines) if line_starts[i] is not None]
        for pos in range(len(anchored) - 1):
            a = anchored[pos]
            b = anchored[pos + 1]
            gap_lines = b - a - 1
            avail_gap = float(line_starts[b]) - float(line_ends[a])
            if gap_lines > 0 and avail_gap < gap_lines * 1.15:
                # 淘汰信心度較低的錨點（同分時優先淘汰後面搶位者）
                drop_idx = b if line_conf[b] <= line_conf[a] + 0.10 else a
                line_starts[drop_idx] = None
                line_ends[drop_idx] = None
                line_conf[drop_idx] = 0.0
                changed = True
                break
            elif gap_lines == 0 and float(line_starts[b]) < float(line_starts[a]) + 0.45:
                drop_idx = b if line_conf[b] <= line_conf[a] else a
                line_starts[drop_idx] = None
                line_ends[drop_idx] = None
                line_conf[drop_idx] = 0.0
                changed = True
                break

    return line_spans, line_starts, line_ends, asr_times, avg_sec_per_char


def _load_vocal_16k_and_envelope(audio_path: str, hop_sec: float = 0.05):
    """載入 16kHz 單聲道純人聲陣列與 50ms 正規化能量包絡（供二階段補救切片與起唱靜音修剪）。"""
    try:
        import numpy as np
        import soundfile as sf

        y, sr = sf.read(audio_path, dtype="float32")
        if y.ndim > 1:
            y = y.mean(axis=1)
        if sr != 16000 or len(y) < 1600:
            return None, 0, None, hop_sec
        hop = max(160, int(round(sr * hop_sec)))
        n_frames = len(y) // hop
        if n_frames < 4:
            return y, sr, None, hop_sec
        frames = y[: n_frames * hop].reshape(n_frames, hop)
        rms = np.sqrt(np.mean(frames * frames, axis=1))
        ref = float(np.percentile(rms, 95))
        if ref <= 1e-6:
            return y, sr, None, hop_sec
        rms_norm = rms / ref
        return y, sr, rms_norm, hop_sec
    except Exception:
        return None, 0, None, hop_sec


def _snap_start_past_silence(
    start_sec: float,
    end_sec: float,
    rms_norm,
    hop_sec: float,
    max_shift: float = 1.25,
) -> float:
    """若對齊出的起唱點落在純靜音空檔內（如長停頓前緣），將 start 精準前移貼齊真實開口人聲。"""
    if rms_norm is None or (end_sec - start_sec) < 0.75:
        return start_sec
    n_f = len(rms_norm)
    idx0 = max(0, min(n_f - 1, int(start_sec / hop_sec)))
    if float(rms_norm[idx0]) >= 0.10:
        return start_sec
    max_t = min(end_sec - 0.55, start_sec + max_shift)
    idx_max = max(idx0, min(n_f - 1, int(max_t / hop_sec)))
    for k in range(idx0, idx_max + 1):
        if float(rms_norm[k]) >= 0.13:
            # 保留 50ms 氣口提前量讓字幕進場更順耳
            return max(start_sec, k * hop_sec - 0.05)
    return start_sec


def _compute_vocal_boundary_features(y_voc, sr_voc: int, hop_sec: float = 0.02):
    """
    對 16kHz 純人聲軌計算 20ms 幀級聲學邊界特徵（免額外模型、全語系通用、耗時約 50ms）：
    - rms_n: 正規化音量包絡（偵測氣口凹谷與靜音釋放）
    - flux_n: 人聲頻帶 (120Hz~6000Hz) 正向對數頻譜變化量（偵測子音／換字起音尖峰）
    - timbre_n: 正規化頻譜餘弦轉折量（拉長母音期間維持低值，換字換共振峰時出現尖峰）
    """
    if y_voc is None or sr_voc != 16000:
        return None
    try:
        import numpy as np

        hop = max(160, int(round(sr_voc * hop_sec)))  # 320 samples = 20ms
        win = hop * 2                                  # 640 samples = 40ms
        if len(y_voc) < win + hop * 10:
            return None
        n_f = (len(y_voc) - win) // hop
        frames = np.lib.stride_tricks.sliding_window_view(y_voc, win)[::hop][:n_f]
        hann = np.hanning(win).astype(np.float32)
        spec = np.abs(np.fft.rfft(frames * hann, axis=1))

        # 120Hz ~ 6000Hz（40ms 視窗 bin 寬度 25Hz → bins 5..240）
        band = spec[:, 5:240]
        log_mag = np.log1p(band * 20.0).astype(np.float32)
        norms = np.linalg.norm(log_mag, axis=1, keepdims=True) + 1e-6
        unit_spec = log_mag / norms

        pos_flux = np.zeros(n_f, dtype=np.float32)
        pos_flux[1:] = np.maximum(0.0, log_mag[1:] - log_mag[:-1]).mean(axis=1)

        timbre_shift = np.zeros(n_f, dtype=np.float32)
        timbre_shift[1:] = 1.0 - np.sum(unit_spec[1:] * unit_spec[:-1], axis=1)

        rms = np.sqrt(np.mean(frames * frames, axis=1)).astype(np.float32)
        rms_ref = float(np.percentile(rms, 95))
        if rms_ref <= 1e-6:
            return None
        rms_n = rms / rms_ref
        flux_n = pos_flux / (float(np.percentile(pos_flux, 95)) + 1e-6)
        timbre_n = timbre_shift / (float(np.percentile(timbre_shift, 95)) + 1e-6)
        return {"rms": rms_n, "flux": flux_n, "timbre": timbre_n, "hop": float(hop) / float(sr_voc)}
    except Exception:
        return None


def _refine_line_boundaries_with_acoustics(
    pairs: List[Tuple[float, float, str]],
    feats: Optional[dict],
) -> List[Tuple[float, float, str]]:
    """
    利用 20ms 純人聲頻譜突變＋音色轉折＋氣口凹谷，精修每句起唱與長音收尾邊界：
    1. 若某句起唱點誤切進拉長音中段（平穩母音區），於安全窗內往前後搜尋最近的「氣口凹谷 → 頻譜／音色突變」精準換字點。
    2. 若某句結尾過早切斷仍在持續的拉長母音，平滑延展至長音實際釋放處；若結尾超入純氣口靜音則貼齊收音點。
    """
    if not feats or not pairs:
        return pairs
    rms = feats["rms"]
    flux = feats["flux"]
    timbre = feats["timbre"]
    hop = float(feats["hop"])
    n_f = len(rms)
    if n_f < 25:
        return pairs

    n = len(pairs)
    starts = [float(p[0]) for p in pairs]
    ends = [float(p[1]) for p in pairs]
    texts = [p[2] for p in pairs]

    def _to_idx(sec: float) -> int:
        return max(0, min(n_f - 1, int(round(sec / hop))))

    # 第一輪：精修每句起唱點（偵測拉長音結束後的換字／氣口起音點）
    for i in range(n):
        st = starts[i]
        ed = ends[i]
        lo_bound = (starts[i - 1] + 0.85) if i > 0 else max(0.0, st - 0.65)
        hi_bound = min(ed - 0.55, (starts[i + 1] - 0.70) if (i + 1 < n) else (ed - 0.55))
        if hi_bound <= lo_bound + 0.15:
            continue

        k0 = _to_idx(st)
        # 判斷當前 st 處是否已經是乾淨起音點（前 140ms 有低谷且當下有明顯起音尖峰）
        pre_lo = max(0, k0 - 7)
        pre_min0 = float(rms[pre_lo : k0 + 1].min())
        loc_flux0 = float(flux[max(0, k0 - 1) : min(n_f, k0 + 4)].max())
        loc_timb0 = float(timbre[max(0, k0 - 1) : min(n_f, k0 + 4)].max())
        already_clean_onset = (pre_min0 < 0.15 and loc_flux0 >= 1.15 and loc_timb0 >= 0.70)
        if already_clean_onset:
            continue

        # 狀況 A：st 落在氣口靜音中 → 往前貼齊最近真實開口點
        if float(rms[k0]) < 0.14:
            scan_hi = _to_idx(min(hi_bound, st + 1.10))
            for k in range(k0, scan_hi + 1):
                if float(rms[k]) >= 0.18 or (float(flux[k]) >= 1.15 and float(rms[min(n_f - 1, k + 2)]) >= 0.16):
                    starts[i] = max(lo_bound, min(hi_bound, k * hop - 0.04))
                    break
            continue

        # 狀況 B：僅在緊緻安全窗 [-0.35s, +0.45s] 內微調換字起音點，且嚴禁往回跨越前方的氣口靜音（避免搶到上一句尾音）
        win_lo = max(lo_bound, st - 0.35)
        win_hi = min(hi_bound, st + 0.45)
        if win_hi <= win_lo + 0.06:
            continue
        ia = max(8, _to_idx(win_lo))
        ib = min(n_f - 8, _to_idx(win_hi))
        best_score = 0.0
        best_t: Optional[float] = None
        for k in range(ia, ib + 1):
            # 若候選點在 st 之前，且兩者之間存在明顯氣口空白（< 0.14），代表候選點屬於上一句，禁止跨過
            if k < k0 and float(rms[k : k0 + 1].min()) < 0.14:
                continue
            post_peak = float(rms[k : k + 6].max())
            if post_peak < 0.28:
                continue
            fl = float(flux[k : k + 3].max())
            tb = float(timbre[k : k + 3].max())
            if fl < 1.15 or tb < 0.72:
                continue
            prev_win = rms[max(0, k - 10) : k]
            prev_min = float(prev_win.min())
            prev_early = float(rms[max(0, k - 16) : max(1, k - 5)].max())
            has_breath_valley = prev_min < 0.16
            has_legato_dip = (prev_early >= 0.30 and prev_min <= prev_early * 0.60 and fl >= 1.40 and tb >= 0.88)
            if not (has_breath_valley or has_legato_dip):
                continue

            dist_s = abs(k * hop - st)
            valley_bonus = 1.40 if has_breath_valley else 0.65
            score = valley_bonus + 0.42 * min(2.6, fl) + 0.38 * min(1.8, tb) - 1.10 * dist_s
            if score > best_score:
                best_score = score
                best_t = k * hop - 0.04

        if best_t is not None and best_score >= 1.95:
            starts[i] = max(lo_bound, min(hi_bound, best_t))

    # 第二輪：精修每句結尾點（長音實際收尾延展，並切除誤包進的氣口空白）
    for i in range(n):
        st = starts[i]
        ed = ends[i]
        next_st = starts[i + 1] if (i + 1 < n) else min(n_f * hop, ed + 2.5)
        max_ed = next_st - 0.08
        if max_ed <= st + 0.35:
            ends[i] = max(st + 0.15, next_st - 0.02)
            continue

        # 先將結尾夾在下一句起唱前
        ed = min(ed, max_ed)
        ke = _to_idx(ed)
        k_max = _to_idx(max_ed)
        k_min = _to_idx(st + 0.40)

        # 若當前結尾點仍在穩定拉長音中（高音量且還沒碰到氣口），順著母音延展到實際收音處（最多延展 2.2s）
        if float(rms[ke]) >= 0.24 and ke < k_max:
            ext_limit = min(k_max, ke + int(round(2.2 / hop)))
            k_cur = ke
            while k_cur < ext_limit:
                if float(rms[k_cur]) < 0.14:
                    break
                # 若中途遇到明顯新換字起音尖峰則停在低谷前
                if k_cur > ke + 3 and float(rms[k_cur - 2 : k_cur].min()) < 0.16 and float(flux[k_cur]) >= 1.25:
                    k_cur -= 2
                    break
                k_cur += 1
            ed = min(max_ed, max(ed, k_cur * hop))
        # 若當前結尾點落在純靜音中，往回貼齊最後實際有聲幀（保留 60ms 尾韻）
        elif float(rms[ke]) < 0.11 and ke > k_min:
            k_cur = ke
            while k_cur > k_min and float(rms[k_cur]) < 0.12:
                k_cur -= 1
            if k_cur > k_min:
                ed = max(st + 0.40, min(max_ed, k_cur * hop + 0.06))

        ends[i] = max(st + 0.30, min(max_ed, ed))

    return [(starts[i], ends[i], texts[i]) for i in range(n)]


def align_plain_lyrics_with_words(
    plain_lyrics: str,
    words: List[Tuple[str, float, float]],
    audio_duration_sec: float = 0.0,
    vocal_rms_norm=None,
    vocal_hop_sec: float = 0.05,
    vocal_boundary_feats: Optional[dict] = None,
) -> str:
    """
    核心演算法：將使用者提供的正確純文字歌詞，透過全域最佳化 DP 序列對齊（繁簡正規化 ＋ 時間順序先驗 ＋ 人聲起唱貼齊）
    精準錨定到 Whisper 純人聲詞級起訖時間軸，輸出零錯字、原生 [start -> end] 格式的 LRC。
    """
    raw_lines = _extract_clean_plain_lines(plain_lyrics)
    if not raw_lines:
        return ""

    line_spans, line_starts, line_ends, asr_times, avg_sec_per_char = _compute_dp_line_anchors(raw_lines, words)
    if not asr_times:
        dur = max(float(len(raw_lines) * 3), float(audio_duration_sec or 0.0))
        step = dur / max(1, len(raw_lines))
        return "\n".join(f"{_format_lrc_range(i * step, (i + 1) * step - 0.15)}{ln}" for i, ln in enumerate(raw_lines))

    n_lines = len(line_spans)

    # 對所有直接匹配到的錨點做起唱靜音修剪（避免把停頓或氣口空檔包進開口時間）
    if vocal_rms_norm is not None:
        for idx in range(n_lines):
            if line_starts[idx] is not None and line_ends[idx] is not None:
                line_starts[idx] = _snap_start_past_silence(
                    float(line_starts[idx]),
                    float(line_ends[idx]),
                    vocal_rms_norm,
                    vocal_hop_sec,
                )

    # 內插補齊未直接匹配的行（按字數比例分配；長空檔時靠向下一句前真實發聲區，避免蓋到前段間奏／哼唱）
    first_voc_t = asr_times[0][0]
    last_voc_t = asr_times[-1][1]

    if all(t is None for t in line_starts):
        total_len = max(1, sum(max(1, e - s) for s, e, _ in line_spans))
        cur_t = first_voc_t
        span_t = max(1.0, last_voc_t - first_voc_t)
        for idx, (s_i, e_i, _ln) in enumerate(line_spans):
            frac = max(1, e_i - s_i) / float(total_len)
            line_starts[idx] = cur_t
            cur_t += span_t * frac
            line_ends[idx] = cur_t - 0.15
    else:
        i = 0
        while i < n_lines:
            if line_starts[i] is not None:
                i += 1
                continue
            j = i
            while j < n_lines and line_starts[j] is None:
                j += 1
            prev_t = (line_ends[i - 1] + 0.20) if (i > 0 and line_ends[i - 1] is not None) else first_voc_t
            has_next = j < n_lines and line_starts[j] is not None
            next_t = (line_starts[j] - 0.20) if has_next else max(last_voc_t, prev_t + (j - i) * 2.5)
            if next_t <= prev_t + 0.3:
                next_t = prev_t + (j - i) * 1.6
            seg_chars = [max(1, line_spans[k][1] - line_spans[k][0]) for k in range(i, j)]
            seg_sum = float(sum(seg_chars))
            total_gap = next_t - prev_t
            # 防止間奏／吉他獨奏／哼唱長空檔拉長單句：限制自然長度，且若有下一句錨點則靠向下一句前緣避開前段間奏
            max_natural_span = sum(max(2.2, min(7.2, c * max(0.42, avg_sec_per_char * 1.35))) for c in seg_chars)
            eff_span = min(total_gap, max_natural_span)
            if has_next and total_gap > eff_span + 1.5:
                cur_t = next_t - eff_span
            else:
                cur_t = prev_t
            for off, k in enumerate(range(i, j)):
                dur_k = eff_span * (seg_chars[off] / seg_sum)
                st_k = cur_t
                ed_k = cur_t + max(0.45, dur_k - 0.15)
                if vocal_rms_norm is not None:
                    st_k = _snap_start_past_silence(st_k, ed_k, vocal_rms_norm, vocal_hop_sec, max_shift=1.0)
                line_starts[k] = st_k
                line_ends[k] = max(st_k + 0.45, ed_k)
                cur_t += dur_k
            i = j

    # 嚴格單調遞增校正 ＋ 數學保證絕不重疊（每句必定滿足 st < ed <= next_st - 0.08）
    final_pairs: List[Tuple[float, float, str]] = []
    prev_start = -1.0
    prev_chars = 0
    for idx, (s_i, e_i, ln) in enumerate(line_spans):
        cur_chars = max(1, e_i - s_i)
        st = float(line_starts[idx] or 0.0)
        ed = float(line_ends[idx] or (st + max(1.2, cur_chars * 0.25)))
        if prev_start >= 0.0:
            min_step = max(0.65, min(1.60, prev_chars * 0.12))
            if st < prev_start + min_step:
                st = prev_start + min_step
        min_dur = max(0.45, min(1.40, cur_chars * 0.10))
        ed = max(st + min_dur, ed)
        final_pairs.append((st, ed, ln))
        prev_start = st
        prev_chars = cur_chars

    # 20ms 純人聲頻譜突變＋氣口凹谷邊界精修（精準貼齊拉長音收尾與換字起音點）
    if vocal_boundary_feats is not None:
        final_pairs = _refine_line_boundaries_with_acoustics(final_pairs, vocal_boundary_feats)

    lrc_out: List[str] = []
    for idx, (st, ed, ln) in enumerate(final_pairs):
        if idx + 1 < len(final_pairs):
            next_st = final_pairs[idx + 1][0]
            max_ed = next_st - 0.08
            if ed > max_ed:
                ed = max(st + 0.30, max_ed)
            # 若因極端貼近導致仍可能觸及 next_st，硬夾在 next_st - 0.02 以內確保零重疊
            if ed >= next_st:
                ed = max(st + 0.10, next_st - 0.02)
        lrc_out.append(f"{_format_lrc_range(st, ed)}{ln}")
    return "\n".join(lrc_out)


def build_lrc_from_whisper_segments(segments: List[dict]) -> str:
    """無純文字歌詞時，將 Whisper 辨識結果切分為原生 [start -> end] 區間格式 LRC。"""
    lines: List[Tuple[float, float, str]] = []

    for seg in segments:
        words = seg.get("words") or []
        seg_text = (seg.get("text") or "").strip()
        if not seg_text:
            continue

        if not words:
            lines.append((float(seg.get("start", 0.0)), float(seg.get("end", 0.0)), seg_text))
            continue

        cur_txt = ""
        cur_st: Optional[float] = None
        cur_ed: float = 0.0
        for w_txt, wst, wed in words:
            piece = str(w_txt or "")
            if not piece.strip():
                continue
            gap = (float(wst) - cur_ed) if cur_st is not None else 0.0
            is_cjk = bool(re.search(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]", cur_txt + piece))
            max_len = 20 if is_cjk else 44
            if cur_st is not None and (gap >= 0.55 or len((cur_txt + piece).strip()) > max_len):
                cleaned = cur_txt.strip()
                if cleaned:
                    lines.append((cur_st, cur_ed, cleaned))
                cur_txt = piece
                cur_st = float(wst)
                cur_ed = float(wed)
            else:
                if cur_st is None:
                    cur_st = float(wst)
                cur_txt += piece
                cur_ed = max(cur_ed, float(wed))

        cleaned = cur_txt.strip()
        if cleaned and cur_st is not None:
            lines.append((cur_st, cur_ed, cleaned))

    if not lines:
        return ""

    out: List[str] = []
    for idx, (st, ed, txt) in enumerate(lines):
        if idx + 1 < len(lines):
            next_st = lines[idx + 1][0]
            if ed > next_st - 0.12:
                ed = max(st + 0.35, next_st - 0.12)
        out.append(f"{_format_lrc_range(st, ed)}{txt}")
    return "\n".join(out)


def _register_nvidia_cuda_dlls(force: bool = False) -> bool:
    """自動將本機 cuda_libs 或 pip 安裝的 nvidia-cublas-cu12 / nvidia-cudnn-cu12 DLL 目錄註冊至 Windows 搜尋路徑。"""
    global _CUDA_DLLS_REGISTERED
    if _CUDA_DLLS_REGISTERED and not force:
        return bool(_CUDA_DLL_HANDLES)
    _CUDA_DLLS_REGISTERED = True

    if os.name != "nt":
        return True

    roots: List[str] = []
    try:
        roots.extend(site.getsitepackages() or [])
    except Exception:
        pass
    try:
        u_site = site.getusersitepackages()
        if u_site:
            roots.append(u_site)
    except Exception:
        pass

    # 優先搜尋程式旁的 cuda_libs（供打包版朋友一鍵安裝 CUDA 加速包），並於打包版自動偵測本機已裝 Python 的 NVIDIA DLL
    extra_bin_dirs: List[str] = []
    local_cuda = os.path.join(BASE_DIR, "cuda_libs")
    if os.path.isdir(local_cuda):
        extra_bin_dirs.append(local_cuda)
    if getattr(sys, "frozen", False):
        import glob as _glob
        local_app = os.environ.get("LOCALAPPDATA", "")
        roam_app = os.environ.get("APPDATA", "")
        for pat in (
            os.path.join(local_app, "Programs", "Python", "Python3*", "Lib", "site-packages"),
            os.path.join(roam_app, "Python", "Python3*", "site-packages"),
            r"C:\Python3*\Lib\site-packages",
        ):
            if pat:
                roots.extend(_glob.glob(pat))

    found_bins: List[str] = []
    seen = set()
    for d in extra_bin_dirs:
        norm = os.path.normcase(os.path.abspath(d))
        if os.path.isdir(d) and norm not in seen:
            seen.add(norm)
            found_bins.append(d)
    for root in roots:
        nvidia_dir = os.path.join(root, "nvidia")
        if not os.path.isdir(nvidia_dir):
            continue
        for sub in ("cublas", "cudnn", "cuda_runtime"):
            bin_dir = os.path.join(nvidia_dir, sub, "bin")
            norm = os.path.normcase(os.path.abspath(bin_dir))
            if os.path.isdir(bin_dir) and norm not in seen:
                seen.add(norm)
                found_bins.append(bin_dir)

    if found_bins:
        cur_path = os.environ.get("PATH", "")
        add_parts = [d for d in found_bins if d.lower() not in cur_path.lower()]
        if add_parts:
            os.environ["PATH"] = os.pathsep.join(add_parts) + os.pathsep + cur_path
        if hasattr(os, "add_dll_directory"):
            for d in found_bins:
                try:
                    _CUDA_DLL_HANDLES.append(os.add_dll_directory(d))
                except OSError:
                    pass
    return bool(found_bins)


def _get_vocals_16k_cache_path(source_audio_path: str) -> str:
    """依來源音檔路徑與大小／修改時間產生 16kHz 純人聲快取路徑，二次重對拍免重複解碼。"""
    os.makedirs(VOCALS_16K_CACHE_DIR, exist_ok=True)
    abs_p = os.path.abspath(source_audio_path)
    st = os.stat(abs_p)
    sig = f"{os.path.normcase(abs_p)}|{st.st_size}|{int(st.st_mtime)}|v16k"
    h = hashlib.md5(sig.encode("utf-8", errors="ignore")).hexdigest()[:10]
    stem = re.sub(r"[^\w\-\u4e00-\u9fff]+", "_", os.path.splitext(os.path.basename(abs_p))[0])[:40] or "song"
    return os.path.join(VOCALS_16K_CACHE_DIR, f"{stem}_{h}_vocals16k.wav")


def _has_cuda12_runtime_dlls() -> bool:
    """快速確認 cublas64_12.dll 是否存在於目前 DLL 搜尋路徑，避免無 CUDA 執行環境時浪費載入時間。"""
    if os.name != "nt":
        return True
    for d in os.environ.get("PATH", "").split(os.pathsep):
        if d and os.path.isfile(os.path.join(d.strip('"'), "cublas64_12.dll")):
            return True
    return False


def is_cuda_gpu_present() -> bool:
    """偵測本機是否具備支援 CUDA 的 NVIDIA 獨立顯示卡。"""
    try:
        import ctranslate2

        return int(ctranslate2.get_cuda_device_count()) > 0
    except Exception:
        return False


def is_cuda_runtime_ready() -> bool:
    """檢查是否具備 NVIDIA GPU 且 CUDA 12 DLL（cuBLAS / cuDNN）已就緒。"""
    if not is_cuda_gpu_present():
        return False
    _register_nvidia_cuda_dlls()
    return _has_cuda12_runtime_dlls()


def install_cuda_runtime_to_local(
    progress_cb: Optional[Callable[[int, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> str:
    """
    免裝 Python／PyTorch！從 PyPI 官方下載輕量 CUDA 12 執行階段（cuBLAS + cuDNN），
    只解壓核心 .dll 至程式旁的 cuda_libs/ 並立即註冊啟用 RTX GPU 4 秒加速。
    """
    import shutil
    import urllib.request
    import zipfile

    target_dir = os.path.join(BASE_DIR, "cuda_libs")
    os.makedirs(target_dir, exist_ok=True)
    pkgs = [
        ("nvidia-cublas-cu12", "12.4.5.8", 378.5),
        ("nvidia-cudnn-cu12", "9.6.0.74", 479.5),
    ]
    curl = shutil.which("curl.exe") or shutil.which("curl")
    total_est = sum(p[2] for p in pkgs)
    done_mb = 0.0

    for idx, (pkg_name, ver, est_mb) in enumerate(pkgs):
        if cancel_event and cancel_event.is_set():
            raise RuntimeError("已取消下載 RTX GPU 加速包")
        if progress_cb:
            progress_cb(int(done_mb * 90.0 / total_est), f"正在查詢 {pkg_name} 官方下載位址...")
        meta_url = f"https://pypi.org/pypi/{pkg_name}/{ver}/json"
        req = urllib.request.Request(meta_url, headers={"User-Agent": "YTSC-Studio/1.1.0"})
        with urllib.request.urlopen(req, timeout=25) as resp:
            meta = json.loads(resp.read().decode("utf-8"))
        win_urls = [u for u in meta.get("urls", []) if "win_amd64" in u.get("filename", "")]
        if not win_urls:
            raise RuntimeError(f"找不到 {pkg_name} Windows 下載檔")
        whl_info = win_urls[0]
        whl_url = whl_info["url"]
        whl_size = int(whl_info["size"])
        tmp_whl = os.path.join(target_dir, f"{pkg_name}.whl")
        if os.path.exists(tmp_whl):
            try:
                os.remove(tmp_whl)
            except OSError:
                pass

        try:
            def _sub_cb(sub_pct: int, sub_msg: str):
                if progress_cb:
                    overall_pct = min(89, int((done_mb + est_mb * (sub_pct / 100.0)) * 90.0 / max(1.0, total_est)))
                    progress_cb(overall_pct, sub_msg)

            download_file_parallel(
                url=whl_url,
                dst=tmp_whl,
                min_bytes=int(whl_size * 0.98),
                est_mb=est_mb,
                label=f"高速下載 RTX 加速包 ({idx + 1}/2 {pkg_name})",
                progress_cb=_sub_cb,
                cancel_event=cancel_event,
                workers=12,
            )

            if progress_cb:
                progress_cb(90 + idx * 4, f"正在解壓縮 {pkg_name} 核心加速元件...")
            with zipfile.ZipFile(tmp_whl, "r") as zf:
                for member in zf.namelist():
                    low = member.lower()
                    if low.endswith(".dll") and "/bin/" in low:
                        dst_dll = os.path.join(target_dir, os.path.basename(member))
                        with zf.open(member) as src_f, open(dst_dll, "wb") as dst_f:
                            shutil.copyfileobj(src_f, dst_f, length=1024 * 1024)
            done_mb += est_mb
        finally:
            if os.path.exists(tmp_whl):
                try:
                    os.remove(tmp_whl)
                except OSError:
                    pass

    _register_nvidia_cuda_dlls(force=True)
    if not _has_cuda12_runtime_dlls():
        raise RuntimeError("解壓完成但未找到 cublas64_12.dll")
    if progress_cb:
        progress_cb(100, "RTX GPU CUDA 4 秒加速包安裝完成！現在可直接開始對拍。")
    return target_dir


class CudaRuntimeInstallWorker(QThread):
    """背景下載並安裝輕量 CUDA 12 DLL 至程式旁 cuda_libs/，讓朋友的 N 卡一鍵啟用 4 秒 AI 對拍。"""

    if pyqtSignal is not None:
        progress = pyqtSignal(int, str)
        finished_result = pyqtSignal(bool, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cancel_event = threading.Event()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        try:
            install_cuda_runtime_to_local(
                progress_cb=lambda pct, msg: self.progress.emit(int(pct), str(msg)),
                cancel_event=self._cancel_event,
            )
            self.finished_result.emit(True, "RTX GPU CUDA 加速已啟用！")
        except Exception as e:
            self.finished_result.emit(False, str(e))


def _resolve_ffmpeg_exe() -> Optional[str]:
    import shutil

    found = shutil.which("ffmpeg")
    if found:
        return found
    for root in (BASE_DIR, os.path.dirname(os.path.abspath(__file__)), os.getcwd()):
        for rel in (os.path.join("bin", "ffmpeg.exe"), "ffmpeg.exe"):
            cand = os.path.join(root, rel)
            if os.path.isfile(cand):
                return cand
    return None


def _install_lightweight_fw_audio_shim() -> None:
    """
    若打包版已瘦身移除 76MB 重複的 PyAV (av)，在匯入 faster_whisper 前注入極輕量
    faster_whisper.audio 模組（直接使用隨附 bin/ffmpeg.exe + soundfile 解碼為 16kHz float32），
    讓離線 Whisper 對拍 100% 正常運作且零功能損失。
    """
    if "faster_whisper.audio" in sys.modules:
        return
    try:
        if importlib.util.find_spec("av") is not None:
            return
    except Exception:
        pass

    import types
    import numpy as np

    mod = types.ModuleType("faster_whisper.audio")

    def decode_audio(input_file, sampling_rate: int = 16000, split_stereo: bool = False):
        sr = int(sampling_rate or 16000)
        channels = 2 if split_stereo else 1

        # 快速路徑：若已是本地 WAV/FLAC 且取樣率與聲道吻合，直接由 soundfile 讀取（零子行程）
        if isinstance(input_file, (str, os.PathLike)):
            path_str = os.fspath(input_file)
            ext = os.path.splitext(path_str)[1].lower()
            if ext in (".wav", ".flac", ".ogg"):
                try:
                    import soundfile as sf

                    info = sf.info(path_str)
                    if int(info.samplerate) == sr:
                        data, _ = sf.read(path_str, dtype="float32", always_2d=True)
                        if split_stereo:
                            if data.shape[1] >= 2:
                                return data[:, 0].copy(), data[:, 1].copy()
                            mono = data[:, 0].copy()
                            return mono, mono.copy()
                        return data.mean(axis=1).astype(np.float32) if data.shape[1] > 1 else data[:, 0].astype(np.float32)
                except Exception:
                    pass

        ffmpeg = _resolve_ffmpeg_exe()
        if not ffmpeg:
            raise RuntimeError("找不到隨附 ffmpeg.exe，無法解碼音檔供 AI 對拍使用")

        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        if isinstance(input_file, (str, os.PathLike)):
            cmd = [
                ffmpeg, "-nostdin", "-threads", "0", "-v", "error",
                "-i", os.fspath(input_file),
                "-f", "s16le", "-ac", str(channels), "-acodec", "pcm_s16le", "-ar", str(sr), "-",
            ]
            proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=creationflags)
        else:
            raw_bytes = input_file.read()
            cmd = [
                ffmpeg, "-threads", "0", "-v", "error",
                "-i", "pipe:0",
                "-f", "s16le", "-ac", str(channels), "-acodec", "pcm_s16le", "-ar", str(sr), "pipe:1",
            ]
            proc = subprocess.run(cmd, input=raw_bytes, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=creationflags)

        if proc.returncode != 0 or not proc.stdout:
            err = (proc.stderr or b"").decode("utf-8", errors="ignore").strip()
            raise RuntimeError(f"ffmpeg 解碼 AI 音訊失敗：{err or '空白輸出'}")

        audio = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
        if split_stereo:
            return audio[0::2], audio[1::2]
        return audio

    def pad_or_trim(array, length: int = 3000, *, axis: int = -1):
        if array.shape[axis] > length:
            array = array.take(indices=range(length), axis=axis)
        if array.shape[axis] < length:
            pad_widths = [(0, 0)] * array.ndim
            pad_widths[axis] = (0, length - array.shape[axis])
            array = np.pad(array, pad_widths)
        return array

    mod.decode_audio = decode_audio
    mod.pad_or_trim = pad_or_trim
    sys.modules["faster_whisper.audio"] = mod


def _load_whisper_model_fast(local_model_dir: str, force_cpu: bool = False):
    """
    優先啟用 NVIDIA RTX GPU (CUDA float16 / int8_float16)，若環境未裝 CUDA Runtime 或無獨顯則自動退回 CPU int8。
    回傳 (model, is_cuda, accel_label)。
    """
    _install_lightweight_fw_audio_shim()
    import ctranslate2
    from faster_whisper import WhisperModel

    if not force_cpu:
        _register_nvidia_cuda_dlls()
        try:
            cuda_cnt = int(ctranslate2.get_cuda_device_count()) if _has_cuda12_runtime_dlls() else 0
        except Exception:
            cuda_cnt = 0

        if cuda_cnt > 0:
            for ctype in ("int8_float16", "float16"):
                try:
                    m = WhisperModel(
                        local_model_dir,
                        device="cuda",
                        compute_type=ctype,
                        local_files_only=True,
                    )
                    return m, True, f"RTX GPU CUDA ({ctype})"
                except Exception:
                    continue

    cpu_threads = max(1, min(8, os.cpu_count() or 4))
    m = WhisperModel(
        local_model_dir,
        device="cpu",
        compute_type="int8",
        cpu_threads=cpu_threads,
        local_files_only=True,
    )
    return m, False, f"CPU int8 ({cpu_threads}T)"


def generate_ai_lrc(
    source_audio_path: str,
    plain_lyrics: str = "",
    language: str = "auto",
    model_size: str = DEFAULT_WHISPER_SIZE,
    use_vocal_isolation: bool = True,
    progress_cb: Optional[Callable[[int, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> str:
    """
    端到端離線 AI 生成 LRC（全 GPU 加速管線）：
    1. （預設啟用）透過 RTX GPU UVR MDX-Net 取得乾淨純人聲 16 kHz WAV（並快取純伴奏與 16k 純人聲）。
    2. 優先以 RTX GPU CUDA (float16) ＋ BatchedInferencePipeline 批次推理，無 CUDA 則自動退回 CPU int8。
    3. 若提供 plain_lyrics -> 全域 DP 零錯字對齊；若留空 -> 直接輸出原生 [A -> B] 辨識 LRC。
    """
    if not source_audio_path or not os.path.exists(source_audio_path):
        raise FileNotFoundError(f"找不到音檔：{source_audio_path}")

    _install_lightweight_fw_audio_shim()
    from faster_whisper import BatchedInferencePipeline
    from karaoke_ai_vocal import extract_vocals_16k_wav, find_cached_instrumental, is_ai_vocal_available

    target_audio = source_audio_path

    # 階段 1：提取乾淨純人聲（0% ~ 38%，命中 16k 快取時 0.01 秒跳過！）
    if use_vocal_isolation and is_ai_vocal_available():
        cached_voc16 = _get_vocals_16k_cache_path(source_audio_path)
        if os.path.exists(cached_voc16) and os.path.getsize(cached_voc16) > 4096:
            target_audio = cached_voc16
            if progress_cb:
                progress_cb(38, "步驟 1/2：已命中純人聲快取（0 秒跳過分離）！")
        else:
            had_inst_cache = find_cached_instrumental(source_audio_path) is not None
            if progress_cb:
                progress_cb(
                    4,
                    "步驟 1/2：已命中純伴奏快取，快速合成純人聲..." if had_inst_cache else "步驟 1/2：以 GPU 提取純人聲軌（同時快取純伴奏）...",
                )
            tmp_part = cached_voc16 + ".part"

            def _voc_cb(pct: int, msg: str):
                if progress_cb:
                    progress_cb(4 + int(pct * 0.34), f"步驟 1/2：{msg}")

            try:
                extract_vocals_16k_wav(
                    source_audio_path,
                    tmp_part,
                    progress_cb=_voc_cb,
                    cancel_event=cancel_event,
                )
                os.replace(tmp_part, cached_voc16)
                target_audio = cached_voc16
            finally:
                if os.path.exists(tmp_part):
                    try:
                        os.remove(tmp_part)
                    except OSError:
                        pass

    if cancel_event and cancel_event.is_set():
        raise RuntimeError("已取消 AI 對拍生成")

    # 階段 2：確保離線 faster-whisper 平坦本機模型就緒（38% ~ 48%）
    def _dl_cb(pct: int, msg: str):
        if progress_cb:
            progress_cb(38 + int(pct * 0.10), msg)

    local_model_dir = ensure_whisper_local_model(
        model_size=model_size,
        progress_cb=_dl_cb,
        cancel_event=cancel_event,
    )

    if cancel_event and cancel_event.is_set():
        raise RuntimeError("已取消 AI 對拍生成")

    clean_plain = strip_lrc_timestamps_to_plain(plain_lyrics)
    lang_arg = None if (not language or language == "auto") else str(language).strip()
    init_prompt = clean_plain[:180].replace("\n", " ") if clean_plain else None

    def _run_whisper_pass(force_cpu: bool):
        model, is_cuda, accel_label = _load_whisper_model_fast(local_model_dir, force_cpu=force_cpu)
        if progress_cb:
            progress_cb(48, f"步驟 2/2：以 {accel_label} 啟動批次 AI 聽歌對拍 ({model_size})...")

        pipeline = BatchedInferencePipeline(model=model)
        # 貼歌詞強制對拍模式僅需快速詞級時間錨點：beam_size=1 + temperature=0.0 速度提升 2.5~4x 且對齊精度不降
        beam_sz = 1 if clean_plain else (3 if is_cuda else 2)
        batch_sz = 16 if is_cuda else 8
        temps = 0.0 if clean_plain else [0.0, 0.2]

        seg_gen, info = pipeline.transcribe(
            target_audio,
            language=lang_arg,
            beam_size=beam_sz,
            best_of=1 if beam_sz == 1 else beam_sz,
            batch_size=batch_sz,
            chunk_length=30,
            temperature=temps,
            # 歌曲副歌常含重複詞句（如「哭吧 哭吧」「跟我走吧」），放寬壓縮率與移除 5-gram 禁止重複，避免整段副歌被 Whisper 誤刪
            repetition_penalty=1.05,
            compression_ratio_threshold=2.8,
            hallucination_silence_threshold=2.0,
            word_timestamps=True,
            vad_filter=True,
            vad_parameters={"threshold": 0.28, "min_silence_duration_ms": 450, "speech_pad_ms": 300},
            condition_on_previous_text=False,
            initial_prompt=init_prompt,
        )
        total_dur_local = max(1.0, float(getattr(info, "duration", 0.0) or 0.0))

        segs_out: List[dict] = []
        words_out: List[Tuple[str, float, float]] = []

        for seg in seg_gen:
            if cancel_event and cancel_event.is_set():
                raise RuntimeError("已取消 AI 對拍生成")
            seg_words: List[Tuple[str, float, float]] = []
            if getattr(seg, "words", None):
                for w in seg.words:
                    w_txt = str(getattr(w, "word", "") or "")
                    wst = float(getattr(w, "start", seg.start) or seg.start)
                    wed = float(getattr(w, "end", seg.end) or seg.end)
                    seg_words.append((w_txt, wst, wed))
                    words_out.append((w_txt, wst, wed))
            else:
                seg_txt = str(getattr(seg, "text", "") or "").strip()
                if seg_txt:
                    words_out.append((seg_txt, float(seg.start), float(seg.end)))

            segs_out.append(
                {
                    "start": float(seg.start),
                    "end": float(seg.end),
                    "text": str(getattr(seg, "text", "") or "").strip(),
                    "words": seg_words,
                }
            )
            if progress_cb:
                ratio = min(1.0, max(0.0, float(seg.end) / total_dur_local))
                pct = 48 + int(ratio * 46)
                progress_cb(
                    min(94, pct),
                    f"步驟 2/2：[{accel_label}] 聽歌對拍中（{int(seg.end)}s / {int(total_dur_local)}s，{min(94, pct)}%）...",
                )
        return model, segs_out, words_out, total_dur_local, accel_label

    try:
        whisper_model, collected_segments, collected_words, total_dur, used_accel = _run_whisper_pass(force_cpu=False)
    except RuntimeError as e:
        err_l = str(e).lower()
        if "已取消" in str(e):
            raise
        if any(k in err_l for k in ("cublas", "cudnn", "cuda", "out of memory", "dll")):
            if progress_cb:
                progress_cb(48, "CUDA 執行環境不完整，自動切換為 CPU 批次加速模式...")
            whisper_model, collected_segments, collected_words, total_dur, used_accel = _run_whisper_pass(force_cpu=True)
        else:
            raise

    if clean_plain:
        y_voc, sr_voc, rms_norm, hop_sec = _load_vocal_16k_and_envelope(target_audio)
        raw_lines = _extract_clean_plain_lines(clean_plain)

        # 二階段局部精準補救：針對第一輪未對到的橋段／氣音段落，直接帶入該段落正確歌詞做局部重聽，
        # 徹底避開間奏哼唱（嗚／啊）被誤抓成歌詞開口的問題！
        if raw_lines and y_voc is not None and sr_voc == 16000 and collected_words:
            _, p1_starts, p1_ends, _, _ = _compute_dp_line_anchors(raw_lines, collected_words)
            rescue_gaps: List[Tuple[int, int, float, float]] = []
            n_l = len(raw_lines)
            gi = 0
            while gi < n_l:
                if p1_starts[gi] is not None:
                    gi += 1
                    continue
                gj = gi
                while gj < n_l and p1_starts[gj] is None:
                    gj += 1
                w_st = max(0.0, (float(p1_ends[gi - 1]) - 0.30) if (gi > 0 and p1_ends[gi - 1] is not None) else 0.0)
                w_ed = min(
                    total_dur,
                    (float(p1_starts[gj]) + 0.50) if (gj < n_l and p1_starts[gj] is not None) else total_dur,
                )
                gap_span = w_ed - w_st
                # 支援長間奏＋整段主歌/副歌漏抓（最長 140 秒）：超過 32 秒時依人聲活躍區自動切分為重疊 28 秒子視窗逐段補聽
                if 2.0 <= gap_span <= 140.0:
                    rescue_gaps.append((gi, gj, w_st, w_ed))
                gi = gj

            # 最多補救 6 段漏抓區間，涵蓋長副歌與輕唱橋段
            rescue_gaps.sort(key=lambda x: (x[1] - x[0], x[3] - x[2]), reverse=True)
            rescue_gaps = rescue_gaps[:6]
            if rescue_gaps:
                if progress_cb:
                    progress_cb(95, f"正在精細補聽 {len(rescue_gaps)} 處漏抓／重複副歌區間...")
                for gi, gj, w_st, w_ed in rescue_gaps:
                    if cancel_event and cancel_event.is_set():
                        raise RuntimeError("已取消 AI 對拍生成")
                    ctx_end = min(n_l, gj + 1)
                    gap_prompt = " ".join(raw_lines[gi:ctx_end])[:220]
                    # 若區間超過 30 秒，切分為 26 秒重疊視窗（步進 22 秒）並跳過純間奏靜音窗
                    sub_windows: List[Tuple[float, float]] = []
                    if (w_ed - w_st) <= 30.0:
                        sub_windows.append((w_st, w_ed))
                    else:
                        cur_ws = w_st
                        while cur_ws < w_ed - 1.2:
                            cur_we = min(w_ed, cur_ws + 26.0)
                            # 若有能量包絡且該窗幾乎無唱聲，跳過純間奏省時又防幻覺
                            if rms_norm is not None:
                                f0 = max(0, int(cur_ws / hop_sec))
                                f1 = min(len(rms_norm), int(cur_we / hop_sec))
                                if f1 > f0 and float(rms_norm[f0:f1].max()) < 0.20:
                                    cur_ws += 22.0
                                    continue
                            sub_windows.append((cur_ws, cur_we))
                            if cur_we >= w_ed:
                                break
                            cur_ws += 22.0

                    for wi, (sw_st, sw_ed) in enumerate(sub_windows):
                        if cancel_event and cancel_event.is_set():
                            raise RuntimeError("已取消 AI 對拍生成")
                        s_idx = max(0, int(sw_st * sr_voc))
                        e_idx = min(len(y_voc), int(sw_ed * sr_voc))
                        if e_idx - s_idx < sr_voc:
                            continue
                        is_last_win = wi == (len(sub_windows) - 1)
                        keep_hi = (sw_ed + 0.1) if is_last_win else (sw_st + 22.0)
                        try:
                            r_segs, _ = whisper_model.transcribe(
                                y_voc[s_idx:e_idx],
                                language=lang_arg,
                                beam_size=3,
                                word_timestamps=True,
                                vad_filter=False,
                                repetition_penalty=1.05,
                                compression_ratio_threshold=2.8,
                                condition_on_previous_text=False,
                                initial_prompt=gap_prompt,
                            )
                            for rs in r_segs:
                                if getattr(rs, "words", None):
                                    for rw in rs.words:
                                        rw_txt = str(getattr(rw, "word", "") or "")
                                        rw_st = sw_st + float(getattr(rw, "start", rs.start) or rs.start)
                                        rw_ed = sw_st + float(getattr(rw, "end", rs.end) or rs.end)
                                        if rw_txt.strip() and sw_st - 0.1 <= rw_st < keep_hi:
                                            collected_words.append((rw_txt, rw_st, rw_ed))
                        except Exception:
                            continue

        if progress_cb:
            progress_cb(97, "正在執行全域 DP 歌詞對齊與 20ms 換字聲學邊界精修...")

        vocal_feats = _compute_vocal_boundary_features(y_voc, sr_voc) if (y_voc is not None and sr_voc == 16000) else None
        lrc_result = align_plain_lyrics_with_words(
            clean_plain,
            collected_words,
            audio_duration_sec=total_dur,
            vocal_rms_norm=rms_norm,
            vocal_hop_sec=hop_sec,
            vocal_boundary_feats=vocal_feats,
        )
    else:
        if progress_cb:
            progress_cb(96, "正在整理原生 [開始 -> 結束] LRC 時間軸...")
        lrc_result = build_lrc_from_whisper_segments(collected_segments)

    if not lrc_result.strip():
        raise RuntimeError("未能從音檔中偵測到足夠清晰的歌聲內容（請確認此音檔含有人聲，非純伴奏）")

    if progress_cb:
        progress_cb(100, f"AI 自動對拍 LRC 生成完成（{used_accel}）！")
    return lrc_result


class AILrcGenerateWorker(QThread):
    """背景隔離子程序執行離線 AI 歌詞對拍與 LRC 生成，絕不卡主畫面或衝突 DLL。"""

    if pyqtSignal is not None:
        progress = pyqtSignal(int, str)
        finished_result = pyqtSignal(bool, str, str)  # (ok, lrc_text, err_msg)

    def __init__(
        self,
        source_audio_path: str,
        plain_lyrics: str = "",
        language: str = "auto",
        model_size: str = DEFAULT_WHISPER_SIZE,
        song_id: int = 0,
        parent=None,
    ):
        super().__init__(parent)
        self.source_audio_path = source_audio_path
        self.plain_lyrics = plain_lyrics or ""
        self.language = language or "auto"
        self.model_size = model_size or DEFAULT_WHISPER_SIZE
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
        fd, payload_path = tempfile.mkstemp(prefix="ytsc_lrc_req_", suffix=".json")
        os.close(fd)
        try:
            with open(payload_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "audio_path": self.source_audio_path,
                        "plain_lyrics": self.plain_lyrics,
                        "language": self.language,
                        "model_size": self.model_size,
                    },
                    f,
                    ensure_ascii=False,
                )

            script_path = os.path.abspath(__file__)
            cmd = [sys.executable, "-u", script_path, "--generate", payload_path]
            creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            env = os.environ.copy()
            env["PYTHONIOENCODING"] = "utf-8"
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
            lrc_text = ""
            err_msg = ""
            try:
                if proc.stdout is not None:
                    for raw_line in proc.stdout:
                        if self._cancel_event.is_set():
                            try:
                                proc.kill()
                            except Exception:
                                pass
                            self.finished_result.emit(False, "", "已取消 AI 對拍生成")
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
                            lrc_text = str(ev.get("lrc", ""))
                        elif kind == "error":
                            err_msg = str(ev.get("msg", ""))
                proc.wait(timeout=10)
            finally:
                self._proc = None

            if self._cancel_event.is_set():
                self.finished_result.emit(False, "", "已取消 AI 對拍生成")
                return
            if lrc_text.strip():
                self.finished_result.emit(True, lrc_text, "")
            else:
                if not err_msg and proc.stderr is not None:
                    try:
                        err_msg = proc.stderr.read().strip()
                    except Exception:
                        pass
                self.finished_result.emit(False, "", err_msg or "AI 對拍程序異常結束")
        finally:
            if os.path.exists(payload_path):
                try:
                    os.remove(payload_path)
                except OSError:
                    pass

    def run(self) -> None:
        try:
            if not getattr(sys, "frozen", False):
                self._run_subprocess()
                return
            lrc_text = generate_ai_lrc(
                self.source_audio_path,
                plain_lyrics=self.plain_lyrics,
                language=self.language,
                model_size=self.model_size,
                progress_cb=lambda pct, msg: self.progress.emit(int(pct), str(msg)),
                cancel_event=self._cancel_event,
            )
            self.finished_result.emit(True, lrc_text, "")
        except Exception as e:
            self.finished_result.emit(False, "", str(e))


def _cli_main() -> int:
    if len(sys.argv) >= 3 and sys.argv[1] == "--generate":
        req_path = sys.argv[2]
        try:
            with open(req_path, "r", encoding="utf-8") as f:
                req = json.load(f)
            lrc = generate_ai_lrc(
                source_audio_path=str(req.get("audio_path") or ""),
                plain_lyrics=str(req.get("plain_lyrics") or ""),
                language=str(req.get("language") or "auto"),
                model_size=str(req.get("model_size") or DEFAULT_WHISPER_SIZE),
                progress_cb=lambda pct, msg: print(
                    json.dumps({"type": "progress", "pct": int(pct), "msg": str(msg)}, ensure_ascii=False),
                    flush=True,
                ),
            )
            print(json.dumps({"type": "done", "lrc": lrc}, ensure_ascii=False), flush=True)
            return 0
        except Exception as e:
            print(json.dumps({"type": "error", "msg": str(e)}, ensure_ascii=False), flush=True)
            return 1
    return 2


if __name__ == "__main__":
    sys.exit(_cli_main())
