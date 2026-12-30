# -*- coding: utf-8 -*-
"""credit_phone —— 按统一社会信用代码查询公司电话（数据来源：企查查 + 天眼查）。

其他软件直接调用示例：

    import credit_phone

    r = credit_phone.lookup("91440300708461136T")
    if r.ok:
        print(r.name, r.first_phone, r.phones)

    # 一次查多个
    for r in credit_phone.lookup_many(["91440300708461136T", "9144030071526726XG"]):
        print(r.credit_code, r.phones, r.errors)

    credit_phone.close()   # 退出前关闭浏览器/缓存（不调也会在进程结束时释放）
"""
from __future__ import annotations

import threading
from typing import Iterable, List, Optional, Sequence

from . import uscc
from .auth import export_cookies, login
from .config import Config, load_config
from .engine import Engine
from .notify import (
    add_login_expired_listener,
    clear_login_expired_listeners,
    get_auth_status as _get_auth_status_cfg,
    remove_login_expired_listener,
)
from .errors import (
    BlockedError,
    CooldownActive,
    CreditPhoneError,
    DailyLimitExceeded,
    InvalidCreditCode,
    LoginRequiredError,
    SourceUnavailable,
)
from .models import LookupResult, SourceResult

__version__ = "1.0.0"

__all__ = [
    "lookup",
    "lookup_many",
    "check_login",
    "clear_login",
    "get_auth_status",
    "add_login_expired_listener",
    "remove_login_expired_listener",
    "clear_login_expired_listeners",
    "get_engine",
    "configure",
    "reload_config",
    "close",
    "login",
    "export_cookies",
    "load_config",
    "LookupResult",
    "SourceResult",
    "Config",
    "uscc",
    "CreditPhoneError",
    "InvalidCreditCode",
    "LoginRequiredError",
    "BlockedError",
    "CooldownActive",
    "DailyLimitExceeded",
    "SourceUnavailable",
    "__version__",
]

_engine: Optional[Engine] = None
_engine_lock = threading.RLock()
_config_path: Optional[str] = None


def configure(config_path: Optional[str] = None) -> Engine:
    """指定配置文件（默认：项目根目录 config.json / 环境变量 CREDIT_PHONE_CONFIG），重建引擎。"""
    global _engine, _config_path
    with _engine_lock:
        if _engine is not None:
            try:
                _engine.close()
            except Exception:
                pass
        _engine = None
        _config_path = config_path
    return get_engine()


def reload_config(config_path: Optional[str] = None) -> Engine:
    """热更新配置：不关闭浏览器/缓存，只替换引擎与节流器的配置对象。

    用于管理端修改限速、每日上限、负载均衡等设置后立即生效，正在执行中的单次查询
    结束后后续查询直接用新配置，不会因为重建引擎而把登录浏览器会话关掉。
    """
    global _config_path
    path = config_path or _config_path
    new_cfg = load_config(path)
    global _engine
    with _engine_lock:
        _config_path = path
        eng = _engine
    if eng is not None:
        with eng._lock:
            eng.cfg = new_cfg
            eng.throttle.cfg = new_cfg
    return get_engine()


def get_engine() -> Engine:
    global _engine
    with _engine_lock:
        if _engine is None:
            _engine = Engine(load_config(_config_path))
        return _engine


def lookup(
    credit_code: str,
    sources: Optional[Sequence[str]] = None,
    use_cache: bool = True,
    refresh: bool = False,
    should_cancel=None,
) -> LookupResult:
    """按统一社会信用代码查询公司名称与电话。

    参数
    ----
    credit_code : 18 位统一社会信用代码（会自动去空格/转大写，并校验校验位）
    sources     : 指定数据源顺序，如 ("qcc",) 或 ("tyc", "qcc")；默认读 config.json 的 sources
    use_cache   : 是否使用本地 SQLite 缓存（默认 True，强烈建议保持开启以减少访问次数）
    refresh     : True 时忽略缓存强制重新查询

    返回 LookupResult；查不到电话不抛异常，看 r.phones / r.errors / r.sources：
      - r.ok                是否拿到电话
      - r.first_phone       第一个电话
      - r.phones            合并去重后的全部电话
      - r.name              公司名称
      - r.errors            各数据源的错误说明 {source: msg}
      - r.login_required_sources  登录失效的数据源（需重新 login）
      - r.blocked_sources   触发风控的数据源（冷却中）
    只有代码格式非法才抛 InvalidCreditCode。
    """
    return get_engine().lookup(
        credit_code, sources=sources, use_cache=use_cache, refresh=refresh, should_cancel=should_cancel,
    )


def lookup_many(
    credit_codes: Iterable[str],
    sources: Optional[Sequence[str]] = None,
    use_cache: bool = True,
    refresh: bool = False,
) -> List[LookupResult]:
    """串行批量查询（节流器会保证请求间隔）。

    非法代码不会中断批量：该条 LookupResult.error 给出原因。
    """
    out: List[LookupResult] = []
    for code in credit_codes:
        try:
            out.append(lookup(code, sources=sources, use_cache=use_cache, refresh=refresh))
        except InvalidCreditCode as e:
            out.append(LookupResult(credit_code=str(code), error=str(e)))
    return out


def check_login(sources: Optional[Sequence[str]] = None, should_cancel=None) -> dict:
    """主动检查各数据源登录态（各打开一次搜索页）。

    返回 {source: {"valid": True/False/None, "message": str, "url": str}}
    valid=None 表示被风控/冷却等临时原因挡住，暂时无法判断。
    发现失效时会写入 auth_status.json、写错误日志、触发失效监听回调与 Webhook。
    """
    return get_engine().check_login(sources=sources, should_cancel=should_cancel)


def clear_login(source: str) -> dict:
    """清除指定数据源（qcc / tyc）的登录态，保留另一个数据源的登录态与查询缓存。"""
    return get_engine().clear_login(source)


def get_auth_status() -> dict:
    """最近一次记录的登录态状态（不发网络请求）。"""
    return _get_auth_status_cfg(get_engine().cfg)


def close() -> None:
    """关闭浏览器会话、缓存连接（你的软件退出前调用即可）。"""
    global _engine
    with _engine_lock:
        if _engine is not None:
            try:
                _engine.close()
            except Exception:
                pass
            _engine = None