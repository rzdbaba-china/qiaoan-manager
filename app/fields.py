# -*- coding: utf-8 -*-
"""字段目录：管理端可选显示列、客户端固定可见列、到期计算辅助。"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Optional

# (key, 中文列名, 分组)
FIELD_DEFS: list[tuple[str, str, str]] = [
    ("credit_code", "统一社会信用代码", "基本信息"),
    ("name", "公司名称", "基本信息"),
    ("legal_rep", "法定代表人", "基本信息"),
    ("city", "注册属地", "基本信息"),
    ("address", "企业经营地址", "基本信息"),
    ("reg_type", "登记注册类型", "基本信息"),
    ("registered_capital_wan", "注册资本(万元)", "基本信息"),
    ("established", "成立日期", "基本信息"),
    ("safety_cert_no", "安许编号", "安全生产许可证"),
    ("safety_status", "安许状态", "安全生产许可证"),
    ("safety_issue_date", "安许发证日期", "安全生产许可证"),
    ("safety_valid_until", "安许到期时间", "安全生产许可证"),
    ("safety_days_left", "安许剩余天数", "安全生产许可证"),
    ("qual_cert_nos", "资质证书编号", "资质"),
    ("qual_issue_dates", "资质发证日期", "资质"),
    ("qual_valid_until", "资质到期时间", "资质"),
    ("qual_days_left", "资质剩余天数", "资质"),
    ("qual_status", "资质状态", "资质"),
    ("qual_count", "资质项数", "资质"),
    ("qual_abnormal_count", "异常标注数", "资质"),
    ("personnel_sufficient", "人员是否充足", "人员"),
    ("phone", "电话", "联系方式"),
    ("phones", "全部电话", "联系方式"),
    ("phone_source", "电话来源", "联系方式"),
    ("phone_updated_at", "电话更新时间", "联系方式"),
    ("fetched_at", "上次查询日期", "查询信息"),
    ("last_attempt_at", "最近尝试时间", "查询信息"),
    ("detail_fetched_at", "详尽信息获取时间", "查询信息"),
    ("fetch_status", "查询状态", "查询信息"),
    ("last_error", "最近错误", "查询信息"),
    ("note", "备注", "其他"),
    ("group_name", "客户分组", "客户信息"),
    ("owner", "负责人", "客户信息"),
    ("sold_at", "已售日期", "其他"),
    ("created_at", "录入时间", "其他"),
    ("vip", "VIP客户组", "其他"),
    ("is_abnormal", "异常公司", "查询信息"),
    ("abnormal_reason", "异常说明", "查询信息"),
    ("abnormal_at", "纳入异常时间", "查询信息"),
]

FIELDS: dict[str, dict] = {
    key: {"key": key, "label": label, "group": group}
    for key, label, group in FIELD_DEFS
}
ALL_COLUMNS: list[str] = [k for k, _, _ in FIELD_DEFS]
FIELD_LABELS: dict[str, str] = {k: v["label"] for k, v in FIELDS.items()}

# 客户端固定可见的重要信息（外加电话，电话允许复制）
CLIENT_COLUMNS: list[str] = [
    "name", "credit_code", "safety_cert_no", "safety_status", "safety_valid_until",
    "qual_cert_nos", "qual_valid_until", "qual_status", "personnel_sufficient", "phone",
]

# 接口只对客户端返回这些字段（白名单，服务端强制）
CLIENT_WHITELIST: tuple[str, ...] = tuple(CLIENT_COLUMNS)

ADMIN_DEFAULT_COLUMNS: list[str] = [
    "credit_code", "name", "legal_rep", "safety_cert_no", "safety_status", "safety_valid_until",
    "qual_cert_nos", "qual_valid_until", "qual_status", "personnel_sufficient",
    "phone", "fetched_at", "note", "vip",
]


def safety_status_text(row: dict) -> str:
    """安许状态只取网页原文；网页证书状态为空且查不到安许证书时显示「无」，不做日期推断。"""
    raw = str(row.get("safety_status") or "").strip()
    if raw:
        return raw
    status = str(row.get("fetch_status") or "").strip()
    if status in ("ok", "partial") and not str(row.get("safety_cert_no") or "").strip():
        return "无"
    return ""

# 人员分类（详尽信息，列按「四库信息模板」企业信息页样式整理）
PERSON_KINDS: list[dict] = [
    {
        "key": "registered", "label": "注册人员",
        "columns": [
            ("name", "姓名"), ("id_card", "身份证号"), ("gender", "性别"), ("cert_category", "注册类型及等级"),
            ("post", "注册专业"), ("cert_no", "执业印章号/注册号"), ("issuer", "注册单位"),
            ("valid_until", "有效期至"), ("extra", "其他"),
        ],
    },
    {
        "key": "three_types", "label": "三类人员",
        "columns": [
            ("name", "姓名"), ("id_card", "身份证号"), ("gender", "性别"), ("cert_category", "类别"),
            ("post", "岗位 / 安全资质类别"), ("title", "职称"), ("cert_no", "证书编号"),
            ("issue_date", "发证日期"), ("valid_until", "有效期至"), ("issuer", "发证单位"),
            ("other_dept_cert", "其他部门证书"), ("extra", "备注"),
        ],
    },
    {
        "key": "special_workers", "label": "特种工人",
        "columns": [
            ("name", "姓名"), ("id_card", "身份证号"), ("gender", "性别"), ("cert_category", "工种"),
            ("cert_no", "证书编号"), ("issue_date", "发证日期"), ("valid_until", "有效期至"),
            ("issuer", "发证单位"), ("extra", "其他"),
        ],
    },
    {
        "key": "technical_workers", "label": "技术工人",
        "columns": [
            ("name", "姓名"), ("id_card", "身份证号"), ("gender", "性别"), ("cert_category", "工种"),
            ("cert_no", "证书编号"), ("issue_date", "发证日期"), ("issuer", "单位"),
            ("extra", "其他"),
        ],
    },
    {
        "key": "titles", "label": "职称人员",
        "columns": [
            ("name", "姓名"), ("id_card", "身份证号"), ("gender", "性别"), ("cert_category", "职称类别"),
            ("title", "职称"), ("cert_no", "证书编号"), ("issue_date", "发证日期"),
            ("issuer", "发证单位"), ("extra", "其他"),
        ],
    },
]
PERSON_KIND_LABELS = {k["key"]: k["label"] for k in PERSON_KINDS}


def parse_date(s: Any) -> Optional[date]:
    if not s:
        return None
    if isinstance(s, date) and not isinstance(s, datetime):
        return s
    txt = str(s).strip()
    if not txt:
        return None
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y%m%d", "%Y年%m月%d日"):
        try:
            return datetime.strptime(txt[:10] if fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d") else txt, fmt).date()
        except Exception:
            continue
    try:
        return datetime.strptime(txt[:10], "%Y-%m-%d").date()
    except Exception:
        return None


def split_dates(s: Any) -> list[date]:
    if not s:
        return []
    out: list[date] = []
    for part in str(s).replace(",", "、").replace("，", "、").replace(";", "、").replace("；", "、").split("、"):
        d = parse_date(part.strip())
        if d and d not in out:
            out.append(d)
    return sorted(out)


def qual_expiry_date(qual_valid_until: Any, today: Optional[date] = None) -> Optional[date]:
    """资质到期时间可能有多张证书不同日期：取「今天及以后最近的一个」；全都过期则取最晚那个。"""
    today = today or date.today()
    ds = split_dates(qual_valid_until)
    if not ds:
        return None
    future = [d for d in ds if d >= today]
    return future[0] if future else ds[-1]


def days_between(d: Optional[date], today: Optional[date] = None) -> Optional[int]:
    if not d:
        return None
    today = today or date.today()
    return (d - today).days


def expiry_state(days: Optional[int], thresholds: list[int]) -> dict:
    """根据剩余天数与阈值列表返回告警级别。level: 0 正常/未知, 1 关注, 2 预警, 3 紧急, 4 已过期。"""
    if days is None:
        return {"level": 0, "state": "unknown", "text": "—"}
    if days < 0:
        return {"level": 4, "state": "expired", "text": f"已过期 {-days} 天"}
    ths = sorted({int(x) for x in (thresholds or []) if int(x) >= 0})
    level = 0
    if ths:
        hi = max(ths)
        if days <= hi:
            # 越接近到期级别越高：<=最小阈值 → 3；<=次小 → 2；其余 → 1
            level = 1
            if len(ths) >= 2 and days <= ths[1]:
                level = 2
            if days <= ths[0]:
                level = 3
            if len(ths) >= 3 and days <= ths[1] and days > ths[0]:
                level = 2
    return {"level": level, "state": "ok" if level == 0 else "alert", "text": f"{days} 天后到期" if days > 0 else "今天到期"}


FETCH_STATUS_LABELS = {
    "pending": "待查询",
    "ok": "正常",
    "partial": "部分成功",
    "error": "查询失败",
    "notfound": "平台未查到",
}


def decorate(row: dict, alarm: Optional[dict] = None, today: Optional[date] = None) -> dict:
    """给数据库行补充计算字段（剩余天数、告警级别、状态中文名）。"""
    today = today or date.today()
    alarm = alarm or {}
    thresholds_s = alarm.get("safety_days") or [90, 60, 30, 7]
    thresholds_q = alarm.get("qual_days") or [90, 60, 30, 7]
    d = dict(row)
    s_date = parse_date(d.get("safety_valid_until"))
    q_date = qual_expiry_date(d.get("qual_valid_until"), today)
    s_days = days_between(s_date, today)
    q_days = days_between(q_date, today)
    d["safety_days_left"] = s_days if s_days is not None else ""
    d["qual_days_left"] = q_days if q_days is not None else ""
    d["safety_alert"] = expiry_state(s_days, thresholds_s)
    d["qual_alert"] = expiry_state(q_days, thresholds_q)
    d["safety_status"] = safety_status_text(d)
    d["fetch_status_label"] = FETCH_STATUS_LABELS.get(d.get("fetch_status") or "", d.get("fetch_status") or "")
    d["vip"] = 1 if d.get("vip") else 0
    d["is_vip"] = bool(d.get("vip"))
    d["is_abnormal"] = 1 if d.get("is_abnormal") else 0
    # 人员是否充足（兜底：如果库里没写，按资质状态推断）
    if not d.get("personnel_sufficient") or d.get("personnel_sufficient") == "未知":
        if d.get("qual_status") == "注册人员不足":
            d["personnel_sufficient"] = "不足"
        elif d.get("qual_status") == "正常" or (d.get("qual_cert_nos") or "").strip():
            d["personnel_sufficient"] = "充足"
        else:
            d["personnel_sufficient"] = "未知"
    return d


def alarm_rank(d: dict) -> int:
    """行告警严重程度（用于排序/统计）：取安许和资质中更严重的。"""
    return max(int(d.get("safety_alert", {}).get("level", 0)), int(d.get("qual_alert", {}).get("level", 0)))


def project(row: dict, columns: list[str]) -> dict:
    """按列清单投影一行（只保留需要的字段）。"""
    return {k: row.get(k, "") for k in columns}


def normalize_company_name(name: str) -> str:
    """公司名称归一化（用于异常名单比对）：去空白、全角括号转半角。"""
    s = (name or "").strip()
    s = s.replace(" ", "").replace("\u3000", "")
    s = s.replace("（", "(").replace("）", ")")
    return s