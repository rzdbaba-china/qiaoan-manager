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
        self.assertEqual(mine[0]["status_text"], "已过期")
        self.assertLess(mine[0]["days_left"], 0)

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


if __name__ == "__main__":
    unittest.main()