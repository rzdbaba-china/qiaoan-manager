# -*- coding: utf-8 -*-
"""各列表模块的自定义显示列定义与设置读写。

公司列表沿用历史键名 admin_columns / client_columns；其余模块使用
``<module>_<role>_columns`` 保存在系统设置 display 分区，管理端与客户端互不影响。
"""
from __future__ import annotations

from typing import Any

MODULES: dict[str, dict[str, Any]] = {
    "alerts": {
        "label": "到期预警",
        "roles": ("admin", "client"),
        "columns": [
            ("name", "公司名称", "公司信息"),
            ("credit_code", "统一社会信用代码", "公司信息"),
            ("safety_cert_no", "安许编号", "安全生产许可证"),
            ("safety_status", "安许状态", "安全生产许可证"),
            ("safety_valid_until", "安许到期时间", "安全生产许可证"),
            ("safety_days_left", "安许剩余天数", "安全生产许可证"),
            ("qual_cert_nos", "资质证书编号", "资质"),
            ("qual_valid_until", "资质到期时间", "资质"),
            ("qual_days_left", "资质剩余天数", "资质"),
            ("qual_status", "资质状态", "资质"),
            ("personnel_sufficient", "人员是否充足", "人员"),
            ("phone", "电话", "联系方式"),
            ("note", "备注", "其他"),
            ("action_status_label", "预警处置状态", "处置信息"),
            ("action_owner", "处置负责人", "处置信息"),
            ("action_note", "处置说明", "处置信息"),
            ("next_remind_at", "下次提醒日期", "处置信息"),
        ],
        "default": [
            "name", "credit_code", "safety_cert_no", "safety_valid_until", "safety_days_left",
            "qual_cert_nos", "qual_valid_until", "qual_days_left", "qual_status",
            "personnel_sufficient", "phone", "note",
        ],
    },
    "anomalies": {
        "label": "异常人员名单",
        "roles": ("admin", "client"),
        "columns": [
            ("personname", "姓名", "人员信息"),
            ("specialty_label", "注册类型", "人员信息"),
            ("corpname", "注册单位（平台）", "人员信息"),
            ("zczy", "注册专业", "人员信息"),
            ("stampnum", "执业印章号", "人员信息"),
            ("label_reasons", "标注原因", "异常标注"),
            ("effectdate", "有效期至", "异常标注"),
            ("company_name", "我司已售公司", "命中我司"),
            ("hit_status", "命中状态", "命中我司"),
            ("resolution", "处置结论", "处置信息"),
            ("handler", "处理人", "处置信息"),
            ("handled_at", "处理日期", "处置信息"),
            ("follow_note", "跟进备注", "处置信息"),
        ],
        "default": [
            "personname", "specialty_label", "corpname", "zczy", "stampnum",
            "label_reasons", "effectdate", "company_name", "hit_status", "resolution", "follow_note",
        ],
    },
    "abnormal": {
        "label": "异常公司",
        "roles": ("admin",),
        "columns": [
            ("credit_code", "统一社会信用代码", "公司信息"),
            ("name", "公司名称", "公司信息"),
            ("note", "备注", "公司信息"),
            ("abnormal_at", "纳入异常时间", "异常信息"),
            ("abnormal_reason", "异常说明", "异常信息"),
            ("last_attempt_at", "最近尝试时间", "异常信息"),
            ("last_error", "最近错误", "异常信息"),
        ],
        "default": [
            "credit_code", "name", "note", "abnormal_at", "abnormal_reason",
            "last_attempt_at", "last_error",
        ],
    },
    "person_alerts": {
        "label": "人员证书预警",
        "roles": ("admin", "client"),
        "columns": [
            ("company_name", "公司名称", "公司信息"),
            ("credit_code", "统一社会信用代码", "公司信息"),
            ("vip", "VIP", "公司信息"),
            ("owner", "负责人", "公司信息"),
            ("group_name", "客户分组", "公司信息"),
            ("personname", "姓名", "人员证书"),
            ("kind_label", "人员类别", "人员证书"),
            ("cert_category", "证书类别 / 工种", "人员证书"),
            ("post", "岗位 / 专业", "人员证书"),
            ("cert_no", "证书编号", "人员证书"),
            ("issuer", "发证单位", "人员证书"),
            ("issue_date", "发证日期", "人员证书"),
            ("valid_until", "有效期至", "人员证书"),
            ("days_left", "剩余天数", "人员证书"),
            ("status_text", "证书状态", "人员证书"),
            ("phone", "公司电话", "联系方式"),
        ],
        "default": [
            "company_name", "credit_code", "vip", "personname", "kind_label", "cert_category",
            "cert_no", "valid_until", "days_left", "status_text", "phone", "owner",
        ],
    },
    "jobs": {
        "label": "任务中心",
        "roles": ("admin",),
        "columns": [
            ("id", "#", "任务信息"),
            ("kind", "类型", "任务信息"),
            ("title", "标题", "任务信息"),
            ("status", "状态", "任务信息"),
            ("progress", "进度", "执行情况"),
            ("counts", "成功 / 失败", "执行情况"),
            ("created_at", "创建时间", "时间信息"),
            ("timestamps", "开始 / 结束", "时间信息"),
        ],
        "default": ["id", "kind", "title", "status", "progress", "counts", "created_at", "timestamps"],
    },
}


def role_of(user: dict) -> str:
    return "client" if (user or {}).get("role") == "client" else "admin"


def setting_key(module: str, role: str) -> str:
    return "%s_%s_columns" % (module, role)


def spec(module: str) -> dict:
    return MODULES[module]


def valid_keys(module: str) -> list[str]:
    return [c[0] for c in MODULES[module]["columns"]]


def default_columns(module: str) -> list[str]:
    return list(MODULES[module]["default"])


def all_columns(module: str) -> list[dict]:
    return [
        {"key": key, "label": label, "group": group}
        for key, label, group in MODULES[module]["columns"]
    ]


def label_map(module: str) -> dict[str, str]:
    return {key: label for key, label, _ in MODULES[module]["columns"]}


def resolve(display: dict, module: str, role: str) -> list[str]:
    valid = valid_keys(module)
    raw = (display or {}).get(setting_key(module, role))
    cols = [c for c in (raw if isinstance(raw, list) else default_columns(module)) if c in valid]
    if not cols:
        cols = default_columns(module)
    return cols


def page_meta(settings: dict, module: str, role: str) -> dict:
    display = (settings or {}).get("display") or {}
    cols = resolve(display, module, role)
    labels = label_map(module)
    return {
        "module": module,
        "columns": [{"key": c, "label": labels.get(c, c)} for c in cols],
        "all_columns": all_columns(module),
    }


def save_selection(display: dict, module: str, role: str, keys: list[str]) -> list[str]:
    valid = set(valid_keys(module))
    chosen = {str(c) for c in (keys or []) if str(c) in valid}
    ordered = [k for k in valid_keys(module) if k in chosen]
    if not ordered:
        return []
    display[setting_key(module, role)] = ordered
    return ordered


def display_keys() -> list[tuple[str, str]]:
    """返回 (模块, 设置键) 列表，供默认设置与保存校验使用。"""
    out = []
    for module, sp in MODULES.items():
        for role in sp["roles"]:
            out.append((module, setting_key(module, role)))
    return out