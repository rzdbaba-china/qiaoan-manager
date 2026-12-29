# -*- coding: utf-8 -*-
"""启动入口：python main.py  （或 uvicorn app.main:app --host 0.0.0.0 --port 8000）"""
from __future__ import annotations

import os
import sys

import uvicorn

if __name__ == "__main__":
    port = int(os.getenv("QA_PORT", "8000"))
    host = os.getenv("QA_HOST", "0.0.0.0")
    # 允许通过 `python main.py` 在项目根目录直接启动
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    uvicorn.run("app.main:app", host=host, port=port, log_level="info", access_log=True)