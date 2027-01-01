# -*- coding: utf-8 -*-
"""后台任务：批量刷新公司信息、详尽信息抓取、电话查询、异常名单同步、登录态检查。

任务记录持久化在 jobs / job_items / job_logs 表，可在管理端查看进度、暂停、继续、取消。
同一类任务（refresh / detail / phone / anomaly）同一时间只允许一个在跑，避免并发请求放大触发平台风控。
"""
from __future__ import annotations

import json
import random
import threading
import time
from datetime import date, datetime
from typing import Any, Optional

from .. import config, db, fields
from .job_cancel import JobCancelled

_THREADS: dict[int, threading.Thread] = {}
_KIND_LOCKS: dict[str, threading.Lock] = {}
_LOCK = threading.Lock()
_ACTIVE_KINDS = {"refresh": "refresh", "detail": "detail", "phone": "phone", "anomaly": "anomaly"}


def _kind_lock(kind: str) -> threading.Lock:
    with _LOCK:
        if kind not in _KIND_LOCKS:
            _KIND_LOCKS[kind] = threading.Lock()
        return _KIND_LOCKS[kind]


# ---------------------------------------------------------------------------
# 基础读写
# ---------------------------------------------------------------------------
def job_log(job_id: int, line: str) -> None:
    try:
        with db.get_db() as conn:
            conn.execute("INSERT INTO job_logs(job_id, ts, line) VALUES(?,?,?)", (job_id, config.now_str(), line[:500]))
            # 每个任务只保留最近 300 条日志
            cnt = conn.execute("SELECT COUNT(*) c FROM job_logs WHERE job_id=?", (job_id,)).fetchone()["c"]
            if cnt > 300:
                conn.execute("DELETE FROM job_logs WHERE job_id=? AND id <= (SELECT id FROM job_logs WHERE job_id=? ORDER BY id DESC LIMIT 1 OFFSET 300)",
                             (job_id, job_id))
    except Exception:
        pass


def get_job(job_id: int, with_items: bool = True, with_logs: bool = True) -> Optional[dict]:
    with db.get_db() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            return None
        job = dict(row)
        try:
            job["params"] = json.loads(job.get("params_json") or "{}")
            job["result"] = json.loads(job.get("result_json") or "{}")
        except Exception:
            job["params"], job["result"] = {}, {}
        if with_items:
            job["items"] = [dict(r) for r in conn.execute(
                "SELECT ref, label, status, message, updated_at FROM job_items WHERE job_id=? ORDER BY id LIMIT 1000", (job_id,)).fetchall()]
        if with_logs:
            logs = [dict(r) for r in conn.execute(
                "SELECT ts, line FROM job_logs WHERE job_id=? ORDER BY id DESC LIMIT 150", (job_id,)).fetchall()]
            job["logs"] = list(reversed(logs))
    return job


def list_jobs(limit: int = 30) -> list[dict]:
    with db.get_db() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM jobs ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()]
    return rows


def active_job(kind: str) -> Optional[dict]:
    with db.get_db() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE kind=? AND status IN ('queued','running','paused') ORDER BY id DESC LIMIT 1", (kind,)).fetchone()
    return dict(row) if row else None


def has_running(kind: str) -> bool:
    with db.get_db() as conn:
        row = conn.execute("SELECT id FROM jobs WHERE kind=? AND status IN ('queued','running','paused') LIMIT 1", (kind,)).fetchone()
    return bool(row)


def _set_job(job_id: int, **kw) -> None:
    if not kw:
        return
    sets = ", ".join(f"{k}=?" for k in kw)
    with db.get_db() as conn:
        conn.execute(f"UPDATE jobs SET {sets} WHERE id=?", list(kw.values()) + [job_id])


def _flags(job_id: int) -> tuple[bool, bool]:
    with db.get_db() as conn:
        row = conn.execute("SELECT pause_requested, cancel_requested FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not row:
        return False, True
    return bool(row["pause_requested"]), bool(row["cancel_requested"])


def _cancel_check(job_id: int):
    """传给抓取器/查询模块的取消检查回调：已请求取消则抛出 JobCancelled。"""
    def check():
        if _flags(job_id)[1]:
            raise JobCancelled()
    return check


def _wait_if_paused(job_id: int) -> bool:
    """暂停时阻塞等待；返回 False 表示被取消。"""
    while True:
        pause, cancel = _flags(job_id)
        if cancel:
            return False
        if not pause:
            return True
        _set_job(job_id, status="paused")
        time.sleep(1.0)
    # 结束


def _resume_status(job_id: int) -> None:
    _set_job(job_id, status="running")


def _sleep_interruptible(job_id: int, seconds: float) -> bool:
    """可被取消/暂停打断的等待；返回 False 表示应退出。"""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        pause, cancel = _flags(job_id)
        if cancel:
            return False
        if pause:
            _set_job(job_id, status="paused")
            if not _wait_if_paused(job_id):
                return False
            _resume_status(job_id)
        time.sleep(min(0.5, max(0.05, end - time.monotonic())))
    return True


# ---------------------------------------------------------------------------
# 任务创建 / 控制
# ---------------------------------------------------------------------------
def create_job(kind: str, title: str, params: dict, items: Optional[list[tuple[str, str]]] = None,
               created_by: str = "", auto_start: bool = True) -> dict:
    now = config.now_str()
    with db.get_db() as conn:
        cur = conn.execute(
            "INSERT INTO jobs(kind, title, params_json, status, total, created_by, created_at) VALUES(?,?,?,'queued',?,?,?)",
            (kind, title, json.dumps(params, ensure_ascii=False), len(items or []), created_by, now),
        )
        job_id = cur.lastrowid
        if items:
            conn.executemany(
                "INSERT OR IGNORE INTO job_items(job_id, ref, label, status, updated_at) VALUES(?,?,?,'pending',?)",
                [(job_id, str(ref), str(label or ""), now) for ref, label in items],
            )
    if auto_start:
        start_job(job_id)
    return {"id": job_id, "kind": kind, "title": title, "total": len(items or [])}


def start_job(job_id: int) -> bool:
    with _LOCK:
        j = get_job(job_id, with_items=False, with_logs=False)
        if not j:
            return False
        t = _THREADS.get(job_id)
        if t and t.is_alive():
            return True
        th = threading.Thread(target=_run_job, args=(job_id,), name=f"job-{j['kind']}-{job_id}", daemon=True)
        _THREADS[job_id] = th
        th.start()
        return True


def pause_job(job_id: int) -> None:
    _set_job(job_id, pause_requested=1)


def resume_job(job_id: int) -> None:
    j = get_job(job_id, with_items=False, with_logs=False)
    if not j:
        return
    _set_job(job_id, pause_requested=0)
    if j["status"] == "paused":
        _set_job(job_id, status="running")
    t = _THREADS.get(job_id)
    if not (t and t.is_alive()):
        start_job(job_id)


def cancel_job(job_id: int) -> None:
    j = get_job(job_id, with_items=False, with_logs=False)
    if not j:
        return
    if j["status"] in ("done", "failed", "cancelled"):
        return
    _set_job(job_id, cancel_requested=1, pause_requested=0)
    t = _THREADS.get(job_id)
    if not (t and t.is_alive()):
        # 尚未真正启动的排队任务直接结束；运行中的线程会尽快响应取消标志
        _finish_cancelled(job_id)
    else:
        _set_job(job_id, message="正在取消…")


def _run_job(job_id: int) -> None:
    job = get_job(job_id, with_items=False, with_logs=False)
    if not job:
        return
    kind = job["kind"]
    lock = _kind_lock(kind)
    if not lock.acquire(blocking=False):
        # 自动补全任务若因同类任务冲突未能启动，把本批公司放回队列，等下一次调度再执行
        if kind == "detail":
            try:
                from . import detail_auto
                p = json.loads(job.get("params_json") or "{}")
                if p.get("auto"):
                    detail_auto.requeue_ids(p.get("company_ids") or [], "等待同类任务结束后重新排队")
            except Exception:
                pass
        _set_job(job_id, status="failed", message="同类型任务正在运行，请稍后再试", finished_at=config.now_str())
        return
    try:
        # 注意：不能在这里清空 cancel_requested，否则排队阶段点「取消」会被抹掉
        _set_job(job_id, status="running", started_at=job.get("started_at") or config.now_str(), pause_requested=0)
        if _flags(job_id)[1]:
            _finish_cancelled(job_id)
            return
        if kind == "refresh":
            _run_refresh(job_id, job["params"])
        elif kind == "detail":
            _run_detail(job_id, job["params"])
        elif kind == "phone":
            _run_phone(job_id, job["params"])
        elif kind == "anomaly":
            _run_anomaly(job_id, job["params"])
        elif kind == "check_login":
            _run_check_login(job_id, job["params"])
        elif kind == "export":
            _run_export(job_id, job["params"])
        else:
            _set_job(job_id, status="failed", message="未知任务类型", finished_at=config.now_str())
    except JobCancelled:
        _finish_cancelled(job_id)
    except Exception as exc:  # noqa: BLE001
        import traceback
        job_log(job_id, "任务异常：" + traceback.format_exc()[-800:])
        _set_job(job_id, status="failed", message="任务异常：%s" % str(exc)[:200], finished_at=config.now_str())
    finally:
        try:
            lock.release()
        except Exception:
            pass
        with _LOCK:
            _THREADS.pop(job_id, None)


def _finish_cancelled(job_id: int) -> None:
    _set_job(job_id, status="cancelled", message="已手动取消", finished_at=config.now_str(),
             pause_requested=0, current="")
    job_log(job_id, "任务已取消")


# ---------------------------------------------------------------------------
# 刷新公司信息
# ---------------------------------------------------------------------------
def _in_window(now: datetime, start: str, end: str) -> bool:
    start, end = (start or "").strip(), (end or "").strip()
    if not start or not end:
        return True
    try:
        sh, sm = [int(x) for x in start.split(":")[:2]]
        eh, em = [int(x) for x in end.split(":")[:2]]
    except Exception:
        return True
    cur = now.hour * 60 + now.minute
    s, e = sh * 60 + sm, eh * 60 + em
    if s == e:
        return True
    if s < e:
        return s <= cur < e
    return cur >= s or cur < e  # 跨夜


def _daily_count(day: str) -> int:
    v = db.kv_get("refresh_daily", {}) or {}
    return int(v.get(day, 0)) if v.get("date") == day else 0


def _daily_bump(day: str) -> int:
    v = db.kv_get("refresh_daily", {}) or {}
    n = (int(v.get("count", 0)) if v.get("date") == day else 0) + 1
    db.kv_set("refresh_daily", {"date": day, "count": n})
    return n


def _run_refresh(job_id: int, params: dict) -> None:
    from . import companies, detail_auto
    from .hngcjs import RateLimited, make_fetcher

    settings = db.get_settings()
    sched = dict(settings.get("schedule") or {})
    override = params.get("override") or {}
    for k, v in override.items():
        if v not in (None, ""):
            sched[k] = v
    with db.get_db() as conn:
        items = [dict(r) for r in conn.execute(
            "SELECT * FROM job_items WHERE job_id=? ORDER BY id", (job_id,)).fetchall()]
        pending = [it for it in items if it["status"] == "pending"]
        total = len(items)
        done0 = total - len(pending)
        ok0 = conn.execute("SELECT COUNT(*) c FROM job_items WHERE job_id=? AND status='ok'", (job_id,)).fetchone()["c"]
        fail0 = conn.execute("SELECT COUNT(*) c FROM job_items WHERE job_id=? AND status='fail'", (job_id,)).fetchone()["c"]
    _set_job(job_id, total=total, done=done0, ok_count=ok0, fail_count=fail0)

    fetcher = make_fetcher({"schedule": sched, "ocr": settings.get("ocr")}, log_fn=lambda m: job_log(job_id, m),
                           should_cancel=_cancel_check(job_id))
    fetcher.warm()
    job_log(job_id, "开始批量查询：%d 家；每家公司最小间隔 %.1f 秒（抖动 0~%.1f 秒），超时 %.0f 秒" % (
        len(pending), fetcher.interval, fetcher.jitter, fetcher.timeout))

    batch_size = int(sched.get("batch_size") or 0)
    batch_rest = float(sched.get("batch_rest_seconds") or 0)
    rebuild_every = int(sched.get("rebuild_session_every") or 0)
    daily_limit = int(sched.get("daily_limit") or 0)
    a_start, a_end = sched.get("active_start") or "", sched.get("active_end") or ""
    window_warned = False

    done = done0
    ok_n, fail_n = ok0, fail0
    processed_this_run = 0
    for idx, it in enumerate(pending, start=1):
        pause, cancel = _flags(job_id)
        if cancel:
            _finish_cancelled(job_id)
            return
        if pause:
            if not _wait_if_paused(job_id):
                _finish_cancelled(job_id)
                return
            _resume_status(job_id)

        # 时段窗口
        while not _in_window(datetime.now(), a_start, a_end):
            if not window_warned:
                job_log(job_id, "当前不在运行时段（%s ~ %s），等待进入时段…" % (a_start, a_end))
                _set_job(job_id, message="等待运行时段 %s~%s" % (a_start, a_end))
                window_warned = True
            if not _sleep_interruptible(job_id, 20):
                _finish_cancelled(job_id)
                return
        window_warned = False

        today = date.today().isoformat()
        if daily_limit and _daily_count(today) >= daily_limit:
            job_log(job_id, "已达到每日上限 %d 家，剩余 %d 家停止查询，可在次日继续或在选项里调整每日上限" % (
                daily_limit, len(pending) - idx + 1))
            _set_job(job_id, status="done", message="已达到每日上限 %d 家，剩余 %d 家未查询" % (daily_limit, len(pending) - idx + 1),
                     finished_at=config.now_str())
            return

        ref = it["ref"]
        label = it["label"] or ref
        cid = None
        code = ref
        try:
            if ref.startswith("id:"):
                cid = int(ref[3:])
                comp = companies.get_company(cid)
                if not comp:
                    raise RuntimeError("公司记录不存在")
                code = comp["credit_code"]
                label = comp.get("name") or code
            else:
                comp = companies.get_company_by_code(code)
                if comp:
                    cid = comp["id"]
                else:
                    raise RuntimeError("公司记录不存在")
        except Exception as exc:  # noqa: BLE001
            with db.get_db() as conn:
                conn.execute("UPDATE job_items SET status='fail', message=?, updated_at=? WHERE job_id=? AND ref=?",
                             (str(exc)[:200], config.now_str(), job_id, ref))
            fail_n += 1
            done += 1
            _set_job(job_id, done=done, fail_count=fail_n)
            continue

        if rebuild_every and processed_this_run > 0 and processed_this_run % rebuild_every == 0:
            job_log(job_id, "已处理 %d 家，重建会话并预热…" % processed_this_run)
            fetcher.reset_session()

        _set_job(job_id, current="%s %s" % (code, label))
        started = time.monotonic()
        try:
            rec = fetcher.fetch(code)
        except RateLimited as exc:
            remain_n = len(pending) - idx + 1
            job_log(job_id, "验证码接口被限流，批量查询已停止（剩余 %d 家未查询）：%s" % (remain_n, exc))
            _set_job(job_id, status="failed",
                     message="验证码接口被限流，请稍后再试（剩余 %d 家未查询）" % remain_n,
                     current="", finished_at=config.now_str())
            return
        prefetch = rec.pop("_prefetch", None)
        status = rec.get("status") or "error"
        applied = companies.apply_fetch_result(cid, rec)
        # 2.0：暂存详情页/资质/会话预取数据，并按需加入后台自动补全队列（只处理详情为空或过期的公司）
        # 手动选中 / VIP 每日更新时强制同步人员证书：小批量直接内联刷新详尽信息，
        # 大批量交给后台队列，确保证书更新后旧人员记录会被替换清理。
        sync_detail = bool(params.get("sync_detail")) or params.get("scope") in ("selected", "vip")
        detail_msg = ""
        if prefetch and status in ("ok", "partial"):
            try:
                detail_auto.save_prefetch(cid, prefetch)
                if sync_detail and total <= 10 and not has_running("detail"):
                    from . import detail
                    dres = detail.fetch_detail(cid, log_fn=lambda m: job_log(job_id, m), should_cancel=_cancel_check(job_id))
                    if dres.get("ok"):
                        detail_msg = "，人员证书已同步"
                    else:
                        detail_auto.maybe_queue_after_refresh(cid, status, force=True)
                        detail_msg = "，人员证书同步失败（已加入后台重试）"
                else:
                    detail_auto.maybe_queue_after_refresh(cid, status, force=sync_detail)
            except Exception:
                try:
                    detail_auto.maybe_queue_after_refresh(cid, status, force=True)
                except Exception:
                    pass

        if status == "error":
            fail_n += 1
            item_status = "fail"
            msg = rec.get("error") or "查询失败"
        else:
            ok_n += 1
            item_status = "ok"
            msg = {"ok": "成功", "partial": "部分成功：%s" % (rec.get("error") or ""),
                       "notfound": "四库平台未查到任何信息，已纳入异常公司"}.get(status, status)
            if status == "notfound":
                msg += "（人工核实后可在「异常公司」中恢复或删除）"
            msg += detail_msg
        done += 1
        processed_this_run += 1
        _daily_bump(today)
        with db.get_db() as conn:
            conn.execute("UPDATE job_items SET status=?, message=?, label=?, updated_at=? WHERE job_id=? AND ref=?",
                         (item_status, msg[:300], label[:200], config.now_str(), job_id, ref))
        _set_job(job_id, done=done, ok_count=ok_n, fail_count=fail_n,
                 message="%d/%d 完成（成功 %d，失败 %d）" % (done, total, ok_n, fail_n))
        extra = ""
        if status in ("ok", "partial"):
            extra = "%s｜安许:%s 至 %s｜资质:%s 至 %s｜人员:%s" % (
                rec.get("name") or label, rec.get("safety_cert_no") or "无", rec.get("safety_valid_until") or "-",
                (rec.get("qual_cert_nos") or "无")[:40], rec.get("qual_valid_until") or "-", rec.get("personnel_sufficient") or "")
        if status == "error":
            extra = rec.get("error") or ""
        job_log(job_id, "[%d/%d] %s %s → %s（%.1fs）%s" % (done, total, code, label, msg, rec.get("elapsed") or 0, extra))

        # 进度写回后做间隔等待
        if not _sleep_interruptible(job_id, 0.0):
            _finish_cancelled(job_id)
            return
        # 先保证本家最小间隔
        target = fetcher.interval + random.uniform(0, max(0.0, fetcher.jitter))
        remain = target - (time.monotonic() - started)
        if remain > 0:
            if not _sleep_interruptible(job_id, remain):
                _finish_cancelled(job_id)
                return
        if batch_size and processed_this_run % batch_size == 0 and idx < len(pending):
            job_log(job_id, "已完成一批 %d 家，批次间休息 %.0f 秒…" % (batch_size, batch_rest))
            _set_job(job_id, message="批次休息 %.0f 秒…" % batch_rest)
            if not _sleep_interruptible(job_id, batch_rest):
                _finish_cancelled(job_id)
                return

    with db.get_db() as conn:
        notfound_n = conn.execute("SELECT COUNT(*) c FROM job_items WHERE job_id=? AND message LIKE '%已纳入异常公司%'", (job_id,)).fetchone()["c"]
    msg = "全部完成：共 %d 家，成功 %d，失败 %d" % (total, ok_n, fail_n)
    if notfound_n:
        msg += "；其中平台未查到 %d 家，已自动纳入「异常公司」待管理员处理" % notfound_n
    if fetcher.slowdown_events:
        msg += "；期间触发限流自动放慢 %d 次，最终间隔 %.1f 秒" % (fetcher.slowdown_events, fetcher.interval)
    _set_job(job_id, status="done", message=msg, current="", finished_at=config.now_str())
    job_log(job_id, msg)
    if params.get("scope") == "vip" or params.get("vip_daily"):
        db.notify("vip", "VIP客户组每日更新完成", msg, "success")
    else:
        db.notify("refresh", "批量查询完成", msg, "success")


# ---------------------------------------------------------------------------
# 详尽信息
# ---------------------------------------------------------------------------
def _run_detail(job_id: int, params: dict) -> None:
    from . import companies, detail
    with db.get_db() as conn:
        items = [dict(r) for r in conn.execute("SELECT * FROM job_items WHERE job_id=? ORDER BY id", (job_id,)).fetchall()]
    total = len(items)
    done = 0
    ok_n = fail_n = 0
    for it in items:
        if it["status"] != "pending":
            done += 1
            if it["status"] == "ok":
                ok_n += 1
            else:
                fail_n += 1
            continue
        if not _wait_if_paused(job_id):
            _finish_cancelled(job_id)
            return
        _resume_status(job_id)
        ref = it["ref"]
        cid = int(ref.split(":")[1]) if ref.startswith("id:") else 0
        comp = companies.get_company(cid)
        label = (comp or {}).get("name") or (comp or {}).get("credit_code") or ref
        _set_job(job_id, current="%s %s" % ((comp or {}).get("credit_code") or "", label),
                 message="正在获取详尽信息：%s" % label)
        job_log(job_id, "开始获取详尽信息：%s %s" % ((comp or {}).get("credit_code") or "", label))
        res = detail.fetch_detail(cid, log_fn=lambda m: job_log(job_id, m), should_cancel=_cancel_check(job_id))
        done += 1
        if res.get("ok"):
            ok_n += 1
            st = "ok"
        else:
            fail_n += 1
            st = "fail"
        with db.get_db() as conn:
            conn.execute("UPDATE job_items SET status=?, message=?, updated_at=? WHERE job_id=? AND ref=?",
                         (st, (res.get("message") or "")[:300], config.now_str(), job_id, ref))
        _set_job(job_id, done=done, ok_count=ok_n, fail_count=fail_n,
                 message="%d/%d 完成" % (done, total))
    msg = "详尽信息获取完成：成功 %d，失败 %d" % (ok_n, fail_n)
    _set_job(job_id, status="done", message=msg, current="", finished_at=config.now_str())
    job_log(job_id, msg)


# ---------------------------------------------------------------------------
# 电话查询
# ---------------------------------------------------------------------------
def _run_phone(job_id: int, params: dict) -> None:
    from . import companies, phone
    # 不在此处缓存 settings：每家公司在 lookup 时由 phone.get_module 读取最新设置，
    # 这样管理端修改每日上限/限速后，正在运行或暂停后继续的电话任务也会立即生效。
    sources = params.get("sources") or None
    refresh = bool(params.get("refresh"))
    with db.get_db() as conn:
        items = [dict(r) for r in conn.execute("SELECT * FROM job_items WHERE job_id=? ORDER BY id", (job_id,)).fetchall()]
    total = len(items)
    done = ok_n = fail_n = dereg_n = 0
    for it in items:
        if it["status"] != "pending":
            done += 1
            continue
        if not _wait_if_paused(job_id):
            _finish_cancelled(job_id)
            return
        _resume_status(job_id)
        ref = it["ref"]
        if ref.startswith("code:"):
            # 临时按代码查询（未入库公司，仅返回结果）
            code = ref[5:]
            _set_job(job_id, current=code, message="正在查询电话：%s（两站有节流，可能较慢）" % code)
            job_log(job_id, "开始查询电话：%s" % code)
            res = phone.lookup(code, sources=sources, refresh=refresh, should_cancel=_cancel_check(job_id))
            done += 1
            if res.get("ok"):
                ok_n += 1
                st, msg = "ok", "电话：%s（%s）" % (res.get("phones_joined"), res.get("phone_source") or "未知来源")
            else:
                fail_n += 1
                st, msg = "fail", res.get("error") or "未查到电话"
            with db.get_db() as conn:
                conn.execute("UPDATE job_items SET status=?, message=?, updated_at=? WHERE job_id=? AND ref=?",
                             (st, msg[:300], config.now_str(), job_id, ref))
            _set_job(job_id, done=done, ok_count=ok_n, fail_count=fail_n, message="%d/%d 完成（成功 %d，失败 %d）" % (done, total, ok_n, fail_n))
            job_log(job_id, "[%d/%d] %s → %s" % (done, total, code, msg))
            continue
        cid = int(ref.split(":")[1]) if ref.startswith("id:") else 0
        comp = companies.get_company(cid)
        if not comp:
            done += 1; fail_n += 1
            continue
        label = comp.get("name") or comp["credit_code"]
        _set_job(job_id, current="%s %s" % (comp["credit_code"], label), message="正在查询电话：%s（两站有节流，可能较慢）" % label)
        job_log(job_id, "开始查询电话：%s %s" % (comp["credit_code"], label))
        res = phone.lookup(comp["credit_code"], sources=sources, refresh=refresh, should_cancel=_cancel_check(job_id))
        dereg = bool(res.get("deregistered")) or ("注销" in str(res.get("reg_status") or ""))
        if dereg:
            # 查询电话发现公司工商已注销：拉入异常公司并标注原因
            companies.mark_abnormal(cid, "工商已注销")
            dereg_n += 1
            job_log(job_id, "发现工商已注销：%s（%s），已纳入异常公司并标注「工商已注销」" % (comp["credit_code"], label))
        ok = phone.apply_phone_result(cid, res)
        done += 1
        if ok:
            ok_n += 1
            st = "ok"
            msg = "电话：%s（%s）" % (res.get("phones_joined"), res.get("phone_source") or "未知来源")
            if dereg:
                msg += "；工商已注销，已纳入异常公司"
        else:
            fail_n += 1
            st = "fail"
            if dereg:
                msg = "工商已注销，已纳入异常公司（异常公司 → 标注：工商已注销）"
            else:
                msg = res.get("error") or "未查到电话"
        with db.get_db() as conn:
            conn.execute("UPDATE job_items SET status=?, message=?, updated_at=? WHERE job_id=? AND ref=?",
                         (st, msg[:300], config.now_str(), job_id, ref))
        _set_job(job_id, done=done, ok_count=ok_n, fail_count=fail_n, message="%d/%d 完成（成功 %d，失败 %d）" % (done, total, ok_n, fail_n))
        job_log(job_id, "[%d/%d] %s → %s" % (done, total, label, msg))
    msg = "电话查询完成：成功 %d，失败 %d" % (ok_n, fail_n)
    if dereg_n:
        msg += "；发现工商已注销 %d 家，已纳入异常公司" % dereg_n
    _set_job(job_id, status="done", message=msg, current="", finished_at=config.now_str())
    job_log(job_id, msg)
    db.notify("phone", "电话查询任务完成", msg, "success" if fail_n == 0 else "info")


# ---------------------------------------------------------------------------
# 异常名单同步
# ---------------------------------------------------------------------------
def _run_anomaly(job_id: int, params: dict) -> None:
    from . import anomaly
    settings = db.get_settings()
    if params.get("mode") == "quick":
        corpname = (params.get("corpname") or "").strip()
        _set_job(job_id, message="正在按公司名「%s」快速核对异常名单…" % corpname)
        job_log(job_id, "按公司名快速查询异常名单：%s" % corpname)
        try:
            res = anomaly.quick_search_by_company(corpname, settings, log_fn=lambda m: job_log(job_id, m),
                                                  should_stop=lambda: _flags(job_id)[1])
            if res.get("cancelled"):
                _finish_cancelled(job_id)
                return
            _set_job(job_id, status="done", message=res.get("message") or "完成",
                     result_json=json.dumps(res, ensure_ascii=False), finished_at=config.now_str())
            if res.get("fetched"):
                db.notify("anomaly", "异常名单核对命中", res.get("message") or "", "warning")
        except Exception as exc:  # noqa: BLE001
            _set_job(job_id, status="failed", message="核对失败：%s" % str(exc)[:200], finished_at=config.now_str())
        return
    _set_job(job_id, message="正在同步异常注册人员名单…（约 330+ 页，慢速拉取）")
    job_log(job_id, "开始同步异常人员名单；断点续跑：%s" % ("是" if params.get("resume", True) else "否"))
    res = anomaly.sync_anomaly(
        settings,
        log_fn=lambda m: job_log(job_id, m),
        should_stop=lambda: _flags(job_id)[1],
        should_pause=lambda: _flags(job_id)[0],
        resume=bool(params.get("resume", True)),
    )
    if res.get("cancelled"):
        _set_job(job_id, status="cancelled", message=res.get("message") or "已手动取消（进度已保存，可继续）",
                 finished_at=config.now_str(), pause_requested=0, current="",
                 result_json=json.dumps(res, ensure_ascii=False))
        job_log(job_id, "任务已取消")
        return
    if res.get("error"):
        _set_job(job_id, status="failed", message="同步中断：%s（进度已保存，可继续）" % res.get("error"),
                 finished_at=config.now_str(), result_json=json.dumps(res, ensure_ascii=False))
        db.notify("anomaly", "异常名单同步中断", str(res.get("error"))[:300], "warning")
        return
    _set_job(job_id, status="done", message=res.get("message") or "同步完成", current="",
             result_json=json.dumps(res, ensure_ascii=False), finished_at=config.now_str())
    if res.get("complete"):
        db.notify("anomaly", "异常名单同步完成", res.get("message") or "", "success" if not res.get("hits_new") else "warning")


def _run_export(job_id: int, params: dict) -> None:
    """异步生成整系统导出 Excel，写入 data/exports/ 并返回文件名；纳入定期缓存清理。"""
    from . import export
    _set_job(job_id, message="正在生成整系统导出 Excel…", current="system export")
    job_log(job_id, "开始生成整系统导出 Excel（多工作表，数据量大时可能需要数十秒）")
    if _flags(job_id)[1]:
        raise JobCancelled()
    content = export.system_xlsx_bytes()
    if _flags(job_id)[1]:
        raise JobCancelled()
    config.EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    fname = "qiaoan-system-export-%s.xlsx" % stamp
    path = config.EXPORT_DIR / fname
    path.write_bytes(content)
    result = {"filename": fname, "size": len(content), "download_url": "/api/admin/exports/" + fname}
    _set_job(job_id, status="done", message="整系统导出完成：%s（%.1f KB）" % (fname, len(content) / 1024.0),
             result_json=json.dumps(result, ensure_ascii=False), finished_at=config.now_str(), current="")
    job_log(job_id, "导出文件已生成：%s（%.1f KB）" % (fname, len(content) / 1024.0))


def _run_check_login(job_id: int, params: dict) -> None:
    from . import phone
    settings = db.get_settings()
    res = phone.check_login(params.get("sources") or None, settings=settings,
                            should_cancel=_cancel_check(job_id))
    lines = []
    for s, v in (res or {}).items():
        if isinstance(v, dict):
            flag = {True: "✅ 正常", False: "❌ 已失效", None: "⚠ 无法判断"}.get(v.get("valid"), "?")
            lines.append("%s：%s %s" % (s, flag, v.get("message") or ""))
    msg = "；".join(lines) or str(res)[:200]
    _set_job(job_id, status="done", message=msg[:500], result_json=json.dumps(res, ensure_ascii=False, default=str),
             finished_at=config.now_str())
    job_log(job_id, msg)


# ---------------------------------------------------------------------------
# 优雅停机：请求停止运行中的任务并等待片刻，避免容器重建时任务状态悬空
# ---------------------------------------------------------------------------
def shutdown_gracefully(timeout: float = 8.0) -> dict:
    with db.get_db() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT id, kind, params_json, status FROM jobs WHERE status IN ('running','queued')").fetchall()]
        if not rows:
            return {"ok": True, "cancelled": 0, "requeued": 0}
        conn.execute("UPDATE jobs SET cancel_requested=1, pause_requested=0 WHERE status IN ('running','queued')")
    ids = {int(r["id"]) for r in rows}
    with _LOCK:
        threads = [(jid, t) for jid, t in _THREADS.items() if jid in ids]
    deadline = time.monotonic() + max(0.5, float(timeout or 8.0))
    for _, t in threads:
        if t.is_alive():
            remain = deadline - time.monotonic()
            if remain <= 0:
                break
            t.join(remain)
    pending_detail: list[tuple[list[int], str]] = []
    now_s = config.now_str()
    with db.get_db() as conn:
        for r in rows:
            jid = int(r["id"])
            cur = conn.execute("SELECT status FROM jobs WHERE id=?", (jid,)).fetchone()
            st = (cur["status"] if cur else "") or ""
            if st in ("running", "queued", "paused"):
                conn.execute(
                    "UPDATE jobs SET status='cancelled', cancel_requested=0, pause_requested=0, current='', "
                    "message=?, finished_at=? WHERE id=?",
                    ("服务停止，任务已取消（可重新发起）", now_s, jid),
                )
            if r.get("kind") == "detail":
                try:
                    p = json.loads(r.get("params_json") or "{}")
                    if p.get("auto"):
                        pending = [int(x["ref"][3:]) for x in conn.execute(
                            "SELECT ref FROM job_items WHERE job_id=? AND status='pending'", (jid,)).fetchall()
                            if str(x["ref"]).startswith("id:")]
                        if pending:
                            pending_detail.append((pending, "服务停止后重新排队"))
                except Exception:
                    pass
    requeued = 0
    if pending_detail:
        try:
            from . import detail_auto
            for pending, reason in pending_detail:
                requeued += int(detail_auto.requeue_ids(pending, reason) or 0)
        except Exception:
            pass
    return {"ok": True, "cancelled": len(rows), "requeued": requeued}


# ---------------------------------------------------------------------------
# 启动恢复：上次服务停止时未完成的任务标记为中断
# ---------------------------------------------------------------------------
def recover_interrupted_jobs() -> int:
    with db.get_db() as conn:
        rows = conn.execute("SELECT id, kind, params_json FROM jobs WHERE status IN ('running','queued')").fetchall()
        for r in rows:
            conn.execute("UPDATE jobs SET status='failed', message='服务重启导致任务中断，可重新发起', finished_at=? WHERE id=?",
                         (config.now_str(), r["id"]))
            # 自动补全任务被重启打断：把尚未处理的项放回队列，避免丢失补全机会
            if r["kind"] == "detail":
                try:
                    p = json.loads(r["params_json"] or "{}")
                    if p.get("auto"):
                        pending = [int(x["ref"][3:]) for x in conn.execute(
                            "SELECT ref FROM job_items WHERE job_id=? AND status='pending'", (r["id"],)).fetchall()
                            if str(x["ref"]).startswith("id:")]
                        if pending:
                            now_s = config.now_str()
                            for cid in pending:
                                conn.execute(
                                    "INSERT OR IGNORE INTO detail_queue(company_id, added_at, reason) "
                                    "SELECT id, ?, ? FROM companies WHERE id=? AND COALESCE(is_abnormal,0)=0",
                                    (now_s, "服务重启后重新排队", cid),
                                )
                except Exception:
                    pass
        if rows:
            conn.execute("DELETE FROM job_logs WHERE job_id NOT IN (SELECT id FROM jobs)")
        return len(rows)