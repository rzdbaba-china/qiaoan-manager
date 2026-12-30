#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""发布前自动检查：Python 编译 + Jinja 模板解析 + JS 语法 + 核心单元测试。

用法：python release_check.py
deploy.py 在打包部署前会自动执行；也可单独运行用于本地回归。
"""
from __future__ import annotations

import compileall
import os
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP = ROOT / "app"


def _fail(msg: str) -> None:
    print("[FAIL] " + msg)
    raise SystemExit(1)


def check_python() -> None:
    if not compileall.compile_dir(str(APP), quiet=1, force=True):
        _fail("app/ 下存在 Python 语法错误")
    for fp in ("main.py", "release_check.py"):
        p = ROOT / fp
        if p.exists():
            try:
                py_compile.compile(str(p), doraise=True)
            except Exception as exc:
                _fail("%s 编译失败：%s" % (fp, exc))
    print("[OK] Python 编译检查")


def check_app_import() -> None:
    """确认 FastAPI 入口和所有路由模块可以正常导入（路由拆分后防止漏 import）。"""
    tmp = tempfile.mkdtemp(prefix="qa_import_")
    env = dict(os.environ)
    env["QA_DATA_DIR"] = tmp
    try:
        r = subprocess.run([sys.executable, "-c", "import app.main"],
                           cwd=str(ROOT), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            _fail("应用入口导入失败：\n%s" % (r.stderr or r.stdout)[-1500:])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("[OK] 应用入口与路由模块导入")


def check_templates() -> None:
    try:
        from jinja2 import Environment, FileSystemLoader
    except Exception as exc:  # noqa: BLE001
        _fail("缺少 jinja2：%s" % exc)
    env = Environment(loader=FileSystemLoader(str(APP / "templates")))
    for p in sorted((APP / "templates").rglob("*.html")):
        rel = p.relative_to(APP / "templates").as_posix()
        try:
            env.parse(p.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            _fail("模板语法错误 %s：%s" % (rel, exc))
    print("[OK] Jinja 模板解析")


def check_js() -> None:
    node = shutil.which("node")
    if not node:
        print("[SKIP] 未找到 node，跳过 JS 语法检查（网页端仍会正常构建部署）")
        return
    for p in sorted((APP / "static").glob("*.js")):
        r = subprocess.run([node, "--check", str(p)], capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            _fail("JS 语法错误 %s：\n%s" % (p.name, (r.stderr or r.stdout)[-1500:]))
    for p in sorted((APP / "templates").rglob("*.html")):
        text = p.read_text(encoding="utf-8")
        for i, block in enumerate(re.findall(r"<script>(.*?)</script>", text, re.S)):
            if not block.strip():
                continue
            # 把 Jinja 表达式替换成语法合法的 JS 占位，仅用于语法检查
            code = re.sub(r"\{\{.*?\}\}", "false", block, flags=re.S)
            code = re.sub(r"\{%.*?%\}", "", code, flags=re.S)
            fd, tmp = tempfile.mkstemp(suffix=".js", prefix="qa_tpl_")
            os.close(fd)
            try:
                Path(tmp).write_text(code, encoding="utf-8")
                r = subprocess.run([node, "--check", tmp], capture_output=True, text=True, encoding="utf-8", errors="replace")
                if r.returncode != 0:
                    _fail("内联脚本语法错误 %s#script%d：\n%s" % (
                        p.relative_to(APP / "templates").as_posix(), i + 1, (r.stderr or r.stdout)[-1500:]))
            finally:
                try:
                    os.unlink(tmp)
                except Exception:
                    pass
    print("[OK] JS 语法检查（static + 模板内联脚本）")


def run_tests() -> None:
    env = dict(os.environ)
    # 测试内部会自行创建临时 QA_DATA_DIR；这里避免误用真实 data/ 目录
    env.pop("QA_DATA_DIR", None)
    r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
                       cwd=str(ROOT), env=env)
    if r.returncode != 0:
        _fail("核心单元测试未通过")
    print("[OK] 核心单元测试")


def main() -> None:
    check_python()
    check_app_import()
    check_templates()
    check_js()
    run_tests()
    print("全项发布检查通过")


if __name__ == "__main__":
    main()