# -*- coding: utf-8 -*-
"""任务取消控制信号。

继承 BaseException 而不是 Exception：取消信号需要穿透抓取器、客户端里大量
`except Exception` 的兜底捕获，统一交给任务线程入口处理，避免被当成普通失败吞掉。
"""
from __future__ import annotations


class JobCancelled(BaseException):
    """任务被管理员手动取消。"""