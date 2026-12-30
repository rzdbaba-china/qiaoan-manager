# -*- coding: utf-8 -*-
"""配置加载：config.json + 内置默认值（用户配置优先，缺项用默认值补齐）。"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any, Dict

PACKAGE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_DIR.parent

DEFAULTS: Dict[str, Any] = {
    # 数据目录（相对路径按 config.json 所在目录解析）：缓存、登录态浏览器配置、限速状态、日志都在这里
    "data_dir": "./data",
    # 数据源查询顺序：先企查查，后天眼查；查到电话即停止（少查一次 = 少一次被封风险）
    "sources": ["qcc", "tyc"],
    "stop_on_first_phone": True,
    # 双源负载均衡：按公司轮流选主源，主源查到电话即停；主源无结果/出错自动切另一家。
    # 某源连续失败时按指数冷却跳过，避免每次都在坏源上重试拖慢整批任务。
    "load_balance": {
        "enabled": True,
        "fail_cooldown": 300,      # 首次失败冷却（秒），之后 600/1200/... 封顶 max_cooldown
        "max_cooldown": 3600,
        "login_cooldown": 1800,    # 登录态失效冷却（秒），需人工重新扫码
    },
    "cache": {
        "enabled": True,
        "empty_enabled": True,     # 是否缓存「未查到电话/查无此企业」的空结果；关闭后不读写空缓存
        "ttl_success_days": 30,   # 查到电话/企业信息的缓存天数
        "ttl_empty_days": 3,      # 查无此企业/无电话的缓存天数（<=0 也视为关闭空结果缓存）
    },
    "browser": {
        # 真实浏览器路径；留空则自动探测（Windows 找 Edge/Chrome，Linux/Docker 找 chromium/chrome）
        "browser_path": "",
        # 登录态配置目录（相对 data_dir 或绝对路径）：扫码登录一次后一直复用
        "profile_dir": "browser_profile",
        "offscreen": True,        # Windows 本地：浏览器窗口放到屏幕外，不打扰桌面
        "headless": False,        # 本地桌面不建议开；Docker 里无显示器，设为 true（或 env CREDIT_PHONE_HEADLESS=1）
        "page_timeout": 25,       # 单次页面加载超时（秒）
        "dwell_seconds": [1.2, 3.0],  # 页面打开后随机停留时间，模拟人工阅读
    },
    "auth": {
        # 登录 Cookie 导出文件（相对 data_dir）：本机扫码登录后 export-cookies 导出，
        # 挂载进 Docker 容器即可免扫码复用登录态
        "cookies_file": "auth_cookies.json",
        # Docker/--qr 二维码图片模式：重新截取登录页图片的间隔（秒）。间隔内图片不重写
        "qr_refresh_seconds": 15,
    },
    "proxy": {
        "enabled": False,
        # 例如 ["http://user:pass@1.2.3.4:8000", "socks5://1.2.3.4:1080"]
        "list": [],
    },
    "rate_limit": {
        # 以下均为“每加载一个页面”的节流参数（一次查询约加载 2 个页面：搜索页 + 详情页）
        "qcc": {
            "min_interval": 8,          # 两次页面请求之间的最小随机间隔（秒）
            "max_interval": 18,         # 最大随机间隔（秒）
            "long_pause_every": 20,     # 每请求 N 个页面后长休息一次
            "long_pause_range": [90, 240],   # 长休息时长范围（秒）
            "daily_limit": 300,         # 每日页面请求上限
        },
        "tyc": {
            "min_interval": 10,
            "max_interval": 22,
            "long_pause_every": 16,
            "long_pause_range": [120, 300],
            "daily_limit": 220,
        },
    },
    "retry": {
        "max_retries": 3,          # 触发风控/超时后的最大重试次数
        "backoff_base": 30,        # 首次退避秒数，之后指数翻倍
        "backoff_max": 600,        # 单次退避上限（秒）
        "block_cooldown": 1200,    # 重试用尽后，该数据源整体冷却时长（秒）
    },
    "logging": {
        "level": "INFO",
        "file": "logs/credit_phone.log",  # 相对 data_dir
    },
    "notify": {
        # 账号（登录态）失效提醒：留空则不推送 Webhook，仍会写日志 + auth_status.json + 触发回调
        # 支持企业微信/钉钉群机器人、飞书机器人，或任意接收 JSON POST 的地址
        "webhook_url": "",
        # 同一数据源失效后的通知冷却时间（分钟），避免重复轰炸
        "cooldown_minutes": 360,
    },
    "debug": {
        # 解析失败/疑似改版时把页面 HTML 存到 data/debug_dumps/，方便排查选择器
        "dump_on_error": False,
    },
}


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


class Config:
    """字典风格 + 点号路径访问的配置对象。"""

    def __init__(self, raw: Dict[str, Any], config_path: Path):
        self.raw = raw
        self.config_path = Path(config_path)

    def get(self, dotted: str, default: Any = None) -> Any:
        cur: Any = self.raw
        for part in dotted.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur

    def __getitem__(self, dotted: str) -> Any:
        sentinel = object()
        val = self.get(dotted, sentinel)
        if val is sentinel:
            raise KeyError(dotted)
        return val

    @property
    def base_dir(self) -> Path:
        return self.config_path.resolve().parent

    @property
    def data_dir(self) -> Path:
        d = Path(self.get("data_dir", "./data"))
        if not d.is_absolute():
            d = self.base_dir / d
        d.mkdir(parents=True, exist_ok=True)
        return d.resolve()

    def resolve_data_path(self, p: str) -> Path:
        path = Path(p)
        if not path.is_absolute():
            path = self.data_dir / path
        path.parent.mkdir(parents=True, exist_ok=True)
        return path.resolve()

    def resolve_base_path(self, p: str) -> Path:
        path = Path(p)
        if not path.is_absolute():
            path = self.base_dir / path
        return path.resolve()


def find_config_path(explicit: str | os.PathLike | None = None) -> Path:
    if explicit:
        return Path(explicit)
    env = os.environ.get("CREDIT_PHONE_CONFIG")
    if env:
        return Path(env)
    candidate = PROJECT_ROOT / "config.json"
    if candidate.exists():
        return candidate
    return candidate  # 不存在时 load_config 用默认值，路径仍指向项目根


def _apply_env_overrides(raw: Dict[str, Any]) -> Dict[str, Any]:
    """环境变量覆盖配置（Docker 部署时最方便，不用改 config.json）。"""
    out = copy.deepcopy(raw)

    def setp(dotted: str, value: Any) -> None:
        parts = dotted.split(".")
        cur = out
        for p in parts[:-1]:
            cur = cur.setdefault(p, {})
        cur[parts[-1]] = value

    if os.environ.get("CREDIT_PHONE_DATA_DIR"):
        setp("data_dir", os.environ["CREDIT_PHONE_DATA_DIR"])
    if os.environ.get("CREDIT_PHONE_BROWSER"):
        setp("browser.browser_path", os.environ["CREDIT_PHONE_BROWSER"])
    if os.environ.get("CREDIT_PHONE_HEADLESS"):
        setp("browser.headless", os.environ["CREDIT_PHONE_HEADLESS"].strip().lower() in ("1", "true", "yes", "on"))
    if os.environ.get("CREDIT_PHONE_OFFSCREEN"):
        setp("browser.offscreen", os.environ["CREDIT_PHONE_OFFSCREEN"].strip().lower() in ("1", "true", "yes", "on"))
    if os.environ.get("CREDIT_PHONE_COOKIES"):
        setp("auth.cookies_file", os.environ["CREDIT_PHONE_COOKIES"])
    if os.environ.get("CREDIT_PHONE_WEBHOOK"):
        setp("notify.webhook_url", os.environ["CREDIT_PHONE_WEBHOOK"])
    proxies = os.environ.get("CREDIT_PHONE_PROXY") or os.environ.get("CREDIT_PHONE_PROXIES")
    if proxies:
        plist = [p.strip() for p in proxies.split(",") if p.strip()]
        if plist:
            setp("proxy.enabled", True)
            setp("proxy.list", plist)
    return out


def load_config(path: str | os.PathLike | None = None) -> Config:
    cfg_path = find_config_path(path)
    user_raw: Dict[str, Any] = {}
    if cfg_path.exists():
        text = cfg_path.read_text(encoding="utf-8-sig")
        user_raw = json.loads(text) if text.strip() else {}
    merged = _deep_merge(DEFAULTS, user_raw)
    merged = _apply_env_overrides(merged)
    return Config(merged, cfg_path)