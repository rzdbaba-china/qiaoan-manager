# -*- coding: utf-8 -*-
"""天眼查（tianyancha.com）适配器。"""
from __future__ import annotations

import re

from .base import BaseAdapter


class TycAdapter(BaseAdapter):
    name = "tyc"
    search_url_tpl = "https://www.tianyancha.com/search?key={code}"
    # 详情页形如 https://www.tianyancha.com/company/<数字ID>
    detail_re = re.compile(r"tianyancha\.com/company/(\d+)")
    hotlines = ["4006080000"]

    def detail_url(self, detail_href: str) -> str:
        m = self.detail_re.search(detail_href)
        if m:
            return f"https://www.tianyancha.com/company/{m.group(1)}"
        return detail_href