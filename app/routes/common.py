# -*- coding: utf-8 -*-
"""路由模块公共工具：模板实例、请求体解析、权限校验与页面上下文。"""
from __future__ import annotations

import json
from urllib.parse import quote

from fastapi import Request
from fastapi.templating import Jinja2Templates

from .. import config, db, fields, security
from ..services import companies

templates = Jinja2Templates(directory=str(config.APP_DIR / "templates"))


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
