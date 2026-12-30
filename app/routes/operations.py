# -*- coding: utf-8 -*-
"""到期预警、异常人员名单、任务中心与通知。"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from .. import db, fields, security
from ..services import anomaly, companies, export, jobs, ops


from .common import (  # noqa: F401
    _ctx, _download_headers, _is_readonly, _json_body, _require_admin, _require_client, _require_staff, templates,
)

router = APIRouter()


# ---------------------------------------------------------------------------
# 管理端：到期预警
# ---------------------------------------------------------------------------
@router.get("/api/admin/alerts")
def api_admin_alerts(request: Request):
    _require_staff(request)
    qp = dict(request.query_params)
    settings = db.get_settings()
    rows = companies.expiring_rows(settings.get("alarm"), qp.get("keyword") or "")
    cols = ["name", "credit_code", "safety_cert_no", "safety_status", "safety_valid_until", "safety_days_left",
            "qual_cert_nos", "qual_valid_until", "qual_days_left", "qual_status", "personnel_sufficient", "phone", "note", "vip"]
    actions = ops.actions_map()
    items = []
    for r in rows:
        it = {k: r.get(k, "") for k in cols}
        it["id"] = r["id"]
        it["safety_alert"] = r["safety_alert"]
        it["qual_alert"] = r["qual_alert"]
        act = actions.get(int(r["id"])) or {}
        it["action_status"] = act.get("status") or "pending"
        it["action_status_label"] = ops.ACTION_STATUS_LABELS.get(act.get("status") or "pending", "待处理")
        it["action_owner"] = act.get("owner") or ""
        it["action_note"] = act.get("note") or ""
        it["next_remind_at"] = act.get("next_remind_at") or ""
        it["action_updated_at"] = act.get("updated_at") or ""
        it["action_updated_by"] = act.get("updated_by") or ""
        it["has_action"] = bool(act)
        # 便于前端筛选：资质/安许是否已过期、是否无证、注册人员是否不足
        it["qual_expired"] = (int(r["qual_alert"]["level"]) == 4) or ("已过期" in str(r.get("qual_status") or ""))
        it["safety_expired"] = (int(r["safety_alert"]["level"]) == 4) or ("已过期" in str(r.get("safety_status") or ""))
        it["no_qual"] = (not str(r.get("qual_cert_nos") or "").strip()) and int(r.get("qual_count") or 0) == 0
        it["no_safety"] = (not str(r.get("safety_cert_no") or "").strip()) and (not str(r.get("safety_valid_until") or "").strip())
        it["insufficient"] = (
            str(r.get("personnel_sufficient") or "").strip() == "不足"
            or "注册人员不足" in str(r.get("qual_status") or "")
            or int(r.get("qual_abnormal_count") or 0) > 0
        )
        items.append(it)
    return {"items": items, "total": len(items), "alarm": settings.get("alarm"),
            "columns": [{"key": k, "label": fields.FIELD_LABELS[k]} for k in cols]}


# ---------------------------------------------------------------------------
# 管理端：异常人员名单
# ---------------------------------------------------------------------------
@router.get("/api/admin/anomalies")
def api_admin_anomalies(request: Request):
    _require_staff(request)
    qp = dict(request.query_params)
    res = anomaly.list_anomalies(
        keyword=qp.get("keyword") or "",
        only_hits=str(qp.get("only_hits") or "") in ("1", "true", "yes"),
        builders_only=str(qp.get("builders_only") or "1") in ("1", "true", "yes"),
        page=int(qp.get("page") or 1),
        page_size=int(qp.get("page_size") or 50),
        company_id=int(qp["company_id"]) if str(qp.get("company_id") or "").isdigit() else None,
        ack=qp.get("ack") or "",
        vip_only=str(qp.get("vip") or "") in ("1", "true", "yes"),
    )
    res["stats"] = anomaly.stats()
    return res


@router.post("/api/admin/anomalies/sync")
async def api_admin_anomaly_sync(request: Request):
    user = _require_admin(request)
    data = await _json_body(request)
    if jobs.has_running("anomaly"):
        aj = jobs.active_job("anomaly")
        return JSONResponse({"ok": False, "message": "已有异常名单同步任务在进行中（#%s）" % (aj or {}).get("id"),
                             "active_job_id": (aj or {}).get("id"), "job": jobs.get_job(aj["id"]) if aj else None}, status_code=409)
    mode = (data.get("mode") or "full").strip()
    if mode == "quick":
        corpname = (data.get("corpname") or "").strip()
        if not corpname:
            return JSONResponse({"ok": False, "message": "请输入要核对的注册单位名称"}, status_code=400)
        res = jobs.create_job("anomaly", "快速核对：%s" % corpname, {"mode": "quick", "corpname": corpname}, None, created_by=user["username"])
    else:
        res = jobs.create_job("anomaly", "同步异常注册人员名单（全部页面）", {"resume": bool(data.get("resume", True))}, None, created_by=user["username"])
    db.audit(user["username"], "admin", "start_anomaly_sync", "mode=%s" % mode, security.client_ip(request))
    return {"ok": True, "job_id": res["id"], "message": "已创建任务 #%d" % res["id"]}


@router.post("/api/admin/anomalies/ack")
async def api_admin_anomaly_ack(request: Request):
    user = _require_admin(request)
    data = await _json_body(request)
    ids = [str(x).strip() for x in (data.get("ids") or []) if str(x).strip()]
    cid = data.get("company_id")
    n = anomaly.ack_hits(
        ids=ids or None, company_id=int(cid) if cid else None, all_hits=bool(data.get("all")),
        resolution=(data.get("resolution") or "").strip(),
        handler=(data.get("handler") or "").strip(),
        handled_at=(data.get("handled_at") or "").strip(),
        follow_note=(data.get("follow_note") or "").strip(),
    )
    db.audit(user["username"], "admin", "anomaly_ack", "确认 %d 条" % n, security.client_ip(request))
    return {"ok": True, "message": "已标记已处理 %d 条" % n}


@router.get("/api/admin/anomalies/export")
def api_admin_anomaly_export(request: Request):
    user = _require_admin(request)
    qp = dict(request.query_params)
    res = anomaly.list_anomalies(
        keyword=qp.get("keyword") or "",
        only_hits=str(qp.get("only_hits") or "") in ("1", "true", "yes"),
        builders_only=str(qp.get("builders_only") or "1") in ("1", "true", "yes"),
        page=1, page_size=100000,
        ack=qp.get("ack") or "",
        vip_only=str(qp.get("vip") or "") in ("1", "true", "yes"),
    )
    content = export.anomaly_xlsx_bytes(res["items"])
    fname = "异常注册人员名单_%s.xlsx" % datetime.now().strftime("%Y%m%d_%H%M%S")
    db.audit(user["username"], "admin", "export_anomaly", "%d 条" % len(res["items"]), security.client_ip(request))
    return Response(content=content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers=_download_headers(fname))


# ---------------------------------------------------------------------------
# 管理端：任务中心
# ---------------------------------------------------------------------------
@router.get("/api/admin/jobs")
def api_admin_jobs(request: Request):
    # 任务中心仅管理端可见，客户端不可查看正在进行的任务列表
    _require_admin(request)
    limit = int(request.query_params.get("limit") or 30)
    return {"items": jobs.list_jobs(limit)}


@router.get("/api/admin/jobs/{job_id}")
def api_admin_job(request: Request, job_id: int):
    user = _require_staff(request)
    j = jobs.get_job(job_id)
    if not j:
        raise HTTPException(404, "任务不存在")
    if _is_readonly(user):
        # 客户端只能查看自己发起的「获取详尽信息」进度，不能查看其它进行中任务
        if j.get("kind") != "detail" or j.get("created_by") != user["username"]:
            raise HTTPException(403, "无权查看该任务")
    return j


@router.post("/api/admin/jobs/{job_id}/{action}")
async def api_admin_job_action(request: Request, job_id: int, action: str):
    user = _require_admin(request)
    if action == "pause":
        jobs.pause_job(job_id)
        msg = "已请求暂停"
    elif action == "resume":
        jobs.resume_job(job_id)
        msg = "已继续"
    elif action == "cancel":
        jobs.cancel_job(job_id)
        msg = "已请求取消"
    else:
        raise HTTPException(400, "未知操作")
    db.audit(user["username"], "admin", "job_" + action, "#%d" % job_id, security.client_ip(request))
    return {"ok": True, "message": msg, "job": jobs.get_job(job_id)}


# ---------------------------------------------------------------------------
# 管理端：通知 / 设置
# ---------------------------------------------------------------------------
@router.post("/api/admin/notifications/read")
async def api_admin_notifications_read(request: Request):
    _require_admin(request)
    data = await _json_body(request)
    with db.get_db() as conn:
        if data.get("all"):
            conn.execute("UPDATE notifications SET is_read=1")
        elif data.get("id"):
            conn.execute("UPDATE notifications SET is_read=1 WHERE id=?", (int(data["id"]),))
        else:
            conn.execute("UPDATE notifications SET is_read=1 WHERE kind=?", (data.get("kind") or "",))
    return {"ok": True}
