# -*- coding: utf-8 -*-
"""查询结果数据结构。"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional


@dataclass
class SourceResult:
    """单一数据源（qcc / tyc）的查询结果。"""

    source: str
    status: str = "error"  # ok（查到了企业页面） / notfound（查无此企业） / error
    name: Optional[str] = None
    reg_status: Optional[str] = None  # 工商登记状态：已注销 / 吊销 / 存续 …（页面未显示则空）
    phones: List[str] = field(default_factory=list)
    url: Optional[str] = None
    from_cache: bool = False
    blocked: bool = False
    login_required: bool = False
    error: Optional[str] = None
    elapsed_ms: int = 0

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "SourceResult":
        keys = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in d.items() if k in keys})


@dataclass
class LookupResult:
    """一次按统一社会信用代码查询的汇总结果。"""

    credit_code: str
    name: Optional[str] = None
    phones: List[str] = field(default_factory=list)
    sources: Dict[str, SourceResult] = field(default_factory=dict)
    from_cache: bool = False
    elapsed_ms: int = 0
    error: Optional[str] = None  # 仅 lookup_many 遇到非法代码等输入错误时使用

    # ---- 便捷访问 ----
    @property
    def first_phone(self) -> Optional[str]:
        return self.phones[0] if self.phones else None

    @property
    def phone(self) -> Optional[str]:
        """最先命中的电话（与 first_phone 等价）。"""
        return self.first_phone

    @property
    def ok(self) -> bool:
        return bool(self.phones)

    @property
    def errors(self) -> Dict[str, str]:
        return {k: v.error for k, v in self.sources.items() if v.error}

    @property
    def login_required_sources(self) -> List[str]:
        return [k for k, v in self.sources.items() if v.login_required]

    @property
    def blocked_sources(self) -> List[str]:
        return [k for k, v in self.sources.items() if v.blocked]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "credit_code": self.credit_code,
            "name": self.name,
            "phone": self.first_phone,
            "phones": list(self.phones),
            "ok": self.ok,
            "from_cache": self.from_cache,
            "elapsed_ms": self.elapsed_ms,
            "error": self.error,
            "errors": self.errors,
            "sources": {k: v.to_dict() for k, v in self.sources.items()},
        }

    # 同时支持 result["phone"] 这种字典风格访问
    def __getitem__(self, key: str) -> Any:
        return self.to_dict()[key]

    def __contains__(self, key: str) -> bool:
        return key in self.to_dict()