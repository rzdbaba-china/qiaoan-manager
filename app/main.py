# -*- coding: utf-8 -*-
"""侨安已售公司信息管理系统 —— FastAPI 入口（组装路由、启动与停机收尾）。"""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import config, db, security
from .services import jobs, scheduler
from .routes import auth, companies, features, operations, pages, system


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
# 路由注册顺序与原 main.py 保持一致，避免动态路径覆盖静态路径
app.include_router(features.router)
app.include_router(pages.router)
app.include_router(auth.router)
app.include_router(companies.router)
app.include_router(operations.router)
app.include_router(system.router)


@app.exception_handler(security.AuthRedirect)
async def _auth_redirect_handler(request: Request, exc: security.AuthRedirect):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"ok": False, "message": "请先登录"}, status_code=401)
    return RedirectResponse(exc.to or "/login", status_code=302)
