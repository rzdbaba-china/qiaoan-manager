# -*- coding: utf-8 -*-
"""credit_phone 模块异常定义。"""


class CreditPhoneError(Exception):
    """模块所有自定义异常的基类。"""


class InvalidCreditCode(CreditPhoneError):
    """统一社会信用代码格式或校验位不正确。"""


class LoginRequiredError(CreditPhoneError):
    """数据源登录态失效 / 未登录，需要重新扫码登录。"""

    def __init__(self, source: str, message: str = ""):
        self.source = source
        self.detail = message
        super().__init__(message or f"[{source}] 账号登录态已失效")


class BlockedError(CreditPhoneError):
    """数据源触发风控（滑块/点选验证码、访问频繁、IP 受限等）。"""

    def __init__(self, source: str, reason: str = ""):
        self.source = source
        self.reason = reason
        super().__init__(f"[{source}] 触发风控：{reason}")


class SourceUnavailable(CreditPhoneError):
    """数据源页面加载失败 / 页面结构解析不到预期内容（可重试）。"""

    def __init__(self, source: str, message: str = ""):
        self.source = source
        super().__init__(f"[{source}] {message or '页面加载或解析失败'}")


class CooldownActive(CreditPhoneError):
    """数据源处于冷却期（熔断），本次不再请求。"""

    def __init__(self, source: str, until: float, remaining: float):
        self.source = source
        self.until = until
        self.remaining = remaining
        super().__init__(f"[{source}] 冷却中，还需等待 {remaining:.0f} 秒")


class DailyLimitExceeded(CreditPhoneError):
    """当日请求配额已用完。"""

    def __init__(self, source: str, limit: int):
        self.source = source
        self.limit = limit
        super().__init__(f"[{source}] 今日请求次数已达上限 {limit}，明天自动恢复")