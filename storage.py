import json
import os
import threading
import time
from typing import Any, Dict, List


def _strip_internal_keys(obj: Any) -> Any:
    """移除不應寫入磁碟的暫存欄位（如舊版 _cache_key / _cached_lines）"""
    if isinstance(obj, list):
        return [_strip_internal_keys(item) for item in obj]
    if isinstance(obj, dict):
        return {
            k: _strip_internal_keys(v)
            for k, v in obj.items()
            if not (isinstance(k, str) and k.startswith("_cache"))
        }
    return obj


class AtomicJsonStorage:
    """執行緒安全、原子寫入 (tmp + os.replace) 的 JSON 儲存管理器"""

    def __init__(self):
        self._locks: Dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self._active_threads: List[threading.Thread] = []

    def _get_lock(self, path: str) -> threading.Lock:
        norm = os.path.abspath(path)
        with self._locks_guard:
            lock = self._locks.get(norm)
            if lock is None:
                lock = threading.Lock()
                self._locks[norm] = lock
            return lock

    @staticmethod
    def _atomic_write_text(path: str, payload: str) -> None:
        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp_path = f"{path}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)

    def save_sync(self, path: str, data: Any) -> bool:
        """同步寫入：先序列化成字串，再以暫存檔原子替換目標檔案"""
        try:
            clean_data = _strip_internal_keys(data)
            payload = json.dumps(clean_data, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"[Storage] JSON 序列化失敗 ({path}): {e}")
            return False

        lock = self._get_lock(path)
        with lock:
            try:
                self._atomic_write_text(path, payload)
                return True
            except Exception as e:
                print(f"[Storage] 同步寫入失敗 ({path}): {e}")
                return False

    def save_async(self, path: str, data: Any) -> None:
        """非同步寫入：在主執行緒完成 JSON 序列化，徹底杜絕多執行緒迭代衝突"""
        try:
            clean_data = _strip_internal_keys(data)
            payload = json.dumps(clean_data, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"[Storage] JSON 序列化失敗 ({path}): {e}")
            return

        lock = self._get_lock(path)

        def _worker():
            with lock:
                try:
                    self._atomic_write_text(path, payload)
                except Exception as e:
                    print(f"[Storage] 背景寫入失敗 ({path}): {e}")

        t = threading.Thread(target=_worker, daemon=True)
        t.start()
        with self._locks_guard:
            self._active_threads = [th for th in self._active_threads if th.is_alive()]
            self._active_threads.append(t)

    def wait_all(self, timeout: float = 3.0) -> None:
        """關閉程式前等待背景寫入完成，避免檔案寫到一半被中斷"""
        with self._locks_guard:
            threads = list(self._active_threads)
        deadline = time.monotonic() + timeout
        for t in threads:
            rem = max(0.0, deadline - time.monotonic())
            if rem <= 0:
                break
            t.join(timeout=rem)


def load_json_file(path: str, default: Any = None) -> Any:
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"[Storage] 讀取 JSON 失敗 ({path}): {e}")
        return default
