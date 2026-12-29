# -*- coding: utf-8 -*-
"""从页面文本 / HTML 中抽取公司名称与电话。

不依赖易变的 CSS 类名：以页面可见文本中「电话」标签后的内容为主，HTML 里的 JSON 字段为辅助。
"""
from __future__ import annotations

import html as _html
import re
from typing import Iterable, List, Optional, Set

# 400 电话 / 带区号固话（可带分机）/ 手机号
PHONE_RE = re.compile(
    r"(?<!\d)(?:"
    r"400[-\s]?\d{3}[-\s]?\d{4}"
    r"|0\d{2,3}[-\s]?\d{7,8}(?:[-\s]?\d{1,6})?"
    r"|1[3-9]\d{9}"
    r")(?!\d)"
)

PHONE_LABEL_RE = re.compile(r"(?:企业|联系|联系|公司)?电话(?:号码)?")
# 电话标签后若先遇到这些词，说明该标签无值，避免误抓后面的其它数字
_STOP_WORDS = ("邮箱", "网址", "官网", "地址", "更多", "登录", "查看", "暂无", "登记状态", "法定代表人")
_FOOTER_MARKERS = ("关于企查查", "关于天眼查", "违法和不良信息举报", "©2014", "©2025", "©2026", "版权所有")

# 平台自身页脚客服电话，必须排除
DEFAULT_HOTLINES: Set[str] = {"4009282212", "4006080000", "4006080001"}

_JSON_PHONE_RE = re.compile(
    r'"(?:phone|phoneList|phoneNumber|phone_list|tel|telephone|contactPhone)"\s*:\s*'
    r'(\[[^\[\]]{0,300}\]|"[^"]{0,100}")'
)


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s or "")


def _clean(s: str) -> str:
    s = _html.unescape(s or "")
    s = s.replace("\u00a0", " ").replace("\u3000", " ")
    s = re.sub(r"[\r\t]", " ", s)
    return s.strip()


def _cut_footer(text: str) -> str:
    cut = len(text)
    for marker in _FOOTER_MARKERS:
        i = text.find(marker)
        if i != -1:
            cut = min(cut, i)
    return text[:cut]


def _add_phone(out: List[str], seen: Set[str], raw: str, hotlines: Set[str]) -> None:
    p = re.sub(r"\s+", "", raw or "").strip("-,/，。;；")
    if not p:
        return
    # 去掉分机号后再判断是否热线的场景无需处理，直接按数字判断
    d = _digits(p)
    if len(d) < 7:
        return
    if d in hotlines or p in hotlines:
        return
    if d in seen:
        return
    seen.add(d)
    out.append(p)


def extract_phones(text: str, html: Optional[str] = None, hotlines: Optional[Iterable[str]] = None) -> List[str]:
    """从页面可见文本（以及可选 HTML）中提取电话列表。"""
    hot = set(DEFAULT_HOTLINES)
    if hotlines:
        hot.update(_digits(h) if _digits(h) else str(h) for h in hotlines)
    # 同时保留带横线形式
    hot |= {h for h in hotlines or []}

    main = _cut_footer(_clean(text))
    out: List[str] = []
    seen: Set[str] = set()

    # 1) 「电话」标签后取窗口，窗口内第一个电话号码
    n = len(main)
    for m in PHONE_LABEL_RE.finditer(main):
        start = m.end()
        window = main[start: start + 60]
        # 遇到终止词就截断
        stops = [window.find(w) for w in _STOP_WORDS]
        stops = [x for x in stops if x != -1]
        if stops:
            window = window[: min(stops)]
        # 跳过冒号/空白/换行
        window = re.sub(r"^[\s:：\-—|/]*", "", window)
        pm = PHONE_RE.search(window)
        if pm:
            # 只接受离标签较近的电话（冒号/换行后一般立刻是号码）
            if pm.start() <= 18:
                _add_phone(out, seen, pm.group(0), hot)

    # 2) HTML 里的 JSON 字段兜底（例如 "phone":"0371-12345678"）
    if html:
        for m in _JSON_PHONE_RE.finditer(html):
            val = _html.unescape(m.group(1))
            for pm in PHONE_RE.finditer(val):
                _add_phone(out, seen, pm.group(0), hot)

    return out


def extract_name(title: str, text: Optional[str] = None) -> Optional[str]:
    """从页面标题提取公司名。

    典型标题：
      企查查：深圳市腾讯计算机系统有限公司 - 企查查
      天眼查：深圳市腾讯计算机系统有限公司_腾讯-企业工商信息-官方资质认证
    """
    t = _clean(title or "")
    if t:
        for sep in ("_", "｜", "|"):
            if sep in t:
                t = t.split(sep)[0].strip()
        t = re.split(r"\s+[-–—]\s+", t)[0].strip()
        t = re.sub(r"-(?:企业工商信息|工商信息|工商|官网|电话|简介|资质|企查查|天眼查).*$", "", t).strip()
        if t and not any(x in t for x in ("企查查", "天眼查", "商业查询", "企业信用信息查询", "登录")):
            return t
    if text:
        m = re.search(r"企业名称[：:]\s*([^\s|]{2,60})", text)
        if m:
            return m.group(1).strip()
    return None