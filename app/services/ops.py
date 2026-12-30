# -*- coding: utf-8 -*-
"""2.2 运营增强：公司变更记录、人员证书到期预警中心、预警处置、附件归档。

所有函数只依赖标准库 / db / config，便于被页面路由、导出、备份与调度器复用。
"""
from __future__ import annotations

import os
import re
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional

from .. import config, db

ATTACHMENT_CATEGORIES = ["证书扫描件", "申诉材料", "截图", "沟通记录", "合同/委托", "其他"]
ATTACHMENT_DIR = config.DATA_DIR / "attachments"
ATTACHMENT_DIR.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# 公司数据变更记录
# ---------------------------------------------------------------------------
TRACKED_FIELDS = [
    ("name", "公司名称"), ("legal_rep", "法定代表人"), ("phone", "电话"), ("safety_status", "安许状态"),
    ("safety_cert_no", "安许证号"), ("safety_valid_until", "安许有效期"), ("qual_status", "资质状态"),
    ("qual_cert_nos", "资质证书编号"), ("qual_valid_until", "资质有效期"), ("personnel_sufficient", "人员是否充足"),
    ("qual_count", "资质项数"), ("qual_abnormal_count", "异常资质项数"), ("reg_type", "企业类型"),
    ("city", "所在城市"), ("address", "地址"), ("registered_capital_wan", "注册资本(万)"),
    ("group_name", "客户分组"), ("owner", "负责人"), ("note", "备注"),
]


def record_changes(conn, company_id: int, old: dict, new: dict, source: str = "refresh", changed_by: str = "") -> int:
    """比较 tracked 字段，仅把真正变化的写入 company_changes。返回写入条数。"""
    n = 0
    now = config.now_str()
    for key, label in TRACKED_FIELDS:
        if key not in new:
            continue
        ov = "" if old.get(key) is None else str(old.get(key) or "").strip()
        nv = "" if new.get(key) is None else str(new.get(key) or "").strip()
        if key in ("qual_count", "qual_abnormal_count"):
            ov = ov or "0"
            nv = nv or "0"
        if ov == nv:
            continue
        conn.execute(
            "INSERT INTO company_changes(company_id, changed_at, source, field, old_value, new_value, changed_by) "
            "VALUES(?,?,?,?,?,?,?)",
            (company_id, now, source, label, ov[:500], nv[:500], changed_by or ""),
        )
        n += 1
    return n


def list_changes(company_id: int, limit: int = 60) -> list[dict]:
    with db.get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM company_changes WHERE company_id=? ORDER BY id DESC LIMIT ?",
            (company_id, max(1, min(500, int(limit or 60)))),
        ).fetchall()
    return [dict(r) for r in rows]


def recent_changes(limit: int = 100) -> list[dict]:
    with db.get_db() as conn:
        rows = conn.execute(
            "SELECT cc.*, c.name company_name, c.credit_code FROM company_changes cc "
            "LEFT JOIN companies c ON c.id=cc.company_id ORDER BY cc.id DESC LIMIT ?",
            (max(1, min(1000, int(limit or 100))),),
        ).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# 人员证书到期预警中心
# ---------------------------------------------------------------------------
def _parse_date(s: str) -> Optional[date]:
    s = str(s or "").strip()
    if not s:
        return None
    m = re.search(r"(\d{4})[年./-](\d{1,2})[月./-](\d{1,2})", s)
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except Exception:
        return None


KIND_LABELS = {
    "registered": "注册人员", "three_types": "三类人员", "special_workers": "特种工人",
    "technical_workers": "技术工人", "titles": "职称人员",
}


def person_alerts(keyword: str = "", status: str = "", vip_only: bool = False, kind: str = "",
                  today: Optional[date] = None) -> dict:
    """扫描 company_persons 中带有效期的证书，计算剩余天数并汇总预警。

    status: expired / d30 / d90 / d180 / normal / all
    """
    today = today or date.today()
    with db.get_db() as conn:
        rows = conn.execute(
            "SELECT p.*, c.name company_name, c.credit_code, c.vip, c.phone, c.owner, c.group_name, "
            "c.is_abnormal, c.safety_valid_until, c.safety_status, c.qual_valid_until, c.qual_status "
            "FROM company_persons p JOIN companies c ON c.id=p.company_id "
            "WHERE COALESCE(c.is_abnormal,0)=0 ORDER BY p.valid_until, c.name, p.kind, p.seq"
        ).fetchall()
    items: list[dict] = []
    stats = {"expired": 0, "d30": 0, "d90": 0, "d180": 0, "normal": 0, "vip_expired": 0,
             "vip_d180": 0, "total": 0, "with_expiry": 0}
    kw = (keyword or "").strip().lower()
    for r in rows:
        d = dict(r)
        vd = _parse_date(d.get("valid_until"))
        if not vd:
            continue
        days = (vd - today).days
        if days < 0:
            bucket, text = "expired", "已过期"
        elif days <= 30:
            bucket, text = "d30", "30天内到期"
        elif days <= 90:
            bucket, text = "d90", "90天内到期"
        elif days <= 180:
            bucket, text = "d180", "180天内到期"
        else:
            bucket, text = "normal", "正常"
        is_vip = bool(d.get("vip"))
        stats["with_expiry"] += 1
        if bucket != "normal":
            stats[bucket] += 1
        else:
            stats["normal"] += 1
        if is_vip:
            if bucket == "expired":
                stats["vip_expired"] += 1
            if bucket in ("expired", "d30", "d90", "d180"):
                stats["vip_d180"] += 1
        if vip_only and not is_vip:
            continue
        if kind and d.get("kind") != kind:
            continue
        if status and status != "all":
            if status in ("expired", "d30", "d90", "d180", "normal"):
                if bucket != status:
                    continue
            elif status == "within180":
                if bucket not in ("expired", "d30", "d90", "d180"):
                    continue
            elif status == "warning":
                if bucket == "normal":
                    continue
        if kw:
            hay = " ".join(str(x or "") for x in (
                d.get("company_name"), d.get("credit_code"), d.get("name"), d.get("cert_no"),
                d.get("cert_category"), d.get("post"), d.get("issuer"), d.get("valid_until"),
                d.get("owner"), d.get("group_name"),
            )).lower()
            if kw not in hay:
                continue
        d["days_left"] = days
        d["status_bucket"] = bucket
        d["status_text"] = text
        d["kind_label"] = KIND_LABELS.get(d.get("kind") or "", d.get("kind") or "")
        d["personname"] = d.get("name") or ""
        d["vip"] = 1 if is_vip else 0
        items.append(d)
    stats["total"] = len(items)
    return {"items": items, "total": len(items), "stats": stats, "today": today.isoformat()}


# ---------------------------------------------------------------------------
# 预警处置闭环
# ---------------------------------------------------------------------------
ACTION_STATUS = [
    ("pending", "待处理"), ("contacted", "已联系客户"), ("processing", "处理中"),
    ("done", "已处理"), ("ignored", "忽略/无需处理"),
]
ACTION_STATUS_LABELS = dict(ACTION_STATUS)


def actions_map(company_ids: Optional[list[int]] = None) -> dict[int, dict]:
    with db.get_db() as conn:
        if company_ids:
            marks = ",".join("?" for _ in company_ids)
            rows = conn.execute(f"SELECT * FROM alert_actions WHERE company_id IN ({marks})", company_ids).fetchall()
        else:
            rows = conn.execute("SELECT * FROM alert_actions").fetchall()
    return {int(r["company_id"]): dict(r) for r in rows}


def get_action(company_id: int) -> Optional[dict]:
    with db.get_db() as conn:
        r = conn.execute("SELECT * FROM alert_actions WHERE company_id=?", (company_id,)).fetchone()
    return dict(r) if r else None


def save_action(company_id: int, status: str = "pending", owner: str = "", note: str = "",
                next_remind_at: str = "", username: str = "") -> dict:
    status = status if status in ACTION_STATUS_LABELS else "pending"
    now = config.now_str()
    with db.get_db() as conn:
        conn.execute(
            "INSERT INTO alert_actions(company_id, status, owner, note, next_remind_at, updated_at, updated_by) "
            "VALUES(?,?,?,?,?,?,?) ON CONFLICT(company_id) DO UPDATE SET "
            "status=excluded.status, owner=excluded.owner, note=excluded.note, "
            "next_remind_at=excluded.next_remind_at, updated_at=excluded.updated_at, updated_by=excluded.updated_by",
            (company_id, status, (owner or "")[:100], (note or "")[:2000], (next_remind_at or "")[:40], now, username or ""),
        )
    return get_action(company_id) or {}


# ---------------------------------------------------------------------------
# 附件归档（附件目录随备份包一起进入异地备份）
# ---------------------------------------------------------------------------
_SAFE_NAME = re.compile(r"[^\w\u4e00-\u9fff.\-()（）]+", re.UNICODE)


def _company_dir(company_id: int) -> Path:
    d = ATTACHMENT_DIR / str(int(company_id))
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_attachment(company_id: int, filename: str, category: str, content: bytes,
                    note: str = "", username: str = "", mime: str = "") -> dict:
    if not content:
        raise ValueError("文件为空")
    if len(content) > 30 * 1024 * 1024:
        raise ValueError("单个附件不能超过 30MB")
    orig = os.path.basename(filename or "未命名文件")[:200]
    ext = os.path.splitext(orig)[1][:20]
    stored = uuid.uuid4().hex + ext
    d = _company_dir(company_id)
    (d / stored).write_bytes(content)
    cat = category if category in ATTACHMENT_CATEGORIES else "其他"
    now = config.now_str()
    with db.get_db() as conn:
        cur = conn.execute(
            "INSERT INTO attachments(company_id, category, filename, stored_name, size, mime, note, uploaded_by, uploaded_at) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (company_id, cat, orig, stored, len(content), (mime or "")[:100], (note or "")[:500], username or "", now),
        )
        aid = cur.lastrowid
        row = conn.execute("SELECT * FROM attachments WHERE id=?", (aid,)).fetchone()
    return dict(row)


def list_attachments(company_id: int) -> list[dict]:
    with db.get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM attachments WHERE company_id=? ORDER BY category, id DESC", (company_id,)
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        p = ATTACHMENT_DIR / str(int(company_id)) / os.path.basename(d.get("stored_name") or "")
        d["exists"] = p.exists()
        out.append(d)
    return out


def attachment_path(company_id: int, att_id: int) -> Optional[tuple[Path, dict]]:
    with db.get_db() as conn:
        r = conn.execute("SELECT * FROM attachments WHERE id=? AND company_id=?", (att_id, company_id)).fetchone()
    if not r:
        return None
    d = dict(r)
    p = ATTACHMENT_DIR / str(int(company_id)) / os.path.basename(d.get("stored_name") or "")
    if not p.exists():
        return None
    return p, d


def delete_attachment(company_id: int, att_id: int) -> bool:
    with db.get_db() as conn:
        r = conn.execute("SELECT stored_name FROM attachments WHERE id=? AND company_id=?", (att_id, company_id)).fetchone()
        if not r:
            return False
        conn.execute("DELETE FROM attachments WHERE id=?", (att_id,))
    try:
        p = ATTACHMENT_DIR / str(int(company_id)) / os.path.basename(r["stored_name"] or "")
        if p.exists():
            p.unlink()
    except Exception:
        pass
    return True


def attachment_stats() -> dict:
    with db.get_db() as conn:
        r = conn.execute("SELECT COUNT(*) c, COALESCE(SUM(size),0) s FROM attachments").fetchone()
        rc = conn.execute("SELECT COUNT(DISTINCT company_id) c FROM attachments").fetchone()
    return {"count": int(r["c"] or 0), "bytes": int(r["s"] or 0), "companies": int(rc["c"] or 0)}