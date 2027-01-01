# -*- coding: utf-8 -*-
"""hnjz_company —— 河南省建筑市场监管公共服务平台企业信息查询模块（供其它程序 import 调用）。

最基本的用法::

    from hnjz_company import get_company, render_company_html, search_company

    data = get_company("91411425MAD96RYW39")        # 结构化 JSON（带本地缓存）
    html = render_company_html(data)                 # 用内置模板渲染成 HTML 字符串
    res  = search_company("河南盛世安宏")             # 按名称/信用代码搜索

也可在命令行直接使用::

    python -m hnjz_company 91411425MAD96RYW39
    python -m hnjz_company 91411425MAD96RYW39 --html company.html
    python -m hnjz_company --search 河南盛世安宏
"""
from __future__ import annotations

import os
import threading

from .cache import SqliteCache
from .client import CaptchaError, HnClient, HnError, RateLimitError
from .render import render_company_html as _render_company_html

__version__ = "1.0.0"

__all__ = [
    "get_company",
    "search_company",
    "search",
    "render_company_html",
    "render_company_page",
    "clear_cache",
    "HnClient",
    "HnError",
    "CaptchaError",
    "RateLimitError",
    "__version__",
]

_lock = threading.RLock()
_client: HnClient | None = None
_cache: SqliteCache | None = None
_cache_path_used: str | None = None


def _default_cache_path() -> str:
    """默认缓存文件：环境变量 HN_CACHE_PATH > ~/.cache/hnjz_company/cache.sqlite。"""
    return os.getenv("HN_CACHE_PATH") or os.path.join(
        os.path.expanduser("~"), ".cache", "hnjz_company", "cache.sqlite"
    )


def _get_client() -> HnClient:
    global _client
    if _client is None:
        _client = HnClient()
    return _client


def _get_cache(cache_path: str | None = None) -> SqliteCache:
    global _cache, _cache_path_used
    path = cache_path or _default_cache_path()
    if _cache is None or _cache_path_used != path:
        _cache = SqliteCache(path)
        _cache_path_used = path
    return _cache


def _ttl_seconds(ttl_hours: float | None) -> float:
    if ttl_hours is None:
        ttl_hours = float(os.getenv("HN_CACHE_TTL_HOURS", "24") or 0)
    return float(ttl_hours) * 3600


def get_company(
    corpcode: str,
    corpname: str | None = None,
    *,
    raw: bool = False,
    refresh: bool = False,
    cache: bool = True,
    cache_path: str | None = None,
    cache_ttl_hours: float | None = None,
    should_cancel=None,
    prefetched: dict | None = None,
    ocr_fn=None,
) -> dict:
    """按统一社会信用代码查询一家企业的全部公示信息。

    参数：
        corpcode: 统一社会信用代码（必填），如 "91411425MAD96RYW39"。
        corpname: 企业名称（可选，不传会自动从详情页读取）。
        raw: True 时附带各接口原始返回 `_raw`，且不读不写缓存（调试用）。
        refresh: True 时忽略缓存重新抓取，并把新结果写回缓存。
        cache: False 时完全跳过缓存（不读不写）。
        cache_path: 指定缓存文件路径（默认同 HN_CACHE_PATH）。
        cache_ttl_hours: 缓存有效期（小时），默认取 HN_CACHE_TTL_HOURS，缺省 24。

    返回：企业信息 dict（字段契约见 TEMPLATE_GUIDE.md §2）。
    异常：CaptchaError（验证码失败）、RateLimitError（限流重试后仍失败）、HnError（其它抓取错误）。
    说明：首次抓取约 15~20 秒；同一 corpcode 在缓存有效期内再次调用毫秒级返回（附带 `_cached: True`）。
    """
    corpcode = (corpcode or "").strip()
    if not corpcode:
        raise ValueError("corpcode 不能为空")
    key = f"company:{corpcode}"
    use_cache = cache and not raw
    store = _get_cache(cache_path) if use_cache else None
    if store is not None and not refresh:
        cached = store.get(key, _ttl_seconds(cache_ttl_hours))
        if cached is not None:
            cached["_cached"] = True
            return cached
    with _lock:
        client = _get_client()
        old_cancel = getattr(client, "should_cancel", None)
        old_ocr = getattr(client, "_ocr_fn", None)
        if should_cancel is not None:
            client.should_cancel = should_cancel
        if ocr_fn is not None:
            client._ocr_fn = ocr_fn
        try:
            data = client.get_company(corpcode, corpname, raw=raw, prefetched=prefetched)
        finally:
            client.should_cancel = old_cancel
            client._ocr_fn = old_ocr
    if store is not None:
        try:
            store.set(key, data)
        except Exception:  # 缓存写失败不影响查询结果
            pass
    return data


def search_company(
    q: str | None = None,
    *,
    keyword: str | None = None,
    code: str | None = None,
    page: int = 1,
    page_size: int = 10,
) -> dict:
    """按企业名称关键字（q / keyword）或统一社会信用代码（code）搜索企业。

    返回：{"total": N, "rows": [...], "items": [...]}；rows 为平台原始行列表，items 为同一列表的别名。
    每行字段：corpcode（统一社会信用代码）、corpname、legal_rep（法定代表人）、city（城市）、
    address（地址）、registered_capital_wan（注册资本万元）、is_construction（是否建筑业企业）。
    """
    kw = (q or keyword or "").strip()
    code = (code or "").strip() or None
    if not kw and not code:
        raise ValueError("请提供企业名称关键字（q/keyword）或统一社会信用代码（code）")
    with _lock:
        res = _get_client().search(keyword=kw or None, code=code, page=page, page_size=page_size)
    if isinstance(res, dict) and "items" not in res and isinstance(res.get("rows"), list):
        res = {**res, "items": res["rows"]}
    return res


# 简写别名
search = search_company


def render_company_html(
    data: dict,
    template_dir: str | None = None,
    template_name: str = "company.html",
) -> str:
    """用 Jinja2 模板把 get_company() 返回的 dict 渲染成 HTML 字符串。

    模板查找顺序：template_dir（如传入）→ 环境变量 HN_TEMPLATE_DIR → 内置模板。
    模板可用变量见 TEMPLATE_GUIDE.md §2。
    """
    return _render_company_html(data, template_name=template_name, template_dir=template_dir)


def render_company_page(
    corpcode: str,
    corpname: str | None = None,
    *,
    refresh: bool = False,
    template_dir: str | None = None,
    template_name: str = "company.html",
    cache: bool = True,
    cache_path: str | None = None,
) -> str:
    """一步到位：查询企业信息并用模板渲染为完整 HTML 页面字符串。"""
    data = get_company(corpcode, corpname=corpname, refresh=refresh, cache=cache, cache_path=cache_path)
    return render_company_html(data, template_dir=template_dir, template_name=template_name)


def clear_cache(corpcode: str | None = None, cache_path: str | None = None) -> int:
    """清除缓存。传 corpcode 只删该企业；不传清空全部。返回删除条数（单条时 1 或 0，全清返回 -1）。"""
    store = _get_cache(cache_path)
    if corpcode:
        store.delete(f"company:{corpcode.strip()}")
        return 1
    store.clear_all()
    return -1