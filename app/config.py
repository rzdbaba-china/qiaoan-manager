# -*- coding: utf-8 -*-
"""全局配置：路径、环境变量、常量。"""
from __future__ import annotations

import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
BASE_DIR = APP_DIR.parent
DATA_DIR = Path(os.getenv("QA_DATA_DIR") or (BASE_DIR / "data")).resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "qiaoan.db"
BACKUP_DIR = DATA_DIR / "backups"
EXPORT_DIR = DATA_DIR / "exports"
CREDIT_PHONE_DIR = DATA_DIR / "credit_phone"
LOG_DIR = DATA_DIR / "logs"
VENDOR_DIR = APP_DIR / "vendor"
for _d in (BACKUP_DIR, EXPORT_DIR, CREDIT_PHONE_DIR, LOG_DIR):
    _d.mkdir(parents=True, exist_ok=True)

APP_NAME = "侨安已售公司信息管理系统"
APP_SHORT = "侨安管理系统"
VERSION = "2.4.4"

HN_BASE = "https://hngcjs.hnjs.henan.gov.cn"
HN_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

COOKIE_NAME = "qa_session"
SESSION_DAYS = int(os.getenv("QA_SESSION_DAYS", "7"))

# 首次启动时创建的默认账号（部署时请用环境变量改成强密码）
ADMIN_USERNAME = os.getenv("QA_ADMIN_USER", "admin")
ADMIN_PASSWORD = os.getenv("QA_ADMIN_PASSWORD", "admin123")
CLIENT_USERNAME = os.getenv("QA_CLIENT_USER", "client")
CLIENT_PASSWORD = os.getenv("QA_CLIENT_PASSWORD", "client123")

# 验证码 OCR：auto = 先远程 OCR 服务，失败再本地 ddddocr；remote = 只用远程；local = 只用本地
OCR_URL = os.getenv("QA_OCR_URL", "https://ocr.rzdbaba.cc.cd:1000/api/ocr")
OCR_MODE = os.getenv("QA_OCR_MODE", "auto")
OCR_TOKEN = os.getenv("QA_OCR_TOKEN", "")

# 电话模块（天眼查/企查查）数据目录：默认 data/credit_phone；本机测试可用环境变量指向已有登录态目录
CREDIT_PHONE_DATA_DIR = os.getenv("QA_PHONE_DATA_DIR") or str(CREDIT_PHONE_DIR)
CREDIT_PHONE_HEADLESS = os.getenv("QA_PHONE_HEADLESS")  # 空=按系统自动判断
CREDIT_PHONE_BROWSER = os.getenv("QA_PHONE_BROWSER", os.getenv("CREDIT_PHONE_BROWSER", ""))

# 时区统一按北京时间
TZ_NAME = "Asia/Shanghai"


def now_str() -> str:
    from datetime import datetime
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today_str() -> str:
    from datetime import date
    return date.today().isoformat()
