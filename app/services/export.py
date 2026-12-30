# -*- coding: utf-8 -*-
"""导出：公司列表（xlsx / csv）、单公司详尽信息（多工作表 xlsx）、异常名单。"""
from __future__ import annotations

import csv
import io
import json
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


def _fill_body_style(ws, wrap: bool = True) -> None:
    for ri in range(2, ws.max_row + 1):
        for ci in range(1, ws.max_column + 1):
            cell = ws.cell(row=ri, column=ci)
            cell.font = BODY_FONT
            cell.alignment = Alignment(vertical="center", wrap_text=wrap)


def _mask_secrets(obj):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if any(s in kl for s in ("token", "secret", "password", "passwd", "cookie", "authorization", "credential")):
                out[k] = "***"
            else:
                out[k] = _mask_secrets(v)
        return out
    if isinstance(obj, list):
        return [_mask_secrets(x) for x in obj]
    return obj


def system_xlsx_bytes() -> bytes:
    """整个系统的业务数据导出（多工作表 Excel，供查看/分析/存档）。"""
    from .. import config, db, fields as f
    from . import companies

    settings = db.get_settings()
    rows = companies.list_all(alarm=settings.get("alarm") or {}, include_abnormal=True)
    wb = Workbook()

    # ---- 导出说明 ----
    ws = wb.active
    ws.title = "导出说明"
    with db.get_db() as conn:
        counts = {
            "details": conn.execute("SELECT COUNT(*) c FROM company_details").fetchone()["c"],
            "persons": conn.execute("SELECT COUNT(*) c FROM company_persons").fetchone()["c"],
            "anomalies": conn.execute("SELECT COUNT(*) c FROM anomaly_records").fetchone()["c"],
            "jobs": conn.execute("SELECT COUNT(*) c FROM jobs").fetchone()["c"],
        }
    info = [
        ("系统名称", config.APP_NAME),
        ("系统版本", config.VERSION),
        ("导出时间", config.now_str()),
        ("公司总数", len(rows)),
        ("正常公司数", sum(1 for r in rows if not int(r.get("is_abnormal") or 0))),
        ("异常公司数", sum(1 for r in rows if int(r.get("is_abnormal") or 0))),
        ("已获取详尽信息公司数", counts["details"]),
        ("人员记录总数", counts["persons"]),
        ("异常注册人员记录数", counts["anomalies"]),
        ("任务记录总数", counts["jobs"]),
        ("说明", "本文件导出系统内全部业务数据，供查看、分析、存档使用。"
                 "如需完整恢复系统（含账号、设置、任务记录），请使用「立即备份并下载」生成的 zip 完整备份包导入恢复。"
                 "身份证号仅保留系统已获取的值（平台脱敏的保持脱敏）。"),
    ]
    ws.append(["项目", "内容"])
    for k, v in info:
        ws.append([k, v])
    _style_sheet(ws, ["项目", "内容"], [26, 96])
    _fill_body_style(ws, wrap=True)

    # ---- 公司列表（全部字段，含到期时间） ----
    ws = wb.create_sheet("公司列表")
    cols = list(f.ALL_COLUMNS)
    headers = [f.FIELD_LABELS.get(c, c) for c in cols]
    ws.append(headers)
    widths = []
    for c in cols:
        if c in ("name", "address"):
            widths.append(38)
        elif c in ("qual_cert_nos", "qual_issue_dates", "qual_valid_until"):
            widths.append(24)
        elif c in ("credit_code", "safety_cert_no", "safety_valid_until"):
            widths.append(20)
        elif c in ("note", "last_error", "abnormal_reason"):
            widths.append(28)
        elif c.endswith("_at"):
            widths.append(20)
        else:
            widths.append(14)
    _style_sheet(ws, headers, widths)
    for r in rows:
        vals = []
        for c in cols:
            v = r.get(c, "")
            if isinstance(v, dict):
                v = v.get("text", "")
            vals.append(v if v is not None else "")
        ws.append(vals)
    _fill_body_style(ws, wrap=False)

    # ---- 异常公司 ----
    ws = wb.create_sheet("异常公司")
    ab_cols = [
        ("credit_code", "统一社会信用代码"), ("name", "公司名称"), ("note", "备注"),
        ("abnormal_reason", "异常说明"), ("abnormal_at", "纳入异常时间"),
        ("last_attempt_at", "最近尝试时间"), ("last_error", "最近错误"),
        ("fetched_at", "上次查询日期"), ("detail_fetched_at", "详尽信息获取时间"),
    ]
    ws.append([lb for _, lb in ab_cols])
    _style_sheet(ws, [lb for _, lb in ab_cols], [22, 34, 24, 32, 20, 20, 32, 20, 20])
    for r in rows:
        if int(r.get("is_abnormal") or 0):
            ws.append([r.get(k, "") or "" for k, _ in ab_cols])
    _fill_body_style(ws, wrap=True)

    # ---- 资质资格（汇总全部公司详尽信息） ----
    ws = wb.create_sheet("资质资格")
    q_headers = ["统一社会信用代码", "公司名称", "证书编号", "发证机关", "发证日期", "有效期至",
                 "资质名称", "等级", "类别", "资质状态", "是否异常标注"]
    ws.append(q_headers)
    _style_sheet(ws, q_headers, [22, 34, 18, 24, 12, 12, 38, 10, 14, 14, 12])
    with db.get_db() as conn:
        det_rows = [dict(r) for r in conn.execute(
            "SELECT c.credit_code, c.name AS company_name, d.data_json "
            "FROM company_details d JOIN companies c ON c.id=d.company_id ORDER BY c.id"
        ).fetchall()]
    for dr in det_rows:
        try:
            data = json.loads(dr.get("data_json") or "{}")
        except Exception:
            continue
        certs = ((data.get("qualifications") or {}).get("certs") or [])
        for cert in certs:
            items = cert.get("items") or []
            if not items:
                ws.append([dr.get("credit_code") or "", dr.get("company_name") or "",
                           cert.get("cert_no") or "", cert.get("organ") or "",
                           cert.get("issue_date") or "", cert.get("valid_until") or "",
                           "", "", "", "", ""])
            for it in items:
                ws.append([dr.get("credit_code") or "", dr.get("company_name") or "",
                           cert.get("cert_no") or "", cert.get("organ") or "",
                           cert.get("issue_date") or "", cert.get("valid_until") or "",
                           it.get("name") or "", it.get("level") or "", it.get("category") or "",
                           it.get("status") or "", "是" if it.get("abnormal") else ""])
    _fill_body_style(ws, wrap=True)

    # ---- 人员分表 ----
    width_map = {"name": 12, "id_card": 22, "gender": 7, "cert_category": 24, "post": 26, "title": 18,
                 "cert_no": 28, "issuer": 28, "issue_date": 13, "valid_until": 13,
                 "other_dept_cert": 46, "extra": 30}
    with db.get_db() as conn:
        for kind in f.PERSON_KINDS:
            key, label = kind["key"], kind["label"]
            ws = wb.create_sheet(label[:31])
            headers = ["统一社会信用代码", "公司名称"] + [lb for _, lb in kind["columns"]]
            ws.append(headers)
            _style_sheet(ws, headers, [22, 30] + [width_map.get(col, 14) for col, _ in kind["columns"]])
            prows = [dict(r) for r in conn.execute(
                "SELECT p.*, c.credit_code AS company_credit_code, c.name AS company_name "
                "FROM company_persons p JOIN companies c ON c.id=p.company_id "
                "WHERE p.kind=? ORDER BY c.id, p.seq, p.id", (key,)).fetchall()]
            for row in prows:
                try:
                    extra = json.loads(row.get("extra_json") or "{}")
                except Exception:
                    extra = {}
                vals = [row.get("company_credit_code") or "", row.get("company_name") or ""]
                for col, _ in kind["columns"]:
                    if col == "extra":
                        rest = {k: v for k, v in extra.items() if k not in ("身份证号", "其他部门证书")}
                        vals.append("；".join("%s:%s" % (k, v) for k, v in rest.items()))
                    elif col == "id_card":
                        vals.append(extra.get("身份证号") or "")
                    elif col == "other_dept_cert":
                        vals.append(extra.get("其他部门证书") or "")
                    else:
                        vals.append(row.get(col) or "")
                ws.append(vals)
            _fill_body_style(ws, wrap=True)

    # ---- 异常注册人员 ----
    ws = wb.create_sheet("异常注册人员")
    a_headers = ["姓名", "注册类型及等级", "注册单位（平台）", "注册专业", "执业印章号", "标注原因",
                 "有效期至", "名单状态", "首次发现时间", "最近发现时间",
                 "命中公司统一社会信用代码", "命中公司名称", "VIP", "命中状态",
                 "处置结论", "处理人", "处理日期", "跟进备注"]
    ws.append(a_headers)
    _style_sheet(ws, a_headers, [10, 18, 34, 22, 22, 30, 12, 10, 20, 20, 22, 30, 8, 10, 24, 12, 20, 36])
    try:
        from .anomaly import SPECIALTY_LABELS
    except Exception:
        SPECIALTY_LABELS = {}
    with db.get_db() as conn:
        recs = [dict(r) for r in conn.execute(
            "SELECT * FROM anomaly_records ORDER BY corpname, personname").fetchall()]
        hit_rows = [dict(r) for r in conn.execute(
            "SELECT h.anomaly_id, h.is_new, h.acknowledged, h.resolution, h.handler, h.handled_at, h.follow_note, "
            "c.credit_code, c.name AS company_name, c.vip "
            "FROM anomaly_hits h LEFT JOIN companies c ON c.id=h.company_id ORDER BY h.id").fetchall()]
    hit_map: dict[str, list[dict]] = {}
    for h in hit_rows:
        hit_map.setdefault(str(h.get("anomaly_id") or ""), []).append(h)
    for rec in recs:
        hs = hit_map.get(str(rec.get("id") or "")) or [None]
        for h in hs:
            if h:
                status = "已处理" if int(h.get("acknowledged") or 0) else ("新命中" if int(h.get("is_new") or 0) else "已命中")
            else:
                status = ""
            ws.append([
                rec.get("personname") or "",
                SPECIALTY_LABELS.get(rec.get("specialtytypnum") or "", rec.get("specialtytypnum") or ""),
                rec.get("corpname") or "", rec.get("zczy") or "", rec.get("stampnum") or "",
                rec.get("label_reasons") or "", rec.get("effectdate") or "",
                "有效" if int(rec.get("active") if rec.get("active") is not None else 1) else "已失效",
                rec.get("first_seen_at") or "", rec.get("last_seen_at") or "",
                (h or {}).get("credit_code") or "", (h or {}).get("company_name") or "",
                "是" if h and int(h.get("vip") or 0) else "", status,
                (h or {}).get("resolution") or "", (h or {}).get("handler") or "",
                (h or {}).get("handled_at") or "", (h or {}).get("follow_note") or "",
            ])
    _fill_body_style(ws, wrap=True)

    # ---- 预警处置 ----
    ws = wb.create_sheet("预警处置")
    e_headers = ["公司名称", "统一社会信用代码", "处置状态", "处置负责人", "处置说明", "下次提醒日期", "更新时间", "更新人"]
    ws.append(e_headers)
    _style_sheet(ws, e_headers, [30, 20, 12, 12, 40, 14, 20, 12])
    with db.get_db() as conn:
        erows = [dict(r) for r in conn.execute(
            "SELECT c.name, c.credit_code, a.* FROM alert_actions a JOIN companies c ON c.id=a.company_id ORDER BY a.updated_at DESC").fetchall()]
    for a in erows:
        ws.append([a.get("name") or "", a.get("credit_code") or "", a.get("status") or "", a.get("owner") or "",
                   a.get("note") or "", a.get("next_remind_at") or "", a.get("updated_at") or "", a.get("updated_by") or ""])
    _fill_body_style(ws, wrap=True)

    # ---- 附件清单 ----
    ws = wb.create_sheet("附件清单")
    at_headers = ["公司名称", "统一社会信用代码", "类型", "文件名", "大小(KB)", "说明", "上传人", "上传时间"]
    ws.append(at_headers)
    _style_sheet(ws, at_headers, [30, 20, 12, 32, 10, 30, 12, 20])
    with db.get_db() as conn:
        atrows = [dict(r) for r in conn.execute(
            "SELECT c.name, c.credit_code, t.* FROM attachments t JOIN companies c ON c.id=t.company_id ORDER BY t.id DESC").fetchall()]
    for a in atrows:
        ws.append([a.get("name") or "", a.get("credit_code") or "", a.get("category") or "", a.get("filename") or "",
                   round((a.get("size") or 0) / 1024.0, 1), a.get("note") or "", a.get("uploaded_by") or "", a.get("uploaded_at") or ""])
    _fill_body_style(ws, wrap=False)

    # ---- 公司数据变更记录 ----
    ws = wb.create_sheet("公司变更记录")
    c_headers = ["时间", "公司名称", "统一社会信用代码", "来源", "字段", "原值", "新值", "操作人"]
    ws.append(c_headers)
    _style_sheet(ws, c_headers, [20, 30, 20, 12, 14, 30, 30, 12])
    with db.get_db() as conn:
        crows = [dict(r) for r in conn.execute(
            "SELECT cc.*, c.name company_name, c.credit_code FROM company_changes cc "
            "LEFT JOIN companies c ON c.id=cc.company_id ORDER BY cc.id DESC LIMIT 5000").fetchall()]
    for ch in crows:
        ws.append([ch.get("changed_at") or "", ch.get("company_name") or "", ch.get("credit_code") or "",
                   ch.get("source") or "", ch.get("field") or "", ch.get("old_value") or "",
                   ch.get("new_value") or "", ch.get("changed_by") or ""])
    _fill_body_style(ws, wrap=True)

    # ---- 人员证书到期预警 ----
    try:
        from . import ops
        pa = ops.person_alerts(status="all")
        ws = wb.create_sheet("人员证书到期预警")
        p_headers = ["公司名称", "统一社会信用代码", "VIP", "负责人", "姓名", "人员类别", "证书类别/工种",
                     "岗位/专业", "证书编号", "发证单位", "发证日期", "有效期至", "剩余天数", "状态"]
        ws.append(p_headers)
        _style_sheet(ws, p_headers, [28, 20, 8, 10, 10, 12, 18, 14, 24, 22, 12, 12, 10, 14])
        for p in pa.get("items") or []:
            ws.append([p.get(k) or "" for k in (
                "company_name", "credit_code", "vip", "owner", "personname", "kind_label", "cert_category",
                "post", "cert_no", "issuer", "issue_date", "valid_until", "days_left", "status_text")])
        _fill_body_style(ws, wrap=True)
    except Exception:
        pass

    # ---- 任务记录 ----
    ws = wb.create_sheet("任务记录")
    j_headers = ["#", "类型", "标题", "状态", "总数", "已完成", "成功", "失败", "说明", "发起人", "创建时间", "开始时间", "结束时间"]
    ws.append(j_headers)
    _style_sheet(ws, j_headers, [8, 12, 34, 10, 8, 8, 8, 8, 40, 12, 20, 20, 20])
    kind_labels = {"refresh": "批量查询", "detail": "详尽信息", "phone": "电话查询", "anomaly": "异常名单", "check_login": "登录态检查", "export": "整系统导出"}
    with db.get_db() as conn:
        jrows = [dict(r) for r in conn.execute(
            "SELECT id, kind, title, status, total, done, ok_count, fail_count, message, created_by, "
            "created_at, started_at, finished_at FROM jobs ORDER BY id DESC").fetchall()]
    for j in jrows:
        ws.append([j.get("id"), kind_labels.get(j.get("kind") or "", j.get("kind") or ""), j.get("title") or "",
                   j.get("status") or "", j.get("total") or 0, j.get("done") or 0, j.get("ok_count") or 0,
                   j.get("fail_count") or 0, j.get("message") or "", j.get("created_by") or "",
                   j.get("created_at") or "", j.get("started_at") or "", j.get("finished_at") or ""])
    _fill_body_style(ws, wrap=True)

    # ---- 系统设置（脱敏后的配置快照） ----
    ws = wb.create_sheet("系统设置")
    s_headers = ["配置分区", "内容（JSON，敏感字段已隐藏）"]
    ws.append(s_headers)
    _style_sheet(ws, s_headers, [20, 110])
    for sec, val in (settings or {}).items():
        txt = json.dumps(_mask_secrets(val), ensure_ascii=False, indent=2)
        ws.append([sec, txt[:32000]])
    _fill_body_style(ws, wrap=True)

    # ---- 备份记录 ----
    ws = wb.create_sheet("备份记录")
    b_headers = ["#", "文件名", "类型", "大小(KB)", "备注", "时间", "操作人"]
    ws.append(b_headers)
    _style_sheet(ws, b_headers, [8, 36, 12, 12, 28, 20, 12])
    with db.get_db() as conn:
        brows = [dict(r) for r in conn.execute(
            "SELECT id, filename, kind, size, note, created_at, created_by FROM backup_logs ORDER BY id DESC").fetchall()]
    for b in brows:
        ws.append([b.get("id"), b.get("filename") or "", b.get("kind") or "",
                   round((b.get("size") or 0) / 1024.0, 1), b.get("note") or "",
                   b.get("created_at") or "", b.get("created_by") or ""])
    _fill_body_style(ws, wrap=False)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def company_account_template_xlsx(companies_rows: Optional[list[dict]] = None) -> bytes:
    """公司账号（政务网 / 三类人员延期）批量导入模板：预填现有公司信用代码与名称。"""
    wb = Workbook()
    ws = wb.active
    ws.title = "公司账号导入"
    headers = ["统一社会信用代码", "公司名称（可选）", "政务网账号", "政务网密码",
               "三类人员延期账号", "三类人员延期密码"]
    ws.append(headers)
    _style_sheet(ws, headers, [24, 34, 22, 22, 24, 24])
    input_fill = PatternFill("solid", fgColor="FFF8DB")
    for comp in (companies_rows or []):
        ws.append([comp.get("credit_code") or "", comp.get("name") or "", "", "", "", ""])
        ri = ws.max_row
        for ci in range(1, 7):
            ws.cell(row=ri, column=ci).font = BODY_FONT
            ws.cell(row=ri, column=ci).alignment = Alignment(vertical="center")
        for ci in (3, 4, 5, 6):
            ws.cell(row=ri, column=ci).fill = input_fill
    ws.freeze_panes = "A2"
    ws2 = wb.create_sheet("填写说明")
    ws2.append(["填写说明"])
    _style_sheet(ws2, ["填写说明"], [100])
    notes = [
        "1. 请在「公司账号导入」工作表填写黄色底纹的账号/密码列；统一社会信用代码和公司名称至少填写一项。",
        "2. 匹配规则：优先按统一社会信用代码匹配公司库；未填信用代码或信用代码未匹配时，按公司名称匹配（支持公司全称或常用简称，自动补全对应公司全称）。",
        "3. 只有唯一匹配到一家公司时才会导入；公司名称匹配不到、或简称匹配到多家公司时，该行直接不导入并列入失败明细（匹配多家请填写统一社会信用代码）。",
        "4. 空白单元格不会覆盖系统中已有内容；只有填写了内容的列才会更新；公司名称仅用于匹配，不会修改公司库中的名称。",
        "5. 未在系统中录入的统一社会信用代码不会自动新增公司；如需清空已有账号或密码，请在公司列表「编辑」弹窗中手动清空后保存。",
        "6. 支持 .xlsx / .csv 文件，单次最多 5000 行，文件不超过 10MB。",
    ]
    for t in notes:
        ws2.append([t])
    for ri in range(2, ws2.max_row + 1):
        ws2.cell(row=ri, column=1).font = BODY_FONT
        ws2.cell(row=ri, column=1).alignment = Alignment(wrap_text=True, vertical="center")
    wb.save(_bio := io.BytesIO())
    return _bio.getvalue()


def anomaly_xlsx_bytes(items: list[dict]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "异常注册人员"
    headers = ["序号", "姓名", "注册类型及等级", "注册单位", "注册专业", "执业印章号", "标注原因", "有效期至",
               "是否命中我司已售", "我司公司", "处理状态", "处置结论", "处理人", "处理日期", "跟进备注"]
    ws.append(headers)
    _style_sheet(ws, headers, [6, 10, 18, 34, 22, 22, 30, 12, 16, 28, 10, 24, 12, 20, 36])
    for i, it in enumerate(items, start=1):
        ws.append([i, it.get("personname") or "", it.get("specialty_label") or "", it.get("corpname") or "",
                   it.get("zczy") or "", it.get("stampnum") or "", it.get("label_reasons") or "",
                   it.get("effectdate") or "", "是" if it.get("is_hit") else "",
                   it.get("company_name") or "",
                   "已处理" if it.get("hit_ack") else ("未处理" if it.get("is_hit") else ""),
                   it.get("resolution") or "", it.get("handler") or "", it.get("handled_at") or "",
                   it.get("follow_note") or ""])
    for ri in range(2, ws.max_row + 1):
        for ci in range(1, len(headers) + 1):
            ws.cell(row=ri, column=ci).font = BODY_FONT
    wb.save(_bio := io.BytesIO())
    return _bio.getvalue()