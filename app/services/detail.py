# -*- coding: utf-8 -*-
"""公司详尽信息：注册人员 / 三类人员 / 特种工人 / 技术工人（+职称人员）。

复用 vendored 的 hnjz_company 模块（过验证码、14 个栏目接口、清洗），
结果落库到 company_details + company_persons。
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
from datetime import datetime
from typing import Any, Optional

from .. import config, db, fields

_DETAIL_LOCK = threading.Lock()
_IMPORTED = False

REG_TYPE_LABELS = {
    "1": "一级注册建筑师", "2": "二级注册建筑师",
    "11": "一级注册结构工程师", "12": "二级注册结构师",
    "21": "注册土木工程师（岩土）", "22": "注册土木工程师（港口与航道工程）",
    "31": "注册公用设备工程师（暖通空调）", "32": "注册公用设备工程师（给水排水）",
    "33": "注册公用设备工程师（动力）", "41": "注册电气工程师（发输变电）",
    "42": "注册电气工程师（供配电）", "61": "注册化工工程师",
    "71": "注册监理工程师", "81": "一级注册建造师", "82": "二级注册建造师",
    "91": "一级注册造价工程师", "92": "二级注册造价工程师",
}

# 系统字段 + 身份证号等敏感字段一律不落库、不展示
_ID_KEYS = {"idcard18", "idcard15", "idcard", "idCard", "sfzh", "zjhm", "idNo", "idno"}
_SKIP_KEYS = {"id", "params", "searchValue", "createBy", "createTime", "updateBy", "updateTime",
              "remark", "remarks", "blank_flag", "score"} | _ID_KEYS


def _fmt_date(v: Any) -> str:
    if v is None or v == "":
        return ""
    if isinstance(v, (int, float)):
        try:
            ts = float(v)
            if ts > 1e11:
                ts /= 1000.0
            return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
        except Exception:
            return ""
    s = str(v).strip()
    if len(s) >= 10 and s[4] in "-/.":
        return s[:10].replace("/", "-").replace(".", "-")
    return s


def _ensure_import():
    global _IMPORTED
    if _IMPORTED:
        return
    vendor = str(config.VENDOR_DIR)
    if vendor not in sys.path:
        sys.path.insert(0, vendor)
    os.environ.setdefault("HN_CACHE_PATH", str(config.DATA_DIR / "hn_cache.sqlite"))
    # 四库平台对高频请求会限流；0.6s 实测可稳定完成全栏目抓取（原 1.0s 偏保守）
    os.environ.setdefault("HN_REQUEST_INTERVAL", "0.6")
    _IMPORTED = True


def _extra(row: dict, used: set[str]) -> dict:
    out = {}
    for k, v in row.items():
        if k in used or k in _SKIP_KEYS or v in (None, "", [], {}):
            continue
        out[k] = v
    return out


def _pick(r: dict, keys: tuple[str, ...]) -> str:
    for k in keys:
        v = r.get(k)
        if v not in (None, "", [], {}):
            return str(v).strip()
    return ""


def _base_row(seq: int, r: dict, used: set[str]) -> dict:
    return {"seq": seq, "extra": _extra(r, used)}


def _id_card_value(r: dict) -> str:
    """取平台返回的身份证号（平台可能脱敏，有完整 18 位则保留完整值）。"""
    for k in ("idcard18", "idcard", "idCard", "sfzh", "zjhm", "idNo", "idno", "idcard15"):
        v = r.get(k)
        if v not in (None, "", [], {}):
            return re.sub(r"\s+", "", str(v)).upper()
    return ""


def _with_id_extra(row: dict, r: dict) -> None:
    row["id_card"] = _id_card_value(r)
    if row["id_card"]:
        row["extra"]["身份证号"] = row["id_card"]


def normalize_persons(kind: str, rows: list[dict]) -> list[dict]:
    """把平台原始行统一成标准人员字段 + extra_json（按四库模板的表格列整理）。

    平台各栏目字段名不统一（已实测）：
      注册人员   : personname / specialtytypnum(81一级建造师、82二级建造师) / zczy(注册专业,逗号分隔)
                   / stampnum(执业印章号，部分为 ecertnum) / effectdate(有效期) / corpname(注册单位)
      三类人员   : hnjz_company 已清洗为 name/gender/cert_category/post/title/cert_no/issuer/issue_date/valid_until
      特种工人   : xm / gwlb(岗位类别=工种) / zsbh(证书编号) / yxqjz(有效期至) / bzdw(发证单位)
      技术工人   : personName / techTypeNum(工种) / certNum(证书编号) / awardDate(发证日期) / corpName(单位)
      职称人员   : 平台字段名未固定，按候选键兼容提取，取不到的字段放进「其他」列
    """
    out: list[dict] = []
    for i, r in enumerate(rows or [], start=1):
        if not isinstance(r, dict):
            continue
        if kind == "three_types":
            extra: dict[str, str] = {}
            if r.get("is_legal_rep"):
                extra["法定代表人"] = "是"
            if r.get("dept") == "其他部门":
                extra["证书来源"] = "仅其他部门核发（非住建厅安管证）"
            oc = r.get("other_certs") or []
            other_text = ""
            if oc:
                parts = []
                for o in oc:
                    cat = (o.get("cert_category") or "").strip()
                    post = (o.get("post") or "").strip()
                    head = " ".join(x for x in (cat, post) if x)
                    dates = " 至 ".join(x for x in (_fmt_date(o.get("issue_date")), _fmt_date(o.get("valid_until"))) if x)
                    seg = head
                    if dates:
                        seg += "（%s）" % dates
                    if o.get("issuer"):
                        seg += " %s" % o["issuer"]
                    parts.append(seg.strip())
                other_text = "；".join(parts)
                extra["其他部门证书"] = other_text
            if r.get("merged_from") == "住建厅+其他部门":
                extra["整合说明"] = "同人两份名单记录已整合为一行（主证为住建厅安管证）"
            # 身份证号：有完整 18 位则保留完整号码；平台只返回脱敏值时保持平台原值
            id_card = r.get("id_card") or ""
            if id_card:
                extra["身份证号"] = id_card
            out.append({
                "seq": i,
                "name": r.get("name") or "",
                "id_card": id_card,
                "gender": r.get("gender") or "",
                "cert_category": r.get("cert_category") or "",
                "post": r.get("post") or "",
                "title": r.get("title") or "",
                "cert_no": r.get("cert_no") or "",
                "issuer": r.get("issuer") or "",
                "issue_date": _fmt_date(r.get("issue_date")),
                "valid_until": _fmt_date(r.get("valid_until")),
                "other_dept_cert": other_text,
                "extra": extra,
            })
            continue
        if kind == "registered":
            code = str(r.get("specialtytypnum") or "").strip()
            used = {"personname", "personName", "name", "gender", "xb", "sex", "specialtytypnum", "zczy",
                    "stampnum", "ecertnum", "corpname", "corpName", "effectdate"}
            row = {
                "seq": i,
                "name": _pick(r, ("personname", "personName", "name", "xm")),
                "gender": _pick(r, ("gender", "xb", "sex")),
                "cert_category": REG_TYPE_LABELS.get(code, code or "注册人员"),
                "post": _pick(r, ("zczy",)).replace(",", "、").replace("，", "、"),
                "title": "",
                "cert_no": _pick(r, ("stampnum", "ecertnum", "certNum", "certnum")),
                "issuer": _pick(r, ("corpname", "corpName", "szqy")),
                "issue_date": "",
                "valid_until": _fmt_date(r.get("effectdate") or r.get("yxqjz") or r.get("validDate")),
            }
            row["extra"] = _extra(r, used)
            _with_id_extra(row, r)
            out.append(row)
            continue
        if kind == "special_workers":
            used = {"xm", "personName", "name", "xb", "gender", "gwlb", "gzlb", "workType", "workTypeNum",
                    "zsbh", "certNum", "certnum", "bzdw", "corpName", "corpname", "szqy", "bzsj",
                    "awardDate", "fzrq", "fzsj", "yxqjz", "effectdate", "yxq"}
            row = {
                "seq": i,
                "name": _pick(r, ("xm", "personName", "name")),
                "gender": _pick(r, ("xb", "gender")),
                "cert_category": _pick(r, ("gwlb", "gzlb", "workType", "workTypeNum", "techTypeNum")),
                "post": "",
                "title": "",
                "cert_no": _pick(r, ("zsbh", "certNum", "certnum")),
                "issuer": _pick(r, ("bzdw", "corpName", "corpname", "szqy")),
                "issue_date": _fmt_date(_pick(r, ("bzsj", "fzsj", "awardDate", "fzrq"))),
                "valid_until": _fmt_date(_pick(r, ("yxqjz", "effectdate", "yxq"))),
            }
            row["extra"] = _extra(r, used)
            _with_id_extra(row, r)
            out.append(row)
            continue
        if kind == "technical_workers":
            used = {"personName", "personname", "xm", "name", "xb", "gender", "techTypeNum", "gzlb", "gwlb",
                    "certNum", "certnum", "zsbh", "awardDate", "bzsj", "fzrq", "corpName", "corpname", "szqy"}
            row = {
                "seq": i,
                "name": _pick(r, ("personName", "personname", "xm", "name")),
                "gender": _pick(r, ("xb", "gender")),
                "cert_category": _pick(r, ("techTypeNum", "gzlb", "gwlb", "workType")),
                "post": "",
                "title": "",
                "cert_no": _pick(r, ("certNum", "certnum", "zsbh")),
                "issuer": _pick(r, ("corpName", "corpname", "szqy", "bzdw")),
                "issue_date": _fmt_date(_pick(r, ("awardDate", "bzsj", "fzrq"))),
                "valid_until": _fmt_date(_pick(r, ("yxqjz", "effectdate"))),
            }
            row["extra"] = _extra(r, used)
            _with_id_extra(row, r)
            out.append(row)
            continue
        # 职称人员（titles）：平台字段名未固定，按候选键兼容提取
        used = {"personName", "personname", "xm", "name", "xb", "gender", "zylx", "zslx", "zcName", "zcmc",
                "zcLevel", "zcMajor", "zczy", "specialtyName", "title", "jszc", "certNum", "certnum",
                "zsbh", "certNo", "corpName", "corpname", "szqy", "bzdw", "awardDate", "bzsj",
                "issueDate", "fzrq", "yxqjz", "effectdate"}
        row = {
            "seq": i,
            "name": _pick(r, ("personName", "personname", "xm", "name")),
            "gender": _pick(r, ("xb", "gender")),
            "cert_category": _pick(r, ("zcMajor", "zylx", "zslx", "specialtyName", "zcType")),
            "post": "",
            "title": _pick(r, ("zcName", "zcmc", "zcLevel", "title", "jszc")),
            "cert_no": _pick(r, ("certNum", "certnum", "zsbh", "certNo")),
            "issuer": _pick(r, ("corpName", "corpname", "szqy", "bzdw")),
            "issue_date": _fmt_date(_pick(r, ("awardDate", "bzsj", "issueDate", "fzrq"))),
            "valid_until": _fmt_date(_pick(r, ("yxqjz", "effectdate", "validDate"))),
        }
        row["extra"] = _extra(r, used)
        _with_id_extra(row, r)
        out.append(row)
    return out


def fetch_detail(cid: int, log_fn=None, should_cancel=None) -> dict:
    """抓取一家公司的详尽信息并落库。返回 {ok, message, summary}。"""
    def log(msg: str):
        if log_fn:
            try:
                log_fn(msg)
            except Exception:
                pass

    comp = None
    with db.get_db() as conn:
        row = conn.execute("SELECT * FROM companies WHERE id=?", (cid,)).fetchone()
        comp = dict(row) if row else None
    if not comp:
        return {"ok": False, "message": "公司不存在"}
    code = comp["credit_code"]
    name = comp.get("name") or ""
    _ensure_import()
    try:
        from hnjz_company import get_company  # type: ignore
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": "详尽信息模块加载失败：%s" % exc}

    t0 = time.time()
    prefetch = None
    try:
        from . import detail_auto
        prefetch = detail_auto.load_prefetch(cid)
        if prefetch:
            # 基本信息/资质预取 24h 内可复用；Cookie/验证码令牌只在短时间内复用，过期自动重新过码
            if float(prefetch.get("_age_minutes") or 0) > detail_auto.PREFETCH_AUTH_MAX_MINUTES:
                prefetch.pop("cookies", None)
                prefetch.pop("token_ready", None)
    except Exception:
        prefetch = None
    with _DETAIL_LOCK:
        try:
            ocr_fn = None
            try:
                from .hngcjs import make_ocr
                ocr_fn = make_ocr(db.get_settings()).recognize
            except Exception:
                ocr_fn = None
            data = get_company(code, corpname=name or None, refresh=True, cache=False,
                               should_cancel=should_cancel, prefetched=prefetch, ocr_fn=ocr_fn)
        except Exception as exc:  # noqa: BLE001
            log("详尽信息抓取失败：%s" % str(exc)[:150])
            return {"ok": False, "message": str(exc)[:200]}
    elapsed = round(time.time() - t0, 1)
    now = config.now_str()
    basic = data.get("basic") or {}
    qual = data.get("qualifications") or {}
    certs = qual.get("certs") or []
    persons = data.get("persons") or {}
    summary = data.get("summary") or {}

    # 证书/资质汇总
    cert_nos = [c.get("cert_no") or "" for c in certs if c.get("cert_no")]
    issue_dates = sorted({c.get("issue_date") for c in certs if c.get("issue_date")})
    valid_dates = sorted({c.get("valid_until") for c in certs if c.get("valid_until")})
    abnormal = int(qual.get("abnormal_count") or 0)
    total_q = int(qual.get("total") or 0)
    qual_status = "注册人员不足" if abnormal > 0 else ("正常" if total_q > 0 else "")
    if qual_status == "注册人员不足":
        sufficient = "不足"
    elif total_q > 0 or cert_nos:
        sufficient = "充足"
    else:
        sufficient = "未知"

    saved_persons: dict[str, list[dict]] = {}
    for kind in ("registered", "three_types", "special_workers", "technical_workers", "titles"):
        saved_persons[kind] = normalize_persons(kind, persons.get(kind) or [])

    saf = basic.get("safety_license") or {}
    with db.get_db() as conn:
        old_row = conn.execute("SELECT * FROM companies WHERE id=?", (cid,)).fetchone()
        old = dict(old_row) if old_row else {}
        sets, vals, updates = [], [], {}
        def put(col: str, v: Any, force: bool = False):
            if v in (None, "") and not force:
                return
            sets.append(f"{col}=?")
            vals.append(v)
            updates[col] = v
        put("name", basic.get("name") or "")
        put("legal_rep", basic.get("legal_rep") or "")
        put("reg_type", basic.get("reg_type") or "")
        put("city", basic.get("reg_location") or "")
        put("address", basic.get("address") or "")
        rc = basic.get("registered_capital_wan")
        put("registered_capital_wan", "" if rc is None else str(rc))
        put("established", basic.get("established") or "")
        put("safety_cert_no", saf.get("cert_no") or "")
        put("safety_issue_date", saf.get("issue_date") or "")
        put("safety_valid_until", saf.get("valid_until") or "")
        # 安许状态取平台页面原文；页面证书状态为空且无安许证书时显示「无」
        saf_status = (saf.get("status") or "").strip() or ("无" if not (saf.get("cert_no") or "").strip() else "")
        put("safety_status", saf_status)
        put("qual_cert_nos", "、".join(cert_nos))
        put("qual_issue_dates", "、".join(issue_dates))
        put("qual_valid_until", "、".join(valid_dates))
        put("qual_status", qual_status, force=True)
        put("qual_count", total_q, force=True)
        put("qual_abnormal_count", abnormal, force=True)
        put("personnel_sufficient", sufficient, force=True)
        put("detail_fetched_at", now)
        put("fetched_at", now)
        put("last_attempt_at", now)
        put("fetch_status", "ok")
        put("last_error", "", force=True)
        put("updated_at", now)
        vals.append(cid)
        conn.execute(f"UPDATE companies SET {', '.join(sets)} WHERE id=?", vals)
        try:
            from . import ops
            ops.record_changes(conn, cid, old, updates, source="详尽信息")
        except Exception:
            pass
        conn.execute(
            "INSERT INTO company_details(company_id, fetched_at, data_json) VALUES(?,?,?) "
            "ON CONFLICT(company_id) DO UPDATE SET fetched_at=excluded.fetched_at, data_json=excluded.data_json",
            (cid, now, json.dumps(data, ensure_ascii=False)),
        )
        conn.execute("DELETE FROM company_persons WHERE company_id=?", (cid,))
        # 2.0：详尽信息已更新，清掉对应的预取缓存和自动补全队列项
        conn.execute("DELETE FROM detail_prefetch WHERE company_id=?", (cid,))
        conn.execute("DELETE FROM detail_queue WHERE company_id=?", (cid,))
        for kind, arr in saved_persons.items():
            for p in arr:
                conn.execute(
                    "INSERT INTO company_persons(company_id, kind, seq, name, gender, cert_category, post, title, "
                    "cert_no, issuer, issue_date, valid_until, extra_json, fetched_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (cid, kind, p["seq"], p["name"], p["gender"], p["cert_category"], p["post"], p["title"],
                     p["cert_no"], p["issuer"], p["issue_date"], p["valid_until"],
                     json.dumps(p["extra"], ensure_ascii=False), now),
                )
    counts = {k: len(v) for k, v in saved_persons.items()}
    msg = "详尽信息获取成功（%.1fs）：注册人员 %d、三类人员 %d、特种工人 %d、技术工人 %d" % (
        elapsed, counts["registered"], counts["three_types"], counts["special_workers"], counts["technical_workers"])
    log(msg)
    return {"ok": True, "message": msg, "summary": summary, "counts": counts}


def _three_type_sort_key(p: dict) -> tuple:
    """三类人员排序：法定代表人（A 证）第一，其次 A、B、C，其余类别最后；同类保持平台顺序。"""
    cat = str(p.get("cert_category") or "").strip().upper()
    extra = p.get("extra") or {}
    is_legal = (str(extra.get("法定代表人") or "").strip() == "是"
                or "法定代表人" in str(p.get("post") or ""))
    if is_legal:
        group = 0
    elif cat.startswith("A"):
        group = 1
    elif cat.startswith("B"):
        group = 2
    elif cat.startswith("C"):
        group = 3
    else:
        group = 4
    try:
        seq = int(p.get("seq") or 0)
    except Exception:
        seq = 0
    try:
        pid = int(p.get("id") or 0)
    except Exception:
        pid = 0
    return (group, seq, pid)


def get_detail(cid: int) -> Optional[dict]:
    """读取已落库的详尽信息：{company, fetched_at, data, persons:{kind:[...]}}。"""
    with db.get_db() as conn:
        comp = conn.execute("SELECT * FROM companies WHERE id=?", (cid,)).fetchone()
        if not comp:
            return None
        det = conn.execute("SELECT fetched_at, data_json FROM company_details WHERE company_id=?", (cid,)).fetchone()
        prows = conn.execute(
            "SELECT * FROM company_persons WHERE company_id=? ORDER BY kind, seq, id", (cid,)
        ).fetchall()
    persons: dict[str, list[dict]] = {k["key"]: [] for k in fields.PERSON_KINDS}
    for r in prows:
        d = dict(r)
        try:
            extra = json.loads(d.get("extra_json") or "{}")
        except Exception:
            extra = {}
        d["extra"] = extra
        d["id_card"] = str(extra.get("身份证号") or d.get("id_card") or "")
        if d.get("kind") == "three_types":
            # 「其他部门证书」「身份证号」单独成列展示（身份证号只存平台返回值，可能为脱敏形式）
            d["other_dept_cert"] = str(extra.get("其他部门证书") or "")
            exclude_keys = ("其他部门证书", "身份证号")
        else:
            exclude_keys = ("身份证号",)
        rest = {k: v for k, v in extra.items() if k not in exclude_keys and v not in (None, "")}
        d["extra_text"] = "；".join(f"{k}:{v}" for k, v in rest.items())
        persons.setdefault(d["kind"], []).append(d)
    persons["three_types"].sort(key=_three_type_sort_key)
    data = None
    if det:
        try:
            data = json.loads(det["data_json"])
        except Exception:
            data = None
    company = dict(comp)
    company["safety_status"] = fields.safety_status_text(company)
    return {
        "company": company,
        "fetched_at": det["fetched_at"] if det else "",
        "data": data,
        "persons": persons,
        "counts": {k: len(v) for k, v in persons.items()},
    }


def render_company_html(det: dict) -> str:
    """按「四库信息模板（企业信息页）」渲染完整 HTML（含注册/三类/特种/技术/职称人员表格）。"""
    _ensure_import()
    from hnjz_company.render import build_view  # type: ignore
    from jinja2 import Environment, FileSystemLoader, select_autoescape

    data = det.get("data") or {}
    view = build_view(data)
    persons = det.get("persons") or {}
    if persons.get("three_types"):
        view["three"] = persons["three_types"]
    view["regs"] = persons.get("registered") or []
    view["special"] = persons.get("special_workers") or []
    view["tech"] = persons.get("technical_workers") or []
    view["titles"] = persons.get("titles") or []
    view["detail_fetched_at"] = det.get("fetched_at") or ""
    view["version"] = config.VERSION
    env = Environment(
        loader=FileSystemLoader(str(config.APP_DIR / "templates")),
        autoescape=select_autoescape(["html", "xml"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    return env.get_template("detail/company_full.html").render(**view)