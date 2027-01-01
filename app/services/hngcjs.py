# -*- coding: utf-8 -*-
"""河南省建筑市场监管公共服务平台（hngcjs.hnjs.henan.gov.cn）摘要抓取。

抓取内容：企业详情页基础信息 + 安全生产许可证 + 资质证书/有效期/异常标注。
验证码：远程 OCR（ocr.rzdbaba.cc.cd，可配置）优先，失败回落本地 ddddocr。
"""
from __future__ import annotations

import base64
import logging
import os
import random
import re
import threading
import time
from datetime import datetime
from typing import Any, Callable, Optional

import requests
from bs4 import BeautifulSoup

from .. import config

log = logging.getLogger("qiaoan.hngcjs")


class HnError(Exception):
    pass


class CaptchaFailed(HnError):
    pass


class RateLimited(HnError):
    pass


# 验证码接口被限流后的全进程短时冷却：冷却期内直接快速失败，不再连续重试加重限流。
_CAPTCHA_COOLDOWN_SECONDS = float(os.getenv("HN_CAPTCHA_COOLDOWN", "60") or 60)
_captcha_block_until = 0.0
_captcha_block_lock = threading.Lock()


def _captcha_cooldown_remaining() -> float:
    with _captcha_block_lock:
        return max(0.0, _captcha_block_until - time.monotonic())


def _block_captcha_endpoint() -> float:
    global _captcha_block_until
    with _captcha_block_lock:
        until = time.monotonic() + _CAPTCHA_COOLDOWN_SECONDS
        if until > _captcha_block_until:
            _captcha_block_until = until
        return max(1.0, _captcha_block_until - time.monotonic())


def _captcha_rate_limit_message() -> str:
    remain = _captcha_cooldown_remaining()
    if remain > 0:
        return "验证码接口被限流，请约 %d 秒后再试" % int(remain + 0.999)
    return "验证码接口被限流，请稍后再试"


# ---------------------------------------------------------------------------
# OCR
# ---------------------------------------------------------------------------
class OcrClient:
    """验证码识别：远程 OCR 服务 + 本地 ddddocr 兜底。"""

    _local_lock = threading.Lock()
    _local_ocr = None

    def __init__(self, mode: str = "", url: str = "", token: str = "", timeout: float = 12.0):
        self.mode = (mode or config.OCR_MODE or "auto").strip().lower()
        self.url = (url or config.OCR_URL or "").strip()
        self.token = token if token is not None else config.OCR_TOKEN
        self.timeout = timeout

    @staticmethod
    def _clean(txt: Any) -> str:
        return re.sub(r"[^0-9a-zA-Z]", "", str(txt or ""))

    def _remote(self, img: bytes) -> str:
        if not self.url:
            return ""
        b64 = "data:image/jpeg;base64," + base64.b64encode(img).decode()
        headers = {"Connection": "close"}
        if self.token:
            headers["X-Token"] = self.token
        for i in range(2):
            try:
                r = requests.post(
                    self.url,
                    json={"image": b64, "save": False},
                    headers=headers,
                    timeout=self.timeout,
                )
                j = r.json()
                code = self._clean(j.get("code"))
                if code:
                    return code
            except Exception as exc:  # noqa: BLE001
                log.debug("远程 OCR 失败: %s", exc)
            time.sleep(0.3 + i * 0.3)
        return ""

    def _local(self, img: bytes) -> str:
        with self._local_lock:
            if OcrClient._local_ocr is None:
                import ddddocr  # 延迟加载
                OcrClient._local_ocr = ddddocr.DdddOcr(show_ad=False)
            try:
                return self._clean(OcrClient._local_ocr.classification(img))
            except Exception as exc:  # noqa: BLE001
                log.warning("本地 OCR 异常: %s", exc)
                return ""

    def recognize(self, img: bytes) -> str:
        mode = self.mode
        if mode in ("remote", "auto") and self.url:
            code = self._remote(img)
            if code or mode == "remote":
                return code
        if mode in ("local", "auto", ""):
            return self._local(img)
        return ""


# ---------------------------------------------------------------------------
# 平台数据清洗工具
# ---------------------------------------------------------------------------
def norm_date(v: Any) -> str:
    """平台日期字段可能是 'YYYY-MM-DD' 字符串，也可能是毫秒时间戳，统一成 YYYY-MM-DD。"""
    if v is None:
        return ""
    if isinstance(v, (int, float)):
        try:
            ts = float(v)
            if ts <= 0:
                return ""
            if ts > 1e11:
                ts /= 1000.0
            return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
        except Exception:
            return ""
    s = str(v).strip()
    if not s:
        return ""
    if s.isdigit():
        return norm_date(int(s))
    m = re.match(r"^(\d{4})[-/年.](\d{1,2})[-/月.](\d{1,2})", s)
    if m:
        return "%04d-%02d-%02d" % (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return s[:10]


def extract_dates(text: Any) -> list[str]:
    if not text:
        return []
    out: list[str] = []
    pat = re.compile(r"(\d{4})\s*[-/年.]\s*(\d{1,2})\s*[-/月.]\s*(\d{1,2})\s*日?")
    for m in pat.finditer(str(text)):
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            v = datetime(y, mo, d).strftime("%Y-%m-%d")
        except Exception:
            continue
        if v not in out:
            out.append(v)
    return out


def _uniq_join(vals: list[str]) -> str:
    out: list[str] = []
    for v in vals:
        v = (v or "").strip()
        if v and v not in out:
            out.append(v)
    return "、".join(out)


# ---------------------------------------------------------------------------
# 抓取器
# ---------------------------------------------------------------------------
class HnFetcher:
    """按信用代码抓取摘要信息。单个实例内部串行，可复用。"""

    def __init__(self, params: Optional[dict] = None, ocr: Optional[OcrClient] = None,
                 log_fn: Optional[Callable[[str], None]] = None,
                 should_cancel: Optional[Callable[[], None]] = None):
        p = params or {}
        self.should_cancel = should_cancel
        self.interval = float(p.get("interval_seconds", 4.5))       # 每家公司最小间隔（秒）
        self.jitter = float(p.get("jitter_seconds", 1.5))
        self.timeout = float(p.get("timeout", 30))
        self.max_retries = int(p.get("max_retries", 3))
        self.retry_backoff = float(p.get("retry_backoff", 8))
        self.max_429 = int(p.get("max_429_retries", 4))
        self.backoff_base = float(p.get("backoff_base", 10))
        self.backoff_max = float(p.get("backoff_max", 120))
        self.captcha_retries = int(p.get("captcha_retries", 10))
        self.captcha_interval = float(p.get("captcha_interval", 1.2))
        self.auto_slowdown = bool(p.get("auto_slowdown", True))
        self.slowdown_factor = max(1.1, float(p.get("slowdown_factor", 1.5)))
        self.max_interval = float(p.get("max_interval_seconds", 20))
        self.ocr = ocr or OcrClient()
        self._log_fn = log_fn
        self.s = self._new_session()
        self.token_ready = False
        self._last_req = 0.0
        self._req_gap = 0.4
        self.warmed = False
        self.slowdown_events = 0

    # ---------- 基础 ----------
    def _new_session(self) -> requests.Session:
        s = requests.Session()
        s.headers.update({
            "User-Agent": config.HN_UA,
            "Accept-Language": "zh-CN,zh;q=0.9",
            "X-Requested-With": "XMLHttpRequest",
        })
        return s

    def log(self, msg: str) -> None:
        log.info(msg)
        if self._log_fn:
            try:
                self._log_fn(msg)
            except Exception:
                pass

    def _check_cancel(self) -> None:
        if self.should_cancel:
            self.should_cancel()

    def _sleep(self, seconds: float) -> None:
        """可被取消打断的等待。"""
        end = time.monotonic() + max(0.0, float(seconds))
        while True:
            self._check_cancel()
            remain = end - time.monotonic()
            if remain <= 0:
                return
            time.sleep(min(0.2, remain))

    def _gap(self, gap: Optional[float] = None) -> None:
        self._check_cancel()
        wait = (self._req_gap if gap is None else gap) - (time.monotonic() - self._last_req)
        if wait > 0:
            self._sleep(wait)
        self._last_req = time.monotonic()

    def warm(self) -> None:
        self._check_cancel()
        try:
            self.s.get(config.HN_BASE + "/", timeout=self.timeout)
            self.warmed = True
        except Exception as exc:  # noqa: BLE001
            self.log("打开平台首页失败：%s" % str(exc)[:80])

    def reset_session(self) -> None:
        try:
            self.s.close()
        except Exception:
            pass
        self.s = self._new_session()
        self.token_ready = False
        self._last_req = 0.0
        self.warm()

    def pace(self, started_at: Optional[float] = None) -> float:
        """保证每家公司耗时不少于 interval + 随机抖动；返回实际等待秒数。"""
        if started_at is None:
            return 0.0
        target = self.interval + random.uniform(0, max(0.0, self.jitter))
        remain = target - (time.monotonic() - started_at)
        if remain > 0:
            self._sleep(remain)
            return remain
        return 0.0

    def _slow_down(self, reason: str) -> None:
        if not self.auto_slowdown:
            return
        new_interval = min(self.max_interval, round(self.interval * self.slowdown_factor, 2))
        if new_interval > self.interval:
            self.interval = new_interval
            self.slowdown_events += 1
            self.log("触发限流（%s），自动放慢：每家公司间隔 → %.1f 秒" % (reason, self.interval))

    # ---------- 验证码 ----------
    def solve_captcha(self) -> bool:
        if _captcha_cooldown_remaining() > 0:
            raise RateLimited(_captcha_rate_limit_message())
        last = ""
        for attempt in range(1, self.captcha_retries + 1):
            try:
                self._gap(0.5)
                page = self.s.get(config.HN_BASE + "/company/toYzm", timeout=self.timeout,
                                  headers={"Referer": config.HN_BASE + "/"})
                if page.status_code == 429:
                    _block_captcha_endpoint()
                    raise RateLimited(_captcha_rate_limit_message())
                self._gap(0.5)
                cap = self.s.get(
                    config.HN_BASE + "/captcha/captchaImage1",
                    params={"timestamp": int(time.time() * 1000)},
                    timeout=self.timeout,
                    headers={"Referer": config.HN_BASE + "/company/toYzm"},
                )
                if cap.status_code == 429:
                    _block_captcha_endpoint()
                    raise RateLimited(_captcha_rate_limit_message())
                if cap.status_code != 200 or not cap.content:
                    last = "验证码图片 HTTP %s" % cap.status_code
                    self._sleep(self.captcha_interval)
                    continue
                code = self.ocr.recognize(cap.content)
                if len(code) < 4:
                    last = "验证码识别结果无效: %r" % code
                    self._sleep(self.captcha_interval)
                    continue
                self._gap(0.5)
                t = self.s.get(
                    config.HN_BASE + "/setToken",
                    params={"validateCode": code},
                    timeout=self.timeout,
                    headers={"X-Requested-With": "XMLHttpRequest", "Referer": config.HN_BASE + "/company/toYzm"},
                )
                if t.status_code == 429:
                    _block_captcha_endpoint()
                    raise RateLimited(_captcha_rate_limit_message())
                if '"code":0' in t.text.replace(" ", ""):
                    self.token_ready = True
                    self.log("验证码通过（第 %d 次尝试）" % attempt)
                    return True
                last = "验证码校验未通过: %s" % t.text[:80]
            except RateLimited:
                raise
            except Exception as exc:  # noqa: BLE001
                last = "验证码异常: %s" % str(exc)[:80]
            self._sleep(self.captcha_interval)
        self.token_ready = False
        raise CaptchaFailed("验证码自动识别失败（%d 次）：%s" % (self.captcha_retries, last))

    # ---------- 各接口 ----------
    def get_safety(self, code: str) -> dict:
        """安全生产许可证（免验证码）。返回 {} 表示查询不到。"""
        last = ""
        for i in range(self.max_retries + 1):
            try:
                self._gap()
                r = self.s.get(config.HN_BASE + "/companyTab/safetyProduction",
                               params={"tyshxydm": code}, timeout=self.timeout)
                r.encoding = "utf-8"
                t = r.text
                if "查询不到" in t:
                    return {}
                pairs = dict(re.findall(r"<td>\s*([^<]+?)\s*[:：]?\s*</td>\s*<td>\s*(.*?)\s*</td>", t, re.S))
                name = (pairs.get("企业名称") or "").strip()
                lic = (pairs.get("安全生产许可证") or "").strip()
                valid = (pairs.get("有效日期") or "").strip()
                if not name and not lic:
                    return {}
                return {
                    "corpName": name,
                    "safetyLic": lic,
                    "safetyValidTo": norm_date(valid),
                    "safetyIssue": norm_date((pairs.get("发证日期") or "").strip()),
                }
            except Exception as exc:  # noqa: BLE001
                last = str(exc)[:100]
                if i < self.max_retries:
                    self._sleep(self.retry_backoff * (i + 1))
        raise HnError("安许查询失败：%s" % last)

    def get_detail(self, code: str) -> dict:
        """企业详情页（免验证码）：基础信息 + 安许 + 证书状态。失败返回 {}，不抛。"""
        for i in range(self.max_retries + 1):
            try:
                self._gap()
                r = self.s.get(config.HN_BASE + "/company/enterpriseDetail",
                               params={"corpcode": code}, timeout=self.timeout)
                r.encoding = "utf-8"
                return self._parse_detail(r.text)
            except Exception as exc:  # noqa: BLE001
                log.debug("详情页异常: %s", exc)
                if i < self.max_retries:
                    self._sleep(self.retry_backoff * (i + 1))
        return {}

    @staticmethod
    def _parse_detail(html: str) -> dict:
        soup = BeautifulSoup(html, "html.parser")
        out: dict[str, Any] = {}
        name_tag = soup.select_one(".hdhd h2") or soup.select_one("h2")
        if name_tag:
            nm = name_tag.get_text(" ", strip=True)
            if nm and "平台" not in nm:
                out["detailName"] = nm
        raw: dict[str, str] = {}
        table = soup.select_one("table.tableBox")
        if table:
            for tr in table.find_all("tr"):
                tds = tr.find_all("td", recursive=False)
                i = 0
                while i + 1 < len(tds):
                    label = tds[i].get_text(" ", strip=True).rstrip("：:").strip()
                    value = tds[i + 1].get_text(" ", strip=True).strip()
                    if label and label not in raw:
                        raw[label] = value
                    i += 2
        if not raw:
            # 兜底：正则（与旧版抓取工具一致）
            for key, pat in (("safetyStatus", r"证书状态\s*[:：]?\s*</td>\s*<td>\s*([^<]*)"),
                             ("detailLic", r"安全生产许可证\s*[:：]?\s*</td>\s*<td>\s*([^<]*)")):
                m = re.search(pat, html)
                if m:
                    out[key] = m.group(1).strip()
        def pick(*labels: str) -> str:
            for lb in labels:
                v = raw.get(lb)
                if v not in (None, ""):
                    return str(v).strip()
            return ""
        out["credit_code"] = pick("统一社会信用代码")
        out["legal_rep"] = pick("企业法定代表人", "法定代表人")
        out["reg_type"] = pick("企业登记注册类型")
        out["city"] = pick("企业注册属地")
        out["established"] = norm_date(pick("成立日期"))
        out["registered_capital_wan"] = pick("注册资本（万人民币）", "注册资本(万人民币)", "注册资本")
        out["address"] = pick("企业经营地址")
        out["safety_cert_no"] = pick("安全生产许可证") or out.get("detailLic", "")
        out["safety_issue_date"] = norm_date(pick("发证日期"))
        out["safety_valid_until"] = norm_date(pick("安全生产许可证有效日期", "有效日期"))
        out["safety_status"] = pick("证书状态") or out.get("safetyStatus", "")
        # 考勤率：页面值形如“0%（0表示该企业无实名制系统数据）”，只保留百分比部分，供详情预取复用
        out["pm_attendance_rate"] = pick("项目经理平均考勤率").split("（")[0].split("(")[0].strip()
        out["worker_attendance_rate"] = pick("建筑工人平均考勤率").split("（")[0].split("(")[0].strip()
        return out

    def post_qual(self, code: str) -> dict:
        """资质列表。返回 {"rows": [...]} 或抛 HnError / CaptchaFailed / RateLimited。"""
        data = {"corpcode": code, "pageSize": 200, "pageNumber": 1}
        rate_hits = 0
        net_retries = 0
        token_retries = 0
        last = ""
        while True:
            if not self.token_ready:
                self.solve_captcha()
            try:
                self._gap()
                r = self.s.post(config.HN_BASE + "/companyTab/compQualificationList",
                                data=data, timeout=self.timeout,
                                headers={"Referer": config.HN_BASE + "/company/enterpriseDetail"})
            except Exception as exc:  # noqa: BLE001
                net_retries += 1
                last = str(exc)[:100]
                if net_retries > self.max_retries:
                    raise HnError("资质接口网络失败：%s" % last)
                self._sleep(self.retry_backoff * net_retries)
                continue
            body = r.text or ""
            compact = body.replace(" ", "")
            # 验证码会话失效（3303）
            if (r.status_code == 400 and "3303" in compact) or ('"message":"3303"' in compact):
                token_retries += 1
                if token_retries > 3:
                    raise CaptchaFailed("验证码会话反复失效（3303）")
                self.token_ready = False
                self.log("验证码会话失效(3303)，重新过码…")
                continue
            # 限流
            if r.status_code == 429 or ("429" in compact and ("访问异常" in compact or "TOO_MANY" in compact)):
                rate_hits += 1
                self._slow_down("429")
                if rate_hits > self.max_429:
                    raise RateLimited("平台限流(429)，已重试 %d 次仍失败" % self.max_429)
                wait = min(self.backoff_max, self.backoff_base * (2 ** (rate_hits - 1)))
                self.log("触发平台限流(429)，等待 %.0f 秒后重试（%d/%d）" % (wait, rate_hits, self.max_429))
                self._sleep(wait)
                continue
            if r.status_code != 200:
                net_retries += 1
                last = "HTTP %s" % r.status_code
                if net_retries > self.max_retries:
                    raise HnError("资质接口异常：%s" % last)
                self._sleep(self.retry_backoff * net_retries)
                continue
            try:
                j = r.json()
            except Exception:
                raise HnError("资质接口返回非 JSON：%s" % body[:120])
            if isinstance(j, dict) and j.get("error") and not j.get("rows"):
                raise HnError("资质接口错误：%s" % str(j.get("error"))[:100])
            return j

    # ---------- 汇总 ----------
    def fetch(self, code: str) -> dict:
        """抓取一家公司并返回清洗后的记录（不抛异常，错误放在 status/error）。"""
        code = (code or "").strip().upper()
        started = time.monotonic()
        self._check_cancel()
        rec: dict[str, Any] = {"code": code, "status": "ok", "error": ""}
        if _captcha_cooldown_remaining() > 0:
            # 交给任务层统一停止批量查询，避免冷却期内把剩余公司逐家标记为失败
            raise RateLimited(_captcha_rate_limit_message())
        try:
            if not self.warmed:
                self.warm()
            # 1) 安许
            safety: dict = {}
            safety_err = ""
            try:
                safety = self.get_safety(code) or {}
            except Exception as exc:  # noqa: BLE001
                safety_err = str(exc)[:150]
            # 2) 详情页
            detail = self.get_detail(code) or {}
            # 3) 资质
            rows: list[dict] = []
            qual_err = ""
            qual_total = 0
            try:
                j = self.post_qual(code)
                rows = j.get("rows") or []
                qual_total = int(j.get("total") or len(rows))
            except RateLimited:
                raise
            except Exception as exc:  # noqa: BLE001
                qual_err = str(exc)[:150]

            certids, statuses, orgs, ends = [], [], [], []
            abnormal_n = 0
            for r in rows:
                cid = str(r.get("certid") or "").strip()
                if cid and cid not in certids:
                    certids.append(cid)
                if str(r.get("errorFlag")) == "0":
                    abnormal_n += 1
                    if "注册人员不足" not in statuses:
                        statuses.append("注册人员不足")
                elif str(r.get("errorFlag")) == "1" and "正常" not in statuses:
                    statuses.append("正常")
                od = norm_date(r.get("organdate"))
                if od and od not in orgs:
                    orgs.append(od)
                ed = norm_date(r.get("enddate")) or norm_date(r.get("zzxenddate"))
                if not ed:
                    for d in extract_dates(r.get("mark")) + extract_dates(r.get("description")):
                        if d not in ends:
                            ends.append(d)
                if ed and ed not in ends:
                    ends.append(ed)

            name = (safety.get("corpName") or "").strip() or (detail.get("detailName") or "").strip() \
                or (str(rows[0].get("corpname") or "").strip() if rows else "") or (detail.get("name") or "")
            lic = (safety.get("safetyLic") or "").strip() or (detail.get("safety_cert_no") or "").strip()
            valid = (safety.get("safetyValidTo") or "").strip() or (detail.get("safety_valid_until") or "").strip()
            issue = (safety.get("safetyIssue") or "").strip() or (detail.get("safety_issue_date") or "").strip()

            rec.update({
                "name": name,
                "legal_rep": detail.get("legal_rep") or "",
                "reg_type": detail.get("reg_type") or "",
                "city": detail.get("city") or "",
                "address": detail.get("address") or "",
                "registered_capital_wan": detail.get("registered_capital_wan") or "",
                "established": detail.get("established") or "",
                "safety_cert_no": lic,
                "safety_issue_date": issue,
                "safety_valid_until": valid,
                "safety_status": detail.get("safety_status") or ("无" if not (lic or "").strip() else ""),
                "qual_cert_nos": "、".join(certids),
                "qual_issue_dates": "、".join(sorted(orgs)),
                "qual_valid_until": "、".join(sorted(ends)),
                "qual_status": "注册人员不足" if "注册人员不足" in statuses else ("正常" if statuses else ""),
                "qual_count": len(rows),
                "qual_abnormal_count": abnormal_n,
            })
            # 人员是否充足
            if "注册人员不足" in statuses:
                rec["personnel_sufficient"] = "不足"
            elif rows or certids:
                rec["personnel_sufficient"] = "充足"
            else:
                rec["personnel_sufficient"] = "未知"
            rec["detail_done"] = bool(detail)

            # 2.0：预取数据（详情页基本信息 + 资质行 + 当前验证码会话），供详情任务复用，避免重复抓详情页/资质/重新过码
            try:
                pref_basic = None
                if detail:
                    pref_rc = detail.get("registered_capital_wan") or None
                    if pref_rc is not None:
                        try:
                            num = float(pref_rc)
                            pref_rc = int(num) if num.is_integer() else num
                        except Exception:
                            pass
                    pref_basic = {
                        "name": name or None,
                        "credit_code": code,
                        "legal_rep": detail.get("legal_rep") or None,
                        "reg_type": detail.get("reg_type") or None,
                        "reg_location": detail.get("city") or None,
                        "established": detail.get("established") or None,
                        "registered_capital_wan": pref_rc,
                        "address": detail.get("address") or None,
                        "safety_license": {
                            "cert_no": lic or None,
                            "issue_date": issue or None,
                            "valid_until": valid or None,
                            "status": (detail.get("safety_status") or ("无" if not (lic or "").strip() else "")) or None,
                        },
                        "attendance": {
                            "project_manager_rate": detail.get("pm_attendance_rate") or None,
                            "worker_rate": detail.get("worker_attendance_rate") or None,
                        },
                    }
                rec["_prefetch"] = {
                    "basic": pref_basic,
                    "qual_ok": not qual_err,
                    "qual_rows": rows if not qual_err else None,
                    "qual_total": qual_total or len(rows),
                    "cookies": requests.utils.dict_from_cookiejar(self.s.cookies),
                    "token_ready": bool(self.token_ready),
                }
            except Exception:
                pass

            errs = [e for e in (safety_err, qual_err) if e]
            if errs:
                rec["error"] = "；".join(errs)
                rec["status"] = "partial" if (name or lic or certids or detail) else "error"
            elif not (name or lic or certids):
                rec["status"] = "notfound"
        except RateLimited:
            raise
        except Exception as exc:  # noqa: BLE001
            rec["status"] = "error"
            rec["error"] = "%s: %s" % (type(exc).__name__, str(exc)[:150])
        rec["elapsed"] = round(time.monotonic() - started, 2)
        return rec


def make_ocr(settings: dict) -> OcrClient:
    ocr_cfg = (settings or {}).get("ocr") or {}
    return OcrClient(
        mode=ocr_cfg.get("mode") or config.OCR_MODE,
        url=ocr_cfg.get("url") or config.OCR_URL,
        token=ocr_cfg.get("token") if ocr_cfg.get("token") not in (None, "") else config.OCR_TOKEN,
    )


def make_fetcher(settings: dict, log_fn: Optional[Callable[[str], None]] = None,
                 should_cancel: Optional[Callable[[], None]] = None) -> HnFetcher:
    return HnFetcher((settings or {}).get("schedule") or {}, ocr=make_ocr(settings), log_fn=log_fn,
                     should_cancel=should_cancel)