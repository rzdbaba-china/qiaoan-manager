# -*- coding: utf-8 -*-
"""2.2 新增路由模块：人员证书预警、预警处置、附件归档、变更记录、异步导出、失败重试、全局搜索。

从 main.py 拆出的第一个业务路由模块；后续新功能继续按模块放到 app/routes/ 下。
"""
from __future__ import annotations

import base64
import json
import os
import re
from datetime import datetime
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.templating import Jinja2Templates

from .. import config, columns as column_defs, db, fields, security
from ..services import companies, company_accounts, export, jobs, ops

router = APIRouter()
templates = Jinja2Templates(directory=str(config.APP_DIR / "templates"))


def _ctx(request: Request, user: dict, active: str = "", **extra) -> dict:
    ctx = {
        "request": request, "user": user, "active": active, "app_name": config.APP_NAME,
        "app_short": config.APP_SHORT, "version": config.VERSION,
        "field_labels": fields.FIELD_LABELS, "all_columns": fields.ALL_COLUMNS,
        "readonly": user.get("role") != "admin",
    }
    ctx.update(extra)
    return ctx


async def _json(request: Request) -> dict:
    try:
        raw = await request.body()
        data = json.loads(raw.decode("utf-8")) if raw else {}
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _download_headers(filename: str) -> dict:
    return {"Content-Disposition": "attachment; filename=\"download\"; filename*=UTF-8''" + quote(filename)}


# ---------------------------------------------------------------------------
# 页面
# ---------------------------------------------------------------------------
@router.get("/admin/person-alerts", include_in_schema=False)
def person_alerts_page(request: Request):
    user = security.require_page_user(request)
    settings = db.get_settings()
    return templates.TemplateResponse(request, "admin/person_alerts.html", _ctx(
        request, user, "person_alerts", settings=settings,
        column_meta=column_defs.page_meta(settings, "person_alerts", column_defs.role_of(user))))


# ---------------------------------------------------------------------------
# 人员证书到期预警中心
# ---------------------------------------------------------------------------
@router.get("/api/admin/person-alerts")
def api_person_alerts(request: Request):
    security.require_api_user(request)
    qp = dict(request.query_params)
    res = ops.person_alerts(
        keyword=qp.get("keyword") or "",
        status=qp.get("status") or "",
        vip_only=str(qp.get("vip") or "") in ("1", "true", "yes"),
        kind=qp.get("kind") or "",
    )
    return res


@router.get("/api/admin/person-alerts/export")
def api_person_alerts_export(request: Request):
    user = security.require_api_user(request, "admin")
    qp = dict(request.query_params)
    res = ops.person_alerts(
        keyword=qp.get("keyword") or "", status=qp.get("status") or "",
        vip_only=str(qp.get("vip") or "") in ("1", "true", "yes"), kind=qp.get("kind") or "",
    )
    from openpyxl import Workbook
    from ..services.export import _style_sheet, _fill_body_style
    wb = Workbook()
    ws = wb.active
    ws.title = "人员证书到期预警"
    headers = ["公司名称", "统一社会信用代码", "VIP", "负责人", "客户分组", "姓名", "人员类别", "证书类别/工种",
               "岗位/专业", "证书编号", "发证单位", "发证日期", "有效期至", "剩余天数", "证书状态", "公司电话"]
    ws.append(headers)
    _style_sheet(ws, headers, [28, 20, 8, 10, 14, 10, 12, 18, 14, 24, 22, 12, 12, 10, 12, 16])
    for it in res["items"]:
        ws.append([it.get(k) or "" for k in (
            "company_name", "credit_code", "vip", "owner", "group_name", "personname", "kind_label",
            "cert_category", "post", "cert_no", "issuer", "issue_date", "valid_until", "days_left",
            "status_text", "phone")])
    _fill_body_style(ws, wrap=True)
    import io
    bio = io.BytesIO()
    wb.save(bio)
    db.audit(user["username"], "admin", "export_person_alerts", "%d 条" % len(res["items"]), security.client_ip(request))
    fname = "人员证书到期预警_%s.xlsx" % datetime.now().strftime("%Y%m%d_%H%M%S")
    return Response(content=bio.getvalue(),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers=_download_headers(fname))


# ---------------------------------------------------------------------------
# 预警处置闭环
# ---------------------------------------------------------------------------
@router.post("/api/admin/alert-actions/{cid}")
async def api_save_alert_action(cid: int, request: Request):
    user = security.require_api_user(request, "admin")
    comp = companies.get_company(cid)
    if not comp:
        raise HTTPException(404, "公司不存在")
    data = await _json(request)
    res = ops.save_action(
        cid, status=(data.get("status") or "pending"), owner=(data.get("owner") or ""),
        note=(data.get("note") or ""), next_remind_at=(data.get("next_remind_at") or ""),
        username=user["username"],
    )
    db.audit(user["username"], "admin", "alert_action", "#%d %s %s" % (cid, comp.get("name"), res.get("status")),
             security.client_ip(request))
    return {"ok": True, "action": res, "message": "预警处置信息已保存"}


# ---------------------------------------------------------------------------
# 公司变更记录 / 附件归档
# ---------------------------------------------------------------------------
@router.get("/api/admin/changes")
def api_recent_changes(request: Request):
    security.require_api_user(request)
    limit = int(request.query_params.get("limit") or 100)
    return {"items": ops.recent_changes(limit)}


@router.get("/api/admin/companies/{cid}/ops")
def api_company_ops(cid: int, request: Request):
    user = security.require_api_user(request, "admin")
    comp = companies.get_company(cid)
    if not comp:
        raise HTTPException(404, "公司不存在")
    return {
        "ok": True,
        "company": {k: comp.get(k) or "" for k in (
            "id", "name", "credit_code", "group_name", "owner", "gov_account", "gov_password",
            "delay_account", "delay_password")},
        "changes": ops.list_changes(cid, 80),
        "attachments": ops.list_attachments(cid),
        "action": ops.get_action(cid) or {},
        "categories": ops.ATTACHMENT_CATEGORIES,
    }


@router.post("/api/admin/companies/{cid}/attachments")
async def api_upload_attachment(cid: int, request: Request, filename: str = "未命名文件",
                                category: str = "其他", note: str = ""):
    user = security.require_api_user(request, "admin")
    if not companies.get_company(cid):
        raise HTTPException(404, "公司不存在")
    content = await request.body()
    try:
        rec = ops.save_attachment(cid, filename, category, content, note=note,
                                  username=user["username"], mime=request.headers.get("content-type") or "")
    except ValueError as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)
    db.audit(user["username"], "admin", "upload_attachment", "#%d %s (%s)" % (cid, filename, category),
             security.client_ip(request))
    return {"ok": True, "attachment": rec, "message": "附件已归档"}


@router.get("/api/admin/companies/{cid}/attachments/{aid}/download")
def api_download_attachment(cid: int, aid: int, request: Request):
    security.require_api_user(request, "admin")
    found = ops.attachment_path(cid, aid)
    if not found:
        raise HTTPException(404, "附件不存在或文件已丢失")
    path, rec = found
    return FileResponse(str(path), filename=rec.get("filename") or "attachment",
                        media_type=rec.get("mime") or "application/octet-stream")


@router.delete("/api/admin/companies/{cid}/attachments/{aid}")
def api_delete_attachment(cid: int, aid: int, request: Request):
    user = security.require_api_user(request, "admin")
    ok = ops.delete_attachment(cid, aid)
    if not ok:
        raise HTTPException(404, "附件不存在")
    db.audit(user["username"], "admin", "delete_attachment", "#%d att#%d" % (cid, aid), security.client_ip(request))
    return {"ok": True, "message": "附件已删除"}


# ---------------------------------------------------------------------------
# 全系统导出异步化
# ---------------------------------------------------------------------------
@router.post("/api/admin/export-all/jobs")
async def api_export_all_start(request: Request):
    user = security.require_api_user(request, "admin")
    aj = jobs.active_job("export")
    if aj:
        return JSONResponse({"ok": False, "message": "已有整系统导出任务在进行中（#%s）" % aj["id"],
                             "active_job_id": aj["id"]}, status_code=409)
    res = jobs.create_job("export", "整系统导出", {}, None, created_by=user["username"])
    db.audit(user["username"], "admin", "start_export_all", "#%d" % res["id"], security.client_ip(request))
    return {"ok": True, "job_id": res["id"], "message": "已创建整系统导出任务 #%d，生成后可在下方或任务中心下载" % res["id"]}


@router.get("/api/admin/exports")
def api_list_exports(request: Request):
    security.require_api_user(request, "admin")
    out = []
    try:
        config.EXPORT_DIR.mkdir(parents=True, exist_ok=True)
        for p in sorted(config.EXPORT_DIR.glob("qiaoan-system-export-*.xlsx"), key=lambda x: x.stat().st_mtime, reverse=True):
            st = p.stat()
            out.append({
                "filename": p.name, "size": st.st_size,
                "created_at": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                "url": "/api/admin/exports/" + p.name,
            })
    except Exception:
        pass
    return {"items": out}


@router.get("/api/admin/exports/{filename}")
def api_download_export(filename: str, request: Request):
    user = security.require_api_user(request, "admin")
    name = os.path.basename(filename or "")
    if not re.fullmatch(r"qiaoan-system-export-\d{8}_\d{6}\.xlsx", name):
        raise HTTPException(400, "非法文件名")
    p = config.EXPORT_DIR / name
    if not p.exists():
        raise HTTPException(404, "导出文件不存在或已被定期清理")
    db.audit(user["username"], "admin", "download_export", name, security.client_ip(request))
    return FileResponse(str(p), filename=name,
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ---------------------------------------------------------------------------
# 查询失败一键重试 + 失败原因分布
# ---------------------------------------------------------------------------
@router.get("/api/admin/jobs/{job_id}/failures")
def api_job_failures(job_id: int, request: Request):
    security.require_api_user(request, "admin")
    job = jobs.get_job(job_id)
    if not job:
        raise HTTPException(404, "任务不存在")
    dist: dict[str, int] = {}
    failed = []
    for it in job.get("items") or []:
        if it.get("status") in ("fail", "error"):
            failed.append(it)
            reason = (it.get("message") or "未知原因").strip() or "未知原因"
            dist[reason] = dist.get(reason, 0) + 1
    return {
        "job_id": job_id, "kind": job.get("kind"), "title": job.get("title"),
        "total": job.get("total") or 0, "failed": len(failed),
        "fail_count": job.get("fail_count") or len(failed),
        "reasons": [{"reason": k, "count": v} for k, v in sorted(dist.items(), key=lambda kv: -kv[1])],
        "items": failed[:1000],
        "retryable": job.get("kind") in ("refresh", "detail", "phone") and bool(failed),
    }


@router.post("/api/admin/jobs/{job_id}/retry-failed")
async def api_job_retry_failed(job_id: int, request: Request):
    user = security.require_api_user(request, "admin")
    job = jobs.get_job(job_id)
    if not job:
        raise HTTPException(404, "任务不存在")
    kind = job.get("kind") or ""
    if kind not in ("refresh", "detail", "phone"):
        return JSONResponse({"ok": False, "message": "该类型任务不支持按失败项重试"}, status_code=400)
    items = [it for it in (job.get("items") or []) if it.get("status") in ("fail", "error")]
    if not items:
        return JSONResponse({"ok": False, "message": "该任务没有失败项"}, status_code=400)
    if jobs.has_running(kind):
        aj = jobs.active_job(kind)
        return JSONResponse({"ok": False, "message": "已有同类型任务在进行中（#%s），请先等待完成或取消" % (aj or {}).get("id"),
                             "active_job_id": (aj or {}).get("id")}, status_code=409)
    params = {}
    try:
        params = json.loads(job.get("params_json") or "{}") or {}
    except Exception:
        params = {}
    new_items = []
    if kind == "detail":
        ids = []
        for it in items:
            ref = it.get("ref") or ""
            cid = int(ref.split(":")[1]) if ref.startswith("id:") and ref.split(":")[1].isdigit() else 0
            if cid and companies.get_company(cid):
                ids.append(cid)
                new_items.append(("id:%d" % cid, it.get("label") or ref))
        if not new_items:
            return JSONResponse({"ok": False, "message": "失败项对应的公司已不存在"}, status_code=400)
        new_params = {"company_ids": ids}
    else:
        for it in items:
            ref = it.get("ref") or ""
            if not ref:
                continue
            if ref.startswith("id:") or ref.startswith("code:"):
                new_items.append((ref, it.get("label") or ref))
        if not new_items:
            return JSONResponse({"ok": False, "message": "没有可重试的失败项"}, status_code=400)
        new_params = {k: v for k, v in params.items() if k in ("sources", "refresh", "override")}
        new_params["scope"] = "retry_failed"
    title = "重试失败项（%s，%d 项）" % (job.get("title") or kind, len(new_items))
    res = jobs.create_job(kind, title, new_params, new_items, created_by=user["username"])
    db.audit(user["username"], "admin", "retry_failed", "#%d %s → #%d (%d 项)" % (
        job_id, kind, res["id"], len(new_items)), security.client_ip(request))
    return {"ok": True, "job_id": res["id"], "total": len(new_items),
            "message": "已创建重试任务 #%d：%d 项失败记录" % (res["id"], len(new_items))}


# ---------------------------------------------------------------------------
# 公司账号批量导入（政务网账号/密码、三类人员延期账号/密码）
# ---------------------------------------------------------------------------
@router.get("/api/admin/companies/account-import/template")
def api_company_account_import_template(request: Request):
    security.require_api_user(request, "admin")
    with db.get_db() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT credit_code, name FROM companies ORDER BY id DESC").fetchall()]
    raw = export.company_account_template_xlsx(rows)
    fname = "公司账号批量导入模板.xlsx"
    return Response(content=raw,
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers=_download_headers(fname))


@router.post("/api/admin/companies/account-import")
async def api_company_account_import(request: Request):
    user = security.require_api_user(request, "admin")
    data = await _json(request)
    filename = str(data.get("filename") or "").strip() or "import.xlsx"
    b64 = str(data.get("data_base64") or "").strip()
    if b64.startswith("data:") and "," in b64:
        b64 = b64.split(",", 1)[1]
    if not b64:
        return JSONResponse({"ok": False, "message": "请选择要导入的模板文件"}, status_code=400)
    try:
        content = base64.b64decode(b64)
    except Exception:
        return JSONResponse({"ok": False, "message": "文件内容无法识别，请重新选择文件"}, status_code=400)
    try:
        rows = company_accounts.parse_import_file(filename, content)
    except ValueError as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)
    if not rows:
        return JSONResponse({"ok": False, "message": "表格中没有可导入的数据行（请在模板中填写账号或密码）"}, status_code=400)
    res = company_accounts.import_accounts(rows, user["username"])
    if res["blank"] == res["total"]:
        return JSONResponse({"ok": False, "message": "没有可导入的内容：模板中的账号/密码列都是空白，请填写后再上传"}, status_code=400)
    msg = "导入完成：共 %d 行，更新 %d 家公司（%d 个字段，其中按名称匹配补全 %d 家），无变化 %d 行，空行跳过 %d 行，失败 %d 行" % (
        res["total"], res["updated"], res["changed_fields"], res["matched_by_name"],
        res["unchanged"], res["blank"], res["failed"])
    db.audit(user["username"], "admin", "import_company_accounts",
             "共 %d 行，更新 %d 家，失败 %d 行" % (res["total"], res["updated"], res["failed"]),
             security.client_ip(request))
    return {"ok": True, **res, "message": msg}


# ---------------------------------------------------------------------------
# 全局统一搜索（管理端/客户端通用，返回精简结果）
# ---------------------------------------------------------------------------
@router.get("/api/global-search")
def api_global_search(request: Request):
    security.require_api_user(request)
    q = (request.query_params.get("q") or "").strip()
    if not q:
        return {"items": [], "total": 0}
    settings = db.get_settings()
    rows = companies.list_all(settings.get("alarm"), include_abnormal=True)
    rows = companies.filter_rows(rows, {"q": q}, today=None)
    items = []
    for r in rows[:30]:
        items.append({
            "id": r["id"], "name": r.get("name") or "", "credit_code": r.get("credit_code") or "",
            "legal_rep": r.get("legal_rep") or "", "phone": r.get("phone") or "",
            "vip": bool(r.get("vip")), "is_abnormal": bool(r.get("is_abnormal")),
            "fetch_status": r.get("fetch_status") or "", "note": r.get("note") or "",
            "group_name": r.get("group_name") or "", "owner": r.get("owner") or "",
        })
    return {"items": items, "total": len(rows)}