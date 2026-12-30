# -*- coding: utf-8 -*-
"""公司记录：录入、抓取结果合并、查询筛选、统计。"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any, Optional

from .. import config, db, fields

FETCH_FIELDS = [
    "name", "legal_rep", "reg_type", "city", "address", "registered_capital_wan", "established",
    "safety_cert_no", "safety_issue_date", "safety_valid_until", "safety_status",
    "qual_cert_nos", "qual_issue_dates", "qual_valid_until", "qual_status",
    "qual_count", "qual_abnormal_count", "personnel_sufficient",
]

CODE_RE = re.compile(r"^[0-9A-Z]{18}$")


def normalize_code(code: str) -> str:
    return re.sub(r"[^0-9A-Za-z]", "", (code or "")).upper()


def is_valid_code(code: str) -> bool:
    return bool(CODE_RE.match(code or ""))


def add_companies(codes: list[str], username: str = "", note: str = "") -> dict:
    """批量录入统一社会信用代码（自带查重：已存在或本次重复的代码直接跳过，不覆盖原记录）。
    返回 {added, exists, duplicates, skipped, invalid}。
    """
    added: list[str] = []
    exists: list[str] = []
    duplicates: list[str] = []
    invalid: list[str] = []
    seen: set[str] = set()
    now = config.now_str()
    with db.get_db() as conn:
        for raw in codes:
            code = normalize_code(raw)
            if not code:
                continue
            if code in seen:
                # 同一批输入里重复出现：直接跳过（只算一次）
                if code not in duplicates:
                    duplicates.append(code)
                continue
            seen.add(code)
            if not is_valid_code(code):
                invalid.append(raw.strip())
                continue
            row = conn.execute("SELECT id FROM companies WHERE credit_code=?", (code,)).fetchone()
            if row:
                # 库里已有相同统一社会信用代码：直接跳过，不新增、不覆盖
                exists.append(code)
                continue
            conn.execute(
                "INSERT INTO companies(credit_code, name, note, created_at, updated_at, created_by, fetch_status) "
                "VALUES(?,?,?,?,?,?,'pending')",
                (code, "", note or "", now, now, username),
            )
            added.append(code)
    return {"added": added, "exists": exists, "duplicates": duplicates,
            "skipped": exists + duplicates, "invalid": invalid}


def update_company(cid: int, data: dict, username: str = "") -> Optional[dict]:
    allowed = ["name", "legal_rep", "note", "sold_at", "phone", "phones", "phone_source",
               "group_name", "owner", "gov_account", "gov_password", "delay_account", "delay_password"]
    sets, vals = [], []
    for k in allowed:
        if k in data and data[k] is not None:
            sets.append(f"{k}=?")
            vals.append(str(data[k]).strip())
    if "phone" in data and "phones" not in data:
        sets.append("phones=?")
        vals.append(str(data["phone"]).strip())
    if "phone" in data and "phone_source" not in data:
        sets.append("phone_source=?")
        vals.append("手动录入")
    if "phone" in data:
        sets.append("phone_updated_at=?")
        vals.append(config.now_str())
    if not sets:
        return get_company(cid)
    sets.append("updated_at=?")
    vals.append(config.now_str())
    vals.append(cid)
    with db.get_db() as conn:
        old_row = conn.execute("SELECT * FROM companies WHERE id=?", (cid,)).fetchone()
        old = dict(old_row) if old_row else {}
        conn.execute(f"UPDATE companies SET {', '.join(sets)} WHERE id=?", vals)
        try:
            from . import ops
            newmap = {k: str(data[k]).strip() for k in allowed if k in data and data[k] is not None}
            ops.record_changes(conn, cid, old, newmap, source="人工编辑", changed_by=username or "")
        except Exception:
            pass
    return get_company(cid)


def delete_companies(ids: list[int]) -> int:
    if not ids:
        return 0
    marks = ",".join("?" for _ in ids)
    with db.get_db() as conn:
        cur = conn.execute(f"DELETE FROM companies WHERE id IN ({marks})", ids)
        return cur.rowcount


def get_company(cid: int) -> Optional[dict]:
    with db.get_db() as conn:
        row = conn.execute("SELECT * FROM companies WHERE id=?", (cid,)).fetchone()
    return dict(row) if row else None


def get_company_by_code(code: str) -> Optional[dict]:
    code = normalize_code(code)
    with db.get_db() as conn:
        row = conn.execute("SELECT * FROM companies WHERE credit_code=?", (code,)).fetchone()
    return dict(row) if row else None


def apply_fetch_result(cid: int, rec: dict) -> dict:
    """把抓取结果合并写回公司记录。失败时保留旧数据，只更新状态/错误。"""
    now = config.now_str()
    status = rec.get("status") or "ok"
    err = rec.get("error") or ""
    with db.get_db() as conn:
        row = conn.execute("SELECT * FROM companies WHERE id=?", (cid,)).fetchone()
        if not row:
            return {"ok": False, "error": "公司不存在"}
        old = dict(row)
        if status == "error":
            conn.execute(
                "UPDATE companies SET last_attempt_at=?, fetch_status='error', last_error=?, updated_at=? WHERE id=?",
                (now, err[:500], now, cid),
            )
            return {"ok": False, "status": "error", "error": err}
        if status == "notfound":
            # 四库平台无任何信息：不覆盖旧数据；若原本也没有任何信息，则纳入「异常公司」由管理员人工处理
            has_info = bool((old.get("name") or "").strip() or (old.get("safety_cert_no") or "").strip() or (old.get("qual_cert_nos") or "").strip())
            sets = ["fetched_at=?", "last_attempt_at=?", "fetch_status=?", "last_error=?", "updated_at=?"]
            vals = [now, now, status, err[:500], now]
            if not has_info:
                sets += ["is_abnormal=?", "abnormal_reason=?", "abnormal_at=?"]
                vals += [1, "四库平台未查到该企业任何信息", now]
            vals.append(cid)
            conn.execute(f"UPDATE companies SET {', '.join(sets)} WHERE id=?", vals)
            return {"ok": True, "status": status, "abnormal": not has_info}
        sets, vals = [], []
        newmap = {}
        for k in FETCH_FIELDS:
            if k not in rec:
                continue
            v = rec.get(k)
            if status == "partial":
                # 部分成功：空值不覆盖旧值
                if v in (None, "", 0) and k not in ("qual_count", "qual_abnormal_count"):
                    continue
                if v in (None, ""):
                    continue
            if k == "name" and not (v or "").strip():
                continue  # 不拿空名字覆盖旧名字
            if k in ("qual_count", "qual_abnormal_count"):
                try:
                    v = int(v or 0)
                except Exception:
                    v = 0
            sets.append(f"{k}=?")
            vals.append("" if v is None else v)
            newmap[k] = "" if v is None else v
        sets += ["fetched_at=?", "last_attempt_at=?", "fetch_status=?", "last_error=?", "updated_at=?"]
        vals += [now, now, status, err[:500], now]
        # 本次查到了有效信息：若此前在「异常公司」中，自动移出恢复正常
        if status in ("ok", "partial") and (
            (rec.get("name") or "").strip() or (rec.get("safety_cert_no") or "").strip() or (rec.get("qual_cert_nos") or "").strip()
        ):
            sets += ["is_abnormal=?", "abnormal_reason=?", "abnormal_at=?"]
            vals += [0, "", ""]
        vals.append(cid)
        conn.execute(f"UPDATE companies SET {', '.join(sets)} WHERE id=?", vals)
        try:
            from . import ops
            ops.record_changes(conn, cid, old, newmap, source="四库查询")
        except Exception:
            pass
    return {"ok": True, "status": status}


def set_vip(ids: list[int], vip: bool) -> int:
    """设置/取消 VIP 客户组。"""
    ids = [int(i) for i in ids if str(i).isdigit()]
    if not ids:
        return 0
    now = config.now_str()
    marks = ",".join("?" for _ in ids)
    with db.get_db() as conn:
        cur = conn.execute(
            f"UPDATE companies SET vip=?, vip_since=CASE WHEN ?=1 THEN COALESCE(NULLIF(vip_since,''), ?) ELSE '' END, updated_at=? WHERE id IN ({marks})",
            [1 if vip else 0, 1 if vip else 0, now, now] + ids,
        )
        return cur.rowcount


def restore_company(cid: int) -> bool:
    """把异常公司恢复为正常公司（人工处理后放回正常列表）。"""
    with db.get_db() as conn:
        cur = conn.execute(
            "UPDATE companies SET is_abnormal=0, abnormal_reason='', abnormal_at='', updated_at=? WHERE id=?",
            (config.now_str(), cid),
        )
        return cur.rowcount > 0


def abnormal_count() -> int:
    with db.get_db() as conn:
        return conn.execute("SELECT COUNT(*) c FROM companies WHERE COALESCE(is_abnormal,0)=1").fetchone()["c"]


def mark_abnormal(cid: int, reason: str) -> bool:
    """把公司纳入「异常公司」并标注原因（例如电话查询发现工商已注销）。"""
    now = config.now_str()
    with db.get_db() as conn:
        cur = conn.execute(
            "UPDATE companies SET is_abnormal=1, abnormal_reason=?, "
            "abnormal_at=CASE WHEN COALESCE(abnormal_at,'')='' THEN ? ELSE abnormal_at END, updated_at=? WHERE id=?",
            (reason, now, now, cid),
        )
        return cur.rowcount > 0


def no_phone_companies() -> list[dict]:
    """正常公司中尚未获取到电话号码的公司（用于任务中心「无电话号码获取」）。"""
    with db.get_db() as conn:
        rows = conn.execute(
            "SELECT id, credit_code, name, phone, phones FROM companies "
            "WHERE COALESCE(is_abnormal,0)=0 AND TRIM(COALESCE(phone,''))='' AND TRIM(COALESCE(phones,''))='' "
            "ORDER BY id"
        ).fetchall()
    return [dict(r) for r in rows]


def vip_alerts(settings: Optional[dict] = None) -> dict:
    """主页 VIP 客户组提醒：
    1) 异常名单命中 VIP 客户组；
    2) VIP 客户组安许/资质到期前 remind_days 天（默认 180 天）内、或已过期。
    """
    settings = settings or db.get_settings()
    alarm = settings.get("alarm")
    vcfg = settings.get("vip") or {}
    try:
        remind_days = int(vcfg.get("remind_days") or 180)
    except Exception:
        remind_days = 180
    today = date.today()
    rows = [r for r in list_all(alarm, today) if r.get("vip")]
    expiry: list[dict] = []
    for r in rows:
        items = []
        s = r.get("safety_days_left")
        q = r.get("qual_days_left")
        if s not in ("", None):
            try:
                if int(s) <= remind_days:
                    items.append({"kind": "安许", "date": r.get("safety_valid_until") or "", "days": int(s)})
            except Exception:
                pass
        if q not in ("", None):
            try:
                if int(q) <= remind_days:
                    items.append({"kind": "资质", "date": r.get("qual_valid_until") or "", "days": int(q)})
            except Exception:
                pass
        if items:
            rr = dict(r)
            rr["vip_expiry_items"] = items
            expiry.append(rr)
    expiry.sort(key=lambda r: min(int(it["days"]) for it in r["vip_expiry_items"]))
    with db.get_db() as conn:
        arows = conn.execute(
            "SELECT h.company_id, h.is_new, h.acknowledged, a.id AS anomaly_id, a.personname, a.corpname, "
            "a.specialtytypnum, a.zczy, a.label_reasons, a.effectdate, c.name AS company_name, c.credit_code "
            "FROM anomaly_hits h JOIN anomaly_records a ON a.id=h.anomaly_id JOIN companies c ON c.id=h.company_id "
            "WHERE c.vip=1 AND COALESCE(c.is_abnormal,0)=0 ORDER BY c.name, a.personname"
        ).fetchall()
    by_company: dict[int, dict] = {}
    for a in arows:
        d = dict(a)
        key = int(d["company_id"])
        item = by_company.setdefault(key, {
            "company_id": key, "company_name": d.get("company_name") or "", "credit_code": d.get("credit_code") or "",
            "persons": [], "new_count": 0,
        })
        item["persons"].append({
            "anomaly_id": d.get("anomaly_id"), "personname": d.get("personname") or "", "corpname": d.get("corpname") or "",
            "zczy": d.get("zczy") or "", "label_reasons": d.get("label_reasons") or "", "effectdate": d.get("effectdate") or "",
            "is_new": int(d.get("is_new") or 0), "acknowledged": int(d.get("acknowledged") or 0),
        })
        if d.get("is_new"):
            item["new_count"] += 1
    anomaly_list = sorted(by_company.values(), key=lambda x: (-x["new_count"], -len(x["persons"]), x["company_name"]))
    return {
        "remind_days": remind_days, "vip_total": len(rows),
        "expiry": expiry, "expiry_count": len(expiry),
        "anomaly": anomaly_list, "anomaly_person_count": len(arows), "anomaly_company_count": len(anomaly_list),
    }


def list_all(alarm: Optional[dict] = None, today: Optional[date] = None, include_abnormal: bool = False) -> list[dict]:
    """默认不包含「异常公司」（已收纳，管理端「异常公司」页单独处理）。"""
    sql = "SELECT * FROM companies" + ("" if include_abnormal else " WHERE COALESCE(is_abnormal,0)=0") + " ORDER BY id DESC"
    with db.get_db() as conn:
        rows = [dict(r) for r in conn.execute(sql).fetchall()]
    return [fields.decorate(r, alarm, today) for r in rows]


def filter_rows(rows: list[dict], params: dict, today: Optional[date] = None) -> list[dict]:
    """按查询条件过滤（rows 应为 decorate 过的行）。"""
    today = today or date.today()
    q = (params.get("q") or "").strip().lower()
    status = (params.get("status") or "").strip()
    alarm_f = (params.get("alarm") or "").strip()
    stale_days = params.get("stale_days")
    missing = str(params.get("missing") or "").strip() in ("1", "true", "yes")
    vip_f = str(params.get("vip") or "").strip() in ("1", "true", "yes")
    abnormal_f = str(params.get("abnormal") or "").strip().lower()
    group_f = (params.get("group_name") or "").strip()
    owner_f = (params.get("owner") or "").strip()
    out = []
    for r in rows:
        if abnormal_f in ("1", "true", "yes"):
            if not r.get("is_abnormal"):
                continue
        elif abnormal_f == "0":
            if r.get("is_abnormal"):
                continue
        if vip_f and not r.get("vip"):
            continue
        if group_f and (r.get("group_name") or "") != group_f:
            continue
        if owner_f and owner_f not in (r.get("owner") or ""):
            continue
        if q:
            hay = " ".join(str(r.get(k) or "") for k in (
                "name", "credit_code", "legal_rep", "phone", "phones", "note",
                "qual_cert_nos", "safety_cert_no", "group_name", "owner")).lower()
            if q not in hay:
                continue
        if status and (r.get("fetch_status") or "") != status:
            continue
        if alarm_f:
            s_level = int(r.get("safety_alert", {}).get("level", 0))
            q_level = int(r.get("qual_alert", {}).get("level", 0))
            if alarm_f in ("any", "alert"):
                if max(s_level, q_level) < 1:
                    continue
            elif alarm_f == "safety":
                if s_level < 1:
                    continue
            elif alarm_f == "qual":
                if q_level < 1:
                    continue
            elif alarm_f == "urgent":
                if max(s_level, q_level) < 3:
                    continue
            elif alarm_f == "expired":
                if max(s_level, q_level) < 4:
                    continue
            elif alarm_f == "qual_expired":
                if q_level != 4 and "已过期" not in str(r.get("qual_status") or ""):
                    continue
            elif alarm_f == "safety_expired":
                if s_level != 4 and "已过期" not in str(r.get("safety_status") or ""):
                    continue
            elif alarm_f == "no_qual":
                has_qual = bool((r.get("qual_cert_nos") or "").strip()) or int(r.get("qual_count") or 0) > 0
                if has_qual or (r.get("fetch_status") or "") in ("pending", "error"):
                    continue
            elif alarm_f == "no_safety":
                has_safety = bool((r.get("safety_cert_no") or "").strip()) or bool((r.get("safety_valid_until") or "").strip())
                if has_safety or (r.get("fetch_status") or "") in ("pending", "error"):
                    continue
            elif alarm_f == "insufficient":
                insufficient = (
                    str(r.get("personnel_sufficient") or "").strip() == "不足"
                    or "注册人员不足" in str(r.get("qual_status") or "")
                    or int(r.get("qual_abnormal_count") or 0) > 0
                )
                if not insufficient:
                    continue
        if stale_days not in (None, "", "0", 0):
            try:
                n = int(stale_days)
            except Exception:
                n = 0
            if n > 0:
                fa = fields.parse_date((r.get("fetched_at") or "")[:10])
                if fa and (today - fa).days < n:
                    continue
                if r.get("fetch_status") == "pending":
                    pass  # 从未查询过也算需要查询
        if missing:
            if (r.get("name") or "").strip() and (r.get("safety_cert_no") or "").strip() and (r.get("qual_cert_nos") or "").strip():
                continue
        out.append(r)
    return out


def sort_rows(rows: list[dict], sort: str = "") -> list[dict]:
    if sort == "name":
        return sorted(rows, key=lambda r: (r.get("name") or "~", r.get("id") or 0))
    if sort == "safety":
        return sorted(rows, key=lambda r: (r.get("safety_days_left") if r.get("safety_days_left") != "" else 99999, r.get("id") or 0))
    if sort == "qual":
        return sorted(rows, key=lambda r: (r.get("qual_days_left") if r.get("qual_days_left") != "" else 99999, r.get("id") or 0))
    if sort == "fetched_at":
        return sorted(rows, key=lambda r: (r.get("fetched_at") or "", r.get("id") or 0))
    # default：告警严重的排前面，其次最新录入
    return sorted(rows, key=lambda r: (-fields.alarm_rank(r), -(r.get("id") or 0)))


def paginate(rows: list[dict], page: int = 1, page_size: int = 50) -> dict:
    """分页；page_size<=0 表示「全部」（单页展示全部记录）。"""
    page = max(1, int(page or 1))
    try:
        ps = int(page_size)
    except Exception:
        ps = 50
    total = len(rows)
    if ps <= 0:
        return {"items": rows, "total": total, "page": 1, "page_size": max(1, total), "pages": 1, "all": True}
    page_size = min(100000, ps)
    total = len(rows)
    pages = max(1, (total + page_size - 1) // page_size)
    if page > pages:
        page = pages
    start = (page - 1) * page_size
    return {"items": rows[start:start + page_size], "total": total, "page": page, "page_size": page_size, "pages": pages}


def dashboard_stats(alarm: Optional[dict] = None) -> dict:
    today = date.today()
    rows = list_all(alarm, today)
    total = len(rows)
    st = {
        "total": total,
        "ok": sum(1 for r in rows if r["fetch_status"] == "ok"),
        "partial": sum(1 for r in rows if r["fetch_status"] == "partial"),
        "error": sum(1 for r in rows if r["fetch_status"] == "error"),
        "pending": sum(1 for r in rows if r["fetch_status"] == "pending"),
        "notfound": sum(1 for r in rows if r["fetch_status"] == "notfound"),
        "missing_info": sum(1 for r in rows if not (r.get("name") or "").strip() or not (r.get("safety_cert_no") or "").strip() or not (r.get("qual_cert_nos") or "").strip()),
        "safety_alert": sum(1 for r in rows if int(r["safety_alert"]["level"]) >= 1),
        "safety_expired": sum(1 for r in rows if int(r["safety_alert"]["level"]) == 4),
        "qual_alert": sum(1 for r in rows if int(r["qual_alert"]["level"]) >= 1),
        "qual_expired": sum(1 for r in rows if int(r["qual_alert"]["level"]) == 4),
        "insufficient": sum(1 for r in rows if r.get("personnel_sufficient") == "不足"),
        "no_phone": sum(1 for r in rows if not (r.get("phone") or "").strip()),
        "stale_30": sum(1 for r in rows if _is_stale(r, 30, today)),
        "vip_total": sum(1 for r in rows if r.get("vip")),
    }
    st["alert_total"] = sum(1 for r in rows if fields.alarm_rank(r) >= 1)
    st["urgent"] = sum(1 for r in rows if fields.alarm_rank(r) >= 3)
    with db.get_db() as conn:
        st["abnormal"] = conn.execute("SELECT COUNT(*) c FROM companies WHERE COALESCE(is_abnormal,0)=1").fetchone()["c"]
        st["new_anomaly_hits"] = conn.execute("SELECT COUNT(*) c FROM anomaly_hits WHERE is_new=1").fetchone()["c"]
        st["anomaly_hit_total"] = conn.execute("SELECT COUNT(*) c FROM anomaly_hits").fetchone()["c"]
        st["anomaly_ack"] = conn.execute("SELECT COUNT(*) c FROM anomaly_hits WHERE acknowledged=1").fetchone()["c"]
        st["jobs_running"] = conn.execute("SELECT COUNT(*) c FROM jobs WHERE status IN ('running','queued','paused')").fetchone()["c"]
        st["unread_notifications"] = conn.execute("SELECT COUNT(*) c FROM notifications WHERE is_read=0").fetchone()["c"]
    return st


def _is_stale(r: dict, days: int, today: Optional[date] = None) -> bool:
    today = today or date.today()
    fa = fields.parse_date((r.get("fetched_at") or "")[:10])
    if not fa:
        return True
    return (today - fa).days >= days


def expiring_rows(alarm: Optional[dict] = None, keyword: str = "") -> list[dict]:
    """到期预警清单：安许/资质任一进入报警阈值或已过期。"""
    rows = list_all(alarm)
    out = [r for r in rows if fields.alarm_rank(r) >= 1]
    if keyword:
        kw = keyword.lower()
        out = [r for r in out if kw in (r.get("name") or "").lower() or kw in (r.get("credit_code") or "").lower()]
    return sort_rows(out, "default")


def stale_rows(days: int, alarm: Optional[dict] = None) -> list[dict]:
    today = date.today()
    return [r for r in list_all(alarm, today) if _is_stale(r, days, today)]


def refresh_candidates(scope: str, sched: dict, only_codes: Optional[list[str]] = None) -> list[dict]:
    """按定时/手工任务的范围挑选待查询公司。"""
    today = date.today()
    scope = (scope or "all").strip()
    if scope == "abnormal":
        all_rows = list_all(None, today, include_abnormal=True)
        return sorted([r for r in all_rows if r.get("is_abnormal")], key=lambda r: r["id"])
    rows = list_all(None, today)
    if only_codes:
        codes = {normalize_code(c) for c in only_codes}
        rows = [r for r in rows if r["credit_code"] in codes]
        return sorted(rows, key=lambda r: r["id"])
    if scope == "vip":
        # VIP 客户组：每天更新全部 VIP 公司（不看上次查询日期）
        rows = [r for r in rows if r.get("vip")]
        return sort_rows(rows, "fetched_at")
    if scope == "stale":
        days = int(sched.get("stale_days") or 30)
        rows = [r for r in rows if _is_stale(r, days, today)]
    elif scope == "missing":
        rows = [r for r in rows if not (r.get("name") or "").strip() or not (r.get("safety_cert_no") or "").strip() or not (r.get("qual_cert_nos") or "").strip()]
    elif scope == "failed":
        rows = [r for r in rows if r.get("fetch_status") in ("error", "partial")]
    elif scope == "expiring":
        days = int(sched.get("expiring_days") or 30)
        def near(r: dict) -> bool:
            s = r.get("safety_days_left"); q = r.get("qual_days_left")
            for v in (s, q):
                if v != "" and v is not None and -3650 < int(v) <= days:
                    return True
            return False
        rows = [r for r in rows if near(r)]
    elif scope == "pending":
        rows = [r for r in rows if r.get("fetch_status") == "pending"]
    # 其他情况 all：全部
    rows = sort_rows(rows, "fetched_at")
    return rows