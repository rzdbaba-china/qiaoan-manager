# -*- coding: utf-8 -*-
"""真实浏览器会话（DrissionPage + 持久化用户目录），兼容 Windows 桌面与 Linux/Docker。

为什么用真实浏览器：
- 天眼查 / 企查查对未登录请求直接跳登录页，企查查还有阿里云 WAF 的 JS 挑战和滑块，
  纯 HTTP 请求库过不了；
- 专用 profile 只登录一次，之后一直复用登录态，不碰你日常浏览器的数据；
- Docker 里没有显示器，用 headless Chromium + 挂载进来的 Cookie 文件（本机导出）恢复登录态。
"""
from __future__ import annotations

import json
import logging
import os
import random
import shutil
import sys
import threading
from pathlib import Path
from typing import List, Optional

from .config import Config

log = logging.getLogger("credit_phone.browser")

_IS_WINDOWS = os.name == "nt"


def _clean_stale_profile_locks(profile_dir: str) -> bool:
    """清理容器重建后遗留的 Chromium profile 锁。

    容器重启/重建后 hostname 会变，挂载卷里的 SingletonLock 仍指向旧主机名和旧 PID，
    Chromium 会误以为 profile 正被另一个进程占用而直接退出，表现为 BrowserConnectError。
    """
    if _IS_WINDOWS:
        return False
    lock = os.path.join(profile_dir, "SingletonLock")
    try:
        if not os.path.lexists(lock):
            return False
        target = os.readlink(lock)
    except Exception:
        return False
    host, pid = "", 0
    if "-" in target:
        host, _, pid_s = target.rpartition("-")
        try:
            pid = int(pid_s)
        except ValueError:
            pid = 0
    cur_host = os.uname().nodename
    stale = (not target) or (host and host != cur_host) or (pid > 0 and not Path(f"/proc/{pid}").exists())
    if not stale:
        return False
    for name in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
        try:
            os.unlink(os.path.join(profile_dir, name))
        except FileNotFoundError:
            pass
        except OSError:
            pass
    log.info("清理残留浏览器 profile 锁：%s（旧锁 %s）", profile_dir, target)
    return True


def _find_browser(cfg: Config) -> str:
    """按 环境变量 > 配置 > 平台常见路径 顺序找浏览器。"""
    cands: List[str] = []
    for v in (os.environ.get("CREDIT_PHONE_BROWSER"), cfg.get("browser.browser_path")):
        if v:
            cands.append(str(v))
    if _IS_WINDOWS:
        cands += [
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        ]
        names = ["msedge", "chrome"]
    else:
        cands += [
            "/usr/bin/chromium",
            "/usr/bin/chromium-browser",
            "/usr/bin/google-chrome",
            "/usr/bin/google-chrome-stable",
            "/opt/google/chrome/chrome",
            "/usr/local/bin/chromium",
            "/snap/bin/chromium",
        ]
        names = ["chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "chrome"]
    for c in cands:
        if c and Path(c).exists():
            return c
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return ""


class BrowserSession:
    """一个可复用的浏览器实例。线程内串行使用同一个 tab。"""

    def __init__(self, cfg: Config, offscreen: Optional[bool] = None, headless: Optional[bool] = None):
        self.cfg = cfg
        self.profile_dir = str(cfg.resolve_data_path(cfg.get("browser.profile_dir", "browser_profile")))
        self.browser_path = _find_browser(cfg)
        self.offscreen = bool(cfg.get("browser.offscreen", True)) if offscreen is None else bool(offscreen)
        self.headless = bool(cfg.get("browser.headless", False)) if headless is None else bool(headless)
        self._browser = None
        self._tab = None
        self._lock = threading.RLock()
        self._proxy_idx = 0
        self._current_proxy: Optional[str] = None
        # 已注入过登录 Cookie 的数据源集合（CDP 注入的 Cookie 在本次浏览器进程内一直有效）
        self._auth_injected: set = set()

    # ---------------- 代理 ----------------
    def _next_proxy(self) -> Optional[str]:
        pcfg = self.cfg.get("proxy", {}) or {}
        if not pcfg.get("enabled"):
            return None
        lst = [p for p in (pcfg.get("list") or []) if str(p).strip()]
        if not lst:
            return None
        proxy = str(lst[self._proxy_idx % len(lst)])
        self._proxy_idx += 1
        return proxy

    # ---------------- 启动 / 关闭 ----------------
    def start(self, refresh_proxy: bool = False):
        with self._lock:
            if self._browser is not None:
                return self._tab
            if not self.browser_path:
                raise RuntimeError(
                    "未找到可用的浏览器：请安装 Microsoft Edge / Chrome / Chromium，"
                    "或在 config.json 的 browser.browser_path（或环境变量 CREDIT_PHONE_BROWSER）指定路径"
                )
            from DrissionPage import Chromium, ChromiumOptions

            co = ChromiumOptions()
            co.set_browser_path(self.browser_path)
            co.set_user_data_path(self.profile_dir)
            co.set_argument("--lang", "zh-CN")
            co.set_argument("--disable-blink-features", "AutomationControlled")
            co.set_argument("--no-first-run")
            co.set_argument("--no-default-browser-check")
            co.set_argument("--disable-features", "msEdgeOnRampFRE,msEdgeFRE,msEdgeSigninSplash")
            co.set_argument("--hide-crash-restore-bubble")

            if not _IS_WINDOWS:
                # Linux / Docker 必需参数
                co.set_argument("--no-sandbox")
                co.set_argument("--disable-dev-shm-usage")
                co.set_argument("--disable-gpu")

            if self.headless or not _IS_WINDOWS:
                # 无头模式 UA 带 HeadlessChrome 容易被识别，统一伪装成普通桌面 Chrome
                try:
                    co.set_user_agent(
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                    )
                except Exception:
                    pass
            # Linux 没有桌面可显示，一律 headless
            if self.headless or not _IS_WINDOWS:
                co.set_argument("--headless=new")

            if self.offscreen and _IS_WINDOWS:
                co.set_argument("--window-position", "-2400,-2400")
                co.set_argument("--window-size", "1440,900")
            elif _IS_WINDOWS:
                co.set_argument("--window-position", "120,80")
                co.set_argument("--window-size", "1380,880")
            else:
                co.set_argument("--window-size", "1440,900")

            if refresh_proxy:
                self._current_proxy = self._next_proxy()
            elif self._current_proxy is None:
                self._current_proxy = self._next_proxy()
            if self._current_proxy:
                try:
                    co.set_proxy(self._current_proxy)
                    log.info("使用代理 %s", _mask(self._current_proxy))
                except Exception as e:  # pragma: no cover
                    log.warning("代理设置失败（忽略，直连）：%s", e)

            log.info("启动浏览器 %s，profile=%s，headless=%s", self.browser_path, self.profile_dir, self.headless or not _IS_WINDOWS)
            _clean_stale_profile_locks(self.profile_dir)
            self._browser = Chromium(co)
            self._tab = self._browser.latest_tab
            self._auth_injected.clear()
            try:
                self._tab.set.timeouts(base=10)
            except Exception:
                pass
            return self._tab

    @property
    def tab(self):
        with self._lock:
            if self._browser is None:
                return self.start()
            try:
                _ = self._browser.latest_tab
            except Exception:  # 浏览器被关闭/崩溃，重启
                log.warning("浏览器已断开，正在重启")
                self._browser = None
                self._tab = None
                return self.start()
            return self._tab

    def rotate_proxy(self) -> None:
        """切换下一个代理并重启浏览器（仅在配置了代理池且启用时有效）。"""
        pcfg = self.cfg.get("proxy", {}) or {}
        if not pcfg.get("enabled") or len(pcfg.get("list") or []) <= 1:
            return
        with self._lock:
            log.info("切换代理并重启浏览器")
            self.close()
            self.start(refresh_proxy=True)

    def close(self) -> None:
        with self._lock:
            if self._browser is not None:
                try:
                    self._browser.quit()
                except Exception:
                    pass
                self._browser = None
                self._tab = None
            self._auth_injected.clear()

    # ---------------- 登录 Cookie 文件（Docker 复用本机登录态） ----------------
    def cookies_path(self) -> Path:
        return self.cfg.resolve_data_path(self.cfg.get("auth.cookies_file", "auth_cookies.json"))

    def load_cookie_list(self) -> List[dict]:
        p = self.cookies_path()
        if not p.exists():
            return []
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data = data.get("cookies", [])
            return [c for c in data if isinstance(c, dict) and c.get("name")]
        except Exception as e:
            log.warning("读取 Cookie 文件失败 %s：%s", p, e)
            return []

    def ensure_auth(self, source: str) -> None:
        """首次访问某数据源前，把 Cookie 文件注入当前浏览器（CDP 级别，直接生效）。"""
        if source in self._auth_injected:
            return
        self._auth_injected.add(source)
        cookies = self.load_cookie_list()
        if not cookies:
            return
        try:
            tab = self.tab
            try:
                tab.run_cdp("Network.enable")
            except Exception:
                pass
            payload = []
            for c in cookies:
                item = {}
                for k in ("name", "value", "domain", "path", "secure", "httpOnly", "sameSite", "expires"):
                    if k in c and c[k] is not None:
                        item[k] = c[k]
                # session cookie 的 expires 为 -1/0，不能传给 CDP
                if item.get("expires") in (-1, 0, -1.0):
                    item.pop("expires", None)
                payload.append(item)
            tab.run_cdp("Network.setCookies", cookies=payload)
            log.info("[%s] 已从 %s 注入 %d 条登录 Cookie", source, self.cookies_path().name, len(payload))
        except Exception as e:
            log.warning("[%s] 注入 Cookie 失败：%s", source, e)

    # ---------------- 页面操作 ----------------
    def human_dwell(self, tab) -> None:
        """模拟人工：随机停留 + 轻微滚动。"""
        dr = self.cfg.get("browser.dwell_seconds", [1.2, 3.0]) or [1.2, 3.0]
        dwell = random.uniform(float(dr[0]), float(dr[1]))
        tab.wait(dwell)
        try:
            tab.scroll.down(random.randint(120, 480))
        except Exception:
            pass
        tab.wait(random.uniform(0.2, 0.7))

    def open(self, url: str, gate=None):
        """打开页面（gate 在真正导航前调用，用于节流），返回 tab。"""
        tab = self.tab
        if gate:
            gate()
        timeout = float(self.cfg.get("browser.page_timeout", 25))
        try:
            tab.get(url, timeout=timeout)
        except Exception as e:
            raise LoadError(f"打开页面失败：{url}（{type(e).__name__}: {e}）") from e
        self.human_dwell(tab)
        return tab


class LoadError(Exception):
    pass


def bring_window_to_front(title_contains: Optional[str] = None, move_to: tuple = (100, 60, 1300, 880)) -> int:
    """Windows 下把标题包含指定文字的可见窗口恢复、移到屏幕内并置顶激活（登录扫码用）。"""
    if not _IS_WINDOWS:
        return 0
    raised = 0
    try:
        import ctypes
        import ctypes.wintypes as wt

        u = ctypes.windll.user32
        handles = []
        CALLBACK = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)

        def _cb(h, _l):
            if u.IsWindowVisible(h):
                n = u.GetWindowTextLengthW(h)
                if n:
                    buf = ctypes.create_unicode_buffer(n + 1)
                    u.GetWindowTextW(h, buf, n + 1)
                    t = buf.value
                    if (not title_contains) or (title_contains in t):
                        handles.append(h)
            return True

        u.EnumWindows(CALLBACK(_cb), 0)
        left, top, width, height = move_to
        for h in handles:
            u.ShowWindow(h, 9)  # SW_RESTORE
            u.MoveWindow(h, left, top, width, height, True)
            u.SetWindowPos(h, -1, left, top, width, height, 0x0040)  # TOPMOST
            u.SetWindowPos(h, -2, left, top, width, height, 0x0040)  # NOTOPMOST
            u.SetForegroundWindow(h)
            try:
                u.FlashWindow(h, True)
            except Exception:
                pass
            raised += 1
    except Exception:
        pass
    return raised


def _mask(proxy: str) -> str:
    if "@" in proxy:
        head, tail = proxy.split("@", 1)
        if "://" in head:
            scheme, _ = head.split("://", 1)
            return f"{scheme}://***@{tail}"
    return proxy