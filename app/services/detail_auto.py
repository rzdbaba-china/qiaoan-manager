# -*- coding: utf-8 -*-
"""2.0 详尽信息自动补全：
- 普通刷新完成后，把详情页/资质结果暂存为 prefetch，供后台详情任务合并复用（省去重复请求和重新过码）；
- 仅对「详情为空」或「详情超过 N 天未更新」的公司加入后台队列；
- 调度器在无详情任务运行时按批创建 detail 任务，普通刷新保持轻量不被拖慢。
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from typing import Optional

from .. import config, db

PREFETCH_MAX_HOURS = 24          # 详情页/资质预取数据最长复用时间
PREFETCH_AUTH_MAX_MINUTES = 20   # 会话 Cookie/验证码令牌最长复用时间


def _parse_dt(s: str) -> Optional[datetime]:
    if not s:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(s)[:19], fmt)
        except Exception:
            continue
    return None


def save_prefetch(cid: int, payload: dict) -> bool:
    """保存刷新阶段抓到的详情页基本信息/资质行/会话，供后续详情任务复用。"""
    try:
        raw = json.dumps(payload, ensure_ascii=False)
        if len(raw) > 2_000_000:  # 异常大对象不入库，避免占用空间
            return False
        with db.get_db() as conn:
            conn.execute(
                "INSERT INTO detail_prefetch(company_id, created_at, payload_json) VALUES(?,?,?) "
                "ON CONFLICT(company_id) DO UPDATE SET created_at=excluded.created_at, payload_json=excluded.payload_json",
                (cid, config.now_str(), raw),
            )
        return True
    except Exception:
        return False


def load_prefetch(cid: int, max_hours: int = PREFETCH_MAX_HOURS) -> Optional[dict]:
    """读取预制数据；超过 max_hours 返回 None。auth（cookies/token_ready）过期会在 detail 里单独剥离。"""
    try:
        with db.get_db() as conn:
            row = conn.execute("SELECT created_at, payload_json FROM detail_prefetch WHERE company_id=?", (cid,)).fetchone()
        if not row:
            return None
        dt = _parse_dt(row["created_at"])
        if not dt:
            return None
        if datetime.now() - dt > timedelta(hours=max_hours):
            return None
        data = json.loads(row["payload_json"] or "{}")
        if not isinstance(data, dict):
            return None
        data["_created_at"] = row["created_at"]
        data["_age_minutes"] = (datetime.now() - dt).total_seconds() / 60.0
        return data
    except Exception:
        return None


def clear_prefetch(cid: int) -> None:
    try:
        with db.get_db() as conn:
            conn.execute("DELETE FROM detail_prefetch WHERE company_id=?", (cid,))
    except Exception:
        pass


def clear_queue_item(cid: int) -> None:
    try:
        with db.get_db() as conn:
            conn.execute("DELETE FROM detail_queue WHERE company_id=?", (cid,))
    except Exception:
        pass


def requeue_ids(ids: list[int], reason: str = "重新排队") -> int:
    """把未处理的公司重新放回自动补全队列（服务重启/同类任务冲突时避免丢失）。"""
    n = 0
    try:
        now = config.now_str()
        with db.get_db() as conn:
            for cid in ids or []:
                try:
                    cur = conn.execute(
                        "INSERT OR IGNORE INTO detail_queue(company_id, added_at, reason) "
                        "SELECT id, ?, ? FROM companies WHERE id=? AND COALESCE(is_abnormal,0)=0",
                        (now, reason, int(cid)),
                    )
                    n += int(cur.rowcount or 0)
                except Exception:
                    continue
    except Exception:
        pass
    return n


def _daily_count(today_s: str) -> int:
    v = db.kv_get("detail_auto_daily", {}) or {}
    return int(v.get("count", 0)) if v.get("date") == today_s else 0


def maybe_queue_after_refresh(cid: int, status: str, force: bool = False) -> bool:
    """刷新成功（ok/partial）后调用：若详情为空或超过 stale_days，加入后台自动补全队列。

    force=True 时跳过 stale_days 与每日上限（用于手动查询选中 / VIP 每日更新后的
    人员证书同步），确保刷新后旧的人员证书记录会被重新获取并替换。
    """
    if status not in ("ok", "partial"):
        return False
    st = (db.get_settings().get("detail_auto") or {})
    if not st.get("enabled", True):
        return False
    try:
        stale_days = max(0, int(st.get("stale_days") or 0))
    except Exception:
        stale_days = 30
    try:
        daily_limit = max(0, int(st.get("daily_limit") or 0))
    except Exception:
        daily_limit = 0
    with db.get_db() as conn:
        comp = conn.execute("SELECT id, detail_fetched_at, is_abnormal FROM companies WHERE id=?", (cid,)).fetchone()
        if not comp or int(comp["is_abnormal"] or 0) == 1:
            return False
        det = conn.execute("SELECT fetched_at FROM company_details WHERE company_id=?", (cid,)).fetchone()
        exists = conn.execute("SELECT 1 FROM detail_queue WHERE company_id=?", (cid,)).fetchone()
    if exists:
        return False
    fetched = (comp["detail_fetched_at"] or (det["fetched_at"] if det else "") or "").strip()
    reason = ""
    if not det or not fetched:
        reason = "详情为空"
    elif force:
        reason = "刷新后同步人员证书"
    elif stale_days > 0:
        fa = _parse_dt(fetched[:10])
        if fa and (datetime.now() - fa).days >= stale_days:
            reason = "详情超过%d天未更新" % stale_days
    if not reason:
        return False
    today_s = date.today().isoformat()
    if not force and daily_limit > 0 and _daily_count(today_s) >= daily_limit:
        return False
    with db.get_db() as conn:
        cur = conn.execute("INSERT OR IGNORE INTO detail_queue(company_id, added_at, reason) VALUES(?,?,?)",
                           (cid, config.now_str(), reason))
        inserted = cur.rowcount > 0
    if inserted:
        v = db.kv_get("detail_auto_daily", {}) or {}
        n = (int(v.get("count", 0)) if v.get("date") == today_s else 0) + 1
        db.kv_set("detail_auto_daily", {"date": today_s, "count": n})
    return inserted


def stats() -> dict:
    today_s = date.today().isoformat()
    with db.get_db() as conn:
        q = conn.execute(
            "SELECT COUNT(*) c FROM detail_queue q JOIN companies c ON c.id=q.company_id "
            "WHERE COALESCE(c.is_abnormal,0)=0"
        ).fetchone()["c"]
        p = conn.execute("SELECT COUNT(*) c FROM detail_prefetch").fetchone()["c"]
    return {"queue_count": int(q or 0), "prefetch_count": int(p or 0), "today_count": _daily_count(today_s)}


def dispatch(now: Optional[datetime] = None) -> Optional[dict]:
    """调度器调用：队列非空且当前无详情任务时，按 batch_size 创建一个自动补全 detail 任务。"""
    st = (db.get_settings().get("detail_auto") or {})
    if not st.get("enabled", True):
        return None
    from . import jobs
    if jobs.has_running("detail"):
        return None
    try:
        batch_size = max(1, min(200, int(st.get("batch_size") or 10)))
    except Exception:
        batch_size = 10
    with db.get_db() as conn:
        # 清理已异常/已删除公司的队列项
        conn.execute(
            "DELETE FROM detail_queue WHERE company_id NOT IN "
            "(SELECT id FROM companies WHERE COALESCE(is_abnormal,0)=0)"
        )
        rows = conn.execute(
            "SELECT q.company_id, q.reason, c.name, c.credit_code FROM detail_queue q "
            "JOIN companies c ON c.id=q.company_id WHERE COALESCE(c.is_abnormal,0)=0 "
            "ORDER BY q.added_at, q.company_id LIMIT ?", (batch_size,)
        ).fetchall()
        if not rows:
            return None
        ids = [int(r["company_id"]) for r in rows]
        marks = ",".join("?" for _ in ids)
        conn.execute(f"DELETE FROM detail_queue WHERE company_id IN ({marks})", ids)
    items = [(f"id:{i}", (r["name"] or r["credit_code"])) for i, r in zip(ids, rows)]
    res = jobs.create_job("detail", "自动补全详尽信息（%d 家）" % len(items),
                          {"auto": True, "company_ids": ids}, items, created_by="system")
    return res