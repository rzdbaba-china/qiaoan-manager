# -*- coding: utf-8 -*-
"""企查查（qcc.com）适配器。"""
from __future__ import annotations

import re

from .base import BaseAdapter


class QccAdapter(BaseAdapter):
    name = "qcc"
    search_url_tpl = "https://www.qcc.com/web/search?key={code}"
    # 详情页形如 https://www.qcc.com/firm/<32位十六进制>.html
    detail_re = re.compile(r"qcc\.com/firm/([0-9a-fA-F]{32})\.html")
    hotlines = ["4009282212"]

    def detail_url(self, detail_href: str) -> str:
        m = self.detail_re.search(detail_href)
        if m:
            return f"https://www.qcc.com/firm/{m.group(1).lower()}.html"
        return detail_href