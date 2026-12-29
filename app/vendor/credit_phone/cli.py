# -*- coding: utf-8 -*-
"""命令行入口：python -m credit_phone <lookup|login|export-cookies|status>"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

from . import __version__, lookup
from .auth import export_cookies, login as do_login
from .browser import _find_browser
from .config import find_config_path, load_config
from .errors import InvalidCreditCode


def _digits(s: str) -> str:
    return "".join(ch for ch in s if ch.isdigit())


def _phone_sources(r) -> dict:
    m = {}
    for s, sr in r.sources.items():
        for p in sr.phones:
            m.setdefault(_digits(p), s)
    return m


def _cmd_lookup(args) -> int:
    srcs = [s.strip() for s in args.source.split(",") if s.strip()] if args.source else None
    for code in args.codes:
        try:
            r = lookup(code, sources=srcs, use_cache=not args.no_cache, refresh=args.refresh)
        except InvalidCreditCode as e:
            print(f"[无效代码] {code}: {e}")
            continue
        if args.json:
            print(json.dumps(r.to_dict(), ensure_ascii=False, indent=2))
            continue
        src_map = _phone_sources(r)
        print("=" * 56)
        print(f"统一社会信用代码：{r.credit_code}")
        print(f"公司名称：{r.name or '（未获取）'}")
        if r.phones:
            for p in r.phones:
                print(f"电话：{p}    [来源：{src_map.get(_digits(p), '?')}]")
        else:
            print("电话：（未查到）")
        print(f"耗时：{r.elapsed_ms / 1000:.1f} 秒{'（缓存命中）' if r.from_cache else ''}")
        for s, sr in r.sources.items():
            if sr.error:
                print(f"  ! {s}: {sr.error}")
        if r.login_required_sources:
            print("!" * 60)
            print(f"⚠ 账号登录态已失效的数据源：{', '.join(r.login_required_sources)}")
            for s in r.login_required_sources:
                print(f"  - {r.sources[s].error}")
            print("!" * 60)
    return 0


def _cmd_check_login(args) -> int:
    from . import check_login
    srcs = [s.strip() for s in args.source.split(",") if s.strip()] if args.source else None
    res = check_login(srcs)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        for s, v in res.items():
            valid = v.get("valid")
            if valid is True:
                flag = "✅ 登录态正常"
            elif valid is False:
                flag = "❌ 账号已失效"
            else:
                flag = "⚠ 暂无法判断"
            print(f"[{s}] {flag} - {v.get('message', '')}")
            if valid is False:
                print(f"      处理：{v.get('message', '')}")
    bad = [s for s, v in res.items() if v.get("valid") is False]
    return 2 if bad else 0


def _cmd_login(args) -> int:
    srcs = ["qcc", "tyc"] if args.source == "all" else [args.source]
    # Linux/Docker 无桌面时自动用二维码图片模式；也可用 --qr 强制
    qr = bool(args.qr) or (not sys.platform.startswith("win") and not os.environ.get("DISPLAY"))
    all_ok = True
    for s in srcs:
        qr_out = None
        if qr:
            if args.qr_out and len(srcs) == 1:
                qr_out = args.qr_out
            else:
                qr_out = str(load_config().data_dir / f"{s}_login.png")
        ok = do_login(s, timeout=args.timeout, qr_out=qr_out, qr_refresh=args.qr_refresh)
        all_ok = all_ok and ok
    if all_ok:
        print("登录完成。Docker 部署提示：天眼查可用 export-cookies 导入登录态；企查查请在容器内执行 login qcc --qr 扫码。")
    return 0 if all_ok else 1


def _cmd_export(args) -> int:
    srcs = ["qcc", "tyc"] if args.source == "all" else [s.strip() for s in args.source.split(",") if s.strip()]
    out, counts, warnings = export_cookies(srcs, out_path=args.out)
    print(f"已导出 Cookie 文件：{out}")
    for s in srcs:
        print(f"  {s}: {counts.get(s, 0)} 条")
    for w in warnings:
        print(f"  ! {w}")
    if warnings:
        print("存在警告：请先在能打开浏览器的本机执行 login 后再导出。")
        return 1
    return 0


def _cmd_status(args) -> int:
    cfg = load_config()
    from . import get_engine
    eng = get_engine()
    print(f"credit_phone v{__version__}")
    print(f"配置文件：{find_config_path()}")
    print(f"数据目录：{cfg.data_dir}")
    bpath = _find_browser(cfg) or "（未找到浏览器！）"
    print(f"浏览器：{bpath}")
    print(f"headless：{cfg.get('browser.headless')}  代理：{cfg.get('proxy.enabled')}")
    cache_stats = eng.cache.stats() if eng.cache else {"enabled": False}
    print(f"缓存：{json.dumps(cache_stats, ensure_ascii=False)}")
    snap = eng.throttle.snapshot()
    print(f"节流状态：{json.dumps(snap, ensure_ascii=False)}")
    ck = eng.session.cookies_path() if eng.session else cfg.resolve_data_path(cfg.get("auth.cookies_file", "auth_cookies.json"))
    try:
        data = json.loads(ck.read_text(encoding="utf-8")) if ck.exists() else []
        print(f"Cookie 文件：{'存在' if ck.exists() else '未导出'}（{len(data)} 条） {ck}")
    except Exception as e:
        print(f"Cookie 文件：读取失败 {ck} ({e})")
    print(f"登录态目录（profile）：{cfg.resolve_data_path(cfg.get('browser.profile_dir', 'browser_profile'))}")
    # 账号失效状态
    st = eng.auth_status()
    print("登录态状态（最近记录）：")
    if not st:
        print("  （暂无记录，可运行：python -m credit_phone check-login 主动检查）")
    for s in ("qcc", "tyc"):
        e = st.get(s)
        if not e:
            print(f"  {s}: 未知（尚未检查）")
            continue
        ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(e.get("checked_at") or 0)))
        if e.get("valid") is True:
            print(f"  {s}: ✅ 正常（{ts}）")
        elif e.get("valid") is False:
            print(f"  {s}: ❌ 账号登录态已失效（{ts}）")
            print(f"      {e.get('message', '')}")
        else:
            print(f"  {s}: ⚠ 未知（{ts}）{e.get('message', '')}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="credit_phone", description="按统一社会信用代码查询公司电话（企查查 + 天眼查）")
    p.add_argument("--version", action="version", version=f"credit_phone {__version__}")
    sub = p.add_subparsers(dest="cmd")

    pl = sub.add_parser("lookup", help="按统一社会信用代码查询公司电话")
    pl.add_argument("codes", nargs="+", help="一个或多个 18 位统一社会信用代码")
    pl.add_argument("--source", default="", help="数据源顺序，逗号分隔：qcc,tyc（默认读配置）")
    pl.add_argument("--refresh", action="store_true", help="忽略缓存强制刷新")
    pl.add_argument("--no-cache", action="store_true", help="本次不读也不写缓存")
    pl.add_argument("--json", action="store_true", help="输出 JSON")
    pl.set_defaults(func=_cmd_lookup)

    pg = sub.add_parser("login", help="扫码登录并保存登录态（本机弹窗；Docker/无桌面自动用二维码图片模式）")
    pg.add_argument("source", choices=["qcc", "tyc", "all"], help="要登录的数据源")
    pg.add_argument("--timeout", type=int, default=300, help="等待登录秒数，默认 300")
    pg.add_argument("--qr", action="store_true", help="无头模式运行，把登录二维码截图写到 data/<source>_login.png 供手机扫")
    pg.add_argument("--qr-out", default="", help="二维码截图输出路径（配合 --qr，仅单个数据源时生效）")
    pg.add_argument("--qr-refresh", type=float, default=None,
                    help="二维码图片更新间隔秒数（默认读 config.json 的 auth.qr_refresh_seconds=15，最小 3）")
    pg.set_defaults(func=_cmd_login)

    pe = sub.add_parser("export-cookies", help="导出登录 Cookie 文件，供 Docker 容器导入登录态")
    pe.add_argument("--source", default="all", help="qcc / tyc / qcc,tyc（默认 all）")
    pe.add_argument("--out", default="", help="输出文件路径（默认 data/auth_cookies.json）")
    pe.set_defaults(func=_cmd_export)

    pc = sub.add_parser("check-login", help="主动检查各数据源登录态是否有效（失效时触发提示/回调/Webhook）")
    pc.add_argument("--source", default="", help="qcc / tyc / qcc,tyc（默认读配置）")
    pc.add_argument("--json", action="store_true", help="输出 JSON")
    pc.set_defaults(func=_cmd_check_login)

    ps = sub.add_parser("status", help="查看配置、缓存、节流/冷却状态、Cookie 文件状态")
    ps.set_defaults(func=_cmd_status)
    return p


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    return int(args.func(args) or 0)