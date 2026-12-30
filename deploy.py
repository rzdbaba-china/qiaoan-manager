#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把「侨安已售公司信息管理系统」部署/更新到 Debian 服务器（192.168.50.138，SSH 入口 rzdbaba.cc.cd:1020）。

用法（在开发机执行）：
    set SSH_PASS=<服务器 root 密码>      # 或 PowerShell: $env:SSH_PASS="..."
    python deploy.py                     # 发布前检查 → 打包 → 构建部署 → 等待健康检查通过
    python deploy.py --no-build          # 只上传并重建容器，不重新构建镜像（仅改 .env/配置时用）
    python deploy.py --skip-checks       # 跳过发布前自动检查（仅紧急情况使用）

环境变量：SSH_HOST(默认 rzdbaba.cc.cd) SSH_PORT(默认 1020) SSH_USER(默认 root) SSH_PASS(必填)
          REMOTE_DIR(默认 /docker/qiaoan-manager) QA_WEB_PORT(默认读 .env，否则 8692)
说明：服务器上的 .env（端口/初始密码）不会被覆盖；data/、.git、__pycache__ 不打包。
"""
import getpass
import json
import os
import subprocess
import sys
import tarfile
import time
import argparse

import paramiko

HERE = os.path.dirname(os.path.abspath(__file__))
SSH_HOST = os.environ.get("SSH_HOST", "rzdbaba.cc.cd")
SSH_PORT = int(os.environ.get("SSH_PORT", "1020"))
SSH_USER = os.environ.get("SSH_USER", "root")
SSH_PASS = os.environ.get("SSH_PASS") or getpass.getpass("SSH password for %s@%s: " % (SSH_USER, SSH_HOST))
REMOTE_DIR = os.environ.get("REMOTE_DIR", "/docker/qiaoan-manager")
BASE_IMAGE = "python:3.11-slim-bookworm"
BASE_MIRRORS = [
    "docker.m.daocloud.io/library/python:3.11-slim-bookworm",
    "docker.1ms.run/library/python:3.11-slim-bookworm",
]

EXCLUDE_DIRS = {"data", ".git", "__pycache__", ".venv", "venv", ".idea", ".vscode"}
EXCLUDE_FILES = {"deploy.py", ".env", ".DS_Store"}
EXCLUDE_SUFFIX = (".pyc", ".pyo", ".log", ".zip")


def pack_project(out_path):
    count = 0
    with tarfile.open(out_path, "w:gz") as tf:
        for name in sorted(os.listdir(HERE)):
            if name in EXCLUDE_DIRS or name in EXCLUDE_FILES:
                continue
            full = os.path.join(HERE, name)
            if os.path.isdir(full):
                for root, dirs, files in os.walk(full):
                    dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
                    for fn in sorted(files):
                        if fn in EXCLUDE_FILES or fn.endswith(EXCLUDE_SUFFIX):
                            continue
                        fp = os.path.join(root, fn)
                        rel = os.path.relpath(fp, HERE).replace("\\", "/")
                        tf.add(fp, arcname=rel)
                        count += 1
            else:
                if name.endswith(EXCLUDE_SUFFIX):
                    continue
                tf.add(full, arcname=name)
                count += 1
    return count


def run(ssh, cmd, timeout=1800, echo=True):
    if echo:
        print(">>>", cmd, flush=True)
    chan = ssh.get_transport().open_session()
    chan.settimeout(timeout)
    chan.exec_command(cmd)
    out = b""
    err = b""
    while True:
        if chan.recv_ready():
            data = chan.recv(65536)
            out += data
            if echo:
                sys.stdout.write(data.decode("utf-8", "replace"))
                sys.stdout.flush()
        if chan.recv_stderr_ready():
            data = chan.recv_stderr(65536)
            err += data
            if echo:
                sys.stderr.write(data.decode("utf-8", "replace"))
                sys.stderr.flush()
        if chan.exit_status_ready() and not chan.recv_ready() and not chan.recv_stderr_ready():
            break
        time.sleep(0.05)
    return chan.recv_exit_status(), out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-build", action="store_true")
    ap.add_argument("--port", default=os.environ.get("QA_WEB_PORT", "8692"))
    ap.add_argument("--skip-checks", action="store_true", help="跳过发布前检查")
    args = ap.parse_args()

    if not args.skip_checks:
        print("执行发布前检查（Python/模板/JS/单元测试）...", flush=True)
        rc = subprocess.run([sys.executable, os.path.join(HERE, "release_check.py")], cwd=HERE).returncode
        if rc != 0:
            print("发布前检查未通过，已中止部署。")
            sys.exit(1)

    tar_path = os.path.join(os.environ.get("TEMP", "/tmp"), "qiaoan_manager.tar.gz")
    n = pack_project(tar_path)
    print("打包 %d 个文件：%s（%.1f KB）" % (n, tar_path, os.path.getsize(tar_path) / 1024.0))

    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    print("连接 %s:%d ..." % (SSH_HOST, SSH_PORT))
    ssh.connect(SSH_HOST, port=SSH_PORT, username=SSH_USER, password=SSH_PASS,
                timeout=20, banner_timeout=20, auth_timeout=20)

    run(ssh, "mkdir -p " + REMOTE_DIR, echo=False)
    sftp = ssh.open_sftp()
    remote_tar = "/tmp/qiaoan_manager.tar.gz"
    sftp.put(tar_path, remote_tar)
    sftp.close()
    rc, out, err = run(ssh, "tar -xzf %s -C %s && rm -f %s && ls %s" % (remote_tar, REMOTE_DIR, remote_tar, REMOTE_DIR))
    if rc != 0:
        print("解压失败：", err)
        sys.exit(1)

    # .env 不存在时生成一份（含随机强密码）；已存在则保留用户的修改
    _, has_env, _ = run(ssh, "test -f %s/.env && echo yes || echo no" % REMOTE_DIR, echo=False)
    if has_env.strip() != "yes":
        cmd = ("cd %s && python3 - <<'PYEOF'\n"
               "import secrets\n"
               "adm = 'Qa-' + secrets.token_urlsafe(9)\n"
               "cli = 'Qa-' + secrets.token_urlsafe(9)\n"
               "open('.env','w').write('QA_WEB_PORT=' + '%s' + '\\nQA_ADMIN_PASSWORD=' + adm + '\\nQA_CLIENT_PASSWORD=' + cli + '\\n')\n"
               "print('.env created')\n"
               "PYEOF\n"
               "chmod 600 %s/.env && echo .env ready") % (REMOTE_DIR, args.port, REMOTE_DIR)
        run(ssh, cmd)

    if not args.no_build:
        _, has, _ = run(ssh, "docker image inspect %s >/dev/null 2>&1 && echo yes || echo no" % BASE_IMAGE, echo=False)
        if has.strip() != "yes":
            pulled = False
            for src in BASE_MIRRORS:
                rc, _, _ = run(ssh, "docker pull %s" % src, timeout=900, echo=False)
                if rc == 0:
                    run(ssh, "docker tag %s %s" % (src, BASE_IMAGE), echo=False)
                    pulled = True
                    print("基础镜像来自镜像源：", src)
                    break
            if not pulled:
                rc, _, err = run(ssh, "docker pull %s" % BASE_IMAGE, timeout=900)
                if rc != 0:
                    print("拉取基础镜像失败：", err[-800:])
                    sys.exit(1)

    if args.no_build:
        up_cmd = "cd %s && docker compose up -d --force-recreate" % REMOTE_DIR
    else:
        up_cmd = "cd %s && docker compose up -d --build" % REMOTE_DIR
    rc, out, err = run(ssh, up_cmd, timeout=3600)
    if rc != 0:
        print("docker compose 失败：\n", (err or out)[-3000:])
        sys.exit(1)

    # 部署后等待容器 healthy + /healthz 返回 ok（最多约 80 秒）
    print("等待容器启动并健康检查...", flush=True)
    healthy = False
    st = ""
    hz = ""
    for _ in range(40):
        time.sleep(2)
        _, st, _ = run(ssh, "docker inspect --format '{{.State.Health.Status}}' qiaoan-manager 2>/dev/null || echo missing", echo=False)
        st = st.strip()
        rc, out, err = run(ssh, "curl -sS -m 5 http://127.0.0.1:%s/healthz" % args.port, echo=False)
        hz = (out or err).strip()
        ok_json = False
        try:
            ok_json = bool(json.loads(hz).get("ok"))
        except Exception:
            ok_json = False
        if st == "healthy" and rc == 0 and ok_json:
            healthy = True
            break
        # 构建后镜像启动可能需要一点时间，继续等待
    run(ssh, "docker ps --filter name=qiaoan-manager --format '{{.Names}} {{.Status}} {{.Ports}}'")
    if not healthy:
        print("部署后健康检查未通过：health=%s healthz=%s" % (st, hz[-500:]))
        _, out, _ = run(ssh, "docker logs --tail 60 qiaoan-manager 2>&1", echo=False)
        print("---- 容器最近日志 ----\n" + (out or "").strip())
        ssh.close()
        sys.exit(1)
    print("健康状态：%s" % st)
    print("healthz：%s" % hz)
    _, out, _ = run(ssh, "docker logs --tail 15 qiaoan-manager 2>&1", echo=False)
    print("---- 容器最近日志 ----\n" + (out or "").strip())
    ssh.close()
    print("完成：http://192.168.50.138:%s" % args.port)


if __name__ == "__main__":
    main()