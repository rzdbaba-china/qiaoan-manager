# -*- coding: utf-8 -*-
"""数据源适配器基类：搜索统一信用代码 -> 打开企业详情页 -> 校验代码 -> 抽取名称与电话。"""
from __future__ import annotations

import logging
import time
import urllib.parse as urlparse
from typing import Callable, List, Optional, Pattern

from ..browser import BrowserSession, LoadError
from ..config import Config
from ..detect import inspect_page
from ..errors import BlockedError, LoginRequiredError, SourceUnavailable
from ..extract import detect_business_status, extract_name, extract_phones
from ..models import SourceResult

log = logging.getLogger("credit_phone.source")


class BaseAdapter:
    name: str = ""
    search_url_tpl: str = ""
    # 详情页链接的正则（对绝对 URL），group(1) 为唯一标识
    detail_re: Pattern
    detail_url_tpl: str = ""
    hotlines: List[str] = []

    def __init__(self, session: BrowserSession, cfg: Config):
        self.session = session
        self.cfg = cfg

    # ---------------- 子类可覆盖 ----------------
    def search_url(self, code: str) -> str:
        return self.search_url_tpl.format(code=code)

    def detail_url(self, detail_href: str) -> str:
        return detail_href

    # ---------------- 通用流程 ----------------
    def query(self, code: str, gate: Optional[Callable[[], None]] = None) -> SourceResult:
        t0 = time.time()
        # 0) 若有导出的登录 Cookie 文件（Docker 场景），首次访问前注入
        self.session.ensure_auth(self.name)
        # 1) 搜索页
        search_url = self.search_url(code)
        tab = self._open(search_url, gate)
        text, html = self._snapshot(tab)

        candidates = self._find_detail_links(tab)
        if not candidates:
            # 可能是空结果，也可能被拦（再做一次风控判定）
            self._guard(tab, text)
            # 给页面多一点渲染时间再找一次
            tab.wait(2.0)
            candidates = self._find_detail_links(tab)
        if not candidates:
            if any(k in text for k in ("没有找到", "未找到", "暂无数据", "无相关", "查无")):
                return SourceResult(source=self.name, status="notfound", reg_status=detect_business_status(text, html) or None,
                                    elapsed_ms=int((time.time() - t0) * 1000))
            reg_st = detect_business_status(text, html)
            if reg_st:
                # 页面能识别出工商状态（如已注销）但无详情链接：按查无结果返回，同时带上工商状态
                return SourceResult(source=self.name, status="notfound", reg_status=reg_st,
                                    elapsed_ms=int((time.time() - t0) * 1000))
            self._dump(code, html, text)
            raise SourceUnavailable(self.name, "搜索页未解析到企业详情链接（页面结构可能变化，可在 config.json 打开 debug.dump_on_error 后把快照发来适配）")

        # 2) 依次打开候选详情页，直到统一社会信用代码匹配
        last_reason = ""
        for href in candidates[:3]:
            detail_url = self.detail_url(href)
            tab = self._open(detail_url, gate)
            text, html = self._snapshot(tab)
            self._guard(tab, text)
            if code in text or code in html:
                name = extract_name(tab.title, text)
                phones = extract_phones(text, html, hotlines=self.hotlines)
                return SourceResult(
                    source=self.name,
                    status="ok",
                    name=name,
                    reg_status=detect_business_status(text, html) or None,
                    phones=phones,
                    url=tab.url or detail_url,
                    elapsed_ms=int((time.time() - t0) * 1000),
                )
            last_reason = "详情页未找到匹配的统一社会信用代码"
            self._dump(code, html, text)

        return SourceResult(
            source=self.name,
            status="notfound",
            error=last_reason or "未匹配到对应企业",
            elapsed_ms=int((time.time() - t0) * 1000),
        )

    # ---------------- 内部工具 ----------------
    def _dump(self, code: str, html: str, text: str) -> None:
        if not self.cfg.get("debug.dump_on_error"):
            return
        try:
            d = self.cfg.resolve_data_path("debug_dumps")
            ts = time.strftime("%Y%m%d_%H%M%S")
            p = d / f"{self.name}_{code}_{ts}.html"
            p.write_text(html or text or "", encoding="utf-8")
            log.info("已保存页面快照：%s", p)
        except Exception:
            pass

    def _open(self, url: str, gate):
        try:
            return self.session.open(url, gate=gate)
        except LoadError as e:
            raise SourceUnavailable(self.name, str(e)) from e

    @staticmethod
    def _snapshot(tab):
        try:
            text = tab.ele("tag:body").text or ""
        except Exception:
            text = ""
        try:
            html = tab.html or ""
        except Exception:
            html = ""
        return text, html

    def _guard(self, tab, text: str) -> None:
        """检查是否跳登录 / 验证码 / 频率限制，命中则抛对应异常。"""
        try:
            title = tab.title or ""
        except Exception:
            title = ""
        try:
            url = tab.url or ""
        except Exception:
            url = ""
        info = inspect_page(url, title, text)
        if not info:
            return
        kind, reason = info
        log.warning("[%s] 风控命中 kind=%s reason=%s url=%s", self.name, kind, reason, url)
        if kind == "login":
            raise LoginRequiredError(self.name, reason)
        raise BlockedError(self.name, reason)

    def _find_detail_links(self, tab) -> List[str]:
        try:
            anchors = tab.eles("tag:a")
        except Exception:
            return []
        seen = set()
        out: List[str] = []
        base = ""
        try:
            base = tab.url or ""
        except Exception:
            pass
        for a in anchors:
            try:
                href = a.attr("href")
            except Exception:
                continue
            if not href:
                continue
            href = str(href).strip()
            if href.startswith("//"):
                href = "https:" + href
            elif href.startswith("/"):
                href = urlparse.urljoin(base, href)
            if not href.startswith("http"):
                continue
            m = self.detail_re.search(href)
            if not m:
                continue
            key = m.group(1)
            if key in seen:
                continue
            seen.add(key)
            out.append(href.split("#")[0])
        return out