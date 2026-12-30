# -*- coding: utf-8 -*-
"""SQLite 本地缓存：同一信用代码在 TTL 内不重复访问天眼查/企查查，是防封的第一道防线。"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Optional

from .models import SourceResult


class Cache:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=10)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS lookup_cache (
                source TEXT NOT NULL,
                credit_code TEXT NOT NULL,
                status TEXT NOT NULL,
                name TEXT,
                phones TEXT,
                url TEXT,
                fetched_at REAL NOT NULL,
                expires_at REAL NOT NULL,
                PRIMARY KEY (source, credit_code)
            )
            """
        )
        self._conn.commit()
        # 老库升级：补充 reg_status 列（工商登记状态）
        try:
            cols = {r[1] for r in self._conn.execute("PRAGMA table_info(lookup_cache)").fetchall()}
            if "reg_status" not in cols:
                self._conn.execute("ALTER TABLE lookup_cache ADD COLUMN reg_status TEXT")
                self._conn.commit()
        except Exception:
            pass

    def get(self, source: str, credit_code: str) -> Optional[SourceResult]:
        with self._lock:
            row = self._conn.execute(
                "SELECT status,name,phones,url,fetched_at,expires_at,reg_status FROM lookup_cache WHERE source=? AND credit_code=?",
                (source, credit_code),
            ).fetchone()
        if not row:
            return None
        status, name, phones, url, fetched_at, expires_at, reg_status = row
        if expires_at < time.time():
            return None
        try:
            phone_list = json.loads(phones or "[]")
        except Exception:
            phone_list = []
        return SourceResult(
            source=source,
            status=status,
            name=name,
            reg_status=reg_status or None,
            phones=phone_list,
            url=url,
            from_cache=True,
        )

    def put(self, source: str, credit_code: str, res: SourceResult, ttl_seconds: float) -> None:
        now = time.time()
        expires = now + float(ttl_seconds)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO lookup_cache (source, credit_code, status, name, phones, url, fetched_at, expires_at, reg_status)
                VALUES (?,?,?,?,?,?,?,?,?)
                ON CONFLICT(source, credit_code) DO UPDATE SET
                    status=excluded.status, name=excluded.name, phones=excluded.phones,
                    url=excluded.url, fetched_at=excluded.fetched_at, expires_at=excluded.expires_at,
                    reg_status=excluded.reg_status
                """,
                (
                    source,
                    credit_code,
                    res.status,
                    res.name,
                    json.dumps(res.phones, ensure_ascii=False),
                    res.url,
                    now,
                    expires,
                    res.reg_status,
                ),
            )
            self._conn.commit()

    def delete(self, source: str, credit_code: str) -> None:
        with self._lock:
            self._conn.execute(
                "DELETE FROM lookup_cache WHERE source=? AND credit_code=?", (source, credit_code)
            )
            self._conn.commit()

    def stats(self) -> dict:
        with self._lock:
            total = self._conn.execute("SELECT COUNT(*) FROM lookup_cache").fetchone()[0]
            valid = self._conn.execute(
                "SELECT COUNT(*) FROM lookup_cache WHERE expires_at > ?", (time.time(),)
            ).fetchone()[0]
            by_source = self._conn.execute(
                "SELECT source, COUNT(*) FROM lookup_cache GROUP BY source"
            ).fetchall()
        return {"total": total, "valid": valid, "by_source": dict(by_source)}

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass