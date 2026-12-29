# -*- coding: utf-8 -*-
"""查询引擎：编排缓存 -> 数据源 -> 节流 -> 风控退避重试 -> 熔断冷却。"""
from __future__ import annotations

import logging
import random
import threading
import time
from logging.handlers import RotatingFileHandler
from typing import Dict, List, Optional, Sequence

from . import notify, uscc
from .browser import BrowserSession
from .cache import Cache
from .config import Config, load_config
from .detect import inspect_page
from .errors import (
    BlockedError,
    CooldownActive,
    DailyLimitExceeded,
    InvalidCreditCode,
    LoginRequiredError,
    SourceUnavailable,
)
from .models import LookupResult, SourceResult
from .sources import ADAPTERS
from .throttle import Throttle

log = logging.getLogger("credit_phone")

_logging_ready = False


def setup_file_logging(cfg: Config) -> None:
    global _logging_ready
    if _logging_ready:
        return
    root = logging.getLogger("credit_phone")
    root.setLevel(getattr(logging, str(cfg.get("logging.level", "INFO")).upper(), logging.INFO))
    root.propagate = False
    try:
        log_file = cfg.resolve_data_path(cfg.get("logging.file", "logs/credit_phone.log"))
        fh = RotatingFileHandler(str(log_file), maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root.addHandler(fh)
    except Exception:
        pass
    _logging_ready = True


def _digits(s: str) -> str:
    return "".join(ch for ch in s if ch.isdigit())


class Engine:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._lock = threading.RLock()
        self._rng = random.Random()
        setup_file_logging(cfg)
        self.cache: Optional[Cache] = (
            Cache(cfg.resolve_data_path("cache.db")) if cfg.get("cache.enabled", True) else None
        )
        self.throttle = Throttle(cfg.resolve_data_path("state.json"), cfg)
        self.session: Optional[BrowserSession] = None
        self.adapters: Dict[str, object] = {}

    # ---------------- 数据源 ----------------
    def _adapter(self, source: str):
        if source not in ADAPTERS:
            raise ValueError(f"未知数据源：{source}（可选：{', '.join(ADAPTERS)}）")
        if source not in self.adapters:
            if self.session is None:
                self.session = BrowserSession(self.cfg)
            self.adapters[source] = ADAPTERS[source](self.session, self.cfg)
        return self.adapters[source]

    # ---------------- 对外主接口 ----------------
    def lookup(
        self,
        credit_code: str,
        sources: Optional[Sequence[str]] = None,
        use_cache: bool = True,
        refresh: bool = False,
    ) -> LookupResult:
        code = uscc.validate(credit_code)
        src_list = list(sources) if sources else list(self.cfg.get("sources", ["qcc", "tyc"]))
        for s in src_list:
            if s not in ADAPTERS:
                raise ValueError(f"未知数据源：{s}（可选：{', '.join(ADAPTERS)}）")

        with self._lock:
            t0 = time.time()
            res = LookupResult(credit_code=code)
            pending: List[str] = []
            cached_n = 0
            for s in src_list:
                c = self._cache_get(s, code) if (use_cache and not refresh) else None
                if c is not None:
                    res.sources[s] = c
                    self._merge(res, c)
                    cached_n += 1
                else:
                    pending.append(s)

            stop_first = bool(self.cfg.get("stop_on_first_phone", True))
            if stop_first and res.phones:
                # 缓存里已经拿到电话，不再访问网站
                res.from_cache = True
                res.elapsed_ms = int((time.time() - t0) * 1000)
                return res

            for s in pending:
                if stop_first and res.phones:
                    break
                sr = self._query_source(s, code)
                res.sources[s] = sr
                if sr.ok:
                    self._merge(res, sr)
                    self._cache_put(s, code, sr)
                elif sr.status == "notfound" and not sr.error:
                    self._cache_put(s, code, sr)

            res.from_cache = len(pending) == 0
            res.elapsed_ms = int((time.time() - t0) * 1000)
            return res

    def _query_source(self, source: str, code: str) -> SourceResult:
        t0 = time.time()
        adapter = self._adapter(source)
        rcfg = self.cfg.get("retry", {}) or {}
        max_retries = max(0, int(rcfg.get("max_retries", 3)))
        base = float(rcfg.get("backoff_base", 30))
        cap = float(rcfg.get("backoff_max", 600))
        cooldown = float(rcfg.get("block_cooldown", 1200))
        max_wait = cap * 1.5 + 60

        last_error: Optional[str] = None
        for attempt in range(max_retries + 1):
            try:
                gate = (lambda s=source: self.throttle.acquire(s, max_wait=max_wait))
                sr = adapter.query(code, gate=gate)  # type: ignore[attr-defined]
                self.throttle.note_success(source)
                notify.mark_valid(self.cfg, source)
                log.info("[%s] 查询完成 code=%s status=%s name=%s phones=%s", source, code, sr.status, sr.name, sr.phones)
                return sr

            except BlockedError as e:
                last_error = str(e)
                backoff = min(cap, base * (2 ** attempt)) * self._rng.uniform(0.85, 1.2)
                until = self.throttle.note_block(source, backoff)
                log.warning(
                    "[%s] 第 %d/%d 次被风控：%s；退避 %.0f 秒（%s 可重试）",
                    source, attempt + 1, max_retries + 1, e, backoff,
                    time.strftime("%H:%M:%S", time.localtime(until)),
                )
                if attempt >= max_retries:
                    self.throttle.set_cooldown(source, cooldown)
                    log.error("[%s] 重试用尽，数据源整体冷却 %.0f 秒", source, cooldown)
                    return SourceResult(
                        source=source,
                        status="error",
                        blocked=True,
                        error=f"{e}；已重试 {max_retries} 次仍被拦截，该数据源冷却 {cooldown:.0f} 秒",
                        elapsed_ms=int((time.time() - t0) * 1000),
                    )
                self._maybe_rotate_proxy(adapter)
                continue

            except CooldownActive as e:
                log.warning("[%s] %s", source, e)
                return SourceResult(source=source, status="error", blocked=True, error=str(e),
                                    elapsed_ms=int((time.time() - t0) * 1000))

            except DailyLimitExceeded as e:
                log.warning("[%s] %s", source, e)
                return SourceResult(source=source, status="error", error=str(e),
                                    elapsed_ms=int((time.time() - t0) * 1000))

            except LoginRequiredError as e:
                msg = notify.login_expired_message(source, e.detail)
                notify.mark_invalid(self.cfg, source, msg)
                log.warning("%s", msg)
                return SourceResult(source=source, status="error", login_required=True, error=msg,
                                    elapsed_ms=int((time.time() - t0) * 1000))

            except SourceUnavailable as e:
                last_error = str(e)
                wait = min(cap, base * (attempt + 1)) * self._rng.uniform(0.8, 1.2)
                log.warning("[%s] 页面加载/解析失败（第 %d/%d 次）：%s；%.0f 秒后重试",
                            source, attempt + 1, max_retries + 1, e, wait)
                if attempt >= max_retries:
                    return SourceResult(source=source, status="error", error=str(e),
                                        elapsed_ms=int((time.time() - t0) * 1000))
                time.sleep(wait)

            except Exception as e:  # 兜底，避免把第三方异常抛给调用方软件
                last_error = f"{type(e).__name__}: {e}"
                log.exception("[%s] 未预期异常", source)
                if attempt >= max_retries:
                    return SourceResult(source=source, status="error", error=last_error,
                                        elapsed_ms=int((time.time() - t0) * 1000))
                time.sleep(min(60, base * (attempt + 1)))

        return SourceResult(source=source, status="error", error=last_error or "未知错误",
                            elapsed_ms=int((time.time() - t0) * 1000))

    # ---------------- 内部工具 ----------------
    def _maybe_rotate_proxy(self, adapter) -> None:
        pcfg = self.cfg.get("proxy", {}) or {}
        if not pcfg.get("enabled") or len(pcfg.get("list") or []) <= 1:
            return
        try:
            adapter.session.rotate_proxy()  # type: ignore[attr-defined]
        except Exception:
            log.exception("切换代理失败")

    def _cache_get(self, source: str, code: str) -> Optional[SourceResult]:
        if not self.cache:
            return None
        try:
            return self.cache.get(source, code)
        except Exception:
            log.exception("读取缓存失败")
            return None

    def _cache_put(self, source: str, code: str, sr: SourceResult) -> None:
        if not self.cache:
            return
        if sr.status == "ok" and sr.phones:
            ttl_days = float(self.cfg.get("cache.ttl_success_days", 30))
        else:
            ttl_days = float(self.cfg.get("cache.ttl_empty_days", 3))
        try:
            self.cache.put(source, code, sr, ttl_days * 86400)
        except Exception:
            log.exception("写入缓存失败")

    @staticmethod
    def _merge(res: LookupResult, sr: SourceResult) -> None:
        if not res.name and sr.name:
            res.name = sr.name
        seen = {_digits(p) for p in res.phones}
        for p in sr.phones:
            d = _digits(p)
            if d and d not in seen:
                seen.add(d)
                res.phones.append(p)

    # ---------------- 登录态检查 / 失效状态 ----------------
    def auth_status(self) -> Dict[str, dict]:
        """最近一次记录的登录态状态（不发网络请求）：{source: {valid, checked_at, message, ...}}"""
        return notify.get_auth_status(self.cfg)

    def check_login(self, sources: Optional[Sequence[str]] = None) -> Dict[str, dict]:
        """主动检查各数据源登录态：对每个源打开一次搜索页判断是否被跳回登录页。

        返回 {source: {"valid": True/False/None, "message": str, "url": str}}
        valid=None 表示被风控/冷却等临时原因挡住，无法判断登录态。
        受节流器约束（会占用一次页面请求额度）。
        """
        src_list = list(sources) if sources else list(self.cfg.get("sources", ["qcc", "tyc"]))
        check_code = str(self.cfg.get("check_login.code", "91440300708461136T"))
        max_wait = float(self.cfg.get("retry.backoff_max", 600)) * 1.5 + 60
        out: Dict[str, dict] = {}
        with self._lock:
            for s in src_list:
                if s not in ADAPTERS:
                    out[s] = {"valid": None, "message": f"未知数据源：{s}", "url": ""}
                    continue
                try:
                    adapter = self._adapter(s)
                    self.session.ensure_auth(s)  # type: ignore[union-attr]
                    tab = self.session.open(  # type: ignore[union-attr]
                        adapter.search_url(check_code),  # type: ignore[attr-defined]
                        gate=lambda s=s: self.throttle.acquire(s, max_wait=max_wait),
                    )
                    text = ""
                    try:
                        text = tab.ele("tag:body").text or ""
                    except Exception:
                        pass
                    title = ""
                    try:
                        title = tab.title or ""
                    except Exception:
                        pass
                    info = inspect_page(tab.url or "", title, text)
                    if info and info[0] == "login":
                        msg = notify.login_expired_message(s, info[1])
                        notify.mark_invalid(self.cfg, s, msg)
                        out[s] = {"valid": False, "message": msg, "url": tab.url}
                    elif info and info[0] in ("captcha", "blocked"):
                        out[s] = {"valid": None, "message": f"被风控临时拦截（{info[1]}），无法判断登录态，稍后再试", "url": tab.url}
                    else:
                        notify.mark_valid(self.cfg, s)
                        out[s] = {"valid": True, "message": "登录态有效", "url": tab.url}
                except (CooldownActive, DailyLimitExceeded) as e:
                    out[s] = {"valid": None, "message": str(e), "url": ""}
                except Exception as e:
                    log.exception("[%s] 检查登录态失败", s)
                    out[s] = {"valid": None, "message": f"检查失败：{type(e).__name__}: {e}", "url": ""}
        return out

    def close(self) -> None:
        with self._lock:
            if self.session is not None:
                try:
                    self.session.close()
                except Exception:
                    pass
                self.session = None
            self.adapters.clear()
            if self.cache is not None:
                try:
                    self.cache.close()
                except Exception:
                    pass
                self.cache = None