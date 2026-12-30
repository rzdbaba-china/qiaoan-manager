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
# 企查查非 VIP 只露出号段：电话：131 更多 3（或带“查看/登录/星号”等掩码）
_MASKED_PHONE_RE = re.compile(r"电话\s*[：:]\s*\d{2,4}\s*(?:更多|查看|登录|\*|\u2026|\.{3})")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")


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

    # 3) 企查查非 VIP 会把电话显示成“131 更多 3”。部分企业邮箱本地部就是手机号
    #    （如 13103608809@163.com），仅在电话确实被掩码且没抓到号码时兜底，且必须
    #    是合法 11 位手机号，避免把普通邮箱/QQ 号误当电话。
    if not out and _MASKED_PHONE_RE.search(main):
        for m in _EMAIL_RE.finditer(main[:8000]):
            local = m.group(0).split("@", 1)[0]
            if re.fullmatch(r"1[3-9]\d{9}", local):
                _add_phone(out, seen, local, hot)

    return out


_BIZ_STATUS_LABEL_RE = re.compile(
    r"(?:登记状态|经营状态|企业状态|公司状态|主体状态|营业状态)\s*[：:|｜]?\s*"
    r"(注销|已注销|吊销[，,\s]*(?:未|已)?注销|吊销|撤销|停业|歇业|迁出|存续|在业|开业)"
)
_BIZ_STATUS_JSON_RE = re.compile(
    r'"(?:regStatus|reg_status|businessStatus|business_status|companyStatus|company_status|operStatus|status)"\s*:\s*"([^"]{1,20})"'
)


def detect_business_status(text: str, html: Optional[str] = None) -> str:
    """从企业详情页识别工商登记状态；重点识别「注销」。

    返回标准化状态字符串（如「已注销」「吊销」「存续」），无法判断返回空串。
    """
    main = _cut_footer(_clean(text))
    # 1) 可见文本中的「登记状态 / 经营状态：xxx」
    m = _BIZ_STATUS_LABEL_RE.search(main[:6000])
    if m:
        raw = m.group(1).strip()
        return _norm_biz_status(raw)
    # 2) HTML / JSON 字段里的状态
    if html:
        for m in _BIZ_STATUS_JSON_RE.finditer(html[:400000]):
            st = _norm_biz_status(m.group(1))
            if st:
                return st
        # 3) 详情页头部状态标签（company-status / status-text / tag 等）包含注销
        hm = re.search(
            r"<[^>]+(?:class|data-status)=[\"'][^\"']*(?:status|state|tag|label)[^\"']*[\"'][^>]*>[^<]{0,30}(?:已注销|注销)[^<]{0,20}<",
            html[:200000], re.I,
        )
        if hm:
            return "已注销"
    # 4) 文本头部兜底：企业标题附近出现「已注销 / 注销」
    head = main[:1500]
    if re.search(r"(?<!未)已注销|(?<!未)注销(?!登记|备案)", head):
        return "已注销"
    if "吊销" in head:
        return "吊销"
    return ""


def _norm_biz_status(raw: str) -> str:
    s = _clean(raw or "")
    if not s:
        return ""
    if "注销" in s and "未注销" not in s:
        return "已注销"
    if "吊销" in s:
        return "吊销"
    if "撤销" in s:
        return "撤销"
    if "停业" in s or "歇业" in s:
        return "停业"
    if "迁出" in s:
        return "迁出"
    if "存续" in s or "在业" in s or "开业" in s or "在营" in s:
        return "存续"
    return ""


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