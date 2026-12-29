# -*- coding: utf-8 -*-
"""统一社会信用代码（GB 32100-2015）规范化与校验。"""
from __future__ import annotations

from .errors import InvalidCreditCode

# 31 个字符（去掉了 I、O、Z、S、V，避免与数字混淆）
_CHARS = "0123456789ABCDEFGHJKLMNPQRTUWXY"
_WEIGHTS = (1, 3, 9, 27, 19, 26, 16, 17, 20, 29, 25, 13, 8, 24, 10, 30, 28)
_CHAR_INDEX = {c: i for i, c in enumerate(_CHARS)}
_WEIGHT_SUM = sum(_WEIGHTS)


def normalize(code: str) -> str:
    """去空格、连字符，转大写。"""
    if code is None:
        return ""
    s = str(code)
    for ch in (" ", "\t", "\n", "\r", "\u3000", "-", "—", "–", "_"):
        s = s.replace(ch, "")
    return s.upper()


def is_valid(code: str) -> bool:
    s = normalize(code)
    if len(s) != 18:
        return False
    body, check = s[:17], s[17]
    if any(c not in _CHAR_INDEX for c in body) or check not in _CHAR_INDEX:
        return False
    total = sum(_CHAR_INDEX[c] * w for c, w in zip(body, _WEIGHTS))
    expect = (31 - total % 31) % 31
    return _CHAR_INDEX[check] == expect


def validate(code: str) -> str:
    """校验并返回规范化后的代码；不合法抛出 InvalidCreditCode。"""
    s = normalize(code)
    if len(s) != 18:
        raise InvalidCreditCode(f"统一社会信用代码应为 18 位，当前为 {len(s)} 位：{code!r}")
    bad = [c for c in s if c not in _CHAR_INDEX]
    if bad:
        raise InvalidCreditCode(f"统一社会信用代码含非法字符 {''.join(bad)!r}：{code!r}")
    if not is_valid(s):
        raise InvalidCreditCode(f"统一社会信用代码校验位不正确：{code!r}")
    return s