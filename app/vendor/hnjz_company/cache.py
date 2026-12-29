# -*- coding: utf-8 -*-
"""基于 SQLite 的本地缓存，避免对上游站点重复抓取。"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time


class SqliteCache:
    def __init__(self, path: str) -> None:
        self.path = path
        parent = os.path.dirname(os.path.abspath(path))
        os.makedirs(parent, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=10)

    def _init_db(self) -> None:
        with self._lock:
            con = self._connect()
            try:
                con.execute(
                    "CREATE TABLE IF NOT EXISTS cache ("
                    "key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at REAL NOT NULL)"
                )
                con.commit()
            finally:
                con.close()

    def get(self, key: str, ttl_seconds: float) -> dict | None:
        with self._lock:
            con = self._connect()
            try:
                row = con.execute(
                    "SELECT value, updated_at FROM cache WHERE key = ?", (key,)
                ).fetchone()
            finally:
                con.close()
        if not row:
            return None
        value, updated_at = row
        if ttl_seconds >= 0 and (time.time() - updated_at) > ttl_seconds:
            return None
        try:
            return json.loads(value)
        except ValueError:
            return None

    def set(self, key: str, value: dict) -> None:
        payload = json.dumps(value, ensure_ascii=False)
        with self._lock:
            con = self._connect()
            try:
                con.execute(
                    "INSERT INTO cache(key, value, updated_at) VALUES(?,?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                    (key, payload, time.time()),
                )
                con.commit()
            finally:
                con.close()

    def delete(self, key: str) -> None:
        with self._lock:
            con = self._connect()
            try:
                con.execute("DELETE FROM cache WHERE key = ?", (key,))
                con.commit()
            finally:
                con.close()

    def clear_all(self) -> None:
        with self._lock:
            con = self._connect()
            try:
                con.execute("DELETE FROM cache")
                con.commit()
            finally:
                con.close()