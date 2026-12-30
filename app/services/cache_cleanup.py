# -*- coding: utf-8 -*-
"""缓存清理：清理过时的详尽信息缓存（company_details / company_persons）
以及 hnjz_company 平台查询缓存（hn_cache.sqlite）。"""
from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timedelta
from typing import Any


def _hn_cache_path() -> str:
    from .. import config
    return os.getenv("HN_CACHE_PATH") or str(config.DATA_DIR / "hn_cache.sqlite")


def _fmt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _parse_dt(s: str):
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(s or "")[:19], fmt)
        except Exception:
            continue
    return None


def _parse_ts(v):
    try:
        return datetime.fromtimestamp(float(v))
    except Exception:
        return None


def stats() -> dict:
    """返回当前缓存统计，供设置页展示。"""
    from .. import db
    out: dict[str, Any] = {
        "detail_companies": 0, "detail_persons": 0, "detail_oldest": "", "detail_newest": "",
        "platform_entries": 0, "platform_bytes": 0, "platform_oldest": "", "platform_newest": "",
    }
    try:
        with db.get_db() as conn:
            r = conn.execute("SELECT COUNT(*) c, MIN(fetched_at) mn, MAX(fetched_at) mx FROM company_details").fetchone()
            out["detail_companies"] = int(r["c"] or 0)
            out["detail_oldest"] = r["mn"] or ""
            out["detail_newest"] = r["mx"] or ""
            r2 = conn.execute("SELECT COUNT(*) c FROM company_persons").fetchone()
            out["detail_persons"] = int(r2["c"] or 0)
            try:
                r3 = conn.execute("SELECT COUNT(*) c FROM detail_prefetch").fetchone()
                out["prefetch_entries"] = int(r3["c"] or 0)
            except Exception:
                out["prefetch_entries"] = 0
    except Exception:
        pass
    path = _hn_cache_path()
    if os.path.exists(path):
        try:
            out["platform_bytes"] = os.path.getsize(path)
            con = sqlite3.connect(path, timeout=10)
            try:
                r = con.execute("SELECT COUNT(*) c, MIN(updated_at) mn, MAX(updated_at) mx FROM cache").fetchone()
                out["platform_entries"] = int(r[0] or 0)
                if r[1]:
                    out["platform_oldest"] = _fmt(datetime.fromtimestamp(float(r[1])))
                if r[2]:
                    out["platform_newest"] = _fmt(datetime.fromtimestamp(float(r[2])))
            finally:
                con.close()
        except Exception:
            pass
    return out


def cleanup(keep_days: int = 30, clean_detail: bool = True, clean_platform: bool = True,
            now: datetime | None = None) -> dict:
    """清理超过 keep_days 天的缓存。返回 {ok, message, detail_companies, detail_persons, platform_entries, summary}。"""
    from .. import config, db
    now = now or datetime.now()
    try:
        keep_days = max(1, int(keep_days or 30))
    except Exception:
        keep_days = 30
    cutoff = now - timedelta(days=keep_days)
    cutoff_str = _fmt(cutoff)
    detail_companies = 0
    detail_persons = 0
    platform_entries = 0
    prefetch_entries = 0
    export_files = 0
    try:
        from .. import config
        ed = config.EXPORT_DIR
        if ed.exists():
            for p in ed.glob("qiaoan-system-export-*.xlsx"):
                try:
                    if datetime.fromtimestamp(p.stat().st_mtime) < cutoff:
                        p.unlink()
                        export_files += 1
                except Exception:
                    pass
    except Exception:
        pass
    if clean_detail:
        try:
            with db.get_db() as conn:
                pref_cutoff = _fmt(now - timedelta(hours=48))
                try:
                    cur = conn.execute("DELETE FROM detail_prefetch WHERE created_at < ?", (pref_cutoff,))
                    prefetch_entries = int(cur.rowcount or 0)
                except Exception:
                    prefetch_entries = 0
                ids = [int(r["company_id"]) for r in conn.execute(
                    "SELECT company_id FROM company_details WHERE COALESCE(fetched_at,'')<>'' AND fetched_at < ?",
                    (cutoff_str,)).fetchall()]
                if ids:
                    marks = ",".join("?" for _ in ids)
                    cur = conn.execute(f"DELETE FROM company_persons WHERE company_id IN ({marks})", ids)
                    detail_persons = int(cur.rowcount or 0)
                    cur = conn.execute(f"DELETE FROM company_details WHERE company_id IN ({marks})", ids)
                    detail_companies = int(cur.rowcount or 0)
                    conn.execute(f"UPDATE companies SET detail_fetched_at='' WHERE id IN ({marks})", ids)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": "清理详尽信息缓存失败：%s" % str(exc)[:150],
                    "detail_companies": 0, "detail_persons": 0, "platform_entries": 0}
    if clean_platform:
        path = _hn_cache_path()
        if os.path.exists(path):
            try:
                con = sqlite3.connect(path, timeout=10)
                try:
                    cur = con.execute("DELETE FROM cache WHERE updated_at < ?", (cutoff.timestamp(),))
                    platform_entries = int(cur.rowcount or 0)
                    con.commit()
                finally:
                    con.close()
            except Exception:
                platform_entries = 0
    parts = []
    if clean_detail:
        parts.append("清理过时详尽信息 %d 家（人员记录 %d 条）" % (detail_companies, detail_persons))
        if prefetch_entries:
            parts.append("清理过期预取数据 %d 条" % prefetch_entries)
    if clean_platform:
        parts.append("清理平台查询缓存 %d 条" % platform_entries)
    if export_files:
        parts.append("清理过期导出文件 %d 个" % export_files)
    summary = "；".join(parts) + "（保留最近 %d 天）" % keep_days
    return {"ok": True, "message": "缓存清理完成：" + summary, "summary": summary,
            "detail_companies": detail_companies, "detail_persons": detail_persons,
            "platform_entries": platform_entries, "prefetch_entries": prefetch_entries,
            "export_files": export_files,
            "keep_days": keep_days, "cutoff": cutoff_str}