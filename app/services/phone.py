# -*- coding: utf-8 -*-
"""电话查询模块适配：接入 vendored 的 credit_phone（企查查 + 天眼查）。"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional

from .. import config, db

_LOCK = threading.RLock()
_LOADED = False
_LOGIN_THREAD: Optional[threading.Thread] = None

SOURCE_LABELS = {"qcc": "企查查", "tyc": "天眼查"}


def build_module_config(settings: dict) -> dict:
    pc = (settings or {}).get("phone") or {}
    headless = pc.get("headless")
    if headless is None:
        headless = os.name != "nt"
    data_dir = os.getenv("QA_PHONE_DATA_DIR") or config.CREDIT_PHONE_DIR
    Path(data_dir).mkdir(parents=True, exist_ok=True)
    return {
        "data_dir": str(data_dir),
        "sources": pc.get("sources") or ["qcc", "tyc"],
        "stop_on_first_phone": bool(pc.get("stop_on_first_phone", True)),
        "cache": {
            "enabled": True,
            "ttl_success_days": float(pc.get("cache_ttl_success_days", 30)),
            "ttl_empty_days": float(pc.get("cache_ttl_empty_days", 3)),
        },
        "browser": {
            "browser_path": config.CREDIT_PHONE_BROWSER or "",
            "profile_dir": "browser_profile",
            "offscreen": True,
            "headless": bool(headless),
            "page_timeout": 25,
            "dwell_seconds": [1.2, 3.0],
        },
        "auth": {"cookies_file": "auth_cookies.json", "qr_refresh_seconds": 15},
        "proxy": {"enabled": False, "list": []},
        "rate_limit": {
            "qcc": {
                "min_interval": float(pc.get("qcc_min_interval", 8)),
                "max_interval": float(pc.get("qcc_max_interval", 18)),
                "long_pause_every": int(pc.get("qcc_long_pause_every", 20)),
                "long_pause_range": list(pc.get("qcc_long_pause_seconds") or [90, 240]),
                "daily_limit": int(pc.get("qcc_daily_limit", 300)),
            },
            "tyc": {
                "min_interval": float(pc.get("tyc_min_interval", 10)),
                "max_interval": float(pc.get("tyc_max_interval", 22)),
                "long_pause_every": int(pc.get("tyc_long_pause_every", 16)),
                "long_pause_range": list(pc.get("tyc_long_pause_seconds") or [120, 300]),
                "daily_limit": int(pc.get("tyc_daily_limit", 220)),
            },
        },
        "retry": {
            "max_retries": int(pc.get("max_retries", 3)),
            "backoff_base": float(pc.get("backoff_base", 30)),
            "backoff_max": float(pc.get("backoff_max", 600)),
            "block_cooldown": float(pc.get("block_cooldown", 1200)),
        },
        "logging": {"level": "INFO", "file": "logs/credit_phone.log"},
        "notify": {"webhook_url": pc.get("webhook_url") or "", "cooldown_minutes": 360},
        "debug": {"dump_on_error": False},
    }


def write_config_file(settings: dict) -> Path:
    path = config.DATA_DIR / "credit_phone_config.json"
    path.write_text(json.dumps(build_module_config(settings), ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def get_module(settings: Optional[dict] = None):
    """导入并配置 credit_phone 模块（每次按最新设置重写配置）。"""
    global _LOADED
    with _LOCK:
        vendor = str(config.VENDOR_DIR)
        if vendor not in sys.path:
            sys.path.insert(0, vendor)
        settings = settings or db.get_settings()
        cfg_path = write_config_file(settings)
        os.environ["CREDIT_PHONE_CONFIG"] = str(cfg_path)
        os.environ["CREDIT_PHONE_DATA_DIR"] = str(Path(build_module_config(settings)["data_dir"]))
        if config.CREDIT_PHONE_BROWSER:
            os.environ["CREDIT_PHONE_BROWSER"] = config.CREDIT_PHONE_BROWSER
        import credit_phone  # type: ignore
        if not _LOADED:
            credit_phone.configure(str(cfg_path))
            _LOADED = True
        else:
            # 配置可能变了：仅当配置内容变化时重建
            cur = credit_phone.get_engine().cfg.config_path
            if str(cur) != str(cfg_path):
                credit_phone.configure(str(cfg_path))
        return credit_phone


def lookup(credit_code: str, sources: Optional[list[str]] = None, refresh: bool = False,
           settings: Optional[dict] = None) -> dict:
    """查询单个代码的电话，返回统一 dict。"""
    mod = get_module(settings)
    try:
        r = mod.lookup(credit_code, sources=tuple(sources) if sources else None, use_cache=True, refresh=refresh)
    except Exception as exc:  # noqa: BLE001
        if type(exc).__name__ == "InvalidCreditCode":
            return {"ok": False, "error": "统一社会信用代码无效：%s" % exc, "phones": [], "phone": "",
                    "phone_source": "", "login_required": [], "blocked": []}
        return {"ok": False, "error": "%s: %s" % (type(exc).__name__, str(exc)[:150]), "phones": [], "phone": "",
                "phone_source": "", "login_required": [], "blocked": []}
    nums: list[str] = []
    src_of: dict[str, str] = {}
    for sname, sr in (r.sources or {}).items():
        for p in (sr.phones or []):
            digits = "".join(ch for ch in p if ch.isdigit())
            if digits and digits not in nums:
                nums.append(digits)
                src_of[digits] = SOURCE_LABELS.get(sname, sname)
    labels: list[str] = []
    for d in nums:
        lb = src_of.get(d, "")
        if lb and lb not in labels:
            labels.append(lb)
    return {
        "ok": bool(r.ok),
        "credit_code": r.credit_code,
        "name": r.name or "",
        "phone": nums[0] if nums else "",
        "phones": nums,
        "phones_joined": "、".join(nums),
        "phone_source": "、".join(labels),
        "errors": r.errors or {},
        "login_required": list(r.login_required_sources or []),
        "blocked": list(r.blocked_sources or []),
        "from_cache": bool(r.from_cache),
        "elapsed_ms": r.elapsed_ms,
        "error": "" if r.ok else "；".join(f"{SOURCE_LABELS.get(k, k)}: {v}" for k, v in (r.errors or {}).items()),
    }


def apply_phone_result(cid: int, res: dict) -> bool:
    if not res.get("ok") and not res.get("phones"):
        return False
    phones = res.get("phones") or []
    if not phones:
        return False
    now = config.now_str()
    with db.get_db() as conn:
        conn.execute(
            "UPDATE companies SET phone=?, phones=?, phone_source=?, phone_updated_at=?, updated_at=? WHERE id=?",
            (phones[0], "、".join(phones), res.get("phone_source") or "", now, now, cid),
        )
    return True


def auth_status(settings: Optional[dict] = None) -> dict:
    try:
        mod = get_module(settings)
        raw = mod.get_auth_status() or {}
    except Exception as exc:  # noqa: BLE001
        return {"error": "%s: %s" % (type(exc).__name__, str(exc)[:150])}
    out = {}
    for s in ("qcc", "tyc"):
        e = raw.get(s) or {}
        ts = float(e.get("checked_at") or 0)
        out[s] = {
            "label": SOURCE_LABELS.get(s, s),
            "valid": e.get("valid"),
            "message": e.get("message") or "",
            "checked_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)) if ts else "",
        }
    return out


def check_login(sources: Optional[list[str]] = None, settings: Optional[dict] = None) -> dict:
    mod = get_module(settings)
    try:
        return mod.check_login(tuple(sources) if sources else None)
    except Exception as exc:  # noqa: BLE001
        return {"error": "%s: %s" % (type(exc).__name__, str(exc)[:150])}


def close_module() -> None:
    global _LOADED
    with _LOCK:
        if not _LOADED:
            return
        try:
            vendor = str(config.VENDOR_DIR)
            if vendor in sys.path:
                import credit_phone  # type: ignore
                credit_phone.close()
        except Exception:
            pass
        _LOADED = False


# ---------------------------------------------------------------------------
# 扫码登录（后台线程 + 二维码图片）
# ---------------------------------------------------------------------------
def login_state() -> dict:
    return db.kv_get("phone_login_state", {}) or {}


def phone_data_dir() -> Path:
    """电话模块数据目录（与 build_module_config 保持一致）。"""
    return Path(os.getenv("QA_PHONE_DATA_DIR") or config.CREDIT_PHONE_DIR)


def start_qr_login(source: str, timeout: int = 300) -> dict:
    """后台启动扫码登录：把登录页二维码截图写到 data/credit_phone/<source>_login.png。"""
    global _LOGIN_THREAD
    source = (source or "").strip().lower()
    if source not in ("qcc", "tyc"):
        return {"ok": False, "message": "数据源只能是 qcc 或 tyc"}
    st = login_state()
    if st.get("status") == "running" and st.get("source") == source and _LOGIN_THREAD and _LOGIN_THREAD.is_alive():
        return {"ok": True, "message": "登录进行中", "state": st}
    qr_path = phone_data_dir() / f"{source}_login.png"
    try:
        qr_path.parent.mkdir(parents=True, exist_ok=True)
        if qr_path.exists():
            qr_path.unlink()
    except Exception:
        pass
    state = {"source": source, "status": "running", "started_at": config.now_str(), "ended_at": "",
             "message": "正在打开登录页，请稍候…", "qr_path": str(qr_path)}
    db.kv_set("phone_login_state", state)

    def worker():
        nonlocal state
        try:
            mod = get_module()
            ok = mod.login(source, timeout=timeout, qr_out=str(qr_path), qr_refresh=10)
            state = login_state() or state
            state.update({"status": "done" if ok else "failed", "ended_at": config.now_str(),
                          "message": "登录成功" if ok else "登录未完成（超时或失败）"})
        except Exception as exc:  # noqa: BLE001
            state = login_state() or state
            state.update({"status": "failed", "ended_at": config.now_str(),
                          "message": "%s: %s" % (type(exc).__name__, str(exc)[:150])})
        db.kv_set("phone_login_state", state)

    _LOGIN_THREAD = threading.Thread(target=worker, name="phone-qr-login", daemon=True)
    _LOGIN_THREAD.start()
    return {"ok": True, "message": "已开始登录，请用手机 App 扫码", "state": state}