# -*- coding: utf-8 -*-
"""侨安已售公司信息管理系统 —— FastAPI 入口（管理端 + 客户端 + API）。"""
from __future__ import annotations

import json
import traceback
from contextlib import asynccontextmanager
from datetime import date, datetime
from typing import Any, Optional
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import config, db, fields, security, columns as column_prefs
from .services import anomaly, backup, cache_cleanup, companies, detail, detail_auto, export, jobs, ops, phone, scheduler
from .routes import features as feature_routes

templates = Jinja2Templates(directory=str(config.APP_DIR / "templates"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    try:
        n = jobs.recover_interrupted_jobs()
        if n:
            print("[startup] 上次未完成的任务已标记为中断：%d 个" % n)
    except Exception:
        pass
    scheduler.start()
    yield
    # 服务停止时优雅结束运行中的任务（容器重建默认有 20s 停机宽限）
    try:
        res = jobs.shutdown_gracefully(timeout=8.0)
        if res.get("cancelled"):
            print("[shutdown] 已停止任务 %d 个，自动补全重新排队 %d 家" % (
                res.get("cancelled") or 0, res.get("requeued") or 0))
    except Exception as exc:  # noqa: BLE001
        print("[shutdown] 任务收尾失败：%s" % str(exc)[:150])


app = FastAPI(title=config.APP_NAME, version=config.VERSION, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=str(config.APP_DIR / "static")), name="static")
app.include_router(feature_routes.router)


@app.exception_handler(security.AuthRedirect)
async def _auth_redirect_handler(request: Request, exc: security.AuthRedirect):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"ok": False, "message": "请先登录"}, status_code=401)
    return RedirectResponse(exc.to or "/login", status_code=302)


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
async def _json_body(request: Request) -> dict:
    try:
        raw = await request.body()
        if not raw:
            return {}
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _ctx(request: Request, user: dict, active: str = "", **extra) -> dict:
    ctx = {
        "request": request, "user": user, "active": active, "app_name": config.APP_NAME,
        "app_short": config.APP_SHORT, "version": config.VERSION,
        "field_labels": fields.FIELD_LABELS, "all_columns": fields.ALL_COLUMNS,
        "client_columns": fields.CLIENT_COLUMNS,
        # 客户端为只读查询角色：可看管理端全部查询页面，但无录入/编辑/删除/执行/导出/设置权限
        "readonly": user.get("role") != "admin",
    }
    try:
        ctx["abnormal_count"] = companies.abnormal_count()
    except Exception:
        ctx["abnormal_count"] = 0
    ctx.update(extra)
    return ctx


def _download_headers(filename: str) -> dict:
    return {"Content-Disposition": "attachment; filename=\"download\"; filename*=UTF-8''" + quote(filename)}


def _require_admin(request: Request) -> dict:
    return security.require_api_user(request, "admin")


def _require_client(request: Request) -> dict:
    return security.require_api_user(request, "client")


def _require_staff(request: Request) -> dict:
    """管理端或客户端均已登录用户（只读查询接口用）。"""
    return security.require_api_user(request)


def _is_readonly(user: dict) -> bool:
    return user.get("role") != "admin"


# ---------------------------------------------------------------------------
# 页面路由
# ---------------------------------------------------------------------------
@app.get("/healthz")
def healthz():
    db_ok, db_err = db.quick_check()
    sched = scheduler.status()
    payload = {
        "ok": bool(db_ok), "app": config.APP_SHORT, "version": config.VERSION,
        "time": config.now_str(), "db_ok": bool(db_ok),
        "scheduler_started": bool(sched.get("started")),
        "scheduler_last_tick": sched.get("last_tick") or "",
    }
    if db_err:
        payload["db_error"] = db_err
    if not db_ok:
        return JSONResponse(payload, status_code=503)
    return payload


@app.get("/", include_in_schema=False)
def index(request: Request):
    user = security.current_user(request)
    if not user:
        return RedirectResponse("/login")
    return RedirectResponse("/admin" if user["role"] == "admin" else "/admin/companies")


@app.get("/login", include_in_schema=False)
def login_page(request: Request):
    user = security.current_user(request)
    if user:
        return RedirectResponse("/admin" if user["role"] == "admin" else "/admin/companies")
    return templates.TemplateResponse(request, "login.html", {"request": request, "app_name": config.APP_NAME, "app_short": config.APP_SHORT, "version": config.VERSION})


@app.get("/admin", include_in_schema=False)
def admin_dashboard(request: Request):
    user = security.require_page_user(request)
    if _is_readonly(user):
        # 客户端不提供仪表盘，登录后首页直接进入公司列表
        return RedirectResponse("/admin/companies")
    settings = db.get_settings()
    stats = companies.dashboard_stats(settings.get("alarm"))
    an_st = anomaly.stats()
    with db.get_db() as conn:
        notifs = [dict(r) for r in conn.execute("SELECT * FROM notifications ORDER BY id DESC LIMIT 12").fetchall()]
        runs = [dict(r) for r in conn.execute("SELECT * FROM scheduler_runs ORDER BY id DESC LIMIT 8").fetchall()]
    active_jobs = [j for j in jobs.list_jobs(8) if j["status"] in ("running", "queued", "paused")]
    bc = settings.get("backup") or {}
    days = int(bc.get("remind_days") or 0)
    last = bc.get("last_backup_at") or ""
    backup_overdue = False
    backup_msg = ""
    if days > 0:
        if not last:
            backup_overdue, backup_msg = True, "系统尚未做过备份"
        else:
            try:
                d = datetime.strptime(last[:19], "%Y-%m-%d %H:%M:%S")
                ago = (datetime.now() - d).days
                if ago >= days:
                    backup_overdue, backup_msg = True, "距离上次备份已 %d 天（提醒周期 %d 天）" % (ago, days)
            except Exception:
                pass
    vip_info = companies.vip_alerts(settings)
    recent_changes = ops.recent_changes(12)
    vip_persons = ops.person_alerts(vip_only=True, status="warning")
    return templates.TemplateResponse(request, "admin/dashboard.html", _ctx(
        request, user, "dashboard", stats=stats, anomaly_stats=an_st, notifications=notifs, scheduler_runs=runs,
        active_jobs=active_jobs, backup_overdue=backup_overdue, backup_msg=backup_msg, last_backup=last,
        settings=settings, now=config.now_str(), vip_info=vip_info, recent_changes=recent_changes,
        vip_persons=vip_persons))


@app.get("/admin/companies", include_in_schema=False)
def admin_companies_page(request: Request):
    user = security.require_page_user(request)
    settings = db.get_settings()
    return templates.TemplateResponse(request, "admin/companies.html", _ctx(
        request, user, "companies", settings=settings,
        admin_columns=settings["display"]["admin_columns"],
        person_kinds=fields.PERSON_KINDS))


@app.get("/admin/alerts", include_in_schema=False)
def admin_alerts_page(request: Request):
    user = security.require_page_user(request)
    settings = db.get_settings()
    return templates.TemplateResponse(request, "admin/alerts.html", _ctx(
        request, user, "alerts", settings=settings,
        column_meta=column_prefs.page_meta(settings, "alerts", column_prefs.role_of(user))))


@app.get("/admin/anomalies", include_in_schema=False)
def admin_anomalies_page(request: Request):
    user = security.require_page_user(request)
    settings = db.get_settings()
    an_st = anomaly.stats()
    return templates.TemplateResponse(request, "admin/anomalies.html", _ctx(
        request, user, "anomalies", settings=settings, anomaly_stats=an_st,
        column_meta=column_prefs.page_meta(settings, "anomalies", column_prefs.role_of(user))))


@app.get("/admin/jobs", include_in_schema=False)
def admin_jobs_page(request: Request):
    user = security.require_page_user(request)
    if _is_readonly(user):
        # 客户端不提供任务中心
        return RedirectResponse("/admin/companies")
    settings = db.get_settings()
    return templates.TemplateResponse(request, "admin/jobs.html", _ctx(
        request, user, "jobs", settings=settings,
        column_meta=column_prefs.page_meta(settings, "jobs", column_prefs.role_of(user))))


@app.get("/admin/abnormal", include_in_schema=False)
def admin_abnormal_page(request: Request):
    """异常公司（四库平台查不到任何信息的已售公司，收纳后由管理员人工处理）。"""
    user = security.require_page_user(request, "admin")
    settings = db.get_settings()
    return templates.TemplateResponse(request, "admin/abnormal.html", _ctx(
        request, user, "abnormal", settings=settings,
        column_meta=column_prefs.page_meta(settings, "abnormal", column_prefs.role_of(user))))


@app.get("/admin/settings", include_in_schema=False)
def admin_settings_page(request: Request):
    user = security.require_page_user(request, "admin")
    settings = db.get_settings()
    return templates.TemplateResponse(request, "admin/settings.html", _ctx(
        request, user, "settings", settings=settings, settings_json=json.dumps(settings, ensure_ascii=False),
        cache_stats=cache_cleanup.stats(), detail_auto_stats=detail_auto.stats()))


@app.get("/admin/backup", include_in_schema=False)
def admin_backup_page(request: Request):
    user = security.require_page_user(request, "admin")
    settings = db.get_settings()
    return templates.TemplateResponse(request, "admin/backup.html", _ctx(
        request, user, "backup", settings=settings, backups=backup.list_backups()))


@app.get("/client", include_in_schema=False)
def client_page(request: Request):
    """旧客户端入口：现已开放管理端只读查询页面，统一跳到公司列表。"""
    security.require_page_user(request)
    return RedirectResponse("/admin/companies")


# ---------------------------------------------------------------------------
# 登录 / 账号
# ---------------------------------------------------------------------------
@app.post("/api/login")
async def api_login(request: Request):
    data = await _json_body(request)
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""
    with db.get_db() as conn:
        row = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        if not row or not row["active"] or not security.verify_password(password, row["password_hash"]):
            db.audit(username, "", "login_failed", "用户名或密码错误", security.client_ip(request))
            return JSONResponse({"ok": False, "message": "用户名或密码错误"}, status_code=400)
        token = security.create_session(conn, row["id"], security.client_ip(request), request.headers.get("user-agent", ""))
        conn.execute("UPDATE users SET last_login_at=? WHERE id=?", (config.now_str(), row["id"]))
    db.audit(username, row["role"], "login", "登录成功", security.client_ip(request))
    resp = JSONResponse({"ok": True, "role": row["role"], "redirect": "/admin" if row["role"] == "admin" else "/admin/companies"})
    resp.set_cookie(config.COOKIE_NAME, token, httponly=True, samesite="lax", max_age=config.SESSION_DAYS * 86400)
    return resp


@app.post("/api/logout")
async def api_logout(request: Request):
    token = request.cookies.get(config.COOKIE_NAME)
    with db.get_db() as conn:
        security.delete_session(conn, token)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(config.COOKIE_NAME)
    return resp


@app.post("/api/account/password")
async def api_change_password(request: Request):
    user = security.require_api_user(request)
    data = await _json_body(request)
    old, new = data.get("old_password") or "", data.get("new_password") or ""
    if len(new) < 6:
        return JSONResponse({"ok": False, "message": "新密码至少 6 位"}, status_code=400)
    with db.get_db() as conn:
        row = conn.execute("SELECT * FROM users WHERE id=?", (user["id"],)).fetchone()
        if not row or not security.verify_password(old, row["password_hash"]):
            return JSONResponse({"ok": False, "message": "原密码不正确"}, status_code=400)
        conn.execute("UPDATE users SET password_hash=? WHERE id=?", (security.hash_password(new), user["id"]))
    db.audit(user["username"], user["role"], "change_password", "", security.client_ip(request))
    return {"ok": True, "message": "密码已修改"}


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


@app.get("/api/admin/companies")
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


@app.post("/api/account/columns")
async def api_account_columns(request: Request):
    """各列表模块自定义显示列：管理端与客户端各自保存自己的显示列，互不影响。"""
    user = _require_staff(request)
    data = await _json_body(request)
    module = str(data.get("module") or "companies").strip()
    settings = db.get_settings()
    display = dict(settings.get("display") or {})
    readonly = _is_readonly(user)
    role = "client" if readonly else "admin"
    if module != "companies":
        spec = column_prefs.MODULES.get(module)
        if not spec:
            return JSONResponse({"ok": False, "message": "未知的列表模块"}, status_code=400)
        if role not in spec.get("roles", ()):
            return JSONResponse({"ok": False, "message": "当前账号无权修改该模块的显示列"}, status_code=403)
        cols = column_prefs.save_selection(display, module, role, data.get("columns") or [])
        if not cols:
            return JSONResponse({"ok": False, "message": "至少保留一列"}, status_code=400)
        settings["display"] = display
        db.save_settings(settings)
        db.audit(user["username"], user.get("role") or "", "save_columns",
                 "%s %s %d 列" % (role, module, len(cols)), security.client_ip(request))
        return {"ok": True, "message": "显示列已保存", "module": module, "columns": cols}
    cols = [c for c in (data.get("columns") or data.get("admin_columns") or []) if c in fields.FIELDS]
    if not cols:
        return JSONResponse({"ok": False, "message": "至少保留一列"}, status_code=400)
    if readonly:
        display["client_columns"] = cols
        if "page_size" in data:
            try:
                display["client_page_size"] = max(10, min(500, int(data.get("page_size") or 50)))
            except Exception:
                display["client_page_size"] = 50
    else:
        display["admin_columns"] = cols
        if "page_size" in data:
            try:
                display["admin_page_size"] = max(10, min(500, int(data.get("page_size") or 50)))
            except Exception:
                display["admin_page_size"] = 50
    settings["display"] = display
    db.save_settings(settings)
    db.audit(user["username"], user.get("role") or "", "save_columns",
             "%s companies %d 列" % (role, len(cols)), security.client_ip(request))
    return {"ok": True, "message": "显示列已保存", "module": "companies", "columns": cols}


@app.post("/api/admin/companies")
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


@app.patch("/api/admin/companies/{cid}")
async def api_admin_update_company(cid: int, request: Request):
    user = _require_admin(request)
    data = await _json_body(request)
    res = companies.update_company(cid, data, user["username"])
    if not res:
        raise HTTPException(404, "公司不存在")
    db.audit(user["username"], "admin", "update_company", "#%d %s" % (cid, ",".join(data.keys())), security.client_ip(request))
    return {"ok": True, "message": "已保存"}


@app.post("/api/admin/companies/{cid}/vip")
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


@app.post("/api/admin/companies/vip-batch")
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


@app.post("/api/admin/companies/{cid}/restore")
async def api_admin_company_restore(cid: int, request: Request):
    """异常公司人工核实后恢复为正常公司。"""
    user = _require_admin(request)
    comp = companies.get_company(cid)
    if not comp:
        raise HTTPException(404, "公司不存在")
    companies.restore_company(cid)
    db.audit(user["username"], "admin", "restore_abnormal", "#%d %s" % (cid, comp.get("name") or comp["credit_code"]), security.client_ip(request))
    return {"ok": True, "message": "已恢复为正常公司（如需重新核验可再点「重新查询」）"}


@app.post("/api/admin/companies/delete")
async def api_admin_delete_companies(request: Request):
    user = _require_admin(request)
    data = await _json_body(request)
    ids = [int(x) for x in (data.get("ids") or []) if str(x).isdigit()]
    n = companies.delete_companies(ids)
    db.audit(user["username"], "admin", "delete_companies", "删除 %d 条：%s" % (n, ids[:20]), security.client_ip(request))
    return {"ok": True, "message": "已删除 %d 条" % n}


@app.post("/api/admin/companies/refresh")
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
    res = jobs.create_job("refresh", title, {"scope": scope, "override": override}, items, created_by=user["username"])
    db.audit(user["username"], "admin", "start_refresh", "%s #%s" % (title, res["id"]), security.client_ip(request))
    return {"ok": True, "job_id": res["id"], "message": "已创建查询任务 #%d：%d 家" % (res["id"], len(items))}


@app.get("/api/admin/companies/export")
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
@app.post("/api/admin/cache/cleanup")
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


@app.post("/api/admin/companies/detail-batch")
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


@app.post("/api/admin/companies/{cid}/detail")
async def api_admin_detail_start(cid: int, request: Request):
    # 管理端与客户端均可获取/重新获取公司详尽信息
    user = _require_staff(request)
    return _start_detail_job_for_ids(user, [cid], request, single_cid=cid)


@app.get("/api/admin/companies/{cid}/detail")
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


@app.get("/api/admin/companies/{cid}/detail.xlsx")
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


@app.get("/api/admin/companies/{cid}/detail.html")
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
# 管理端：到期预警
# ---------------------------------------------------------------------------
@app.get("/api/admin/alerts")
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
@app.get("/api/admin/anomalies")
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


@app.post("/api/admin/anomalies/sync")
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


@app.post("/api/admin/anomalies/ack")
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


@app.get("/api/admin/anomalies/export")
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
@app.get("/api/admin/jobs")
def api_admin_jobs(request: Request):
    # 任务中心仅管理端可见，客户端不可查看正在进行的任务列表
    _require_admin(request)
    limit = int(request.query_params.get("limit") or 30)
    return {"items": jobs.list_jobs(limit)}


@app.get("/api/admin/jobs/{job_id}")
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


@app.post("/api/admin/jobs/{job_id}/{action}")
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
@app.post("/api/admin/notifications/read")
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


def _coerce_like(cur: Any, new: Any) -> Any:
    if cur is None:
        if new in (None, "", "null", "auto"):
            return None
        if isinstance(new, bool):
            return new
        if isinstance(new, str) and new.lower() in ("true", "false"):
            return new.lower() == "true"
        return new
    if isinstance(cur, bool):
        if isinstance(new, str):
            return new.strip().lower() in ("1", "true", "yes", "on")
        return bool(new)
    if isinstance(cur, int):
        try:
            return int(float(new))
        except Exception:
            return cur
    if isinstance(cur, float):
        try:
            return float(new)
        except Exception:
            return cur
    if isinstance(cur, list):
        if isinstance(new, str):
            parts = [x.strip() for x in new.replace("，", ",").split(",") if x.strip()]
            if cur and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in cur):
                out = []
                for p in parts:
                    try:
                        out.append(int(float(p)))
                    except Exception:
                        pass
                return out
            return parts
        if isinstance(new, list):
            if cur and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in cur):
                out = []
                for p in new:
                    try:
                        out.append(int(float(p)))
                    except Exception:
                        pass
                return out
            return new
        return new
    return str(new) if new is not None else ""


@app.get("/api/admin/settings")
def api_admin_settings(request: Request):
    _require_admin(request)
    return db.get_settings()


@app.post("/api/admin/settings/{section}")
async def api_admin_settings_save(request: Request, section: str):
    user = _require_admin(request)
    if section not in db.DEFAULT_SETTINGS:
        raise HTTPException(400, "未知设置分区")
    data = await _json_body(request)
    cur = db.get_settings()
    base = cur.get(section) or {}
    defaults = db.DEFAULT_SETTINGS[section]
    known = set(defaults.keys()) | set(base.keys())
    new_section = dict(base)
    for k, v in data.items():
        if k not in known:
            continue
        ref = base.get(k, defaults.get(k))
        if isinstance(ref, dict):
            new_section[k] = v
        else:
            new_section[k] = _coerce_like(ref, v)
    # 校验
    if section == "display":
        cols = [c for c in (new_section.get("admin_columns") or []) if c in fields.FIELDS]
        if not cols:
            cols = list(fields.ADMIN_DEFAULT_COLUMNS)
        new_section["admin_columns"] = cols
        client_cols = [c for c in (new_section.get("client_columns") or []) if c in fields.FIELDS]
        if not client_cols:
            client_cols = list(fields.ADMIN_DEFAULT_COLUMNS)
        new_section["client_columns"] = client_cols
        try:
            new_section["admin_page_size"] = max(10, min(500, int(new_section.get("admin_page_size") or 50)))
        except Exception:
            new_section["admin_page_size"] = 50
        try:
            new_section["client_page_size"] = max(10, min(500, int(new_section.get("client_page_size") or 50)))
        except Exception:
            new_section["client_page_size"] = 50
        for module, sp in column_prefs.MODULES.items():
            valid = set(column_prefs.valid_keys(module))
            defaults_mod = column_prefs.default_columns(module)
            for role in sp.get("roles", ()):
                key = column_prefs.setting_key(module, role)
                mod_cols = [c for c in (new_section.get(key) or defaults_mod) if c in valid]
                if not mod_cols:
                    mod_cols = list(defaults_mod)
                new_section[key] = mod_cols
    if section == "cache":
        try:
            new_section["keep_days"] = max(1, min(3650, int(new_section.get("keep_days") or 30)))
        except Exception:
            new_section["keep_days"] = 30
        t = str(new_section.get("daily_time") or "").strip()
        try:
            hh, mm = [int(x) for x in t.split(":")[:2]]
            assert 0 <= hh <= 23 and 0 <= mm <= 59
            new_section["daily_time"] = "%02d:%02d" % (hh, mm)
        except Exception:
            new_section["daily_time"] = "03:30"
        new_section["mode"] = "daily"
    if section == "detail_auto":
        try:
            new_section["stale_days"] = max(0, min(3650, int(new_section.get("stale_days") or 0)))
        except Exception:
            new_section["stale_days"] = 30
        try:
            new_section["batch_size"] = max(1, min(200, int(new_section.get("batch_size") or 10)))
        except Exception:
            new_section["batch_size"] = 10
        try:
            new_section["daily_limit"] = max(0, min(1000000, int(new_section.get("daily_limit") or 0)))
        except Exception:
            new_section["daily_limit"] = 0
    if section == "phone":
        srcs = [s for s in (new_section.get("sources") or []) if s in ("qcc", "tyc")]
        new_section["sources"] = srcs or ["qcc", "tyc"]
    if section == "anomaly":
        new_section["page_size"] = 10
    if section == "schedule":
        for k in ("interval_seconds", "jitter_seconds", "timeout", "retry_backoff", "backoff_base", "backoff_max",
                  "captcha_interval", "slowdown_factor", "max_interval_seconds"):
            try:
                new_section[k] = max(0.2, float(new_section.get(k) or 1))
            except Exception:
                new_section[k] = defaults[k]
    if section == "anomaly":
        for k in ("page_interval", "page_jitter", "page_timeout", "rest_seconds", "captcha_interval", "on_3303_wait", "on_429_wait", "on_429_max_wait"):
            try:
                new_section[k] = max(0.0, float(new_section.get(k) or 0))
            except Exception:
                new_section[k] = defaults[k]
        try:
            new_section["page_interval"] = max(0.5, new_section["page_interval"])
        except Exception:
            new_section["page_interval"] = 2.5
    if section == "vip":
        try:
            new_section["remind_days"] = max(1, min(3650, int(new_section.get("remind_days") or 180)))
        except Exception:
            new_section["remind_days"] = 180
        t = str(new_section.get("daily_time") or "").strip()
        try:
            hh, mm = [int(x) for x in t.split(":")[:2]]
            assert 0 <= hh <= 23 and 0 <= mm <= 59
            new_section["daily_time"] = "%02d:%02d" % (hh, mm)
        except Exception:
            new_section["daily_time"] = "01:30"
    if section == "backup":
        try:
            new_section["remind_days"] = max(0, int(new_section.get("remind_days") or 0))
        except Exception:
            new_section["remind_days"] = 7
    if section == "alarm":
        for k in ("safety_days", "qual_days"):
            vals = new_section.get(k) or []
            new_section[k] = sorted({int(x) for x in vals if str(x).lstrip("-").isdigit() and int(x) >= 0}, reverse=True)
            if not new_section[k]:
                new_section[k] = defaults[k]
    cur[section] = new_section
    db.save_settings(cur)
    db.audit(user["username"], "admin", "save_settings", section, security.client_ip(request))
    return {"ok": True, "message": "设置已保存", "settings": db.get_settings()}


# ---------------------------------------------------------------------------
# 管理端：账号管理
# ---------------------------------------------------------------------------
@app.get("/api/admin/users")
def api_admin_users(request: Request):
    _require_admin(request)
    with db.get_db() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT id, username, role, display_name, active, created_at, last_login_at FROM users ORDER BY id").fetchall()]
    return {"items": rows}


@app.post("/api/admin/users")
async def api_admin_users_create(request: Request):
    user = _require_admin(request)
    data = await _json_body(request)
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""
    role = (data.get("role") or "client").strip()
    display_name = (data.get("display_name") or "").strip()
    if not username or len(password) < 6:
        return JSONResponse({"ok": False, "message": "用户名必填，密码至少 6 位"}, status_code=400)
    if role not in ("admin", "client"):
        return JSONResponse({"ok": False, "message": "角色只能是 admin 或 client"}, status_code=400)
    try:
        with db.get_db() as conn:
            conn.execute("INSERT INTO users(username, password_hash, role, display_name, active, created_at) VALUES(?,?,?,?,1,?)",
                         (username, security.hash_password(password), role, display_name, config.now_str()))
    except Exception:
        return JSONResponse({"ok": False, "message": "用户名已存在"}, status_code=400)
    db.audit(user["username"], "admin", "create_user", "%s(%s)" % (username, role), security.client_ip(request))
    return {"ok": True, "message": "已创建账号 %s" % username}


@app.patch("/api/admin/users/{uid}")
async def api_admin_users_update(request: Request, uid: int):
    user = _require_admin(request)
    data = await _json_body(request)
    with db.get_db() as conn:
        row = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if not row:
            raise HTTPException(404, "账号不存在")
        if "active" in data:
            if uid == user["id"] and not bool(data["active"]):
                return JSONResponse({"ok": False, "message": "不能停用当前登录账号"}, status_code=400)
            conn.execute("UPDATE users SET active=? WHERE id=?", (1 if data["active"] else 0, uid))
        if data.get("password"):
            if len(str(data["password"])) < 6:
                return JSONResponse({"ok": False, "message": "密码至少 6 位"}, status_code=400)
            conn.execute("UPDATE users SET password_hash=? WHERE id=?", (security.hash_password(str(data["password"])), uid))
        if "display_name" in data:
            conn.execute("UPDATE users SET display_name=? WHERE id=?", (str(data.get("display_name") or ""), uid))
    db.audit(user["username"], "admin", "update_user", "#%d" % uid, security.client_ip(request))
    return {"ok": True, "message": "已更新"}


@app.post("/api/admin/users/{uid}/delete")
async def api_admin_users_delete(request: Request, uid: int):
    user = _require_admin(request)
    if uid == user["id"]:
        return JSONResponse({"ok": False, "message": "不能删除当前登录账号"}, status_code=400)
    with db.get_db() as conn:
        admins = conn.execute("SELECT COUNT(*) c FROM users WHERE role='admin' AND active=1 AND id<>?", (uid,)).fetchone()["c"]
        if admins < 1:
            return JSONResponse({"ok": False, "message": "至少保留一个管理员账号"}, status_code=400)
        conn.execute("DELETE FROM users WHERE id=?", (uid,))
        conn.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
    db.audit(user["username"], "admin", "delete_user", "#%d" % uid, security.client_ip(request))
    return {"ok": True, "message": "已删除"}


# ---------------------------------------------------------------------------
# 管理端：备份与恢复
# ---------------------------------------------------------------------------
@app.get("/api/admin/export-all")
def api_admin_export_all(request: Request):
    """导出整个系统的业务数据（多工作表 Excel，不可直接导入恢复；完整恢复请用备份 zip）。"""
    user = _require_admin(request)
    raw = export.system_xlsx_bytes()
    stamp = config.now_str().replace("-", "").replace(":", "").replace(" ", "-")
    filename = "qiaoan-system-export-%s.xlsx" % stamp
    db.audit(user["username"], "admin", "export_all", "%.1f KB" % (len(raw) / 1024.0), security.client_ip(request))
    return Response(
        content=raw,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=_download_headers(filename),
    )


@app.get("/api/admin/backups")
def api_admin_backups(request: Request):
    _require_admin(request)
    return {"items": backup.list_backups(), "settings": db.get_settings().get("backup")}


@app.post("/api/admin/backups/create")
async def api_admin_backup_create(request: Request):
    user = _require_admin(request)
    data = await _json_body(request)
    res = backup.create_backup(kind="manual", username=user["username"], note=(data.get("note") or "")[:100])
    db.audit(user["username"], "admin", "backup_create", res["filename"], security.client_ip(request))
    return {"ok": True, "message": "备份已生成：%s（%.1f KB）" % (res["filename"], res["size"] / 1024), **res,
            "download": "/api/admin/backups/download/" + res["filename"]}


@app.get("/api/admin/backups/download/{filename}")
def api_admin_backup_download(request: Request, filename: str):
    user = _require_admin(request)
    p = backup.locate_backup(filename)
    if not p:
        raise HTTPException(404, "备份文件不存在")
    db.audit(user["username"], "admin", "backup_download", filename, security.client_ip(request))
    return FileResponse(str(p), media_type="application/zip", headers=_download_headers(p.name))


@app.post("/api/admin/backups/import")
async def api_admin_backup_import(request: Request):
    user = _require_admin(request)
    raw = await request.body()
    if len(raw) > 500 * 1024 * 1024:
        return JSONResponse({"ok": False, "message": "文件过大（>500MB）"}, status_code=400)
    res = backup.import_backup(raw, username=user["username"], note=request.headers.get("x-filename", "")[:100])
    db.audit(user["username"], "admin", "backup_import", res.get("message", "")[:200], security.client_ip(request))
    if not res.get("ok"):
        return JSONResponse(res, status_code=400)
    return res


# ---------------------------------------------------------------------------
# 管理端：电话模块
# ---------------------------------------------------------------------------
@app.get("/api/admin/phone/status")
def api_admin_phone_status(request: Request):
    _require_admin(request)
    settings = db.get_settings()
    st = phone.auth_status(settings)
    try:
        mod = phone.get_module(settings)
        cfg = mod.get_engine().cfg
        data_dir = str(cfg.data_dir)
        throttle_snap = mod.get_engine().throttle.snapshot()
        cache_stats = mod.get_engine().cache.stats() if mod.get_engine().cache else {}
        ver = getattr(mod, "__version__", "")
    except Exception as exc:  # noqa: BLE001
        data_dir, throttle_snap, cache_stats, ver = "", {}, {}, ""
        st = {"error": "%s: %s" % (type(exc).__name__, str(exc)[:200])}
    return {"auth": st, "login": phone.login_state(), "data_dir": data_dir, "version": ver,
            "throttle": throttle_snap, "cache": cache_stats}


@app.post("/api/admin/phone/login")
async def api_admin_phone_login(request: Request):
    user = _require_admin(request)
    data = await _json_body(request)
    src = (data.get("source") or "").strip().lower()
    res = phone.start_qr_login(src, timeout=int(data.get("timeout") or 300))
    db.audit(user["username"], "admin", "phone_login", src, security.client_ip(request))
    return res


@app.post("/api/admin/phone/clear-login")
async def api_admin_phone_clear_login(request: Request):
    user = _require_admin(request)
    data = await _json_body(request)
    src = (data.get("source") or "").strip().lower()
    if src not in ("qcc", "tyc"):
        return JSONResponse({"ok": False, "message": "数据源只能是 qcc 或 tyc"}, status_code=400)
    res = phone.clear_login(src)
    db.audit(user["username"], "admin", "phone_clear_login", "%s %s" % (src, "ok" if res.get("ok") else "failed"),
             security.client_ip(request))
    if not res.get("ok"):
        return JSONResponse(res, status_code=500)
    return res


@app.get("/api/admin/phone/qr/{source}")
def api_admin_phone_qr(request: Request, source: str):
    _require_admin(request)
    p = phone.phone_data_dir() / f"{source}_login.png"
    if not p.exists():
        raise HTTPException(404, "二维码图片尚未生成")
    return Response(content=p.read_bytes(), media_type="image/png", headers={"Cache-Control": "no-store, no-cache, must-revalidate"})


@app.post("/api/admin/phone/check-login")
async def api_admin_phone_check(request: Request):
    user = _require_admin(request)
    if jobs.has_running("check_login"):
        aj = jobs.active_job("check_login")
        return {"ok": True, "job_id": (aj or {}).get("id"), "message": "登录态检查进行中"}
    res = jobs.create_job("check_login", "检查企查查/天眼查登录态", {}, None, created_by=user["username"])
    db.audit(user["username"], "admin", "phone_check_login", "", security.client_ip(request))
    return {"ok": True, "job_id": res["id"], "message": "已开始检查登录态"}


@app.post("/api/admin/company-phone/refresh")
async def api_admin_company_phone(request: Request):
    """单个公司发起电话查询任务（body: {id, refresh?, sources?}）。"""
    user = _require_admin(request)
    data = await _json_body(request)
    cid = int(data.get("id") or 0)
    comp = companies.get_company(cid)
    if not comp:
        raise HTTPException(404, "公司不存在")
    if jobs.has_running("phone"):
        aj = jobs.active_job("phone")
        return JSONResponse({"ok": False, "message": "已有电话查询任务在进行中（#%s）" % (aj or {}).get("id"),
                             "active_job_id": (aj or {}).get("id")}, status_code=409)
    res = jobs.create_job("phone", "查询电话：%s" % (comp.get("name") or comp["credit_code"]),
                          {"sources": data.get("sources") or None, "refresh": bool(data.get("refresh"))},
                          [(f"id:{cid}", comp.get("name") or comp["credit_code"])], created_by=user["username"])
    db.audit(user["username"], "admin", "start_phone", "#%d %s" % (cid, comp.get("name")), security.client_ip(request))
    return {"ok": True, "job_id": res["id"], "message": "已开始查询电话（两站有节流，可能需要 1 分钟左右）"}


@app.post("/api/admin/company-phone/refresh-batch")
async def api_admin_company_phone_batch(request: Request):
    user = _require_admin(request)
    data = await _json_body(request)
    ids = [int(x) for x in (data.get("ids") or []) if str(x).isdigit()]
    if not ids:
        return JSONResponse({"ok": False, "message": "请先选择公司"}, status_code=400)
    if jobs.has_running("phone"):
        aj = jobs.active_job("phone")
        return JSONResponse({"ok": False, "message": "已有电话查询任务在进行中（#%s）" % (aj or {}).get("id"),
                             "active_job_id": (aj or {}).get("id")}, status_code=409)
    items = []
    for cid in ids:
        c = companies.get_company(cid)
        if c:
            items.append((f"id:{cid}", c.get("name") or c["credit_code"]))
    res = jobs.create_job("phone", "批量查询电话（%d 家）" % len(items),
                          {"sources": data.get("sources") or None, "refresh": bool(data.get("refresh"))},
                          items, created_by=user["username"])
    db.audit(user["username"], "admin", "start_phone_batch", "%d 家 #%s" % (len(items), res["id"]), security.client_ip(request))
    return {"ok": True, "job_id": res["id"], "message": "已创建电话查询任务 #%d：%d 家" % (res["id"], len(items))}


@app.post("/api/admin/company-phone/refresh-missing")
async def api_admin_company_phone_missing(request: Request):
    """任务中心：为所有「无电话号码」的正常公司发起电话查询任务。"""
    user = _require_admin(request)
    rows = companies.no_phone_companies()
    if not rows:
        return JSONResponse({"ok": False, "message": "当前没有缺少电话号码的正常公司"}, status_code=400)
    if jobs.has_running("phone"):
        aj = jobs.active_job("phone")
        return JSONResponse({"ok": False, "message": "已有电话查询任务在进行中（#%s），请先等待完成或取消" % (aj or {}).get("id"),
                             "active_job_id": (aj or {}).get("id")}, status_code=409)
    data = await _json_body(request)
    items = [(f"id:{r['id']}", r.get("name") or r["credit_code"]) for r in rows]
    res = jobs.create_job("phone", "无电话号码公司获取（%d 家）" % len(items),
                          {"sources": data.get("sources") or None, "refresh": bool(data.get("refresh")), "scope": "no_phone"},
                          items, created_by=user["username"])
    db.audit(user["username"], "admin", "start_phone_missing", "%d 家 #%s" % (len(items), res["id"]), security.client_ip(request))
    return {"ok": True, "job_id": res["id"], "message": "已创建无电话号码获取任务 #%d：%d 家" % (res["id"], len(items))}


# ---------------------------------------------------------------------------
# 客户端 API（只返回重要字段 + 电话）
# ---------------------------------------------------------------------------
@app.get("/api/client/companies")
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


# ---------------------------------------------------------------------------
# 生产静态资源缓存头等（保持简单）
# ---------------------------------------------------------------------------