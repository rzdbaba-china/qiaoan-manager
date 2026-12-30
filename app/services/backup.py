# -*- coding: utf-8 -*-
"""资料备份：完整导出（zip：数据库 + 设置 + 元信息）与完整导入（校验、自动预备份、恢复）。"""
from __future__ import annotations

import io
import json
import os
import shutil
import sqlite3
import tempfile
import zipfile
from pathlib import Path
from typing import Optional

from .. import config, db


def _sqlite_backup_to(dest: Path) -> None:
    src = sqlite3.connect(str(config.DB_PATH), timeout=30)
    try:
        dst = sqlite3.connect(str(dest))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()


def create_backup(kind: str = "manual", username: str = "", note: str = "") -> dict:
    """生成完整备份 zip 到 data/backups/，返回 {filename, path, size, created_at}。"""
    config.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = config.now_str().replace("-", "").replace(":", "").replace(" ", "-")
    filename = f"qiaoan-backup-{stamp}.zip"
    path = config.BACKUP_DIR / filename
    tmp_db = config.BACKUP_DIR / f".tmp-{stamp}.db"
    _sqlite_backup_to(tmp_db)
    settings = db.get_settings()
    with db.get_db() as conn:
        counts = {
            t: conn.execute(f"SELECT COUNT(*) c FROM {t}").fetchone()["c"]
            for t in ("companies", "company_persons", "anomaly_records", "anomaly_hits", "users", "jobs", "backup_logs")
        }
    meta = {
        "app": config.APP_NAME, "version": config.VERSION, "created_at": config.now_str(),
        "kind": kind, "counts": counts,
    }
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(tmp_db, "qiaoan.db")
        zf.writestr("settings.json", json.dumps(settings, ensure_ascii=False, indent=2))
        # 附件归档一并纳入备份包（异地备份请下载/拷贝本 zip）
        from . import ops
        if ops.ATTACHMENT_DIR.exists():
            for fp in ops.ATTACHMENT_DIR.rglob("*"):
                if fp.is_file():
                    try:
                        zf.write(fp, "attachments/" + fp.relative_to(ops.ATTACHMENT_DIR).as_posix())
                    except Exception:
                        pass
        zf.writestr("meta.json", json.dumps(meta, ensure_ascii=False, indent=2))
    try:
        tmp_db.unlink()
    except Exception:
        pass
    size = path.stat().st_size
    with db.get_db() as conn:
        conn.execute(
            "INSERT INTO backup_logs(filename, size, kind, note, created_at, created_by) VALUES(?,?,?,?,?,?)",
            (filename, size, kind, note or "", meta["created_at"], username or ""),
        )
    if kind in ("manual", "scheduled"):
        s = db.get_settings()
        s["backup"]["last_backup_at"] = meta["created_at"]
        db.save_settings(s)
    return {"filename": filename, "path": str(path), "size": size, "created_at": meta["created_at"], "meta": meta}


def list_backups() -> list[dict]:
    with db.get_db() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM backup_logs ORDER BY id DESC LIMIT 100").fetchall()]
    for r in rows:
        p = config.BACKUP_DIR / (r.get("filename") or "")
        r["exists"] = p.exists()
    return rows


def locate_backup(filename: str) -> Optional[Path]:
    name = os.path.basename(filename or "")
    if not name.startswith("qiaoan-backup-") or not name.endswith(".zip"):
        return None
    p = config.BACKUP_DIR / name
    return p if p.exists() else None


def import_backup(zip_bytes: bytes, username: str = "", note: str = "") -> dict:
    """完整导入：校验 zip → 自动预备份当前数据 → 恢复数据库 → 刷新设置。"""
    if not zip_bytes:
        return {"ok": False, "message": "文件为空"}
    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except Exception:
        return {"ok": False, "message": "不是有效的 zip 备份文件"}
    names = zf.namelist()
    if "qiaoan.db" not in names:
        return {"ok": False, "message": "备份包缺少 qiaoan.db"}
    try:
        meta = json.loads(zf.read("meta.json").decode("utf-8")) if "meta.json" in names else {}
        settings_raw = zf.read("settings.json").decode("utf-8") if "settings.json" in names else ""
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": "备份包元信息损坏：%s" % exc}
    with tempfile.TemporaryDirectory() as td:
        tmp_db = Path(td) / "restore.db"
        tmp_db.write_bytes(zf.read("qiaoan.db"))
        # 校验数据库完整性与必要表
        try:
            c = sqlite3.connect(str(tmp_db))
            try:
                ok = c.execute("PRAGMA integrity_check").fetchone()[0]
                tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            finally:
                c.close()
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": "备份数据库无法读取：%s" % exc}
        if str(ok).lower() != "ok":
            return {"ok": False, "message": "备份数据库完整性校验失败：%s" % ok}
        need = {"companies", "users", "kv_store"}
        if not need.issubset(tables):
            return {"ok": False, "message": "备份数据库缺少必要数据表：%s" % (", ".join(sorted(need - tables)))}

        # 先自动备份当前数据（预导入备份）
        try:
            pre = create_backup(kind="pre_import", username=username, note="导入前自动备份")
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": "导入前自动备份失败，已中止：%s" % exc}

        # 覆盖数据库文件（清理 WAL/SHM）
        try:
            for suffix in ("-wal", "-shm"):
                p = Path(str(config.DB_PATH) + suffix)
                if p.exists():
                    p.unlink()
            shutil.copyfile(str(tmp_db), str(config.DB_PATH))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": "恢复数据库失败：%s（预导入备份：%s）" % (exc, pre["filename"])}

        # 恢复附件目录（仅接受 attachments/ 下安全路径；备份包没有附件时保留现有附件）
        att_entries = [n for n in names if n.startswith("attachments/") and not n.endswith("/")]
        if att_entries:
            try:
                from . import ops
                restored = 0
                for n in att_entries:
                    rel = n[len("attachments/"):]
                    if not rel or ".." in Path(rel).parts or rel.startswith("/"):
                        continue
                    dest = ops.ATTACHMENT_DIR / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(zf.read(n))
                    restored += 1
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "message": "恢复附件失败：%s（预导入备份：%s）" % (exc, pre["filename"])}

    db.reload_flag()
    try:
        db.init_db()
        if settings_raw:
            try:
                s = json.loads(settings_raw)
                cur = db.get_settings()
                # 保留本机 OCR 等环境相关项？完整导入 = 以备份为准
                db.save_settings(s)
            except Exception:
                pass
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": "恢复后初始化失败：%s（预导入备份：%s）" % (exc, pre["filename"])}
    with db.get_db() as conn:
        conn.execute(
            "INSERT INTO backup_logs(filename, size, kind, note, created_at, created_by) VALUES(?,?,?,?,?,?)",
            ("(导入) " + str(meta.get("created_at") or ""), len(zip_bytes), "import", note or "", config.now_str(), username or ""),
        )
        counts = {t: conn.execute(f"SELECT COUNT(*) c FROM {t}").fetchone()["c"] for t in ("companies", "anomaly_records", "users")}
    return {"ok": True, "message": "导入成功：公司 %d 家、异常名单 %d 条、账号 %d 个。导入前数据已自动备份为 %s" % (
        counts["companies"], counts["anomaly_records"], counts["users"], pre["filename"]), "meta": meta, "pre_backup": pre["filename"]}