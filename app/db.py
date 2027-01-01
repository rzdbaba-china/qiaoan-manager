# -*- coding: utf-8 -*-
"""SQLite 数据访问层：建表、默认设置、通用读写助手。"""
from __future__ import annotations

import copy
import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from typing import Any, Iterable, Optional

from . import config, columns as column_defs

_INIT_LOCK = threading.Lock()
_initialized = False

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT UNIQUE NOT NULL,
  password_hash TEXT NOT NULL,
  role TEXT NOT NULL CHECK(role IN ('admin','client')),
  display_name TEXT DEFAULT '',
  active INTEGER DEFAULT 1,
  created_at TEXT DEFAULT '',
  last_login_at TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS sessions (
  token TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  created_at TEXT DEFAULT '',
  expires_at TEXT DEFAULT '',
  ip TEXT DEFAULT '',
  ua TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS companies (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  credit_code TEXT UNIQUE NOT NULL,
  name TEXT DEFAULT '',
  legal_rep TEXT DEFAULT '',
  reg_type TEXT DEFAULT '',
  city TEXT DEFAULT '',
  address TEXT DEFAULT '',
  registered_capital_wan TEXT DEFAULT '',
  established TEXT DEFAULT '',
  safety_cert_no TEXT DEFAULT '',
  safety_issue_date TEXT DEFAULT '',
  safety_valid_until TEXT DEFAULT '',
  safety_status TEXT DEFAULT '',
  qual_cert_nos TEXT DEFAULT '',
  qual_issue_dates TEXT DEFAULT '',
  qual_valid_until TEXT DEFAULT '',
  qual_status TEXT DEFAULT '',
  qual_count INTEGER DEFAULT 0,
  qual_abnormal_count INTEGER DEFAULT 0,
  personnel_sufficient TEXT DEFAULT '未知',
  phone TEXT DEFAULT '',
  phones TEXT DEFAULT '',
  phone_source TEXT DEFAULT '',
  phone_updated_at TEXT DEFAULT '',
  fetched_at TEXT DEFAULT '',
  last_attempt_at TEXT DEFAULT '',
  fetch_status TEXT DEFAULT 'pending',
  last_error TEXT DEFAULT '',
  note TEXT DEFAULT '',
  sold_at TEXT DEFAULT '',
  detail_fetched_at TEXT DEFAULT '',
  created_at TEXT DEFAULT '',
  updated_at TEXT DEFAULT '',
  created_by TEXT DEFAULT '',
  vip INTEGER DEFAULT 0,
  vip_since TEXT DEFAULT '',
  is_abnormal INTEGER DEFAULT 0,
  abnormal_reason TEXT DEFAULT '',
  abnormal_at TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_companies_name ON companies(name);

CREATE TABLE IF NOT EXISTS company_details (
  company_id INTEGER PRIMARY KEY REFERENCES companies(id) ON DELETE CASCADE,
  fetched_at TEXT DEFAULT '',
  data_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS company_persons (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
  kind TEXT NOT NULL,
  seq INTEGER DEFAULT 0,
  name TEXT DEFAULT '',
  gender TEXT DEFAULT '',
  cert_category TEXT DEFAULT '',
  post TEXT DEFAULT '',
  title TEXT DEFAULT '',
  cert_no TEXT DEFAULT '',
  issuer TEXT DEFAULT '',
  issue_date TEXT DEFAULT '',
  valid_until TEXT DEFAULT '',
  extra_json TEXT DEFAULT '{}',
  fetched_at TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_persons_company ON company_persons(company_id, kind);

CREATE TABLE IF NOT EXISTS detail_queue (
  company_id INTEGER PRIMARY KEY REFERENCES companies(id) ON DELETE CASCADE,
  added_at TEXT DEFAULT '',
  reason TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS detail_prefetch (
  company_id INTEGER PRIMARY KEY REFERENCES companies(id) ON DELETE CASCADE,
  created_at TEXT DEFAULT '',
  payload_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS anomaly_records (
  id TEXT PRIMARY KEY,
  personname TEXT DEFAULT '',
  specialtytypnum TEXT DEFAULT '',
  corpname TEXT DEFAULT '',
  zczy TEXT DEFAULT '',
  stampnum TEXT DEFAULT '',
  label_reasons TEXT DEFAULT '',
  effectdate TEXT DEFAULT '',
  idcard18 TEXT DEFAULT '',
  certnum TEXT DEFAULT '',
  score TEXT DEFAULT '',
  first_seen_at TEXT DEFAULT '',
  last_seen_at TEXT DEFAULT '',
  active INTEGER DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_anom_corp ON anomaly_records(corpname);

CREATE TABLE IF NOT EXISTS anomaly_hits (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  anomaly_id TEXT NOT NULL,
  company_id INTEGER NOT NULL,
  is_new INTEGER DEFAULT 1,
  acknowledged INTEGER DEFAULT 0,
  first_matched_at TEXT DEFAULT '',
  last_matched_at TEXT DEFAULT '',
  UNIQUE(anomaly_id, company_id)
);

CREATE TABLE IF NOT EXISTS anomaly_sync_state (
  id INTEGER PRIMARY KEY CHECK(id = 1),
  last_run_at TEXT DEFAULT '',
  last_complete_at TEXT DEFAULT '',
  last_total INTEGER DEFAULT 0,
  last_error TEXT DEFAULT '',
  pages_done INTEGER DEFAULT 0,
  total_pages INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL,
  title TEXT DEFAULT '',
  params_json TEXT DEFAULT '{}',
  status TEXT DEFAULT 'queued',
  total INTEGER DEFAULT 0,
  done INTEGER DEFAULT 0,
  ok_count INTEGER DEFAULT 0,
  fail_count INTEGER DEFAULT 0,
  current TEXT DEFAULT '',
  message TEXT DEFAULT '',
  result_json TEXT DEFAULT '{}',
  created_by TEXT DEFAULT '',
  created_at TEXT DEFAULT '',
  started_at TEXT DEFAULT '',
  finished_at TEXT DEFAULT '',
  pause_requested INTEGER DEFAULT 0,
  cancel_requested INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS job_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL,
  ref TEXT NOT NULL,
  label TEXT DEFAULT '',
  status TEXT DEFAULT 'pending',
  message TEXT DEFAULT '',
  updated_at TEXT DEFAULT '',
  UNIQUE(job_id, ref)
);

CREATE TABLE IF NOT EXISTS job_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER,
  ts TEXT DEFAULT '',
  line TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_job_logs_job ON job_logs(job_id);

CREATE TABLE IF NOT EXISTS backup_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  filename TEXT DEFAULT '',
  size INTEGER DEFAULT 0,
  kind TEXT DEFAULT 'manual',
  note TEXT DEFAULT '',
  created_at TEXT DEFAULT '',
  created_by TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS audit_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT DEFAULT '',
  role TEXT DEFAULT '',
  action TEXT DEFAULT '',
  detail TEXT DEFAULT '',
  ip TEXT DEFAULT '',
  created_at TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS notifications (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT DEFAULT '',
  title TEXT DEFAULT '',
  content TEXT DEFAULT '',
  level TEXT DEFAULT 'info',
  is_read INTEGER DEFAULT 0,
  created_at TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS scheduler_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task TEXT DEFAULT '',
  started_at TEXT DEFAULT '',
  finished_at TEXT DEFAULT '',
  status TEXT DEFAULT '',
  detail TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS kv_store (
  key TEXT PRIMARY KEY,
  value TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS company_changes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
  changed_at TEXT DEFAULT '',
  source TEXT DEFAULT '',
  field TEXT DEFAULT '',
  old_value TEXT DEFAULT '',
  new_value TEXT DEFAULT '',
  changed_by TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_company_changes_cid ON company_changes(company_id, id);

CREATE TABLE IF NOT EXISTS alert_actions (
  company_id INTEGER PRIMARY KEY REFERENCES companies(id) ON DELETE CASCADE,
  status TEXT DEFAULT 'pending',
  owner TEXT DEFAULT '',
  note TEXT DEFAULT '',
  next_remind_at TEXT DEFAULT '',
  updated_at TEXT DEFAULT '',
  updated_by TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS attachments (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
  category TEXT DEFAULT '其他',
  filename TEXT DEFAULT '',
  stored_name TEXT DEFAULT '',
  size INTEGER DEFAULT 0,
  mime TEXT DEFAULT '',
  note TEXT DEFAULT '',
  uploaded_by TEXT DEFAULT '',
  uploaded_at TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_attachments_cid ON attachments(company_id, id);

CREATE TABLE IF NOT EXISTS schema_migrations (
  version INTEGER PRIMARY KEY,
  name TEXT DEFAULT '',
  applied_at TEXT DEFAULT ''
);
"""

# ---------------------------------------------------------------------------
# 默认设置（可在管理端「系统设置」中修改，存 settings 表）
# ---------------------------------------------------------------------------
DEFAULT_SETTINGS: dict[str, Any] = {
    "display": {
        # 管理端默认显示列（可在页面「显示列」里自定义）
        "admin_columns": [
            "credit_code", "name", "legal_rep", "safety_cert_no", "safety_status", "safety_valid_until",
            "qual_cert_nos", "qual_valid_until", "qual_status", "personnel_sufficient",
            "phone", "fetched_at", "note", "vip",
        ],
        "admin_page_size": 50,
        # 客户端只读页面默认显示列（客户端同样可在页面「显示列」里自定义）
        "client_columns": [
            "credit_code", "name", "legal_rep", "safety_cert_no", "safety_status", "safety_valid_until",
            "qual_cert_nos", "qual_valid_until", "qual_status", "personnel_sufficient",
            "phone", "fetched_at", "note", "vip",
        ],
        "client_page_size": 50,
        # 其他列表模块的自定义显示列（管理端 / 客户端分别保存）
        "alerts_admin_columns": column_defs.default_columns("alerts"),
        "alerts_client_columns": column_defs.default_columns("alerts"),
        "anomalies_admin_columns": column_defs.default_columns("anomalies"),
        "anomalies_client_columns": column_defs.default_columns("anomalies"),
        "person_alerts_admin_columns": column_defs.default_columns("person_alerts"),
        "person_alerts_client_columns": column_defs.default_columns("person_alerts"),
        "abnormal_admin_columns": column_defs.default_columns("abnormal"),
        "jobs_admin_columns": column_defs.default_columns("jobs"),
    },
    "cache": {
        # 详尽信息缓存定期清理（删除过时的详尽信息缓存与平台查询缓存）
        "auto_clean": True,
        "mode": "daily",
        "daily_time": "03:30",
        "keep_days": 30,
        "clean_detail": True,
        "clean_platform": True,
        "last_clean_at": "",
        "last_clean_summary": "",
    },
    "alarm": {
        # 到期提前报警天数阈值（多档：越接近越红）
        "safety_days": [90, 60, 30, 7],
        "qual_days": [90, 60, 30, 7],
    },
    "schedule": {
        # 定时查询（批量刷新公司信息）
        "enabled": False,
        "mode": "daily",                # daily 每天定时 / weekly 每周 / interval 每隔N小时
        "daily_time": "02:00",
        "weekly_day": 1,                # 1=周一 ... 7=周日
        "interval_hours": 24,
        "scope": "stale",               # all 全部 / stale 仅超过N天未查询 / missing 仅信息空缺 / failed 仅失败 / expiring 仅临近到期
        "stale_days": 30,
        "expiring_days": 30,
        "batch_size": 0,                # 每批最多查询家数，0=不限
        "batch_rest_seconds": 300,      # 两批之间休息秒数
        "interval_seconds": 4.5,        # 每家公司请求最小间隔（秒）
        "jitter_seconds": 1.5,          # 随机抖动上限（秒）
        "timeout": 30,                  # 单请求超时（秒）
        "max_retries": 3,               # 网络/解析失败重试次数
        "retry_backoff": 8,             # 失败重试退避基数（秒）
        "max_429_retries": 4,           # 触发 429 限流时最大重试次数
        "backoff_base": 10,             # 429 退避基数（秒）
        "backoff_max": 120,             # 429 单次退避上限（秒）
        "captcha_retries": 10,          # 验证码最大尝试次数
        "captcha_interval": 1.2,        # 两次验证码尝试间隔（秒）
        "rebuild_session_every": 15,    # 每查 N 家公司重建会话（0=不重建）
        "daily_limit": 0,               # 每日最大查询家数，0=不限
        "active_start": "",             # 仅在此时段运行，如 22:00（留空不限）
        "active_end": "",               # 如 07:00
        "auto_slowdown": True,          # 触发限流后自动放慢请求间隔
        "slowdown_factor": 1.5,         # 每次放慢倍率
        "max_interval_seconds": 20,     # 放慢后的间隔上限（秒）
    },
    "detail_auto": {
        # 刷新公司信息后，后台自动为「详情为空 / 详情过期」的公司排队生成详尽信息
        "enabled": True,
        "stale_days": 30,               # 详情超过 N 天视为过期；0=仅在详情为空时自动生成
        "batch_size": 10,               # 每个自动任务最多处理家数（分批执行，可在任务中心暂停/取消）
        "daily_limit": 0,               # 每天最多自动排队家数（0=不限）
    },
    "anomaly": {
        # 异常注册人员名单（regPeersonError）同步
        "auto_run": False,
        "mode": "daily",                # daily 每天定时 / interval 每隔N小时
        "daily_time": "03:00",
        "interval_hours": 24,
        "page_size": 10,                # 平台限制：>10 会被 WAF 429，固定 10
        "page_interval": 2.5,           # 每页请求间隔（秒）
        "page_jitter": 1.0,             # 每页随机抖动（秒）
        "page_timeout": 30,             # 单页请求超时（秒）
        "max_pages_per_run": 400,       # 每次最多抓取页数（可分批多轮跑完）
        "rest_every_pages": 40,         # 每 N 页长休息一次（0=不休息）
        "rest_seconds": 45,             # 长休息秒数
        "captcha_retries": 10,          # 验证码最大尝试次数
        "captcha_interval": 1.5,        # 验证码尝试间隔（秒）
        "on_3303_wait": 5,              # 验证码会话失效后等待秒数再重过码
        "on_429_wait": 60,              # 触发 429 后首次等待秒数
        "on_429_max_wait": 300,         # 429 退避上限秒数
        "active_start": "",             # 仅在此时段运行
        "active_end": "",
    },
    "backup": {
        "remind_days": 7,               # 每隔 N 天提醒手动备份（0=不提醒）
        "last_backup_at": "",
        "last_reminder_at": "",
        "auto_backup_days": 0,          # 每隔 N 天自动备份一次（0=关闭）
        "auto_time": "03:00",           # 自动备份执行时间 HH:MM
        "last_auto_backup_at": "",
        "webdav_enabled": False,        # 备份同时上传到 WebDAV（异地备份）
        "webdav_url": "",               # WebDAV 目录地址，如 https://dav.example.com/dav/
        "webdav_username": "",
        "webdav_password": "",
        "webdav_dir": "qiaoan-backups",  # WebDAV 下的子目录（留空则直接上传到地址目录）
        "webdav_verify_ssl": True,
        "last_webdav_at": "",
        "last_webdav_error": "",
    },
    "phone": {
        # 天眼查/企查查查电话模块配置（对应 credit_phone config.json）
        "sources": ["qcc", "tyc"],
        "stop_on_first_phone": True,
        "load_balance": True,           # 双源轮询负载均衡 + 失败自动切换/熔断
        "headless": None,               # None=自动（Windows 有头，Linux 无头）
        "cache_ttl_success_days": 30,
        "cache_empty_enabled": True,    # 是否缓存「未查到电话」的空结果（关闭后每次重新访问网站，旧空缓存也不命中）
        "cache_ttl_empty_days": 3,
        "qcc_min_interval": 8, "qcc_max_interval": 18,
        "qcc_long_pause_every": 20, "qcc_long_pause_seconds": [90, 240], "qcc_daily_limit": 300,
        "tyc_min_interval": 10, "tyc_max_interval": 22,
        "tyc_long_pause_every": 16, "tyc_long_pause_seconds": [120, 300], "tyc_daily_limit": 220,
        "max_retries": 3, "backoff_base": 30, "backoff_max": 600, "block_cooldown": 1200,
        "webhook_url": "",
    },
    "ocr": {
        "mode": "",                     # 空=用环境变量；auto/remote/local
        "url": "",
        "token": "",
    },
    "vip": {
        # VIP 客户组：每天自动更新四库信息 + 主页提醒（异常名单命中 / 到期前 N 天）
        "auto_daily": True,             # 每天自动刷新 VIP 客户组四库信息
        "daily_time": "01:30",          # 每天执行时间 HH:MM
        "remind_days": 180,             # 主页提示：安许/资质到期前多少天（默认半年 180 天）
        "notify_anomaly": True,         # 异常名单命中 VIP 客户组时生成通知
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


@contextmanager
def get_db():
    conn = sqlite3.connect(str(config.DB_PATH), timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=30000")
        yield conn
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _migrate(conn) -> None:
    """老库升级：补充新增字段；把历史上「平台未查到且无任何信息」的公司纳入异常公司。"""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(companies)").fetchall()}
    for name, ddl in (
        ("vip", "INTEGER DEFAULT 0"),
        ("vip_since", "TEXT DEFAULT ''"),
        ("is_abnormal", "INTEGER DEFAULT 0"),
        ("abnormal_reason", "TEXT DEFAULT ''"),
        ("abnormal_at", "TEXT DEFAULT ''"),
    ):
        if name not in cols:
            conn.execute(f"ALTER TABLE companies ADD COLUMN {name} {ddl}")
    # 历史 notfound 且无任何信息 → 异常公司（只迁移一次；恢复为正常后可再次查询）
    try:
        conn.execute(
            "UPDATE companies SET is_abnormal=1, "
            "abnormal_reason=CASE WHEN abnormal_reason IS NULL OR abnormal_reason='' THEN '四库平台未查到该企业任何信息' ELSE abnormal_reason END, "
            "abnormal_at=CASE WHEN abnormal_at IS NULL OR abnormal_at='' THEN COALESCE(NULLIF(last_attempt_at,''), NULLIF(fetched_at,''), updated_at, created_at) ELSE abnormal_at END "
            "WHERE fetch_status='notfound' AND COALESCE(is_abnormal,0)=0 "
            "AND COALESCE(name,'')='' AND COALESCE(safety_cert_no,'')='' AND COALESCE(qual_cert_nos,'')=''"
        )
    except Exception:
        pass


def _migrate_v2(conn) -> None:
    """客户分组/负责人/公司政务网与延期账号（仅管理端可见，不进入列表列）。"""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(companies)").fetchall()}
    for name, ddl in (
        ("group_name", "TEXT DEFAULT ''"),
        ("owner", "TEXT DEFAULT ''"),
        ("gov_account", "TEXT DEFAULT ''"),
        ("gov_password", "TEXT DEFAULT ''"),
        ("delay_account", "TEXT DEFAULT ''"),
        ("delay_password", "TEXT DEFAULT ''"),
    ):
        if name not in cols:
            conn.execute(f"ALTER TABLE companies ADD COLUMN {name} {ddl}")


def _migrate_v3(conn) -> None:
    """异常名单命中处置：处理结论、处理人、处理日期、跟进备注。"""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(anomaly_hits)").fetchall()}
    for name, ddl in (
        ("resolution", "TEXT DEFAULT ''"),
        ("handler", "TEXT DEFAULT ''"),
        ("handled_at", "TEXT DEFAULT ''"),
        ("follow_note", "TEXT DEFAULT ''"),
    ):
        if name not in cols:
            conn.execute(f"ALTER TABLE anomaly_hits ADD COLUMN {name} {ddl}")


def _migrate_v4(conn) -> None:
    """备份记录增加 WebDAV 上传状态。"""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(backup_logs)").fetchall()}
    for name, ddl in (
        ("webdav_status", "TEXT DEFAULT ''"),
        ("webdav_message", "TEXT DEFAULT ''"),
    ):
        if name not in cols:
            conn.execute(f"ALTER TABLE backup_logs ADD COLUMN {name} {ddl}")


MIGRATIONS = [
    (1, "baseline_company_columns", _migrate),
    (2, "company_owner_group_accounts", _migrate_v2),
    (3, "anomaly_hit_disposition", _migrate_v3),
    (4, "backup_webdav_status", _migrate_v4),
]


def _run_migrations(conn) -> None:
    """带版本号的迁移：每条只执行一次，记录在 schema_migrations。"""
    conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, name TEXT DEFAULT '', applied_at TEXT DEFAULT '')")
    applied = {int(r["version"]) for r in conn.execute("SELECT version FROM schema_migrations").fetchall()}
    # 老库没有迁移记录：若 companies 已有 vip 字段，说明 v1 早已执行过，只补记录不重跑历史 UPDATE
    if not applied:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(companies)").fetchall()}
        if "vip" in cols:
            conn.execute(
                "INSERT OR IGNORE INTO schema_migrations(version, name, applied_at) VALUES(1, ?, ?)",
                ("baseline_company_columns", config.now_str()),
            )
            applied.add(1)
    for version, name, fn in MIGRATIONS:
        if version in applied:
            continue
        fn(conn)
        conn.execute(
            "INSERT OR REPLACE INTO schema_migrations(version, name, applied_at) VALUES(?,?,?)",
            (version, name, config.now_str()),
        )


def init_db() -> None:
    global _initialized
    with _INIT_LOCK:
        if _initialized:
            return
        from .security import hash_password
        with get_db() as conn:
            conn.executescript(SCHEMA)
            _run_migrations(conn)
            # 默认账号
            for username, pw, role, disp, env_pw in (
                (config.ADMIN_USERNAME, config.ADMIN_PASSWORD, "admin", "管理员", True),
                (config.CLIENT_USERNAME, config.CLIENT_PASSWORD, "client", "查询客户端", True),
            ):
                row = conn.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone()
                if not row:
                    conn.execute(
                        "INSERT INTO users(username, password_hash, role, display_name, active, created_at) VALUES(?,?,?,?,1,?)",
                        (username, hash_password(pw), role, disp, config.now_str()),
                    )
            conn.execute("INSERT OR IGNORE INTO anomaly_sync_state(id) VALUES(1)")
            # 初始化默认设置（只补充不存在的键）
            row = conn.execute("SELECT value FROM kv_store WHERE key='settings'").fetchone()
            raw = {}
            if row:
                try:
                    raw = json.loads(row["value"])
                except Exception:
                    raw = {}
            merged = _deep_merge(DEFAULT_SETTINGS, raw)
            # 一次性迁移：把新增的「安许状态」列补进已保存的显示列设置（只迁移一次，之后尊重用户自定义）
            migrated = conn.execute("SELECT 1 FROM kv_store WHERE key='migration_safety_col_v1'").fetchone()
            if not migrated:
                disp = merged.get("display") or {}
                for key, default_cols in (
                    ("admin_columns", DEFAULT_SETTINGS["display"]["admin_columns"]),
                    ("client_columns", DEFAULT_SETTINGS["display"]["client_columns"]),
                ):
                    cols = list(disp.get(key) or default_cols)
                    if "safety_status" not in cols:
                        if "safety_cert_no" in cols:
                            cols.insert(cols.index("safety_cert_no") + 1, "safety_status")
                        else:
                            cols.append("safety_status")
                    disp[key] = cols
                merged["display"] = disp
                conn.execute("INSERT OR REPLACE INTO kv_store(key, value) VALUES('migration_safety_col_v1','1')")
            conn.execute(
                "INSERT INTO kv_store(key, value) VALUES('settings', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (json.dumps(merged, ensure_ascii=False),),
            )
        _initialized = True


def reload_flag() -> None:
    global _initialized
    _initialized = False


def get_settings() -> dict:
    with get_db() as conn:
        row = conn.execute("SELECT value FROM kv_store WHERE key='settings'").fetchone()
        raw = {}
        if row:
            try:
                raw = json.loads(row["value"])
            except Exception:
                raw = {}
    return _deep_merge(DEFAULT_SETTINGS, raw)


def save_settings(settings: dict) -> None:
    merged = _deep_merge(DEFAULT_SETTINGS, settings)
    with get_db() as conn:
        conn.execute(
            "INSERT INTO kv_store(key, value) VALUES('settings', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (json.dumps(merged, ensure_ascii=False),),
        )


def update_section(section: str, values: dict) -> dict:
    """更新某个设置分区（做一层深合并），返回最新全部设置。"""
    cur = get_settings()
    cur[section] = _deep_merge(cur.get(section, {}), values)
    save_settings(cur)
    return cur


def quick_check() -> tuple[bool, str]:
    """供健康检查使用的轻量数据库探活。"""
    try:
        with get_db() as conn:
            conn.execute("SELECT 1 FROM companies LIMIT 1").fetchone()
        return True, ""
    except Exception as exc:  # noqa: BLE001
        return False, "%s: %s" % (type(exc).__name__, str(exc)[:150])


def maintenance() -> dict:
    """单机 SQLite 日常维护：完整性检查 + 查询优化 + WAL 截断回收。
    返回 {ok, integrity, db_bytes, wal_bytes, message}。"""
    out = {"ok": False, "integrity": "", "db_bytes": 0, "wal_bytes": 0, "message": ""}
    try:
        con = sqlite3.connect(str(config.DB_PATH), timeout=30)
        try:
            row = con.execute("PRAGMA integrity_check").fetchone()
            out["integrity"] = str(row[0] if row else "")
            con.execute("PRAGMA optimize")
            con.commit()
            try:
                con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            except Exception:
                pass
        finally:
            con.close()
        for key, p in (("db_bytes", config.DB_PATH), ("wal_bytes", str(config.DB_PATH) + "-wal")):
            try:
                out[key] = os.path.getsize(p) if os.path.exists(p) else 0
            except Exception:
                out[key] = 0
        out["ok"] = out["integrity"] in ("ok", "")
        out["message"] = "数据库完整性 %s；主库 %.1f MB，WAL %.1f MB" % (
            out["integrity"] or "未知", out["db_bytes"] / 1048576.0, out["wal_bytes"] / 1048576.0)
    except Exception as exc:  # noqa: BLE001
        out["message"] = "数据库维护失败：%s: %s" % (type(exc).__name__, str(exc)[:150])
    return out


def kv_get(key: str, default: Any = None) -> Any:
    with get_db() as conn:
        row = conn.execute("SELECT value FROM kv_store WHERE key=?", (key,)).fetchone()
    if not row:
        return default
    try:
        return json.loads(row["value"])
    except Exception:
        return row["value"]


def kv_set(key: str, value: Any) -> None:
    with get_db() as conn:
        conn.execute(
            "INSERT INTO kv_store(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value, ensure_ascii=False)),
        )


def rows_to_dicts(rows: Iterable[sqlite3.Row]) -> list[dict]:
    return [dict(r) for r in rows]


def audit(username: str, role: str, action: str, detail: str = "", ip: str = "") -> None:
    try:
        with get_db() as conn:
            conn.execute(
                "INSERT INTO audit_logs(username, role, action, detail, ip, created_at) VALUES(?,?,?,?,?,?)",
                (username, role, action, (detail or "")[:1000], ip, config.now_str()),
            )
    except Exception:
        pass


def notify(kind: str, title: str, content: str = "", level: str = "info") -> None:
    try:
        with get_db() as conn:
            conn.execute(
                "INSERT INTO notifications(kind, title, content, level, is_read, created_at) VALUES(?,?,?,?,0,?)",
                (kind, title, (content or "")[:2000], level, config.now_str()),
            )
    except Exception:
        pass