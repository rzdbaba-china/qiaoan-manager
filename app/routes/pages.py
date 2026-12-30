# -*- coding: utf-8 -*-
"""页面入口与健康检查路由。"""
from __future__ import annotations

import json
from datetime import datetime

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse

from .. import config, db, fields, security, columns as column_prefs
from ..services import anomaly, backup, cache_cleanup, companies, detail_auto, jobs, ops, scheduler


from .common import (  # noqa: F401
    _ctx, _download_headers, _is_readonly, _json_body, _require_admin, _require_client, _require_staff, templates,
)

router = APIRouter()


# ---------------------------------------------------------------------------
# 页面路由
# ---------------------------------------------------------------------------
@router.get("/healthz")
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


@router.get("/", include_in_schema=False)
def index(request: Request):
    user = security.current_user(request)
    if not user:
        return RedirectResponse("/login")
    return RedirectResponse("/admin" if user["role"] == "admin" else "/admin/companies")


@router.get("/login", include_in_schema=False)
def login_page(request: Request):
    user = security.current_user(request)
    if user:
        return RedirectResponse("/admin" if user["role"] == "admin" else "/admin/companies")
    return templates.TemplateResponse(request, "login.html", {"request": request, "app_name": config.APP_NAME, "app_short": config.APP_SHORT, "version": config.VERSION})


@router.get("/admin", include_in_schema=False)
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


@router.get("/admin/companies", include_in_schema=False)
def admin_companies_page(request: Request):
    user = security.require_page_user(request)
    settings = db.get_settings()
    return templates.TemplateResponse(request, "admin/companies.html", _ctx(
        request, user, "companies", settings=settings,
        admin_columns=settings["display"]["admin_columns"],
        person_kinds=fields.PERSON_KINDS))


@router.get("/admin/alerts", include_in_schema=False)
def admin_alerts_page(request: Request):
    user = security.require_page_user(request)
    settings = db.get_settings()
    return templates.TemplateResponse(request, "admin/alerts.html", _ctx(
        request, user, "alerts", settings=settings,
        column_meta=column_prefs.page_meta(settings, "alerts", column_prefs.role_of(user))))


@router.get("/admin/anomalies", include_in_schema=False)
def admin_anomalies_page(request: Request):
    user = security.require_page_user(request)
    settings = db.get_settings()
    an_st = anomaly.stats()
    return templates.TemplateResponse(request, "admin/anomalies.html", _ctx(
        request, user, "anomalies", settings=settings, anomaly_stats=an_st,
        column_meta=column_prefs.page_meta(settings, "anomalies", column_prefs.role_of(user))))


@router.get("/admin/jobs", include_in_schema=False)
def admin_jobs_page(request: Request):
    user = security.require_page_user(request)
    if _is_readonly(user):
        # 客户端不提供任务中心
        return RedirectResponse("/admin/companies")
    settings = db.get_settings()
    return templates.TemplateResponse(request, "admin/jobs.html", _ctx(
        request, user, "jobs", settings=settings,
        column_meta=column_prefs.page_meta(settings, "jobs", column_prefs.role_of(user))))


@router.get("/admin/abnormal", include_in_schema=False)
def admin_abnormal_page(request: Request):
    """异常公司（四库平台查不到任何信息的已售公司，收纳后由管理员人工处理）。"""
    user = security.require_page_user(request, "admin")
    settings = db.get_settings()
    return templates.TemplateResponse(request, "admin/abnormal.html", _ctx(
        request, user, "abnormal", settings=settings,
        column_meta=column_prefs.page_meta(settings, "abnormal", column_prefs.role_of(user))))


@router.get("/admin/settings", include_in_schema=False)
def admin_settings_page(request: Request):
    user = security.require_page_user(request, "admin")
    settings = db.get_settings()
    return templates.TemplateResponse(request, "admin/settings.html", _ctx(
        request, user, "settings", settings=settings, settings_json=json.dumps(settings, ensure_ascii=False),
        cache_stats=cache_cleanup.stats(), detail_auto_stats=detail_auto.stats()))


@router.get("/admin/backup", include_in_schema=False)
def admin_backup_page(request: Request):
    user = security.require_page_user(request, "admin")
    settings = db.get_settings()
    return templates.TemplateResponse(request, "admin/backup.html", _ctx(
        request, user, "backup", settings=settings, backups=backup.list_backups()))


@router.get("/client", include_in_schema=False)
def client_page(request: Request):
    """旧客户端入口：现已开放管理端只读查询页面，统一跳到公司列表。"""
    security.require_page_user(request)
    return RedirectResponse("/admin/companies")
