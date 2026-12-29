# -*- coding: utf-8 -*-
"""命令行入口（也可被其它程序当作脚本调用）。

用法：
    python -m hnjz_company 91411425MAD96RYW39                 # JSON 打印到 stdout
    python -m hnjz_company 91411425MAD96RYW39 --out a.json    # JSON 写入文件
    python -m hnjz_company 91411425MAD96RYW39 --html a.html   # 渲染 HTML 写入文件
    python -m hnjz_company 91411425MAD96RYW39 --html          # 渲染 HTML 打印到 stdout
    python -m hnjz_company --search 河南盛世安宏                # 搜索企业
    python -m hnjz_company 91411425MAD96RYW39 --refresh       # 忽略缓存重新抓取
"""
from __future__ import annotations

import argparse
import json
import sys

from . import get_company, render_company_html, search_company


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

    p = argparse.ArgumentParser(prog="hnjz_company", description="河南省建筑市场监管公共服务平台企业信息查询模块")
    p.add_argument("corpcode", nargs="?", help="统一社会信用代码，如 91411425MAD96RYW39")
    p.add_argument("-s", "--search", metavar="KEYWORD", help="按企业名称关键字或信用代码搜索")
    p.add_argument("-o", "--out", metavar="FILE", help="JSON 输出到文件（默认打印到 stdout）")
    p.add_argument("--html", metavar="FILE", nargs="?", const="-", help="用模板渲染 HTML（缺省输出到 stdout）")
    p.add_argument("--template-dir", metavar="DIR", help="自定义模板目录（含 company.html）")
    p.add_argument("--refresh", action="store_true", help="忽略缓存重新抓取")
    p.add_argument("--raw", action="store_true", help="附带原始返回（不读写缓存）")
    p.add_argument("--no-cache", action="store_true", help="不读不写缓存")
    args = p.parse_args(argv)

    if args.search:
        res = search_company(args.search)
        text = json.dumps(res, ensure_ascii=False, indent=2)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                f.write(text)
            print(f"已写入 {args.out}（{res.get('total', 0)} 条）", file=sys.stderr)
        else:
            print(text)
        return 0

    if not args.corpcode:
        p.print_help()
        return 2

    data = get_company(
        args.corpcode,
        raw=args.raw,
        refresh=args.refresh,
        cache=not args.no_cache,
    )

    if args.html is not None:
        html = render_company_html(data, template_dir=args.template_dir)
        if args.html == "-":
            sys.stdout.write(html)
        else:
            with open(args.html, "w", encoding="utf-8") as f:
                f.write(html)
            print(f"已渲染 HTML：{args.html}", file=sys.stderr)
        return 0

    text = json.dumps(data, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"已写入 {args.out}", file=sys.stderr)
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())