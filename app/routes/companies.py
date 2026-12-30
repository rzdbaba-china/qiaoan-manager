# -*- coding: utf-8 -*-
"""已售公司列表、CRUD、刷新、导出、详尽信息与客户端只读查询。"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from .. import config, db, fields, security
from ..services import cache_cleanup, companies, detail, export, jobs


from .common import (  # noqa: F401
    _ctx, _download_headers, _is_readonly, _json_body, _require_admin, _require_client, _require_staff, templates,
)

router = APIRouter()


# ---------------------------------------------------------------------------
# 管理端：公司列表 CRUD
# ---------------------------------------------------------------------------
def _filtered_admin_rows(params: dict) -> tuple[list[dict], dict]:
    settings = db.get_settings()
    alarm = settings.get("alarm")
    want_abnormal = str(params.get("abnormal") or "").strip().lower() in ("1", "true", "yes")
    rows = companies.list_all(alarm, include_abnormal=want_abnormal)
    rows = companies.filter_rows(rows, params)
    rows = companies.sort_rows(rows, params.get("sort") or "")
    return rows, settings


@router.get("/api/admin/companies")
def api_admin_companies(request: Request):
    user = _require_staff(request)
    qp = dict(request.query_params)
    if _is_readonly(user):
        # 异常公司仅管理端可见/处理；客户端只读查询正常公司
        qp.pop("abnormal", None)
    try:
        page = int(qp.get("page") or 1)
    except Exception:
        page = 1
    raw_ps = str(qp.get("page_size") or "").strip().lower()
    if raw_ps in ("all", "全部"):
        page_size = 0  # 0 = 全部（不分页）
    elif raw_ps:
        try:
            page_size = int(raw_ps)
        except Exception:
            page_size = 0
    else:
        page_size = 0
    rows, settings = _filtered_admin_rows(qp)
    display = settings.get("display") or {}
    readonly = _is_readonly(user)
    if not raw_ps:
        ps_key = "client_page_size" if readonly else "admin_page_size"
        try:
            page_size = int(display.get(ps_key) or display.get("admin_page_size") or 50)
        except Exception:
            page_size = 50
    pg = companies.paginate(rows, page, page_size)
    cols_key = "client_columns" if readonly else "admin_columns"
    default_cols = fields.ADMIN_DEFAULT_COLUMNS
    cols = [c for c in (display.get(cols_key) or default_cols) if c in fields.FIELDS]
    if not cols:
        cols = list(default_cols)
    pg["columns"] = [{"key": c, "label": fields.FIELD_LABELS[c]} for c in cols]
    pg["all_columns"] = [{"key": c, "label": fields.FIELD_LABELS[c], "group": fields.FIELDS[c]["group"]} for c in fields.ALL_COLUMNS]
    pg["alarm"] = settings.get("alarm")
    if readonly:
        # 客户端只读：不向前端下发公司政务网/延期账号密码等敏感字段
        sensitive = ("gov_account", "gov_password", "delay_account", "delay_password")
        for it in pg.get("items") or []:
            for k in sensitive:
                it.pop(k, None)
    return pg


@router.post("/api/admin/companies")
async def api_admin_add_companies(request: Request):
    user = _require_admin(request)
    data = await _json_body(request)
    text = data.get("codes") or ""
    note = (data.get("note") or "").strip()
    raw_codes = [x.strip() for x in str(text).replace("，", "\n").replace(",", "\n").replace(";", "\n").replace("；", "\n").replace(" ", "\n").replace("\t", "\n").split("\n") if x.strip()]
    if not raw_codes:
        return JSONResponse({"ok": False, "message": "请输入至少一个统一社会信用代码"}, status_code=400)
    res = companies.add_companies(raw_codes, user["username"], note)
    msg = "新增 %d 家；重复已跳过 %d 家（库中已存在 %d，本次输入重复 %d）；格式无效 %d 个" % (
        len(res["added"]), len(res["skipped"]), len(res["exists"]), len(res["duplicates"]), len(res["invalid"]))
    db.audit(user["username"], "admin", "add_companies", "新增 %d 家，已存在 %d，重复 %d，无效 %d" % (
        len(res["added"]), len(res["exists"]), len(res["duplicates"]), len(res["invalid"])), security.client_ip(request))
    return {"ok": True, **res, "message": msg}


@router.patch("/api/admin/companies/{cid}")
async def api_admin_update_company(cid: int, request: Request):
    user = _require_admin(request)
    data = await _json_body(request)
    res = companies.update_company(cid, data, user["username"])
    if not res:
        raise HTTPException(404, "公司不存在")
    db.audit(user["username"], "admin", "update_company", "#%d %s" % (cid, ",".join(data.keys())), security.client_ip(request))
    return {"ok": True, "message": "已保存"}


@router.post("/api/admin/companies/{cid}/vip")
async def api_admin_company_vip(cid: int, request: Request):
    """单个公司：加入 / 移出 VIP 客户组（body: {vip: true/false}）。"""
    user = _require_admin(request)
    data = await _json_body(request)
    comp = companies.get_company(cid)
    if not comp:
        raise HTTPException(404, "公司不存在")
    vip = bool(data.get("vip"))
    companies.set_vip([cid], vip)
    db.audit(user["username"], "admin", "set_vip", "#%d %s → %s" % (cid, comp.get("name") or comp["credit_code"], "VIP" if vip else "普通"), security.client_ip(request))
    return {"ok": True, "vip": 1 if vip else 0, "message": "已加入 VIP 客户组（每天自动更新四库信息）" if vip else "已移出 VIP 客户组"}


@router.post("/api/admin/companies/vip-batch")
async def api_admin_company_vip_batch(request: Request):
    """批量加入 / 移出 VIP 客户组（body: {ids: [...], vip: true/false}）。"""
    user = _require_admin(request)
    data = await _json_body(request)
    ids = [int(x) for x in (data.get("ids") or []) if str(x).isdigit()]
    if not ids:
        return JSONResponse({"ok": False, "message": "请先勾选公司"}, status_code=400)
    vip = bool(data.get("vip"))
    n = companies.set_vip(ids, vip)
    db.audit(user["username"], "admin", "set_vip_batch", "%d 家 → %s" % (n, "VIP" if vip else "普通"), security.client_ip(request))
    return {"ok": True, "message": ("已加入 VIP 客户组 %d 家" if vip else "已移出 VIP 客户组 %d 家") % n}


@router.post("/api/admin/companies/{cid}/restore")
async def api_admin_company_restore(cid: int, request: Request):
    """异常公司人工核实后恢复为正常公司。"""
    user = _require_admin(request)
    comp = companies.get_company(cid)
    if not comp:
        raise HTTPException(404, "公司不存在")
    companies.restore_company(cid)
    db.audit(user["username"], "admin", "restore_abnormal", "#%d %s" % (cid, comp.get("name") or comp["credit_code"]), security.client_ip(request))
    return {"ok": True, "message": "已恢复为正常公司（如需重新核验可再点「重新查询」）"}


@router.post("/api/admin/companies/delete")
async def api_admin_delete_companies(request: Request):
    user = _require_admin(request)
    data = await _json_body(request)
    ids = [int(x) for x in (data.get("ids") or []) if str(x).isdigit()]
    n = companies.delete_companies(ids)
    db.audit(user["username"], "admin", "delete_companies", "删除 %d 条：%s" % (n, ids[:20]), security.client_ip(request))
    return {"ok": True, "message": "已删除 %d 条" % n}


@router.post("/api/admin/companies/refresh")
async def api_admin_refresh(request: Request):
    user = _require_admin(request)
    data = await _json_body(request)
    if jobs.has_running("refresh"):
        aj = jobs.active_job("refresh")
        return JSONResponse({"ok": False, "message": "已有批量查询任务在进行中（#%s），请先等待完成或取消" % (aj or {}).get("id"),
                             "active_job_id": (aj or {}).get("id")}, status_code=409)
    settings = db.get_settings()
    sched = dict(settings.get("schedule") or {})
    override = {k: v for k, v in (data.get("override") or {}).items() if v not in (None, "")}
    sched_eff = {**sched, **override}
    ids = data.get("ids")
    codes = data.get("codes")
    scope = (data.get("scope") or "").strip()
    rows: list[dict] = []
    if codes and not ids:
        for code in codes:
            c = companies.get_company_by_code(code)
            if c:
                rows.append(c)
        scope = "selected"
    elif ids:
        for i in ids:
            try:
                c = companies.get_company(int(i))
                if c:
                    rows.append(c)
            except Exception:
                pass
        scope = "selected"
    else:
        if not scope:
            scope = "all"
        rows = companies.refresh_candidates(scope, sched_eff)
    if not rows:
        return JSONResponse({"ok": False, "message": "没有符合条件的公司需要查询"}, status_code=400)
    items = [(f"id:{r['id']}", r.get("name") or r["credit_code"]) for r in rows]
    titles = {"selected": "查询选中公司", "all": "查询全部公司", "stale": "查询超期未更新公司", "missing": "查询信息空缺公司",
              "failed": "重试失败公司", "expiring": "查询临近到期公司", "pending": "查询待首次查询公司",
              "vip": "查询 VIP 客户组公司", "abnormal": "重新查询异常公司"}
    title = "%s（%d 家）" % (titles.get(scope, "批量查询"), len(items))
    res = jobs.create_job("refresh", title, {"scope": scope, "override": override,
                                              "sync_detail": scope in ("selected", "vip")}, items, created_by=user["username"])
    db.audit(user["username"], "admin", "start_refresh", "%s #%s" % (title, res["id"]), security.client_ip(request))
    return {"ok": True, "job_id": res["id"], "message": "已创建查询任务 #%d：%d 家" % (res["id"], len(items))}


@router.get("/api/admin/companies/export")
def api_admin_export(request: Request):
    user = _require_admin(request)
    qp = dict(request.query_params)
    rows, settings = _filtered_admin_rows(qp)
    ids = qp.get("ids") or ""
    if ids:
        idset = {int(x) for x in ids.split(",") if x.strip().isdigit()}
        rows = [r for r in rows if r["id"] in idset]
    cols_q = qp.get("columns") or ""
    if cols_q:
        cols = [c for c in cols_q.split(",") if c in fields.FIELDS]
    else:
        cols = [c for c in settings["display"]["admin_columns"] if c in fields.FIELDS]
    if not cols:
        cols = list(fields.ADMIN_DEFAULT_COLUMNS)
    # 导出始终包含到期时间相关信息，避免用户自定义显示列隐藏到期列后导出缺失
    for due_col in ("safety_valid_until", "safety_days_left", "qual_valid_until", "qual_days_left"):
        if due_col not in cols:
            cols.append(due_col)
    fmt = (qp.get("format") or "xlsx").lower()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    if fmt == "csv":
        content = export.csv_bytes(rows, cols)
        media = "text/csv; charset=utf-8"
        fname = "已售公司列表_%s.csv" % stamp
    else:
        content = export.xlsx_bytes(rows, cols)
        media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        fname = "已售公司列表_%s.xlsx" % stamp
    db.audit(user["username"], "admin", "export_companies", "%d 行，%d 列，%s" % (len(rows), len(cols), fmt), security.client_ip(request))
    return Response(content=content, media_type=media, headers=_download_headers(fname))


# ---------------------------------------------------------------------------
# 管理端：详尽信息
# ---------------------------------------------------------------------------
@router.post("/api/admin/cache/cleanup")
async def api_admin_cache_cleanup(request: Request):
    """立即清理过时的详尽信息缓存 / 平台查询缓存。"""
    user = _require_admin(request)
    data = await _json_body(request)
    cc = (db.get_settings().get("cache") or {})
    try:
        keep_days = int(data.get("keep_days") or cc.get("keep_days") or 30)
    except Exception:
        keep_days = 30
    res = cache_cleanup.cleanup(
        keep_days=keep_days,
        clean_detail=bool(data.get("clean_detail", cc.get("clean_detail", True))),
        clean_platform=bool(data.get("clean_platform", cc.get("clean_platform", True))),
    )
    if res.get("ok"):
        db.update_section("cache", {
            "last_clean_at": config.now_str(),
            "last_clean_summary": (res.get("summary") or res.get("message") or "")[:500],
        })
    db.audit(user["username"], "admin", "cache_cleanup", res.get("summary") or res.get("message") or "",
             security.client_ip(request))
    return {**res, "stats": cache_cleanup.stats()}


def _start_detail_job_for_ids(user: dict, ids: list[int], request: Request, single_cid: Optional[int] = None):
    comps = []
    seen = set()
    for cid in ids:
        if cid in seen:
            continue
        seen.add(cid)
        comp = companies.get_company(cid)
        if comp:
            comps.append(comp)
    if not comps:
        return JSONResponse({"ok": False, "message": "公司不存在"}, status_code=404)
    if jobs.has_running("detail"):
        aj = jobs.active_job("detail")
        try:
            aj_params = json.loads((aj or {}).get("params_json") or "{}")
        except Exception:
            aj_params = {}
        auto_job = bool(aj_params.get("auto"))
        own_job = bool(aj and aj.get("created_by") == user["username"])
        if auto_job:
            payload = {"ok": False, "auto_job": True,
                       "message": "后台正在自动补全详尽信息（任务 #%s），为避免平台限流暂不能同时获取；请等这批完成，或管理员到任务中心暂停/取消后再试" % (aj or {}).get("id")}
        else:
            payload = {"ok": False, "message": "已有详尽信息任务在进行中（#%s），请稍候" % (aj or {}).get("id")}
        if own_job or not _is_readonly(user):
            payload["active_job_id"] = (aj or {}).get("id")
            payload["job"] = jobs.get_job(aj["id"]) if aj else None
        else:
            payload["message"] = "当前有详尽信息任务正在进行，请稍候再试"
        return JSONResponse(payload, status_code=409)
    if len(comps) == 1:
        title = "获取详尽信息：%s" % (comps[0].get("name") or comps[0]["credit_code"])
    else:
        title = "批量获取详尽信息（%d 家）" % len(comps)
    items = [(f"id:{c['id']}", c.get("name") or c["credit_code"]) for c in comps]
    params = {"company_id": comps[0]["id"], "company_ids": [c["id"] for c in comps]} if len(comps) == 1 \
        else {"company_ids": [c["id"] for c in comps]}
    res = jobs.create_job("detail", title, params, items, created_by=user["username"])
    db.audit(user["username"], user.get("role") or "", "start_detail",
             "批量 %d 家：%s" % (len(comps), ",".join("#%d %s" % (c["id"], c.get("name") or c["credit_code"]) for c in comps[:30])),
             security.client_ip(request))
    msg = "已开始获取详尽信息" if len(comps) == 1 else "已开始批量获取详尽信息（%d 家）" % len(comps)
    return {"ok": True, "job_id": res["id"], "total": len(comps), "message": msg}


@router.post("/api/admin/companies/detail-batch")
async def api_admin_detail_batch_start(request: Request):
    """批量获取/重新获取公司详尽信息（body: {ids: [...]}）。"""
    user = _require_staff(request)
    data = await _json_body(request)
    raw_ids = data.get("ids") or []
    ids = []
    for x in raw_ids:
        try:
            ids.append(int(x))
        except Exception:
            continue
    if not ids:
        return JSONResponse({"ok": False, "message": "请先勾选至少一家公司"}, status_code=400)
    return _start_detail_job_for_ids(user, ids, request)


@router.post("/api/admin/companies/{cid}/detail")
async def api_admin_detail_start(cid: int, request: Request):
    # 管理端与客户端均可获取/重新获取公司详尽信息
    user = _require_staff(request)
    return _start_detail_job_for_ids(user, [cid], request, single_cid=cid)


@router.get("/api/admin/companies/{cid}/detail")
def api_admin_detail_get(cid: int, request: Request):
    _require_staff(request)
    det = detail.get_detail(cid)
    if not det:
        raise HTTPException(404, "公司不存在")
    # 精简 data：只保留页面需要的汇总与资质
    data = det.get("data") or {}
    out = {
        "company": {k: det["company"].get(k) for k in (
            "id", "name", "credit_code", "legal_rep", "city", "address", "safety_cert_no", "safety_valid_until",
            "safety_status", "qual_cert_nos", "qual_valid_until", "qual_status", "personnel_sufficient", "phone")},
        "fetched_at": det.get("fetched_at") or "",
        "counts": det.get("counts") or {},
        "summary": data.get("summary") or {},
        "qualifications": (data.get("qualifications") or {}),
        "persons": {},
        "has_detail": bool(det.get("fetched_at")),
    }
    for k, arr in (det.get("persons") or {}).items():
        out["persons"][k] = [{kk: (vv if kk != "extra_json" else None) for kk, vv in p.items()} for p in arr]
    return out


@router.get("/api/admin/companies/{cid}/detail.xlsx")
def api_admin_detail_xlsx(cid: int, request: Request):
    user = _require_admin(request)
    det = detail.get_detail(cid)
    if not det or not det.get("fetched_at"):
        raise HTTPException(404, "尚未获取详尽信息")
    content = export.detail_xlsx_bytes(det)
    comp = det["company"]
    fname = "%s_详尽信息_%s.xlsx" % ((comp.get("name") or comp["credit_code"]).replace("/", "_"), datetime.now().strftime("%Y%m%d"))
    db.audit(user["username"], "admin", "export_detail", "#%d %s" % (cid, comp.get("name")), security.client_ip(request))
    return Response(content=content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers=_download_headers(fname))


@router.get("/api/admin/companies/{cid}/detail.html")
def api_admin_detail_html(cid: int, request: Request, download: int = 0):
    """按「四库信息模板（企业信息页）」输出的完整 HTML：基本信息 + 资质 + 五类人员表格。"""
    user = _require_admin(request) if download else _require_staff(request)
    det = detail.get_detail(cid)
    if not det or not det.get("fetched_at"):
        raise HTTPException(404, "尚未获取详尽信息")
    html = detail.render_company_html(det)
    comp = det["company"]
    db.audit(user["username"], user.get("role") or "", "view_detail_html", "#%d %s" % (cid, comp.get("name")), security.client_ip(request))
    if download:
        fname = "%s_企业信息页_%s.html" % ((comp.get("name") or comp["credit_code"]).replace("/", "_"), datetime.now().strftime("%Y%m%d"))
        return Response(content=html.encode("utf-8"), media_type="text/html; charset=utf-8", headers=_download_headers(fname))
    return Response(content=html, media_type="text/html; charset=utf-8")


# ---------------------------------------------------------------------------
# 客户端 API（只返回重要字段 + 电话）
# ---------------------------------------------------------------------------
@router.get("/api/client/companies")
def api_client_companies(request: Request):
    _require_client(request)
    qp = dict(request.query_params)
    settings = db.get_settings()
    rows = companies.list_all(settings.get("alarm"))
    q = (qp.get("q") or "").strip().lower()
    if q:
        def hit(r: dict) -> bool:
            for k in ("name", "credit_code", "phone", "phones"):
                if q in str(r.get(k) or "").lower():
                    return True
            # 允许按资质证书编号/安许编号反查？
            return False
        rows = [r for r in rows if hit(r)]
    rows = sorted(rows, key=lambda r: (r.get("name") or "~"))
    try:
        page = int(qp.get("page") or 1)
    except Exception:
        page = 1
    raw_ps = str(qp.get("page_size") or "20").strip().lower()
    if raw_ps in ("all", "全部", "0"):
        page_size = 0
    else:
        try:
            page_size = max(1, int(raw_ps))
        except Exception:
            page_size = 20
    pg = companies.paginate(rows, page, page_size)
    # 严格白名单输出：只包含客户端可见的重要字段 + 电话
    items = []
    for r in pg["items"]:
        item = {}
        for k in fields.CLIENT_WHITELIST:
            v = r.get(k, "")
            item[k] = "" if v is None else v
        items.append(item)
    return {"items": items, "total": pg["total"], "page": pg["page"], "pages": pg["pages"], "page_size": pg["page_size"],
            "columns": [{"key": k, "label": fields.FIELD_LABELS[k]} for k in fields.CLIENT_COLUMNS]}
