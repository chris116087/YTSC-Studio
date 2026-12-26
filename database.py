import json
import sqlite3
import threading
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple


# 柔和莫蘭迪觀眾彩色標籤色盤：(背景色, 邊框色, 文字色)
DEFAULT_TAG_PALETTE: Dict[str, Tuple[str, str, str]] = {
    "繪師": ("#2b223b", "#59457a", "#d2bef2"),
    "剪輯師": ("#1c2d3b", "#395e7a", "#9cd1f2"),
    "MOD": ("#1b3329", "#376b55", "#93dab4"),
    "贊助者": ("#362a19", "#6e5530", "#ebd294"),
    "常客": ("#212b40", "#425882", "#a8c4f5"),
    "VIP": ("#38212b", "#704055", "#eba6b8"),
    "朋友": ("#1f3033", "#3e6269", "#98d6de"),
}

_FALLBACK_TAG_PALETTE: List[Tuple[str, str, str]] = [
    ("#212b40", "#425882", "#a8c4f5"),
    ("#2b223b", "#59457a", "#d2bef2"),
    ("#1b3329", "#376b55", "#93dab4"),
    ("#362a19", "#6e5530", "#ebd294"),
    ("#38212b", "#704055", "#eba6b8"),
    ("#1f3033", "#3e6269", "#98d6de"),
]


def parse_viewer_tags(raw: str) -> List[str]:
    if not raw:
        return []
    txt = str(raw).strip()
    if not txt:
        return []
    if txt.startswith("["):
        try:
            arr = json.loads(txt)
            if isinstance(arr, list):
                return [str(x).strip() for x in arr if str(x).strip()]
        except ValueError:
            pass
    return [t.strip() for t in txt.split(",") if t.strip()]


def get_tag_style_colors(tag: str, custom_colors: Optional[Dict[str, str]] = None) -> Tuple[str, str, str]:
    """回傳指定標籤的 (bg_hex, border_hex, text_hex)"""
    if custom_colors and tag in custom_colors:
        hex_c = str(custom_colors[tag]).strip()
        if hex_c.startswith("#") and len(hex_c) == 7:
            try:
                r = int(hex_c[1:3], 16)
                g = int(hex_c[3:5], 16)
                b = int(hex_c[5:7], 16)
                bg = f"#{max(18, r // 5 + 14):02x}{max(18, g // 5 + 14):02x}{max(22, b // 5 + 18):02x}"
                bd = f"#{max(40, r // 2):02x}{max(40, g // 2):02x}{max(45, b // 2):02x}"
                fg = f"#{min(245, int(r * 0.75 + 65)):02x}{min(245, int(g * 0.75 + 65)):02x}{min(245, int(b * 0.75 + 65)):02x}"
                return (bg, bd, fg)
            except ValueError:
                pass
    if tag in DEFAULT_TAG_PALETTE:
        return DEFAULT_TAG_PALETTE[tag]
    idx = sum(ord(ch) for ch in tag) % len(_FALLBACK_TAG_PALETTE)
    return _FALLBACK_TAG_PALETTE[idx]


class AudienceDatabase:
    def __init__(self, db_path: str = "audience.db"):
        self.db_path = db_path
        self.lock = threading.Lock()
        self._closed = False
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._init_tables()

    def _init_tables(self) -> None:
        with self.lock:
            cur = self.conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA synchronous=NORMAL;")
            cur.execute("PRAGMA busy_timeout=5000;")

            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS viewers (
                    viewer_key TEXT PRIMARY KEY,
                    viewer_id TEXT NOT NULL,
                    platform TEXT NOT NULL,
                    latest_name TEXT DEFAULT '',
                    avatar_url TEXT DEFAULT '',
                    first_seen TEXT NOT NULL,
                    last_seen TEXT NOT NULL,
                    total_twd INTEGER DEFAULT 0,
                    msg_count INTEGER DEFAULT 0,
                    remark TEXT DEFAULT ''
                )
                """
            )

            # 相容舊版資料庫自動遷移 remark / 會員標籤 / 彩色標籤欄位
            for alter_sql in (
                "ALTER TABLE viewers ADD COLUMN remark TEXT DEFAULT ''",
                "ALTER TABLE viewers ADD COLUMN is_member INTEGER DEFAULT 0",
                "ALTER TABLE viewers ADD COLUMN member_tier TEXT DEFAULT ''",
                "ALTER TABLE viewers ADD COLUMN member_months INTEGER DEFAULT 0",
                "ALTER TABLE viewers ADD COLUMN tags TEXT DEFAULT ''",
            ):
                try:
                    cur.execute(alter_sql)
                except sqlite3.OperationalError:
                    pass

            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    title TEXT DEFAULT '',
                    thumb_url TEXT DEFAULT '',
                    start_time TEXT NOT NULL
                )
                """
            )

            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    viewer_key TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    message TEXT DEFAULT '',
                    is_donation INTEGER DEFAULT 0,
                    event_type TEXT DEFAULT 'chat',
                    amount_str TEXT DEFAULT '',
                    est_twd INTEGER DEFAULT 0
                )
                """
            )

            cur.execute("CREATE INDEX IF NOT EXISTS idx_viewers_last_seen ON viewers(last_seen DESC);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_sessions_start_time ON sessions(start_time DESC);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_msg_viewer ON messages(viewer_key, timestamp DESC);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_msg_session ON messages(session_id, timestamp ASC);")

            # 直播場次簽到表（支援場次制累積簽到、連續簽到 Streak 與里程碑稱號）
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS checkin_sessions (
                    session_id TEXT PRIMARY KEY,
                    seq_order INTEGER NOT NULL,
                    title TEXT DEFAULT '',
                    started_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS checkin_records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    viewer_key TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    display_name TEXT DEFAULT '',
                    platform TEXT DEFAULT '',
                    avatar_url TEXT DEFAULT '',
                    is_member INTEGER DEFAULT 0,
                    rank_in_session INTEGER DEFAULT 1,
                    total_after INTEGER DEFAULT 1,
                    streak_after INTEGER DEFAULT 1,
                    milestone_title TEXT DEFAULT '',
                    checked_in_at TEXT NOT NULL,
                    UNIQUE(viewer_key, session_id)
                )
                """
            )
            cur.execute("CREATE INDEX IF NOT EXISTS idx_chk_viewer ON checkin_records(viewer_key, id DESC);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_chk_session ON checkin_records(session_id, rank_in_session ASC);")

            # 觀眾時光膠囊資料表（跨場次記憶回信）
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS time_capsules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    viewer_key TEXT NOT NULL,
                    display_name TEXT DEFAULT '',
                    platform TEXT DEFAULT 'YouTube',
                    avatar_url TEXT DEFAULT '',
                    message TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    unlock_at TEXT NOT NULL,
                    delay_days INTEGER DEFAULT 7,
                    status TEXT DEFAULT 'sealed',
                    opened_at TEXT DEFAULT ''
                )
                """
            )
            cur.execute("CREATE INDEX IF NOT EXISTS idx_capsule_due ON time_capsules(viewer_key, status, unlock_at);")

            # 自動從歷史 messages 補標曾購買會員的觀眾
            cur.execute(
                """
                UPDATE viewers
                SET is_member = 1,
                    member_tier = CASE WHEN COALESCE(member_tier, '') = '' THEN '會員' ELSE member_tier END,
                    member_months = CASE WHEN COALESCE(member_months, 0) < 1 THEN 1 ELSE member_months END
                WHERE is_member = 0
                  AND viewer_key IN (
                      SELECT DISTINCT viewer_key FROM messages WHERE event_type = 'milestone'
                  )
                """
            )
            self.conn.commit()

    def upsert_session(
        self,
        session_id: str,
        title: str,
        thumb_url: str = "",
        start_time: Optional[str] = None,
    ) -> None:
        if not session_id or self._closed:
            return
        now_str = start_time or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self.lock:
            if self._closed:
                return
            try:
                cur = self.conn.cursor()
                cur.execute("SELECT title, thumb_url FROM sessions WHERE session_id = ?", (session_id,))
                row = cur.fetchone()
                if row is None:
                    cur.execute(
                        "INSERT INTO sessions (session_id, title, thumb_url, start_time) VALUES (?, ?, ?, ?)",
                        (session_id, title or session_id, thumb_url or "", now_str),
                    )
                else:
                    is_real_title = bool(
                        title
                        and not title.startswith("YouTube 直播 (")
                        and title != "未分類收益 / 本機紀錄"
                    )
                    new_title = title if is_real_title else (row["title"] or title)
                    new_thumb = thumb_url or row["thumb_url"]
                    cur.execute(
                        "UPDATE sessions SET title = ?, thumb_url = ? WHERE session_id = ?",
                        (new_title, new_thumb, session_id),
                    )
                self.conn.commit()
            except sqlite3.Error as e:
                self.conn.rollback()
                print(f"[DB] upsert_session error: {e}")

    def record_message(
        self,
        platform: str,
        viewer_id: str,
        name: str,
        avatar_url: str,
        session_id: str,
        session_title: str,
        session_thumb: str,
        timestamp: str,
        message: str,
        is_donation: bool = False,
        event_type: str = "chat",
        amount_str: str = "",
        est_twd: int = 0,
        is_member: bool = False,
        member_tier: str = "",
        member_months: int = 0,
    ) -> bool:
        if not viewer_id or platform not in ("YouTube", "Twitch") or self._closed:
            return False

        viewer_key = f"{platform}_{viewer_id}"
        ts = timestamp or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        sid = session_id or ts[:10]
        twd_val = int(est_twd or 0)
        mem_flag = 1 if (is_member or event_type == "milestone") else 0
        mem_tier = (member_tier or "").strip() or ("會員" if mem_flag else "")
        mem_months = int(member_months or 0)
        if mem_flag and mem_months < 1:
            mem_months = 1

        with self.lock:
            if self._closed:
                return False
            try:
                cur = self.conn.cursor()

                cur.execute("SELECT 1 FROM sessions WHERE session_id = ?", (sid,))
                if cur.fetchone() is None:
                    cur.execute(
                        "INSERT INTO sessions (session_id, title, thumb_url, start_time) VALUES (?, ?, ?, ?)",
                        (sid, session_title or "未分類直播", session_thumb or "", ts),
                    )

                cur.execute(
                    "SELECT avatar_url, is_member, member_tier, member_months FROM viewers WHERE viewer_key = ?",
                    (viewer_key,),
                )
                v_row = cur.fetchone()
                is_new = v_row is None

                if is_new:
                    cur.execute(
                        """
                        INSERT INTO viewers (
                            viewer_key, viewer_id, platform, latest_name, avatar_url,
                            first_seen, last_seen, total_twd, msg_count,
                            is_member, member_tier, member_months
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                        """,
                        (
                            viewer_key,
                            viewer_id,
                            platform,
                            name or viewer_id,
                            avatar_url or "",
                            ts,
                            ts,
                            twd_val,
                            mem_flag,
                            mem_tier,
                            mem_months,
                        ),
                    )
                else:
                    final_avatar = avatar_url if avatar_url else v_row["avatar_url"]
                    old_is_mem = int(v_row["is_member"] or 0)
                    old_tier = (v_row["member_tier"] or "").strip()
                    old_months = int(v_row["member_months"] or 0)

                    new_is_mem = 1 if (old_is_mem or mem_flag) else 0
                    # 保留更具體的等級名稱（不被泛稱「會員」蓋掉）
                    generic_tiers = ("", "會員", "Member", "贈送會員", "Twitch 訂閱")
                    if mem_tier and (mem_tier not in generic_tiers or old_tier in ("", "會員", "Member")):
                        new_tier = mem_tier
                    else:
                        new_tier = old_tier or ("會員" if new_is_mem else "")
                    new_months = max(old_months, mem_months)

                    cur.execute(
                        """
                        UPDATE viewers
                        SET latest_name = ?,
                            avatar_url = ?,
                            last_seen = ?,
                            total_twd = total_twd + ?,
                            msg_count = msg_count + 1,
                            is_member = ?,
                            member_tier = ?,
                            member_months = ?
                        WHERE viewer_key = ?
                        """,
                        (
                            name or viewer_id,
                            final_avatar,
                            ts,
                            twd_val,
                            new_is_mem,
                            new_tier,
                            new_months,
                            viewer_key,
                        ),
                    )

                cur.execute(
                    """
                    INSERT INTO messages (
                        viewer_key, session_id, timestamp, message,
                        is_donation, event_type, amount_str, est_twd
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        viewer_key,
                        sid,
                        ts,
                        message or "",
                        1 if is_donation else 0,
                        event_type or "chat",
                        amount_str or "",
                        twd_val,
                    ),
                )

                self.conn.commit()
                return is_new
            except sqlite3.Error as e:
                self.conn.rollback()
                print(f"[DB] record_message error: {e}")
                return False

    def import_vod_messages_batch(
        self,
        session_id: str,
        session_title: str,
        session_thumb: str,
        messages_list: List[Dict],
    ) -> Tuple[int, int]:
        """
        將 VOD 補檔抓到的所有聊天留言批次寫入 SQLite（單一交易極速寫入 + 嚴格去重）。
        回傳：(新增留言筆數, 新增觀眾人數)
        """
        if not session_id or not messages_list or self._closed:
            return 0, 0

        valid_ts = [m.get("timestamp", "") for m in messages_list if m.get("timestamp")]
        earliest_ts = min(valid_ts) if valid_ts else datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        inserted_msgs = 0
        new_viewers = 0
        generic_tiers = ("", "會員", "Member", "贈送會員", "Twitch 訂閱")

        with self.lock:
            if self._closed:
                return 0, 0
            try:
                cur = self.conn.cursor()

                # 1. 確保 sessions 紀錄存在，且 start_time 取較早的 VOD 開播時間
                cur.execute("SELECT title, thumb_url, start_time FROM sessions WHERE session_id = ?", (session_id,))
                s_row = cur.fetchone()
                if s_row is None:
                    cur.execute(
                        "INSERT INTO sessions (session_id, title, thumb_url, start_time) VALUES (?, ?, ?, ?)",
                        (session_id, session_title or session_id, session_thumb or "", earliest_ts),
                    )
                else:
                    best_start = min(s_row["start_time"], earliest_ts) if s_row["start_time"] else earliest_ts
                    is_real_title = bool(
                        session_title
                        and not session_title.startswith("YouTube VOD (")
                        and not session_title.startswith("YouTube 直播 (")
                    )
                    best_title = session_title if is_real_title else (s_row["title"] or session_title)
                    best_thumb = session_thumb or s_row["thumb_url"]
                    cur.execute(
                        "UPDATE sessions SET title = ?, thumb_url = ?, start_time = ? WHERE session_id = ?",
                        (best_title, best_thumb, best_start, session_id),
                    )

                # 2. 讀取該場既有訊息簽章做去重（允許重複補檔絕不重複記數）
                cur.execute(
                    "SELECT viewer_key, timestamp, message FROM messages WHERE session_id = ?",
                    (session_id,),
                )
                existing_sigs = {
                    (r["viewer_key"], (r["timestamp"] or "")[:19], r["message"] or "")
                    for r in cur.fetchall()
                }

                # 3. 逐筆寫入不重複訊息並暫存每位觀眾的增量
                viewer_cache: Dict[str, dict] = {}
                touched_keys = set()

                for m in messages_list:
                    platform = m.get("platform") or "YouTube"
                    viewer_id = str(m.get("viewer_id") or "").strip()
                    if not viewer_id or platform not in ("YouTube", "Twitch"):
                        continue
                    vkey = f"{platform}_{viewer_id}"
                    ts = m.get("timestamp") or earliest_ts
                    msg_txt = m.get("message") or ""
                    sig = (vkey, ts[:19], msg_txt)
                    if sig in existing_sigs:
                        continue
                    existing_sigs.add(sig)

                    is_don = 1 if m.get("is_donation") else 0
                    ev_type = m.get("event_type") or "chat"
                    amt_str = m.get("amount_str") or ""
                    twd_val = int(m.get("est_twd") or 0)
                    mem_flag = 1 if (m.get("is_member") or ev_type == "milestone") else 0
                    mem_tier = (m.get("member_tier") or "").strip() or ("會員" if mem_flag else "")
                    mem_months = int(m.get("member_months") or 0)
                    if mem_flag and mem_months < 1:
                        mem_months = 1

                    cur.execute(
                        """
                        INSERT INTO messages (
                            viewer_key, session_id, timestamp, message,
                            is_donation, event_type, amount_str, est_twd
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (vkey, session_id, ts, msg_txt, is_don, ev_type, amt_str, twd_val),
                    )
                    inserted_msgs += 1
                    touched_keys.add(vkey)

                    if vkey not in viewer_cache:
                        cur.execute(
                            "SELECT latest_name, avatar_url, first_seen, last_seen, total_twd, msg_count, is_member, member_tier, member_months FROM viewers WHERE viewer_key = ?",
                            (vkey,),
                        )
                        vr = cur.fetchone()
                        if vr is None:
                            new_viewers += 1
                            viewer_cache[vkey] = {
                                "exists": False,
                                "viewer_id": viewer_id,
                                "platform": platform,
                                "latest_name": m.get("name") or viewer_id,
                                "avatar_url": m.get("avatar") or "",
                                "first_seen": ts,
                                "last_seen": ts,
                                "total_twd": 0,
                                "msg_count": 0,
                                "is_member": 0,
                                "member_tier": "",
                                "member_months": 0,
                            }
                        else:
                            viewer_cache[vkey] = {
                                "exists": True,
                                "viewer_id": viewer_id,
                                "platform": platform,
                                "latest_name": vr["latest_name"] or m.get("name") or viewer_id,
                                "avatar_url": vr["avatar_url"] or m.get("avatar") or "",
                                "first_seen": vr["first_seen"] or ts,
                                "last_seen": vr["last_seen"] or ts,
                                "total_twd": int(vr["total_twd"] or 0),
                                "msg_count": int(vr["msg_count"] or 0),
                                "is_member": int(vr["is_member"] or 0),
                                "member_tier": (vr["member_tier"] or "").strip(),
                                "member_months": int(vr["member_months"] or 0),
                            }

                    vc = viewer_cache[vkey]
                    if ts < vc["first_seen"]:
                        vc["first_seen"] = ts
                    if ts >= vc["last_seen"]:
                        vc["last_seen"] = ts
                        if m.get("name"):
                            vc["latest_name"] = m["name"]
                        if m.get("avatar"):
                            vc["avatar_url"] = m["avatar"]
                    elif not vc["avatar_url"] and m.get("avatar"):
                        vc["avatar_url"] = m["avatar"]

                    vc["msg_count"] += 1
                    vc["total_twd"] += twd_val
                    if mem_flag:
                        vc["is_member"] = 1
                        if mem_tier and (mem_tier not in generic_tiers or vc["member_tier"] in ("", "會員", "Member")):
                            vc["member_tier"] = mem_tier
                        elif not vc["member_tier"]:
                            vc["member_tier"] = "會員"
                        vc["member_months"] = max(vc["member_months"], mem_months)

                # 4. 一次寫回所有變動的 viewers
                for vkey in touched_keys:
                    vc = viewer_cache[vkey]
                    if not vc["exists"]:
                        cur.execute(
                            """
                            INSERT INTO viewers (
                                viewer_key, viewer_id, platform, latest_name, avatar_url,
                                first_seen, last_seen, total_twd, msg_count,
                                is_member, member_tier, member_months
                            )
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                vkey,
                                vc["viewer_id"],
                                vc["platform"],
                                vc["latest_name"],
                                vc["avatar_url"],
                                vc["first_seen"],
                                vc["last_seen"],
                                vc["total_twd"],
                                vc["msg_count"],
                                vc["is_member"],
                                vc["member_tier"],
                                vc["member_months"],
                            ),
                        )
                    else:
                        cur.execute(
                            """
                            UPDATE viewers
                            SET latest_name = ?,
                                avatar_url = ?,
                                first_seen = ?,
                                last_seen = ?,
                                total_twd = ?,
                                msg_count = ?,
                                is_member = ?,
                                member_tier = ?,
                                member_months = ?
                            WHERE viewer_key = ?
                            """,
                            (
                                vc["latest_name"],
                                vc["avatar_url"],
                                vc["first_seen"],
                                vc["last_seen"],
                                vc["total_twd"],
                                vc["msg_count"],
                                vc["is_member"],
                                vc["member_tier"],
                                vc["member_months"],
                                vkey,
                            ),
                        )

                self.conn.commit()
                return inserted_msgs, new_viewers
            except sqlite3.Error as e:
                self.conn.rollback()
                print(f"[DB] import_vod_messages_batch error: {e}")
                return 0, 0

    def update_viewer_avatar(self, platform: str, viewer_id: str, avatar_url: str) -> None:
        if not viewer_id or not avatar_url or self._closed:
            return
        viewer_key = f"{platform}_{viewer_id}"
        with self.lock:
            if self._closed:
                return
            try:
                self.conn.execute(
                    "UPDATE viewers SET avatar_url = ? WHERE viewer_key = ?",
                    (avatar_url, viewer_key),
                )
                self.conn.commit()
            except sqlite3.Error as e:
                self.conn.rollback()
                print(f"[DB] update_viewer_avatar error: {e}")

    def update_viewer_remark(self, viewer_key: str, remark: str) -> None:
        if not viewer_key or self._closed:
            return
        with self.lock:
            if self._closed:
                return
            try:
                self.conn.execute(
                    "UPDATE viewers SET remark = ? WHERE viewer_key = ?",
                    (remark.strip(), viewer_key),
                )
                self.conn.commit()
            except sqlite3.Error as e:
                self.conn.rollback()
                print(f"[DB] update_viewer_remark error: {e}")

    def update_viewer_member(
        self,
        viewer_key: str,
        is_member: bool,
        member_tier: str = "",
        member_months: int = 0,
    ) -> None:
        if not viewer_key or self._closed:
            return
        tier = (member_tier or "").strip() if is_member else ""
        months = max(1, int(member_months or 1)) if is_member else 0
        with self.lock:
            if self._closed:
                return
            try:
                self.conn.execute(
                    "UPDATE viewers SET is_member = ?, member_tier = ?, member_months = ? WHERE viewer_key = ?",
                    (1 if is_member else 0, tier or ("會員" if is_member else ""), months, viewer_key),
                )
                self.conn.commit()
            except sqlite3.Error as e:
                self.conn.rollback()
                print(f"[DB] update_viewer_member error: {e}")

    def backfill_members_from_revenue(self, revenue_records: List[Dict]) -> int:
        """根據歷史 revenue_data.json 中曾加入／續訂會員的紀錄，自動幫 audience.db 內已存在的觀眾補上會員標籤"""
        if not revenue_records or self._closed:
            return 0
        member_info: Dict[str, Tuple[str, int]] = {}
        for r in revenue_records:
            if r.get("is_test", False):
                continue
            if r.get("event_type") == "milestone":
                clean_n = str(r.get("name") or "").lstrip("@").strip().lower()
                if not clean_n:
                    continue
                tier = (r.get("member_tier") or "").strip() or ("Twitch 訂閱" if r.get("source") == "Twitch" else "會員")
                months = int(r.get("milestone_months") or 1)
                prev = member_info.get(clean_n)
                if prev is None:
                    member_info[clean_n] = (tier, months)
                else:
                    best_tier = tier if tier not in ("", "會員") else prev[0]
                    member_info[clean_n] = (best_tier, max(prev[1], months))
        if not member_info:
            return 0

        updated_cnt = 0
        with self.lock:
            if self._closed:
                return 0
            cur = self.conn.cursor()
            cur.execute("SELECT viewer_key, latest_name, is_member, member_tier, member_months FROM viewers")
            for row in cur.fetchall():
                clean_n = str(row["latest_name"] or "").lstrip("@").strip().lower()
                if clean_n in member_info:
                    tier, months = member_info[clean_n]
                    old_mem = int(row["is_member"] or 0)
                    old_tier = (row["member_tier"] or "").strip()
                    old_months = int(row["member_months"] or 0)
                    new_tier = old_tier if old_tier not in ("", "會員") else tier
                    new_months = max(old_months, months)
                    if not old_mem or new_tier != old_tier or new_months != old_months:
                        cur.execute(
                            "UPDATE viewers SET is_member = 1, member_tier = ?, member_months = ? WHERE viewer_key = ?",
                            (new_tier, new_months, row["viewer_key"]),
                        )
                        updated_cnt += 1
            if updated_cnt > 0:
                self.conn.commit()
        return updated_cnt

    def get_recent_sessions(self, days: int = 30) -> List[Dict]:
        """取得最近 N 天內的直播場次（依開播時間由新到舊）"""
        if self._closed:
            return []
        cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
        with self.lock:
            if self._closed:
                return []
            cur = self.conn.cursor()
            cur.execute(
                """
                SELECT session_id, title, thumb_url, start_time
                FROM sessions
                WHERE start_time >= ?
                ORDER BY start_time DESC
                """,
                (cutoff,),
            )
            return [dict(r) for r in cur.fetchall()]

    def get_session_messages(
        self,
        session_id: str,
        keyword: str = "",
        platform_filter: str = "全部平台",
        donations_only: bool = False,
    ) -> List[Dict]:
        """依場次讀取完整聊天／斗內紀錄（支援關鍵字與平台過濾）"""
        if not session_id or self._closed:
            return []
        with self.lock:
            if self._closed:
                return []
            cur = self.conn.cursor()
            sql = """
                SELECT m.*, v.platform, v.latest_name, v.avatar_url, COALESCE(v.remark, '') AS remark
                FROM messages m
                LEFT JOIN viewers v ON m.viewer_key = v.viewer_key
                WHERE m.session_id = ?
            """
            params: List = [session_id]
            if donations_only:
                sql += " AND (m.is_donation = 1 OR m.est_twd > 0)"
            if platform_filter in ("YouTube", "Twitch"):
                sql += " AND v.platform = ?"
                params.append(platform_filter)
            if keyword:
                kw = f"%{keyword.lower()}%"
                sql += " AND (LOWER(COALESCE(v.latest_name, '')) LIKE ? OR LOWER(COALESCE(v.remark, '')) LIKE ? OR LOWER(COALESCE(m.message, '')) LIKE ?)"
                params.extend([kw, kw, kw])
            sql += " ORDER BY m.timestamp DESC, m.id DESC"
            cur.execute(sql, params)
            return [dict(r) for r in cur.fetchall()]

    def get_session_chat_stats(self, session_id: str) -> Tuple[int, int]:
        """回傳指定場次的 (總訊息數, 不重複發言觀眾數)"""
        if not session_id or self._closed:
            return 0, 0
        with self.lock:
            if self._closed:
                return 0, 0
            cur = self.conn.cursor()
            cur.execute(
                "SELECT COUNT(*) AS cnt, COUNT(DISTINCT viewer_key) AS uniq FROM messages WHERE session_id = ?",
                (session_id,),
            )
            row = cur.fetchone()
            return (int(row["cnt"]), int(row["uniq"])) if row else (0, 0)

    def get_all_viewers(
        self,
        platform_filter: str = "全部平台",
        keyword: str = "",
        days: int = 30,
        sort_by: str = "last_seen",
        members_only: bool = False,
        tag_filter: str = "",
    ) -> List[Dict]:
        """取得觀眾清單並同步附帶『近 N 天活躍看台率』、彩色標籤與歷史總出席場次"""
        if self._closed:
            return []
        cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
        with self.lock:
            if self._closed:
                return []
            cur = self.conn.cursor()

            # 1. 近 N 天內有紀錄的直播場次
            cur.execute("SELECT session_id FROM sessions WHERE start_time >= ?", (cutoff,))
            recent_sids = [r["session_id"] for r in cur.fetchall()]
            recent_total = len(recent_sids)

            # 2. 每位觀眾的歷史出席場次數
            cur.execute("SELECT viewer_key, COUNT(DISTINCT session_id) AS cnt FROM messages GROUP BY viewer_key")
            total_att_map = {r["viewer_key"]: int(r["cnt"]) for r in cur.fetchall()}

            # 3. 每位觀眾在近 N 天場次的出席次數
            recent_att_map: Dict[str, int] = {}
            if recent_sids:
                placeholders = ",".join("?" for _ in recent_sids)
                cur.execute(
                    f"""
                    SELECT viewer_key, COUNT(DISTINCT session_id) AS cnt
                    FROM messages
                    WHERE session_id IN ({placeholders})
                    GROUP BY viewer_key
                    """,
                    recent_sids,
                )
                recent_att_map = {r["viewer_key"]: int(r["cnt"]) for r in cur.fetchall()}

            # 4. 查詢觀眾基本資料
            sql = "SELECT * FROM viewers WHERE 1=1"
            params: List[str] = []
            if platform_filter in ("YouTube", "Twitch"):
                sql += " AND platform = ?"
                params.append(platform_filter)
            if members_only:
                sql += " AND COALESCE(is_member, 0) = 1"
            if keyword:
                kw = f"%{keyword.lower()}%"
                sql += (
                    " AND (LOWER(latest_name) LIKE ? OR LOWER(COALESCE(remark, '')) LIKE ? "
                    "OR LOWER(COALESCE(member_tier, '')) LIKE ? OR LOWER(COALESCE(tags, '')) LIKE ?)"
                )
                params.extend([kw, kw, kw, kw])
            sql += " ORDER BY last_seen DESC"
            cur.execute(sql, params)
            rows = [dict(r) for r in cur.fetchall()]

        filtered_rows = []
        tf = (tag_filter or "").strip()
        for r in rows:
            vk = r["viewer_key"]
            tags_list = parse_viewer_tags(r.get("tags", ""))
            if tf and tf not in tags_list:
                continue
            r["tags_list"] = tags_list
            rec_att = recent_att_map.get(vk, 0)
            tot_att = total_att_map.get(vk, 0)
            pct = round((rec_att / recent_total) * 100) if recent_total > 0 else 0
            r["recent_attended"] = rec_att
            r["recent_total_sessions"] = recent_total
            r["attendance_pct"] = min(100, pct)
            r["total_attended"] = tot_att
            filtered_rows.append(r)

        if sort_by == "attendance":
            filtered_rows.sort(key=lambda x: (x["attendance_pct"], x["recent_attended"], x["msg_count"]), reverse=True)
        elif sort_by == "total_twd":
            filtered_rows.sort(key=lambda x: (x["total_twd"], x["attendance_pct"]), reverse=True)
        elif sort_by == "msg_count":
            filtered_rows.sort(key=lambda x: (x["msg_count"], x["attendance_pct"]), reverse=True)
        return filtered_rows

    def get_viewer_detail(self, viewer_key: str, days: int = 30) -> Optional[Dict]:
        if not viewer_key or self._closed:
            return None
        cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
        with self.lock:
            if self._closed:
                return None
            cur = self.conn.cursor()
            cur.execute("SELECT * FROM viewers WHERE viewer_key = ?", (viewer_key,))
            v = cur.fetchone()
            if not v:
                return None

            cur.execute(
                """
                SELECT m.*, s.title AS session_title, s.thumb_url AS session_thumb, s.start_time AS session_start
                FROM messages m
                LEFT JOIN sessions s ON m.session_id = s.session_id
                WHERE m.viewer_key = ?
                ORDER BY m.timestamp ASC
                """,
                (viewer_key,),
            )
            rows = [dict(r) for r in cur.fetchall()]

            cur.execute("SELECT session_id, title, start_time FROM sessions WHERE start_time >= ? ORDER BY start_time DESC", (cutoff,))
            recent_sessions = [dict(r) for r in cur.fetchall()]
            cur.execute("SELECT COUNT(*) AS cnt FROM sessions")
            all_total_sessions = int(cur.fetchone()["cnt"])

        sessions_map: Dict[str, Dict] = {}
        for r in rows:
            sid = r["session_id"]
            if sid not in sessions_map:
                sessions_map[sid] = {
                    "session_id": sid,
                    "title": r["session_title"] or f"直播 ({sid})",
                    "thumb_url": r["session_thumb"] or "",
                    "start_time": r["session_start"] or r["timestamp"],
                    "session_twd": 0,
                    "messages": [],
                }
            sessions_map[sid]["session_twd"] += int(r.get("est_twd") or 0)
            sessions_map[sid]["messages"].append(r)

        attended_sids = set(sessions_map.keys())
        recent_total = len(recent_sessions)
        recent_attended = sum(1 for rs in recent_sessions if rs["session_id"] in attended_sids)
        recent_pct = min(100, round((recent_attended / recent_total) * 100)) if recent_total > 0 else 0

        recent_breakdown = [
            {
                "session_id": rs["session_id"],
                "title": rs["title"] or rs["session_id"],
                "start_time": rs["start_time"],
                "attended": rs["session_id"] in attended_sids,
            }
            for rs in recent_sessions
        ]

        session_list = sorted(sessions_map.values(), key=lambda x: x["start_time"], reverse=True)
        v_dict = dict(v)
        v_dict["tags_list"] = parse_viewer_tags(v_dict.get("tags", ""))
        return {
            "viewer": v_dict,
            "sessions": session_list,
            "attendance": {
                "days": days,
                "recent_attended": recent_attended,
                "recent_total": recent_total,
                "recent_pct": recent_pct,
                "total_attended": len(attended_sids),
                "all_total_sessions": all_total_sessions,
                "recent_breakdown": recent_breakdown,
            },
        }

    def update_donation_amount(
        self,
        session_id: str,
        timestamp: str,
        viewer_name: str,
        old_est_twd: int,
        new_amount_str: str,
        new_est_twd: int,
    ) -> bool:
        """手動修正單筆斗內金額時，同步更新 SQLite messages 與該觀眾的歷史 total_twd"""
        if self._closed or not timestamp:
            return False
        clean_target = (viewer_name or "").lstrip("@").strip().lower()
        with self.lock:
            if self._closed:
                return False
            cur = self.conn.cursor()
            cur.execute(
                """
                SELECT m.id, m.viewer_key, m.est_twd, v.latest_name
                FROM messages m
                LEFT JOIN viewers v ON m.viewer_key = v.viewer_key
                WHERE m.is_donation = 1 AND substr(m.timestamp, 1, 16) = ?
                """,
                (timestamp[:16],),
            )
            candidates = cur.fetchall()
            matched = None
            for row in candidates:
                r_name = (row["latest_name"] or "").lstrip("@").strip().lower()
                if r_name == clean_target and int(row["est_twd"] or 0) == int(old_est_twd):
                    matched = row
                    break
            if matched is None:
                for row in candidates:
                    r_name = (row["latest_name"] or "").lstrip("@").strip().lower()
                    if r_name == clean_target:
                        matched = row
                        break
            if matched is None:
                return False

            cur.execute(
                "UPDATE messages SET amount_str = ?, est_twd = ? WHERE id = ?",
                (new_amount_str, int(new_est_twd), matched["id"]),
            )
            # 重新從 messages 彙總該觀眾的正確 total_twd，絕不產生加減誤差
            cur.execute(
                "SELECT COALESCE(SUM(est_twd), 0) AS s FROM messages WHERE viewer_key = ? AND is_donation = 1",
                (matched["viewer_key"],),
            )
            recalc_twd = int(cur.fetchone()["s"])
            cur.execute(
                "UPDATE viewers SET total_twd = ? WHERE viewer_key = ?",
                (recalc_twd, matched["viewer_key"]),
            )
            self.conn.commit()
            return True

    def get_viewer_chat_card_info(self, viewer_key: str, days: int = 30) -> Optional[Dict]:
        """供實況主監看聊天室即時查詢單一觀眾的備註、會員身分、初見、總斗內與 30 天看台率"""
        if not viewer_key or self._closed:
            return None
        cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
        with self.lock:
            if self._closed:
                return None
            cur = self.conn.cursor()
            cur.execute("SELECT * FROM viewers WHERE viewer_key = ?", (viewer_key,))
            v = cur.fetchone()
            if not v:
                return None
            cur.execute("SELECT session_id FROM sessions WHERE start_time >= ?", (cutoff,))
            recent_sids = {r["session_id"] for r in cur.fetchall()}
            recent_total = len(recent_sids)
            recent_attended = 0
            if recent_total > 0:
                cur.execute("SELECT DISTINCT session_id FROM messages WHERE viewer_key = ?", (viewer_key,))
                attended_sids = {r["session_id"] for r in cur.fetchall()}
                recent_attended = len(attended_sids & recent_sids)
            att_pct = min(100, round((recent_attended / recent_total) * 100)) if recent_total > 0 else 0
            out = dict(v)
            out["tags_list"] = parse_viewer_tags(out.get("tags", ""))
            out["recent_attended"] = recent_attended
            out["recent_total"] = recent_total
            out["attendance_pct"] = att_pct
            return out

    def peek_viewer_gap_days(self, viewer_key: str, current_ts: str = "") -> Optional[int]:
        """在寫入新留言前先查詢該觀眾距離上次出現已隔幾天（新觀眾回傳 None）"""
        if not viewer_key or self._closed:
            return None
        with self.lock:
            if self._closed:
                return None
            cur = self.conn.cursor()
            cur.execute("SELECT last_seen FROM viewers WHERE viewer_key = ?", (viewer_key,))
            row = cur.fetchone()
            if not row or not row["last_seen"]:
                return None
            prev_str = str(row["last_seen"])[:19]
        try:
            prev_dt = datetime.strptime(prev_str[:10], "%Y-%m-%d")
            now_dt = datetime.strptime((current_ts or datetime.now().strftime("%Y-%m-%d"))[:10], "%Y-%m-%d")
            return max(0, (now_dt - prev_dt).days)
        except ValueError:
            return None

    def update_viewer_tags(self, viewer_key: str, tags: List[str]) -> bool:
        """更新觀眾的彩色標籤清單"""
        if not viewer_key or self._closed:
            return False
        cleaned = []
        seen = set()
        for t in tags or []:
            s = str(t).strip()
            if s and s not in seen:
                seen.add(s)
                cleaned.append(s)
        raw = json.dumps(cleaned, ensure_ascii=False) if cleaned else ""
        with self.lock:
            if self._closed:
                return False
            try:
                self.conn.execute("UPDATE viewers SET tags = ? WHERE viewer_key = ?", (raw, viewer_key))
                self.conn.commit()
                return True
            except sqlite3.Error as e:
                self.conn.rollback()
                print(f"[DB] update_viewer_tags error: {e}")
                return False

    def get_all_distinct_tags(self) -> List[str]:
        """取得資料庫內已使用過的所有不重複觀眾標籤"""
        if self._closed:
            return []
        with self.lock:
            if self._closed:
                return []
            cur = self.conn.cursor()
            cur.execute("SELECT tags FROM viewers WHERE COALESCE(tags, '') != ''")
            tag_set = set()
            for r in cur.fetchall():
                for t in parse_viewer_tags(r["tags"]):
                    tag_set.add(t)
        return sorted(tag_set)

    def get_session_summary_stats(self, session_id: str) -> Dict:
        """彙總指定場次完整互動統計，供『下播戰報卡』繪製圖片使用"""
        if not session_id or self._closed:
            return {}
        with self.lock:
            if self._closed:
                return {}
            cur = self.conn.cursor()
            cur.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,))
            s_row = cur.fetchone()
            cur.execute(
                """
                SELECT m.viewer_key, m.timestamp, m.message, m.is_donation, m.est_twd,
                       v.latest_name, v.first_seen, COALESCE(v.is_member, 0) AS is_member
                FROM messages m
                LEFT JOIN viewers v ON m.viewer_key = v.viewer_key
                WHERE m.session_id = ?
                ORDER BY m.timestamp ASC
                """,
                (session_id,),
            )
            msgs = [dict(r) for r in cur.fetchall()]

        total_msgs = len(msgs)
        uniq_vkeys = set()
        member_vkeys = set()
        new_vkeys = set()
        chatter_counts: Dict[str, Tuple[str, int]] = {}
        minute_buckets: Dict[str, int] = {}

        first_ts = msgs[0]["timestamp"] if msgs else (s_row["start_time"] if s_row else "")
        last_ts = msgs[-1]["timestamp"] if msgs else first_ts
        sess_date = (first_ts or "")[:10]

        for m in msgs:
            vk = m["viewer_key"]
            uniq_vkeys.add(vk)
            if m.get("is_member"):
                member_vkeys.add(vk)
            fs = (m.get("first_seen") or "")[:10]
            if fs and sess_date and fs == sess_date:
                new_vkeys.add(vk)
            nm = (m.get("latest_name") or "Viewer").lstrip("@")
            old_nm, old_c = chatter_counts.get(vk, (nm, 0))
            chatter_counts[vk] = (nm or old_nm, old_c + 1)
            ts = m.get("timestamp") or ""
            if len(ts) >= 16:
                mk = ts[:16]
                minute_buckets[mk] = minute_buckets.get(mk, 0) + 1

        # 計算開播時長（分鐘）
        duration_mins = 0
        try:
            if len(first_ts) >= 19 and len(last_ts) >= 19:
                t0 = datetime.strptime(first_ts[:19], "%Y-%m-%d %H:%M:%S")
                t1 = datetime.strptime(last_ts[:19], "%Y-%m-%d %H:%M:%S")
                duration_mins = max(1, int((t1 - t0).total_seconds() // 60))
        except ValueError:
            pass

        sorted_minutes = sorted(minute_buckets.items(), key=lambda x: x[0])
        peak_min, peak_cnt = max(sorted_minutes, key=lambda x: x[1]) if sorted_minutes else ("", 0)
        top_chatters = sorted(chatter_counts.values(), key=lambda x: x[1], reverse=True)[:5]

        return {
            "session_id": session_id,
            "title": (s_row["title"] if s_row else "") or f"直播 ({session_id})",
            "thumb_url": (s_row["thumb_url"] if s_row else "") or "",
            "start_time": first_ts,
            "end_time": last_ts,
            "duration_mins": duration_mins,
            "total_msgs": total_msgs,
            "unique_viewers": len(uniq_vkeys),
            "new_viewers": len(new_vkeys),
            "member_viewers": len(member_vkeys),
            "minute_series": sorted_minutes,
            "peak_minute": peak_min,
            "peak_count": peak_cnt,
            "top_chatters": top_chatters,
        }

    def backup_to_file(self, dest_path: str) -> None:
        """使用 SQLite 原生 Online Backup API 安全製作一致性備份檔，直播中也能無鎖執行"""
        with self.lock:
            if self._closed:
                return
            dst = sqlite3.connect(dest_path)
            try:
                self.conn.backup(dst)
            finally:
                dst.close()

    def update_viewer_first_seen(self, viewer_key: str, new_first_seen: str) -> bool:
        """手動更改觀眾的初次見面日期時間"""
        if not viewer_key or not new_first_seen or self._closed:
            return False
        ts = new_first_seen.strip()
        if len(ts) == 10:
            ts = f"{ts} 00:00:00"
        with self.lock:
            if self._closed:
                return False
            try:
                self.conn.execute(
                    "UPDATE viewers SET first_seen = ? WHERE viewer_key = ?",
                    (ts, viewer_key),
                )
                self.conn.commit()
                return True
            except sqlite3.Error as e:
                self.conn.rollback()
                print(f"[DB] update_viewer_first_seen error: {e}")
                return False

    def recalc_viewer_first_seen(self, viewer_key: str) -> Optional[str]:
        """自動掃描該觀眾於 messages 表中最早的一則留言時間，並回調更新 viewers.first_seen"""
        if not viewer_key or self._closed:
            return None
        with self.lock:
            if self._closed:
                return None
            try:
                cur = self.conn.cursor()
                cur.execute(
                    "SELECT MIN(timestamp) AS min_ts FROM messages WHERE viewer_key = ? AND timestamp != ''",
                    (viewer_key,),
                )
                row = cur.fetchone()
                min_ts = (row["min_ts"] or "").strip() if row else ""
                if not min_ts:
                    return None
                cur.execute(
                    "UPDATE viewers SET first_seen = ? WHERE viewer_key = ?",
                    (min_ts, viewer_key),
                )
                self.conn.commit()
                return min_ts
            except sqlite3.Error as e:
                self.conn.rollback()
                print(f"[DB] recalc_viewer_first_seen error: {e}")
                return None

    def recalc_all_first_seen(self) -> int:
        """批次掃描所有觀眾最早一則歷史留言，回調更新所有不一致的 first_seen，回傳更新人數"""
        if self._closed:
            return 0
        with self.lock:
            if self._closed:
                return 0
            try:
                cur = self.conn.cursor()
                cur.execute(
                    """
                    SELECT v.viewer_key, v.first_seen, MIN(m.timestamp) AS min_ts
                    FROM viewers v
                    JOIN messages m ON m.viewer_key = v.viewer_key
                    WHERE m.timestamp != ''
                    GROUP BY v.viewer_key
                    """
                )
                updates = []
                for r in cur.fetchall():
                    min_ts = (r["min_ts"] or "").strip()
                    old_ts = (r["first_seen"] or "").strip()
                    if min_ts and min_ts != old_ts:
                        updates.append((min_ts, r["viewer_key"]))
                if updates:
                    cur.executemany("UPDATE viewers SET first_seen = ? WHERE viewer_key = ?", updates)
                    self.conn.commit()
                return len(updates)
            except sqlite3.Error as e:
                self.conn.rollback()
                print(f"[DB] recalc_all_first_seen error: {e}")
                return 0

    def delete_viewer(self, viewer_key: str) -> None:
        if not viewer_key or self._closed:
            return
        with self.lock:
            if self._closed:
                return
            try:
                self.conn.execute("DELETE FROM messages WHERE viewer_key = ?", (viewer_key,))
                self.conn.execute("DELETE FROM checkin_records WHERE viewer_key = ?", (viewer_key,))
                self.conn.execute("DELETE FROM viewers WHERE viewer_key = ?", (viewer_key,))
                self.conn.commit()
            except sqlite3.Error as e:
                self.conn.rollback()
                print(f"[DB] delete_viewer error: {e}")

    # ==========================================
    # 直播場次簽到系統（場次制累積 / 連續簽到 Streak / 漸進里程碑稱號 / 排行榜）
    # ==========================================
    @staticmethod
    def _resolve_milestone_progress(total_count: int, milestones: Optional[List[dict]] = None) -> dict:
        """計算漸進式里程碑階級、目前稱號、本次是否解鎖與下一階目標。"""
        empty = {
            "title_badge": "",
            "milestone_unlocked": False,
            "milestone_threshold": 0,
            "milestone_tier": 0,
            "milestone_level": 0,
            "milestone_total": 0,
            "prev_threshold": 0,
            "next_threshold": 0,
            "next_title": "",
        }
        if not milestones:
            return empty
        valid: List[Tuple[int, str]] = []
        for m in milestones:
            try:
                th = int(m.get("count", 0) or 0)
                tl = str(m.get("title") or "").strip()
                if th > 0 and tl:
                    valid.append((th, tl))
            except Exception:
                continue
        valid.sort(key=lambda x: x[0])
        if not valid:
            return empty

        n_ms = len(valid)
        if total_count <= 0:
            empty["milestone_total"] = n_ms
            empty["next_threshold"] = valid[0][0]
            empty["next_title"] = valid[0][1]
            return empty

        best_title = ""
        unlocked = False
        unlocked_th = 0
        level_idx = 0
        prev_th = 0
        next_th = 0
        next_title = ""

        for idx, (th, tl) in enumerate(valid, 1):
            if total_count >= th:
                best_title = tl
                level_idx = idx
                prev_th = th
                if total_count == th:
                    unlocked = True
                    unlocked_th = th
            elif next_th == 0:
                next_th = th
                next_title = tl

        if level_idx <= 0:
            tier = 0
        elif n_ms <= 5:
            tier = level_idx
        else:
            tier = 1 + int(round((level_idx - 1) * 4.0 / max(1, n_ms - 1)))
        tier = max(0, min(5, tier))

        return {
            "title_badge": best_title,
            "milestone_unlocked": unlocked,
            "milestone_threshold": unlocked_th,
            "milestone_tier": tier,
            "milestone_level": level_idx,
            "milestone_total": n_ms,
            "prev_threshold": prev_th,
            "next_threshold": next_th,
            "next_title": next_title,
        }

    @classmethod
    def _resolve_milestone_badge(cls, total_count: int, milestones: Optional[List[dict]] = None) -> Tuple[str, bool, int]:
        """回傳 (目前最高稱號, 是否剛好於本次解鎖里程碑, 本次解鎖門檻)。"""
        prog = cls._resolve_milestone_progress(total_count, milestones)
        return prog["title_badge"], prog["milestone_unlocked"], prog["milestone_threshold"]

    def count_unsynced_audience_sessions(self) -> int:
        """回傳觀眾管理（messages）中有紀錄、但尚未同步進 checkin_sessions 的歷史場次數。"""
        if self._closed:
            return 0
        with self.lock:
            if self._closed:
                return 0
            try:
                cur = self.conn.cursor()
                cur.execute(
                    """
                    SELECT COUNT(DISTINCT m.session_id) AS cnt
                    FROM messages m
                    WHERE m.session_id IS NOT NULL AND m.session_id != ''
                      AND NOT EXISTS (
                          SELECT 1 FROM checkin_sessions cs WHERE cs.session_id = m.session_id
                      )
                    """
                )
                row = cur.fetchone()
                return int(row["cnt"] or 0) if row else 0
            except sqlite3.Error:
                return 0

    def sync_checkins_from_audience_history(self, milestones: Optional[List[dict]] = None) -> dict:
        """
        從觀眾管理資料庫（sessions + messages + viewers）回補歷史簽到紀錄，並依時間軸
        重新計算每位觀眾的真實累積場次、連續簽到 (Streak)、本場順位與漸進里程碑稱號。
        完全冪等（重複執行不會重複計數），並保留任何已存在的手動簽到場次。
        """
        empty = {"sessions_total": 0, "sessions_added": 0, "records_added": 0, "total_records": 0, "total_viewers": 0}
        if self._closed:
            return empty
        with self.lock:
            if self._closed:
                return empty
            try:
                cur = self.conn.cursor()

                # 1. 蒐集所有歷史場次（messages/sessions 與現有 checkin_sessions 聯集）
                sess_map: Dict[str, dict] = {}
                cur.execute("SELECT session_id, title, started_at FROM checkin_sessions")
                existing_sids = set()
                for r in cur.fetchall():
                    sid = str(r["session_id"] or "").strip()
                    if sid:
                        existing_sids.add(sid)
                        sess_map[sid] = {
                            "session_id": sid,
                            "title": str(r["title"] or sid),
                            "started_at": str(r["started_at"] or ""),
                        }

                cur.execute(
                    """
                    SELECT m.session_id,
                           MIN(m.timestamp) AS first_ts,
                           COALESCE(s.title, '') AS s_title,
                           COALESCE(s.start_time, '') AS s_start
                    FROM messages m
                    LEFT JOIN sessions s ON s.session_id = m.session_id
                    WHERE m.session_id IS NOT NULL AND m.session_id != ''
                    GROUP BY m.session_id
                    """
                )
                msg_sids: List[str] = []
                sessions_added = 0
                for r in cur.fetchall():
                    sid = str(r["session_id"] or "").strip()
                    if not sid:
                        continue
                    msg_sids.append(sid)
                    started = str(r["s_start"] or r["first_ts"] or "").strip()
                    title = str(r["s_title"] or "").strip() or sid
                    if sid not in sess_map:
                        sessions_added += 1
                        sess_map[sid] = {"session_id": sid, "title": title, "started_at": started}
                    else:
                        if not sess_map[sid]["started_at"] or (started and started < sess_map[sid]["started_at"]):
                            sess_map[sid]["started_at"] = started
                        if sess_map[sid]["title"] == sid and title != sid:
                            sess_map[sid]["title"] = title

                if not sess_map:
                    return empty

                # 2. 依時間軸重新編排 checkin_sessions 的嚴格遞增 seq_order
                ordered_sessions = sorted(
                    sess_map.values(),
                    key=lambda x: (x["started_at"] or "9999-99-99", x["session_id"]),
                )
                seq_by_sid: Dict[str, int] = {}
                for seq_idx, sinfo in enumerate(ordered_sessions, 1):
                    sid = sinfo["session_id"]
                    seq_by_sid[sid] = seq_idx
                    if sid in existing_sids:
                        cur.execute(
                            "UPDATE checkin_sessions SET seq_order = ?, title = ?, started_at = ? WHERE session_id = ?",
                            (seq_idx, sinfo["title"], sinfo["started_at"] or datetime.now().strftime("%Y-%m-%d %H:%M:%S"), sid),
                        )
                    else:
                        cur.execute(
                            "INSERT INTO checkin_sessions (session_id, seq_order, title, started_at) VALUES (?, ?, ?, ?)",
                            (sid, seq_idx, sinfo["title"], sinfo["started_at"] or datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
                        )

                # 3. 從 messages 補齊各場次缺少的觀眾簽到（每人每場取最早一次發言）
                records_added = 0
                for sid in msg_sids:
                    cur.execute(
                        "SELECT viewer_key FROM checkin_records WHERE session_id = ?",
                        (sid,),
                    )
                    already = {str(r["viewer_key"]) for r in cur.fetchall()}

                    cur.execute(
                        """
                        SELECT m.viewer_key,
                               MIN(m.timestamp) AS first_ts,
                               COALESCE(v.latest_name, m.viewer_key) AS display_name,
                               COALESCE(v.platform, 'YouTube') AS platform,
                               COALESCE(v.avatar_url, '') AS avatar_url,
                               COALESCE(v.is_member, 0) AS is_member
                        FROM messages m
                        LEFT JOIN viewers v ON v.viewer_key = m.viewer_key
                        WHERE m.session_id = ?
                        GROUP BY m.viewer_key
                        ORDER BY MIN(m.id) ASC
                        """,
                        (sid,),
                    )
                    for r in cur.fetchall():
                        vkey = str(r["viewer_key"] or "").strip()
                        if not vkey or vkey in already:
                            continue
                        already.add(vkey)
                        cur.execute(
                            """
                            INSERT INTO checkin_records (
                                viewer_key, session_id, display_name, platform, avatar_url, is_member,
                                rank_in_session, total_after, streak_after, milestone_title, checked_in_at
                            ) VALUES (?, ?, ?, ?, ?, ?, 1, 1, 1, '', ?)
                            """,
                            (
                                vkey,
                                sid,
                                str(r["display_name"] or vkey),
                                str(r["platform"] or "YouTube"),
                                str(r["avatar_url"] or ""),
                                int(r["is_member"] or 0),
                                str(r["first_ts"] or sess_map[sid]["started_at"] or datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
                            ),
                        )
                        records_added += 1

                # 4. 依時間順序重算所有紀錄的 rank_in_session / total_after / streak_after / milestone_title
                viewer_total: Dict[str, int] = {}
                viewer_last_seq: Dict[str, int] = {}
                viewer_streak: Dict[str, int] = {}
                total_records = 0

                for sinfo in ordered_sessions:
                    sid = sinfo["session_id"]
                    cur_seq = seq_by_sid[sid]
                    cur.execute(
                        """
                        SELECT id, viewer_key
                        FROM checkin_records
                        WHERE session_id = ?
                        ORDER BY checked_in_at ASC, id ASC
                        """,
                        (sid,),
                    )
                    s_rows = cur.fetchall()
                    for rk, r in enumerate(s_rows, 1):
                        rec_id = int(r["id"])
                        vkey = str(r["viewer_key"])
                        prev_tot = viewer_total.get(vkey, 0)
                        new_tot = prev_tot + 1
                        if viewer_last_seq.get(vkey, -999) == cur_seq - 1:
                            new_st = viewer_streak.get(vkey, 0) + 1
                        else:
                            new_st = 1
                        viewer_total[vkey] = new_tot
                        viewer_last_seq[vkey] = cur_seq
                        viewer_streak[vkey] = new_st
                        badge, _, _ = self._resolve_milestone_badge(new_tot, milestones)
                        cur.execute(
                            """
                            UPDATE checkin_records
                            SET rank_in_session = ?, total_after = ?, streak_after = ?, milestone_title = ?
                            WHERE id = ?
                            """,
                            (rk, new_tot, new_st, badge, rec_id),
                        )
                        total_records += 1

                self.conn.commit()
                return {
                    "sessions_total": len(ordered_sessions),
                    "sessions_added": sessions_added,
                    "records_added": records_added,
                    "total_records": total_records,
                    "total_viewers": len(viewer_total),
                }
            except sqlite3.Error as e:
                self.conn.rollback()
                print(f"[DB] sync_checkins_from_audience_history error: {e}")
                return empty

    def record_session_checkin(
        self,
        viewer_key: str,
        session_id: str,
        session_title: str = "",
        display_name: str = "",
        platform: str = "YouTube",
        avatar_url: str = "",
        is_member: bool = False,
        milestones: Optional[List[dict]] = None,
    ) -> Optional[dict]:
        """
        記錄觀眾在本場次的首次簽到；若本場已簽到過則回傳 None。
        依直播場次順序自動計算：本場第 N 位、累積簽到場次、連續簽到 (Streak) 與里程碑稱號。
        """
        if not viewer_key or not session_id or self._closed:
            return None
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self.lock:
            if self._closed:
                return None
            try:
                cur = self.conn.cursor()
                cur.execute(
                    "SELECT 1 FROM checkin_records WHERE viewer_key = ? AND session_id = ?",
                    (viewer_key, session_id),
                )
                if cur.fetchone() is not None:
                    return None

                # 確保本場次存在於 checkin_sessions 並擁有嚴格遞增的場次序號 seq_order
                cur.execute("SELECT seq_order FROM checkin_sessions WHERE session_id = ?", (session_id,))
                srow = cur.fetchone()
                if srow is not None:
                    cur_seq = int(srow["seq_order"])
                    if session_title:
                        cur.execute(
                            "UPDATE checkin_sessions SET title = CASE WHEN title = '' THEN ? ELSE title END WHERE session_id = ?",
                            (session_title, session_id),
                        )
                else:
                    cur.execute("SELECT COALESCE(MAX(seq_order), 0) AS mx FROM checkin_sessions")
                    cur_seq = int(cur.fetchone()["mx"]) + 1
                    cur.execute(
                        "INSERT INTO checkin_sessions (session_id, seq_order, title, started_at) VALUES (?, ?, ?, ?)",
                        (session_id, cur_seq, session_title or session_id, now_str),
                    )

                # 查詢該觀眾過往簽到總數、最高連簽與最近一場的序號
                cur.execute(
                    """
                    SELECT COUNT(*) AS cnt, COALESCE(MAX(streak_after), 0) AS max_st
                    FROM checkin_records
                    WHERE viewer_key = ?
                    """,
                    (viewer_key,),
                )
                agg = cur.fetchone()
                prev_total = int(agg["cnt"] or 0)
                prev_max_streak = int(agg["max_st"] or 0)

                cur.execute(
                    """
                    SELECT r.streak_after, s.seq_order
                    FROM checkin_records r
                    JOIN checkin_sessions s ON s.session_id = r.session_id
                    WHERE r.viewer_key = ?
                    ORDER BY s.seq_order DESC
                    LIMIT 1
                    """,
                    (viewer_key,),
                )
                last_row = cur.fetchone()
                if last_row is not None and int(last_row["seq_order"]) == cur_seq - 1:
                    new_streak = int(last_row["streak_after"] or 1) + 1
                else:
                    new_streak = 1

                new_total = prev_total + 1
                max_streak = max(prev_max_streak, new_streak)

                cur.execute(
                    "SELECT COUNT(*) AS cnt FROM checkin_records WHERE session_id = ?",
                    (session_id,),
                )
                rank_in_session = int(cur.fetchone()["cnt"] or 0) + 1

                prog = self._resolve_milestone_progress(new_total, milestones)
                title_badge = prog["title_badge"]
                unlocked = prog["milestone_unlocked"]
                unlocked_th = prog["milestone_threshold"]

                cur.execute(
                    """
                    INSERT INTO checkin_records (
                        viewer_key, session_id, display_name, platform, avatar_url, is_member,
                        rank_in_session, total_after, streak_after, milestone_title, checked_in_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        viewer_key,
                        session_id,
                        display_name or viewer_key,
                        platform or "YouTube",
                        avatar_url or "",
                        1 if is_member else 0,
                        rank_in_session,
                        new_total,
                        new_streak,
                        title_badge,
                        now_str,
                    ),
                )
                self.conn.commit()
                return {
                    "viewer_key": viewer_key,
                    "session_id": session_id,
                    "display_name": display_name or viewer_key,
                    "platform": platform or "YouTube",
                    "avatar_url": avatar_url or "",
                    "is_member": bool(is_member),
                    "rank_in_session": rank_in_session,
                    "total_checkins": new_total,
                    "streak": new_streak,
                    "max_streak": max_streak,
                    "title_badge": title_badge,
                    "milestone_unlocked": unlocked,
                    "milestone_threshold": unlocked_th,
                    "milestone_tier": prog["milestone_tier"],
                    "milestone_level": prog["milestone_level"],
                    "milestone_total": prog["milestone_total"],
                    "prev_threshold": prog["prev_threshold"],
                    "next_threshold": prog["next_threshold"],
                    "next_title": prog["next_title"],
                    "checked_in_at": now_str,
                }
            except sqlite3.Error as e:
                self.conn.rollback()
                print(f"[DB] record_session_checkin error: {e}")
                return None

    def get_viewer_checkin_stats(
        self,
        viewer_key: str,
        milestones: Optional[List[dict]] = None,
    ) -> dict:
        empty = {
            "total_checkins": 0,
            "current_streak": 0,
            "max_streak": 0,
            "last_session_id": "",
            "last_checked_in_at": "",
            "title_badge": "",
        }
        if not viewer_key or self._closed:
            return empty
        with self.lock:
            if self._closed:
                return empty
            cur = self.conn.cursor()
            cur.execute(
                """
                SELECT COUNT(*) AS cnt, COALESCE(MAX(streak_after), 0) AS max_st
                FROM checkin_records
                WHERE viewer_key = ?
                """,
                (viewer_key,),
            )
            agg = cur.fetchone()
            total = int(agg["cnt"] or 0) if agg else 0
            if total <= 0:
                return empty
            max_st = int(agg["max_st"] or 0)

            cur.execute("SELECT COALESCE(MAX(seq_order), 0) AS mx FROM checkin_sessions")
            latest_seq = int(cur.fetchone()["mx"] or 0)

            cur.execute(
                """
                SELECT r.session_id, r.streak_after, r.checked_in_at, r.milestone_title, s.seq_order
                FROM checkin_records r
                JOIN checkin_sessions s ON s.session_id = r.session_id
                WHERE r.viewer_key = ?
                ORDER BY s.seq_order DESC
                LIMIT 1
                """,
                (viewer_key,),
            )
            last = cur.fetchone()
            last_seq = int(last["seq_order"]) if last else 0
            # 若最近一次簽到就在目前場次或上一場次，連續紀錄仍延續；若已斷簽超過 1 場則目前連續歸 0
            cur_streak = int(last["streak_after"] or 0) if (last and latest_seq - last_seq <= 1) else 0
            prog = self._resolve_milestone_progress(total, milestones)
            badge = prog["title_badge"]
            if not badge and last:
                badge = str(last["milestone_title"] or "")
            return {
                "total_checkins": total,
                "current_streak": cur_streak,
                "max_streak": max_st,
                "last_session_id": str(last["session_id"] or "") if last else "",
                "last_checked_in_at": str(last["checked_in_at"] or "") if last else "",
                "title_badge": badge,
                "milestone_tier": prog["milestone_tier"],
                "milestone_level": prog["milestone_level"],
                "milestone_total": prog["milestone_total"],
                "prev_threshold": prog["prev_threshold"],
                "next_threshold": prog["next_threshold"],
                "next_title": prog["next_title"],
            }

    def get_session_checkins(self, session_id: str, milestones: Optional[List[dict]] = None) -> List[dict]:
        if not session_id or self._closed:
            return []
        with self.lock:
            if self._closed:
                return []
            cur = self.conn.cursor()
            cur.execute(
                """
                SELECT r.viewer_key, r.display_name, r.platform, r.avatar_url, r.is_member,
                       r.rank_in_session, r.total_after, r.streak_after, r.milestone_title, r.checked_in_at,
                       v.latest_name, v.remark
                FROM checkin_records r
                LEFT JOIN viewers v ON v.viewer_key = r.viewer_key
                WHERE r.session_id = ?
                ORDER BY r.rank_in_session ASC
                """,
                (session_id,),
            )
            out: List[dict] = []
            for row in cur.fetchall():
                total = int(row["total_after"] or 1)
                prog = self._resolve_milestone_progress(total, milestones)
                badge = prog["title_badge"]
                if not badge:
                    badge = str(row["milestone_title"] or "")
                out.append({
                    "viewer_key": row["viewer_key"],
                    "display_name": (row["latest_name"] or row["display_name"] or row["viewer_key"]),
                    "remark": str(row["remark"] or ""),
                    "platform": str(row["platform"] or "YouTube"),
                    "avatar_url": str(row["avatar_url"] or ""),
                    "is_member": bool(row["is_member"]),
                    "rank_in_session": int(row["rank_in_session"] or 1),
                    "total_checkins": total,
                    "streak": int(row["streak_after"] or 1),
                    "title_badge": badge,
                    "milestone_tier": prog["milestone_tier"],
                    "milestone_level": prog["milestone_level"],
                    "milestone_total": prog["milestone_total"],
                    "prev_threshold": prog["prev_threshold"],
                    "next_threshold": prog["next_threshold"],
                    "next_title": prog["next_title"],
                    "checked_in_at": str(row["checked_in_at"] or ""),
                })
            return out

    def get_checkin_leaderboard(
        self,
        sort_by: str = "total",
        limit: int = 100,
        milestones: Optional[List[dict]] = None,
    ) -> List[dict]:
        if self._closed:
            return []
        with self.lock:
            if self._closed:
                return []
            cur = self.conn.cursor()
            cur.execute("SELECT COALESCE(MAX(seq_order), 0) AS mx FROM checkin_sessions")
            latest_seq = int(cur.fetchone()["mx"] or 0)

            cur.execute(
                """
                SELECT
                    r.viewer_key,
                    COUNT(*) AS total_checkins,
                    MAX(r.streak_after) AS max_streak,
                    MAX(s.seq_order) AS last_seq,
                    MAX(r.checked_in_at) AS last_checked_in_at,
                    COALESCE(v.latest_name, MAX(r.display_name)) AS display_name,
                    COALESCE(v.platform, MAX(r.platform)) AS platform,
                    COALESCE(v.is_member, MAX(r.is_member)) AS is_member,
                    COALESCE(v.remark, '') AS remark
                FROM checkin_records r
                JOIN checkin_sessions s ON s.session_id = r.session_id
                LEFT JOIN viewers v ON v.viewer_key = r.viewer_key
                GROUP BY r.viewer_key
                """
            )
            rows = cur.fetchall()
            # 批次查最新一場的 streak_after
            cur.execute(
                """
                SELECT r.viewer_key, r.streak_after, s.seq_order
                FROM checkin_records r
                JOIN checkin_sessions s ON s.session_id = r.session_id
                INNER JOIN (
                    SELECT r2.viewer_key, MAX(s2.seq_order) AS mx_seq
                    FROM checkin_records r2
                    JOIN checkin_sessions s2 ON s2.session_id = r2.session_id
                    GROUP BY r2.viewer_key
                ) m ON m.viewer_key = r.viewer_key AND m.mx_seq = s.seq_order
                """
            )
            last_streak_map = {r["viewer_key"]: (int(r["streak_after"] or 0), int(r["seq_order"] or 0)) for r in cur.fetchall()}

            items: List[dict] = []
            for r in rows:
                vkey = r["viewer_key"]
                total = int(r["total_checkins"] or 0)
                max_st = int(r["max_streak"] or 0)
                st_val, st_seq = last_streak_map.get(vkey, (0, 0))
                cur_st = st_val if (latest_seq - st_seq <= 1) else 0
                prog = self._resolve_milestone_progress(total, milestones)
                items.append({
                    "viewer_key": vkey,
                    "display_name": str(r["display_name"] or vkey),
                    "remark": str(r["remark"] or ""),
                    "platform": str(r["platform"] or "YouTube"),
                    "is_member": bool(r["is_member"]),
                    "total_checkins": total,
                    "current_streak": cur_st,
                    "max_streak": max_st,
                    "title_badge": prog["title_badge"],
                    "milestone_tier": prog["milestone_tier"],
                    "milestone_level": prog["milestone_level"],
                    "milestone_total": prog["milestone_total"],
                    "prev_threshold": prog["prev_threshold"],
                    "next_threshold": prog["next_threshold"],
                    "next_title": prog["next_title"],
                    "last_checked_in_at": str(r["last_checked_in_at"] or ""),
                })

            if sort_by == "streak":
                items.sort(key=lambda x: (-x["current_streak"], -x["total_checkins"], -x["max_streak"]))
            elif sort_by == "max_streak":
                items.sort(key=lambda x: (-x["max_streak"], -x["total_checkins"], -x["current_streak"]))
            else:
                items.sort(key=lambda x: (-x["total_checkins"], -x["current_streak"], -x["max_streak"]))
            return items[: max(1, int(limit or 100))]

    # ==========================================
    # 觀眾時光膠囊（跨場次記憶回信）與履歷摘要查詢
    # ==========================================
    def create_time_capsule(
        self,
        viewer_key: str,
        display_name: str,
        message: str,
        delay_days: int = 7,
        platform: str = "YouTube",
        avatar_url: str = "",
        created_at: str = "",
        unlock_at: str = "",
    ) -> Optional[dict]:
        if not viewer_key or not message or self._closed:
            return None
        days = max(0, min(3650, int(delay_days or 0)))
        now_dt = datetime.now()
        if created_at:
            try:
                now_dt = datetime.strptime(created_at, "%Y-%m-%d %H:%M:%S")
            except ValueError:
                pass
        created_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")
        unlock_str = ""
        if unlock_at:
            raw_u = str(unlock_at).strip()
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
                try:
                    u_dt = datetime.strptime(raw_u, fmt)
                    unlock_str = u_dt.strftime("%Y-%m-%d %H:%M:%S")
                    days = max(0, (u_dt.date() - now_dt.date()).days)
                    break
                except ValueError:
                    continue
        if not unlock_str:
            unlock_str = (now_dt + timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
        with self.lock:
            if self._closed:
                return None
            cur = self.conn.cursor()
            cur.execute(
                """
                INSERT INTO time_capsules (
                    viewer_key, display_name, platform, avatar_url,
                    message, created_at, unlock_at, delay_days, status, opened_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'sealed', '')
                """,
                (
                    str(viewer_key),
                    str(display_name or viewer_key),
                    str(platform or "YouTube"),
                    str(avatar_url or ""),
                    str(message).strip(),
                    created_str,
                    unlock_str,
                    days,
                ),
            )
            cid = int(cur.lastrowid or 0)
            self.conn.commit()
            return {
                "id": cid,
                "viewer_key": str(viewer_key),
                "display_name": str(display_name or viewer_key),
                "platform": str(platform or "YouTube"),
                "avatar_url": str(avatar_url or ""),
                "message": str(message).strip(),
                "created_at": created_str,
                "unlock_at": unlock_str,
                "delay_days": days,
                "status": "sealed",
                "opened_at": "",
            }

    def pop_due_time_capsules(self, viewer_key: str, now_ts: str = "") -> List[dict]:
        """查詢並解封該觀眾已到期（unlock_at <= now）的所有時光膠囊。"""
        if not viewer_key or self._closed:
            return []
        now_str = now_ts or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self.lock:
            if self._closed:
                return []
            cur = self.conn.cursor()
            cur.execute(
                """
                SELECT * FROM time_capsules
                WHERE viewer_key = ? AND status = 'sealed' AND unlock_at <= ?
                ORDER BY unlock_at ASC, id ASC
                """,
                (str(viewer_key), now_str),
            )
            rows = [dict(r) for r in cur.fetchall()]
            if rows:
                ids = [int(r["id"]) for r in rows]
                qmarks = ",".join("?" for _ in ids)
                cur.execute(
                    f"UPDATE time_capsules SET status = 'opened', opened_at = ? WHERE id IN ({qmarks})",
                    [now_str] + ids,
                )
                self.conn.commit()
                for r in rows:
                    r["status"] = "opened"
                    r["opened_at"] = now_str
            return rows

    def list_time_capsules(self, status: str = "all", limit: int = 200) -> List[dict]:
        if self._closed:
            return []
        with self.lock:
            if self._closed:
                return []
            cur = self.conn.cursor()
            if status in ("sealed", "opened"):
                cur.execute(
                    """
                    SELECT * FROM time_capsules
                    WHERE status = ?
                    ORDER BY CASE WHEN status = 'sealed' THEN unlock_at ELSE opened_at END DESC, id DESC
                    LIMIT ?
                    """,
                    (status, max(1, int(limit or 200))),
                )
            else:
                cur.execute(
                    """
                    SELECT * FROM time_capsules
                    ORDER BY CASE WHEN status = 'sealed' THEN 0 ELSE 1 END ASC, id DESC
                    LIMIT ?
                    """,
                    (max(1, int(limit or 200)),),
                )
            return [dict(r) for r in cur.fetchall()]

    def force_open_time_capsule(self, capsule_id: int) -> Optional[dict]:
        if self._closed or not capsule_id:
            return None
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self.lock:
            if self._closed:
                return None
            cur = self.conn.cursor()
            cur.execute("SELECT * FROM time_capsules WHERE id = ?", (int(capsule_id),))
            row = cur.fetchone()
            if not row:
                return None
            out = dict(row)
            if out.get("status") != "opened":
                cur.execute(
                    "UPDATE time_capsules SET status = 'opened', opened_at = ? WHERE id = ?",
                    (now_str, int(capsule_id)),
                )
                self.conn.commit()
                out["status"] = "opened"
                out["opened_at"] = now_str
            return out

    def update_all_sealed_capsules_unlock(self, unlock_at: str) -> int:
        """批次將所有待解封時光膠囊的解封時間改為指定日期（主播統一排程用）。"""
        if self._closed or not unlock_at:
            return 0
        raw_u = str(unlock_at).strip()
        u_dt = None
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                u_dt = datetime.strptime(raw_u, fmt)
                break
            except ValueError:
                continue
        if u_dt is None:
            return 0
        unlock_str = u_dt.strftime("%Y-%m-%d %H:%M:%S")
        with self.lock:
            if self._closed:
                return 0
            cur = self.conn.cursor()
            cur.execute("SELECT id, created_at FROM time_capsules WHERE status = 'sealed'")
            rows = cur.fetchall()
            if not rows:
                return 0
            for r in rows:
                c_days = 0
                try:
                    c_dt = datetime.strptime(str(r["created_at"])[:10], "%Y-%m-%d")
                    c_days = max(0, (u_dt.date() - c_dt.date()).days)
                except ValueError:
                    c_days = 0
                cur.execute(
                    "UPDATE time_capsules SET unlock_at = ?, delay_days = ? WHERE id = ?",
                    (unlock_str, c_days, int(r["id"])),
                )
            self.conn.commit()
            return len(rows)

    def delete_time_capsule(self, capsule_id: int) -> bool:
        if self._closed or not capsule_id:
            return False
        with self.lock:
            if self._closed:
                return False
            cur = self.conn.cursor()
            cur.execute("DELETE FROM time_capsules WHERE id = ?", (int(capsule_id),))
            self.conn.commit()
            return cur.rowcount > 0

    def get_viewer_history_summary(self, viewer_key: str) -> dict:
        """供命運籤詩亭、明信片信箱讀取觀眾歷史履歷摘要（不含私人備註）。"""
        empty = {
            "found": False,
            "total_sessions": 0,
            "msg_count": 0,
            "total_twd": 0,
            "first_seen": "",
            "avatar_url": "",
            "is_member": False,
            "member_months": 0,
            "tags_list": [],
            "total_checkins": 0,
            "current_streak": 0,
        }
        if not viewer_key or self._closed:
            return empty
        with self.lock:
            if self._closed:
                return empty
            cur = self.conn.cursor()
            cur.execute("SELECT * FROM viewers WHERE viewer_key = ?", (str(viewer_key),))
            v = cur.fetchone()
            cur.execute(
                "SELECT COUNT(DISTINCT session_id) AS cnt FROM messages WHERE viewer_key = ? AND COALESCE(session_id, '') != ''",
                (str(viewer_key),),
            )
            ms_row = cur.fetchone()
            msg_sessions = int(ms_row["cnt"] or 0) if ms_row else 0
            cur.execute(
                "SELECT COUNT(*) AS cnt, MAX(streak_after) AS mx_st FROM checkin_records WHERE viewer_key = ?",
                (str(viewer_key),),
            )
            chk_row = cur.fetchone()
            total_chk = int(chk_row["cnt"] or 0) if chk_row else 0
            cur.execute(
                """
                SELECT r.streak_after
                FROM checkin_records r
                JOIN checkin_sessions s ON s.session_id = r.session_id
                WHERE r.viewer_key = ?
                ORDER BY s.seq_order DESC
                LIMIT 1
                """,
                (str(viewer_key),),
            )
            st_row = cur.fetchone()
            cur_streak = int(st_row["streak_after"] or 0) if st_row else 0
            if not v and msg_sessions == 0 and total_chk == 0:
                return empty
            out = dict(empty)
            out["found"] = True
            out["total_sessions"] = max(msg_sessions, total_chk, 1 if v else 0)
            out["total_checkins"] = total_chk
            out["current_streak"] = cur_streak
            if v:
                out["msg_count"] = int(v["msg_count"] or 0)
                out["total_twd"] = int(v["total_twd"] or 0)
                out["first_seen"] = str(v["first_seen"] or "")
                out["avatar_url"] = str(v["avatar_url"] or "")
                out["is_member"] = bool(v["is_member"])
                out["member_months"] = int(v["member_months"] or 0)
                out["tags_list"] = parse_viewer_tags(v["tags"] or "")
            return out

    def close(self) -> None:
        with self.lock:
            if not self._closed:
                self._closed = True
                try:
                    self.conn.commit()
                except sqlite3.Error:
                    pass
                try:
                    self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                except sqlite3.Error:
                    pass
                try:
                    self.conn.close()
                except sqlite3.Error:
                    pass
