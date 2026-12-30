# -*- coding: utf-8 -*-
"""登录 / Cookie 导出。

本机（有桌面）：
    python -m credit_phone login qcc        # 弹窗扫码登录，登录态存进专用 profile
    python -m credit_phone export-cookies   # 把登录 Cookie 导出为 data/auth_cookies.json

Docker / 无桌面环境（二选一）：
    1) 容器内扫码（推荐，企查查登录态与设备/浏览器绑定，跨机拷 Cookie 不生效）：
       docker compose run --rm credit-phone login qcc --qr
       程序把登录二维码截图写到 /data/qcc_login.png（宿主机 ./data/qcc_login.png），
       用手机 App 扫码即可；登录态保存在 /data/browser_profile 卷里，之后查询直接复用。
    2) Cookie 导入（适用于天眼查；企查查会因设备绑定失效）：
       本机 login 后 export-cookies，把 data/auth_cookies.json 放进容器挂载的 data 目录。
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from .browser import BrowserSession, bring_window_to_front
from .config import load_config

log = logging.getLogger("credit_phone.auth")

SITE_HOME = {"qcc": "https://www.qcc.com/", "tyc": "https://www.tianyancha.com/"}
SITE_LOGIN = {"qcc": "https://www.qcc.com/weblogin", "tyc": "https://www.tianyancha.com/login"}
COOKIE_DOMAIN = {"qcc": "qcc.com", "tyc": "tianyancha.com"}


def _is_logged_in_url(source: str, url: str) -> bool:
    u = (url or "").lower()
    host_ok = COOKIE_DOMAIN[source] in u
    if not host_ok:
        return False
    if source == "qcc":
        return not any(tok in u for tok in ("/weblogin", "/mlogin", "/login", "/signin", "passport"))
    return "/login" not in u and "passport" not in u and "signin" not in u


def _drop_cookie_file_source(cfg, source: str) -> None:
    """交互登录成功后，把 auth_cookies.json 里该数据源的旧 Cookie 删掉，避免以后注入旧登录态把新会话顶掉。"""
    try:
        p = cfg.resolve_data_path(cfg.get("auth.cookies_file", "auth_cookies.json"))
        if not p.exists():
            return
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data = data.get("cookies", [])
        if not isinstance(data, list):
            return
        dom = COOKIE_DOMAIN[source]
        kept = [c for c in data if dom not in str(c.get("domain", ""))]
        if len(kept) == len(data):
            return
        if kept:
            p.write_text(json.dumps(kept, ensure_ascii=False, indent=1), encoding="utf-8")
        else:
            p.unlink()
    except Exception:
        log.exception("清理 auth_cookies.json 中 %s 的旧 Cookie 失败（忽略）", source)


def clear_profile_cookies(cfg, source: str) -> int:
    """删除专用浏览器 profile 中某个数据源的 Cookie（另一个数据源不受影响）。

    必须先关闭该 profile 的浏览器再调用，否则 Chromium 可能把内存里的 Cookie 写回磁盘。
    同时兼容旧版 Default/Cookies 与新版 Default/Network/Cookies 路径。
    """
    dom = COOKIE_DOMAIN.get(source)
    if not dom:
        return 0
    profile_dir = cfg.resolve_data_path(cfg.get("browser.profile_dir", "browser_profile"))
    candidates = [
        profile_dir / "Default" / "Cookies",
        profile_dir / "Default" / "Network" / "Cookies",
        profile_dir / "Network" / "Cookies",
    ]
    total = 0
    for p in candidates:
        if not p.exists():
            continue
        try:
            conn = sqlite3.connect(str(p), timeout=10)
            try:
                cur = conn.execute(
                    "DELETE FROM cookies WHERE host_key = ? OR host_key LIKE ?",
                    (dom, "%." + dom),
                )
                total += max(0, cur.rowcount or 0)
                conn.commit()
            finally:
                conn.close()
        except Exception:
            log.exception("清理 %s Cookie 数据库失败（%s）", source, p)
    return total


def _mark_login_ok(cfg, source: str) -> None:
    from . import notify

    notify.mark_valid(cfg, source)
    _drop_cookie_file_source(cfg, source)


def _crop_qr_image(src: str, dst: str, size: int = 600, quiet: int = 48) -> bool:
    """从整页截图中定位二维码，裁掉页面背景并放大为 600x600 纯二维码图。

    登录页整页截图里二维码只有约 180px，网页展示时还会被缩小，手机上很难扫。
    使用 OpenCV 在截图中自动识别二维码四个定位点（不依赖页面 DOM，页面改版也能用），
    裁剪后二值化并用最近邻放大，四周保留标准白色静区，扫描成功率更高。
    识别失败返回 False，调用方退回整页截图。
    """
    try:
        import cv2  # ddddocr 依赖 opencv-python-headless，容器内已安装
        import numpy as np
    except Exception as e:  # pragma: no cover
        log.warning("未安装 OpenCV，无法裁切放大二维码，退回整页截图：%s", e)
        return False
    try:
        data = np.fromfile(str(src), dtype=np.uint8)
        img = cv2.imdecode(data, cv2.IMREAD_COLOR)
        if img is None:
            return False
        detector = cv2.QRCodeDetector()
        ok, pts = detector.detect(img)
        if not ok or pts is None:
            return False
        pts = pts.reshape(-1, 2)
        x0, y0 = pts.min(axis=0)
        x1, y1 = pts.max(axis=0)
        pad = 6
        h_img, w_img = img.shape[:2]
        x0 = max(0, int(x0) - pad)
        y0 = max(0, int(y0) - pad)
        x1 = min(w_img, int(x1) + pad)
        y1 = min(h_img, int(y1) + pad)
        crop = img[y0:y1, x0:x1]
        if crop.size == 0:
            return False
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        side = max(64, size - 2 * quiet)
        big = cv2.resize(bw, (side, side), interpolation=cv2.INTER_NEAREST)
        canvas = np.full((size, size), 255, dtype=np.uint8)
        canvas[quiet:quiet + side, quiet:quiet + side] = big
        ok_enc, buf = cv2.imencode(".png", canvas)
        if not ok_enc:
            return False
        buf.tofile(str(dst))
        return True
    except Exception:
        log.exception("裁切放大二维码失败，退回整页截图")
        return False


def login(
    source: str,
    config_path=None,
    timeout: int = 300,
    printer=print,
    qr_out: Optional[str] = None,
    headless: Optional[bool] = None,
    qr_refresh: Optional[float] = None,
) -> bool:
    """扫码登录并保存登录态。

    - 默认：本机打开可见浏览器窗口，扫码/短信登录；
    - qr_out 指定路径（Docker/无桌面）：无头模式运行，先截全页，再用 OpenCV 自动识别并
      裁切出纯二维码，二值化放大到 600x600 写到该文件（识别失败则退回整页截图），
      用户从宿主机打开图片扫码；截图更新间隔由 auth.qr_refresh_seconds 控制（默认 15 秒，
      间隔内不重写图片，避免过于频繁地覆盖文件）。
    """
    if source not in SITE_LOGIN:
        raise ValueError(f"未知数据源：{source}")
    cfg = load_config(config_path)
    qr_mode = qr_out is not None
    if qr_mode and headless is None:
        headless = True
    session = BrowserSession(cfg, offscreen=False if not qr_mode else None, headless=headless)
    title = {"qcc": "企查查", "tyc": "天眼查"}[source]
    qr_path = Path(qr_out) if qr_out else None
    try:
        tab = session.start()
        tab.get(SITE_LOGIN[source], timeout=30)
        tab.wait(2)
        t0 = time.time()

        if qr_mode:
            qr_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = qr_path.with_name(qr_path.name + ".tmp.png")
            refresh = qr_refresh if qr_refresh is not None else float(cfg.get("auth.qr_refresh_seconds", 15) or 15)
            refresh = max(3.0, refresh)  # 下限 3 秒，防止配置成 0 把文件刷爆
            printer(
                f"【{title}】登录二维码图片保存到：{qr_path}（每 {refresh:g} 秒更新一次，"
                f"只更新图片不会作废页面上的二维码）\n"
                f"请打开该图片，用{title} App 扫码登录（{timeout} 秒内有效）..."
            )
            last_shot = 0.0
            ok = False
            while time.time() - t0 < timeout:
                now = time.time()
                if now - last_shot >= refresh:
                    try:
                        raw = tmp.with_name(tmp.name + ".raw.png")
                        tab.get_screenshot(path=str(raw))
                        if _crop_qr_image(str(raw), str(tmp)):
                            # 二维码裁切放大成功：页面只展示纯二维码大图，不再展示整页截图
                            os.replace(tmp, qr_path)
                        else:
                            os.replace(raw, qr_path)
                        try:
                            if raw.exists():
                                raw.unlink()
                        except Exception:
                            pass
                        last_shot = now
                    except Exception as e:
                        log.warning("保存登录二维码截图失败：%s", e)
                try:
                    cur = tab.url or ""
                except Exception:
                    break
                if _is_logged_in_url(source, cur):
                    ok = True
                    break
                time.sleep(0.8)
            if ok:
                tab.wait(3)
                _mark_login_ok(cfg, source)
                printer(f"【{title}】登录成功，登录态已保存到专用浏览器配置目录（以后无需再扫码）。")
            else:
                printer(f"【{title}】等待登录超时（{timeout} 秒）。")
            return ok

        # 可见窗口模式
        try:
            tab.run_cdp("Page.bringToFront")
        except Exception:
            pass
        bring_window_to_front(title)
        printer(f"已打开【{title}】登录页并切到最前，请在 Edge 窗口中扫码或短信登录（{timeout} 秒内有效）...")
        ok = False
        while time.time() - t0 < timeout:
            time.sleep(2)
            try:
                cur = tab.url or ""
            except Exception:
                break
            if _is_logged_in_url(source, cur):
                ok = True
                break
        if ok:
            tab.wait(3)  # 等页面把登录态 Cookie 写完整
            _mark_login_ok(cfg, source)
            printer(f"【{title}】登录成功，登录态已保存到专用浏览器配置目录。")
        else:
            printer(f"【{title}】等待登录超时（{timeout} 秒）。")
        return ok
    finally:
        session.close()


def export_cookies(
    sources: Sequence[str] = ("qcc", "tyc"),
    config_path=None,
    out_path: Optional[str] = None,
    printer=print,
) -> Tuple[Path, Dict[str, int], List[str]]:
    """从专用浏览器 profile 导出当前登录 Cookie（CDP 全量 Cookie），供其它环境导入。

    注意：实测天眼查 Cookie 可在全新环境恢复登录；企查查登录态与设备/浏览器绑定，
    跨环境 Copy Cookie 不生效，Docker 里请用 `login qcc --qr` 扫码。

    返回 (导出文件路径, {source: cookie条数}, 警告列表)
    """
    cfg = load_config(config_path)
    session = BrowserSession(cfg)
    all_cookies: List[dict] = []
    counts: Dict[str, int] = {}
    warnings: List[str] = []
    try:
        tab = session.start()
        for src in sources:
            if src not in SITE_HOME:
                continue
            try:
                tab.get(SITE_HOME[src], timeout=30)
                tab.wait(3)
            except Exception as e:
                warnings.append(f"[{src}] 打开首页失败：{e}")
                counts[src] = 0
                continue
            cur = ""
            try:
                cur = tab.url or ""
            except Exception:
                pass
            if not _is_logged_in_url(src, cur):
                warnings.append(f"[{src}] 当前登录态无效（页面地址：{cur}），请先运行：python -m credit_phone login {src}")
            try:
                res = tab.run_cdp("Network.getAllCookies")
            except Exception:
                res = tab.run_cdp("Storage.getCookies")
            cookies = (res or {}).get("cookies", []) or []
            keep = [c for c in cookies if COOKIE_DOMAIN[src] in str(c.get("domain", ""))]
            all_cookies.extend(keep)
            counts[src] = len(keep)
    finally:
        session.close()

    out = Path(out_path) if out_path else session.cookies_path()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(all_cookies, ensure_ascii=False, indent=1), encoding="utf-8")
    try:
        os.chmod(out, 0o600)  # 仅当前用户可读
    except Exception:
        pass
    return out, counts, warnings