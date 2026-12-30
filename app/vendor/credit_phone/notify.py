# -*- coding: utf-8 -*-
"""账号（登录态）失效提示：状态文件 + 回调监听 + Webhook 通知。

触发时机：
- 查询过程中页面被跳回登录页（引擎捕获 LoginRequiredError）；
- 用户主动调用 check_login() / python -m credit_phone check-login。

通知去重：同一数据源失效后，冷却时间内（notify.cooldown_minutes，默认 360 分钟）
不重复通知；重新登录成功并查询成功后自动恢复为正常状态。
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List

from .config import Config

log = logging.getLogger("credit_phone.notify")

_state_lock = threading.RLock()
_listeners: List[Callable[[str, str], None]] = []


def add_login_expired_listener(fn: Callable[[str, str], None]) -> None:
    """注册登录态失效回调：fn(source, message)。你的软件可以在这里弹窗/发邮件。"""
    if fn not in _listeners:
        _listeners.append(fn)


def remove_login_expired_listener(fn: Callable[[str, str], None]) -> None:
    if fn in _listeners:
        _listeners.remove(fn)


def clear_login_expired_listeners() -> None:
    _listeners.clear()


def is_docker_env() -> bool:
    return os.path.exists("/.dockerenv") or str(os.environ.get("CREDIT_PHONE_IN_DOCKER", "")).lower() in ("1", "true", "yes")


def login_expired_message(source: str, detail: str = "") -> str:
    """生成带处理指引的失效提示文案（区分本机 / Docker）。"""
    head = f"[{source}] 账号登录态已失效"
    if detail:
        head += f"（{detail}）"
    if is_docker_env():
        tail = (
            f"请在本机执行 python -m credit_phone login {source} 和 python -m credit_phone export-cookies，"
            f"把 data/auth_cookies.json 覆盖到容器挂载的 data 目录后重启容器"
        )
    else:
        tail = (
            f"请运行：python -m credit_phone login {source} 重新登录"
            f"（之后运行 python -m credit_phone export-cookies 可同步给 Docker 容器）"
        )
    return f"{head}；{tail}"


def auth_status_path(cfg: Config) -> Path:
    return cfg.resolve_data_path("auth_status.json")


def _load(cfg: Config) -> Dict[str, Any]:
    p = auth_status_path(cfg)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8") or "{}")
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save(cfg: Config, data: Dict[str, Any]) -> None:
    p = auth_status_path(cfg)
    tmp = str(p) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)


def get_auth_status(cfg: Config) -> Dict[str, Any]:
    with _state_lock:
        return _load(cfg)


def mark_valid(cfg: Config, source: str) -> None:
    """记录该数据源登录态正常（查询成功 / 检查通过时调用）。"""
    with _state_lock:
        data = _load(cfg)
        prev = data.get(source) or {}
        was_invalid = prev.get("valid") is False
        data[source] = {
            "valid": True,
            "checked_at": time.time(),
            "message": "登录态正常",
            "alerted": False,
            "last_alert_at": prev.get("last_alert_at", 0),
        }
        _save(cfg, data)
    if was_invalid:
        log.info("[%s] 登录态已恢复正常", source)


def mark_cleared(cfg: Config, source: str, message: str = "已手动清除登录，请重新扫码登录") -> None:
    """记录用户主动清除登录（不触发失效告警/Webhook）。"""
    with _state_lock:
        data = _load(cfg)
        prev = data.get(source) or {}
        data[source] = {
            "valid": False,
            "checked_at": time.time(),
            "message": message,
            "alerted": False,
            "last_alert_at": prev.get("last_alert_at", 0),
        }
        _save(cfg, data)
    log.info("[%s] %s", source, message)


def mark_invalid(cfg: Config, source: str, message: str) -> bool:
    """记录登录态失效；达到通知条件时触发监听回调 + Webhook + 日志。

    返回本次是否触发了通知。
    """
    now = time.time()
    cooldown = float(cfg.get("notify.cooldown_minutes", 360)) * 60
    should_notify = False
    with _state_lock:
        data = _load(cfg)
        prev = data.get(source) or {}
        last_alert = float(prev.get("last_alert_at") or 0)
        # 首次失效，或距上次通知超过冷却时间，才再次通知
        if prev.get("valid") is not False or (now - last_alert) >= cooldown:
            should_notify = True
        data[source] = {
            "valid": False,
            "checked_at": now,
            "message": message,
            "alerted": True,
            "last_alert_at": now if should_notify else last_alert,
        }
        _save(cfg, data)

    if should_notify:
        log.error("%s", message)
        for fn in list(_listeners):
            try:
                fn(source, message)
            except Exception:
                log.exception("登录失效回调执行失败")
        send_webhook(cfg, source, message)
    return should_notify


def send_webhook(cfg: Config, source: str, message: str) -> bool:
    """发送 Webhook 通知（自动适配 企业微信/钉钉、飞书、通用 JSON）。"""
    url = str(cfg.get("notify.webhook_url", "") or "").strip()
    if not url:
        return False
    text = f"【credit_phone 账号失效】数据源：{source}\n{message}"
    u = url.lower()
    if "feishu" in u or "larksuite" in u:
        payload = {"msg_type": "text", "content": {"text": text}}
    elif "qyapi.weixin.qq.com" in u or "oapi.dingtalk.com" in u or "wecom" in u:
        payload = {"msgtype": "text", "text": {"content": text}}
    else:
        payload = {
            "source": "credit_phone",
            "data_source": source,
            "message": message,
            "text": text,
            "timestamp": int(time.time()),
        }
    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=6) as r:
            ok = 200 <= getattr(r, "status", 200) < 300
        log.info("Webhook 失效通知已发送（%s）", "成功" if ok else "返回异常")
        return ok
    except Exception as e:
        log.warning("Webhook 失效通知发送失败：%s", e)
        return False