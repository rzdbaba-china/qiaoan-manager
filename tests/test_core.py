# -*- coding: utf-8 -*-
"""核心功能回归测试（标准库 unittest，使用独立临时 QA_DATA_DIR，不触碰真实数据）。"""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

_TMP = tempfile.mkdtemp(prefix="qa_unittest_")
os.environ["QA_DATA_DIR"] = _TMP
os.environ.setdefault("QA_ADMIN_PASSWORD", "test-admin-pass")
os.environ.setdefault("QA_CLIENT_PASSWORD", "test-client-pass")

from openpyxl import load_workbook

from app import columns, config, db, fields
from app.services import backup, companies, export


def tearDownModule():
    shutil.rmtree(_TMP, ignore_errors=True)


class CoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init_db()

    def test_01_db_health_and_maintenance(self):
        ok, err = db.quick_check()
        self.assertTrue(ok, err)
        res = db.maintenance()
        self.assertTrue(res["ok"], res.get("message"))
        self.assertEqual(res["integrity"], "ok")

    def test_02_column_prefs_default_and_isolated(self):
        st = db.get_settings()
        disp = dict(st["display"])
        for key in ("alerts_admin_columns", "alerts_client_columns", "anomalies_admin_columns",
                    "anomalies_client_columns", "abnormal_admin_columns", "jobs_admin_columns"):
            self.assertTrue(disp.get(key), key)
        saved = columns.save_selection(disp, "alerts", "client", ["note", "credit_code"])
        self.assertEqual(saved, ["credit_code", "note"])
        self.assertEqual(columns.resolve(disp, "alerts", "client"), ["credit_code", "note"])
        self.assertNotEqual(columns.resolve(disp, "alerts", "admin"), ["credit_code", "note"])
        self.assertEqual(columns.save_selection(disp, "jobs", "admin", ["not_a_column"]), [])

    def test_03_system_export_contains_all_sheets_and_due_columns(self):
        code = "91000000000000000T"
        added = companies.add_companies([code], username="tester")
        self.assertEqual(added["added"], [code])
        comp = companies.get_company_by_code(code)
        self.assertIsNotNone(comp)
        with db.get_db() as conn:
            conn.execute(
                "UPDATE companies SET name='测试公司', safety_valid_until='2099-12-31', "
                "qual_valid_until='2099-06-30', safety_status='有效' WHERE id=?", (comp["id"],))
            detail_data = {"qualifications": {"certs": [{
                "cert_no": "D123", "organ": "住建厅", "issue_date": "2020-01-01", "valid_until": "2099-06-30",
                "items": [{"name": "建筑工程施工总承包", "level": "二级", "category": "施工", "status": "有效"}],
            }]}}
            conn.execute(
                "INSERT INTO company_details(company_id, fetched_at, data_json) VALUES(?,?,?)",
                (comp["id"], config.now_str(), json.dumps(detail_data, ensure_ascii=False)))
            conn.execute(
                "INSERT INTO company_persons(company_id, kind, seq, name, cert_no, valid_until, extra_json) "
                "VALUES(?,?,?,?,?,?,?)",
                (comp["id"], "three_types", 1, "张三", "A001", "2098-01-01",
                 json.dumps({"身份证号": "TEST-MASKED-ID"}, ensure_ascii=False)))
            conn.execute(
                "INSERT INTO anomaly_records(id, personname, specialtytypnum, corpname, active) "
                "VALUES('a1','李四','81','某单位',1)")
            conn.execute(
                "INSERT INTO anomaly_hits(anomaly_id, company_id, is_new, acknowledged) VALUES('a1',?,1,0)",
                (comp["id"],))
        st = db.get_settings()
        st["ocr"] = dict(st.get("ocr") or {})
        st["ocr"]["token"] = "super-secret-token"
        db.save_settings(st)

        raw = export.system_xlsx_bytes()
        self.assertGreater(len(raw), 5000)
        wb = load_workbook(io.BytesIO(raw), read_only=True)
        for name in ("导出说明", "公司列表", "资质资格", "注册人员", "三类人员", "特种工人",
                     "技术工人", "职称人员", "异常注册人员", "异常公司", "任务记录", "系统设置", "备份记录"):
            self.assertIn(name, wb.sheetnames)
        ws = wb["公司列表"]
        headers = [c.value for c in next(ws.iter_rows(min_row=1, max_row=1))]
        self.assertIn("安许到期时间", headers)
        self.assertIn("资质到期时间", headers)
        vals = []
        for row in ws.iter_rows(min_row=2, values_only=True):
            vals.append(dict(zip(headers, row)))
        match = [r for r in vals if r.get("统一社会信用代码") == code]
        self.assertTrue(match)
        self.assertEqual(match[0]["安许到期时间"], "2099-12-31")
        self.assertEqual(match[0]["资质到期时间"], "2099-06-30")
        settings_txt = "".join(str(row[1] or "") for row in wb["系统设置"].iter_rows(min_row=2, values_only=True))
        self.assertNotIn("super-secret-token", settings_txt)
        wb.close()

    def test_04_backup_zip_is_complete_and_readable(self):
        res = backup.create_backup(kind="manual", username="tester", note="unittest")
        self.assertTrue(os.path.exists(res["path"]))
        with zipfile.ZipFile(res["path"]) as zf:
            names = zf.namelist()
            self.assertIn("qiaoan.db", names)
            self.assertIn("settings.json", names)
            self.assertIn("meta.json", names)
            meta = json.loads(zf.read("meta.json").decode("utf-8"))
            self.assertEqual(meta["version"], config.VERSION)

    def test_05_v22_features(self):
        import time
        from app.services import anomaly, jobs, ops
        with db.get_db() as conn:
            vers = {int(r["version"]) for r in conn.execute("SELECT version FROM schema_migrations").fetchall()}
        self.assertTrue({1, 2, 3}.issubset(vers), vers)

        code = "91000000000000001T"
        companies.add_companies([code], username="tester")
        comp = companies.get_company_by_code(code)
        cid = comp["id"]
        companies.update_company(cid, {"name": "测试公司二", "group_name": "测试分组", "owner": "测试负责人",
                                       "gov_account": "acct-demo", "gov_password": "pw-demo"}, "tester")
        companies.set_vip([cid], True)
        with db.get_db() as conn:
            conn.execute(
                "INSERT INTO company_persons(company_id, kind, seq, name, cert_no, valid_until, extra_json) VALUES(?,?,?,?,?,?,?)",
                (cid, "three_types", 1, "测试人甲", "T-EXPIRED", "2020-01-01", "{}"))
            conn.execute(
                "INSERT INTO company_persons(company_id, kind, seq, name, cert_no, valid_until, extra_json) VALUES(?,?,?,?,?,?,?)",
                (cid, "three_types", 2, "测试人乙", "T-OK", "2099-01-01", "{}"))
        pa = ops.person_alerts(vip_only=True, status="warning")
        mine = [x for x in pa["items"] if x["company_id"] == cid]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["personname"], "测试人甲")
        self.assertEqual(mine[0]["status_text"], "已过期")
        self.assertLess(mine[0]["days_left"], 0)

        # 刷新后同步人员证书：详情即使刚获取过，force 也要重新入队；非 force 仍尊重过期天数
        from app.services import detail_auto
        with db.get_db() as conn:
            conn.execute("INSERT OR REPLACE INTO company_details(company_id, fetched_at, data_json) VALUES(?,?,?)",
                         (cid, config.now_str(), "{}"))
            conn.execute("UPDATE companies SET detail_fetched_at=? WHERE id=?", (config.now_str(), cid))
            conn.execute("DELETE FROM detail_queue WHERE company_id=?", (cid,))
        self.assertFalse(detail_auto.maybe_queue_after_refresh(cid, "ok"))
        self.assertTrue(detail_auto.maybe_queue_after_refresh(cid, "ok", force=True))
        with db.get_db() as conn:
            qrow = conn.execute("SELECT reason FROM detail_queue WHERE company_id=?", (cid,)).fetchone()
            self.assertEqual(qrow["reason"], "刷新后同步人员证书")
            conn.execute("DELETE FROM detail_queue WHERE company_id=?", (cid,))

        act = ops.save_action(cid, status="contacted", owner="测试负责人", note="已联系", username="tester")
        self.assertEqual(act["status"], "contacted")
        self.assertEqual(ops.get_action(cid)["owner"], "测试负责人")
        self.assertTrue(ops.list_changes(cid))
        att = ops.save_attachment(cid, "测试附件.txt", "沟通记录", b"hello-attachment", note="单测", username="tester")
        self.assertEqual(len(ops.list_attachments(cid)), 1)
        self.assertTrue((ops.ATTACHMENT_DIR / str(cid) / att["stored_name"]).exists())
        bres = backup.create_backup(kind="manual", username="tester", note="v22 unittest")
        with zipfile.ZipFile(bres["path"]) as zf:
            self.assertTrue(any(n == "attachments/%d/%s" % (cid, att["stored_name"]) for n in zf.namelist()))

        job = jobs.create_job("export", "整系统导出", {}, None, created_by="tester")
        for _ in range(80):
            j = jobs.get_job(job["id"], with_items=False, with_logs=False)
            if j and j["status"] in ("done", "failed", "cancelled"):
                break
            time.sleep(0.25)
        j = jobs.get_job(job["id"], with_items=False, with_logs=False)
        self.assertEqual(j["status"], "done", j.get("message"))
        self.assertTrue(j["result"].get("filename"))
        self.assertTrue((config.EXPORT_DIR / j["result"]["filename"]).exists())

        with db.get_db() as conn:
            hit = conn.execute("SELECT company_id FROM anomaly_hits WHERE anomaly_id='a1'").fetchone()
        anomaly.ack_hits(ids=["a1"], resolution="已联系整改", handler="测试员", follow_note="待复查")
        res = anomaly.list_anomalies(only_hits=True, company_id=hit["company_id"] if hit else None, page_size=100)
        hit_items = [x for x in res["items"] if x.get("resolution") == "已联系整改"]
        self.assertTrue(hit_items)
        raw = export.anomaly_xlsx_bytes(hit_items)
        wb = load_workbook(io.BytesIO(raw), read_only=True)
        headers = [c.value for c in next(wb.active.iter_rows(min_row=1, max_row=1))]
        for h in ("处置结论", "处理人", "处理日期", "跟进备注"):
            self.assertIn(h, headers)
        wb.close()

        # 三类人员排序：法人 A 第一，其次 A、B、C
        from app.services import detail
        code_sort = "91000000000000002U"
        companies.add_companies([code_sort], username="tester")
        cid_sort = companies.get_company_by_code(code_sort)["id"]
        sort_rows = [
            (1, "C人员", "C3", "{}"),
            (2, "B人员", "B", "{}"),
            (3, "A人员", "A", "{}"),
            (4, "法人甲", "A", '{"法定代表人": "是"}'),
        ]
        with db.get_db() as conn:
            for seq, nm, cat, extra in sort_rows:
                conn.execute(
                    "INSERT INTO company_persons(company_id, kind, seq, name, cert_category, extra_json) VALUES(?,?,?,?,?,?)",
                    (cid_sort, "three_types", seq, nm, cat, extra))
        det = detail.get_detail(cid_sort)
        names = [p["name"] for p in det["persons"]["three_types"]]
        self.assertEqual(names, ["法人甲", "A人员", "B人员", "C人员"])

        # 异常名单顶部统计卡片筛选口径与统计一致
        ast = anomaly.stats()
        self.assertEqual(anomaly.list_anomalies(builders_only=False, page_size=500)["total"], ast["total"])
        self.assertEqual(anomaly.list_anomalies(builders_only=True, page_size=500)["total"], ast["builders"])
        self.assertEqual(anomaly.list_anomalies(only_hits=True, builders_only=False, page_size=500)["total"], ast["hits"])
        self.assertEqual(anomaly.list_anomalies(only_hits=True, builders_only=False, ack="new", page_size=500)["total"], ast["new_hits"])

        # 公司账号批量导入：模板生成/解析、只更新非空列、未知公司/无效代码报错
        from app.services import company_accounts
        tpl = export.company_account_template_xlsx([{"credit_code": code, "name": "测试公司二"}])
        wb = load_workbook(io.BytesIO(tpl), read_only=True)
        self.assertIn("公司账号导入", wb.sheetnames)
        trows = list(wb["公司账号导入"].iter_rows(values_only=True))
        self.assertEqual(trows[0][0], "统一社会信用代码")
        self.assertEqual(trows[1][0], code)
        wb.close()
        self.assertTrue(company_accounts.parse_import_file("template.xlsx", tpl))

        csv_raw = (
            "统一社会信用代码,公司名称（可选）,政务网账号,政务网密码,三类人员延期账号,三类人员延期密码\n"
            f"{code},测试公司二,acct-new,,delay-a,delay-p\n"
            f"{code},测试公司二,,,,\n"
            "91000000000000009T,不存在,g1,p1,,\n"
            "bad,x,g2,p2,,\n"
        ).encode("utf-8")
        irows = company_accounts.parse_import_file("accounts.csv", csv_raw)
        ires = company_accounts.import_accounts(irows, "tester")
        self.assertEqual(ires["total"], 4)
        self.assertEqual(ires["updated"], 1)
        self.assertEqual(ires["blank"], 1)
        self.assertEqual(ires["failed"], 2)
        comp_after = companies.get_company(cid)
        self.assertEqual(comp_after["gov_account"], "acct-new")
        self.assertEqual(comp_after["gov_password"], "pw-demo")  # 空密码不覆盖原值
        self.assertEqual(comp_after["delay_account"], "delay-a")
        self.assertEqual(comp_after["delay_password"], "delay-p")

        # 简称匹配公司库补全名称：唯一匹配才导入；匹配多家或匹配不到直接不导入
        with db.get_db() as conn:
            conn.execute("UPDATE companies SET name=? WHERE id=?", ("河南甲乙丙建设工程有限公司", cid))
        code_amb = "91000000000000003U"
        companies.add_companies([code_amb], username="tester")
        cid_amb = companies.get_company_by_code(code_amb)["id"]
        companies.update_company(cid_amb, {"name": "河南甲乙丙市政工程有限公司"}, "tester")
        csv_short = (
            "统一社会信用代码,公司名称（可选）,政务网账号,政务网密码,三类人员延期账号,三类人员延期密码\n"
            ",甲乙丙建设,acct-by-name,,,\n"
            ",甲乙丙,acct-amb,,,\n"
            ",完全不存在公司,acct-x,,,\n"
        ).encode("utf-8")
        srows = company_accounts.parse_import_file("short_names.csv", csv_short)
        sres = company_accounts.import_accounts(srows, "tester")
        self.assertEqual(sres["updated"], 1)
        self.assertEqual(sres["matched_by_name"], 1)
        self.assertEqual(sres["failed"], 2)
        self.assertEqual(len(sres["name_matches"]), 1)
        self.assertEqual(sres["name_matches"][0]["company_name"], "河南甲乙丙建设工程有限公司")
        self.assertEqual(companies.get_company(cid)["gov_account"], "acct-by-name")

    def test_06_route_split_and_company_page_script(self):
        from pathlib import Path
        from app.routes import auth, companies as company_routes, features, operations, pages, system

        def paths(mod):
            return {r.path for r in mod.router.routes}

        self.assertIn("/healthz", paths(pages))
        self.assertIn("/admin/companies", paths(pages))
        self.assertIn("/api/login", paths(auth))
        self.assertIn("/api/account/columns", paths(auth))
        self.assertIn("/api/admin/companies", paths(company_routes))
        self.assertIn("/api/admin/companies/export", paths(company_routes))
        self.assertIn("/api/admin/companies/{cid}/detail", paths(company_routes))
        self.assertIn("/api/client/companies", paths(company_routes))
        self.assertIn("/api/admin/alerts", paths(operations))
        self.assertIn("/api/admin/anomalies", paths(operations))
        self.assertIn("/api/admin/jobs/{job_id}/{action}", paths(operations))
        self.assertIn("/api/admin/settings/{section}", paths(system))
        self.assertIn("/api/admin/users", paths(system))
        self.assertIn("/api/admin/backups/create", paths(system))
        self.assertIn("/api/admin/backups/create-webdav", paths(system))
        self.assertIn("/api/admin/phone/status", paths(system))
        self.assertIn("/api/admin/person-alerts", paths(features))

        tpl = (config.APP_DIR / "templates" / "admin" / "companies.html").read_text(encoding="utf-8")
        self.assertIn("/static/admin-companies.js", tpl)
        self.assertIn("QA_COMPANIES_CONFIG", tpl)
        js_path = Path(config.APP_DIR / "static" / "admin-companies.js")
        self.assertTrue(js_path.exists())
        self.assertGreater(len(js_path.read_text(encoding="utf-8")), 10000)


    def test_07_detail_captcha_rate_limit_fails_fast_and_preserves_data(self):
        import time
        from unittest import mock
        vendor = str(config.VENDOR_DIR)
        if vendor not in sys.path:
            sys.path.insert(0, vendor)
        import hnjz_company
        import hnjz_company.client as client_mod

        # 1) 验证码接口 429：只请求一次后快速失败，冷却期内后续调用不再发请求
        client_mod._captcha_block_until = 0.0
        calls = []

        class Resp:
            def __init__(self, status_code=200, content=b"ok", payload=None):
                self.status_code = status_code
                self.content = content
                self._payload = payload

            def json(self):
                return self._payload

        def fake_get(url, **kwargs):
            calls.append(url)
            if url.endswith("/company/toYzm"):
                return Resp()
            if "captchaImage1" in url:
                return Resp(429, b"")
            return Resp(payload={"code": 0})

        c = client_mod.HnClient(interval=0, timeout=1, ocr_retries=8)
        c.session.get = fake_get
        try:
            t0 = time.monotonic()
            with self.assertRaises(client_mod.RateLimitError):
                c._refresh_token()
            self.assertLess(time.monotonic() - t0, 2.0)
            self.assertEqual(sum(1 for u in calls if "captchaImage1" in u), 1)
            before = len(calls)
            with self.assertRaises(client_mod.RateLimitError):
                client_mod.HnClient(interval=0, timeout=1)._refresh_token()
            self.assertEqual(len(calls), before)
        finally:
            client_mod._captcha_block_until = 0.0

        # 2) 核心栏目失败必须抛出，不能返回 ok=True + 空人员/空资质
        c2 = client_mod.HnClient(interval=0, timeout=1)
        c2._get_html = lambda *a, **k: "<html><body></body></html>"
        c2._fetch_list = mock.Mock(side_effect=client_mod.RateLimitError("验证码接口被限流"))
        with self.assertRaises(client_mod.RateLimitError):
            c2.get_company("91000000000000004V", corpname="测试公司四")

        # 3) 抓取失败时 fetch_detail 不覆盖已有的详尽信息和人员数据
        code = "91000000000000004V"
        companies.add_companies([code], username="tester")
        comp = companies.get_company_by_code(code)
        cid = comp["id"]
        old_detail = json.dumps({"marker": "old-detail"}, ensure_ascii=False)
        with db.get_db() as conn:
            conn.execute("INSERT OR REPLACE INTO company_details(company_id, fetched_at, data_json) VALUES(?,?,?)",
                         (cid, "2026-12-30 10:00:00", old_detail))
            conn.execute(
                "INSERT INTO company_persons(company_id, kind, seq, name, cert_no, valid_until, extra_json) "
                "VALUES(?,?,?,?,?,?,?)",
                (cid, "three_types", 1, "旧人员", "OLD-CERT", "2099-01-01", "{}"))
        from app.services import detail
        with mock.patch.object(hnjz_company, "get_company",
                               side_effect=hnjz_company.RateLimitError("抓取企业资质失败：验证码接口被限流")):
            res = detail.fetch_detail(cid)
        self.assertFalse(res.get("ok"))
        with db.get_db() as conn:
            det = conn.execute("SELECT data_json FROM company_details WHERE company_id=?", (cid,)).fetchone()
            persons = conn.execute("SELECT name FROM company_persons WHERE company_id=?", (cid,)).fetchall()
        self.assertEqual(det["data_json"], old_detail)
        self.assertEqual([p["name"] for p in persons], ["旧人员"])


    def test_08_webdav_backup_and_auto_days(self):
        import datetime as _dt
        from unittest import mock
        from app import db
        from app.services import backup as bk
        from app.services import scheduler

        old_settings = db.get_settings()

        class Resp:
            def __init__(self, code):
                self.status_code = code

        res = bk.create_backup(kind="manual", username="tester", note="webdav-test")
        filename = res["filename"]
        conf = {"backup": {
            "webdav_enabled": True, "webdav_url": "https://dav.example.com/dav/",
            "webdav_username": "davuser", "webdav_password": "davpass",
            "webdav_dir": "qiaoan-backups", "webdav_verify_ssl": False,
        }}
        mkcol_urls, put_urls = [], []

        def fake_request(method, url, **kw):
            if method == "PROPFIND":
                return Resp(207)
            if method == "MKCOL":
                mkcol_urls.append(url)
                return Resp(201 if url.endswith("/qiaoan-backups") else 405)
            return Resp(200)

        def fake_put(url, data=None, **kw):
            put_urls.append(url)
            self.assertEqual(kw.get("auth"), ("davuser", "davpass"))
            self.assertFalse(kw.get("verify"))
            return Resp(201)

        try:
            with mock.patch.object(bk.requests, "request", side_effect=fake_request), \
                    mock.patch.object(bk.requests, "put", side_effect=fake_put):
                t = bk.test_webdav(conf)
                self.assertTrue(t["ok"], t)
                self.assertTrue(mkcol_urls and mkcol_urls[-1].endswith("/dav/qiaoan-backups"))
                up = bk.upload_backup_to_webdav(filename, settings=conf)
                self.assertTrue(up["ok"], up)
                self.assertTrue(put_urls and put_urls[-1].endswith("/dav/qiaoan-backups/" + filename))
            row = [x for x in bk.list_backups() if x["filename"] == filename][0]
            self.assertEqual(row["webdav_status"], "ok")

            # 立即备份到 WebDAV：不需要先开启自动上传开关；未配置地址时直接提示
            cur = db.get_settings()
            cur["backup"].update({k: v for k, v in conf["backup"].items() if k != "webdav_enabled"})
            cur["backup"]["webdav_enabled"] = False
            db.save_settings(cur)
            with mock.patch.object(bk.requests, "request", side_effect=fake_request), \
                    mock.patch.object(bk.requests, "put", side_effect=fake_put):
                now_res = bk.backup_now_to_webdav(username="tester", note="立即上传")
            self.assertTrue(now_res["ok"], now_res)
            self.assertTrue(now_res["filename"].startswith("qiaoan-backup-"))
            self.assertEqual(now_res["download"], "/api/admin/backups/download/" + now_res["filename"])
            row_now = [x for x in bk.list_backups() if x["filename"] == now_res["filename"]][0]
            self.assertEqual(row_now["webdav_status"], "ok")
            cur = db.get_settings()
            cur["backup"]["webdav_url"] = ""
            db.save_settings(cur)
            no_url = bk.backup_now_to_webdav(username="tester")
            self.assertFalse(no_url["ok"])
            self.assertIn("WebDAV", no_url["message"])

            # 自动备份：每隔 N 天到点生成一份；1 小时内不重复执行
            cur = db.get_settings()
            bc = dict(cur.get("backup") or {})
            bc.update({"auto_backup_days": 1, "auto_time": "00:00", "webdav_enabled": False,
                       "last_backup_at": "2020-01-01 00:00:00"})
            cur["backup"] = bc
            db.save_settings(cur)
            db.kv_set("sched_last_auto_backup", "")
            db.kv_set("sched_last_auto_backup_try", "")
            now = _dt.datetime.now()
            r1 = scheduler._maybe_auto_backup(now, db.get_settings())
            self.assertTrue(r1 and r1.get("ok"), r1)
            self.assertTrue(r1["filename"].startswith("qiaoan-backup-"))
            r2 = scheduler._maybe_auto_backup(now + _dt.timedelta(minutes=1), db.get_settings())
            self.assertIsNone(r2)
        finally:
            db.save_settings(old_settings)
            db.kv_set("sched_last_auto_backup", "")
            db.kv_set("sched_last_auto_backup_try", "")


if __name__ == "__main__":
    unittest.main()