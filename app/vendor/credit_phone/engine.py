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
        # 双源负载均衡状态（内容很少，放内存即可；冷却同时受 Throttle 持久化状态约束）
        self._rr_index = 0
        self._source_down_until: Dict[str, float] = {}
        self._source_fail_count: Dict[str, int] = {}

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
    @staticmethod
    def _check_cancel(should_cancel) -> None:
        if callable(should_cancel):
            should_cancel()

    @staticmethod
    def _sleep_cancelable(seconds: float, should_cancel) -> None:
        end = time.monotonic() + max(0.0, float(seconds))
        while True:
            Engine._check_cancel(should_cancel)
            remain = end - time.monotonic()
            if remain <= 0:
                return
            time.sleep(min(0.2, remain))

    def lookup(
        self,
        credit_code: str,
        sources: Optional[Sequence[str]] = None,
        use_cache: bool = True,
        refresh: bool = False,
        should_cancel=None,
    ) -> LookupResult:
        code = uscc.validate(credit_code)
        src_list = list(sources) if sources else list(self.cfg.get("sources", ["qcc", "tyc"]))
        for s in src_list:
            if s not in ADAPTERS:
                raise ValueError(f"未知数据源：{s}（可选：{', '.join(ADAPTERS)}）")

        with self._lock:
            self._check_cancel(should_cancel)
            t0 = time.time()
            res = LookupResult(credit_code=code)
            pending: List[str] = []
            cached_n = 0
            for s in src_list:
                c = self._cache_get(s, code) if (use_cache and not refresh) else None
                if c is not None and not c.phones and not self._empty_cache_enabled():
                    # 关闭空结果缓存后，旧的无电话缓存也视为未命中，强制重新访问网站
                    c = None
                if c is not None:
                    res.sources[s] = c
                    self._merge(res, c)
                    cached_n += 1
                else:
                    pending.append(s)

            load_balance = bool(self.cfg.get("load_balance.enabled", True))
            # 负载均衡模式下：主源查到电话即停（不再固定把两家都串行查一遍）；
            # 主源无号码/失败时，继续查下一家兜底，保证覆盖率。
            stop_first = bool(self.cfg.get("stop_on_first_phone", True)) or load_balance
            if stop_first and res.phones:
                # 缓存里已经拿到电话，不再访问网站
                res.from_cache = True
                res.elapsed_ms = int((time.time() - t0) * 1000)
                return res

            ordered = self._order_pending(src_list, pending) if load_balance else list(pending)
            fast_fail = bool(load_balance and len(pending) > 1)
            for s in ordered:
                self._check_cancel(should_cancel)
                if stop_first and res.phones:
                    break
                sr = self._query_source(s, code, fast_fail=fast_fail, should_cancel=should_cancel)
                res.sources[s] = sr
                self._note_source_result(s, sr)
                if sr.ok:
                    self._merge(res, sr)
                    self._cache_put(s, code, sr)
                elif sr.status == "notfound" and not sr.error:
                    self._cache_put(s, code, sr)

            res.from_cache = len(pending) == 0
            res.elapsed_ms = int((time.time() - t0) * 1000)
            return res

    def _order_pending(self, src_list: List[str], pending: List[str]) -> List[str]:
        """按轮询顺序排列待查数据源，并跳过处于冷却/限额用尽/熔断中的源。"""
        if len(pending) <= 1:
            return list(pending)
        start = self._rr_index % len(src_list)
        self._rr_index += 1
        rotated = src_list[start:] + src_list[:start]
        pset = set(pending)
        rotated = [s for s in rotated if s in pset]
        try:
            snap = self.throttle.snapshot()
        except Exception:
            snap = {}
        now = time.time()
        ready: List[str] = []
        waiting: List[str] = []
        for s in rotated:
            st = snap.get(s) or {}
            cooldown = float(st.get("cooldown_remaining") or 0)
            daily_limit = int(st.get("daily_limit") or 0)
            used_today = int(st.get("today_requests") or 0)
            down_until = float(self._source_down_until.get(s, 0) or 0)
            if down_until > now or cooldown > 0 or (daily_limit and used_today >= daily_limit):
                waiting.append(s)
            else:
                ready.append(s)
        if waiting:
            log.info("[balance] 轮询顺序=%s 可用=%s 冷却中=%s", rotated, ready, waiting)
        # 只要还有可用源，就不去碰冷却中的源，避免把整个任务卡在坏源上
        return ready if ready else waiting

    def _note_source_result(self, source: str, sr: SourceResult) -> None:
        """记录每个源的成功/失败，用于负载均衡熔断（指数冷却）。"""
        lb = self.cfg.get("load_balance", {}) or {}
        if sr.ok or sr.status == "notfound":
            self._source_down_until.pop(source, None)
            self._source_fail_count[source] = 0
            return
        cnt = int(self._source_fail_count.get(source, 0) or 0) + 1
        self._source_fail_count[source] = cnt
        if sr.login_required:
            cd = float(lb.get("login_cooldown", 1800))
        else:
            base_cd = float(lb.get("fail_cooldown", 300))
            cap_cd = float(lb.get("max_cooldown", 3600))
            cd = min(cap_cd, base_cd * (2 ** (cnt - 1)))
        self._source_down_until[source] = max(
            float(self._source_down_until.get(source, 0) or 0), time.time() + cd
        )
        log.warning("[balance] %s 暂不可用，冷却 %.0f 秒（连续失败 %d 次）：%s",
                    source, cd, cnt, (sr.error or sr.status or "")[:120])

    def _query_source(self, source: str, code: str, fast_fail: bool = False, should_cancel=None) -> SourceResult:
        self._check_cancel(should_cancel)
        t0 = time.time()
        adapter = self._adapter(source)
        rcfg = self.cfg.get("retry", {}) or {}
        max_retries = max(0, int(rcfg.get("max_retries", 3)))
        if fast_fail:
            # 还有另一家可用：失败就立刻切换，不在坏源上做 30~600 秒退避重试
            max_retries = 0
        base = float(rcfg.get("backoff_base", 30))
        cap = float(rcfg.get("backoff_max", 600))
        cooldown = float(rcfg.get("block_cooldown", 1200))
        max_wait = cap * 1.5 + 60

        last_error: Optional[str] = None
        for attempt in range(max_retries + 1):
            self._check_cancel(should_cancel)
            try:
                gate = (lambda s=source: self.throttle.acquire(s, max_wait=max_wait, should_cancel=should_cancel))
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
                self._sleep_cancelable(wait, should_cancel)

            except Exception as e:  # 兜底，避免把第三方异常抛给调用方软件
                last_error = f"{type(e).__name__}: {e}"
                log.exception("[%s] 未预期异常", source)
                if attempt >= max_retries:
                    return SourceResult(source=source, status="error", error=last_error,
                                        elapsed_ms=int((time.time() - t0) * 1000))
                self._sleep_cancelable(min(60, base * (attempt + 1)), should_cancel)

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

    def _empty_cache_enabled(self) -> bool:
        """是否启用空结果缓存：显式开关优先，同时 ttl_empty_days<=0 也视为关闭。"""
        if not bool(self.cfg.get("cache.empty_enabled", True)):
            return False
        try:
            return float(self.cfg.get("cache.ttl_empty_days", 3)) > 0
        except (TypeError, ValueError):
            return True

    def _cache_put(self, source: str, code: str, sr: SourceResult) -> None:
        if not self.cache:
            return
        has_phone = sr.status == "ok" and bool(sr.phones)
        if has_phone:
            ttl_days = float(self.cfg.get("cache.ttl_success_days", 30))
        else:
            if not self._empty_cache_enabled():
                return
            ttl_days = float(self.cfg.get("cache.ttl_empty_days", 3))
        if ttl_days <= 0:
            return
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

    def check_login(self, sources: Optional[Sequence[str]] = None, should_cancel=None) -> Dict[str, dict]:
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
                self._check_cancel(should_cancel)
                if s not in ADAPTERS:
                    out[s] = {"valid": None, "message": f"未知数据源：{s}", "url": ""}
                    continue
                try:
                    adapter = self._adapter(s)
                    self.session.ensure_auth(s)  # type: ignore[union-attr]
                    tab = self.session.open(  # type: ignore[union-attr]
                        adapter.search_url(check_code),  # type: ignore[attr-defined]
                        gate=lambda s=s: self.throttle.acquire(s, max_wait=max_wait, should_cancel=should_cancel),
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

    def clear_login(self, source: str) -> dict:
        """清除指定数据源的登录态：关闭浏览器、删除该站 Cookie、清理导出 Cookie 文件并标记未登录。

        只影响 qcc 或 tyc 其中一个源，另一个源的登录态与缓存不受影响。
        """
        if source not in ("qcc", "tyc"):
            raise ValueError(f"未知数据源：{source}（可选：qcc、tyc）")
        with self._lock:
            if self.session is not None:
                try:
                    self.session.close()
                except Exception:
                    log.exception("清除登录时关闭浏览器失败（忽略）")
                self.session = None
            self.adapters.clear()
            removed = 0
            try:
                from .auth import clear_profile_cookies, _drop_cookie_file_source
                removed = clear_profile_cookies(self.cfg, source)
                _drop_cookie_file_source(self.cfg, source)
            except Exception:
                log.exception("清除 %s 登录态失败", source)
            notify.mark_cleared(self.cfg, source)
            self._source_down_until.pop(source, None)
            self._source_fail_count.pop(source, 0)
            log.info("[%s] 已清除登录态（删除 profile Cookie %d 条）", source, removed)
            return {"ok": True, "source": source, "removed_cookies": removed,
                    "message": "已清除%s登录状态，请重新扫码登录" % ("企查查" if source == "qcc" else "天眼查")}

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