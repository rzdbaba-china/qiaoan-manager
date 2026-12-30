# -*- coding: utf-8 -*-
"""河南省建筑市场监管平台「任职信息异常的注册人员」名单（/site/sysCms/regPeersonError）

列表接口：POST /tBRegPerson/tbregpersonlisterror （pageNum / pageSize，pageSize 只能 10，>10 被 WAF 429）
验证码：GET /company/toYzm → /captcha/captchaImage1 → OCR → /setToken?validateCode=xxx
名单页数多（约 330+ 页）：逐页慢速拉取、自动过码、遇 3303 重新过码、遇 429 退避，可断点续跑。
拉完后与已售公司按「注册单位」名称比对，命中写入 anomaly_hits 并提醒新命中。
"""
from __future__ import annotations

import json
import random
import re
import threading
import time
from datetime import datetime
from typing import Any, Callable, Optional

import requests

from .. import config, db, fields
from .hngcjs import OcrClient, norm_date, make_ocr

PATH_LIST = "/tBRegPerson/tbregpersonlisterror"
BUILDER_TYPES = ("81", "82")
SPECIALTY_LABELS = {
    "1": "一级注册建筑师", "2": "二级注册建筑师", "11": "一级注册结构工程师", "12": "二级注册结构师",
    "21": "注册土木工程师（岩土）", "22": "注册土木工程师（港口与航道工程）",
    "31": "注册公用设备工程师（暖通空调）", "32": "注册公用设备工程师（给水排水）",
    "33": "注册公用设备工程师（动力）", "41": "注册电气工程师（发输变电）",
    "42": "注册电气工程师（供配电）", "61": "注册化工工程师", "71": "注册监理工程师",
    "81": "一级注册建造师", "82": "二级注册建造师",
    "91": "一级注册造价工程师", "92": "二级注册造价工程师",
}


class AnomalyError(Exception):
    pass


class CaptchaExpired(AnomalyError):
    pass


class Blocked429(AnomalyError):
    pass


class AnomalyFetcher:
    def __init__(self, cfg: dict, ocr: Optional[OcrClient] = None, log_fn: Optional[Callable[[str], None]] = None):
        self.cfg = cfg or {}
        self.ocr = ocr or OcrClient()
        self._log_fn = log_fn
        self.s = requests.Session()
        self.s.headers.update({
            "User-Agent": config.HN_UA,
            "Accept-Language": "zh-CN,zh;q=0.9",
            "X-Requested-With": "XMLHttpRequest",
        })
        self.token_ready = False
        self.page_size = 10  # 平台 WAF 限制，固定 10
        self.timeout = float(self.cfg.get("page_timeout", 30))

    def log(self, msg: str) -> None:
        if self._log_fn:
            try:
                self._log_fn(msg)
            except Exception:
                pass
        try:
            from .. import config as _c
            with open(_c.LOG_DIR / "anomaly.log", "a", encoding="utf-8") as f:
                f.write("%s %s\n" % (config.now_str(), msg))
        except Exception:
            pass

    def warm(self) -> None:
        try:
            self.s.get(config.HN_BASE + "/", timeout=self.timeout)
        except Exception as exc:  # noqa: BLE001
            self.log("打开平台首页失败：%s" % str(exc)[:80])

    def solve_captcha(self) -> bool:
        retries = int(self.cfg.get("captcha_retries", 10))
        interval = float(self.cfg.get("captcha_interval", 1.5))
        last = ""
        for attempt in range(1, retries + 1):
            try:
                self.s.get(config.HN_BASE + "/company/toYzm", timeout=self.timeout,
                           headers={"Referer": config.HN_BASE + "/"})
                time.sleep(0.4)
                cap = self.s.get(
                    config.HN_BASE + "/captcha/captchaImage1",
                    params={"timestamp": int(time.time() * 1000)},
                    timeout=self.timeout,
                    headers={"Referer": config.HN_BASE + "/company/toYzm"},
                )
                if cap.status_code == 429:
                    last = "验证码接口 429"
                    time.sleep(min(60, 5 * attempt))
                    continue
                if cap.status_code != 200 or not cap.content:
                    last = "验证码图片 HTTP %s" % cap.status_code
                    time.sleep(interval)
                    continue
                code = self.ocr.recognize(cap.content)
                if len(code) < 4:
                    last = "识别结果无效 %r" % code
                    time.sleep(interval)
                    continue
                t = self.s.get(
                    config.HN_BASE + "/setToken",
                    params={"validateCode": code},
                    timeout=self.timeout,
                    headers={"X-Requested-With": "XMLHttpRequest", "Referer": config.HN_BASE + "/company/toYzm"},
                )
                if '"code":0' in t.text.replace(" ", ""):
                    self.token_ready = True
                    self.log("验证码通过（第 %d 次尝试）" % attempt)
                    return True
                last = "校验未通过: %s" % t.text[:80]
            except Exception as exc:  # noqa: BLE001
                last = "异常: %s" % str(exc)[:80]
            time.sleep(interval)
        self.token_ready = False
        raise AnomalyError("验证码自动识别失败（%d 次）：%s" % (retries, last))

    def fetch_page(self, page: int, extra: Optional[dict] = None) -> tuple[list[dict], int]:
        """取一页。3303 → CaptchaExpired；429 → Blocked429；其它失败 → AnomalyError。"""
        data = {"pageNum": page, "pageSize": self.page_size}
        if extra:
            data.update(extra)
        headers = {"Referer": config.HN_BASE + "/site/sysCms/regPeersonError"}
        try:
            r = self.s.post(config.HN_BASE + PATH_LIST, data=data, headers=headers, timeout=self.timeout)
        except Exception as exc:  # noqa: BLE001
            raise AnomalyError("网络异常：%s" % str(exc)[:100])
        text = r.text or ""
        compact = text.replace(" ", "")
        if r.status_code == 400 and ("3303" in compact or '"message":"3303"' in compact):
            raise CaptchaExpired("验证码会话失效(3303)")
        if r.status_code == 429 or ("429" in compact and ("访问异常" in compact or "TOO_MANY" in compact)):
            raise Blocked429("平台限流(429)")
        if r.status_code != 200:
            raise AnomalyError("HTTP %s: %s" % (r.status_code, text[:120]))
        try:
            j = r.json()
        except Exception:
            raise AnomalyError("返回非 JSON：%s" % text[:120])
        if isinstance(j, dict) and j.get("message") == "3303":
            raise CaptchaExpired("验证码会话失效(3303)")
        if isinstance(j, dict) and "429" in str(j.get("msg") or ""):
            raise Blocked429(str(j.get("msg"))[:100])
        return (j.get("rows") or []), int(j.get("total") or 0)


def _row_to_record(r: dict, seen_at: str) -> dict:
    return {
        "id": str(r.get("id") or ""),
        "personname": (r.get("personname") or "").strip(),
        "specialtytypnum": str(r.get("specialtytypnum") or ""),
        "corpname": (r.get("corpname") or "").strip(),
        "zczy": (r.get("zczy") or "").replace(",", "、"),
        "stampnum": (r.get("stampnum") or "").strip(),
        "label_reasons": (r.get("labelReasons") or r.get("labelreasons") or "").strip(),
        "effectdate": norm_date(r.get("effectdate")),
        "idcard18": (r.get("idcard18") or "").strip(),
        "certnum": (r.get("certnum") or "").strip(),
        "score": str(r.get("score") or ""),
        "seen_at": seen_at,
    }


def _upsert_records(conn, records: list[dict]) -> int:
    n = 0
    now = config.now_str()
    for rec in records:
        if not rec["id"]:
            continue
        conn.execute(
            "INSERT INTO anomaly_records(id, personname, specialtytypnum, corpname, zczy, stampnum, label_reasons, "
            "effectdate, idcard18, certnum, score, first_seen_at, last_seen_at, active) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,1) "
            "ON CONFLICT(id) DO UPDATE SET personname=excluded.personname, specialtytypnum=excluded.specialtytypnum, "
            "corpname=excluded.corpname, zczy=excluded.zczy, stampnum=excluded.stampnum, "
            "label_reasons=excluded.label_reasons, effectdate=excluded.effectdate, idcard18=excluded.idcard18, "
            "certnum=excluded.certnum, score=excluded.score, last_seen_at=excluded.last_seen_at, active=1",
            (rec["id"], rec["personname"], rec["specialtytypnum"], rec["corpname"], rec["zczy"], rec["stampnum"],
             rec["label_reasons"], rec["effectdate"], rec["idcard18"], rec["certnum"], rec["score"],
             rec["seen_at"] or now, rec["seen_at"] or now),
        )
        n += 1
    return n


def rebuild_hits(conn, notify_new: bool = False) -> dict:
    """按公司名称（归一化）重建命中表。返回 {total, new}。"""
    now = config.now_str()
    comps = conn.execute("SELECT id, name, COALESCE(vip,0) AS vip FROM companies").fetchall()
    name_map: dict[str, list[int]] = {}
    vip_ids: set[int] = set()
    for c in comps:
        if c["vip"]:
            vip_ids.add(int(c["id"]))
        key = fields.normalize_company_name(c["name"] or "")
        if key:
            name_map.setdefault(key, []).append(int(c["id"]))
    anoms = conn.execute("SELECT id, corpname, personname FROM anomaly_records WHERE active=1").fetchall()
    matched: dict[tuple[str, int], dict] = {}
    for a in anoms:
        key = fields.normalize_company_name(a["corpname"] or "")
        if not key:
            continue
        for cid in name_map.get(key, []):
            matched[(a["id"], cid)] = {"personname": a["personname"], "corpname": a["corpname"]}
    existing = {}
    for h in conn.execute("SELECT anomaly_id, company_id FROM anomaly_hits").fetchall():
        existing[(h["anomaly_id"], h["company_id"])] = True
    new_keys = [k for k in matched if k not in existing]
    for k in new_keys:
        conn.execute(
            "INSERT INTO anomaly_hits(anomaly_id, company_id, is_new, acknowledged, first_matched_at, last_matched_at) "
            "VALUES(?,?,1,0,?,?)",
            (k[0], k[1], now, now),
        )
    for k in existing:
        if k not in matched:
            conn.execute("DELETE FROM anomaly_hits WHERE anomaly_id=? AND company_id=?", (k[0], k[1]))
        else:
            conn.execute("UPDATE anomaly_hits SET last_matched_at=? WHERE anomaly_id=? AND company_id=?", (now, k[0], k[1]))
    if notify_new and new_keys:
        names = []
        for k in new_keys[:10]:
            m = matched[k]
            names.append("%s（%s）" % (m.get("personname") or "", m.get("corpname") or ""))
        title = "异常人员名单新命中 %d 条" % len(new_keys)
        content = "；".join(names) + ("…" if len(new_keys) > 10 else "")
        conn.execute(
            "INSERT INTO notifications(kind, title, content, level, is_read, created_at) VALUES(?,?,?,?,0,?)",
            ("anomaly", title, content[:2000], "warning", now),
        )
        # VIP 客户组命中：单独发一条更高优先级的提醒（主页也会置顶提示）
        vcfg = db.get_settings().get("vip") or {}
        vip_names = []
        for k in new_keys:
            if k[1] in vip_ids:
                m = matched[k]
                vip_names.append("%s（%s）" % (m.get("personname") or "", m.get("corpname") or ""))
        if vip_names and vcfg.get("notify_anomaly", True):
            conn.execute(
                "INSERT INTO notifications(kind, title, content, level, is_read, created_at) VALUES(?,?,?,?,0,?)",
                ("vip", "VIP客户组异常名单命中 %d 条" % len(vip_names),
                 ("；".join(vip_names[:10]) + ("…" if len(vip_names) > 10 else ""))[:2000], "error", now),
            )
    return {"total": len(matched), "new": len(new_keys)}


PROGRESS_KEY = "anomaly_progress"


def get_progress() -> dict:
    return db.kv_get(PROGRESS_KEY, {}) or {}


def clear_progress() -> None:
    db.kv_set(PROGRESS_KEY, {})


def sync_anomaly(settings: dict, log_fn: Optional[Callable[[str], None]] = None,
                 should_stop: Optional[Callable[[], bool]] = None,
                 should_pause: Optional[Callable[[], bool]] = None,
                 resume: bool = True) -> dict:
    """同步异常人员名单。支持断点续跑（进度存 kv_store）。"""
    cfg = dict((settings or {}).get("anomaly") or {})
    started_wall = config.now_str()
    fetcher = AnomalyFetcher(cfg, ocr=make_ocr(settings), log_fn=log_fn)
    fetcher.warm()

    progress = get_progress() if resume else {}
    if progress.get("next_page") and progress.get("total_pages"):
        start_page = int(progress["next_page"])
        total_pages = int(progress["total_pages"])
        run_started = progress.get("run_started") or started_wall
        fetched = int(progress.get("fetched") or 0)
        fetcher.log("从上次进度继续：第 %d/%d 页（已抓 %d 条）" % (start_page, total_pages, fetched))
    else:
        start_page = 1
        total_pages = 0
        run_started = started_wall
        fetched = 0

    max_pages = int(cfg.get("max_pages_per_run") or 400)
    page_interval = float(cfg.get("page_interval", 2.5))
    page_jitter = float(cfg.get("page_jitter", 1.0))
    rest_every = int(cfg.get("rest_every_pages", 40) or 0)
    rest_seconds = float(cfg.get("rest_seconds", 45))
    on_3303 = float(cfg.get("on_3303_wait", 5))
    on_429 = float(cfg.get("on_429_wait", 60))
    on_429_max = float(cfg.get("on_429_max_wait", 300))
    captcha_retries = int(cfg.get("captcha_retries", 10))

    def _sleep_interruptible(sec: float) -> bool:
        """返回 False 表示被停止。"""
        end = time.monotonic() + sec
        while time.monotonic() < end:
            if should_stop and should_stop():
                return False
            while should_pause and should_pause() and not (should_stop and should_stop()):
                time.sleep(1.0)
            time.sleep(min(0.5, max(0.0, end - time.monotonic())))
        return not (should_stop and should_stop())

    pages_this_run = 0
    captcha_solves = 0
    last_error = ""
    try:
        if not fetcher.token_ready:
            fetcher.solve_captcha()
            captcha_solves += 1
        page = start_page
        while True:
            if total_pages and page > total_pages:
                break
            if pages_this_run >= max_pages:
                break
            if should_stop and should_stop():
                _save_progress(page, total_pages, fetched, run_started, "已手动停止")
                return {"complete": False, "cancelled": True, "page": page, "total_pages": total_pages,
                        "fetched": fetched, "message": "已停止，进度已保存（第 %d 页）" % page}
            while should_pause and should_pause() and not (should_stop and should_stop()):
                time.sleep(1.0)

            # ---- 取一页（带 3303 / 429 / 网络重试）----
            rows = None
            total = 0
            c_retry = 0
            b_retry = 0
            n_retry = 0
            while True:
                try:
                    rows, total = fetcher.fetch_page(page)
                    break
                except CaptchaExpired:
                    c_retry += 1
                    if c_retry > captcha_retries:
                        raise AnomalyError("验证码会话反复失效（3303），已重试 %d 次" % captcha_retries)
                    fetcher.log("验证码会话失效(3303)，等待 %.0f 秒后重新过码（第 %d 页）…" % (on_3303, page))
                    if not _sleep_interruptible(on_3303):
                        _save_progress(page, total_pages, fetched, run_started, "已停止")
                        return {"complete": False, "cancelled": True, "page": page, "total_pages": total_pages, "fetched": fetched}
                    fetcher.token_ready = False
                    fetcher.solve_captcha()
                    captcha_solves += 1
                except Blocked429:
                    b_retry += 1
                    wait = min(on_429_max, on_429 * (2 ** (b_retry - 1))) * random.uniform(0.9, 1.15)
                    fetcher.log("触发平台限流(429)，等待 %.0f 秒后重试（第 %d 页，第 %d 次）" % (wait, page, b_retry))
                    if not _sleep_interruptible(wait):
                        _save_progress(page, total_pages, fetched, run_started, "已停止")
                        return {"complete": False, "cancelled": True, "page": page, "total_pages": total_pages, "fetched": fetched}
                except AnomalyError as exc:
                    n_retry += 1
                    last_error = str(exc)[:150]
                    if n_retry > 3:
                        raise
                    if not _sleep_interruptible(5 * n_retry):
                        _save_progress(page, total_pages, fetched, run_started, "已停止")
                        return {"complete": False, "cancelled": True, "page": page, "total_pages": total_pages, "fetched": fetched}

            if page == 1 or not total_pages:
                total_pages = max(1, (total + 10 - 1) // 10)
            recs = [_row_to_record(r, run_started) for r in rows]
            with db.get_db() as conn:
                _upsert_records(conn, recs)
            fetched += len(recs)
            pages_this_run += 1
            page += 1
            _save_progress(page, total_pages, fetched, run_started, "")
            if pages_this_run == 1 or page % 10 == 0 or page > total_pages:
                fetcher.log("第 %d/%d 页完成：本页 %d 条，累计 %d 条" % (page - 1, total_pages, len(recs), fetched))
            if rest_every and pages_this_run % rest_every == 0 and page <= total_pages:
                fetcher.log("已连续抓取 %d 页，长休息 %.0f 秒…" % (pages_this_run, rest_seconds))
                if not _sleep_interruptible(rest_seconds):
                    _save_progress(page, total_pages, fetched, run_started, "已停止")
                    return {"complete": False, "cancelled": True, "page": page, "total_pages": total_pages, "fetched": fetched}
            if page <= total_pages:
                if not _sleep_interruptible(page_interval + random.uniform(0, max(0.0, page_jitter))):
                    _save_progress(page, total_pages, fetched, run_started, "已停止")
                    return {"complete": False, "cancelled": True, "page": page, "total_pages": total_pages, "fetched": fetched}
    except Exception as exc:  # noqa: BLE001
        last_error = str(exc)[:200]
        fetcher.log("同步中断：%s" % last_error)
        _save_progress(locals().get("page", start_page), total_pages, fetched, run_started, last_error)
        with db.get_db() as conn:
            conn.execute("UPDATE anomaly_sync_state SET last_error=?, last_run_at=? WHERE id=1", (last_error, config.now_str()))
        return {"complete": False, "error": last_error, "page": locals().get("page", start_page),
                "total_pages": total_pages, "fetched": fetched, "captcha_solves": captcha_solves}

    # ---- 收尾 ----
    complete = total_pages > 0 and page > total_pages
    with db.get_db() as conn:
        if complete:
            # 本轮没有再见到的记录 → 不再处于异常状态
            conn.execute("UPDATE anomaly_records SET active=0 WHERE last_seen_at < ?", (run_started,))
            hits = rebuild_hits(conn, notify_new=True)
            conn.execute(
                "UPDATE anomaly_sync_state SET last_run_at=?, last_complete_at=?, last_total=?, last_error='', "
                "pages_done=0, total_pages=0 WHERE id=1",
                (config.now_str(), config.now_str(), fetched),
            )
        else:
            hits = rebuild_hits(conn, notify_new=False)
            conn.execute("UPDATE anomaly_sync_state SET last_run_at=?, pages_done=?, total_pages=?, last_total=? WHERE id=1",
                         (config.now_str(), page - 1, total_pages, fetched))
    # 注意：以下日志/进度写入必须放在上面的 with 块之外，否则会与同一线程持有的写事务死锁（busy_timeout 30 秒）
    if complete:
        clear_progress()
        msg = "同步完成：共 %d 页 / %d 条记录，验证码过码 %d 次；命中我司已售公司 %d 条（新增 %d 条）" % (
            total_pages, fetched, captcha_solves, hits["total"], hits["new"])
        fetcher.log(msg)
        return {"complete": True, "pages": total_pages, "fetched": fetched, "hits_total": hits["total"],
                "hits_new": hits["new"], "captcha_solves": captcha_solves, "message": msg}
    msg = "本轮抓取到第 %d/%d 页（累计 %d 条），进度已保存，下次将继续；当前命中 %d 条" % (
        page - 1, total_pages, fetched, hits["total"])
    fetcher.log(msg)
    return {"complete": False, "page": page, "total_pages": total_pages, "fetched": fetched,
            "hits_total": hits["total"], "hits_new": hits["new"], "captcha_solves": captcha_solves,
            "message": msg}


def _save_progress(next_page: int, total_pages: int, fetched: int, run_started: str, error: str) -> None:
    db.kv_set(PROGRESS_KEY, {
        "next_page": int(next_page), "total_pages": int(total_pages or 0), "fetched": int(fetched),
        "run_started": run_started, "updated_at": config.now_str(), "error": error or "",
    })


def quick_search_by_company(corpname: str, settings: dict, log_fn=None, should_stop=None) -> dict:
    """按注册单位名称过滤查询（用于单公司快速核对，不必等全量拉完）。"""
    cfg = dict((settings or {}).get("anomaly") or {})
    fetcher = AnomalyFetcher(cfg, ocr=make_ocr(settings), log_fn=log_fn)
    fetcher.warm()
    extra = {"corpname": corpname}
    fetched = 0
    page = 1
    total_pages = 1
    seen_at = config.now_str()

    def _stopped() -> bool:
        return bool(should_stop and should_stop())

    def _sleep(sec: float) -> bool:
        end = time.monotonic() + max(0.0, sec)
        while time.monotonic() < end:
            if _stopped():
                return False
            time.sleep(min(0.2, max(0.0, end - time.monotonic())))
        return not _stopped()

    while page <= total_pages and page <= 60:
        if _stopped():
            return {"ok": True, "cancelled": True, "message": "已手动取消"}
        for attempt in range(6):
            if _stopped():
                return {"ok": True, "cancelled": True, "message": "已手动取消"}
            try:
                rows, total = fetcher.fetch_page(page, extra=extra)
                break
            except CaptchaExpired:
                fetcher.token_ready = False
                fetcher.solve_captcha()
            except Blocked429:
                if not _sleep(30):
                    return {"ok": True, "cancelled": True, "message": "已手动取消"}
        else:
            raise AnomalyError("按公司名查询失败（重试过多）")
        total_pages = max(1, (total + 10 - 1) // 10)
        recs = [_row_to_record(r, seen_at) for r in rows]
        # 服务端过滤若不生效（返回整库），这里再本地过滤一次
        recs = [r for r in recs if corpname and corpname in (r["corpname"] or "") or not corpname]
        with db.get_db() as conn:
            fetched += _upsert_records(conn, recs)
            if page >= total_pages:
                hits = rebuild_hits(conn, notify_new=True)
        page += 1
        if page <= total_pages:
            if not _sleep(float(cfg.get("page_interval", 2.5))):
                return {"ok": True, "cancelled": True, "message": "已手动取消"}
    return {"ok": True, "fetched": fetched, "pages": min(page - 1, total_pages),
            "message": "按公司名「%s」查询完成，匹配 %d 条" % (corpname, fetched)}


def list_anomalies(keyword: str = "", only_hits: bool = False, builders_only: bool = True,
                   page: int = 1, page_size: int = 50, company_id: Optional[int] = None,
                   ack: str = "", vip_only: bool = False) -> dict:
    page = max(1, int(page or 1))
    page_size = max(1, min(500, int(page_size or 50)))
    where, args = ["a.active=1"], []
    if builders_only:
        where.append("a.specialtytypnum IN ('81','82')")
    if keyword:
        kw = "%" + keyword.strip() + "%"
        where.append("(a.personname LIKE ? OR a.corpname LIKE ? OR a.stampnum LIKE ? OR a.zczy LIKE ? OR a.label_reasons LIKE ?)")
        args += [kw] * 5
    join = " LEFT JOIN anomaly_hits h ON h.anomaly_id=a.id LEFT JOIN companies c ON c.id=h.company_id "
    if only_hits:
        where.append("h.company_id IS NOT NULL")
    if company_id:
        where.append("h.company_id=?")
        args.append(int(company_id))
    if vip_only:
        where.append("c.vip=1")
    if ack == "new":
        where.append("h.is_new=1")
    elif ack == "ack":
        where.append("h.acknowledged=1")
    elif ack == "unack":
        where.append("(h.acknowledged=0 OR h.acknowledged IS NULL)")
    w = (" WHERE " + " AND ".join(where)) if where else ""
    base = f"FROM anomaly_records a{join}{w}"
    with db.get_db() as conn:
        total = conn.execute(f"SELECT COUNT(*) c {base}", args).fetchone()["c"]
        rows = conn.execute(
            f"SELECT a.*, h.company_id AS hit_company_id, h.is_new AS hit_is_new, h.acknowledged AS hit_ack, "
            f"h.resolution AS resolution, h.handler AS handler, h.handled_at AS handled_at, h.follow_note AS follow_note, "
            f"c.name AS company_name, COALESCE(c.vip,0) AS hit_vip {base} ORDER BY a.corpname, a.personname LIMIT ? OFFSET ?",
            args + [page_size, (page - 1) * page_size],
        ).fetchall()
    items = []
    for r in rows:
        d = dict(r)
        d["specialty_label"] = SPECIALTY_LABELS.get(d.get("specialtytypnum") or "", d.get("specialtytypnum") or "")
        d["is_hit"] = d.get("hit_company_id") is not None
        items.append(d)
    pages = max(1, (total + page_size - 1) // page_size)
    return {"items": items, "total": total, "page": page, "pages": pages, "page_size": page_size}


def stats() -> dict:
    with db.get_db() as conn:
        total = conn.execute("SELECT COUNT(*) c FROM anomaly_records WHERE active=1").fetchone()["c"]
        builders = conn.execute("SELECT COUNT(*) c FROM anomaly_records WHERE active=1 AND specialtytypnum IN ('81','82')").fetchone()["c"]
        hits = conn.execute("SELECT COUNT(*) c FROM anomaly_hits").fetchone()["c"]
        new_hits = conn.execute("SELECT COUNT(*) c FROM anomaly_hits WHERE is_new=1").fetchone()["c"]
        hit_companies = conn.execute("SELECT COUNT(DISTINCT company_id) c FROM anomaly_hits").fetchone()["c"]
        vip_hits = conn.execute("SELECT COUNT(*) c FROM anomaly_hits h JOIN companies c ON c.id=h.company_id WHERE c.vip=1").fetchone()["c"]
        state = conn.execute("SELECT * FROM anomaly_sync_state WHERE id=1").fetchone()
    progress = get_progress()
    return {
        "total": total, "builders": builders, "hits": hits, "new_hits": new_hits,
        "hit_companies": hit_companies, "vip_hits": vip_hits,
        "last_complete_at": state["last_complete_at"] if state else "",
        "last_run_at": state["last_run_at"] if state else "",
        "last_total": state["last_total"] if state else 0,
        "progress": progress,
    }


def ack_hits(ids: Optional[list[int]] = None, company_id: Optional[int] = None, all_hits: bool = False,
             resolution: str = "", handler: str = "", handled_at: str = "", follow_note: str = "") -> int:
    sets = ["acknowledged=1", "is_new=0"]
    args: list = []
    if resolution:
        sets.append("resolution=?")
        args.append(resolution[:200])
    if handler:
        sets.append("handler=?")
        args.append(handler[:100])
    if handled_at:
        sets.append("handled_at=?")
        args.append(handled_at[:40])
    elif resolution or handler:
        sets.append("handled_at=?")
        args.append(config.now_str())
    if follow_note:
        sets.append("follow_note=?")
        args.append(follow_note[:2000])
    set_sql = ", ".join(sets)
    with db.get_db() as conn:
        if all_hits:
            cur = conn.execute(f"UPDATE anomaly_hits SET {set_sql}", args)
        elif company_id:
            cur = conn.execute(f"UPDATE anomaly_hits SET {set_sql} WHERE company_id=?", args + [int(company_id)])
        elif ids:
            # ids 为异常记录 id（anomaly_records.id，字符串）
            marks = ",".join("?" for _ in ids)
            cur = conn.execute(f"UPDATE anomaly_hits SET {set_sql} WHERE anomaly_id IN ({marks})",
                               args + [str(x) for x in ids])
        else:
            return 0
        return cur.rowcount