# -*- coding: utf-8 -*-
"""跨进程节流器：控制每个数据源的请求间隔、长休息、每日配额、封禁冷却。

状态保存在 data/state.json 中并加文件锁：
- 即使你的软件重启、或多个进程同时调用，节流节奏依然保持，不会把间隔打穿导致封 IP。
"""
from __future__ import annotations

import json
import os
import random
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from .config import Config
from .errors import CooldownActive, DailyLimitExceeded

if os.name == "nt":
    import msvcrt
else:  # pragma: no cover
    import fcntl


class _FileLock:
    """跨进程互斥锁（Windows 用 msvcrt，类 Unix 用 flock）。"""

    def __init__(self, path: Path):
        self.path = str(path)

    def __enter__(self):
        self._fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o644)
        try:
            if os.name == "nt":
                msvcrt.locking(self._fd, msvcrt.LK_LOCK, 1)
            else:  # pragma: no cover
                fcntl.flock(self._fd, fcntl.LOCK_EX)
        except Exception:
            os.close(self._fd)
            raise
        return self

    def __exit__(self, *exc):
        try:
            if os.name == "nt":
                try:
                    os.lseek(self._fd, 0, os.SEEK_SET)
                    msvcrt.locking(self._fd, msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            else:  # pragma: no cover
                fcntl.flock(self._fd, fcntl.LOCK_UN)
        finally:
            os.close(self._fd)
        return False


class Throttle:
    def __init__(self, state_path: Path, cfg: Config, rng: Optional[random.Random] = None):
        self.state_path = Path(state_path)
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.lock_path = self.state_path.with_suffix(self.state_path.suffix + ".lock")
        self.cfg = cfg
        self.rng = rng or random.Random()
        self._mem_lock = threading.RLock()

    # ---------------- 内部 ----------------
    @contextmanager
    def _excl(self):
        with self._mem_lock:
            with _FileLock(self.lock_path):
                yield

    def _load_all(self) -> Dict[str, Any]:
        if self.state_path.exists():
            try:
                return json.loads(self.state_path.read_text(encoding="utf-8") or "{}")
            except Exception:
                return {}
        return {}

    def _save_all(self, data: Dict[str, Any]) -> None:
        tmp = str(self.state_path) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.state_path)

    def _src_state(self, data: Dict[str, Any], source: str) -> Dict[str, Any]:
        st = data.setdefault("sources", {}).setdefault(source, {})
        st.setdefault("next_at", 0)
        st.setdefault("count_day", "")
        st.setdefault("count", 0)
        st.setdefault("since_pause", 0)
        st.setdefault("blocked_until", 0)
        st.setdefault("consecutive_blocks", 0)
        st.setdefault("last_request_at", 0)
        return st

    def _limits(self, source: str) -> Dict[str, Any]:
        rl = (self.cfg.get("rate_limit", {}) or {}).get(source, {})
        return {
            "min_interval": float(rl.get("min_interval", 10)),
            "max_interval": float(rl.get("max_interval", 20)),
            "long_pause_every": int(rl.get("long_pause_every", 0) or 0),
            "long_pause_range": rl.get("long_pause_range", [60, 180]),
            "daily_limit": int(rl.get("daily_limit", 0) or 0),
        }

    # ---------------- 对外 ----------------
    def acquire(self, source: str, max_wait: Optional[float] = None, should_cancel=None) -> Tuple[float, float]:
        """占一个请求名额并返回 (需要等待的秒数, 其中长休息秒数)。

        会真正 sleep 到允许发请求的时刻（在锁外 sleep，不阻塞其它进程）。
        max_wait: 若冷却剩余时间超过该值则立刻抛 CooldownActive（引擎用）。
        """
        with self._excl():
            if callable(should_cancel):
                should_cancel()
            data = self._load_all()
            st = self._src_state(data, source)
            lim = self._limits(source)
            now = time.time()
            day = time.strftime("%Y-%m-%d", time.localtime(now))

            if st["count_day"] != day:
                st["count_day"] = day
                st["count"] = 0

            if lim["daily_limit"] and st["count"] >= lim["daily_limit"]:
                raise DailyLimitExceeded(source, lim["daily_limit"])

            blocked_until = float(st.get("blocked_until") or 0)
            if blocked_until > now:
                if max_wait is not None and (blocked_until - now) > max_wait:
                    raise CooldownActive(source, blocked_until, blocked_until - now)
                start = blocked_until
            else:
                start = now

            start = max(start, float(st.get("next_at") or 0))

            lo, hi = lim["min_interval"], max(lim["min_interval"], lim["max_interval"])
            interval = self.rng.uniform(lo, hi)

            extra = 0.0
            lpe = lim["long_pause_every"]
            # 已完成 long_pause_every 次请求后，本次请求前插入一次长休息
            if lpe and int(st.get("since_pause") or 0) >= lpe:
                st["since_pause"] = 0
                pr = lim["long_pause_range"]
                extra = self.rng.uniform(float(pr[0]), float(pr[1]))
                start += extra
            st["since_pause"] = int(st.get("since_pause") or 0) + 1

            st["next_at"] = start + interval
            st["count"] = int(st.get("count") or 0) + 1
            st["last_request_at"] = start
            if blocked_until and start >= blocked_until:
                st["blocked_until"] = 0
            self._save_all(data)

        wait = max(0.0, start - time.time())
        if wait > 0:
            if callable(should_cancel):
                # 长休息/冷却等待可被取消立即打断
                end = time.monotonic() + wait
                while True:
                    should_cancel()
                    remain = end - time.monotonic()
                    if remain <= 0:
                        break
                    time.sleep(min(0.2, remain))
            else:
                time.sleep(wait)
        return wait, extra

    def note_block(self, source: str, backoff_seconds: float) -> float:
        """记一次风控，安排最早可重试时间（与现有冷却取较大值）。"""
        with self._excl():
            data = self._load_all()
            st = self._src_state(data, source)
            until = time.time() + float(backoff_seconds)
            st["blocked_until"] = max(float(st.get("blocked_until") or 0), until)
            st["consecutive_blocks"] = int(st.get("consecutive_blocks") or 0) + 1
            self._save_all(data)
            return float(st["blocked_until"])

    def note_success(self, source: str) -> None:
        with self._excl():
            data = self._load_all()
            st = self._src_state(data, source)
            st["consecutive_blocks"] = 0
            if float(st.get("blocked_until") or 0) <= time.time():
                st["blocked_until"] = 0
            self._save_all(data)

    def set_cooldown(self, source: str, seconds: float) -> float:
        """设置数据源整体冷却（熔断）。"""
        with self._excl():
            data = self._load_all()
            st = self._src_state(data, source)
            until = time.time() + float(seconds)
            st["blocked_until"] = max(float(st.get("blocked_until") or 0), until)
            self._save_all(data)
            return float(st["blocked_until"])

    def snapshot(self) -> Dict[str, Any]:
        with self._excl():
            data = self._load_all()
        now = time.time()
        out = {}
        for src, st in (data.get("sources") or {}).items():
            out[src] = {
                "today_requests": st.get("count", 0) if st.get("count_day") == time.strftime("%Y-%m-%d") else 0,
                "daily_limit": self._limits(src)["daily_limit"],
                "cooldown_remaining": max(0, round(float(st.get("blocked_until") or 0) - now)),
                "consecutive_blocks": st.get("consecutive_blocks", 0),
                "last_request_at": st.get("last_request_at", 0),
            }
        return out