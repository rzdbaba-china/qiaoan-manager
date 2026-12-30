# -*- coding: utf-8 -*-
"""登录、退出、修改密码与账号级显示列设置。"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .. import config, db, fields, security, columns as column_prefs


from .common import (  # noqa: F401
    _ctx, _download_headers, _is_readonly, _json_body, _require_admin, _require_client, _require_staff, templates,
)

router = APIRouter()


# ---------------------------------------------------------------------------
# 登录 / 账号
# ---------------------------------------------------------------------------
@router.post("/api/login")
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


@router.post("/api/logout")
async def api_logout(request: Request):
    token = request.cookies.get(config.COOKIE_NAME)
    with db.get_db() as conn:
        security.delete_session(conn, token)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(config.COOKIE_NAME)
    return resp


@router.post("/api/account/password")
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


@router.post("/api/account/columns")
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
