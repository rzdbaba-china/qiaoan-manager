# -*- coding: utf-8 -*-
"""页面风控 / 登录态检测。"""
from __future__ import annotations

from typing import Optional, Tuple

# URL 中出现即视为跳到登录页
LOGIN_URL_TOKENS = ("/weblogin", "/mlogin", "/login", "/signin", "/passport")

# 页面标题（登录页特征）
LOGIN_TITLE_TOKENS = ("会员登录", "用户登录", "登录 - 企查查", "登录 - 天眼查", "登录页")

# 验证码 / 滑块（风控）
CAPTCHA_TOKENS = (
    "请拖动滑块",
    "拖动滑块完成拼图",
    "请在下图依次点击",
    "看不清可刷新",
    "点击按钮开始验证",
    "完成拼图",
    "请完成安全验证",
    "请完成验证",
    "向右滑动",
    "滑动验证",
    "人机验证",
)

# 访问频率限制 / IP 封禁提示
BLOCK_TOKENS = (
    "访问过于频繁",
    "请求过于频繁",
    "操作过于频繁",
    "操作频繁",
    "访问频繁",
    "请求异常",
    "请稍后再试",
    "访问受限",
    "IP受限",
    "您的IP",
    "账号存在风险",
    "异常访问",
    "系统繁忙，请稍后",
    "当前访问人数过多",
    "访问被拒绝",
)


def inspect_page(url: str, title: str, text: str) -> Optional[Tuple[str, str]]:
    """检查页面状态。

    返回 None 表示正常；否则返回 (kind, reason)，kind ∈ {"login", "captcha", "blocked"}。
    """
    u = (url or "").lower()
    t = title or ""
    x = text or ""

    for tok in LOGIN_URL_TOKENS:
        if tok in u:
            return "login", f"页面跳转到登录地址：{url}"
    for tok in LOGIN_TITLE_TOKENS:
        if tok in t:
            return "login", f"页面标题为登录页：{title}"

    for tok in CAPTCHA_TOKENS:
        if tok in x:
            return "captcha", f"出现验证码：{tok}"
    for tok in BLOCK_TOKENS:
        if tok in x:
            return "blocked", f"页面提示：{tok}"
    return None