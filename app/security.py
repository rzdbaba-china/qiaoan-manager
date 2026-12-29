# -*- coding: utf-8 -*-
"""账号密码、会话、权限依赖。"""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Optional

from fastapi import HTTPException, Request

from . import config, db

ITERATIONS = 120_000


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), ITERATIONS).hex()
    return f"pbkdf2_sha256${ITERATIONS}${salt}${dk}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iters, salt, dk = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        calc = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), int(iters)).hex()
        return secrets.compare_digest(calc, dk)
    except Exception:
        return False


def create_session(conn, user_id: int, ip: str = "", ua: str = "") -> str:
    token = secrets.token_urlsafe(32)
    now = datetime.now()
    expires = now + timedelta(days=config.SESSION_DAYS)
    conn.execute(
        "INSERT INTO sessions(token, user_id, created_at, expires_at, ip, ua) VALUES(?,?,?,?,?,?)",
        (token, user_id, now.strftime("%Y-%m-%d %H:%M:%S"), expires.strftime("%Y-%m-%d %H:%M:%S"), ip[:64], (ua or "")[:200]),
    )
    conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now.strftime("%Y-%m-%d %H:%M:%S"),))
    return token


def get_session_user(conn, token: Optional[str]) -> Optional[dict]:
    if not token:
        return None
    row = conn.execute(
        "SELECT u.id, u.username, u.role, u.display_name, u.active, s.expires_at "
        "FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token = ?",
        (token,),
    ).fetchone()
    if not row or not row["active"]:
        return None
    if (row["expires_at"] or "") < datetime.now().strftime("%Y-%m-%d %H:%M:%S"):
        return None
    return {"id": row["id"], "username": row["username"], "role": row["role"], "display_name": row["display_name"]}


def delete_session(conn, token: Optional[str]) -> None:
    if token:
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))


def client_ip(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for")
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else ""


def current_user(request: Request) -> Optional[dict]:
    token = request.cookies.get(config.COOKIE_NAME)
    if not token:
        return None
    with db.get_db() as conn:
        return get_session_user(conn, token)


class AuthRedirect(Exception):
    def __init__(self, to: str = "/login"):
        self.to = to


def require_page_user(request: Request, role: Optional[str] = None) -> dict:
    """页面路由用：未登录抛 AuthRedirect；角色不符抛 403。"""
    user = current_user(request)
    if not user:
        raise AuthRedirect("/login")
    if role and user["role"] != role:
        raise HTTPException(status_code=403, detail="无权访问该页面")
    return user


def require_api_user(request: Request, role: Optional[str] = None) -> dict:
    user = current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="请先登录")
    if role and user["role"] != role:
        raise HTTPException(status_code=403, detail="无权执行该操作")
    return user