# -*- coding: utf-8 -*-
"""导出：公司列表（xlsx / csv）、单公司详尽信息（多工作表 xlsx）、异常名单。"""
from __future__ import annotations

import csv
import io
from datetime import date
from typing import Any, Optional

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .. import fields

HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
HEADER_FONT = Font(bold=True, color="FFFFFF", name="微软雅黑", size=10)
BODY_FONT = Font(name="微软雅黑", size=10)
WARN_FILL = PatternFill("solid", fgColor="FFF2CC")
DANGER_FILL = PatternFill("solid", fgColor="F8CBAD")
EXPIRED_FILL = PatternFill("solid", fgColor="F4B084")


def _cell_value(row: dict, col: str) -> Any:
    v = row.get(col, "")
    if isinstance(v, dict):
        return v.get("text", "")
    if v is None:
        return ""
    return v


def _style_sheet(ws, headers: list[str], widths: Optional[list[int]] = None) -> None:
    for i, h in enumerate(headers, start=1):
        c = ws.cell(row=1, column=i)
        c.fill = HEADER_FILL
        c.font = HEADER_FONT
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        w = (widths[i - 1] if widths and i - 1 < len(widths) else max(10, min(40, len(str(h)) * 2 + 6)))
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    ws.row_dimensions[1].height = 24


def xlsx_bytes(rows: list[dict], columns: list[str], title: str = "公司列表",
               labels: Optional[dict[str, str]] = None) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = title
    labels = labels or fields.FIELD_LABELS
    headers = [labels.get(c, c) for c in columns]
    ws.append(headers)
    widths = []
    for c in columns:
        if c in ("name", "address"):
            widths.append(42)
        elif c in ("qual_cert_nos", "qual_valid_until", "qual_issue_dates"):
            widths.append(24)
        elif c in ("credit_code", "safety_cert_no"):
            widths.append(22)
        elif c in ("note", "last_error"):
            widths.append(28)
        elif c in ("created_at", "fetched_at", "last_attempt_at", "detail_fetched_at", "updated_at"):
            widths.append(20)
        else:
            widths.append(14)
    _style_sheet(ws, headers, widths)
    for r in rows:
        vals = []
        for c in columns:
            v = r.get(c, "")
            if c in ("safety_days_left", "qual_days_left") and v == "":
                v = ""
            vals.append(v)
        ws.append(vals)
    for ri in range(2, ws.max_row + 1):
        for ci in range(1, len(columns) + 1):
            cell = ws.cell(row=ri, column=ci)
            cell.font = BODY_FONT
            cell.alignment = Alignment(vertical="center", wrap_text=False)
    wb.save(_bio := io.BytesIO())
    return _bio.getvalue()


def csv_bytes(rows: list[dict], columns: list[str], labels: Optional[dict[str, str]] = None) -> bytes:
    labels = labels or fields.FIELD_LABELS
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([labels.get(c, c) for c in columns])
    for r in rows:
        w.writerow([r.get(c, "") for c in columns])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def detail_xlsx_bytes(detail: dict) -> bytes:
    """单公司详尽信息：概况 + 资质资格 + 注册人员 + 三类人员 + 特种工人 + 技术工人（+职称人员）。"""
    comp = detail["company"]
    data = detail.get("data") or {}
    wb = Workbook()
    # ---- 概况 ----
    ws = wb.active
    ws.title = "公司概况"
    ws.append(["项目", "内容"])
    _style_sheet(ws, ["项目", "内容"], [26, 70])
    basic = (data.get("basic") or {})
    saf = basic.get("safety_license") or {}
    rows = [
        ("公司名称", comp.get("name") or basic.get("name") or ""),
        ("统一社会信用代码", comp.get("credit_code") or ""),
        ("法定代表人", comp.get("legal_rep") or basic.get("legal_rep") or ""),
        ("注册属地", comp.get("city") or basic.get("reg_location") or ""),
        ("企业经营地址", comp.get("address") or basic.get("address") or ""),
        ("登记注册类型", comp.get("reg_type") or basic.get("reg_type") or ""),
        ("注册资本(万元)", comp.get("registered_capital_wan") or basic.get("registered_capital_wan") or ""),
        ("安许编号", comp.get("safety_cert_no") or saf.get("cert_no") or ""),
        ("安许发证日期", comp.get("safety_issue_date") or saf.get("issue_date") or ""),
        ("安许到期时间", comp.get("safety_valid_until") or saf.get("valid_until") or ""),
        ("安许证书状态", comp.get("safety_status") or saf.get("status") or ""),
        ("资质证书编号", comp.get("qual_cert_nos") or ""),
        ("资质发证日期", comp.get("qual_issue_dates") or ""),
        ("资质到期时间", comp.get("qual_valid_until") or ""),
        ("资质状态", comp.get("qual_status") or ""),
        ("人员是否充足", comp.get("personnel_sufficient") or ""),
        ("电话", comp.get("phone") or ""),
        ("详尽信息获取时间", detail.get("fetched_at") or ""),
    ]
    for k, v in rows:
        ws.append([k, v])
    for ri in range(2, ws.max_row + 1):
        ws.cell(row=ri, column=1).font = Font(name="微软雅黑", size=10, bold=True)
        ws.cell(row=ri, column=2).font = BODY_FONT
        ws.cell(row=ri, column=2).alignment = Alignment(wrap_text=True, vertical="center")
    # ---- 资质资格 ----
    ws2 = wb.create_sheet("资质资格")
    q_headers = ["序号", "证书编号", "发证机关", "发证日期", "有效期至", "资质名称", "等级", "类别", "资质状态"]
    ws2.append(q_headers)
    _style_sheet(ws2, q_headers, [6, 18, 22, 12, 12, 40, 10, 14, 14])
    idx = 0
    for cert in ((data.get("qualifications") or {}).get("certs") or []):
        for it in cert.get("items") or []:
            idx += 1
            ws2.append([idx, cert.get("cert_no") or "", cert.get("organ") or "", cert.get("issue_date") or "",
                        cert.get("valid_until") or "", it.get("name") or "", it.get("level") or "",
                        it.get("category") or "", it.get("status") or ""])
            if it.get("abnormal"):
                for ci in range(1, len(q_headers) + 1):
                    ws2.cell(row=ws2.max_row, column=ci).fill = DANGER_FILL
    # ---- 人员分表 ----
    persons = detail.get("persons") or {}
    for kind in fields.PERSON_KINDS:
        key, label = kind["key"], kind["label"]
        arr = persons.get(key) or []
        ws3 = wb.create_sheet(label[:31])
        headers = [lb for _, lb in kind["columns"]]
        ws3.append(headers)
        _width_map = {"name": 12, "id_card": 22, "gender": 7, "cert_category": 24, "post": 26, "title": 18,
                      "cert_no": 28, "issuer": 28, "issue_date": 13, "valid_until": 13,
                      "other_dept_cert": 46, "extra": 30}
        _style_sheet(ws3, headers, [_width_map.get(col, 14) for col, _ in kind["columns"]])
        for p in arr:
            vals = []
            for col, _ in kind["columns"]:
                if col == "extra":
                    vals.append(p.get("extra_text") or "")
                elif col == "other_dept_cert":
                    vals.append(p.get("other_dept_cert") or p.get("extra", {}).get("其他部门证书") or "")
                else:
                    vals.append(p.get(col) or "")
            ws3.append(vals)
        for ri in range(2, ws3.max_row + 1):
            for ci in range(1, len(headers) + 1):
                ws3.cell(row=ri, column=ci).font = BODY_FONT
                ws3.cell(row=ri, column=ci).alignment = Alignment(wrap_text=True, vertical="center")
    wb.save(_bio := io.BytesIO())
    return _bio.getvalue()


def anomaly_xlsx_bytes(items: list[dict]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "异常注册人员"
    headers = ["序号", "姓名", "注册类型及等级", "注册单位", "注册专业", "执业印章号", "标注原因", "有效期至", "是否命中我司已售"]
    ws.append(headers)
    _style_sheet(ws, headers, [6, 10, 18, 34, 22, 22, 30, 12, 16])
    for i, it in enumerate(items, start=1):
        ws.append([i, it.get("personname") or "", it.get("specialty_label") or "", it.get("corpname") or "",
                   it.get("zczy") or "", it.get("stampnum") or "", it.get("label_reasons") or "",
                   it.get("effectdate") or "", "是" if it.get("is_hit") else ""])
    for ri in range(2, ws.max_row + 1):
        for ci in range(1, len(headers) + 1):
            ws.cell(row=ri, column=ci).font = BODY_FONT
    wb.save(_bio := io.BytesIO())
    return _bio.getvalue()