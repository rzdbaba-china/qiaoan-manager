# -*- coding: utf-8 -*-
"""HTML 模板渲染（Jinja2）。

模板查找顺序：
1. 调用时显式传入的 template_dir；
2. 环境变量 HN_TEMPLATE_DIR（可指向自定义模板目录覆盖内置模板）；
3. 内置目录 hnjz_company/templates。

因此替换页面模板不需要改代码：把自定义的 company.html 放进任意目录，
调用 render_company_html(data, template_dir=...) 或设置 HN_TEMPLATE_DIR 即可。
"""
from __future__ import annotations

import os
from pathlib import Path

from jinja2 import ChoiceLoader, Environment, FileSystemLoader, select_autoescape

DEFAULT_TEMPLATE_DIR = str(Path(__file__).resolve().parent / "templates")
DEFAULT_TEMPLATE_NAME = "company.html"

# 「其他栏目」的展示顺序
MODULE_NAMES = [
    "在建项目", "工程业绩", "注册人员", "职称人员", "特种工人",
    "技术工人", "良好信息", "不良信息", "黑名单记录",
]


def _build_env(template_dir: str | None = None) -> Environment:
    dirs: list[str] = []
    if template_dir:
        dirs.append(template_dir)
    env_dir = os.getenv("HN_TEMPLATE_DIR")
    if env_dir and env_dir not in dirs:
        dirs.append(env_dir)
    if DEFAULT_TEMPLATE_DIR not in dirs:
        dirs.append(DEFAULT_TEMPLATE_DIR)
    return Environment(
        loader=ChoiceLoader([FileSystemLoader(d) for d in dirs]),
        autoescape=select_autoescape(["html", "xml"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )


def build_view(data: dict) -> dict:
    """把接口 JSON 整理成模板直接可用的变量（字段契约见 TEMPLATE_GUIDE.md）。"""
    basic = data.get("basic") or {}
    quals = data.get("qualifications") or {}
    persons = data.get("persons") or {}
    summary = data.get("summary") or {}
    archives = data.get("archives") or []
    certs = quals.get("certs") or []
    by_level = quals.get("by_level") or {}
    three = persons.get("three_types") or []

    modules = [(name, int(summary.get(name, 0) or 0)) for name in MODULE_NAMES]
    abnormal = int(quals.get("abnormal_count", 0) or 0)
    reg_count = int(summary.get("注册人员", 0) or 0)
    warn_modules = {"注册人员"} if (reg_count == 0 and abnormal > 0) else set()

    archived_certs = {a.get("cert_no") for a in archives}
    no_archive_certs = [c.get("cert_no") for c in certs if c.get("cert_no") not in archived_certs]

    return {
        "data": data,
        "basic": basic,
        "quals": quals,
        "summary": summary,
        "certs": certs,
        "three": three,
        "archives": archives,
        "modules": modules,
        "warn_modules": warn_modules,
        "no_archive_certs": no_archive_certs,
        "cats": list((quals.get("by_category") or {}).items()),
        "lv1": int(by_level.get("壹级", 0) or 0),
        "lv2": int(by_level.get("贰级", 0) or 0),
        "lvn": int(by_level.get("不分等级", 0) or 0),
        "fetched_at": data.get("fetched_at"),
        "source_url": data.get("source"),
        "warnings": data.get("warnings") or {},
    }


def render_company_html(data: dict, template_name: str = DEFAULT_TEMPLATE_NAME, template_dir: str | None = None) -> str:
    env = _build_env(template_dir)
    tpl = env.get_template(template_name)
    return tpl.render(**build_view(data))