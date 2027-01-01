# 侨安已售公司信息管理系统

面向建筑资质管理业务的「已售公司信息管理系统」：录入已售公司的统一社会信用代码，自动从河南省四库一平台（hngcjs.hnjs.henan.gov.cn）查询公司名称、安许、资质、人员是否充足等信息；提供管理端（全功能）与客户端（只读、防复制，仅电话可复制）；并集成天眼查/企查查电话查询、到期提前预警、公司详尽信息（注册人员/三类人员/特种工人/技术工人/职称人员）导出、异常注册人员名单比对、定时查询、完整备份恢复。

- 技术栈：FastAPI + SQLite（WAL）+ Jinja2 服务端模板 + 原生 JS（无前端构建）
- 入口：`python main.py`（默认端口 8000，可用环境变量 `QA_PORT` 修改）
- 数据目录：默认 `./data`（`qiaoan.db`、`backups/`、`credit_phone/`、`logs/`），可用 `QA_DATA_DIR` 指定

## 一、目录结构

```
qiaoan-manager/
├─ app/
│  ├─ main.py            # FastAPI 路由：页面 + API（管理端 / 客户端）
│  ├─ config.py          # 路径、环境变量、常量
│  ├─ db.py              # SQLite 表结构与默认设置（kv_store.settings）
│  ├─ fields.py          # 34 个字段定义、客户端白名单 8 列、人员分类列、到期告警计算
│  ├─ security.py        # 登录会话（PBKDF2 口令、cookie 会话、角色校验）
│  ├─ services/
│  │  ├─ hngcjs.py       # 四库平台抓取（安许/基础/资质 + 过验证码 + 429 退避 + 自动放慢）
│  │  ├─ companies.py    # 公司 CRUD、筛选排序、预警/超期/空缺候选
│  │  ├─ detail.py       # 详尽信息（复用 hnjz_company）落库
│  │  ├─ phone.py        # 电话查询（复用 credit_phone）、扫码登录、登录态
│  │  ├─ anomaly.py      # regPeersonError 异常名单同步、断点续跑、命中比对、快速核对
│  │  ├─ export.py       # xlsx/csv 导出、详尽信息多分表导出
│  │  ├─ backup.py       # 完整备份 zip、导入恢复（导入前自动备份）
│  │  ├─ jobs.py         # 后台任务线程（刷新/详尽/电话/异常/登录态检查），可暂停取消
│  │  └─ scheduler.py    # 定时查询、定时异常同步、备份到期提醒
│  ├─ templates/         # base / login / admin/*（仪表盘、公司列表、预警、异常名单、任务、设置、备份）/ client
│  ├─ static/            # app.css / app.js
│  └─ vendor/            # hnjz_company（详尽信息）、credit_phone（电话模块）
├─ main.py               # 启动脚本
├─ README.md
├─ CHANGELOG.md          # 需求背景、根因分析、方案取舍与验证记录
├─ requirements.txt / Dockerfile / docker-compose.yml / .dockerignore / .gitignore
└─ 启动本机测试.bat       # Windows 一键本机测试（端口 8010，自动打开浏览器）
```

## 二、本机测试（Windows）

前置：Python 3.10+（本机已验证 3.13），依赖已安装（`pip install -r requirements.txt`）。

1. 双击 `启动本机测试.bat`（等价于 `set QA_PORT=8010 && python main.py`），浏览器打开 <http://127.0.0.1:8010>。
   - 本机 8000 端口被其它程序占用，故本机测试脚本用 8010；Docker 容器内仍为 8000。
2. 默认账号（首次启动自动创建，可用环境变量 `QA_ADMIN_PASSWORD` / `QA_CLIENT_PASSWORD` 覆盖）：
   - 管理端：`admin` / `admin123`
   - 客户端：`client` / `client123`
   - 登录后请点右上角「改密」修改；正式部署务必用强密码环境变量。
3. 建议按下面顺序自测：

| 步骤 | 位置 | 验证点 |
|---|---|---|
| ① 录入 | 管理端→公司列表→「＋ 录入信用代码」 | 粘贴 1~N 个 18 位信用代码；格式错误会提示；勾选「录入后立即发起平台查询」会自动建查询任务 |
| ② 查询+进度 | 公司列表顶部任务条 / 任务中心 | 进度、成功/失败计数、暂停/继续/取消；完成后列表出现公司名称、法人、安许编号及到期、资质编号及到期、人员是否充足 |
| ③ 显示列 | 公司列表→「显示列设置」 | 34 个字段任意勾选列、每页条数；保存后立即生效 |
| ④ 导出 | 公司列表→「导出 Excel / CSV」 | 按当前筛选+勾选（导出选中时仅选中项）+当前显示列 |
| ⑤ 到期预警 | 到期预警页 / 公司列表 | 剩余天数 ≤ 阈值（默认 90/60/30/7）高亮；「系统设置→到期报警」可改成任意档位 |
| ⑥ 详尽信息 | 公司列表某行→「详尽信息」 | 约 15~25 秒抓取注册/三类/特种/技术/职称人员与资质；分标签查看；「导出 Excel」得到多分表 |
| ⑦ 电话 | 公司列表某行「查电话」或勾选后「批量查电话」；系统设置→电话模块/扫码登录 | 查到的电话写入「电话」列（来源：企查查/天眼查）；登录态失效时在页面扫码登录 |
| ⑧ 异常名单 | 异常名单页 | 「快速核对」输入我司公司名（秒级）；「全量同步」约 336 页可断点续跑；「仅看我司已售公司命中」；标记已处理；导出 Excel |
| ⑨ 定时 | 系统设置→定时查询 | 开启后到点自动创建 system 任务；范围可选 全部/超期未查/信息空缺/临近到期/失败/待首次；时延参数见下一节 |
| ⑩ 备份 | 资料备份页 | 「立即备份并下载」得到 zip；「导入并恢复」用备份覆盖当前数据（导入前自动备份当前数据）；提醒周期可设 |

> 提示：本机测试若想复用「天眼查、企查查模块」里已有的登录态，可在启动前设置 `QA_PHONE_DATA_DIR=C:\...\天眼查、企查查模块\data`（会直接读写该目录的缓存/日志）。

## 三、关键机制说明

### 1. 客户端（只读）
- 客户端只提供查询：列表/搜索只返回**固定 8 个重要字段**：公司名称、统一信用代码、资质证书编号、资质到期时间、安许编号、安许到期时间、人员是否充足、电话（服务端白名单裁剪，接口层面拿不到其它字段）。
- 页面禁止选择、复制、剪切、右键、拖动（除电话列）；「复制」按钮只复制电话；键盘 Ctrl+C 仅在选中内容为纯电话号码时放行。

### 2. 数据来源与过验证码
- 免验证码接口：`GET /companyTab/safetyProduction?tyshxydm=代码`、`GET /company/enterpriseDetail?corpcode=代码`
- 需要验证码会话：`POST /companyTab/compQualificationList`（3303=会话失效 → 自动重过码；429=限流 → 退避+自动放慢）
- 验证码识别：默认优先远程 OCR（`QA_OCR_URL`，默认 `https://ocr.rzdbaba.cc.cd:1000/api/ocr`，与油猴脚本同一服务），失败回退本地 ddddocr；可在「系统设置→验证码 OCR」改为 `remote` / `local`。
- 用户提供的 `河南四库平台过验证.js` 是浏览器端油猴脚本（hook XHR + 页面内 iframe 识别回填），服务端无法直接运行；本系统采用同源的「requests + 远程OCR 接口」流程实现等效过码。

### 3. 定时查询（时延选项，管理端可自定义）
位置：系统设置→定时查询（全局默认） + 任务中心/公司列表（单次覆盖）。
- 调度：启用开关、周期类型（每天 / 每周几 / 每隔 N 小时）、执行时间、每次范围（stale / missing / expiring / failed / pending / all）、超期天数、临近到期天数
- 时延与限流：每家公司最小间隔（默认 4.5s）、随机抖动（默认 1.5s）、单请求超时、网络失败重试次数及退避基数、429 最大重试次数、429 退避基数/上限、验证码重试次数/间隔、每查 N 家重建会话、触发 429 后自动放慢（倍率、间隔上限）
- 批次与时段：每批最多家数、批间休息秒数、每日最大查询家数、仅在时段内运行（如 22:00~07:00，支持跨夜）
- 机制：每个任务记录每家结果（job_items）；同类任务互斥；可暂停/继续/取消；「根据上次查询日期快速排查」= 选 `stale` + 天数 N，按 `fetched_at` 过滤，或选 `missing` 找信息空缺（补充公司信息）、`expiring` 找临近到期需更新。

### 4. 异常注册人员名单（regPeersonError）
- 接口 `POST /tBRegPerson/tbregpersonlisterror`，平台限制每页 10 条、共约 336 页；每页约需一次验证码会话，易触发 429。
- 进度保存在 kv_store（`anomaly_progress`），每次任务最多抓 `max_pages_per_run` 页（默认 400，可设 100 分 4 轮），可断点续跑；单页间隔/抖动、每 N 页长休息、3303 等待、429 指数退避、运行时段、每日自动同步（`auto_run`+周期）均可配置。
- 每轮结束（或每次快速核对）按**归一化公司名称**比对我司已售公司，写入 `anomaly_hits`，新命中写通知并在仪表盘提示；列表可「仅看我司已售公司」「仅建造师（一/二级）」「新命中/未处理/已处理」筛选，可标记已处理、导出 Excel。
- 「快速核对」：输入我司公司名，利用平台 `corpname` 服务端过滤（已验证生效：返回 total 即该公司异常条数），整库返回时也做本地兜底过滤。

### 5. 电话查询（天眼查 / 企查查）
- 复用 `app/vendor/credit_phone`，配置由系统设置生成（`data/credit_phone_config.json`）：数据源顺序、查到即停、每站最小/最大间隔、每 N 家长休息区间、每日上限、重试与退避、风控冷却、缓存有效期、webhook。
- **热更新**：管理端保存电话设置后按配置内容比较并热替换引擎配置（不关闭浏览器会话、不清缓存）；电话任务不再缓存任务开始时的旧设置，修改每日上限/限速后当前任务下一家即生效。
- **双源负载均衡**：`load_balance.enabled=true` 时按公司轮流选择企查查/天眼查为主源，主源查到电话即停；主源失败快速切另一家；连续失败的源指数冷却熔断；主源无号码自动用另一家兜底。
- **空结果缓存开关**：设置页「缓存『未查到电话』的空结果」可关闭；关闭后不读也不写无电话缓存（旧的空缓存立即失效），每次重新访问网站；填缓存天数 0 也等价关闭。
- 结果写回公司「电话」「全部电话」「电话来源」「电话更新时间」；支持单查/批量查/任务中心「无电话号码获取」，任务形式运行。查询到工商已注销的公司会自动纳入异常公司并标注「工商已注销」。
- 登录态：设置页显示企查查/天眼查是否已登录；「扫码登录」用无头浏览器打开登录页，自动识别并**裁切放大纯二维码（600×600）**在页面以大图展示；「检查登录态」为单次任务；企查查/天眼查各有独立「清除登录」按钮，只清对应平台 Cookie 与登录标记，不影响另一个平台，清除后可重新扫码。
- 注意：企查查登录态与设备（浏览器 profile）绑定，容器内首次需在容器里扫码；天眼查可导入 `auth_cookies.json`。
- 界面配色：支持 7 套主题（柔和灰蓝（默认，低亮度更护眼）/清爽明亮/深色夜间/暖纸色/护眼绿/紫罗兰/墨金奢华），右上角「配色」按钮切换并自动记住选择；登录页与企业详情独立页同样适配。全局采用香槟金细线、渐变卡片、分段胶囊标签页与卡片式开关的奢华精修风格，系统设置页标签/输入框统一对齐。
- 详细改动原因与验证记录见根目录 [`CHANGELOG.md`](CHANGELOG.md)。

### 6. 备份与恢复
- 备份 zip 内含 `qiaoan.db`（SQLite backup API 在线备份）、`settings.json`、`meta.json`、附件归档；存于 `data/backups/qiaoan-backup-YYYYMMDD-HHMMSS.zip`，可在页面下载。
- 导入：校验 zip/数据库完整性/必要表 → **自动生成一份「导入前自动」备份** → 覆盖数据库并恢复设置 → 需重新登录。
- 自动备份：`backup.auto_backup_days`（每隔 N 天自动生成完整备份，0=关闭）+ `backup.auto_time`（默认 03:00）；调度器到点执行并记录在调度记录。
- WebDAV 异地备份：在「资料备份」页填写 WebDAV 地址、子目录、用户名、密码并启用；手动备份和自动备份都会上传一份 zip 到 WebDAV 指定目录，备份记录里显示上传状态；支持测试连接、补传历史备份，以及「立即备份到 WebDAV」一键生成新备份并上传。
- 提醒：`backup.remind_days`（默认 7 天，0=关闭）；超期未备份时仪表盘显示提醒条 + 消息通知；调度器每天最多提醒一次。

## 四、Docker 化与部署（已上线）

- GitHub 仓库（私有）：<https://github.com/rzdbaba-china/qiaoan-manager>（`main` 分支即当前源码）
- 服务器：`192.168.50.138`（Debian 13，Docker 29 / Compose v5），SSH 入口 `rzdbaba.cc.cd:1020`（root）
- 部署目录：`/docker/qiaoan-manager`（源码 + `docker-compose.yml` + `.env` + `data/` 数据卷）
- 访问地址：<http://192.168.50.138:8692>（宿主机 8692 → 容器 8000，健康检查 `/healthz`）
- 容器 / 镜像：`qiaoan-manager` / `qiaoan-manager:latest`（约 2.07GB，含 chromium、fonts-noto-cjk、ddddocr）
- 多架构镜像（linux/amd64 + linux/arm64）：`/docker/qiaoan-manager/qiaoan-manager-2.4.4-multiarch.oci.tar`，在目标机器执行 `docker load -i qiaoan-manager-2.4.4-multiarch.oci.tar` 得到 `qiaoan-manager:2.4.4-multiarch`（x86 与 Armbian 均已验证）。
- `.env`（权限 600，**不进仓库**）：`QA_WEB_PORT=8692`、`QA_ADMIN_PASSWORD`、`QA_CLIENT_PASSWORD`（首次启动时用于创建 admin/client 默认账号；服务器上的实际密码见服务器 `/docker/qiaoan-manager/.env`）
- Dockerfile 已将 apt 源换为腾讯云、pip 源换为清华（服务器直连 deb.debian.org / 阿里云均实测被限速）

### 本机一键更新（推荐）

```powershell
cd C:\Users\rzdba\Desktop\侨安业务管理系统\qiaoan-manager
$env:SSH_PASS = "<服务器 root 密码>"    # 不写进仓库
python deploy.py                        # 打包上传源码 + docker compose up -d --build + 健康检查 + 打印 .env
python deploy.py --no-build             # 只上传并 force-recreate 容器（仅改 .env 等，不改代码时用）
```

`deploy.py` 做的事：排除 `data/ .git __pycache__ .env` 打包 → paramiko 上传到 `/docker/qiaoan-manager` 解压覆盖 → 没有 `.env` 时自动生成随机强密码 → 服务器没有 `python:3.11-slim-bookworm` 时先用镜像源拉取再 tag → `docker compose up -d --build` → 输出容器状态/日志/健康检查/`.env`。

### 服务器手动更新

```bash
cd /docker/qiaoan-manager
docker compose up -d --build
docker logs -f --tail 50 qiaoan-manager
curl -sS http://127.0.0.1:8692/healthz
```

- 数据卷：`./data:/app/data`（数据库、备份、电话模块 profile/缓存/日志）；删容器不丢数据；重建镜像前建议在页面「资料备份」下载一份 zip。
- 首次部署是空库：从本机测试版「资料备份 → 立即备份并下载」得到 zip，再到服务器版「资料备份 → 导入并恢复」即可迁移数据（本机账号/密码也会一并带过去）。
- 可选环境变量：`QA_DATA_DIR`、`QA_ADMIN_USER/QA_ADMIN_PASSWORD`、`QA_CLIENT_USER/QA_CLIENT_PASSWORD`、`QA_OCR_URL/QA_OCR_MODE/QA_OCR_TOKEN`、`QA_PHONE_DATA_DIR`、`QA_PHONE_HEADLESS`、`QA_PHONE_BROWSER`。
- 容器内首次使用电话查询：进入「系统设置 → 电话模块 / 扫码登录」分别对企查查、天眼查点击扫码登录，用手机 App 扫码（登录态保存在 `data/credit_phone` 卷里）。
- 端口说明：8686=河南安许工具、8690=河南证照地址获取、8691=侨安服务工具合集、**8692=本系统**，互不影响。

## 五、已知边界

- 四库平台若改版（字段/接口/验证码流程变化），`services/hngcjs.py`、`services/anomaly.py` 与 vendored 模块需同步适配。
- 异常名单全量约 336 页、平台 WAF 较敏感（实测连续请求后会 429），请按低峰、长间隔、分批运行；速度与封禁风险由参数权衡。
- 客户端防复制是前端交互限制 + 服务端字段白名单，不是防截屏/OCR 的绝对防护。
- 电话查询受第三方平台登录态与风控限制，查不到时请查看任务日志/登录态并按提示扫码。
