"""
歌回控制台資料層：內建歌曲庫 (SQLite)、本場歌單紀錄、LRC 雙語歌詞解析、
YouTube 伴奏連結匯入 (yt-dlp + ffmpeg) 與多站點網頁歌詞爬蟲（Genius / Uta-Net / LRCLIB / 網易雲）。
"""
import concurrent.futures
from datetime import datetime
import difflib
import html as _html
from html.parser import HTMLParser
import json
import os
import re
import shutil
import sqlite3
import sys
import threading
import time
import unicodedata
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote

import requests
from PyQt5.QtCore import QObject, pyqtSignal

BASE_DIR = (
    os.path.dirname(sys.executable)
    if getattr(sys, "frozen", False)
    else os.path.dirname(os.path.abspath(__file__))
)

KARAOKE_DIR = os.path.join(BASE_DIR, "music_library")
KARAOKE_AUDIO_DIR = os.path.join(KARAOKE_DIR, "audio")
KARAOKE_LYRICS_DIR = os.path.join(KARAOKE_DIR, "lyrics")
KARAOKE_DB_FILE = os.path.join(KARAOKE_DIR, "karaoke.db")

DEFAULT_SONG_TAGS = ["中文", "日文", "英文", "動漫", "VOCALOID", "抒情", "輕快", "合唱"]

# ==========================================
# LRC 進階解析器（支援 A -> B 起訖時間軸、多時間戳、逐字標記清理、雙語副行配對）
# ==========================================
_LRC_RANGE_RE = re.compile(
    r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\s*(?:->|→|~|～|-)\s*(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]"
    r"|\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]\s*(?:->|→|~|～)\s*\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]"
)
_LRC_TS_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")
_INLINE_WORD_TS_RE = re.compile(r"<\d{1,3}:\d{2}(?:[.:]\d{1,3})?>")
_LRC_META_RE = re.compile(r"^\[(?:ti|ar|al|by|offset|length|re|ve):([^\]]*)\]\s*$", re.IGNORECASE)


def _ts_to_ms(mm: str, ss: str, frac: Optional[str]) -> int:
    total_ms = (int(mm) * 60 + int(ss)) * 1000
    if frac:
        if len(frac) == 1:
            total_ms += int(frac) * 100
        elif len(frac) == 2:
            total_ms += int(frac) * 10
        else:
            total_ms += int(frac[:3])
    return total_ms


def _format_ms_body(ms: int) -> str:
    ms = max(0, int(ms))
    mins = ms // 60000
    secs = (ms % 60000) // 1000
    cs = (ms % 1000) // 10
    return f"{mins:02d}:{secs:02d}.{cs:02d}"


def format_ms_to_lrc_tag(ms: int) -> str:
    return f"[{_format_ms_body(ms)}]"


def format_ms_range_tag(start_ms: int, end_ms: int = -1) -> str:
    if int(end_ms) > int(start_ms) >= 0:
        return f"[{_format_ms_body(start_ms)} -> {_format_ms_body(end_ms)}]"
    return format_ms_to_lrc_tag(start_ms)


def format_ms_clock(ms: int) -> str:
    ms = max(0, int(ms))
    total_sec = ms // 1000
    mins = total_sec // 60
    secs = total_sec % 60
    return f"{mins:02d}:{secs:02d}"


def parse_lrc(raw_text: str) -> Tuple[List[dict], bool]:
    """
    解析歌詞時間軸（原生支援 [A -> B] 起訖區間、標準單時間戳 .lrc 與純文字）。
    回傳 (lines, is_synced)：
      lines = [{"time_ms": int, "end_ms": int, "text": str, "sub_text": str}, ...]
      其中 time_ms 為開始時間 A，end_ms 為結束時間 B（-1 表示未指定結束時間）。
    """
    if not raw_text or not raw_text.strip():
        return [], False

    raw_entries: List[Tuple[int, int, str, str]] = []
    plain_lines: List[dict] = []

    for line in raw_text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if _LRC_META_RE.match(stripped):
            continue

        range_matches = list(_LRC_RANGE_RE.finditer(stripped))
        if range_matches:
            body = _LRC_RANGE_RE.sub("", stripped).strip()
            body = _LRC_TS_RE.sub("", body).strip()
            body = _INLINE_WORD_TS_RE.sub("", body).strip()
            main_txt, sub_txt = _split_bilingual_inline(body)
            for m in range_matches:
                if m.group(1) is not None:
                    s_ms = _ts_to_ms(m.group(1), m.group(2), m.group(3))
                    e_ms = _ts_to_ms(m.group(4), m.group(5), m.group(6))
                else:
                    s_ms = _ts_to_ms(m.group(7), m.group(8), m.group(9))
                    e_ms = _ts_to_ms(m.group(10), m.group(11), m.group(12))
                raw_entries.append((s_ms, e_ms if e_ms > s_ms else -1, main_txt, sub_txt))
            continue

        matches = list(_LRC_TS_RE.finditer(stripped))
        if matches:
            body = _LRC_TS_RE.sub("", stripped).strip()
            body = _INLINE_WORD_TS_RE.sub("", body).strip()
            main_txt, sub_txt = _split_bilingual_inline(body)
            for m in matches:
                t_ms = _ts_to_ms(m.group(1), m.group(2), m.group(3))
                raw_entries.append((t_ms, -1, main_txt, sub_txt))
        else:
            main_txt, sub_txt = _split_bilingual_inline(stripped)
            plain_lines.append({"time_ms": -1, "end_ms": -1, "text": main_txt, "sub_text": sub_txt})

    if not raw_entries:
        return plain_lines, False

    raw_entries.sort(key=lambda item: item[0])

    # 合併相同時間戳記（誤差 <= 80ms）的雙語主副行；舊式空白退場行自動收合為前一句的 end_ms (B)
    merged: List[dict] = []
    for t_ms, end_ms, main_txt, sub_txt in raw_entries:
        if not main_txt and not sub_txt:
            if merged and merged[-1]["text"] and merged[-1]["end_ms"] < 0 and t_ms > merged[-1]["time_ms"]:
                merged[-1]["end_ms"] = t_ms
            continue
        if (
            merged
            and abs(t_ms - merged[-1]["time_ms"]) <= 80
            and merged[-1]["text"]
            and not merged[-1]["sub_text"]
            and main_txt
            and not sub_txt
        ):
            merged[-1]["sub_text"] = main_txt
            if merged[-1]["end_ms"] < 0 and end_ms > merged[-1]["time_ms"]:
                merged[-1]["end_ms"] = end_ms
        else:
            merged.append({"time_ms": t_ms, "end_ms": end_ms, "text": main_txt, "sub_text": sub_txt})

    return merged, True


def _split_bilingual_inline(text: str) -> Tuple[str, str]:
    """支援行內雙語分隔符號 '||'（例如：夜に駆ける || 奔向夜晚）"""
    if "||" in text:
        parts = text.split("||", 1)
        return parts[0].strip(), parts[1].strip()
    return text.strip(), ""


def export_lrc(lines: List[dict]) -> str:
    """將歌詞陣列轉為 [A -> B] 起訖時間軸字串（未設結束時間 B 的句子維持 [A] 標準格式）。"""
    out = []
    for item in lines:
        t_ms = int(item.get("time_ms", -1))
        end_ms = int(item.get("end_ms", -1) or -1)
        txt = (item.get("text") or "").strip()
        sub = (item.get("sub_text") or "").strip()
        if not txt and not sub:
            continue
        if t_ms < 0:
            out.append(f"{txt} || {sub}" if sub else txt)
            continue
        tag = format_ms_range_tag(t_ms, end_ms)
        if sub:
            out.append(f"{tag}{txt}")
            out.append(f"{tag}{sub}")
        else:
            out.append(f"{tag}{txt}")
    return "\n".join(out)


def convert_lrc_to_ab_ranges(raw_text: str) -> str:
    """將一般單點 .lrc 快速補齊為每句皆含 [A -> B] 區間的格式，方便直接在編輯器微調每句起訖時間。"""
    lines, is_sync = parse_lrc(raw_text)
    if not lines or not is_sync:
        return raw_text
    n = len(lines)
    for i, item in enumerate(lines):
        t0 = int(item.get("time_ms", -1))
        if t0 < 0 or int(item.get("end_ms", -1)) > t0:
            continue
        if i + 1 < n and int(lines[i + 1].get("time_ms", -1)) > t0:
            gap = int(lines[i + 1]["time_ms"]) - t0
            item["end_ms"] = (t0 + gap) if gap <= 10000 else (t0 + 5000)
        else:
            item["end_ms"] = t0 + 4500
    return export_lrc(lines)


def parse_lrc_for_recording(raw_text: str) -> List[dict]:
    """
    打拍錄製專用解析：同時保留已標記時間軸的句子與尚未打拍的純文字句子，
    避免中途儲存後再次打拍時遺失尚未打拍的剩餘歌詞。
    """
    if not raw_text or not raw_text.strip():
        return []
    synced_lines, is_sync = parse_lrc(raw_text)
    if not is_sync:
        return [dict(x) for x in synced_lines]

    trailing_plain: List[dict] = []
    for line in raw_text.splitlines():
        stripped = line.strip()
        if not stripped or _LRC_META_RE.match(stripped):
            continue
        if _LRC_RANGE_RE.search(stripped) or _LRC_TS_RE.search(stripped):
            continue
        main_txt, sub_txt = _split_bilingual_inline(stripped)
        if main_txt or sub_txt:
            trailing_plain.append({"time_ms": -1, "end_ms": -1, "text": main_txt, "sub_text": sub_txt})
    return [dict(x) for x in synced_lines] + trailing_plain


# ==========================================
# YouTube 伴奏標題智慧解析
# ==========================================
_NOISE_TAG_KW = (
    r"off\s*vocal|karaoke|カラオケ|\bktv\b|伴奏|純音樂|纯音乐|純伴奏|纯伴奏|原key|原調|原调|"
    r"高音質|高音质|無損|无损|\bflac\b|\bhq\b|\bhd\b|\b4k\b|\b1080p\b|動態歌詞|动态歌词|歌詞|歌词|純享|纯享|"
    r"字幕|繁體|繁体|簡體|简体|繁中|中字|中日|拼音|\bpinyin\b|\blyrics?\b|\bofficial\b|music\s*video|"
    r"lyric\s*video|\baudio\b|\bmv\b|\bpv\b|\binst\.?\b|\binstrumental\b|音源|消音|去人聲|去人声|導唱|导唱|"
    r"完整版|full\s*ver\.?|主題曲|主题曲|片頭曲|片头曲|片尾曲|插曲|電視劇|电视剧|電影|电影|"
    r"動畫|动画|戲劇|戏剧|廣告曲|广告曲|\bost\b|\bcover\b|翻唱|live\s*session|the\s*first\s*take"
)
_NOISE_PATTERNS = [
    rf"(?i)【[^】]*(?:{_NOISE_TAG_KW})[^】]*】",
    rf"(?i)\[[^\]]*(?:{_NOISE_TAG_KW})[^\]]*\]",
    rf"(?i)\([^)]*(?:{_NOISE_TAG_KW})[^)]*\)",
    rf"(?i)（[^）]*(?:{_NOISE_TAG_KW})[^）]*）",
    r"(?i)\b(?:official\s+(?:music\s+video|lyric\s+video|audio|video|mv)|music\s+video|lyric\s+video|off\s*vocal|karaoke|instrumental|inst\.?|no\s*guide|guide\s*melody|original\s*key|full\s*ver\.?|hd|4k|1080p|mv|pv)\b",
    r"(?:動態歌詞版?|动态歌词版?|繁體KTV字幕|繁体KTV字幕|KTV字幕版?|純享版?|纯享版?|伴奏版?|卡拉OK版?|カラオケ|純伴奏|纯伴奏|原Key|原調|原调|高音質|高音质|無導唱|无导唱|去人聲|去人声|完整版|歌詞付|中文字幕|繁中字幕)",
]
_BAD_UPLOADER_KW = (
    "karaoke", "カラオケ", "伴奏", "off vocal", "instrumental", "歌っちゃ王",
    "ktv", "歌詞", "歌词", "lyrics", "music", "records", "唱片", "音樂", "音乐",
    "相信音樂", "滾石", "華研", "福茂", "添翼", "黑市", "索尼", "環球", "杰威爾",
    "sub", "字幕", "頻道", "频道", "channel", "studio", "tv", "vevo",
)


def _strip_song_noise(raw: str) -> str:
    """移除歌名中的 MV/KTV/歌詞/字幕/伴奏/主題曲/Hashtag 等雜訊，保留乾淨歌名文字。"""
    s = (raw or "").strip()
    if not s:
        return ""
    # 先去掉尾端 hashtag 標籤（例如 #歌詞 #KTV #初見）
    s = re.sub(r"(?:\s+#[^\s#]+)+\s*$", "", s)
    # 去掉 | 或 ｜ 後方的劇集／官方附註（例如 "｜電視劇《XXX》主題曲"）
    s = re.sub(r"\s*[|｜]\s*(?:[^|｜]*(?:主題曲|主题曲|片頭曲|片尾曲|插曲|電視劇|電影|Official|MV|歌詞|字幕|OST|LIVE)[^|｜]*)$", "", s, flags=re.I)
    for pat in _NOISE_PATTERNS:
        s = re.sub(pat, " ", s)
    s = re.sub(r"[【\[（(]\s*[】\]）)]", " ", s)
    s = re.sub(r"\s{2,}", " ", s).strip(" -/|｜・〜~")
    return s


def _clean_uploader_as_artist(uploader: str) -> str:
    up = (uploader or "").strip()
    if not up:
        return ""
    cleaned = re.sub(r"(?i)\s*(?:official\s+(?:youtube\s+)?channel|-\s*topic|vevo)\s*$", "", up).strip()
    low = cleaned.lower()
    if not cleaned or any(k in low for k in _BAD_UPLOADER_KW):
        return ""
    return cleaned


def clean_youtube_song_title(
    raw_title: str,
    uploader: str = "",
    meta_track: str = "",
    meta_artist: str = "",
) -> Tuple[str, str]:
    """
    從 YouTube 伴奏／MV 影片標題（及 yt-dlp 官方曲目中繼資料）智慧清理並拆出 (歌名, 原唱)。
    例：
      '張遠 - 嘉賓 （繁體KTV字幕）' -> ('嘉賓', '張遠')
      '告五人 Accusefive [ 在這座城市遺失了你 Where I Lost Us ] Official Music Video' -> ('在這座城市遺失了你 Where I Lost Us', '告五人 Accusefive')
      'Khalil Fong (方大同) - Special Person (特別的人) Official Music Video' -> ('Special Person (特別的人)', 'Khalil Fong (方大同)')
      '理想混蛋 Bestards【離開的一路上 Farewell】Official Music Video' -> ('離開的一路上 Farewell', '理想混蛋 Bestards')
    """
    s = _strip_song_noise(raw_title)
    title = s
    artist = ""

    # 1. 先辨識「歌手【歌名】／歌手『歌名』／歌手〈歌名〉／歌手《歌名》／歌手「歌名」／歌手 [ 歌名 ]」
    #    允許括號後方仍有未清完的副標或空白，不再被尾端 $ 擋死
    m_brk = re.match(
        r"^(.{1,48}?)\s*([【『〈《「\[])\s*([^】』〉》」\]]{1,80}?)\s*([】』〉》」\]])(?:\s+.*)?$",
        s,
    )
    _pair_ok = {("【", "】"), ("『", "』"), ("〈", "〉"), ("《", "》"), ("「", "」"), ("[", "]")}
    if m_brk and (m_brk.group(2), m_brk.group(4)) in _pair_ok:
        left = m_brk.group(1).strip(" -/|｜・")
        inner = m_brk.group(3).strip()
        if left and inner:
            title, artist = inner, left
    else:
        # 2. 「歌手 - 歌名」（國際／華語 YouTube MV 標準格式）vs 「歌名 / 歌手」（日系伴奏常見格式）
        for sep in (" - ", " — ", " – ", "－"):
            if sep in s:
                left, right = [p.strip() for p in s.split(sep, 1)]
                if left and right:
                    # 偶爾標題會寫「歌名 - 歌手」，若 right 與 uploader 高度相符則反轉
                    up_clean = _clean_uploader_as_artist(uploader)
                    if up_clean and up_clean.lower() in right.lower() and up_clean.lower() not in left.lower():
                        title, artist = left, right
                    else:
                        title, artist = right, left
                    break
        if not artist:
            for sep in (" / ", "／", "｜", " | "):
                if sep in s:
                    left, right = [p.strip() for p in s.split(sep, 1)]
                    if left and right:
                        up_clean = _clean_uploader_as_artist(uploader)
                        if up_clean and up_clean.lower() in left.lower() and up_clean.lower() not in right.lower():
                            title, artist = right, left
                        else:
                            title, artist = left, right
                        break

    title = _strip_song_noise(title)
    artist = _strip_song_noise(artist)

    # 若 yt-dlp 提供官方 YouTube Music track / artist 中繼資料，補齊缺失欄位
    mt = _strip_song_noise(meta_track)
    ma = (meta_artist or "").strip()
    if ma and "," in ma:
        ma = ma.split(",", 1)[0].strip()
    if not artist and ma:
        artist = ma
    if (not title or len(title) > 65) and mt:
        title = mt

    if not title:
        title = _strip_song_noise(raw_title) or (raw_title or "未命名歌曲").strip()
    if not artist and uploader:
        artist = _clean_uploader_as_artist(uploader)
    return title, artist


# ==========================================
# SQLite 內建歌曲庫與本場歌單資料庫
# ==========================================
class KaraokeDatabase:
    def __init__(self, db_path: str = None):
        self.db_path = db_path or KARAOKE_DB_FILE
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        os.makedirs(KARAOKE_AUDIO_DIR, exist_ok=True)
        os.makedirs(KARAOKE_LYRICS_DIR, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self.conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS songs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    artist TEXT DEFAULT '',
                    tags TEXT DEFAULT '[]',
                    audio_path TEXT DEFAULT '',
                    source_url TEXT DEFAULT '',
                    duration_ms INTEGER DEFAULT 0,
                    lrc_text TEXT DEFAULT '',
                    offset_ms INTEGER DEFAULT 0,
                    pitch_semitones INTEGER DEFAULT 0,
                    volume INTEGER DEFAULT 80,
                    play_count INTEGER DEFAULT 0,
                    last_played_at TEXT DEFAULT '',
                    created_at TEXT DEFAULT '',
                    style_preset TEXT DEFAULT ''
                );
                """
            )
            # 相容舊版資料庫自動補欄位
            cur.execute("PRAGMA table_info(songs)")
            existing_cols = {r[1] for r in cur.fetchall()}
            if "style_preset" not in existing_cols:
                cur.execute("ALTER TABLE songs ADD COLUMN style_preset TEXT DEFAULT ''")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS setlist_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    song_id INTEGER DEFAULT 0,
                    title TEXT NOT NULL,
                    artist TEXT DEFAULT '',
                    pitch_semitones INTEGER DEFAULT 0,
                    started_at TEXT NOT NULL,
                    stream_offset_sec INTEGER DEFAULT 0
                );
                """
            )
            self.conn.commit()

    def _row_to_song(self, row: sqlite3.Row) -> dict:
        d = dict(row)
        try:
            d["tags"] = json.loads(d.get("tags") or "[]")
        except Exception:
            d["tags"] = []
        raw_preset = d.get("style_preset") or ""
        if isinstance(raw_preset, str) and raw_preset.strip():
            try:
                parsed = json.loads(raw_preset)
                d["style_preset"] = parsed if isinstance(parsed, dict) else None
            except Exception:
                d["style_preset"] = None
        else:
            d["style_preset"] = None
        return d

    def find_matching_song(self, query: str) -> Optional[dict]:
        """從內建曲庫智慧比對點歌關鍵字（優先完全符合，其次歌名包含，再其次原唱／標籤包含）"""
        q = (query or "").strip().lower()
        if not q:
            return None
        songs = self.list_songs()
        # 1) 歌名完全相符
        for s in songs:
            if (s.get("title") or "").strip().lower() == q:
                return s
        # 2) 歌名包含查詢詞（或查詢詞包含歌名，如「YOASOBI 夜に駆ける」）
        for s in songs:
            t = (s.get("title") or "").strip().lower()
            if t and (q in t or (len(t) >= 2 and t in q)):
                return s
        # 3) 歌名 + 原唱合併比對
        for s in songs:
            hay = f"{s.get('title', '')} {s.get('artist', '')}".lower()
            if q in hay:
                return s
        return None

    def list_songs(self, search: str = "", tag: str = "") -> List[dict]:
        with self._lock:
            cur = self.conn.cursor()
            cur.execute("SELECT * FROM songs ORDER BY last_played_at DESC, id DESC")
            rows = [self._row_to_song(r) for r in cur.fetchall()]

        q = (search or "").strip().lower()
        t = (tag or "").strip()
        out = []
        for s in rows:
            if t and t != "全部":
                if t not in (s.get("tags") or []):
                    continue
            if q:
                hay = f"{s.get('title', '')} {s.get('artist', '')} {' '.join(s.get('tags') or [])}".lower()
                if q not in hay:
                    continue
            out.append(s)
        return out

    def get_song(self, song_id: int) -> Optional[dict]:
        with self._lock:
            cur = self.conn.cursor()
            cur.execute("SELECT * FROM songs WHERE id = ?", (int(song_id),))
            r = cur.fetchone()
            return self._row_to_song(r) if r else None

    def add_song(
        self,
        title: str,
        artist: str = "",
        tags: Optional[List[str]] = None,
        audio_path: str = "",
        source_url: str = "",
        duration_ms: int = 0,
        lrc_text: str = "",
        offset_ms: int = 0,
        pitch_semitones: int = 0,
        volume: int = 80,
    ) -> int:
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        tags_json = json.dumps(tags or [], ensure_ascii=False)
        with self._lock:
            cur = self.conn.cursor()
            cur.execute(
                """
                INSERT INTO songs (
                    title, artist, tags, audio_path, source_url, duration_ms,
                    lrc_text, offset_ms, pitch_semitones, volume, play_count,
                    last_played_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, '', ?)
                """,
                (
                    title.strip() or "未命名歌曲",
                    (artist or "").strip(),
                    tags_json,
                    (audio_path or "").replace("\\", "/"),
                    (source_url or "").strip(),
                    max(0, int(duration_ms or 0)),
                    lrc_text or "",
                    int(offset_ms or 0),
                    max(-6, min(6, int(pitch_semitones or 0))),
                    max(0, min(100, int(volume if volume is not None else 80))),
                    now_str,
                ),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def update_song(self, song_id: int, **fields) -> None:
        if not fields:
            return
        allowed = {
            "title", "artist", "tags", "audio_path", "source_url", "duration_ms",
            "lrc_text", "offset_ms", "pitch_semitones", "volume", "play_count",
            "last_played_at", "style_preset",
        }
        cols = []
        vals = []
        for k, v in fields.items():
            if k not in allowed:
                continue
            if k == "tags" and isinstance(v, list):
                v = json.dumps(v, ensure_ascii=False)
            elif k == "style_preset":
                v = json.dumps(v, ensure_ascii=False) if isinstance(v, dict) else (v or "")
            elif k == "audio_path" and isinstance(v, str):
                v = v.replace("\\", "/")
            cols.append(f"{k} = ?")
            vals.append(v)
        if not cols:
            return
        vals.append(int(song_id))
        with self._lock:
            self.conn.execute(f"UPDATE songs SET {', '.join(cols)} WHERE id = ?", vals)
            self.conn.commit()

    def delete_song(self, song_id: int, delete_cached_audio: bool = False) -> None:
        song = self.get_song(song_id)
        with self._lock:
            self.conn.execute("DELETE FROM songs WHERE id = ?", (int(song_id),))
            self.conn.commit()
        if delete_cached_audio and song:
            ap = song.get("audio_path") or ""
            try:
                if ap and os.path.abspath(ap).startswith(os.path.abspath(KARAOKE_AUDIO_DIR)) and os.path.exists(ap):
                    os.remove(ap)
            except OSError:
                pass

    def record_play(self, song_id: int) -> None:
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._lock:
            self.conn.execute(
                "UPDATE songs SET play_count = play_count + 1, last_played_at = ? WHERE id = ?",
                (now_str, int(song_id)),
            )
            self.conn.commit()

    def get_all_tags(self) -> List[str]:
        seen = set(DEFAULT_SONG_TAGS)
        ordered = list(DEFAULT_SONG_TAGS)
        with self._lock:
            cur = self.conn.cursor()
            cur.execute("SELECT tags FROM songs")
            for r in cur.fetchall():
                try:
                    for tg in json.loads(r["tags"] or "[]"):
                        if tg and tg not in seen:
                            seen.add(tg)
                            ordered.append(tg)
                except Exception:
                    pass
        return ordered

    # --- 本場歌單歷史 ---
    def add_setlist_entry(
        self,
        session_id: str,
        song_id: int,
        title: str,
        artist: str,
        pitch_semitones: int = 0,
        stream_offset_sec: int = 0,
    ) -> int:
        now_str = datetime.now().strftime("%H:%M:%S")
        with self._lock:
            cur = self.conn.cursor()
            cur.execute(
                """
                INSERT INTO setlist_history (
                    session_id, song_id, title, artist, pitch_semitones, started_at, stream_offset_sec
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    int(song_id or 0),
                    title,
                    artist or "",
                    int(pitch_semitones or 0),
                    now_str,
                    max(0, int(stream_offset_sec or 0)),
                ),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def get_session_setlist(self, session_id: str) -> List[dict]:
        with self._lock:
            cur = self.conn.cursor()
            cur.execute(
                "SELECT * FROM setlist_history WHERE session_id = ? ORDER BY id ASC",
                (session_id,),
            )
            return [dict(r) for r in cur.fetchall()]

    def delete_setlist_entry(self, entry_id: int) -> None:
        with self._lock:
            self.conn.execute("DELETE FROM setlist_history WHERE id = ?", (int(entry_id),))
            self.conn.commit()

    def clear_session_setlist(self, session_id: str) -> None:
        with self._lock:
            self.conn.execute("DELETE FROM setlist_history WHERE session_id = ?", (session_id,))
            self.conn.commit()

    def close(self) -> None:
        with self._lock:
            try:
                self.conn.commit()
            except Exception:
                pass
            try:
                self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except Exception:
                pass
            try:
                self.conn.close()
            except Exception:
                pass


def format_youtube_setlist_timestamps(entries: List[dict]) -> str:
    """產出可直接貼在 YouTube 留檔留言區的歌單時間軸"""
    if not entries:
        return ""
    lines = ["本場歌單 Setlist："]
    for i, e in enumerate(entries, 1):
        sec = max(0, int(e.get("stream_offset_sec", 0)))
        h, rem = divmod(sec, 3600)
        m, s = divmod(rem, 60)
        ts = f"{h:d}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"
        title = e.get("title", "未命名")
        artist = (e.get("artist") or "").strip()
        key_val = int(e.get("pitch_semitones", 0) or 0)
        key_str = f" ({key_val:+d} Key)" if key_val != 0 else ""
        if artist:
            lines.append(f"{ts}  {i:02d}. {title} - {artist}{key_str}")
        else:
            lines.append(f"{ts}  {i:02d}. {title}{key_str}")
    return "\n".join(lines)


def format_songbook_text(
    songs: List[dict],
    title: str = "歌回可點歌單",
    subtitle: str = "",
    cmd_prefix: str = "!點歌",
    group_by_tag: bool = True,
    include_artist: bool = True,
) -> str:
    """產出可直接貼於 YouTube 資訊欄、Discord 或社群的可點歌單純文字。"""
    if not songs:
        return ""
    hdr_title = (title or "歌回可點歌單").strip()
    cmd = (cmd_prefix or "!點歌").strip()
    lines: List[str] = [f"♪ {hdr_title}（共 {len(songs)} 首）"]
    if subtitle and subtitle.strip():
        lines.append(subtitle.strip())
    if cmd:
        lines.append(f"點歌方式：聊天室輸入「{cmd} 歌名」")
    lines.append("")

    def _fmt_song(s: dict) -> str:
        t = (s.get("title") or "未命名").strip()
        a = (s.get("artist") or "").strip()
        return f"• {t} — {a}" if (include_artist and a) else f"• {t}"

    if not group_by_tag:
        for s in songs:
            lines.append(_fmt_song(s))
        return "\n".join(lines).strip()

    grouped: Dict[str, List[dict]] = {}
    tag_order: List[str] = []
    for s in songs:
        stags = [str(x).strip() for x in (s.get("tags") or []) if str(x).strip()]
        primary = stags[0] if stags else "其他"
        if primary not in grouped:
            grouped[primary] = []
            tag_order.append(primary)
        grouped[primary].append(s)

    # 讓「其他」排到最後
    ordered_tags = [tg for tg in tag_order if tg != "其他"] + (["其他"] if "其他" in grouped else [])
    for tg in ordered_tags:
        items = grouped[tg]
        lines.append(f"【{tg}】（{len(items)}）")
        for s in items:
            lines.append(_fmt_song(s))
        lines.append("")

    return "\n".join(lines).strip()


def format_songbook_html(
    songs: List[dict],
    title: str = "歌回可點歌單",
    subtitle: str = "",
    cmd_prefix: str = "!點歌",
    include_artist: bool = True,
) -> str:
    """
    產出零外部相依、單檔互動式可點歌單網頁 (.html)：
    - 即時歌名／原唱搜尋框 ＋ 分類標籤篩選膠囊
    - 每首歌附「複製點歌指令」按鈕，觀眾點一下直接複製 `!點歌 歌名` 貼進聊天室
    - 支援深／淺藝廊畫冊主題一鍵切換與手機／電腦自適應排版
    """
    hdr_title = (title or "歌回可點歌單").strip()
    cmd = (cmd_prefix or "!點歌").strip()
    sub_txt = (subtitle or f"點擊任一歌曲即可複製「{cmd} 歌名」，直接貼上聊天室點歌！").strip()

    payload = []
    all_tags: List[str] = []
    seen_tags = set()
    for s in songs or []:
        t = (s.get("title") or "未命名").strip()
        a = (s.get("artist") or "").strip() if include_artist else ""
        stags = [str(x).strip() for x in (s.get("tags") or []) if str(x).strip()]
        for tg in stags:
            if tg not in seen_tags:
                seen_tags.add(tg)
                all_tags.append(tg)
        payload.append({"title": t, "artist": a, "tags": stags})

    safe_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    safe_tags = json.dumps(all_tags, ensure_ascii=False).replace("</", "<\\/")
    safe_cmd = json.dumps(cmd, ensure_ascii=False).replace("</", "<\\/")
    gen_date = datetime.now().strftime("%Y-%m-%d")

    return f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{_html.escape(hdr_title)}</title>
<style>
  :root {{
    --bg: #111317; --card: #181b21; --card-hover: #21252e; --border: #2b303b;
    --text: #ecebe8; --sub: #a3a19c; --muted: #6f727a; --accent: #a6bfc4; --accent-bg: rgba(166,191,196,.14);
  }}
  body.light {{
    --bg: #f5f4f0; --card: #ffffff; --card-hover: #efede8; --border: #d8d5ce;
    --text: #18181b; --sub: #585651; --muted: #8b8882; --accent: #2f5760; --accent-bg: rgba(47,87,96,.10);
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; background: var(--bg); color: var(--text);
    font-family: "Noto Serif TC", "Microsoft JhengHei", "PingFang TC", sans-serif;
    line-height: 1.5; min-height: 100vh;
  }}
  .wrap {{ max-width: 980px; margin: 0 auto; padding: 36px 20px 64px; }}
  header {{
    display: flex; flex-wrap: wrap; align-items: flex-end; justify-content: space-between;
    gap: 16px; padding-bottom: 20px; border-bottom: 1px solid var(--border); margin-bottom: 22px;
  }}
  h1 {{ margin: 0 0 6px; font-size: 28px; font-weight: 700; letter-spacing: .04em; }}
  .sub {{ margin: 0; color: var(--sub); font-size: 13px; }}
  .meta {{ display: flex; align-items: center; gap: 10px; }}
  .badge {{
    font-size: 12px; color: var(--accent); background: var(--accent-bg);
    border: 1px solid var(--border); padding: 4px 10px; font-weight: 600;
  }}
  .theme-btn {{
    background: var(--card); color: var(--sub); border: 1px solid var(--border);
    padding: 5px 12px; cursor: pointer; font-size: 12px; font-family: inherit;
  }}
  .theme-btn:hover {{ color: var(--text); border-color: var(--accent); }}
  .toolbar {{ display: flex; flex-direction: column; gap: 12px; margin-bottom: 20px; }}
  .search {{
    width: 100%; padding: 11px 14px; font-size: 14px; font-family: inherit;
    background: var(--card); color: var(--text); border: 1px solid var(--border); outline: none;
  }}
  .search:focus {{ border-color: var(--accent); }}
  .tags {{ display: flex; flex-wrap: wrap; gap: 6px; }}
  .tag-btn {{
    background: var(--card); color: var(--sub); border: 1px solid var(--border);
    padding: 4px 12px; font-size: 12px; cursor: pointer; font-family: inherit; transition: .15s;
  }}
  .tag-btn.active, .tag-btn:hover {{
    color: var(--text); border-color: var(--accent); background: var(--accent-bg);
  }}
  .grid {{
    display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: 10px;
  }}
  .song {{
    background: var(--card); border: 1px solid var(--border); padding: 12px 14px;
    display: flex; align-items: center; justify-content: space-between; gap: 10px;
    cursor: pointer; transition: .15s;
  }}
  .song:hover {{ background: var(--card-hover); border-color: var(--accent); }}
  .song-info {{ min-width: 0; flex: 1; }}
  .song-title {{
    font-size: 15px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }}
  .song-artist {{
    font-size: 12px; color: var(--sub); margin-top: 2px;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }}
  .song-tags {{ display: flex; flex-wrap: wrap; gap: 4px; margin-top: 6px; }}
  .mini-tag {{
    font-size: 10px; color: var(--muted); border: 1px solid var(--border); padding: 0 6px;
  }}
  .copy-btn {{
    flex-shrink: 0; background: transparent; color: var(--accent);
    border: 1px solid var(--border); padding: 5px 10px; font-size: 12px;
    cursor: pointer; font-family: inherit;
  }}
  .song:hover .copy-btn {{ border-color: var(--accent); background: var(--accent-bg); }}
  .empty {{ text-align: center; color: var(--muted); padding: 48px 0; font-size: 14px; }}
  .toast {{
    position: fixed; left: 50%; bottom: 28px; transform: translateX(-50%) translateY(20px);
    background: var(--text); color: var(--bg); padding: 9px 18px; font-size: 13px; font-weight: 600;
    opacity: 0; pointer-events: none; transition: .2s; z-index: 99;
  }}
  .toast.show {{ opacity: 1; transform: translateX(-50%) translateY(0); }}
  footer {{ margin-top: 36px; text-align: center; color: var(--muted); font-size: 11px; }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>{_html.escape(hdr_title)}</h1>
      <p class="sub">{_html.escape(sub_txt)}</p>
    </div>
    <div class="meta">
      <span class="badge" id="countBadge">共 {len(songs)} 首</span>
      <button class="theme-btn" id="themeBtn" type="button">切換淺色</button>
    </div>
  </header>

  <div class="toolbar">
    <input class="search" id="searchInput" type="search" placeholder="搜尋歌名、原唱或標籤..." autocomplete="off" />
    <div class="tags" id="tagBar"></div>
  </div>

  <div class="grid" id="songGrid"></div>
  <div class="empty" id="emptyState" style="display:none;">找不到符合條件的歌曲</div>
  <footer>YTSC Studio Songbook · Updated {gen_date}</footer>
</div>
<div class="toast" id="toast"></div>
<script>
const SONGS = {safe_json};
const ALL_TAGS = {safe_tags};
const CMD_PREFIX = {safe_cmd};
let activeTag = "全部";

const grid = document.getElementById("songGrid");
const tagBar = document.getElementById("tagBar");
const searchInput = document.getElementById("searchInput");
const countBadge = document.getElementById("countBadge");
const emptyState = document.getElementById("emptyState");
const toastEl = document.getElementById("toast");
let toastTimer = null;

function showToast(msg) {{
  toastEl.textContent = msg;
  toastEl.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toastEl.classList.remove("show"), 1800);
}}

function copyReq(title) {{
  const text = CMD_PREFIX ? `${{CMD_PREFIX}} ${{title}}` : title;
  if (navigator.clipboard && navigator.clipboard.writeText) {{
    navigator.clipboard.writeText(text).then(() => showToast(`已複製：${{text}}`)).catch(() => fallbackCopy(text));
  }} else {{
    fallbackCopy(text);
  }}
}}

function fallbackCopy(text) {{
  const ta = document.createElement("textarea");
  ta.value = text;
  document.body.appendChild(ta);
  ta.select();
  try {{ document.execCommand("copy"); showToast(`已複製：${{text}}`); }} catch (e) {{}}
  document.body.removeChild(ta);
}}

function renderTags() {{
  tagBar.innerHTML = "";
  ["全部", ...ALL_TAGS].forEach(tag => {{
    const b = document.createElement("button");
    b.type = "button";
    b.className = "tag-btn" + (activeTag === tag ? " active" : "");
    b.textContent = tag;
    b.onclick = () => {{ activeTag = tag; renderTags(); renderSongs(); }};
    tagBar.appendChild(b);
  }});
}}

function renderSongs() {{
  const q = (searchInput.value || "").trim().toLowerCase();
  const filtered = SONGS.filter(s => {{
    if (activeTag !== "全部" && !(s.tags || []).includes(activeTag)) return false;
    if (!q) return true;
    const hay = `${{s.title}} ${{s.artist || ""}} ${{(s.tags || []).join(" ")}}`.toLowerCase();
    return hay.includes(q);
  }});
  countBadge.textContent = `顯示 ${{filtered.length}} / ${{SONGS.length}} 首`;
  grid.innerHTML = "";
  emptyState.style.display = filtered.length ? "none" : "block";
  filtered.forEach(s => {{
    const card = document.createElement("div");
    card.className = "song";
    card.onclick = () => copyReq(s.title);
    const info = document.createElement("div");
    info.className = "song-info";
    const t = document.createElement("div");
    t.className = "song-title";
    t.textContent = s.title;
    info.appendChild(t);
    if (s.artist) {{
      const a = document.createElement("div");
      a.className = "song-artist";
      a.textContent = s.artist;
      info.appendChild(a);
    }}
    if (s.tags && s.tags.length) {{
      const tg = document.createElement("div");
      tg.className = "song-tags";
      s.tags.forEach(name => {{
        const sp = document.createElement("span");
        sp.className = "mini-tag";
        sp.textContent = name;
        tg.appendChild(sp);
      }});
      info.appendChild(tg);
    }}
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "copy-btn";
    btn.textContent = "複製點歌";
    btn.onclick = (ev) => {{ ev.stopPropagation(); copyReq(s.title); }};
    card.appendChild(info);
    card.appendChild(btn);
    grid.appendChild(card);
  }});
}}

document.getElementById("themeBtn").onclick = function() {{
  document.body.classList.toggle("light");
  this.textContent = document.body.classList.contains("light") ? "切換深色" : "切換淺色";
}};
searchInput.addEventListener("input", renderSongs);
renderTags();
renderSongs();
</script>
</body>
</html>
"""


# ==========================================
# 多站點直連網頁歌詞爬蟲（Genius / Uta-Net / LRCLIB / 網易雲）
# 只擷取乾淨純文字歌詞，捨棄誤差過大的第三方時間軸，交由高準度 AI 對齊原檔
# ==========================================
_WEB_LYRICS_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-TW,zh;q=0.9,ja;q=0.8,en;q=0.7",
}
_SECTION_MARKER_RE = re.compile(r"^[\[\(（【][^\]\)）】]{1,42}[\]\)）】]$")
_TS_STRIP_RE = re.compile(r"^\s*(?:\[\d{1,3}:\d{2}(?:[.:]\d{1,3})?\]\s*)+")
_CREDIT_LINE_RE = re.compile(
    r"^(?:作[词詞]|作[曲]|詞曲|词曲|編[曲]|编[曲]|製[作]人?|制[作]人?|配唱|人[聲声]|混音師?|母帶工程師?|母帶|母带|錄[音製]|录[音制]|錄音師?|和[聲声]|和音|吉他|貝[斯司]|贝[斯司]|鼓|鍵盤|键盘|鋼琴|钢琴|弦[樂乐]|監[製制]|监制|企[劃划]|文案|統籌|统筹|發行|发行|出品|演唱|原唱|翻唱|正音[^\s:：]{0,8}|版[權权]|特別鳴謝|特别鸣谢|詞|词|曲|OP|SP)(?:\s+[A-Za-z][A-Za-z /&-]{0,28})?\s*[:：]",
    re.IGNORECASE,
)
_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
_LATIN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9'&\.\- ]*[A-Za-z0-9]|[A-Za-z]{2,}")
_ALT_VERSION_RE = re.compile(
    r"(?i)(?:粤语版|粵語版|cantonese|live|現場|现场|dj\s*版?|remix|cover|翻唱|伴奏|instrumental|"
    r"acoustic|demo|加速版|降調|降调|升調|升调|女聲版|女声版|男聲版|男声版|吉他版|鋼琴版|钢琴版|純音樂|纯音乐|tv\s*size|short\s*ver)"
)
_PARENS_STRIP_RE = re.compile(r"[\(\[（【《〈「『][^\)\]）】》〉」』]{0,40}[\)\]）】》〉」』]")
_TRAD_HINT_CHARS = set("愛這為與說會讓給來點時開關夢風還聲聽見飛雲淚願們個沒經動現實頭長問題邊連帶當終結變輕傷難誰總錯認覺許獨擁裝滿畫寫讀歡樂氣雙臉紅藍綠黃歲華麗燦爛閃爍墜飄蕩響徹舊憶萬從選擇決確盡雖卻並僅嗎嘆燈燒熱煙霧電銀鐵鎖鑰鏡鐘針線紙頁書筆詞詩謠調譜彈躍趕尋歸駐護緊牽捨訴講談語話曉識學練試驗證明純淨髒亂雜齊圓殘斷續綁繫啟釋鬆強軟涼乾濕濃醜壞虛東體陽灣島灘湧鳥魚樹葉綻謝節晝塵國鄉橋牆樓閣廳燭韻圖緻視緒懷戀惱懼驚淒悅灑脫瀟堅韌執奮鬥戰勝敗輸贏禱緣運輪迴換遷擺盪顫耀輝絢滅鳴嘯瘋癲癡聰穎靈脈臟髮絲跡蹤軀態舉顏妝飾襪傘櫃車機臺張郵號碼數冊輯錄盤組隊層級階場劇員導編創藝術設計構築製產業勞師課績獎勵譽稱標誌紋騰龍鳳鶴鷹鷗鴿貓馬豬雞鴨鵝鯨鯊龜蟲蟻螢蟬櫻蘭蓮楓檸蘋鹽鹹鮮睏癢暈癒醫藥劑幫衛爭軍劍槍砲鎧後眾親鄰賓僕隸賊盜俠義禮惡罰審獄籠網羅險災禍論規準繩權勢頻頂彎環塊團顆疊複單倆兩幾額價費錢幣銅鋼鋁錫鉛鑽寶瑪磚燼燉釀滾凍毀殞潑澆滲潤漲鏽蝕駁")
_T2S_TABLE_CACHE: Optional[dict] = None


def _get_t2s_table() -> dict:
    global _T2S_TABLE_CACHE
    if _T2S_TABLE_CACHE is None:
        try:
            from karaoke_ai_lrc import _T2S_MAP
            _T2S_TABLE_CACHE = dict(_T2S_MAP)
        except Exception:
            _T2S_TABLE_CACHE = {}
        # 補齊常見歌手與歌名繁簡對應（張/张、遠/远、賓/宾、擱/搁、淺/浅、傑/杰、倫/伦、陳/陈、奕/奕、林/林 等）
        extra_t = "賓張遠擱淺傑倫陳韋禮盧廣仲蘇打綠楊丞琳蔡依林鄧紫棋孫燕姿蕭敬騰黃明志動力火車盧學叡謝和弦鄭宜農滅火器草東沒有派對茄子蛋韋鳥粵語現場離別"
        extra_s = "宾张远搁浅杰伦陈韦礼卢广仲苏打绿杨丞琳蔡依林邓紫棋孙燕姿萧敬腾黄明志动力火车卢学叡谢和弦郑宜农灭火器草东没有派对茄子蛋韦鸟粤语现场离别"
        for tc, sc in zip(extra_t, extra_s):
            _T2S_TABLE_CACHE.setdefault(ord(tc), ord(sc))
    return _T2S_TABLE_CACHE


_HTML_VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
})


class _GeniusLyricsParser(HTMLParser):
    """零相依標準庫 HTML 解析器：萃取 Genius data-lyrics-container 並排除非歌詞標頭區塊。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._container_depth = 0
        self._exclude_depth = 0
        self._parts: List[str] = []

    def handle_startendtag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        if self._container_depth > 0 and self._exclude_depth == 0 and tag == "br":
            self._parts.append("\n")

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        if tag in _HTML_VOID_TAGS:
            if self._container_depth > 0 and self._exclude_depth == 0 and tag == "br":
                self._parts.append("\n")
            return
        attr_map = {k: (v or "") for k, v in attrs}
        if self._exclude_depth > 0:
            self._exclude_depth += 1
            return
        if self._container_depth > 0:
            if attr_map.get("data-exclude-from-selection") == "true":
                self._exclude_depth = 1
                return
            self._container_depth += 1
        elif tag == "div" and attr_map.get("data-lyrics-container") == "true":
            self._container_depth = 1
            if self._parts and not self._parts[-1].endswith("\n"):
                self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _HTML_VOID_TAGS:
            return
        if self._exclude_depth > 0:
            self._exclude_depth -= 1
            return
        if self._container_depth > 0:
            self._container_depth -= 1
            if self._container_depth == 0:
                self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._container_depth > 0 and self._exclude_depth == 0:
            self._parts.append(data)

    def get_text(self) -> str:
        return "".join(self._parts)


class _UtaNetSearchParser(HTMLParser):
    """從 Uta-Net 搜尋頁擷取歌曲結果列 (href, title, artist)。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._in_tbody = False
        self._in_tr = False
        self._in_song_a = False
        self._in_artist_a = False
        self._cur_href = ""
        self._cur_title: List[str] = []
        self._cur_artist: List[str] = []
        self.results: List[Tuple[str, str, str]] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        am = {k: (v or "") for k, v in attrs}
        if tag == "tbody" and "songlist-table-body" in am.get("class", ""):
            self._in_tbody = True
        elif self._in_tbody and tag == "tr":
            self._in_tr = True
            self._cur_href = ""
            self._cur_title = []
            self._cur_artist = []
        elif self._in_tr and tag == "a":
            href = am.get("href", "")
            if href.startswith("/song/") and not self._cur_href:
                self._cur_href = href
                self._in_song_a = True
            elif href.startswith("/artist/") and not self._cur_artist:
                self._in_artist_a = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "tbody" and self._in_tbody:
            self._in_tbody = False
        elif tag == "tr" and self._in_tr:
            self._in_tr = False
            if self._cur_href:
                self.results.append(
                    (self._cur_href, "".join(self._cur_title).strip(), "".join(self._cur_artist).strip())
                )
        elif tag == "a":
            self._in_song_a = False
            self._in_artist_a = False

    def handle_data(self, data: str) -> None:
        if self._in_song_a:
            self._cur_title.append(data)
        elif self._in_artist_a:
            self._cur_artist.append(data)


def _clean_scraped_lyrics(raw_text: str, strip_credits: bool = True) -> str:
    """清理網頁爬回的歌詞：去除時間戳、段落標籤([Verse]/[副歌])、詞曲工作人員名單與廣告尾綴。"""
    if not raw_text:
        return ""
    text = _html.unescape(raw_text).replace("\r\n", "\n").replace("\r", "\n")
    out: List[str] = []
    for raw in text.splitlines():
        s = _TS_STRIP_RE.sub("", raw).strip()
        if not s:
            continue
        if _SECTION_MARKER_RE.match(s):
            continue
        low = s.lower()
        if low.startswith("you might also like") or low.startswith("see ") and " live" in low:
            continue
        if low.startswith("get tickets as low as"):
            continue
        if s.endswith("Embed") and len(s) <= 24:
            continue
        if s in ("純音樂，請欣賞", "纯音乐，请欣赏"):
            continue
        if strip_credits and len(out) < 10 and _CREDIT_LINE_RE.match(s):
            continue
        # 去除 Genius 偶發首行 "[歌手「歌名」歌詞]" 標頭
        if len(out) == 0 and s.startswith("[") and ("歌詞" in s or "歌词" in s or "Lyrics" in s):
            continue
        # 去除 Genius 結尾殘留數字+Embed（如 "12Embed"）
        s = re.sub(r"\d*Embed$", "", s).strip()
        if s:
            out.append(s)
    return "\n".join(out)


def _norm_match_key(s: str) -> str:
    txt = unicodedata.normalize("NFKC", s or "").lower().translate(_get_t2s_table())
    return re.sub(r"[\s\-_·・/\\|()（）\[\]【】《》〈〉「」『』'\"`~!@#$%^&*+=:;,.<>?？。，、]+", "", txt)


def _split_bilingual_variants(raw: str) -> List[str]:
    """將雙語歌名／原唱拆成乾淨查詢變體：例如 '大海 Ocean' -> ['大海', 'Ocean', '大海 Ocean']；'Special Person (特別的人)' -> ['特別的人', 'Special Person']。"""
    cleaned = _strip_song_noise(raw)
    if not cleaned:
        return []
    out: List[str] = []

    def _add(x: str) -> None:
        v = x.strip(" -/|｜・()（）[]【】")
        if v and v not in out:
            out.append(v)

    # 1. 若含括號內別名，優先抽出括號內的中文／日文與括號外文字（例：Special Person (特別的人)）
    m_in = re.findall(r"[（(]([^）)]{1,40})[）)]", cleaned)
    outer = re.sub(r"[（(][^）)]{1,40}[）)]", " ", cleaned)
    outer = re.sub(r"\s{2,}", " ", outer).strip()
    for part in m_in:
        if _CJK_RE.search(part):
            _add(part)
    # 2. 拆出純 CJK 主體與純英文副標（例：大海 Ocean -> 大海 + Ocean）
    cjk_only = re.sub(r"[A-Za-z][A-Za-z0-9'&\.\- ]*", " ", outer)
    cjk_only = re.sub(r"\s{2,}", " ", cjk_only).strip(" -/|｜・")
    latin_parts = [m.group(0).strip() for m in _LATIN_WORD_RE.finditer(outer)]
    latin_only = " ".join(latin_parts).strip()

    if cjk_only and _CJK_RE.search(cjk_only):
        _add(cjk_only)
    if outer:
        _add(outer)
    for part in m_in:
        _add(part)
    if latin_only and len(latin_only) >= 2:
        _add(latin_only)
    _add(cleaned)
    return out


def _best_pair_sim(q_variants: List[str], cand_raw: str) -> float:
    """計算查詢變體清單與候選標題／歌手的最佳正規化相似度 (0.0 ~ 1.0)。"""
    if not q_variants or not cand_raw:
        return 0.0
    cand_cands = [cand_raw]
    stripped = _PARENS_STRIP_RE.sub(" ", cand_raw).strip()
    if stripped and stripped != cand_raw:
        cand_cands.append(stripped)
    cand_cands.extend(_split_bilingual_variants(cand_raw))

    cand_keys = []
    for c in cand_cands:
        ck = _norm_match_key(c)
        if ck and ck not in cand_keys:
            cand_keys.append(ck)
    if not cand_keys:
        return 0.0

    best = 0.0
    for qv in q_variants:
        qk = _norm_match_key(qv)
        if not qk:
            continue
        for ck in cand_keys:
            if qk == ck:
                return 1.0
            shorter, longer = (qk, ck) if len(qk) <= len(ck) else (ck, qk)
            if len(shorter) >= 2 and shorter in longer:
                ratio = len(shorter) / float(len(longer))
                if ratio >= 0.42:
                    best = max(best, 0.78 + 0.18 * ratio)
                    continue
            sim = difflib.SequenceMatcher(None, qk, ck).ratio()
            if sim > best:
                best = sim
    return best


def _is_translation_title(full_title: str, query_title: str) -> bool:
    low = (full_title or "").lower()
    q_low = (query_title or "").lower()
    for bad in ("english translation", "romanized", "romanization", "español", "traducción", "traduction", "pinyin"):
        if bad in low and bad not in q_low:
            return True
    return False


def _is_unwanted_alt_version(cand_title: str, query_title: str) -> bool:
    if not _ALT_VERSION_RE.search(cand_title or ""):
        return False
    # 若使用者原本歌名就明確指定（如 Live / 粵語版），則不視為誤抓副版本
    if _ALT_VERSION_RE.search(query_title or ""):
        return False
    return True


def _score_candidate(
    title_variants: List[str],
    artist_variants: List[str],
    raw_query_title: str,
    cand_title: str,
    cand_artist: str,
    lyrics: str,
    prefer_trad: bool,
) -> Optional[float]:
    """
    嚴格相關度過濾與綜合評分；無關歌曲直接回傳 None 淘汰，絕不亂抓！
    """
    t_sim = _best_pair_sim(title_variants, cand_title)
    if t_sim < 0.50:
        return None

    a_sim = _best_pair_sim(artist_variants, cand_artist) if artist_variants else 0.0
    if artist_variants and a_sim < 0.35:
        # 有指定原唱卻完全對不上歌手：除非歌名近乎完全一致才放行並大幅扣分，否則直接淘汰
        if t_sim < 0.86:
            return None

    score = t_sim * 50.0
    if artist_variants:
        if a_sim >= 0.35:
            score += a_sim * 34.0
        else:
            score -= 26.0

    if _is_unwanted_alt_version(cand_title, raw_query_title):
        score -= 22.0

    lines = [x for x in lyrics.splitlines() if x.strip()]
    if len(lines) >= 8:
        score += 10.0
    elif len(lines) < 4:
        return None

    if prefer_trad:
        trad_hits = sum(1 for ch in lyrics if ch in _TRAD_HINT_CHARS)
        score += min(16.0, trad_hits * 0.65)
    return score


def _crawl_genius(
    sess: requests.Session,
    title_variants: List[str],
    artist_variants: List[str],
    raw_title: str,
) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    t0 = title_variants[0] if title_variants else raw_title
    a0 = artist_variants[0] if artist_variants else ""
    queries: List[str] = []
    if t0 and a0:
        queries.append(f"{t0} {a0}")
    if len(title_variants) > 1 and len(artist_variants) > 1:
        queries.append(f"{title_variants[1]} {artist_variants[1]}")
    if t0:
        queries.append(t0)

    seen_urls = set()
    scored_hits: List[Tuple[float, str, str, str]] = []

    for q in queries:
        try:
            r = sess.get(f"https://genius.com/api/search/multi?per_page=6&q={quote(q)}", timeout=7)
            if r.status_code != 200:
                continue
            data = r.json()
            for sec in data.get("response", {}).get("sections", []):
                if sec.get("type") not in ("song", "top_hit"):
                    continue
                for h in sec.get("hits", []):
                    if h.get("type") != "song":
                        continue
                    res = h.get("result") or {}
                    url = str(res.get("url") or "")
                    full_t = str(res.get("full_title") or res.get("title") or "")
                    song_t = str(res.get("title") or "")
                    art_t = str((res.get("primary_artist") or {}).get("name") or "")
                    if not url or url in seen_urls or _is_translation_title(full_t, raw_title):
                        continue
                    t_sim = _best_pair_sim(title_variants, song_t)
                    a_sim = _best_pair_sim(artist_variants, art_t) if artist_variants else 0.5
                    # 下載頁面之前就先擋掉無關歌曲（杜絕下載完全不相關的歌）
                    if t_sim < 0.50:
                        continue
                    if artist_variants and a_sim < 0.35 and t_sim < 0.86:
                        continue
                    seen_urls.add(url)
                    alt_pen = -0.35 if _is_unwanted_alt_version(song_t, raw_title) else 0.0
                    scored_hits.append((t_sim * 1.4 + a_sim + alt_pen, url, song_t, art_t))
        except Exception:
            continue
        if any(sc >= 1.8 for sc, *_ in scored_hits):
            break

    scored_hits.sort(key=lambda x: x[0], reverse=True)
    for _sc, url, song_t, art_t in scored_hits[:2]:
        try:
            r2 = sess.get(url, timeout=7)
            if r2.status_code != 200:
                continue
            parser = _GeniusLyricsParser()
            parser.feed(r2.text)
            cleaned = _clean_scraped_lyrics(parser.get_text(), strip_credits=True)
            if len(cleaned.splitlines()) >= 4:
                out.append({
                    "source": "Genius",
                    "title": song_t or t0,
                    "artist": art_t,
                    "lyrics": cleaned,
                    "url": url,
                })
        except Exception:
            continue
    return out


def _crawl_utanet(
    sess: requests.Session,
    title_variants: List[str],
    artist_variants: List[str],
    raw_title: str,
) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    t0 = title_variants[0] if title_variants else raw_title
    if not t0:
        return out
    try:
        r = sess.get(f"https://www.uta-net.com/search/?Keyword={quote(t0)}&Aselect=2&Bselect=3", timeout=7)
        if r.status_code != 200:
            return out
        sp = _UtaNetSearchParser()
        sp.feed(r.text)
        if not sp.results:
            return out
        scored = []
        for href, song_t, art_t in sp.results[:15]:
            t_sim = _best_pair_sim(title_variants, song_t)
            if t_sim < 0.50:
                continue
            a_sim = _best_pair_sim(artist_variants, art_t) if artist_variants else 0.5
            if artist_variants and a_sim < 0.35 and t_sim < 0.86:
                continue
            scored.append((t_sim * 1.4 + a_sim, href, song_t, art_t))
        scored.sort(key=lambda x: x[0], reverse=True)
        for _sc, href, song_t, art_t in scored[:2]:
            url = "https://www.uta-net.com" + href
            r2 = sess.get(url, timeout=7)
            if r2.status_code != 200:
                continue
            m = re.search(r'<div[^>]*id="kashi_area"[^>]*>(.*?)</div>', r2.text, re.S | re.I)
            if not m:
                continue
            body = re.sub(r"<br\s*/?>", "\n", m.group(1), flags=re.I)
            body = re.sub(r"<[^>]+>", "", body)
            cleaned = _clean_scraped_lyrics(body, strip_credits=False)
            if len(cleaned.splitlines()) >= 4:
                out.append({
                    "source": "Uta-Net",
                    "title": song_t or t0,
                    "artist": art_t,
                    "lyrics": cleaned,
                    "url": url,
                })
    except Exception:
        pass
    return out


def _crawl_lrclib(
    sess: requests.Session,
    title_variants: List[str],
    artist_variants: List[str],
    raw_title: str,
    prefer_trad: bool,
) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    t0 = title_variants[0] if title_variants else raw_title
    a0 = artist_variants[0] if artist_variants else ""
    queries = [f"{t0} {a0}".strip()] if (t0 and a0) else []
    if t0 and t0 not in queries:
        queries.append(t0)

    best_list: List[Tuple[float, Dict[str, str]]] = []
    seen_ids = set()
    for q in queries:
        try:
            r = sess.get(f"https://lrclib.net/api/search?q={quote(q)}", timeout=7)
            if r.status_code != 200:
                continue
            arr = r.json()
            if not isinstance(arr, list):
                continue
            for item in arr[:15]:
                iid = item.get("id")
                if iid in seen_ids:
                    continue
                seen_ids.add(iid)
                raw = (item.get("plainLyrics") or "").strip() or (item.get("syncedLyrics") or "").strip()
                cleaned = _clean_scraped_lyrics(raw, strip_credits=True)
                if len(cleaned.splitlines()) < 4:
                    continue
                ct = str(item.get("trackName") or t0)
                ca = str(item.get("artistName") or "")
                sc = _score_candidate(title_variants, artist_variants, raw_title, ct, ca, cleaned, prefer_trad)
                if sc is None:
                    continue
                best_list.append((sc, {
                    "source": "LRCLIB",
                    "title": ct,
                    "artist": ca,
                    "lyrics": cleaned,
                    "url": "https://lrclib.net/",
                }))
        except Exception:
            continue
        if any(sc >= 72.0 for sc, _ in best_list):
            break

    best_list.sort(key=lambda x: x[0], reverse=True)
    for _sc, cand in best_list[:2]:
        out.append(cand)
    return out


def _crawl_netease(
    sess: requests.Session,
    title_variants: List[str],
    artist_variants: List[str],
    raw_title: str,
) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    t0 = title_variants[0] if title_variants else raw_title
    a0 = artist_variants[0] if artist_variants else ""
    queries: List[str] = []
    if t0 and a0:
        queries.append(f"{t0} {a0}")
    if t0:
        queries.append(t0)

    hdrs = dict(_WEB_LYRICS_HEADERS)
    hdrs["Referer"] = "https://music.163.com/"
    ranked_songs: List[Tuple[float, int, str, str]] = []
    seen_sids = set()

    for q in queries:
        try:
            r = sess.get(f"https://music.163.com/api/search/get/web?s={quote(q)}&type=1&limit=8", headers=hdrs, timeout=7)
            if r.status_code != 200:
                continue
            songs = (r.json().get("result") or {}).get("songs") or []
            for s in songs:
                sid = s.get("id")
                if not sid or sid in seen_sids:
                    continue
                sname = str(s.get("name") or "")
                arts = ", ".join(str(a.get("name") or "") for a in (s.get("artists") or []) if a.get("name"))
                t_sim = _best_pair_sim(title_variants, sname)
                if t_sim < 0.50:
                    continue
                a_sim = _best_pair_sim(artist_variants, arts) if artist_variants else 0.5
                if artist_variants and a_sim < 0.35 and t_sim < 0.86:
                    continue
                seen_sids.add(sid)
                alt_pen = -0.55 if _is_unwanted_alt_version(sname, raw_title) else 0.0
                ranked_songs.append((t_sim * 1.4 + a_sim + alt_pen, int(sid), sname, arts))
        except Exception:
            continue
        if any(sc >= 2.0 for sc, *_ in ranked_songs):
            break

    ranked_songs.sort(key=lambda x: x[0], reverse=True)
    for _sc, sid, sname, arts in ranked_songs[:2]:
        try:
            r2 = sess.get(f"https://music.163.com/api/song/lyric?id={sid}&lv=1", headers=hdrs, timeout=7)
            if r2.status_code != 200:
                continue
            raw_lrc = ((r2.json().get("lrc") or {}).get("lyric") or "").strip()
            cleaned = _clean_scraped_lyrics(raw_lrc, strip_credits=True)
            if len(cleaned.splitlines()) >= 4:
                out.append({
                    "source": "網易雲",
                    "title": sname or t0,
                    "artist": arts,
                    "lyrics": cleaned,
                    "url": f"https://music.163.com/#/song?id={sid}",
                })
        except Exception:
            continue
    return out


def fetch_web_lyrics_candidates(title: str, artist: str = "", max_results: int = 5) -> List[Dict[str, str]]:
    """
    多站點並行網頁歌詞爬蟲（Genius / Uta-Net / LRCLIB / 網易雲）：
    1. 先自動清除 KTV／字幕／MV 等雜訊並拆分中英雙語查詢變體。
    2. 並行向各站點搜尋，下載前即以繁簡正規化嚴格淘汰無關歌曲與副版本（粵語／Live／翻唱）。
    3. 綜合標題、原唱吻合度與繁體偏好精準排序回傳。
    """
    raw_t = (title or "").strip()
    raw_a = (artist or "").strip()
    if not raw_t:
        return []

    title_variants = _split_bilingual_variants(raw_t) or [raw_t]
    artist_variants = _split_bilingual_variants(raw_a) if raw_a else []

    joined = raw_t + raw_a
    is_jp = bool(_KANA_RE.search(joined))
    # 凡非日文假名歌曲，預設溫和優先繁體中文歌詞（解決像「大海」本身無繁簡差異字卻排在簡體之後的問題）
    prefer_trad = bool(_CJK_RE.search(joined)) and not is_jp

    def _run_site(site_name: str) -> List[Dict[str, str]]:
        s = requests.Session()
        s.headers.update(_WEB_LYRICS_HEADERS)
        try:
            if site_name == "Uta-Net":
                return _crawl_utanet(s, title_variants, artist_variants, raw_t)
            if site_name == "Genius":
                return _crawl_genius(s, title_variants, artist_variants, raw_t)
            if site_name == "LRCLIB":
                return _crawl_lrclib(s, title_variants, artist_variants, raw_t, prefer_trad)
            if site_name == "網易雲":
                return _crawl_netease(s, title_variants, artist_variants, raw_t)
        except Exception:
            return []
        return []

    sites = ["Uta-Net", "Genius", "LRCLIB", "網易雲"] if is_jp else ["Genius", "LRCLIB", "網易雲"]
    raw_cands: List[Dict[str, str]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(sites)) as pool:
        futs = [pool.submit(_run_site, st) for st in sites]
        for fu in concurrent.futures.as_completed(futs):
            try:
                raw_cands.extend(fu.result() or [])
            except Exception:
                continue

    # 二次嚴格核對相關度並去重，絕不放行標題歌手無關的結果
    source_bonus = {"Uta-Net": 10.0 if is_jp else 0.0, "Genius": 6.0, "LRCLIB": 4.0, "網易雲": 5.0}
    scored_cands: List[Tuple[float, Dict[str, str]]] = []
    seen_texts = set()
    for c in raw_cands:
        sc = _score_candidate(
            title_variants,
            artist_variants,
            raw_t,
            c.get("title", ""),
            c.get("artist", ""),
            c.get("lyrics", ""),
            prefer_trad,
        )
        if sc is None:
            continue
        sig = _norm_match_key((c.get("lyrics") or "")[:120])
        if not sig or sig in seen_texts:
            continue
        seen_texts.add(sig)
        scored_cands.append((sc + source_bonus.get(c.get("source", ""), 0.0), c))

    scored_cands.sort(key=lambda x: x[0], reverse=True)
    return [c for _sc, c in scored_cands[:max_results]]


def fetch_best_web_lyrics(title: str, artist: str = "") -> Tuple[str, str]:
    """回傳最佳網頁爬取的純文字歌詞 (plain_lyrics, source_label)；找不到回傳 ('', '')。"""
    cands = fetch_web_lyrics_candidates(title, artist, max_results=3)
    if not cands:
        return "", ""
    top = cands[0]
    art_part = f" — {top['artist']}" if top.get("artist") else ""
    label = f"{top['source']} · {top['title']}{art_part}"
    return top["lyrics"], label


# ==========================================
# 背景工作：多站點網頁歌詞爬蟲（乾淨純文字，供高準度 AI 對拍）
# ==========================================
class AutoLyricsFetchWorker(QObject):
    finished = pyqtSignal(bool, str, str)           # (ok, plain_lyrics, status_msg)
    candidates_ready = pyqtSignal(bool, list, str)  # (ok, candidates, status_msg)

    def __init__(self, title: str, artist: str = ""):
        super().__init__()
        self.title = (title or "").strip()
        self.artist = (artist or "").strip()

    def run(self) -> None:
        if not self.title:
            msg = "請先輸入歌名"
            self.candidates_ready.emit(False, [], msg)
            self.finished.emit(False, "", msg)
            return

        try:
            cands = fetch_web_lyrics_candidates(self.title, self.artist, max_results=5)
        except Exception as e:
            msg = f"網頁爬蟲連線失敗：{e}"
            self.candidates_ready.emit(False, [], msg)
            self.finished.emit(False, "", msg)
            return

        if cands:
            top = cands[0]
            art_part = f" — {top['artist']}" if top.get("artist") else ""
            msg = f"已從網頁抓取歌詞（{top['source']} · {top['title']}{art_part}）"
            self.candidates_ready.emit(True, cands, msg)
            self.finished.emit(True, top["lyrics"], msg)
            return

        msg = "網頁查無相符歌詞，請簡化歌名／原唱關鍵字重試，或直接貼上歌詞"
        self.candidates_ready.emit(False, [], msg)
        self.finished.emit(False, "", msg)


# ==========================================
# 背景工作：YouTube 伴奏連結自動抓進曲庫
# ==========================================
class YouTubeBackingImportWorker(QObject):
    progress = pyqtSignal(str)
    finished = pyqtSignal(bool, dict, str)  # (ok, song_info, msg)

    def __init__(
        self,
        url: str,
        custom_title: str = "",
        custom_artist: str = "",
        tags: Optional[List[str]] = None,
        auto_fetch_lyrics: bool = True,
        audio_dir: str = None,
    ):
        super().__init__()
        self.url = (url or "").strip()
        self.custom_title = (custom_title or "").strip()
        self.custom_artist = (custom_artist or "").strip()
        self.tags = list(tags or [])
        self.auto_fetch_lyrics = bool(auto_fetch_lyrics)
        self.audio_dir = audio_dir or KARAOKE_AUDIO_DIR

    def run(self) -> None:
        if not self.url:
            self.finished.emit(False, {}, "請先貼上 YouTube 伴奏連結")
            return
        try:
            import yt_dlp
        except ImportError:
            self.finished.emit(False, {}, "尚未安裝 yt-dlp 套件")
            return

        os.makedirs(self.audio_dir, exist_ok=True)
        ffmpeg_path = shutil.which("ffmpeg")

        def _hook(d: dict) -> None:
            st = d.get("status")
            if st == "downloading":
                pct = (d.get("_percent_str") or "").strip()
                self.progress.emit(f"正在下載伴奏音檔... {pct}")
            elif st == "finished":
                self.progress.emit("正在轉檔整理音訊格式...")

        self.progress.emit("正在解析 YouTube 影片資訊...")
        outtmpl = os.path.join(self.audio_dir, "%(id)s.%(ext)s")
        ydl_opts = {
            "format": "bestaudio/best",
            "outtmpl": outtmpl,
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "progress_hooks": [_hook],
        }
        if ffmpeg_path:
            ydl_opts["ffmpeg_location"] = os.path.dirname(ffmpeg_path)
            ydl_opts["postprocessors"] = [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "192",
                }
            ]

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(self.url, download=True)
                if not info:
                    self.finished.emit(False, {}, "無法讀取此影片資訊")
                    return
                vid = info.get("id") or f"yt_{int(time.time())}"
                raw_title = info.get("title") or "未命名伴奏"
                uploader = info.get("uploader") or info.get("channel") or ""
                duration_ms = int((info.get("duration") or 0) * 1000)

                # 找到實際輸出音檔
                target_audio = os.path.join(self.audio_dir, f"{vid}.mp3")
                if not os.path.exists(target_audio):
                    for ext in ("m4a", "webm", "opus", "wav", "ogg"):
                        cand = os.path.join(self.audio_dir, f"{vid}.{ext}")
                        if os.path.exists(cand):
                            target_audio = cand
                            break
                if not os.path.exists(target_audio):
                    self.finished.emit(False, {}, "音檔下載完成但找不到輸出檔案")
                    return

                parsed_title, parsed_artist = clean_youtube_song_title(
                    raw_title,
                    uploader,
                    meta_track=str(info.get("track") or ""),
                    meta_artist=str(info.get("artist") or info.get("creator") or ""),
                )
                final_title = self.custom_title or parsed_title
                final_artist = self.custom_artist or parsed_artist

                lrc_text = ""
                lrc_note = ""
                if self.auto_fetch_lyrics:
                    self.progress.emit(f"正在從網頁爬取《{final_title}》純文字歌詞...")
                    try:
                        plain_txt, src_lbl = fetch_best_web_lyrics(final_title, final_artist)
                        if plain_txt:
                            lrc_text = plain_txt
                            lrc_note = f"並已爬取網頁歌詞（{src_lbl}）"
                    except Exception:
                        pass

                result = {
                    "title": final_title,
                    "artist": final_artist,
                    "tags": self.tags,
                    "audio_path": target_audio.replace("\\", "/"),
                    "source_url": self.url,
                    "duration_ms": duration_ms,
                    "lrc_text": lrc_text,
                }
                msg = f"已匯入《{final_title}》{lrc_note}"
                self.finished.emit(True, result, msg)
        except Exception as e:
            self.finished.emit(False, {}, f"匯入失敗：{e}")
