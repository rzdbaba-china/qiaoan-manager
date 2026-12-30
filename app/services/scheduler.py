# -*- coding: utf-8 -*-
"""调度器：定时查询（公司信息刷新）、定时同步异常名单、备份到期提醒。"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta
from typing import Optional

from .. import config, db, fields

_started = False
_started_at = ""
_last_tick = ""
_tick_lock = threading.Lock()


def status() -> dict:
    """调度器心跳状态，供 /healthz 与运维监控判断调度线程是否还活着。"""
    return {"started": bool(_started), "started_at": _started_at, "last_tick": _last_tick}


def _parse_dt(s: str) -> Optional[datetime]:
    if not s:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(s)[:19], fmt)
        except Exception:
            continue
    return None


def _is_due(cfg: dict, last_str: str, now: datetime) -> bool:
    mode = (cfg.get("mode") or "daily").strip()
    last = _parse_dt(last_str)
    if mode == "interval":
        hours = float(cfg.get("interval_hours") or 24)
        if hours <= 0:
            return False
        if not last:
            return True
        return now - last >= timedelta(hours=hours)
    hm = (cfg.get("daily_time") or "02:00").strip()
    try:
        hh, mm = [int(x) for x in hm.split(":")[:2]]
    except Exception:
        hh, mm = 2, 0
    target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if now < target:
        return False
    if mode == "weekly":
        wd = int(cfg.get("weekly_day") or 1)  # 1=周一 ... 7=周日
        if now.isoweekday() != wd:
            return False
    if last and last.date() == now.date():
        return False
    return True


def _record(task: str, status: str, detail: str = "") -> None:
    try:
        with db.get_db() as conn:
            conn.execute(
                "INSERT INTO scheduler_runs(task, started_at, finished_at, status, detail) VALUES(?,?,?,?,?)",
                (task, config.now_str(), config.now_str(), status, (detail or "")[:500]),
            )
            # 只保留最近 200 条
            conn.execute("DELETE FROM scheduler_runs WHERE id NOT IN (SELECT id FROM scheduler_runs ORDER BY id DESC LIMIT 200)")
    except Exception:
        pass


def tick(now: Optional[datetime] = None) -> None:
    if not _tick_lock.acquire(blocking=False):
        return
    try:
        now = now or datetime.now()
        settings = db.get_settings()
        from . import companies, jobs

        # 1) 定时查询
        sc = settings.get("schedule") or {}
        if sc.get("enabled") and not jobs.has_running("refresh"):
            last = db.kv_get("sched_last_refresh", "") or ""
            if _is_due(sc, last, now):
                db.kv_set("sched_last_refresh", now.strftime("%Y-%m-%d %H:%M:%S"))
                scope = sc.get("scope") or "all"
                rows = companies.refresh_candidates(scope, sc)
                if rows:
                    items = [(f"id:{r['id']}", r.get("name") or r["credit_code"]) for r in rows]
                    # 定时任务沿用设置里的选项；把当前 schedule 作为 override 快照
                    override = {k: v for k, v in sc.items() if k not in ("enabled", "mode", "daily_time", "weekly_day", "interval_hours")}
                    res = jobs.create_job("refresh", "定时查询（%s，%d 家）" % (
                        {"all": "全部", "stale": "超期未查", "missing": "信息空缺", "failed": "失败重试",
                         "expiring": "临近到期", "pending": "待首次查询"}.get(scope, scope), len(items)),
                        {"scope": scope, "scheduled": True, "override": override}, items, created_by="system")
                    _record("refresh", "started", "任务 #%s：%d 家（范围 %s）" % (res["id"], len(items), scope))
                else:
                    _record("refresh", "skipped", "没有符合条件的公司（范围 %s）" % scope)

        # 1.5) VIP 客户组每日更新：独立开关，每天到点把全部 VIP 公司刷新一遍
        vc = settings.get("vip") or {}
        if vc.get("auto_daily", True) and not jobs.has_running("refresh"):
            last_v = db.kv_get("sched_last_vip_refresh", "") or ""
            vcfg = {"mode": "daily", "daily_time": (vc.get("daily_time") or "01:30").strip()}
            if _is_due(vcfg, last_v, now):
                db.kv_set("sched_last_vip_refresh", now.strftime("%Y-%m-%d %H:%M:%S"))
                rows = companies.refresh_candidates("vip", sc)
                if rows:
                    items = [(f"id:{r['id']}", r.get("name") or r["credit_code"]) for r in rows]
                    override = {k: v for k, v in sc.items() if k not in ("enabled", "mode", "daily_time", "weekly_day", "interval_hours")}
                    res = jobs.create_job("refresh", "VIP客户组每日更新（%d 家）" % len(items),
                                          {"scope": "vip", "vip_daily": True, "sync_detail": True, "override": override}, items, created_by="system")
                    _record("vip_refresh", "started", "任务 #%s：%d 家（VIP 客户组每日更新）" % (res["id"], len(items)))
                else:
                    _record("vip_refresh", "skipped", "VIP 客户组暂无公司")

        # 2) 定时同步异常名单
        ac = settings.get("anomaly") or {}
        if ac.get("auto_run") and not jobs.has_running("anomaly"):
            last = db.kv_get("sched_last_anomaly", "") or ""
            if _is_due(ac, last, now):
                db.kv_set("sched_last_anomaly", now.strftime("%Y-%m-%d %H:%M:%S"))
                res = jobs.create_job("anomaly", "定时同步异常人员名单", {"resume": True}, None, created_by="system")
                _record("anomaly", "started", "任务 #%s" % res["id"])

        # 2.2) 自动补全详尽信息队列（仅详情为空或已过期的公司，后台分批执行）
        try:
            from . import detail_auto
            res = detail_auto.dispatch(now)
            if res:
                _record("detail_auto", "started", "任务 #%s：%d 家（自动补全详尽信息）" % (res["id"], res.get("total") or 0))
        except Exception:
            pass

        # 2.5) 详尽信息缓存定期清理
        cc = settings.get("cache") or {}
        if cc.get("auto_clean", True):
            last_c = db.kv_get("sched_last_cache_clean", "") or ""
            ccfg = {"mode": "daily", "daily_time": (cc.get("daily_time") or "03:30").strip()}
            if _is_due(ccfg, last_c, now):
                db.kv_set("sched_last_cache_clean", now.strftime("%Y-%m-%d %H:%M:%S"))
                from . import cache_cleanup
                res = cache_cleanup.cleanup(
                    keep_days=int(cc.get("keep_days") or 30),
                    clean_detail=bool(cc.get("clean_detail", True)),
                    clean_platform=bool(cc.get("clean_platform", True)),
                    now=now,
                )
                db.update_section("cache", {
                    "last_clean_at": now.strftime("%Y-%m-%d %H:%M:%S"),
                    "last_clean_summary": (res.get("summary") or res.get("message") or "")[:500],
                })
                _record("cache_cleanup", "ok" if res.get("ok") else "error",
                        res.get("summary") or res.get("message") or "")

        # 2.7) SQLite 每日维护：完整性检查 + optimize + WAL checkpoint
        last_m = db.kv_get("sched_last_db_maint", "") or ""
        if str(last_m)[:10] != now.strftime("%Y-%m-%d"):
            db.kv_set("sched_last_db_maint", now.strftime("%Y-%m-%d %H:%M:%S"))
            res = db.maintenance()
            _record("db_maintenance", "ok" if res.get("ok") else "error", res.get("message") or "")

        # 3) 备份到期提醒
        bc = settings.get("backup") or {}
        days = int(bc.get("remind_days") or 0)
        if days > 0:
            last_backup = _parse_dt(bc.get("last_backup_at") or "")
            overdue = (last_backup is None) or ((now - last_backup).days >= days)
            last_rem = (bc.get("last_reminder_at") or "")[:10]
            today = now.strftime("%Y-%m-%d")
            if overdue and last_rem != today:
                db.update_section("backup", {"last_reminder_at": now.strftime("%Y-%m-%d %H:%M:%S")})
                if last_backup:
                    desc = "距离上次备份（%s）已 %d 天，超过提醒周期 %d 天。" % (bc.get("last_backup_at"), (now - last_backup).days, days)
                else:
                    desc = "系统尚未做过备份。"
                db.notify("backup", "请手动备份数据", desc + "请管理员登录后进入「资料备份」页面导出完整备份包。", "warning")
                _record("backup_reminder", "notified", desc)
    except Exception as exc:  # noqa: BLE001
        try:
            _record("scheduler_error", "error", "%s: %s" % (type(exc).__name__, str(exc)[:200]))
        except Exception:
            pass
    finally:
        try:
            _tick_lock.release()
        except Exception:
            pass


def _loop() -> None:
    global _last_tick
    # 启动后先等 10 秒，再每 15 秒检查一次
    time.sleep(10)
    while True:
        try:
            tick()
        except Exception:
            pass
        _last_tick = config.now_str()
        time.sleep(15)


def start() -> None:
    global _started, _started_at
    if _started:
        return
    _started = True
    _started_at = config.now_str()
    _last_tick = ""
    threading.Thread(target=_loop, name="qa-scheduler", daemon=True).start()