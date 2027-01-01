# -*- coding: utf-8 -*-
"""系统设置、账号管理、备份恢复、整系统导出与电话查询模块。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from .. import config, db, fields, security, columns as column_prefs
from ..services import backup, companies, export, jobs, phone


from .common import (  # noqa: F401
    _ctx, _download_headers, _is_readonly, _json_body, _require_admin, _require_client, _require_staff, templates,
)

router = APIRouter()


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


@router.get("/api/admin/settings")
def api_admin_settings(request: Request):
    _require_admin(request)
    return db.get_settings()


@router.post("/api/admin/settings/{section}")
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
        # 密码留空表示保持原值（页面不显示已保存密码）
        if "webdav_password" in data and not str(data.get("webdav_password") or "").strip():
            new_section["webdav_password"] = base.get("webdav_password") or ""
        try:
            new_section["remind_days"] = max(0, min(3650, int(new_section.get("remind_days") or 0)))
        except Exception:
            new_section["remind_days"] = 7
        try:
            new_section["auto_backup_days"] = max(0, min(3650, int(new_section.get("auto_backup_days") or 0)))
        except Exception:
            new_section["auto_backup_days"] = 0
        t = str(new_section.get("auto_time") or "").strip()
        try:
            hh, mm = [int(x) for x in t.split(":")[:2]]
            assert 0 <= hh <= 23 and 0 <= mm <= 59
            new_section["auto_time"] = "%02d:%02d" % (hh, mm)
        except Exception:
            new_section["auto_time"] = "03:00"
        new_section["webdav_url"] = str(new_section.get("webdav_url") or "").strip()
        new_section["webdav_username"] = str(new_section.get("webdav_username") or "").strip()
        new_section["webdav_dir"] = str(new_section.get("webdav_dir") or "").strip().strip("/")
        if ".." in new_section["webdav_dir"].replace("\\", "/").split("/"):
            raise HTTPException(400, "WebDAV 子目录不能包含 ..")
        if new_section["webdav_url"] and not new_section["webdav_url"].lower().startswith(("http://", "https://")):
            raise HTTPException(400, "WebDAV 地址需要以 http:// 或 https:// 开头")
        if new_section.get("webdav_enabled") and not new_section["webdav_url"]:
            raise HTTPException(400, "启用 WebDAV 备份前请先填写 WebDAV 地址")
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
@router.get("/api/admin/users")
def api_admin_users(request: Request):
    _require_admin(request)
    with db.get_db() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT id, username, role, display_name, active, created_at, last_login_at FROM users ORDER BY id").fetchall()]
    return {"items": rows}


@router.post("/api/admin/users")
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


@router.patch("/api/admin/users/{uid}")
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


@router.post("/api/admin/users/{uid}/delete")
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
@router.get("/api/admin/export-all")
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


@router.get("/api/admin/backups")
def api_admin_backups(request: Request):
    _require_admin(request)
    return {"items": backup.list_backups(), "settings": db.get_settings().get("backup")}


@router.post("/api/admin/backups/create")
async def api_admin_backup_create(request: Request):
    user = _require_admin(request)
    data = await _json_body(request)
    res = backup.create_backup(kind="manual", username=user["username"], note=(data.get("note") or "")[:100])
    wd = backup.sync_backup_to_webdav(res["filename"])
    msg = "备份已生成：%s（%.1f KB）" % (res["filename"], res["size"] / 1024)
    if not wd.get("skipped"):
        if wd.get("ok"):
            msg += "；已上传 WebDAV"
        else:
            msg += "；WebDAV 上传失败：%s" % (wd.get("message") or "未知错误")
    db.audit(user["username"], "admin", "backup_create", res["filename"], security.client_ip(request))
    return {"ok": True, "message": msg, **res, "webdav": wd,
            "download": "/api/admin/backups/download/" + res["filename"]}


@router.post("/api/admin/backups/create-webdav")
async def api_admin_backup_create_webdav(request: Request):
    """立即生成一份新的完整备份并上传到已保存的 WebDAV。"""
    user = _require_admin(request)
    data = await _json_body(request)
    res = backup.backup_now_to_webdav(username=user["username"], note=(data.get("note") or "")[:100])
    db.audit(user["username"], "admin", "backup_create_webdav",
             "%s %s" % (res.get("filename") or "-", "ok" if res.get("ok") else "failed"),
             security.client_ip(request))
    if not res.get("ok"):
        return JSONResponse(res, status_code=400)
    return res


@router.post("/api/admin/backup/webdav/test")
async def api_admin_backup_webdav_test(request: Request):
    _require_admin(request)
    data = await _json_body(request)
    base = dict(db.get_settings().get("backup") or {})
    conf = dict(base)
    for k in ("webdav_url", "webdav_username", "webdav_dir"):
        if k in data:
            conf[k] = data.get(k) or ""
    if "webdav_password" in data and str(data.get("webdav_password") or "").strip():
        conf["webdav_password"] = data.get("webdav_password")
    for k in ("webdav_verify_ssl", "webdav_enabled"):
        if k in data:
            v = data.get(k)
            conf[k] = v if isinstance(v, bool) else str(v).strip().lower() in ("1", "true", "yes", "on")
    res = backup.test_webdav({"backup": conf})
    if not res.get("ok"):
        return JSONResponse(res, status_code=400)
    return res


@router.post("/api/admin/backups/{filename}/webdav")
async def api_admin_backup_upload_webdav(request: Request, filename: str):
    user = _require_admin(request)
    if not backup.locate_backup(filename):
        raise HTTPException(404, "备份文件不存在")
    res = backup.sync_backup_to_webdav(filename, force=True)
    db.audit(user["username"], "admin", "backup_webdav_upload", "%s %s" % (filename, "ok" if res.get("ok") else "failed"),
             security.client_ip(request))
    if not res.get("ok"):
        return JSONResponse(res, status_code=400)
    return res


@router.get("/api/admin/backups/download/{filename}")
def api_admin_backup_download(request: Request, filename: str):
    user = _require_admin(request)
    p = backup.locate_backup(filename)
    if not p:
        raise HTTPException(404, "备份文件不存在")
    db.audit(user["username"], "admin", "backup_download", filename, security.client_ip(request))
    return FileResponse(str(p), media_type="application/zip", headers=_download_headers(p.name))


@router.post("/api/admin/backups/import")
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
@router.get("/api/admin/phone/status")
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


@router.post("/api/admin/phone/login")
async def api_admin_phone_login(request: Request):
    user = _require_admin(request)
    data = await _json_body(request)
    src = (data.get("source") or "").strip().lower()
    res = phone.start_qr_login(src, timeout=int(data.get("timeout") or 300))
    db.audit(user["username"], "admin", "phone_login", src, security.client_ip(request))
    return res


@router.post("/api/admin/phone/clear-login")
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


@router.get("/api/admin/phone/qr/{source}")
def api_admin_phone_qr(request: Request, source: str):
    _require_admin(request)
    p = phone.phone_data_dir() / f"{source}_login.png"
    if not p.exists():
        raise HTTPException(404, "二维码图片尚未生成")
    return Response(content=p.read_bytes(), media_type="image/png", headers={"Cache-Control": "no-store, no-cache, must-revalidate"})


@router.post("/api/admin/phone/check-login")
async def api_admin_phone_check(request: Request):
    user = _require_admin(request)
    if jobs.has_running("check_login"):
        aj = jobs.active_job("check_login")
        return {"ok": True, "job_id": (aj or {}).get("id"), "message": "登录态检查进行中"}
    res = jobs.create_job("check_login", "检查企查查/天眼查登录态", {}, None, created_by=user["username"])
    db.audit(user["username"], "admin", "phone_check_login", "", security.client_ip(request))
    return {"ok": True, "job_id": res["id"], "message": "已开始检查登录态"}


@router.post("/api/admin/company-phone/refresh")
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


@router.post("/api/admin/company-phone/refresh-batch")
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


@router.post("/api/admin/company-phone/refresh-missing")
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
