import hashlib
import html
import json
import os
import re
import threading
import time
from collections import OrderedDict
from datetime import datetime
from typing import Any, Callable, Dict, Optional, Tuple

import requests
from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QIcon, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF

import config
from config import EXCHANGE_RATES

# ==========================================
# 共用 HTTP Session (連線池加速)
# ==========================================
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

_http_session: Optional[requests.Session] = None
_session_lock = threading.Lock()


def get_http_session() -> requests.Session:
    global _http_session
    if _http_session is None:
        with _session_lock:
            if _http_session is None:
                s = requests.Session()
                s.headers.update(
                    {
                        "User-Agent": DEFAULT_UA,
                        "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7",
                    }
                )
                _http_session = s
    return _http_session


# ==========================================
# 執行緒安全有上限 LRU 快取（防止長時間開台記憶體暴漲）
# ==========================================
class BoundedLRUCache:
    def __init__(self, maxsize: int = 200):
        self.maxsize = max(1, maxsize)
        self._data: "OrderedDict[Any, Any]" = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: Any, default: Any = None) -> Any:
        with self._lock:
            if key not in self._data:
                return default
            self._data.move_to_end(key)
            return self._data[key]

    def set(self, key: Any, value: Any) -> None:
        with self._lock:
            if key in self._data:
                self._data.move_to_end(key)
            self._data[key] = value
            while len(self._data) > self.maxsize:
                self._data.popitem(last=False)

    def __contains__(self, key: Any) -> bool:
        with self._lock:
            return key in self._data

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


# ==========================================
# 圖片處理與快取工具 (執行緒安全 + 有上限非同步版)
# ==========================================
_raw_image_cache = BoundedLRUCache(maxsize=250)
_bg_cache = BoundedLRUCache(maxsize=80)
_badge_cache = BoundedLRUCache(maxsize=160)
_avatar_cache = BoundedLRUCache(maxsize=300)
_platform_icon_cache = BoundedLRUCache(maxsize=24)

_img_state_lock = threading.Lock()
_failed_urls: set = set()
_downloading_urls: set = set()
_downloaded_data: Dict[str, bytes] = {}


def is_image_ready(path: str) -> bool:
    """O(1) 檢查圖片是否已就緒（不會觸發額外轉檔或重複下載）"""
    if not path:
        return True
    if path.startswith("http://") or path.startswith("https://"):
        if _raw_image_cache.get(path) is not None:
            return True
        with _img_state_lock:
            return path in _failed_urls
    return True


def _load_image(path: str) -> Optional[QPixmap]:
    """從本地或網路載入圖片（不阻塞主執行緒 + 原始圖快取，縮放時絕不重複下載）"""
    if not path:
        return None

    cached_raw = _raw_image_cache.get(path)
    if cached_raw is not None:
        return cached_raw

    if path.startswith("http://") or path.startswith("https://"):
        with _img_state_lock:
            if path in _failed_urls:
                return None
            raw = _downloaded_data.pop(path, None)
        if raw is not None:
            img = QImage()
            if img.loadFromData(raw):
                pix = QPixmap.fromImage(img)
                if not pix.isNull():
                    _raw_image_cache.set(path, pix)
                    return pix
            with _img_state_lock:
                _failed_urls.add(path)
            return None

        should_spawn = False
        with _img_state_lock:
            if path not in _downloading_urls and path not in _failed_urls:
                _downloading_urls.add(path)
                should_spawn = True

        if should_spawn:
            def _fetch_task():
                try:
                    r = get_http_session().get(path, timeout=3.5)
                    if r.status_code == 200 and r.content:
                        with _img_state_lock:
                            if len(_downloaded_data) > 200:
                                _downloaded_data.clear()
                            _downloaded_data[path] = r.content
                    else:
                        with _img_state_lock:
                            _failed_urls.add(path)
                except Exception:
                    with _img_state_lock:
                        _failed_urls.add(path)
                finally:
                    with _img_state_lock:
                        _downloading_urls.discard(path)

            threading.Thread(target=_fetch_task, daemon=True).start()
        return None

    if os.path.exists(path):
        pix = QPixmap(path)
        if not pix.isNull():
            _raw_image_cache.set(path, pix)
            return pix

    # 舊版或搬移資料夾後遺留的 test_avatars 絕對路徑自動修復（即時於目前快取目錄重生對應測試頭像）
    norm_p = str(path).replace("\\", "/")
    if "test_avatars/" in norm_p:
        m = re.search(r"animal_duotone_v\d+_(\d+)\.png$", norm_p)
        seed = int(m.group(1)) if m else 0
        healed = get_pretty_test_avatar(seed)
        if healed and os.path.exists(healed):
            pix = QPixmap(healed)
            if not pix.isNull():
                _raw_image_cache.set(path, pix)
                return pix
    return None


def get_cached_bg(path: str, w: Optional[int] = None, h: Optional[int] = None) -> Optional[QPixmap]:
    if not path:
        return None
    cache_key = f"{path}_{w}_{h}" if w and h else path
    cached = _bg_cache.get(cache_key)
    if cached is not None:
        return cached
    pixmap = _load_image(path)
    if pixmap and not pixmap.isNull():
        if w and h:
            pixmap = pixmap.scaled(int(w), int(h), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        _bg_cache.set(cache_key, pixmap)
        return pixmap
    return None


def get_cached_badge(path: str, w: Optional[int] = None, h: Optional[int] = None) -> Optional[QPixmap]:
    if not path:
        return None
    cache_key = f"badge_{path}_{w}_{h}" if w and h else f"badge_{path}"
    cached = _badge_cache.get(cache_key)
    if cached is not None:
        return cached
    pixmap = _load_image(path)
    if pixmap and not pixmap.isNull():
        if w and h:
            pixmap = pixmap.scaled(int(w), int(h), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        _badge_cache.set(cache_key, pixmap)
        return pixmap
    return None


def get_rounded_rect_avatar(path: str, size: int = 72, radius: Optional[int] = None) -> QPixmap:
    size = max(1, int(size))
    if radius is None:
        radius = size // 2

    cache_key = f"{path}_{size}_{radius}"
    cached = _avatar_cache.get(cache_key)
    if cached is not None:
        return cached

    pixmap = _load_image(path)
    if not pixmap or pixmap.isNull():
        empty = QPixmap(size, size)
        empty.fill(Qt.transparent)
        return empty

    scaled = pixmap.scaled(size, size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    out_pixmap = QPixmap(size, size)
    out_pixmap.fill(Qt.transparent)

    painter = QPainter(out_pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
    path_obj = QPainterPath()
    path_obj.addRoundedRect(0, 0, size, size, radius, radius)
    painter.setClipPath(path_obj)

    x_offset = (size - scaled.width()) // 2
    y_offset = (size - scaled.height()) // 2
    painter.drawPixmap(x_offset, y_offset, scaled)
    painter.end()

    _avatar_cache.set(cache_key, out_pixmap)
    return out_pixmap


# ==========================================
# 共用資料分類、文字與金額解析工具
# ==========================================
def classify_record_source(record: dict) -> str:
    """統一將收益紀錄分類為六大來源鍵值：yt_sc / yt_gift / twitch / ecpay / hivebee / bmac"""
    ev = record.get("event_type", "sc")
    src = record.get("source", "YouTube" if ev != "ecpay" else "ECPay")
    if src == "Twitch":
        return "twitch"
    if ev == "gift":
        return "yt_gift"
    if src == "ECPay" or ev == "ecpay":
        return "ecpay"
    if src == "HiveBee" or ev == "hivebee":
        return "hivebee"
    if src == "BMAC" or ev == "bmac":
        return "bmac"
    return "yt_sc"


def clean_author_name(name: Any) -> str:
    if not name:
        return "Viewer"
    return str(name).strip() or "Viewer"


def format_display_name(name: Any) -> str:
    """移除 YouTube 帳號開頭的 @ 符號，讓觀眾名稱更自然好讀"""
    raw = clean_author_name(name)
    stripped = raw.lstrip("@").strip()
    return stripped or raw


# ==========================================
# 即時匯率快取與精準幣別解析引擎 (支援 YouTube 40+ 幣別)
# ==========================================
_rates_lock = threading.Lock()
_rates_meta = {
    "updated_at": "",
    "updated_ts": 0.0,
    "source": "內建預設",
}

_ISO_ALIAS_MAP = {
    "RMB": "CNY",
    "NTD": "TWD",
}

# 多字元明確符號（必須優先於單字元 $ / ¥ 比對！）
_MULTI_SYMBOL_RULES = (
    ("NT$", "TWD"),
    ("NTD", "TWD"),
    ("TW$", "TWD"),
    ("CN¥", "CNY"),
    ("CN￥", "CNY"),
    ("RMB", "CNY"),
    ("JP¥", "JPY"),
    ("JP￥", "JPY"),
    ("HK$", "HKD"),
    ("US$", "USD"),
    ("CA$", "CAD"),
    ("AU$", "AUD"),
    ("A$", "AUD"),
    ("NZ$", "NZD"),
    ("SG$", "SGD"),
    ("S$", "SGD"),
    ("MX$", "MXN"),
    ("MOP$", "MOP"),
    ("CLP$", "CLP"),
    ("ARS$", "ARS"),
    ("COL$", "COP"),
    ("COP$", "COP"),
    ("R$", "BRL"),
    ("S/.", "PEN"),
    ("S/", "PEN"),
    ("RM", "MYR"),
    ("RP", "IDR"),
    ("CHF", "CHF"),
    ("KČ", "CZK"),
    ("ZŁ", "PLN"),
    ("FT", "HUF"),
    ("RON", "RON"),
    ("ЛВ", "BGN"),
)

# 單字元專屬符號（注意：單獨 $ 不在這裡，由下方邏輯明確視為 USD）
_SINGLE_SYMBOL_RULES = (
    ("¥", "JPY"),
    ("￥", "JPY"),
    ("€", "EUR"),
    ("£", "GBP"),
    ("₩", "KRW"),
    ("₱", "PHP"),
    ("฿", "THB"),
    ("₫", "VND"),
    ("₹", "INR"),
    ("₽", "RUB"),
    ("₺", "TRY"),
    ("₪", "ILS"),
    ("₴", "UAH"),
    ("₦", "NGN"),
)

_EXCHANGE_API_URLS = (
    "https://open.er-api.com/v6/latest/TWD",
    "https://api.exchangerate-api.com/v4/latest/TWD",
)


def load_cached_exchange_rates() -> bool:
    """從本機快取載入上次抓到的即時匯率（開機零延遲）"""
    cache_path = getattr(config, "EXCHANGE_RATES_CACHE_FILE", "exchange_rates_cache.json")
    if not os.path.exists(cache_path):
        return False
    try:
        with open(cache_path, "r", encoding="utf-8") as f:
            payload = json.load(f)
        rates = payload.get("rates")
        if isinstance(rates, dict) and rates:
            with _rates_lock:
                for code, val in rates.items():
                    if isinstance(code, str) and isinstance(val, (int, float)) and val > 0:
                        EXCHANGE_RATES[code.upper()] = float(val)
                EXCHANGE_RATES["TWD"] = 1.0
                _rates_meta["updated_at"] = str(payload.get("updated_at") or "")
                _rates_meta["updated_ts"] = float(payload.get("updated_ts") or 0.0)
                _rates_meta["source"] = str(payload.get("source") or "本機快取")
            return True
    except Exception as e:
        print(f"[FX] 讀取匯率快取失敗: {e}")
    return False


def get_exchange_rate(currency: str) -> Optional[float]:
    if not currency:
        return None
    code = _ISO_ALIAS_MAP.get(currency.upper(), currency.upper())
    with _rates_lock:
        return EXCHANGE_RATES.get(code)


def get_exchange_rate_info() -> Tuple[Dict[str, float], str, str]:
    """回傳 (目前匯率表副本, 更新時間字串, 資料來源)"""
    with _rates_lock:
        return dict(EXCHANGE_RATES), _rates_meta["updated_at"], _rates_meta["source"]


def refresh_exchange_rates_sync(force: bool = False, max_age_hours: float = 24.0) -> Tuple[bool, str]:
    """同步抓取免費即時匯率（以 TWD 為基準）並寫入本機快取"""
    if not force:
        with _rates_lock:
            age = time.time() - float(_rates_meta.get("updated_ts") or 0.0)
        if age < max_age_hours * 3600 and _rates_meta.get("updated_ts", 0) > 0:
            return True, "使用 24 小時內本機快取匯率"

    session = get_http_session()
    last_err = "無法連線至匯率伺服器"
    for url in _EXCHANGE_API_URLS:
        try:
            resp = session.get(url, timeout=6)
            if resp.status_code != 200:
                last_err = f"HTTP {resp.status_code}"
                continue
            data = resp.json()
            raw_rates = data.get("rates")
            if not isinstance(raw_rates, dict) or "USD" not in raw_rates:
                last_err = "回傳格式異常"
                continue

            # API 回傳 1 TWD = X 外幣 -> 反推 1 外幣 = (1 / X) TWD
            new_rates: Dict[str, float] = {"TWD": 1.0}
            for code, per_twd in raw_rates.items():
                if isinstance(code, str) and len(code) == 3 and isinstance(per_twd, (int, float)) and per_twd > 0:
                    new_rates[code.upper()] = round(1.0 / float(per_twd), 6)

            now_ts = time.time()
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
            with _rates_lock:
                EXCHANGE_RATES.update(new_rates)
                EXCHANGE_RATES["TWD"] = 1.0
                _rates_meta["updated_at"] = now_str
                _rates_meta["updated_ts"] = now_ts
                _rates_meta["source"] = "即時網路匯率"

            # 原子寫入快取檔
            cache_path = getattr(config, "EXCHANGE_RATES_CACHE_FILE", "exchange_rates_cache.json")
            try:
                tmp_path = f"{cache_path}.tmp"
                with open(tmp_path, "w", encoding="utf-8") as f:
                    json.dump(
                        {
                            "updated_at": now_str,
                            "updated_ts": now_ts,
                            "source": "本機快取 (即時匯率)",
                            "rates": new_rates,
                        },
                        f,
                        ensure_ascii=False,
                        indent=2,
                    )
                os.replace(tmp_path, cache_path)
            except Exception as e:
                print(f"[FX] 寫入匯率快取失敗: {e}")

            return True, f"已更新 {len(new_rates)} 種幣別即時匯率 ({now_str})"
        except Exception as e:
            last_err = str(e)
            continue

    return False, f"即時匯率更新失敗（沿用現有匯率）：{last_err}"


def refresh_exchange_rates_async(
    force: bool = False,
    callback: Optional[Callable[[bool, str], None]] = None,
) -> None:
    """背景非同步更新匯率，不阻塞主介面"""
    def _worker():
        ok, msg = refresh_exchange_rates_sync(force=force)
        if callback is not None:
            try:
                callback(ok, msg)
            except Exception:
                pass

    threading.Thread(target=_worker, daemon=True).start()


# 模組載入時先靜默讀取一次本機匯率快取
load_cached_exchange_rates()


def _parse_numeric_string(num_str: str) -> Optional[float]:
    """同時支援英美千分位 (1,500.50) 與歐陸小數逗號 (1,50 / 1.500,50)"""
    s = num_str.strip()
    if not s:
        return None
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            # 歐陸格式：1.500,50 -> 1500.50
            s = s.replace(".", "").replace(",", ".")
        else:
            # 英美格式：1,500.50 -> 1500.50
            s = s.replace(",", "")
    elif "," in s:
        parts = s.split(",")
        # 若只有一個逗號且後面是 1~2 位數（如 €1,50 / 12,99），視為小數點；否則視為千分位（如 1,000）
        if len(parts) == 2 and 1 <= len(parts[1]) <= 2:
            s = f"{parts[0]}.{parts[1]}"
        else:
            s = s.replace(",", "")
    elif "." in s:
        parts = s.split(".")
        # 印尼盾/越南盾/歐陸常以點號當千分位（如 Rp 50.000 / 1.000.000），SC 金額不會出現 3 位小數
        if len(parts) > 2 or (len(parts) == 2 and len(parts[1]) == 3 and parts[0].isdigit() and int(parts[0]) >= 1):
            s = s.replace(".", "")
    try:
        return float(s)
    except ValueError:
        return None


def _detect_currency_code(token_text: str, bare_dollar_currency: str = "USD") -> Optional[str]:
    """從前綴/後綴/幣別提示中精準辨識 3 碼 ISO 幣別；辨識不出回傳 None"""
    raw = (token_text or "").replace("\xa0", " ").replace("＄", "$").replace("￥", "¥").strip()
    if not raw:
        return None
    upper = raw.upper()
    compact = re.sub(r"\s+", "", upper)

    # 1. 多字元明確符號（如 NT$, CN¥, HK$, US$, CA$, AU$, NZ$, SG$, S$, MX$, R$, RM, RP）
    for sym, code in _MULTI_SYMBOL_RULES:
        if sym in compact:
            return code

    # 2. 明確 3 碼 ISO 代碼（如 USD, TWD, SGD, MYR, IDR, PHP, THB, CNY...）
    with _rates_lock:
        known_iso = set(EXCHANGE_RATES.keys())
    for m in re.finditer(r"[A-Z]{3}", upper):
        cand = _ISO_ALIAS_MAP.get(m.group(0), m.group(0))
        if cand in known_iso:
            return cand

    # 3. 單字元專屬符號（¥, €, £, ₩, ₱, ฿, ₫, ₹, ₽, ₺, ₪）
    for sym, code in _SINGLE_SYMBOL_RULES:
        if sym in compact:
            return code

    # 4. 單獨的 $（YouTube 英文語系下 "$6.00" 幾乎一律代表 USD！）
    if "$" in compact:
        return bare_dollar_currency

    # 5. 北歐克朗 kr
    if re.search(r"\bKR\.?\b", upper):
        return "SEK"

    return None


def parse_amount_details(
    amount_str: Any,
    default_currency: str = "TWD",
    currency_hint: str = "",
    bare_dollar_currency: str = "USD",
) -> Tuple[str, float, str, int, bool]:
    """
    精準解析各平台斗內金額字串。
    回傳：(currency_code, numeric_val, formatted_str, est_twd, is_known_currency)
    """
    if not amount_str:
        return default_currency, 0.0, f"{default_currency} 0", 0, True

    raw_text = str(amount_str).replace("\xa0", " ").strip()
    # 擷取數字片段（容許千分位與小數點）
    num_match = re.search(r"(\d[\d,\.]*\d|\d)", raw_text)
    if not num_match:
        return default_currency, 0.0, raw_text, 0, False

    val = _parse_numeric_string(num_match.group(1))
    if val is None:
        return default_currency, 0.0, raw_text, 0, False

    pre = raw_text[: num_match.start()].strip()
    post = raw_text[num_match.end() :].strip()
    symbol_part = f"{pre} {post}".strip()

    # 依序從：主字串符號 -> currency_hint 辨識幣別
    detected = _detect_currency_code(symbol_part, bare_dollar_currency=bare_dollar_currency)
    if not detected and currency_hint:
        detected = _detect_currency_code(currency_hint, bare_dollar_currency=bare_dollar_currency)

    if detected:
        currency = detected
        is_known = True
    elif not symbol_part and not (currency_hint or "").strip():
        # 完全沒帶符號的純數字（如綠界 "100"、蜂巢 "300"）才套用預設幣別
        currency = default_currency.upper()
        is_known = True
    else:
        # 帶有符號／外幣文字但完全不在表內 -> 未知幣別防呆：保留原文字，不灌假 TWD！
        unknown_label = (currency_hint or symbol_part).strip().upper()[:10]
        val_txt = f"{int(val)}" if val.is_integer() else f"{val:.2f}"
        return unknown_label, val, f"{unknown_label} {val_txt} [未知幣別]", 0, False

    rate = get_exchange_rate(currency)
    if rate is None:
        val_txt = f"{int(val)}" if val.is_integer() else f"{val:.2f}"
        return currency, val, f"{currency} {val_txt} [未知幣別]", 0, False

    est_twd = int(round(val * rate))
    val_txt = f"{int(val)}" if val.is_integer() else f"{val:.2f}"
    formatted_str = f"{currency} {val_txt}"
    return currency, val, formatted_str, est_twd, is_known


def parse_and_format_amount(
    amount_str: Any,
    default_currency: str = "TWD",
    currency_hint: str = "",
    bare_dollar_currency: str = "USD",
) -> Tuple[str, int]:
    """向下相容介面：回傳 (格式化金額字串, 估算台幣整數)"""
    _cur, _val, formatted_str, est_twd, _known = parse_amount_details(
        amount_str,
        default_currency=default_currency,
        currency_hint=currency_hint,
        bare_dollar_currency=bare_dollar_currency,
    )
    return formatted_str, est_twd


def extract_ecpay_token(raw_input: str) -> str:
    match = re.search(r"([a-fA-F0-9]{32})", raw_input or "")
    return match.group(1) if match else (raw_input or "").strip()


def _extract_yt_channel_id(raw_input: str, session: requests.Session) -> str:
    """從頻道網址、@handle 或影片網址解析出真實的 UC... channelId"""
    if not raw_input:
        return ""
    raw = raw_input.strip()
    m_cid = re.search(r"(UC[\w-]{22})", raw)
    if m_cid:
        return m_cid.group(1)

    target_url = raw
    if not target_url.startswith("http"):
        if target_url.startswith("@"):
            target_url = f"https://www.youtube.com/{target_url}"
        elif len(target_url) == 11 and re.match(r"^[\w-]+$", target_url):
            target_url = f"https://www.youtube.com/watch?v={target_url}"
        else:
            target_url = f"https://www.youtube.com/@{target_url}"
    # 去掉 /live 避免跳轉干擾
    target_url = re.sub(r"/live/?$", "", target_url)

    try:
        r = session.get(target_url, timeout=8)
        for pat in (
            r'"externalId":"(UC[\w-]{22})"',
            r'"channelId":"(UC[\w-]{22})"',
            r'<meta itemprop="identifier" content="(UC[\w-]{22})"',
            r'"browseId":"(UC[\w-]{22})"',
        ):
            m = re.search(pat, r.text)
            if m:
                return m.group(1)
    except Exception as e:
        print(f"[YT] 解析 channelId 失敗: {e}")
    return ""


def _parse_tier_renderers_from_json(data: Any) -> Dict[str, int]:
    """從 YouTube ypc/get_offers 或 ytInitialData 遞迴萃取出所有會員方案名稱與台幣月費"""
    tiers: Dict[str, int] = {}

    def _txt(node: Any) -> str:
        if isinstance(node, str):
            return node.strip()
        if isinstance(node, dict):
            if "simpleText" in node:
                return str(node["simpleText"]).strip()
            if "runs" in node and isinstance(node["runs"], list):
                return "".join(str(r.get("text", "")) for r in node["runs"] if isinstance(r, dict)).strip()
            if "content" in node:
                return str(node["content"]).strip()
        return ""

    def _walk(obj: Any) -> None:
        if isinstance(obj, dict):
            for rk in ("sponsorshipsOfferTierRenderer", "sponsorshipsTierRenderer", "sponsorshipsPerkListRenderer"):
                if rk in obj and isinstance(obj[rk], dict):
                    tr = obj[rk]
                    name = _txt(tr.get("title") or tr.get("tierName") or tr.get("header"))
                    price_raw = _txt(
                        tr.get("pricing")
                        or tr.get("price")
                        or tr.get("priceText")
                        or tr.get("formattedPrice")
                        or (tr.get("purchaseButton") or {}).get("buttonRenderer", {}).get("text")
                    )
                    if name and price_raw:
                        _fmt, twd = parse_and_format_amount(price_raw, default_currency="TWD", bare_dollar_currency="USD")
                        if twd > 0:
                            tiers[name] = twd
            # 也相容新版 viewModel 結構（title + priceText）
            if "tierName" in obj and ("price" in obj or "pricing" in obj):
                name = _txt(obj.get("tierName"))
                price_raw = _txt(obj.get("pricing") or obj.get("price"))
                if name and price_raw:
                    _fmt, twd = parse_and_format_amount(price_raw, default_currency="TWD", bare_dollar_currency="USD")
                    if twd > 0:
                        tiers[name] = twd
            for v in obj.values():
                _walk(v)
        elif isinstance(obj, list):
            for it in obj:
                _walk(it)

    _walk(data)
    return tiers


def fetch_youtube_membership_tiers_detailed(
    raw_input: str,
    cookies_path: str = "",
) -> Tuple[Dict[str, int], str]:
    """
    嘗試從 YouTube 頻道 /join 抓取所有會員方案與價格。
    - 若使用者提供已登入的 Netscape cookies.txt，會帶入標準 SAPISIDHASH 驗證直接抓取完整價格表。
    - 若未登入且 YouTube 回傳權限限制，會清楚回傳狀態說明，不覆蓋已設定的會員價格。
    """
    if not raw_input:
        return {}, "請先輸入 YouTube 頻道網址"

    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": DEFAULT_UA,
            "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8",
        }
    )

    sapisid = ""
    if cookies_path and os.path.exists(cookies_path):
        try:
            import http.cookiejar

            cj = http.cookiejar.MozillaCookieJar(cookies_path)
            cj.load(ignore_discard=True, ignore_expires=True)
            session.cookies.update(cj)
            for ck in cj:
                if ck.name in ("SAPISID", "__Secure-3PAPISID") and "youtube.com" in ck.domain:
                    sapisid = ck.value
                    break
        except Exception as e:
            return {}, f"讀取 cookies.txt 失敗：{e}"

    cid = _extract_yt_channel_id(raw_input, session)
    if not cid:
        return {}, "無法解析 YouTube 頻道 ID，請確認頻道網址是否正確"

    try:
        join_url = f"https://www.youtube.com/channel/{cid}/join"
        r = session.get(join_url, timeout=10)
        if r.status_code != 200:
            return {}, f"無法開啟頻道會員頁 (HTTP {r.status_code})"

        # 1. 先檢查頁面內建 ytInitialData 是否已含方案資訊
        init_m = re.search(r"var ytInitialData = (\{.*?\});</script>", r.text)
        if init_m:
            try:
                direct_tiers = _parse_tier_renderers_from_json(json.loads(init_m.group(1)))
                if direct_tiers:
                    return direct_tiers, f"成功自動抓取 {len(direct_tiers)} 個會員等級！"
            except Exception:
                pass

        # 2. 擷取 ypcGetOffersEndpoint 並呼叫 /youtubei/v1/ypc/get_offers
        api_m = re.search(r'"INNERTUBE_API_KEY":"([^"]+)"', r.text)
        cv_m = re.search(r'"INNERTUBE_CLIENT_VERSION":"([^"]+)"', r.text)
        vd_m = re.search(r'"VISITOR_DATA":"([^"]+)"', r.text)
        pm = re.search(r'"ypcGetOffersEndpoint":\{"params":"([^"]+)"\}', r.text)
        if not (api_m and pm):
            return {}, "此頻道目前似乎未開啟會員功能，或無法取得會員方案參數"

        api_key = api_m.group(1)
        client_ver = cv_m.group(1) if cv_m else "2.20241101.00.00"
        visitor_data = vd_m.group(1) if vd_m else ""
        offer_params = pm.group(1)

        headers = {
            "Origin": "https://www.youtube.com",
            "Referer": join_url,
            "X-Youtube-Client-Name": "1",
            "X-Youtube-Client-Version": client_ver,
        }
        if visitor_data:
            headers["X-Goog-Visitor-Id"] = visitor_data
        if sapisid:
            now_sec = str(int(time.time()))
            digest = hashlib.sha1(f"{now_sec} {sapisid} https://www.youtube.com".encode("utf-8")).hexdigest()
            headers["Authorization"] = f"SAPISIDHASH {now_sec}_{digest}"

        payload = {
            "context": {
                "client": {
                    "clientName": "WEB",
                    "clientVersion": client_ver,
                    "hl": "zh-TW",
                    "gl": "TW",
                    "visitorData": visitor_data,
                }
            },
            "itemParams": offer_params,
        }
        resp = session.post(
            f"https://www.youtube.com/youtubei/v1/ypc/get_offers?key={api_key}",
            json=payload,
            headers=headers,
            timeout=10,
        )
        if resp.status_code == 200:
            tiers = _parse_tier_renderers_from_json(resp.json())
            if tiers:
                return tiers, f"成功自動抓取 {len(tiers)} 個會員等級與價格！"
            return {}, "YouTube 已回應，但未在內容中找到會員等級價格"

        if not sapisid:
            return (
                {},
                "YouTube 限制未登入狀態讀取會員價格表。\n"
                "你可以匯入自己的 YouTube cookies.txt 一鍵自動抓取，或在下方直接新增你的會員等級與價格（設定一次即永久記憶，聊天室也會自動學習新等級名稱）。",
            )
        return {}, f"YouTube 會員價格 API 回應 HTTP {resp.status_code}（請確認 cookies.txt 是否仍有效，或於下方手動編輯）"
    except Exception as e:
        return {}, f"抓取會員方案失敗：{e}"


def fetch_youtube_membership_tiers(raw_input: str, cookies_path: str = "") -> Dict[str, int]:
    """回傳抓取到的 {等級名稱: 台幣月費}；若 YouTube 需要登入則回傳空字典（避免覆蓋已儲存設定）"""
    tiers, _msg = fetch_youtube_membership_tiers_detailed(raw_input, cookies_path=cookies_path)
    return tiers


def resolve_youtube_target(raw_input: str) -> Optional[str]:
    if not raw_input:
        return None
    raw_input = raw_input.strip()
    video_id = None

    if "youtube.com/watch" in raw_input or "youtu.be/" in raw_input or "/live/" in raw_input:
        match = re.search(r"(?:v=|youtu\.be/|/live/)([\w-]{11})", raw_input)
        if match:
            video_id = match.group(1)
    elif "@" in raw_input or any(x in raw_input for x in ("/channel/", "/c/", "/user/")):
        try:
            url = raw_input if raw_input.startswith("http") else f"https://www.youtube.com/{raw_input}"
            if "/live" not in url:
                url = url.rstrip("/") + "/live"

            r = get_http_session().get(url, timeout=6)
            if "watch?v=" in r.url:
                match = re.search(r"v=([\w-]{11})", r.url)
                if match:
                    video_id = match.group(1)
            if not video_id:
                match = re.search(r'"videoId":"([\w-]{11})"', r.text)
                if match:
                    video_id = match.group(1)
        except Exception as e:
            print(f"[YT] 解析頻道網址出錯: {e}")
    elif len(raw_input) == 11 and re.match(r"^[\w-]+$", raw_input):
        video_id = raw_input

    if not video_id:
        return None

    try:
        r = get_http_session().get(f"https://www.youtube.com/watch?v={video_id}", timeout=6)
        if r.status_code != 200:
            return None
        txt = r.text
        # 明確排除尚未開播的排程待機室 / 自由聊天室 / 週表預告 (isUpcoming: true)
        m_vd = re.search(r'"videoDetails"\s*:\s*\{[^}]*?"videoId"\s*:\s*"' + re.escape(video_id) + r'"[^}]*?\}', txt)
        if m_vd and '"isUpcoming":true' in m_vd.group(0):
            return None
        # 僅檢查本影片專屬的 liveBroadcastDetails，避免誤抓側欄推薦的其他直播
        m_lbd = re.search(r'"liveBroadcastDetails"\s*:\s*\{([^}]+)\}', txt)
        if m_lbd:
            lbd_body = m_lbd.group(1)
            if '"isLiveNow":true' in lbd_body and '"endTimestamp"' not in lbd_body:
                return video_id
            return None
        return None
    except Exception:
        # 網路逾時或異常時回傳 None 等 15 秒後重試，絕不盲目連線至未驗證的待機室
        return None


def fetch_youtube_video_title(video_id: str) -> str:
    """多層備援抓取 YouTube 直播/影片真實標題"""
    if not video_id or len(video_id) != 11:
        return ""
    session = get_http_session()

    # 1. oEmbed API（最快最輕量）
    try:
        r = session.get(
            f"https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v={video_id}&format=json",
            timeout=4,
        )
        if r.status_code == 200:
            t = r.json().get("title", "").strip()
            if t and t.lower() != "youtube":
                return t
    except Exception:
        pass

    # 2. 網頁原始碼 og:title / videoDetails / <title>
    try:
        r = session.get(f"https://www.youtube.com/watch?v={video_id}", timeout=5)
        text = r.text
        m_og = re.search(r'<meta\s+property="og:title"\s+content="([^"]+)"', text)
        if m_og:
            t = html.unescape(m_og.group(1)).strip()
            if t and t.lower() != "youtube":
                return t
        m_vd = re.search(r'"videoDetails"\s*:\s*\{[^}]*?"title"\s*:\s*"((?:\\.|[^"\\])*)"', text)
        if m_vd:
            t = json.loads(f'"{m_vd.group(1)}"').strip()
            if t and t.lower() != "youtube":
                return t
        m_title = re.search(r"<title>(.*?)</title>", text)
        if m_title:
            t = html.unescape(m_title.group(1)).replace(" - YouTube", "").strip()
            if t and t.lower() != "youtube":
                return t
    except Exception:
        pass

    # 3. 備援 yt_dlp
    try:
        import yt_dlp

        with yt_dlp.YoutubeDL({"quiet": True, "skip_download": True, "extract_flat": True}) as ydl:
            info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
            t = (info or {}).get("title", "").strip()
            if t:
                return t
    except Exception:
        pass

    return ""


# ==========================================
# 平台向量圖示 (YouTube / Twitch)
# ==========================================
def get_platform_pixmap(platform: str, size: int = 22) -> QPixmap:
    key = f"{platform}_{size}"
    cached = _platform_icon_cache.get(key)
    if cached is not None:
        return cached

    pix = QPixmap(size, size)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing, True)

    if platform == "YouTube":
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#b85c68"))
        h = int(size * 0.72)
        y_off = (size - h) // 2
        p.drawRoundedRect(0, y_off, size, h, size * 0.22, size * 0.22)
        p.setBrush(QColor("#eef1f7"))
        tri = QPolygonF(
            [
                QPointF(size * 0.39, size * 0.32),
                QPointF(size * 0.39, size * 0.68),
                QPointF(size * 0.69, size * 0.50),
            ]
        )
        p.drawPolygon(tri)
    elif platform == "Twitch":
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#876cb5"))
        p.drawRoundedRect(1, 1, size - 2, size - 4, size * 0.2, size * 0.2)
        tail = QPolygonF(
            [
                QPointF(size * 0.25, size - 4),
                QPointF(size * 0.25, size),
                QPointF(size * 0.48, size - 4),
            ]
        )
        p.drawPolygon(tail)
        p.setBrush(QColor("#eef1f7"))
        eye_w = max(2, int(size * 0.11))
        eye_h = max(4, int(size * 0.30))
        p.drawRect(int(size * 0.35), int(size * 0.28), eye_w, eye_h)
        p.drawRect(int(size * 0.58), int(size * 0.28), eye_w, eye_h)

    p.end()
    _platform_icon_cache.set(key, pix)
    return pix


def get_platform_icon(platform: str, size: int = 22) -> QIcon:
    return QIcon(get_platform_pixmap(platform, size))


# ==========================================
# 測試用極簡雙色動物頭像產生器（與系統雙色 ICON 統一風格）
# ==========================================
_ANIMAL_AVATAR_THEMES = (
    # (bg_top, bg_bot, primary, fill_alpha, kind)
    ("#1d2436", "#141824", "#9cb8f0", 52, "cat"),
    ("#261f36", "#171324", "#c7b3eb", 52, "bunny"),
    ("#1a2b25", "#121d19", "#8fd4ae", 52, "bear"),
    ("#2e261c", "#1c1712", "#e8cf94", 52, "paw"),
    ("#1b2a33", "#121c22", "#92cde6", 52, "bird"),
)


def get_pretty_test_avatar(seed: int = 0) -> str:
    """產生並快取極簡雙色動物向量測試頭像（256x256 PNG，零網路延遲、與介面雙色風格一致）"""
    cache_dir = os.path.abspath(os.path.join(EMOTE_CACHE_DIR, "test_avatars"))
    os.makedirs(cache_dir, exist_ok=True)
    idx = abs(int(seed)) % len(_ANIMAL_AVATAR_THEMES)
    out_path = os.path.join(cache_dir, f"animal_duotone_v2_{idx}.png").replace("\\", "/")
    if os.path.exists(out_path):
        return out_path

    bg0, bg1, primary_hex, fill_alpha, kind = _ANIMAL_AVATAR_THEMES[idx]
    S = 256
    pix = QPixmap(S, S)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing, True)

    # 1. 柔和深色底漸層
    bg_g = QLinearGradient(0, 0, S, S)
    bg_g.setColorAt(0.0, QColor(bg0))
    bg_g.setColorAt(1.0, QColor(bg1))
    p.fillRect(0, 0, S, S, bg_g)

    primary = QColor(primary_hex)
    fill_col = QColor(primary)
    fill_col.setAlpha(fill_alpha)
    stroke_pen = QPen(primary, 9.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(stroke_pen)
    p.setBrush(fill_col)

    if kind == "cat":
        # 極簡雙色貓咪剪影（無五官、純幾何線條＋柔霧填色）
        cat = QPainterPath()
        cat.moveTo(64, 118)
        cat.lineTo(68, 66)
        cat.lineTo(106, 94)
        cat.quadTo(128, 88, 150, 94)
        cat.lineTo(188, 66)
        cat.lineTo(192, 118)
        cat.cubicTo(202, 168, 174, 198, 128, 198)
        cat.cubicTo(82, 198, 54, 168, 64, 118)
        cat.closeSubpath()
        p.drawPath(cat)
        # 簡約鬍鬚線
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(primary, 6.5, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(44, 146), QPointF(72, 150))
        p.drawLine(QPointF(48, 166), QPointF(74, 162))
        p.drawLine(QPointF(212, 146), QPointF(184, 150))
        p.drawLine(QPointF(208, 166), QPointF(182, 162))

    elif kind == "bunny":
        # 極簡雙色兔耳輪廓
        p.drawRoundedRect(QRectF(80, 44, 34, 88), 17, 17)
        p.drawRoundedRect(QRectF(142, 44, 34, 88), 17, 17)
        p.drawEllipse(QRectF(66, 108, 124, 96))

    elif kind == "bear":
        # 極簡雙色小熊輪廓
        p.drawEllipse(QPointF(80, 86), 24, 24)
        p.drawEllipse(QPointF(176, 86), 24, 24)
        p.drawEllipse(QRectF(62, 86, 132, 112))
        # 簡約鼻吻小橢圓
        p.setPen(QPen(primary, 6.5, Qt.SolidLine, Qt.RoundCap))
        p.drawEllipse(QRectF(104, 138, 48, 32))

    elif kind == "paw":
        # 極簡雙色貓掌／熊掌圖示
        for cx, cy, rx, ry in (
            (72, 112, 17, 22),
            (108, 82, 18, 24),
            (148, 82, 18, 24),
            (184, 112, 17, 22),
        ):
            p.drawEllipse(QPointF(cx, cy), rx, ry)
        pad = QPainterPath()
        pad.moveTo(128, 122)
        pad.cubicTo(164, 122, 184, 154, 172, 180)
        pad.cubicTo(162, 198, 140, 192, 128, 186)
        pad.cubicTo(116, 192, 94, 198, 84, 180)
        pad.cubicTo(72, 154, 92, 122, 128, 122)
        pad.closeSubpath()
        p.drawPath(pad)

    else:
        # 極簡雙色小鳥剪影
        bird = QPainterPath()
        bird.moveTo(64, 162)
        bird.cubicTo(72, 108, 104, 78, 144, 80)
        bird.cubicTo(168, 82, 182, 96, 186, 112)
        bird.lineTo(206, 120)
        bird.lineTo(186, 132)
        bird.cubicTo(176, 174, 138, 194, 88, 186)
        bird.lineTo(54, 192)
        bird.closeSubpath()
        p.drawPath(bird)
        # 翅膀弧線
        p.setBrush(Qt.NoBrush)
        wing = QPainterPath()
        wing.moveTo(106, 136)
        wing.quadTo(132, 158, 158, 136)
        p.drawPath(wing)

    p.end()
    try:
        pix.save(out_path, "PNG")
    except Exception:
        return ""
    return out_path


# ==========================================
# YT 表情符號自動下載與本地快取
# ==========================================
EMOTE_CACHE_DIR = "emotes_cache"
_emote_lock = threading.Lock()
_downloading_emotes: set = set()


def get_local_emote_path(url: str) -> Optional[str]:
    """若貼圖已下載則回傳本地路徑；尚未下載則背景原子下載並先回傳 None"""
    if not url:
        return None
    os.makedirs(EMOTE_CACHE_DIR, exist_ok=True)
    h = hashlib.md5(url.encode("utf-8")).hexdigest()
    local_path = os.path.abspath(os.path.join(EMOTE_CACHE_DIR, f"{h}.png")).replace("\\", "/")

    if os.path.exists(local_path):
        return local_path

    should_dl = False
    with _emote_lock:
        if url not in _downloading_emotes:
            _downloading_emotes.add(url)
            should_dl = True

    if should_dl:
        def _dl():
            try:
                r = get_http_session().get(url, timeout=5)
                if r.status_code == 200 and r.content:
                    tmp = f"{local_path}.tmp"
                    with open(tmp, "wb") as f:
                        f.write(r.content)
                    os.replace(tmp, local_path)
            except Exception:
                pass
            finally:
                with _emote_lock:
                    _downloading_emotes.discard(url)

        threading.Thread(target=_dl, daemon=True).start()

    return None


# ==========================================
# 抓取 YouTube 頻道儀表板資訊
# ==========================================
def fetch_youtube_channel_info(raw_input: str) -> Dict[str, str]:
    res = {
        "name": "尚未連線頻道",
        "subs": "-",
        "videos": "-",
        "views": "-",
        "avatar": "",
        "banner": "",
    }
    if not raw_input or not raw_input.strip():
        return res

    raw = raw_input.strip()
    if raw.startswith("http"):
        base_url = re.sub(r"/(live|videos|streams|about|featured)/?$", "", raw.split("?")[0].rstrip("/"))
        about_url = base_url + "/about"
    elif "@" in raw:
        handle = raw if raw.startswith("@") else f"@{raw.split('@')[-1].split('/')[0]}"
        about_url = f"https://www.youtube.com/{handle}/about"
    else:
        return res

    try:
        r = get_http_session().get(about_url, timeout=6)
        text = r.text

        m_name = re.search(r'"channelMetadataRenderer":\{"title":"((?:\\.|[^"\\])*)"', text)
        if m_name:
            res["name"] = json.loads(f'"{m_name.group(1)}"')

        m_av = re.search(r'"channelMetadataRenderer".*?"avatar":\{"thumbnails":\[\{"url":"(https://[^"]+)"', text)
        if m_av:
            res["avatar"] = m_av.group(1)

        m_banner = re.search(
            r'"banner":\{"imageBannerViewModel":\{"image":\{"sources":\[\{"url":"(https://[^"]+)"',
            text,
        )
        if not m_banner:
            m_banner = re.search(r'"tvBanner":\{"thumbnails":\[\{"url":"(https://[^"]+)"', text)
        if m_banner:
            res["banner"] = m_banner.group(1)

        m_sub = re.search(r'"subscriberCountText":"([^"]+)"', text)
        if m_sub:
            res["subs"] = m_sub.group(1).replace(" 位訂閱者", "").replace(" subscribers", "").strip()

        m_vid = re.search(r'"videoCountText":"([^"]+)"', text)
        if m_vid:
            res["videos"] = m_vid.group(1).replace(" 部影片", "").replace(" videos", "").strip()

        m_view = re.search(r'"viewCountText":"([^"]+)"', text)
        if m_view:
            res["views"] = (
                m_view.group(1).replace("觀看次數：", "").replace("次", "").replace(" views", "").strip()
            )
    except Exception as e:
        print(f"[YT] 抓取頻道資訊失敗: {e}")

    return res
