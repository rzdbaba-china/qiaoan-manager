# -*- coding: utf-8 -*-
"""公司账号批量导入：政务网账号/密码、三类人员延期账号/密码。

支持下载的 Excel 模板（.xlsx）或 CSV；按统一社会信用代码匹配已有公司，
只更新模板中填写了内容的列，空白列不覆盖原值；不会自动新增公司。
"""
from __future__ import annotations

import csv
import io
from typing import Any

from .. import config, db
from . import companies

ACCOUNT_FIELDS: list[tuple[str, str]] = [
    ("gov_account", "政务网账号"),
    ("gov_password", "政务网密码"),
    ("delay_account", "三类人员延期账号"),
    ("delay_password", "三类人员延期密码"),
]

IMPORT_HEADERS = [
    "统一社会信用代码", "公司名称（可选）", "政务网账号", "政务网密码",
    "三类人员延期账号", "三类人员延期密码",
]

MAX_IMPORT_BYTES = 10 * 1024 * 1024
MAX_IMPORT_ROWS = 5000


def _norm_header(v: Any) -> str:
    s = str(v or "").strip().lower()
    for ch in (" ", "\t", "\r", "\n"):
        s = s.replace(ch, "")
    s = s.replace("（", "(").replace("）", ")")
    for extra in ("(可选)", "(仅供参考)", "(参考)"):
        s = s.replace(extra, "")
    return s


_HEADER_ALIASES: dict[str, str] = {
    "统一社会信用代码": "credit_code", "信用代码": "credit_code", "社会信用代码": "credit_code",
    "credit_code": "credit_code", "creditcode": "credit_code",
    "公司名称": "name", "name": "name",
    "政务网账号": "gov_account", "政务网帐号": "gov_account", "政务网用户名": "gov_account",
    "政务网密码": "gov_password", "政务网口令": "gov_password",
    "三类人员延期账号": "delay_account", "三类人员延期帐号": "delay_account",
    "三类延期账号": "delay_account", "三类延期帐号": "delay_account",
    "三类人员延期密码": "delay_password", "三类延期密码": "delay_password",
}


def _cell_text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _read_csv(content: bytes) -> list[list[Any]]:
    text = ""
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            text = content.decode(enc)
            break
        except Exception:
            continue
    if not text:
        raise ValueError("无法识别 CSV 文件编码，请另存为 UTF-8 或使用下载的 Excel 模板")
    return [row for row in csv.reader(io.StringIO(text))]


def _read_xlsx(content: bytes) -> list[list[Any]]:
    try:
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception:
        raise ValueError("无法读取文件，请使用下载的 Excel 模板（.xlsx）或 CSV 文件")
    try:
        ws = wb.active
        rows: list[list[Any]] = []
        for i, row in enumerate(ws.iter_rows(values_only=True), start=1):
            if i > MAX_IMPORT_ROWS + 10:
                raise ValueError("单次最多导入 %d 行，请拆分文件后再导入" % MAX_IMPORT_ROWS)
            rows.append(list(row))
        return rows
    finally:
        try:
            wb.close()
        except Exception:
            pass


def parse_import_file(filename: str, content: bytes) -> list[dict]:
    """解析上传的模板文件，返回规范化数据行；解析失败抛 ValueError（面向用户的提示）。"""
    if not content:
        raise ValueError("文件内容为空")
    if len(content) > MAX_IMPORT_BYTES:
        raise ValueError("文件过大（最大 10MB），请拆分后再导入")
    lower = (filename or "").lower()
    rows = _read_csv(content) if lower.endswith(".csv") else _read_xlsx(content)

    # 找到表头行（默认第 1 行；容错前置空行/说明行，最多找前 5 行）
    header_idx = -1
    colmap: dict[int, str] = {}
    for ri, row in enumerate(rows[:5]):
        trial = {}
        for ci, cell in enumerate(row):
            key = _HEADER_ALIASES.get(_norm_header(cell))
            if key and key not in trial.values():
                trial[ci] = key
        if "credit_code" in trial.values():
            header_idx = ri
            colmap = trial
            break
    if header_idx < 0:
        raise ValueError("模板缺少「统一社会信用代码」列，请下载并使用系统提供的导入模板")
    if not any(k in ("gov_account", "gov_password", "delay_account", "delay_password") for k in colmap.values()):
        raise ValueError("模板缺少账号/密码列（政务网账号、政务网密码、三类人员延期账号、三类人员延期密码）")

    out: list[dict] = []
    for ri in range(header_idx + 1, len(rows)):
        raw = rows[ri]
        if not any(str(x or "").strip() for x in raw):
            continue
        rec: dict[str, Any] = {"row": ri + 1, "credit_code": "", "name": ""}
        for k, _ in ACCOUNT_FIELDS:
            rec[k] = ""
        for ci, key in colmap.items():
            val = _cell_text(raw[ci]) if ci < len(raw) else ""
            rec[key] = val
        out.append(rec)
        if len(out) > MAX_IMPORT_ROWS:
            raise ValueError("单次最多导入 %d 行，请拆分文件后再导入" % MAX_IMPORT_ROWS)
    return out


def _norm_name(v: Any) -> str:
    """公司名称归一化：去空白与常见标点，便于简称/全称匹配。"""
    s = _cell_text(v).lower()
    for ch in " \t\r\n（）()【】[]《》<>·•、,，。.;；:：/\\-_—→":
        s = s.replace(ch, "")
    return s


def _match_company(code_raw: str, name_raw: str, by_code: dict, name_index: list[tuple[Any, str]]) -> tuple[Any, str, str]:
    """按统一社会信用代码优先，其次按公司名称（全称或简称）唯一匹配公司库。

    返回 (company_row, matched_by['code'|'name'|''], error_message)。
    名称匹配不到、匹配到多家、或匹配到多家时直接返回错误，不导入。
    """
    code = companies.normalize_code(code_raw)
    code_err = ""
    if code and companies.is_valid_code(code):
        comp = by_code.get(code)
        if comp:
            return comp, "code", ""
        code_err = "统一社会信用代码未找到"
    elif code:
        code_err = "统一社会信用代码格式无效"

    q = _norm_name(name_raw)
    if not q:
        return None, "", (code_err + "，且未填写公司名称") if code_err else "缺少公司名称或统一社会信用代码"
    if len(q) < 2:
        return None, "", (code_err + "，且公司名称过短无法匹配") if code_err else "公司名称过短无法匹配"

    exact = [comp for comp, nm in name_index if nm == q]
    if len(exact) == 1:
        return exact[0], "name", ""
    if len(exact) > 1:
        names = "、".join(str(x["name"] or x["credit_code"]) for x in exact[:3])
        return None, "", "公司名称匹配到多家公司（%s），请填写统一社会信用代码" % names

    partial = [comp for comp, nm in name_index if q in nm or (len(nm) >= 2 and nm in q)]
    if len(partial) == 1:
        return partial[0], "name", ""
    if len(partial) > 1:
        names = "、".join(str(x["name"] or x["credit_code"]) for x in partial[:3])
        return None, "", "公司简称匹配到多家公司（%s），请填写统一社会信用代码" % names
    return None, "", (code_err + "，且公司名称未在公司库中匹配到") if code_err else "公司名称未在公司库中匹配到，不导入"


def import_accounts(rows: list[dict], username: str = "") -> dict:
    """按统一社会信用代码或公司全称/简称匹配公司库并写入账号/密码字段。

    只更新填写了内容的列，空白不覆盖；匹配不到或匹配到多家公司的行直接跳过并记入失败明细。
    返回统计与逐行错误/名称匹配明细（不含密码）。
    """
    res = {
        "total": len(rows or []), "matched": 0, "matched_by_code": 0, "matched_by_name": 0,
        "updated": 0, "unchanged": 0, "blank": 0, "failed": 0, "changed_fields": 0,
        "errors": [], "error_count": 0, "name_matches": [], "name_match_count": 0,
    }
    if not rows:
        return res
    now = config.now_str()
    with db.get_db() as conn:
        all_comps = [dict(r) for r in conn.execute("SELECT * FROM companies").fetchall()]
        by_code = {companies.normalize_code(str(c.get("credit_code") or "")): c for c in all_comps}
        name_index = [(c, _norm_name(c.get("name"))) for c in all_comps if _norm_name(c.get("name"))]

        for row in rows:
            vals = {k: _cell_text(row.get(k)) for k, _ in ACCOUNT_FIELDS}
            if not any(vals.values()):
                res["blank"] += 1
                continue
            comp, matched_by, error = _match_company(
                str(row.get("credit_code") or ""), str(row.get("name") or ""), by_code, name_index)
            if not comp:
                res["failed"] += 1
                res["error_count"] += 1
                if len(res["errors"]) < 200:
                    res["errors"].append({
                        "row": row.get("row"), "credit_code": str(row.get("credit_code") or ""),
                        "company_name": str(row.get("name") or ""), "error": error,
                    })
                continue
            res["matched"] += 1
            if matched_by == "name":
                res["matched_by_name"] += 1
                res["name_match_count"] += 1
                if len(res["name_matches"]) < 200:
                    res["name_matches"].append({
                        "row": row.get("row"), "input_name": str(row.get("name") or ""),
                        "company_name": str(comp.get("name") or ""), "credit_code": str(comp.get("credit_code") or ""),
                    })
            else:
                res["matched_by_code"] += 1
            changed = {k: v for k, v in vals.items()
                       if v and str(comp[k] if comp[k] is not None else "").strip() != v}
            if not changed:
                res["unchanged"] += 1
                continue
            sets = [f"{k}=?" for k in changed]
            args = list(changed.values())
            sets.append("updated_at=?")
            args.append(now)
            args.append(int(comp["id"]))
            conn.execute(f"UPDATE companies SET {', '.join(sets)} WHERE id=?", args)
            for k, v in changed.items():
                comp[k] = v
            res["updated"] += 1
            res["changed_fields"] += len(changed)
    return res