# -*- coding: utf-8 -*-
"""河南省建筑市场监管公共服务平台 —— 企业信息抓取客户端。

流程：
1. 打开企业详情页（HTML，无需验证码），解析头部基本信息与企业名称；
2. 建立会话：GET /company/toYzm -> GET /captcha/captchaImage1 -> ddddocr 识别 ->
   GET /setToken?validateCode=xxx，拿到可用的会话令牌；
3. 依次调用各栏目的列表接口（JSON），合并、清洗为结构化结果；
4. 遇到 3303（验证码失效）自动重新过码；遇到 429 限流自动退避重试。
"""
from __future__ import annotations

import copy
import logging
import os
import re
import threading
import time
from collections import Counter, OrderedDict
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import requests
from bs4 import BeautifulSoup

log = logging.getLogger("hnjz.client")

CST = timezone(timedelta(hours=8))
BASE_URL = "https://hngcjs.hnjs.henan.gov.cn"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36 Edg/143.0.0.0"
)

# 列表接口返回里常见的系统字段，属于无用信息，统一剔除
NOISE_KEYS = {
    "searchValue", "createBy", "createTime", "updateBy", "updateTime",
    "cupdatetime", "remark", "blank_flag", "params", "remarks",
}


class HnError(Exception):
    """抓取/解析过程中的通用错误。"""


class CaptchaError(HnError):
    """验证码自动识别或校验失败。"""


class RateLimitError(HnError):
    """触发站点限流（429）。"""


# 验证码接口被限流后进入全进程冷却，避免同一任务/后续任务继续请求已被限流的接口。
# 站点按 IP 限流，冷却期内直接快速失败并提示等待，比连续重试更不容易延长封禁时间。
_CAPTCHA_COOLDOWN_SECONDS = float(os.getenv("HN_CAPTCHA_COOLDOWN", "60") or 60)
_captcha_block_until = 0.0
_captcha_block_lock = threading.Lock()


def _captcha_cooldown_remaining() -> float:
    with _captcha_block_lock:
        return max(0.0, _captcha_block_until - time.monotonic())


def _block_captcha_endpoint() -> float:
    """记录验证码接口限流冷却，返回需要等待的秒数。"""
    global _captcha_block_until
    with _captcha_block_lock:
        until = time.monotonic() + _CAPTCHA_COOLDOWN_SECONDS
        if until > _captcha_block_until:
            _captcha_block_until = until
        return max(1.0, _captcha_block_until - time.monotonic())


def _captcha_rate_limit_message() -> str:
    remain = _captcha_cooldown_remaining()
    if remain > 0:
        return f"验证码接口被限流，请约 {int(remain + 0.999)} 秒后再试"
    return "验证码接口被限流，请稍后再试"


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------
def _fmt_date(value: Any) -> str | None:
    """把 20260417 / 2026-04-17 / 2026-04-17 00:00:00 统一成 2026-04-17。"""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    if re.fullmatch(r"\d{8}", s):
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    return s


def _level_of(name: str) -> str:
    for lv in ("壹级", "贰级", "叁级", "特级"):
        if lv in name:
            return lv
    if "不分等级" in name:
        return "不分等级"
    return "其他"


def _category_of(name: str) -> str:
    if "施工总承包" in name:
        return "施工总承包"
    if name.startswith("特种工程") or "特种工程" in name:
        return "特种工程"
    if "专业承包" in name:
        return "专业承包"
    if "施工劳务" in name:
        return "施工劳务"
    return "其他"


def _clean_row(row: dict) -> dict:
    """去掉系统字段和空值，保留业务字段。"""
    out: dict[str, Any] = {}
    for k, v in row.items():
        if k in NOISE_KEYS or v is None or v == "" or v == [] or v == {}:
            continue
        out[k] = v
    return out


def _txt(tag) -> str:
    return tag.get_text(" ", strip=True) if tag else ""


# ---------------------------------------------------------------------------
# 详情页（HTML）解析
# ---------------------------------------------------------------------------
_LABEL_MAP = {
    "统一社会信用代码": "credit_code",
    "企业法定代表人": "legal_rep",
    "企业登记注册类型": "reg_type",
    "企业注册属地": "reg_location",
    "成立日期": "established",
    "注册资本（万人民币）": "registered_capital_wan",
    "注册资本(万人民币)": "registered_capital_wan",
    "企业经营地址": "address",
    "安全生产许可证": "safety_cert_no",
    "发证日期": "safety_issue_date",
    "安全生产许可证有效日期": "safety_valid_until",
    "证书状态": "safety_cert_status",
    "项目经理平均考勤率": "pm_attendance_rate",
    "建筑工人平均考勤率": "worker_attendance_rate",
}


def parse_detail_page(html: str) -> tuple[dict, str]:
    """解析企业详情页头部，返回 (basic 字段字典, 页面上的企业名称)。"""
    soup = BeautifulSoup(html, "html.parser")

    name_tag = soup.select_one(".hdhd h2") or soup.select_one("h2")
    page_name = _txt(name_tag)

    raw: dict[str, str] = {}
    table = soup.select_one("table.tableBox")
    if table:
        for tr in table.find_all("tr"):
            tds = tr.find_all("td", recursive=False)
            i = 0
            while i + 1 < len(tds):
                label = _txt(tds[i]).rstrip("：:").strip()
                value = _txt(tds[i + 1]).strip()
                if label and label not in raw:
                    raw[label] = value
                i += 2

    mapped: dict[str, Any] = {}
    for label, value in raw.items():
        key = _LABEL_MAP.get(label)
        if not key:
            continue
        if value == "":
            mapped[key] = None
            continue
        if key in ("pm_attendance_rate", "worker_attendance_rate"):
            # "0%（0表示该企业无实名制系统数据）" -> "0%"
            mapped[key] = value.split("（")[0].split("(")[0].strip()
        elif key == "registered_capital_wan":
            try:
                num = float(value)
                mapped[key] = int(num) if num.is_integer() else num
            except ValueError:
                mapped[key] = value
        else:
            mapped[key] = value

    basic = {
        "name": page_name or None,
        "credit_code": mapped.get("credit_code"),
        "legal_rep": mapped.get("legal_rep"),
        "reg_type": mapped.get("reg_type"),
        "reg_location": mapped.get("reg_location"),
        "established": mapped.get("established"),
        "registered_capital_wan": mapped.get("registered_capital_wan"),
        "address": mapped.get("address"),
        "safety_license": {
            "cert_no": mapped.get("safety_cert_no"),
            "issue_date": _fmt_date(mapped.get("safety_issue_date")),
            "valid_until": _fmt_date(mapped.get("safety_valid_until")),
            "status": mapped.get("safety_cert_status"),
        },
        "attendance": {
            "project_manager_rate": mapped.get("pm_attendance_rate"),
            "worker_rate": mapped.get("worker_attendance_rate"),
        },
    }
    return basic, page_name


# ---------------------------------------------------------------------------
# 记录清洗
# ---------------------------------------------------------------------------
def _clean_qualification(row: dict) -> dict:
    name = row.get("mark") or ""
    abnormal = row.get("errorFlag") == "0"
    return {
        "name": name,
        "level": _level_of(name),
        "category": _category_of(name),
        "status": "注册人员不足" if abnormal else "未标注",
        "abnormal": abnormal,
    }


_IDCARD_RE = re.compile(r"^\d{17}[\dXx]$")


def _idcard_display(value) -> str:
    """身份证号取原值：平台给出完整 18 位时保留完整号码；平台本身只返回脱敏值时保持原样。"""
    s = re.sub(r"\s+", "", str(value or ""))
    if _IDCARD_RE.match(s):
        return s.upper()
    return s


def _clean_three_person(row: dict, dept: str = "住建厅") -> dict:
    """清洗一条三类人员记录。

    dataType=0（住建厅核发）的 zsbh 是「豫建安X（年）编号」；
    dataType=1（其他部门/培训机构核发）的 zsbh 实际填的是 18 位完整身份证号，
    不能当证书编号展示或落库，统一置空，但完整身份证号转到 id_card 字段保留
    （优先于平台 sfzh 字段里可能已经脱敏的值）。
    """
    cert_no = str(row.get("zsbh") or "").strip()
    full_id = cert_no if _IDCARD_RE.match(cert_no) else ""
    id_raw = full_id or str(row.get("sfzh") or "").strip()
    if dept != "住建厅" and full_id:
        cert_no = ""
    return {
        "name": row.get("xm"),
        "id_card": _idcard_display(id_raw),
        "gender": row.get("xb"),
        "cert_category": row.get("zslx"),
        "post": row.get("zw"),
        "title": row.get("jszc"),
        "cert_no": cert_no,
        "issuer": row.get("bzdw"),
        "issue_date": _fmt_date(row.get("bzsj")),
        "valid_until": _fmt_date(row.get("yxqjz")),
        "is_legal_rep": row.get("sffr") == "1",
        "dept": dept,
        "other_certs": [],
    }


def _merge_three_lists(rows_0: list, rows_1: list) -> list:
    """合并住建厅（dataType=0）与其他部门（dataType=1）两份三类人员名单。

    同一人可能同时持有住建厅安管证（豫建安…）和其他部门核发的证书，
    平台接口把它放在两个名单里各返回一条，直接拼接就会显示成两个人（重复）。
    这里按「姓名 + 身份证号」判断为同一人，做**字段级整合**而不是简单丢掉一条：
      - 以住建厅记录为主行；主行空缺的字段（性别/职称/岗位/发证日期/有效期至/发证单位等）
        用其他部门记录补全（主行已有值不覆盖）；
      - 其他部门证书与主证不同的信息（类别、岗位、发证日期、有效期至、发证单位）完整
        保留在该行 other_certs 里（页面/Excel 的「其他部门证书」列展示，不丢信息）；
      - 只在其他部门名单里出现的人保留一行（dept=其他部门），证书编号若为身份证号则置空。
    """
    primary = [_clean_three_person(r, dept="住建厅") for r in (rows_0 or [])]
    index: dict = {}
    by_name: dict = {}

    def _k(row):
        return ((row.get("xm") or "").strip(), (row.get("sfzh") or "").strip())
    for i, r in enumerate(rows_0 or []):
        index[_k(r)] = i
        by_name.setdefault((r.get("xm") or "").strip(), i)
    extra_rows: list[dict] = []
    fill_fields = ("id_card", "gender", "title", "cert_category", "post", "issue_date", "valid_until", "issuer")
    for r in (rows_1 or []):
        c = _clean_three_person(r, dept="其他部门")
        nm = (r.get("xm") or "").strip()
        key = _k(r)
        pi = index.get(key)
        if pi is None and key[1] == "":
            pi = by_name.get(nm)
        if pi is not None:
            main = primary[pi]
            cert = {
                "dept": "其他部门",
                "cert_category": c.get("cert_category") or "",
                "post": c.get("post") or "",
                "issuer": c.get("issuer") or "",
                "issue_date": c.get("issue_date") or "",
                "valid_until": c.get("valid_until") or "",
            }
            # 同一本其他部门证书不重复追加
            if cert not in main["other_certs"]:
                main["other_certs"].append(cert)
            # 不重复信息互补：主行缺的字段用其他部门记录补上
            for f in fill_fields:
                if not main.get(f) and c.get(f):
                    main[f] = c[f]
            # 身份证号：若其他部门记录带完整 18 位，优先使用完整号码覆盖住建厅的脱敏值
            if c.get("id_card") and _IDCARD_RE.match(str(c.get("id_card"))):
                main["id_card"] = c["id_card"]
            if c.get("is_legal_rep"):
                main["is_legal_rep"] = True
            main["merged_from"] = "住建厅+其他部门"
        else:
            c["merged_from"] = "仅其他部门"
            extra_rows.append(c)
    return primary + extra_rows


def _parse_archive_item(item: dict) -> dict:
    """把办结历史里的 sxmc（如“企业名称由“X”变更为“Y”；…”）拆成结构化变更项。"""
    summary = item.get("sxmc") or ""
    changes: list[dict] = []
    for seg in re.split(r"[；;]", summary):
        seg = seg.strip().strip("；; ")
        m = re.match(r"^(.+?)由[“\"](.*?)[”\"]变更为[“\"](.*?)[”\"]$", seg)
        if not m:
            continue
        field = m.group(1).strip()
        if "电话" in field:  # 联系电话不属于有用信息，剔除
            continue
        changes.append({"field": field, "before": m.group(2), "after": m.group(3)})
    return {
        "type": item.get("sqlx"),
        "date": _fmt_date(item.get("bjsj")),
        "cert_no": item.get("certNoDisplay"),
        "before_count": item.get("beforeCount"),
        "after_count": item.get("afterCount"),
        "changes": changes,
        "summary": summary or None,
    }


# ---------------------------------------------------------------------------
# 客户端
# ---------------------------------------------------------------------------
class HnClient:
    """带验证码识别、限流退避、结果清洗的抓取客户端（进程内线程安全）。"""

    def __init__(
        self,
        interval: float | None = None,
        timeout: float | None = None,
        max_429_retries: int | None = None,
        ocr_retries: int | None = None,
    ) -> None:
        self.interval = float(interval if interval is not None else os.getenv("HN_REQUEST_INTERVAL", "1.0"))
        self.timeout = float(timeout if timeout is not None else os.getenv("HN_TIMEOUT", "25"))
        self.max_429 = int(max_429_retries if max_429_retries is not None else os.getenv("HN_MAX_RETRIES", "4"))
        self.ocr_retries = int(ocr_retries if ocr_retries is not None else os.getenv("HN_OCR_RETRIES", "8"))

        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": UA,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "zh-CN,zh;q=0.9",
                "Referer": BASE_URL + "/",
            }
        )
        self._ocr = None
        self._ocr_fn = None  # 可选外部识别函数（主程序传入远程 OCR + 本地兜底），不传则只用本地 ddddocr
        self._token_ready = False
        self._lock = threading.RLock()
        self._last_ts = 0.0
        self.should_cancel = None  # 可选取消回调：由调用方注入，内部长等待/请求前调用

    # ---------- 底层：节流 / 验证码 / 请求 ----------
    def _check_cancel(self) -> None:
        fn = getattr(self, "should_cancel", None)
        if callable(fn):
            fn()

    def _sleep(self, seconds: float) -> None:
        """可被取消回调打断的等待（回调可抛 BaseException 中断整个抓取）。"""
        end = time.monotonic() + max(0.0, float(seconds))
        while True:
            self._check_cancel()
            remain = end - time.monotonic()
            if remain <= 0:
                return
            time.sleep(min(0.2, remain))

    def _throttle(self) -> None:
        self._check_cancel()
        now = time.monotonic()
        wait = self.interval - (now - self._last_ts)
        if wait > 0:
            self._sleep(wait)
        self._last_ts = time.monotonic()

    def _recognize(self, img: bytes) -> str:
        fn = getattr(self, "_ocr_fn", None)
        if callable(fn):
            try:
                text = fn(img)
                text = re.sub(r"[^0-9a-zA-Z]", "", text or "")
                if text:
                    return text
            except Exception as exc:  # noqa: BLE001
                log.warning("外部验证码 OCR 异常，回退本地识别: %s", exc)
        if self._ocr is None:
            import ddddocr  # 延迟加载，避免启动时耗时

            self._ocr = ddddocr.DdddOcr(show_ad=False)
        try:
            text = self._ocr.classification(img)
        except Exception as exc:  # noqa: BLE001
            log.warning("验证码 OCR 异常: %s", exc)
            return ""
        return re.sub(r"[^0-9a-zA-Z]", "", text or "")

    def _refresh_token(self) -> None:
        """重新走一遍验证码流程，拿到可用的会话令牌。

        验证码接口返回 429 时直接快速失败并进入短时冷却，不再连续重试轰炸已被限流的接口。
        """
        remain = _captcha_cooldown_remaining()
        if remain > 0:
            raise RateLimitError(_captcha_rate_limit_message())
        last_err = ""
        for attempt in range(1, self.ocr_retries + 1):
            self._check_cancel()
            self._throttle()
            try:
                page = self.session.get(
                    BASE_URL + "/company/toYzm",
                    timeout=self.timeout,
                    headers={"Referer": BASE_URL + "/"},
                )
                if page.status_code == 429:
                    _block_captcha_endpoint()
                    raise RateLimitError(_captcha_rate_limit_message())
            except requests.RequestException as exc:
                last_err = f"打开验证码页失败: {exc}"
                self._sleep(1.5)
                continue

            self._throttle()
            try:
                cap = self.session.get(
                    BASE_URL + "/captcha/captchaImage1",
                    params={"timestamp": int(time.time() * 1000)},
                    timeout=self.timeout,
                    headers={"Referer": BASE_URL + "/company/toYzm"},
                )
            except requests.RequestException as exc:
                last_err = f"获取验证码图片失败: {exc}"
                continue

            if cap.status_code == 429:
                _block_captcha_endpoint()
                raise RateLimitError(_captcha_rate_limit_message())
            if cap.status_code != 200 or not cap.content:
                last_err = f"验证码图片 HTTP {cap.status_code}"
                continue

            code = self._recognize(cap.content)
            if len(code) < 4:
                last_err = f"验证码识别结果无效: {code!r}"
                continue

            self._throttle()
            try:
                r = self.session.get(
                    BASE_URL + "/setToken",
                    params={"validateCode": code},
                    timeout=self.timeout,
                    headers={
                        "X-Requested-With": "XMLHttpRequest",
                        "Referer": BASE_URL + "/company/toYzm",
                    },
                )
                if r.status_code == 429:
                    _block_captcha_endpoint()
                    raise RateLimitError(_captcha_rate_limit_message())
                payload = r.json()
            except RateLimitError:
                raise
            except Exception as exc:  # noqa: BLE001
                last_err = f"提交验证码失败: {exc}"
                continue

            if isinstance(payload, dict) and payload.get("code") == 0:
                self._token_ready = True
                log.info("验证码校验通过（第 %s 次尝试，识别=%s）", attempt, code)
                return
            last_err = f"验证码校验未通过: {payload}"

        raise CaptchaError(f"验证码自动识别/校验失败（{self.ocr_retries} 次）: {last_err}")

    def _api(self, method: str, path: str, *, params: dict | None = None, data: dict | None = None) -> Any:
        """调用需要验证码会话的 JSON 接口，自带 3303 重新过码与 429 退避。"""
        url = BASE_URL + path
        rate_hits = 0
        token_refreshes = 0
        net_retries = 0

        if not self._token_ready:
            self._refresh_token()

        while True:
            self._check_cancel()
            self._throttle()
            headers = {
                "X-Requested-With": "XMLHttpRequest",
                "Referer": BASE_URL + "/company/enterpriseDetail",
                "Accept": "application/json, text/javascript, */*; q=0.01",
            }
            try:
                if method == "GET":
                    resp = self.session.get(url, params=params, headers=headers, timeout=self.timeout)
                else:
                    resp = self.session.post(url, params=params, data=data, headers=headers, timeout=self.timeout)
            except requests.RequestException as exc:
                net_retries += 1
                if net_retries > 3:
                    raise HnError(f"接口请求失败: {exc}") from exc
                self._sleep(2 * net_retries)
                continue

            try:
                payload: Any = resp.json()
            except ValueError:
                payload = None

            # 1) 验证码会话失效：400 + message=3303
            if resp.status_code == 400 and isinstance(payload, dict) and str(payload.get("message")) == "3303":
                token_refreshes += 1
                if token_refreshes > 3:
                    raise CaptchaError("验证码会话反复失效（3303）")
                log.info("验证码会话失效(3303)，重新过码…")
                self._token_ready = False
                self._refresh_token()
                continue

            # 2) 站内限流：HTTP 200 + code=500 + “访问异常:429 …”
            msg = str(payload.get("msg") or "") if isinstance(payload, dict) else ""
            if resp.status_code == 429 or ("429" in msg and "访问异常" in msg):
                rate_hits += 1
                if rate_hits > self.max_429:
                    raise RateLimitError(f"站点限流(429)，已重试 {self.max_429} 次: {msg}")
                wait = min(4 * (2 ** (rate_hits - 1)), 30)
                log.warning("触发站点限流，等待 %ss 后重试 (%s/%s)", wait, rate_hits, self.max_429)
                self._sleep(wait)
                continue

            if resp.status_code >= 500:
                net_retries += 1
                if net_retries > 3:
                    raise HnError(f"接口服务端错误 HTTP {resp.status_code}")
                self._sleep(2 * net_retries)
                continue

            if resp.status_code != 200 or payload is None:
                raise HnError(f"接口异常 HTTP {resp.status_code}: {resp.text[:200]}")

            return payload

    def _get_html(self, path: str, params: dict | None = None, retries: int = 3) -> str:
        last_err = ""
        for i in range(retries + 1):
            self._check_cancel()
            self._throttle()
            try:
                r = self.session.get(BASE_URL + path, params=params, timeout=self.timeout)
                if r.status_code == 200:
                    return r.text
                last_err = f"HTTP {r.status_code}"
            except requests.RequestException as exc:
                last_err = str(exc)
            if i < retries:
                self._sleep(1.5 * (i + 1))
        raise HnError(f"页面获取失败 {path}: {last_err}")

    def _fetch_list(
        self,
        path: str,
        *,
        data: dict | None = None,
        params: dict | None = None,
        method: str = "POST",
        page_size: int = 100,
        max_pages: int = 20,
    ) -> tuple[list[dict], int]:
        """按 pageNum/pageSize 翻页取全量列表。"""
        rows: list[dict] = []
        total = 0
        page = 1
        while page <= max_pages:
            payload = dict(data or {})
            payload["pageNum"] = str(page)
            payload["pageSize"] = str(page_size)
            if method == "GET":
                q = dict(params or {})
                q.update(payload)
                j = self._api("GET", path, params=q)
            else:
                j = self._api("POST", path, params=params, data=payload)
            batch = j.get("rows") or []
            total = int(j.get("total") or 0)
            rows.extend(batch)
            if not batch or len(rows) >= total or len(batch) < page_size:
                break
            page += 1
        return rows, total

    # ---------- 公开方法 ----------
    def search(self, keyword: str | None = None, code: str | None = None, page: int = 1, page_size: int = 10) -> dict:
        """按企业名称/统一社会信用代码搜索企业列表。"""
        data = {
            "certType": "",
            "aptScope": "",
            "corpName": keyword or "",
            "corpCode": code or "",
            "legalMan": "",
            "nameOrCode": "",
            "pageNum": str(page),
            "pageSize": str(page_size),
        }
        with self._lock:
            j = self._api("POST", "/company/list", data=data)
        rows = j.get("rows") or []
        debug_raw = bool(os.getenv("HN_DEBUG_RAW"))
        out = []
        for r in rows:
            cap = r.get("regprin")
            try:
                cap = float(cap) if cap not in (None, "") else None
                if cap is not None and cap.is_integer():
                    cap = int(cap)
            except (TypeError, ValueError):
                pass
            item = {
                "corpcode": r.get("corpCode") or r.get("corpcode"),
                "corpname": r.get("corpName") or r.get("corpname"),
                "legal_rep": r.get("legalMan") or r.get("legalman"),
                "city": r.get("nameStr"),
                "address": r.get("address"),
                "registered_capital_wan": cap,
                "is_construction": str(r.get("jzyFlag")) == "1",
            }
            if debug_raw:
                item["raw"] = _clean_row(r)
            out.append(item)
        return {"total": int(j.get("total") or 0), "rows": out}

    def get_company(self, corpcode: str, corpname: str | None = None, raw: bool = False,
                    prefetched: dict | None = None) -> dict:
        """抓取并返回一家企业的详尽信息。

        prefetched（2.0 可选）：由公司刷新阶段预取的详情页 basic、资质行、会话 Cookie/令牌；
        提供后会跳过重复的详情页/资质列表请求，并在令牌未过期时省去重新过验证码。
        """
        corpcode = (corpcode or "").strip()
        if not corpcode:
            raise HnError("corpcode 不能为空")
        self._check_cancel()
        pre = prefetched or {}

        with self._lock:
            # 2.0：复用刷新阶段保存的会话与预取数据（若 Cookie/令牌过期，后续接口会收到 3303 自动重新过码）
            if pre.get("cookies"):
                try:
                    from requests.utils import cookiejar_from_dict
                    self.session.cookies.update(cookiejar_from_dict(pre.get("cookies") or {}))
                except Exception:
                    pass
            if pre.get("token_ready"):
                self._token_ready = True

            # 1) 详情页 + 基本信息
            basic_pre = pre.get("basic")
            if isinstance(basic_pre, dict) and basic_pre:
                basic = copy.deepcopy(basic_pre)
                page_name = basic.get("name") or ""
                if not isinstance(basic.get("safety_license"), dict):
                    basic["safety_license"] = {"cert_no": None, "issue_date": None, "valid_until": None, "status": None}
                if not isinstance(basic.get("attendance"), dict):
                    basic["attendance"] = {"project_manager_rate": None, "worker_rate": None}
            else:
                detail_html = self._get_html(
                    "/company/enterpriseDetail",
                    params={"corpcode": corpcode, "corpname": corpname or "", "certType": ""},
                )
                basic, page_name = parse_detail_page(detail_html)
            if not corpname:
                corpname = page_name or ""
            if not basic.get("name"):
                basic["name"] = corpname or None

            errors: dict[str, str] = {}
            raw_data: dict[str, Any] = {}

            def _as_section_error(label: str, exc: Exception) -> Exception:
                """保留错误类型，同时标明是哪个栏目失败。"""
                msg = f"抓取{label}失败：{exc}"
                if isinstance(exc, HnError):
                    return type(exc)(msg)
                return HnError(msg)

            def safe(name: str, fn: Callable[[], Any], default: Any) -> Any:
                """非核心栏目：普通异常降级为空并记入 warnings；验证码/限流异常必须终止，避免继续加重限流。"""
                try:
                    return fn()
                except (CaptchaError, RateLimitError) as exc:
                    log.warning("抓取 %s 失败（验证码/限流，终止本次获取）: %s", name, exc)
                    raise _as_section_error(name, exc) from exc
                except Exception as exc:  # noqa: BLE001
                    log.warning("抓取 %s 失败: %s", name, exc)
                    errors[name] = str(exc)
                    return default

            def core(name: str, label: str, fn: Callable[[], Any]) -> Any:
                """核心栏目：不允许静默降级为空列表，否则会把已有正确的人员/资质数据覆盖成空。"""
                try:
                    return fn()
                except (CaptchaError, RateLimitError) as exc:
                    log.warning("抓取 %s 失败（验证码/限流，终止本次获取）: %s", name, exc)
                    raise _as_section_error(label, exc) from exc
                except Exception as exc:  # noqa: BLE001
                    log.warning("抓取 %s 失败（核心栏目，终止本次获取）: %s", name, exc)
                    raise _as_section_error(label, exc) from exc

            # 2) 企业资质资格 + 证书办结档案
            qual_pre = pre.get("qual_rows")
            if qual_pre is not None and pre.get("qual_ok", True):
                qual_rows = list(qual_pre or [])
                try:
                    qual_total = int(pre.get("qual_total") or len(qual_rows))
                except Exception:
                    qual_total = len(qual_rows)
                raw_data["qualifications"] = qual_rows
            else:
                qual_rows, qual_total = core(
                    "qualifications",
                    "企业资质",
                    lambda: self._fetch_list(
                        "/companyTab/compQualificationList",
                        data={"corpcode": corpcode, "corpname": corpname},
                        page_size=200,
                    ),
                )
                raw_data["qualifications"] = qual_rows

            certs: "OrderedDict[str, dict]" = OrderedDict()
            for r in qual_rows:
                cid = r.get("certid") or ""
                if cid not in certs:
                    certs[cid] = {
                        "cert_no": cid,
                        "organ": r.get("organname"),
                        "issue_date": _fmt_date(r.get("organdate")),
                        "valid_until": _fmt_date(r.get("enddate")),
                        "items": [],
                    }
                certs[cid]["items"].append(_clean_qualification(r))

            archives: list[dict] = []
            for cid in list(certs.keys()):
                if not cid:
                    continue
                arch = safe(
                    f"archive:{cid}",
                    lambda cid=cid: self._api("POST", "/companyTab/certArchive", data={"certid": cid}),
                    {},
                )
                raw_data.setdefault("archives", {})[cid] = arch
                for item in (arch.get("data") or []):
                    archives.append(_parse_archive_item(item))

            lv_counter = Counter()
            cat_counter = Counter()
            for c in certs.values():
                for it in c["items"]:
                    lv_counter[it["level"]] += 1
                    cat_counter[it["category"]] += 1

            qualifications = {
                "total": int(qual_total or len(qual_rows)),
                "cert_count": len(certs),
                "abnormal_count": sum(1 for c in certs.values() for it in c["items"] if it["abnormal"]),
                "by_level": dict(lv_counter),
                "by_category": dict(cat_counter),
                "certs": list(certs.values()),
            }

            # 3) 在建项目 / 工程业绩
            under_rows, _ = safe(
                "under_construction",
                lambda: self._fetch_list(
                    "/companyTab/underProjectDataList",
                    params={"corpcode": corpcode},
                    data={},
                    page_size=100,
                ),
                ([], 0),
            )
            perf_rows, _ = safe(
                "performance",
                lambda: self._fetch_list(
                    "/companyTab/newprojectlist",
                    params={"corpCode": corpcode},
                    data={"tendercorpname": corpname, "prjname": "", "prjtypenum": ""},
                    page_size=100,
                ),
                ([], 0),
            )
            raw_data["under_construction"] = under_rows
            raw_data["performance"] = perf_rows

            # 4) 人员：注册人员 / 职称人员 / 三类人员 / 特种工人 / 技术工人
            reg_rows, _ = core(
                "registered_personnel",
                "注册人员",
                lambda: self._fetch_list(
                    "/companyTab/registerPersonList",
                    data={"corpcode": corpcode, "corpname": corpname, "specialtytypnum": ""},
                    # 注意：该接口 pageSize 过大（≥100）会被站点 WAF 直接返回 429，实测 10 稳定
                    page_size=10,
                ),
            )
            title_rows, _ = core(
                "title_personnel",
                "职称人员",
                lambda: self._fetch_list(
                    "/companyTab/zyjsryPersonListPlus",
                    data={"corpCode": corpcode, "personName": "", "idCard": ""},
                    page_size=100,
                ),
            )
            three_rows_0, three_total_0 = core(
                "three_types",
                "三类人员（住建厅）",
                lambda: self._fetch_list(
                    "/companyTab/threePersonListPlus",
                    data={"szqyxydm": corpcode, "szqy": corpname, "xm": "", "zsbh": "", "dataType": "0"},
                    page_size=100,
                ),
            )
            three_rows_1, three_total_1 = core(
                "three_types_other_dept",
                "三类人员（其他部门）",
                lambda: self._fetch_list(
                    "/companyTab/threePersonListPlus",
                    data={"szqyxydm": corpcode, "szqy": corpname, "xm": "", "zsbh": "", "dataType": "1"},
                    page_size=100,
                ),
            )
            tz_rows, _ = core(
                "special_workers",
                "特种工人",
                lambda: self._fetch_list(
                    "/companyTab/tzgrPersonListPlus",
                    data={"corpCode": corpcode, "szqy": corpname, "xm": "", "zsbh": ""},
                    page_size=100,
                ),
            )
            js_rows, _ = core(
                "technical_workers",
                "技术工人",
                lambda: self._fetch_list(
                    "/companyTab/jsgrPersonListPlus",
                    data={"corpCode": corpcode, "personName": "", "certNum": ""},
                    page_size=100,
                ),
            )
            raw_data["registered_personnel"] = reg_rows
            raw_data["title_personnel"] = title_rows
            raw_data["three_types"] = three_rows_0 + three_rows_1
            raw_data["special_workers"] = tz_rows
            raw_data["technical_workers"] = js_rows

            three_all = _merge_three_lists(three_rows_0, three_rows_1)

            # 5) 信用：良好信息 / 不良信息 / 黑名单
            good_rows, _ = safe(
                "good_credit",
                lambda: self._fetch_list(
                    "/companyTab/corpGoodCreditList",
                    data={"corpcode": corpcode, "corpname": corpname},
                    page_size=100,
                ),
                ([], 0),
            )
            bad_rows, _ = safe(
                "bad_credit",
                lambda: self._fetch_list(
                    "/companyTab/corpBadCreditList",
                    data={"corpcode": corpcode, "corpname": corpname},
                    page_size=100,
                ),
                ([], 0),
            )
            black_rows, black_total = safe(
                "blacklist",
                lambda: self._fetch_list(
                    "/companyTab/corpBlackList",
                    params={"corpcode": corpcode, "corpname": corpname},
                    method="GET",
                    page_size=100,
                ),
                ([], 0),
            )
            raw_data["good_credit"] = good_rows
            raw_data["bad_credit"] = bad_rows
            raw_data["blacklist"] = black_rows

            result: dict[str, Any] = {
                "ok": True,
                "source": f"{BASE_URL}/company/enterpriseDetail?corpcode={corpcode}",
                "fetched_at": datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S"),
                "basic": basic,
                "qualifications": qualifications,
                "archives": archives,
                "projects": {
                    "under_construction": [_clean_row(r) for r in under_rows],
                    "performance": [_clean_row(r) for r in perf_rows],
                },
                "persons": {
                    "three_types": three_all,
                    "registered": [_clean_row(r) for r in reg_rows],
                    "titles": [_clean_row(r) for r in title_rows],
                    "special_workers": [_clean_row(r) for r in tz_rows],
                    "technical_workers": [_clean_row(r) for r in js_rows],
                },
                "credit": {
                    "good": [_clean_row(r) for r in good_rows],
                    "bad": [_clean_row(r) for r in bad_rows],
                    "blacklist": [_clean_row(r) for r in black_rows],
                },
                "summary": {
                    "资质项数": len(qual_rows),
                    "资质证书数": len(certs),
                    "资质异常标注数": qualifications["abnormal_count"],
                    "在建项目": len(under_rows),
                    "工程业绩": len(perf_rows),
                    "三类人员": len(three_all),
                    "注册人员": len(reg_rows),
                    "职称人员": len(title_rows),
                    "特种工人": len(tz_rows),
                    "技术工人": len(js_rows),
                    "良好信息": len(good_rows),
                    "不良信息": len(bad_rows),
                    "黑名单记录": len(black_rows),
                },
            }
            if errors:
                result["warnings"] = errors
            if raw:
                result["_raw"] = raw_data
            return result