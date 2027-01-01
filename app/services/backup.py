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
from urllib.parse import quote

import requests

from .. import config, db


class WebDAVError(Exception):
    """WebDAV 连接或上传失败。"""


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


# ---------------------------------------------------------------------------
# WebDAV 异地备份
# ---------------------------------------------------------------------------
def _webdav_conf(settings: Optional[dict] = None) -> dict:
    settings = settings or db.get_settings()
    return dict(settings.get("backup") or {})


def _webdav_base_url(conf: dict) -> str:
    url = str(conf.get("webdav_url") or "").strip()
    if not url:
        raise WebDAVError("未填写 WebDAV 地址")
    if not url.lower().startswith(("http://", "https://")):
        raise WebDAVError("WebDAV 地址需要以 http:// 或 https:// 开头")
    return url.rstrip("/")


def _webdav_auth(conf: dict):
    user = str(conf.get("webdav_username") or "").strip()
    pwd = str(conf.get("webdav_password") or "")
    return (user, pwd) if user else None


def _webdav_dir_segments(conf: dict) -> list[str]:
    raw = str(conf.get("webdav_dir") or "").replace("\\", "/").strip().strip("/")
    if not raw:
        return []
    segs = []
    for s in raw.split("/"):
        s = s.strip()
        if not s or s == ".":
            continue
        if s == "..":
            raise WebDAVError("WebDAV 子目录不能包含 ..")
        segs.append(s)
    return segs


def _webdav_dir_url(conf: dict) -> str:
    url = _webdav_base_url(conf)
    for seg in _webdav_dir_segments(conf):
        url += "/" + quote(seg, safe="")
    return url


def _http_error_text(resp, action: str = "请求") -> str:
    code = int(resp.status_code)
    if code in (401, 403):
        return f"WebDAV 认证失败或无权限（HTTP {code}）"
    if code == 404:
        return "WebDAV 地址不存在（HTTP 404），请检查地址和子目录"
    if code == 405:
        return "WebDAV 服务器不允许该操作（HTTP 405）"
    if code == 409:
        return "WebDAV 上级目录不存在（HTTP 409）"
    if code == 507:
        return "WebDAV 存储空间不足（HTTP 507）"
    return f"WebDAV {action}失败（HTTP {code}）"


def _webdav_ensure_dir(conf: dict) -> str:
    """逐级创建 WebDAV 子目录，返回最终目录 URL。"""
    url = _webdav_base_url(conf)
    auth = _webdav_auth(conf)
    verify = bool(conf.get("webdav_verify_ssl", True))
    for seg in _webdav_dir_segments(conf):
        url += "/" + quote(seg, safe="")
        try:
            r = requests.request("MKCOL", url, auth=auth, verify=verify,
                                 timeout=(10, 30), allow_redirects=True)
        except requests.exceptions.SSLError as exc:
            raise WebDAVError("WebDAV SSL 证书校验失败，可取消「校验证书」后重试") from exc
        except requests.RequestException as exc:
            raise WebDAVError(f"连接 WebDAV 失败：{exc}") from exc
        # 201=创建成功；405=已存在；部分服务对已存在目录返回 200/204/301
        if r.status_code not in (200, 201, 204, 301, 302, 405):
            raise WebDAVError(_http_error_text(r, "创建目录"))
    return url


def test_webdav(settings: Optional[dict] = None) -> dict:
    """测试 WebDAV 地址与账号是否可用，并尝试创建配置的子目录。"""
    conf = _webdav_conf(settings)
    try:
        base = _webdav_base_url(conf)
        auth = _webdav_auth(conf)
        verify = bool(conf.get("webdav_verify_ssl", True))
        try:
            r = requests.request("PROPFIND", base, headers={"Depth": "0"}, auth=auth,
                                 verify=verify, timeout=(10, 20), allow_redirects=True)
        except requests.exceptions.SSLError as exc:
            raise WebDAVError("WebDAV SSL 证书校验失败，可取消「校验证书」后重试") from exc
        except requests.RequestException as exc:
            raise WebDAVError(f"连接 WebDAV 失败：{exc}") from exc
        if r.status_code not in (200, 207):
            # 有些服务不允许对根目录 PROPFIND，尝试用 OPTIONS 再判断一次
            if r.status_code == 405:
                try:
                    o = requests.request("OPTIONS", base, auth=auth, verify=verify,
                                         timeout=(10, 20), allow_redirects=True)
                    if o.status_code in (200, 204):
                        pass
                    else:
                        raise WebDAVError(_http_error_text(o, "连接"))
                except requests.RequestException as exc:
                    raise WebDAVError(f"连接 WebDAV 失败：{exc}") from exc
            else:
                raise WebDAVError(_http_error_text(r, "连接"))
        _webdav_ensure_dir(conf)
        return {"ok": True, "message": "WebDAV 连接成功，目录可访问"}
    except WebDAVError as exc:
        return {"ok": False, "message": str(exc)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"WebDAV 测试失败：{type(exc).__name__}: {str(exc)[:150]}"}


def _update_webdav_log(filename: str, ok: bool, message: str) -> None:
    try:
        with db.get_db() as conn:
            conn.execute(
                "UPDATE backup_logs SET webdav_status=?, webdav_message=? WHERE id=("
                "SELECT id FROM backup_logs WHERE filename=? ORDER BY id DESC LIMIT 1)",
                ("ok" if ok else "failed", (message or "")[:300], filename),
            )
    except Exception:
        pass


def upload_backup_to_webdav(filename: str, settings: Optional[dict] = None) -> dict:
    """把本地备份 zip 上传到 WebDAV，并记录上传状态与最近错误。"""
    p = locate_backup(filename)
    if not p:
        return {"ok": False, "message": "备份文件不存在"}
    conf = _webdav_conf(settings)
    try:
        dir_url = _webdav_ensure_dir(conf)
        remote_url = dir_url + "/" + quote(p.name)
        auth = _webdav_auth(conf)
        verify = bool(conf.get("webdav_verify_ssl", True))
        try:
            with p.open("rb") as fh:
                r = requests.put(remote_url, data=fh, auth=auth, verify=verify, timeout=(10, 180))
        except requests.exceptions.SSLError as exc:
            raise WebDAVError("WebDAV SSL 证书校验失败，可取消「校验证书」后重试") from exc
        except requests.RequestException as exc:
            raise WebDAVError(f"上传 WebDAV 失败：{exc}") from exc
        if r.status_code not in (200, 201, 204):
            raise WebDAVError(_http_error_text(r, "上传"))
        now = config.now_str()
        _update_webdav_log(p.name, True, "上传成功")
        db.update_section("backup", {"last_webdav_at": now, "last_webdav_error": ""})
        return {"ok": True, "message": "已上传到 WebDAV：%s" % p.name, "filename": p.name}
    except WebDAVError as exc:
        msg = str(exc)
        _update_webdav_log(p.name, False, msg)
        try:
            db.update_section("backup", {"last_webdav_error": msg[:300]})
        except Exception:
            pass
        return {"ok": False, "message": msg}
    except Exception as exc:  # noqa: BLE001
        msg = f"上传 WebDAV 失败：{type(exc).__name__}: {str(exc)[:150]}"
        _update_webdav_log(p.name, False, msg)
        try:
            db.update_section("backup", {"last_webdav_error": msg[:300]})
        except Exception:
            pass
        return {"ok": False, "message": msg}


def sync_backup_to_webdav(filename: str, settings: Optional[dict] = None, force: bool = False) -> dict:
    """按设置同步备份到 WebDAV；未启用时跳过（force=True 用于手动点击上传）。"""
    conf = _webdav_conf(settings)
    if not force and not conf.get("webdav_enabled"):
        return {"ok": False, "skipped": True, "message": "未启用 WebDAV 备份"}
    if not str(conf.get("webdav_url") or "").strip():
        msg = "未填写 WebDAV 地址"
        _update_webdav_log(filename, False, msg)
        return {"ok": False, "message": msg}
    return upload_backup_to_webdav(filename, settings=settings)


def backup_now_to_webdav(username: str = "", note: str = "") -> dict:
    """立即生成一份完整备份并上传到 WebDAV（使用已保存的 WebDAV 配置）。"""
    conf = _webdav_conf()
    if not str(conf.get("webdav_url") or "").strip():
        return {"ok": False, "message": "请先填写并保存 WebDAV 地址和账号"}
    label = (note or "").strip()[:100] or "立即备份到 WebDAV"
    res = create_backup(kind="manual", username=username, note=label)
    download = "/api/admin/backups/download/" + res["filename"]
    up = upload_backup_to_webdav(res["filename"])
    if up.get("ok"):
        return {
            "ok": True,
            "message": "备份已生成并上传到 WebDAV：%s（%.1f KB）" % (res["filename"], res["size"] / 1024.0),
            "filename": res["filename"], "path": res["path"], "size": res["size"],
            "created_at": res["created_at"], "meta": res.get("meta"), "download": download,
            "webdav": up,
        }
    return {
        "ok": False,
        "message": "本地备份已生成（%s），但上传 WebDAV 失败：%s" % (
            res["filename"], up.get("message") or "未知错误"),
        "filename": res["filename"], "path": res["path"], "size": res["size"],
        "created_at": res["created_at"], "meta": res.get("meta"), "download": download,
        "webdav": up,
    }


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