# 开发与变更记录

本文件记录每次需求对应的**问题现象、原因分析、方案取舍、涉及文件与验证方式**，方便以后接手的人理解「为什么这样改」，而不只是看到最终代码。

---

## 2027-01-01 2.4.4：修复深色主题下预警统计卡选中态变白底 + 全局硬编码浅色排查

### 现象 / 问题
- 夜间模式（深色）打开「到期预警」页，点击选中「资质预警」统计卡后，整张卡片变成浅白底（`#f0f7ff`），橙色数字与浅灰标签对比度很差，几乎看不清。
- 同类筛选统计卡还存在于「人员证书预警」「异常人员名单」两页，同样在选中后变白底。
- 需要顺带排查其他主题/页面是否还存在类似「深色主题下写死浅色背景/浅色文字」的对比度隐患。

### 原因
- `alerts.html` / `anomalies.html` / `person_alerts.html` 模板头部的 `<style>` 写死了 `#xxx-stats .stat.active { background:#f0f7ff; box-shadow:0 0 0 2px rgba(49,110,168,.18); }`。模板内联样式在 `app.css` 之后加载，且选择器优先级与主题覆盖相同，导致深色/墨金/暖纸等主题下选中卡片仍被强制为浅白底。
- `app.css` 中 `.stat.purple .num { color:#6d28d9; }` 写死深紫，深色主题下对比度偏低。
- `abnormal.html` / `companies.html` 的任务进度条 `#job-bar` 内联写死了浅蓝底色与边框（此前靠 `!important` 覆盖，存在隐患）。

### 方案与改动
- `app/templates/admin/alerts.html`、`anomalies.html`、`person_alerts.html`：把 `.stat.active` 的内联硬编码浅色背景/蓝色阴影改为主题变量 `var(--primary-soft)` / `var(--primary)`，彻底消除模板与主题层冲突。
- `app/templates/admin/abnormal.html`、`companies.html`：`#job-bar` 内联颜色改为 `var(--line)` / `var(--card-2)`。
- `app/static/app.css` 末尾追加 2.4.4 修复层（`html[data-theme]` 前缀提高优先级）：
  - 预警/异常/人员证书三页选中统计卡改为「主题主色浅底 → 卡片底色」渐变 + 鎏金描边 + 主题色内描边与金色柔光外环，选中态标签改用 `var(--text-strong)` 加粗，深色/墨金/暖纸/清爽各主题下数字与标签都清晰可读。
  - 补齐 `.stat.purple .num` 使用 `var(--pill-purple-fg)`，深色主题下紫色数字对比度正常。
- 全局排查结果：其余模板已无写死的浅色背景/文字（仅独立企业详情页 `company_full.html` 自带 7 套主题变量与深色适配）；JS 中无动态拼接写死颜色。
- `app/config.py`：版本号 2.4.3 → 2.4.4，静态资源 `?v=2.4.4` 自动刷新缓存。

### 涉及文件
- `app/templates/admin/alerts.html`
- `app/templates/admin/anomalies.html`
- `app/templates/admin/person_alerts.html`
- `app/templates/admin/abnormal.html`
- `app/templates/admin/companies.html`
- `app/static/app.css`
- `app/config.py`
- `CHANGELOG.md` / `README.md`

### 验证
- 本地 `release_check.py` 全项通过。
- 本地 8011 临时服务用浏览器在深色主题下逐页截图检查：到期预警页选中「资质预警」卡片为深色渐变底 + 金边，橙色数字与标签清晰可见；人员证书预警、异常人员名单、仪表盘、公司列表、任务中心、系统设置、资料备份页均无白底浅字/低对比度问题；墨金奢华主题同步检查通过；7 套主题选中卡片文字对比度核对通过。
- 已重新构建 2.4.4 多架构镜像（linux/amd64 + linux/arm64），部署到 x86 线上与 Armbian，`/healthz` 均返回 version 2.4.4 且容器 healthy。

---

## 2027-01-01 2.4.3：系统设置表单对齐修复 + 全局奢华质感精修

### 现象 / 问题
- 「系统设置 → 详尽信息」里勾选框被拉成独立一列并垂直居中，左边文字和右侧三个输入框高低错落，标签换行后输入框不在一条水平线上，整体显得凌乱。
- 用户希望整个 UI 更奢华、更有质感，而不只是简单换色。

### 方案与改动
- `app/templates/admin/settings.html`：页面根节点增加 `settings-page` 类，用于精准修复设置页表单布局。
- `app/static/app.css` 新增加固的「奢华精修视觉层」（位于文件末尾，覆盖所有主题）：
  - **表单对齐修复**：设置页表单改为自适应三列网格（`auto-fit` 自动铺满，不再留空列）；每个字段标签固定对齐底线、输入框统一 40px 高度；`.form-row.check` 改为整行显示的卡片式**鎏金开关**，不再与输入框挤在同一行导致错位。
  - **奢华质感**：全局加入香槟金细线/金色菱形小节标、页头金色短线、卡片渐变与多层阴影、卡片标题金色竖条、分段胶囊式标签页、鎏金主按钮与内高光、输入框金色聚焦光环、表格渐变表头、登录页暗金氛围、弹窗与备份页升级圆角/阴影。
  - 新增默认配色与各配色下的金色变量；新增第 7 套主题「墨金奢华」（深墨底色 + 香槟金），适合想要更强奢华感的场景。
- `app/static/theme.js`：主题列表增加 `obsidian`（墨金奢华，短名「墨金」），自动出现在顶栏/登录页主题菜单中。
- `app/templates/detail/company_full.html`：独立企业详情页补充 `obsidian` 主题变量与主题菜单滚动适配。
- `app/config.py`：版本号 2.4.2 → 2.4.3。
- `CHANGELOG.md` / `README.md`：更新说明。

### 涉及文件
- `app/static/app.css`
- `app/static/theme.js`
- `app/templates/admin/settings.html`
- `app/templates/detail/company_full.html`
- `app/config.py`
- `CHANGELOG.md`
- `README.md`

### 验证
- 本地 `release_check.py` 全项通过（Python 编译、入口导入、Jinja 模板、JS 语法、8 项单元测试）。
- 本地 8011 临时服务用浏览器截图检查：系统设置「详尽信息」页开关独占整行、三个输入框严格对齐在同一水平线；柔和灰蓝、墨金奢华主题下卡片、标签页、按钮、页头金色细节正常。
- 已重新构建 2.4.3 多架构镜像（linux/amd64 + linux/arm64），部署到 x86 线上与 Armbian，`/healthz` 均返回 version 2.4.3 且容器 healthy。

---

## 2027-01-01 2.4.2：多配色主题切换（降低整体亮度）

### 现象 / 问题
- 2.4.1 的蓝白浅色界面整体偏亮，长时间看较刺眼，且只有一套固定配色，无法按场景/偏好切换。
- 用户希望增加多种配色适配，并把切换颜色的入口放在页面最上面。

### 方案与改动
- 新增 `app/static/theme.js`：内置 6 套配色——柔和灰蓝（默认，降低整体亮度）、清爽明亮、深色夜间、暖纸色、护眼绿、紫罗兰；在 `<head>` 中尽早给 `<html>` 写入 `data-theme` 避免刷新闪白；选择写入 `localStorage`（`qa_theme`）自动记住；自动在右上角生成主题菜单按钮和下拉选项（含配色预览、当前项勾选、点外部/Esc 关闭）。
- `app/templates/base.html`：引入 `theme.js`，在顶栏用户区最前面放置 `#theme-menu`（位于页面最上方右侧）。
- `app/templates/login.html`：引入 `theme.js`，登录页右上角固定放置 `#theme-menu`。
- `app/static/app.css`：新增 6 套主题的 CSS 变量与全局覆盖样式，覆盖顶栏、卡片、按钮、表单、表格（含公司表吸附列）、标签、提示条、弹窗、标签页、登录页以及备份页的全部区域；修复多个模板内联写死的亮色（`#job-bar`、统计卡选中态、异常名单红字、人员预警颜色）；新增主题菜单/下拉/预览样式及移动端适配（窄屏隐藏按钮文字只留图标和色点）。
- `app/templates/detail/company_full.html`：引入 `theme.js`，在页头加入主题菜单，并新增该独立页面的 6 套主题变量与深色/彩色适配（正文、导航、卡片、表格、证书头、历史记录等）；内联浅灰提示卡改用主题变量。
- `app/templates/admin/anomalies.html`、`app/templates/admin/person_alerts.html`：内联颜色改用主题变量，深色模式下仍清晰。
- `app/services/detail.py`：渲染独立企业详情页时传入 `version`，用于静态资源缓存参数。
- `app/config.py`：版本号 2.4.1 → 2.4.2。
- `CHANGELOG.md`：补充本条目。

### 涉及文件
- `app/static/theme.js`（新增）
- `app/static/app.css`
- `app/templates/base.html`
- `app/templates/login.html`
- `app/templates/detail/company_full.html`
- `app/templates/admin/anomalies.html`
- `app/templates/admin/person_alerts.html`
- `app/services/detail.py`
- `app/config.py`
- `CHANGELOG.md`

### 验证
- 本地 `release_check.py` 全项通过（Python 编译、入口导入、Jinja 模板、JS 语法、8 项单元测试）。
- 本地 8011 临时服务用浏览器截图检查：登录页主题菜单正常展开并显示 6 套配色（柔和灰蓝默认）；深色夜间登录页、仪表盘、资料备份页与暖纸色公司列表页配色统一，主题按钮位于页面右上角，切换后刷新自动记住。
- 已重新构建 2.4.2 多架构镜像（linux/amd64 + linux/arm64），部署到 x86 线上（`qiaoan-manager:latest`）与 Armbian（`qiaoan-manager:2.4.2-multiarch`），两处 `/healthz` 均返回 version 2.4.2 且容器 healthy，主题静态资源返回 200。

---

## 2027-01-01 2.4.1：整体 UI 优化（更清晰、更现代）

### 现象 / 问题
- 顶栏在 1440 宽度下被搜索框和用户区挤压，导航出横向滚动条，「任务中心 / 系统设置 / 资料备份」被遮挡，需要横向拖动才能点击。
- 仪表盘把 30 行 VIP 人员证书提醒放在最前面，统计卡被挤到页面很下面，打开首屏看不到数据总览。
- 公司列表筛选条件没有标签，输入框/下拉框/复选框挤成两行；操作按钮全部平铺在一起没有层级；宽表右侧操作列被挤到屏幕外，要横向滚到底才能点。
- 资料备份页 WebDAV 配置是一行一个全宽输入框，比较散；登录页和整体配色偏旧。

### 方案与改动
- `app/static/app.css`
  - 重构全局视觉：蓝白浅色主题、卡片圆角与柔和阴影、更清晰的按钮层级（实心主按钮 / 浅蓝次按钮 / 红色危险按钮）、统一输入框高度与聚焦高亮、表头与行悬停、统计卡彩色侧边条、弹窗/标签页/Toast/登录页/移动端适配。
  - 顶栏改两行网格布局：第一行品牌 Logo + 全局搜索 + 用户操作，第二行完整导航（不再被挤压遮挡）；窄屏自动变为「品牌/用户 + 搜索 + 导航」三行。
  - 公司列表新增筛选网格、操作分组、WebDAV 面板样式；桌面端公司表格首尾列（勾选框/操作列）吸附，横向滚动时操作按钮始终可见，移动端取消吸附避免遮挡数据。
- `app/templates/base.html`：品牌区改为蓝色「侨」字 Logo + 两行品牌文案。
- `app/templates/login.html`：登录页改为浅色渐变背景 + 居中 Logo 卡片。
- `app/templates/admin/dashboard.html`：统计卡移到顶部「数据概览」，VIP 提醒卡片后置并把表格限制在内部滚动区域（max-height 360px）；精简过长统计标签；VIP 卡片改用 `vip-card` 样式。
- `app/templates/admin/companies.html`：筛选区改为带标签的 5 列网格（关键词跨两列、查询/重置在底部独立操作条）；操作区按「数据操作 / 查询任务 / 导出导航」分组；所有原元素 id 与 JS 逻辑保持不变。
- `app/templates/admin/backup.html`：WebDAV 配置放入浅色面板，字段改为自适应网格（宽屏 3 列）；危险导入区改用 `danger-zone` 样式。
- `app/config.py`：版本号 2.4.0 → 2.4.1（同时刷新 CSS/JS 的 `?v=` 缓存参数）。

### 涉及文件
- `app/static/app.css`
- `app/templates/base.html`
- `app/templates/login.html`
- `app/templates/admin/dashboard.html`
- `app/templates/admin/companies.html`
- `app/templates/admin/backup.html`
- `app/config.py`
- `CHANGELOG.md`

### 验证
- 本地 `release_check.py` 全项通过（模板解析、JS 语法、8 项单元测试）。
- 在 Armbian 测试容器（192.168.50.180:8692）用浏览器截图检查 1440×900 与 390×844：登录页、仪表盘、公司列表、资料备份、异常人员名单布局正常；顶栏 9 个导航项全部可见；仪表盘统计卡首屏可见；公司列表筛选/操作分组清晰，桌面端操作列吸附、移动端不遮挡数据。
- 已正式重新构建 2.4.1 多架构镜像（linux/amd64 + linux/arm64），部署到 Armbian 测试容器（镜像 `qiaoan-manager:2.4.1-multiarch`）与 x86 线上（`qiaoan-manager:latest`）。

---

## 2027-01-01 2.4.1：备份页 UI 优化 + 立即备份到 WebDAV

### 现象
- 备份页功能区较多，表单、按钮和状态信息混在一起，层次不够清晰。
- 缺少一个「不下载、直接生成一份新备份并上传到 WebDAV」的显式操作按钮。

### 方案与改动
- `app/templates/admin/backup.html`
  - 重构备份页布局：顶部数据安全概览（上次备份、自动备份、WebDAV 状态、本地备份份数）→ 手动备份操作 → 自动备份/提醒周期双栏设置 → WebDAV 独立配置卡片 → Excel 导出 → 备份记录 → 导入恢复。
  - 手动备份区新增绿色「立即备份到 WebDAV」按钮（带上传图标），与「立即备份并下载」并列；已保存 WebDAV 地址时提示地址，未配置时提示去下方配置。
  - WebDAV 区域改为开关卡片 + 清晰表单网格，补充地址/目录/密码说明，区分已保存与未配置状态，错误信息单独用警示条展示。
  - 备份记录表增加文件名、备注、时间等更清晰的排版，空状态更友好。
- `app/static/app.css`：新增 `.backup-page` 作用域样式（渐变页头、概览卡、双栏设置卡、开关卡片、WebDAV 表单、操作栏、告警条、响应式布局），不影响其他页面。
- `app/services/backup.py`：新增 `backup_now_to_webdav(username, note)`，先生成完整备份再上传到已保存的 WebDAV；上传失败时保留本地备份并返回文件名/下载地址。
- `app/routes/system.py`：新增 `POST /api/admin/backups/create-webdav`；未填写 WebDAV 地址返回 400 提示；显式点击按钮时即使未开启「启用 WebDAV 备份」也会上传。
- `app/config.py`：版本号 2.4.1。
- `tests/test_core.py`：新增路由存在性检查和 `backup_now_to_webdav` 成功/未配置地址的测试。

### 涉及文件
- `app/templates/admin/backup.html`
- `app/static/app.css`
- `app/services/backup.py`
- `app/routes/system.py`
- `app/config.py`
- `tests/test_core.py`
- `CHANGELOG.md`、`README.md`

### 验证
- 本地 `release_check.py` 全项通过（Python 编译、入口导入、模板解析、JS 语法、8 项单元测试）。
- 本地临时实例验证 `/admin/backup` 返回 200，包含新按钮和概览区域；未配置 WebDAV 时点击接口返回 400「请先填写并保存 WebDAV 地址和账号」。
- 2027-01-01 已部署 2.4.1 到 x86（192.168.50.138:8692）和 Armbian（192.168.50.180:8692）：容器 healthy，`/healthz` 返回 2.4.1，备份页均包含新版 UI 和「立即备份到 WebDAV」按钮。
- 线上实测 `POST /api/admin/backups/create-webdav` 生成备份 `qiaoan-backup-20270101-211527.zip` 并上传 WebDAV 成功，`backup_logs.webdav_status=ok`。
- 多架构镜像已重新构建为 `/docker/qiaoan-manager/qiaoan-manager-2.4.1-multiarch.oci.tar`（amd64 + arm64），Armbian 已加载 `qiaoan-manager:2.4.1-multiarch` 并运行。

---

## 2027-01-01 2.4.0：新增自定义天数自动备份与 WebDAV 异地备份

### 需求
- 系统备份包体积不大，希望可以把备份自动上传到 WebDAV 做异地保存。
- 增加按自定义天数自动备份的功能，不再只靠管理员手动备份或到期提醒。

### 方案与改动
- `app/db.py`
  - 备份设置新增：`auto_backup_days`（每隔 N 天自动备份，0=关闭）、`auto_time`（执行时间，默认 03:00）、`last_auto_backup_at`；WebDAV 配置 `webdav_enabled`、`webdav_url`、`webdav_username`、`webdav_password`、`webdav_dir`、`webdav_verify_ssl`，以及 `last_webdav_at`、`last_webdav_error`。
  - 新增数据库迁移 4：`backup_logs` 表增加 `webdav_status`、`webdav_message` 字段，记录每份备份的 WebDAV 上传结果。
- `app/services/backup.py`
  - 新增 WebDAV 客户端逻辑（基于已有 requests）：`test_webdav()` 测试地址/账号并尝试创建配置的远程子目录；`upload_backup_to_webdav()` 通过 MKCOL 建目录、PUT 上传 zip；`sync_backup_to_webdav()` 按设置决定是否上传。
  - 上传失败只记录错误，不影响本地备份生成；密码不写入日志、错误消息或 Excel 导出（导出敏感字段已自动隐藏）。
- `app/services/scheduler.py`
  - 调度器新增自动备份任务 `_maybe_auto_backup()`：按设置天数和时间到点生成完整备份 zip，同步更新 `last_auto_backup_at`；如果开启 WebDAV 则同时上传，上传失败会在消息通知中提醒；1 小时内不会重复重试。
- `app/routes/system.py`
  - 备份设置保存增加自动备份天数、执行时间与 WebDAV 配置校验；WebDAV 密码留空表示保持原密码，不覆盖已保存密码。
  - 手动创建备份时若已启用 WebDAV，会自动同步上传并在结果里返回上传状态。
  - 新增 `POST /api/admin/backup/webdav/test`（测试连接）与 `POST /api/admin/backups/{filename}/webdav`（手动补传历史备份）。
- `app/templates/admin/backup.html`
  - 新增「自动备份与 WebDAV 异地备份」设置区：自动备份天数、执行时间、WebDAV 地址/子目录/用户名/密码/证书校验、测试连接按钮。
  - 备份记录新增「异地备份」状态列，每行增加「上传 WebDAV」按钮。
- `tests/test_core.py`：新增 `test_08`，覆盖 WebDAV 测试连接/目录创建/上传及记录状态、按天数自动备份与 1 小时防重复。
- `app/config.py`：版本号 2.3.0 → 2.4.0。

### 涉及文件
- `app/db.py`
- `app/services/backup.py`
- `app/services/scheduler.py`
- `app/routes/system.py`
- `app/templates/admin/backup.html`
- `tests/test_core.py`
- `app/config.py`
- `CHANGELOG.md`、`README.md`

### 验证
- 本地 `release_check.py` 全项通过（Python 编译、入口导入、模板解析、JS 语法、8 项单元测试，其中 WebDAV 与自动备份用 mock 验证）。
- 2027-01-01 已部署到 192.168.50.138:8692：容器 healthy，`/healthz` 返回 2.4.0，数据库迁移 4 已应用，`backup_logs` 新列存在。
- 线上冒烟通过：`/admin/backup` 页面 200 且出现「自动备份与 WebDAV 异地备份/测试连接」；保存自动备份天数与时间成功并已恢复为默认值 0 / 03:00；空 WebDAV 地址测试连接返回 400「未填写 WebDAV 地址」。
- 尚未用真实 WebDAV 账号做上传实测（等提供地址账号后在页面点「测试连接」即可）。
- 多架构镜像：2027-01-01 在 x86 服务器通过 QEMU binfmt + `docker buildx build --platform linux/amd64,linux/arm64 --output type=oci` 构建成功，生成 `/docker/qiaoan-manager/qiaoan-manager-2.4.0-multiarch.oci.tar`（约 1.2GB，manifest list `sha256:edc4f12f2525a3db80d4e4e35075abc4f403421af4b56c2c99aa3ee5be1d6295`，包含 `linux/amd64` 与 `linux/arm64`）。已传到 Armbian（192.168.50.180）执行 `docker load` 得到 `qiaoan-manager:2.4.0-multiarch`，实测镜像架构 arm64、容器启动后 `/healthz` 返回版本 2.4.0；验证用的临时容器和数据已删除。

---

## 2026-12-31 2.3.0：修复「获取详尽信息」卡住与抓取失败仍覆盖旧人员数据

### 现象
- 点击「获取详尽信息」后任务长时间停在「开始获取详尽信息」，页面看似卡住；手动取消有时也要等较久。
- 线上日志出现「抓取 qualifications 失败: 验证码自动识别/校验失败（8 次）: 验证码接口被限流」。
- 任务 131（颢源建设工程（河南）有限公司）耗时约 14 分钟后显示成功，但结果里资质、人员全部为 0，并带有一串栏目失败警告；任务 134（河南元淼建设有限公司）在 09:57 仍处于 running。
- 任务 131 的「成功」结果会把该公司原有人员/资质覆盖成空数据，存在数据丢失风险。

### 原因
1. `app/vendor/hnjz_company/client.py` 的 `_refresh_token()` 遇到验证码接口 429 时仍按 2、4、6…秒等待并继续请求已被限流的验证码接口，8 次共约 1 分钟且持续加重限流。
2. `HnClient.get_company()` 用 `safe()` 包住全部栏目；首个栏目遇到限流失败后，后续每个核心栏目又各自触发一轮 8 次验证码重试，任务被拖到十几分钟。
3. 所有核心栏目失败都被 `safe()` 吞掉并返回空列表，最终仍返回 `ok=True`；`detail.fetch_detail()` 无法识别核心抓取失败，按成功写入空资质/空人员，删除并覆盖原有人员数据。
4. 详尽信息抓取只用本地 ddddocr 识别验证码，没有复用系统已验证码设置里的远程 OCR，失败率偏高，更容易触发限流。
5. 批量刷新 `HnFetcher.solve_captcha()` 遇到验证码 429 也会连续重试最多 10 次，进一步占用限流额度。

### 方案与改动
- `app/vendor/hnjz_company/client.py`
  - 新增验证码接口限流冷却（默认 60 秒，可用 `HN_CAPTCHA_COOLDOWN` 调整）：验证码页/图片/提交验证码遇到 429 立即抛出 `RateLimitError` 并记录冷却截止时间；冷却期内后续抓取直接快速失败，不再发请求。
  - 核心栏目（企业资质、注册人员、职称人员、三类人员两路、特种工人、技术工人）改为 `core()` 抓取：任何失败都终止本次获取并抛出明确错误，不再静默返回空列表。
  - 非核心栏目（在建项目、业绩、信用、黑名单、证书档案等）普通失败仍降级为 warnings 保留；但遇到验证码/限流异常也立即终止，避免继续加重限流。
  - 支持可选外部验证码识别函数 `_ocr_fn`。
- `app/vendor/hnjz_company/__init__.py`：`get_company()` 新增可选 `ocr_fn` 参数，抓取结束后恢复全局客户端状态。
- `app/services/detail.py`：抓取详尽信息时用系统 OCR 设置（远程 OCR 优先、本地兜底）传入 `ocr_fn`；失败时仍直接返回失败，不写库、不删除旧人员与旧详情。
- `app/services/hngcjs.py`：验证码接口 429 改为快速失败并进入同样的 60 秒冷却；批量刷新遇到限流时直接抛出 `RateLimited`。
- `app/services/jobs.py`：批量刷新任务遇到验证码限流时立即停止并标记任务失败，提示剩余未查询数量，避免在冷却期内把剩余公司逐家标记失败或写入不完整结果。
- `tests/test_core.py`：新增 `test_07`，覆盖 429 快速失败与冷却、核心栏目失败必须抛出、抓取失败不得覆盖旧详情和旧人员。
- `app/config.py`：版本号 2.2.9 → 2.3.0。

### 涉及文件
- `app/vendor/hnjz_company/client.py`
- `app/vendor/hnjz_company/__init__.py`
- `app/services/detail.py`
- `app/services/hngcjs.py`
- `app/services/jobs.py`
- `tests/test_core.py`
- `app/config.py`

### 验证
- 本地 `release_check.py` 全项通过（Python 编译、入口导入、模板解析、JS 语法、7 项单元测试）。
- 待部署线上后验证：确认旧任务已取消、抓取失败时任务日志能看到明确失败原因且不写库、验证码恢复后重新获取详尽信息成功。

---

## 2026-12-30 2.2.9：拆分后台主入口与公司列表页面脚本

### 现象
- `app/main.py` 约 1400 行，页面、登录、公司管理、预警、异常、任务、设置、备份、电话等路由全部堆在一起。
- `app/templates/admin/companies.html` 约 1000 行，公司列表页的查询、弹窗、批量操作、详情展示等脚本全部内联，后续改动容易牵一发动全身。

### 方案与改动
- 新增 `app/routes/common.py`：集中提供模板实例、请求体解析、下载响应头、页面上下文、管理员/客户端/登录用户权限校验、只读判断等公共工具。
- 将 `app/main.py` 按业务拆成独立路由模块：
  - `app/routes/pages.py`：健康检查与登录页、仪表盘、公司列表、预警、异常、任务、设置、备份等页面入口。
  - `app/routes/auth.py`：登录、退出、修改密码、各模块显示列设置接口。
  - `app/routes/companies.py`：公司列表查询、新增/编辑/删除/恢复、VIP、刷新任务发起、导出、详情获取/导出、缓存清理、客户端只读接口。
  - `app/routes/operations.py`：到期预警、异常人员名单（同步/确认/导出）、任务中心、通知已读。
  - `app/routes/system.py`：系统设置、账号管理、整系统导出、备份创建/下载/导入、电话查询模块登录与批量查询接口。
- `app/main.py` 只保留应用创建、静态资源挂载、生命周期（启动初始化与停机收尾）、异常处理和路由注册，路由注册顺序与原文件保持一致。
- 将 `companies.html` 内联脚本抽取为 `app/static/admin-companies.js`；模板仅保留少量只读标记、人员类别配置和带版本号的脚本引用。
- `release_check.py` 新增「应用入口与路由模块导入」检查，避免拆分后漏引入模块导致启动报错。
- `tests/test_core.py` 新增路由拆分回归测试，确认各模块关键路径存在、公司列表页引用独立脚本且脚本文件可用。
- `app/config.py`：版本号 2.2.8 → 2.2.9。

### 涉及文件
- `app/main.py`
- `app/routes/common.py`、`pages.py`、`auth.py`、`companies.py`、`operations.py`、`system.py`
- `app/templates/admin/companies.html`
- `app/static/admin-companies.js`
- `release_check.py`
- `tests/test_core.py`
- `app/config.py`

### 验证
- 本地 `release_check.py` 全项通过（Python 编译、入口导入、模板解析、JS 语法、6 项单元测试）。
- 本地临时服务冒烟：管理员/客户端登录、公司列表、仪表盘、预警、异常、任务、设置、备份、人员证书预警、公司增改删/VIP/显示列/导出/模板下载/全局搜索/备份创建等页面与接口均正常返回。

---

## 2026-12-30 2.2.8：账号导入支持公司简称匹配与补全公司全称

### 需求
- 之前记录公司名称时常用简称；批量导入账号时需要通过公司库快速匹配、补全公司全称，完全匹配不到的直接不导入。

### 方案与改动
- `app/services/company_accounts.py`
  - 匹配顺序：优先按统一社会信用代码匹配公司库；未填写信用代码、格式无效或信用代码未找到时，回退按公司名称匹配（公司全称或常用简称，名称先去空白和常见标点）。
  - 匹配规则：先精确匹配；无精确匹配时用包含关系匹配简称/全称（如「甲乙丙建设」→「河南甲乙丙建设工程有限公司」）。只有唯一匹配到一家公司才导入。
  - 简称匹配不到公司、或简称同时匹配到多家公司时，该行直接不导入，并在失败明细返回原因（匹配多家会列出候选公司提示改填统一社会信用代码）。
  - 返回统计新增 `matched_by_code`、`matched_by_name`、`name_matches`、`name_match_count`（按名称匹配成功的行号、输入简称、匹配到的公司全称、信用代码；最多 200 条，不含密码）。
  - 匹配后仍只更新填写了内容的账号/密码列，空白不覆盖；不修改公司库中的公司名称。
- `app/routes/features.py`：导入结果提示补充「其中按名称匹配补全 N 家」。
- `app/services/export.py`：模板「填写说明」更新为可按全称/简称匹配、唯一匹配才导入、匹配不到/多家不导入。
- `app/templates/admin/companies.html`：弹窗说明更新；导入结果新增「按公司名称匹配并补全公司名称」对照表（填写名称 → 匹配到的公司全称/信用代码）。
- `tests/test_core.py`：新增简称唯一匹配导入、简称匹配多家不导入、完全匹配不到不导入的断言。
- `app/config.py`：版本号 2.2.7 → 2.2.8。

### 验证
- 本地 `release_check.py` 全项通过；部署后线上模板与说明、导入接口正常。

---

## 2026-12-30 2.2.7：导入模板未填写任何账号密码时给出明确提示

### 现象
- 直接上传系统现有公司预填模板但账号/密码列全空白时，接口返回「导入完成：更新 0 家，空行跳过 N 行」，容易被误认为导入成功。

### 方案与改动
- `app/routes/features.py`：`POST /api/admin/companies/account-import` 当全部数据行账号/密码列均为空白（`blank == total`）时返回 HTTP 400，提示「没有可导入的内容：模板中的账号/密码列都是空白，请填写后再上传」。
- `app/config.py`：版本号 2.2.6 → 2.2.7。

### 验证
- 本地 `release_check.py` 全项通过；线上上传空白模板返回 400 及明确提示，填写内容的模板仍可正常导入。

---

## 2026-12-30 2.2.6：新增公司账号密码批量导入与导入模板下载

### 需求
- 增加批量导入公司的「政务网账号/密码」和「三类人员延期账号/密码」功能，并提供导入模板下载。

### 方案与改动
- 新增 `app/services/company_accounts.py`
  - 模板/CSV 解析与批量导入：支持 `.xlsx` / `.csv`，单次最多 5000 行、10MB；按表头名称识别列（统一社会信用代码、公司名称（可选）、政务网账号、政务网密码、三类人员延期账号、三类人员延期密码）。
  - 按统一社会信用代码匹配已有公司；只更新填写了内容的列，空白列不覆盖原值；不自动新增公司；无效/未找到/无变化的行分别统计，失败明细返回行号、信用代码、公司名称与原因（不返回密码）。
  - 单次导入仅记录统计与操作人审计，不在审计/应答中暴露账号密码。
- `app/services/export.py`：新增 `company_account_template_xlsx()`，生成 Excel 模板：首个工作表预填系统现有公司的信用代码与公司名称（账号密码列为空白黄色底纹待填），冻结首行；第二个工作表「填写说明」写明匹配规则、空值不覆盖、失败处理、文件限制与清空方式。
- `app/routes/features.py`：新增管理端接口（客户端无权访问）
  - `GET /api/admin/companies/account-import/template`：下载带现有公司清单的导入模板；
  - `POST /api/admin/companies/account-import`：接收前端读取的文件内容并执行导入，返回统计与失败明细。
- `app/templates/admin/companies.html`：管理端工具栏新增「批量导入账号」按钮与弹窗：可下载模板、选择 `.xlsx/.csv` 上传、显示导入统计及失败明细表（最多展示前 200 条），导入后刷新列表；客户端不显示该入口。
- `tests/test_core.py`：新增模板生成/解析、只更新非空列、未找到公司与无效代码报错的单元测试。
- `app/config.py`：版本号 2.2.5 → 2.2.6。

### 验证
- 本地 `release_check.py` 全项通过。
- 线上验证模板下载 200、模板包含现有公司行，导入接口可正确更新账号密码字段且空白列保留原值。

---

## 2026-12-30 2.2.5：异常注册人员名单顶部统计卡片支持点击筛选

### 现象
- 「异常注册人员名单比对」页面顶部统计卡片（异常记录、建造师、命中我司已售公司、新命中、涉及公司数）点击无反应，不能筛选下方列表。

### 方案与改动
- `app/templates/admin/anomalies.html`
  - 顶部统计卡片增加 `data-card` 可点击筛选并显示选中高亮，页面副标题提示“点击上方统计卡片筛选下方列表”。
    - 异常记录（有效）：查看全部有效异常记录（不限建造师）。
    - 其中建造师（一/二级）：仅看一/二级注册建造师。
    - 命中我司已售公司：仅看命中我司已售公司的记录。
    - 新命中（未查看）：仅看新命中。
    - 涉及我司公司数：查看命中公司涉及的全部异常记录。
  - 点击卡片同步更新下方工具栏的搜索框、仅看命中、仅建造师、处置状态下拉，并重置到第 1 页；手动点击查询时清除卡片高亮。
  - 上次全量同步时间卡片保持不可点击样式。
- `app/services/anomaly.py`：`list_anomalies()` 增加 `a.active=1` 条件，确保列表与导出统计口径均为有效异常记录，卡片数量与筛选结果一致。
- `tests/test_core.py`：新增统计卡片筛选口径与 `anomaly.stats()` 一致的断言。
- `app/config.py`：版本号 2.2.4 → 2.2.5。

### 验证
- 本地 `release_check.py` 全项通过；部署后线上接口各筛选总数与顶部统计一致（3075 / 2737 / 42 / 42）。

---

## 2026-12-30 2.2.4：公司列表操作列移除重复的「重新获取」按钮

### 现象
- 公司列表操作列有「重新获取」按钮，点击后打开详尽信息弹窗；弹窗内已有「重新获取详尽信息」按钮，功能重复。

### 方案与改动
- `app/templates/admin/companies.html`：管理端与客户端操作列均移除 `refetch` 按钮，只保留「详尽信息」；点击进入详尽信息弹窗后再使用弹窗内的「重新获取详尽信息」，并清理了操作列对应的 `refetch` 事件分支。
- `app/config.py`：版本号 2.2.3 → 2.2.4。

### 验证
- 本地 `release_check.py` 全项通过；模板中操作列已无「重新获取」按钮，弹窗内按钮保留。

---

## 2026-12-30 2.2.3：详尽信息三类人员按 A/B/C 排序（法人 A 证第一）

### 现象
- 详尽信息中三类人员按平台返回顺序排列，A / B / C 类别混在一起，法人 A 证没有固定排在最前。

### 方案与改动
- `app/services/detail.py`：新增 `_three_type_sort_key()`，读取 `company_persons` 后在 `get_detail()` 中统一排序：法定代表人第一（A 证），其次 A 类、B 类、C 类（含 C1/C2/C3），其他类别最后；同组保持平台原有序号。详尽信息弹窗、完整信息页与详尽信息 Excel 分表导出均复用 `get_detail()`，排序一致。
- `tests/test_core.py`：新增三类人员排序断言（法人甲 A → A人员 → B人员 → C人员）。
- `app/config.py`：版本号 2.2.2 → 2.2.3。

### 验证
- 本地 `release_check.py` 全项通过。
- 部署后验证线上详情接口三类人员顺序符合「法人 A → A → B → C」。

---

## 2026-12-30 2.2.2：人员证书到期预警中心修复（姓名列空白 / 同步后旧证书残留）

### 现象
- 「人员证书到期预警中心」列表中姓名列为空，但详情数据里人员姓名都存在。
- 平台上的持证人员证书延期/更新后，在系统里对公司做「查询选中（刷新）」同步，人员证书预警里仍保留旧证书记录。

### 原因
- `app/services/ops.py::person_alerts()` 从 `company_persons` 查询返回的姓名字段是 `name`，而页面模板、列设置、人员预警导出与整系统导出均读取 `personname`，导致姓名列为空。
- 普通批量刷新 `jobs._run_refresh()` 只更新公司摘要字段（安许、资质等），不会更新 `company_persons`；自动补全队列默认按 `detail_auto.stale_days=30` 判断，刚获取过详情的公司在证书更新后再次刷新也不会重新获取人员证书，旧证书记录因此残留。只有手动「重新获取详尽信息」才会在成功时全量替换 `company_persons`。

### 方案与改动
- `app/services/ops.py`：`person_alerts()` 输出补充 `personname = name`，页面、列显示、导出与系统导出表格的姓名列恢复正常。
- `app/services/detail_auto.py`：`maybe_queue_after_refresh(cid, status, force=False)` 新增 `force`；强制模式跳过 `stale_days` 与每日上限，使用理由「刷新后同步人员证书」，仍然尊重公司异常状态与去重。
- `app/services/jobs.py`：刷新任务对手动「查询选中」与 VIP 每日更新启用人员证书同步；选中小批量（≤10 家且当前无详情任务运行）时在同一次刷新任务内直接获取详尽信息，成功即替换清理旧人员证书；大批量或详情失败时强制加入后台自动补全队列重试。刷新任务明细会标注「人员证书已同步」或重试提示。
- `app/main.py`：刷新接口对手动选中/VIP 范围写入 `sync_detail` 参数。
- `app/services/scheduler.py`：VIP 每日更新任务写入 `sync_detail=True`，每天同步 VIP 人员证书。
- `tests/test_core.py`：补充 `personname` 断言与强制入队/非强制不入队测试。
- `app/config.py`：版本号 2.2.0 → 2.2.2。

### 验证
- 本地 `release_check.py` 全项通过（Python 编译、模板解析、JS 语法、5 项核心单元测试 OK）。
- 部署后验证 `/api/admin/person-alerts?status=all` 返回的 `personname` 非空；刷新选中公司时任务明细应显示「人员证书已同步」。

---

## 2026-12-30 2.2.1：安卓客户端登录修复（原生登录写 Cookie / 反代 HTTPS 支持 / 规范服务器地址）

### 现象
- 用户安装 2.2.0 APK 后，通过反向代理地址 `https://guanli.rzdbaba.cc.cd:2000/` 登录，账号密码正确但显示 `unauthorized`。
- 排查：手机 Edge 浏览器通过同一反代登录成功；服务器登录审计没有收到来自 App UA（`QiaoanAndroid/2.2`）的 `/api/login` 请求；直接探测反代 `/login` 与 `/api/login` 正常返回登录页和应用错误信息，说明反代链路本身可达，问题集中在 WebView 登录/cookie 处理与地址输入。

### 方案与改动
- `android/app/src/main/java/com/qiaoan/manager/MainActivity.java`
  - 登录页注入原生登录桥：`onPageFinished` 在 `/login` 页面替换表单监听，提交时调用 `QiaoanAndroid.login(username, password)`；App 侧用 `HttpURLConnection` 原生 POST `/api/login`（携带 UA、JSON 请求体），读取响应头 `Set-Cookie`，在 UI 线程调用 `CookieManager.setCookie` + `flush`，再加载服务端返回的 `redirect` 地址（无则 `/`）。登录失败时把服务端消息或 HTTP 状态/异常回显到登录页错误区，方便定位反代或证书问题。
  - 新增 `onReceivedHttpAuthRequest` 弹窗，支持反代额外配置的 HTTP Basic Auth。
  - `onPageFinished` / `onDestroy` 调用 `CookieManager.flush()` 持久化登录态。
  - 服务器地址规范：未带协议时，内网/本机地址默认补 `http://`，公网域名默认补 `https://`；粘贴完整 `/login` 等路径时自动归一化为 `scheme://host:port`，去掉末尾斜杠。
  - UA 更新为 `QiaoanAndroid/2.2.1`；版本号 `versionCode 2 / versionName 2.2.1`。
- 同步更新 `android/README.md`。

### 验证
- 推送 GitHub（commit `deb7a17`）后 GitHub Actions `Build Android APK` 全部步骤成功（run `52694863805`），Artifact `qiaoan-android-debug` 下载到项目目录 `qiaoan-android-debug.apk`：23,357 bytes，调试签名完整（APK Sig Block 存在），dex 已确认包含 `QiaoanAndroid`、`/api/login`、`qa_session` 原生登录逻辑；SHA256 `4E98220E35F21BE5FA2B556AB28FD09395A2B6FA3C0C5C31281C8A33B3C54185`。
- 代码侧保留原生登录回显：若反代返回 401/证书错误/未透传 Set-Cookie，登录页会直接显示具体原因，便于后续定位。

---

## 2026-12-30 2.2.0：运营增强 13 项（人员证书预警 / 处置闭环 / 附件归档 / 异步导出 / 失败重试 / 全局搜索 / 移动端 / 安卓客户端 / 路由与迁移版本化）

### 背景

系统已稳定运行 2.1.0，进入 2.x 功能完善阶段。围绕「预警—处置—归档—复盘」闭环、批量操作体验、长期运维与多端访问，一次性落地 13 项需求：
VIP 人员证书到期预警中心、公司数据变更提醒、预警处置闭环、客户分组与负责人、附件归档、公司政务网/三类延期账号记录、异常名单处置增强、全系统导出异步化、查询失败一键重试、全局统一搜索、移动端响应式、安卓客户端、代码结构与数据库迁移版本化。

### 方案与改动

1. **VIP 组加入「人员证书到期预警中心」**
   - 新服务 `app/services/ops.py::person_alerts()`：从 `company_persons` 扫描各公司注册人员、三类人员、特种工人、技术工人、职称人员中带有效期的证书，计算剩余天数与状态（已过期 / 30天内到期 / 90天内到期 / 180天内到期 / 正常），统计 VIP 已过期与 VIP 180 天内预警数量。
   - 新页面 `/admin/person-alerts`（管理端与客户端只读均可用，`app/templates/admin/person_alerts.html`）：顶部预警统计卡可点击筛选，支持按人员类别、仅 VIP、关键词筛选，支持各角色独立显示列设置与 Excel 导出（仅管理端）。
   - 管理端仪表盘 VIP 卡片增加「VIP 客户组人员证书到期提醒」表格（最紧急前 30 条），并新增 VIP 人员证书已过期 / 180 天内到期统计入口。
   - 全局导航「人员证书预警」入口。

2. **公司数据变更提醒**
   - 新增 `company_changes` 表；`ops.record_changes()` 在四库批量查询写回、详尽信息获取写回、人工编辑三条路径自动比对公司名称、法人、电话、安许状态/证号/有效期、资质状态/编号/有效期、人员是否充足、资质项数、异常项数、地址、城市、注册资本、客户分组、负责人、备注等字段，仅记录真正变化的值（旧值/新值/来源/操作人/时间）。
   - 公司「详尽信息」弹窗新增「公司数据变更记录」表；仪表盘新增「最近公司数据变更」卡片；提供 `GET /api/admin/changes`。
   - 整个系统导出新增「公司变更记录」工作表。

3. **预警处置闭环**
   - 新增 `alert_actions` 表（每公司一条：状态、负责人、处置说明、下次提醒日期、更新时间、更新人）与 `POST /api/admin/alert-actions/{cid}`。
   - 到期预警页面新增处置状态/操作列与「预警处置」弹窗，支持状态（待处理 / 已联系客户 / 处理中 / 已处理 / 忽略）与按处置状态筛选；API 返回公司级预警信号（安许已过期、资质已过期、无安许、无资质、注册人员不足）。
   - 到期预警页面新增上述五类筛选统计卡：安许已过期、资质已过期、无安许、无资质、注册人员不足，点击即筛选下方列表。
   - 整个系统导出新增「预警处置」工作表。

4. **客户分组与负责人**
   - `companies` 表通过版本化迁移新增 `group_name`、`owner` 字段；加入 `fields` 列定义（公司列表显示列可勾选），列表接口支持 `group_name`/`owner` 筛选与关键词搜索；公司编辑弹窗可维护；全局搜索结果显示分组/负责人。
   - 公司列表工具栏新增「客户分组」「负责人」筛选框。

5. **附件归档**
   - 新增 `attachments` 表与 `data/attachments/<公司ID>/` 附件目录；支持按类型（证书扫描件、申诉材料、截图、沟通记录、合同/委托、其他）上传、备注、列表、下载、删除；单个文件上限 30MB。
   - 管理端公司详尽信息弹窗新增「附件归档」区（多文件上传、下载、删除），接口均为管理端权限。
   - **备份包 `create_backup()` 自动把 `attachments/` 目录整体打入 zip；`import_backup()` 可安全恢复 `attachments/` 下的文件**，因此下载/异地保存完整备份 zip 时附件也一并备份，避免附件只留在服务器单点。
   - 整个系统导出新增「附件清单」工作表。

6. **公司账号信息记录**
   - `companies` 表新增 `gov_account`、`gov_password`、`delay_account`、`delay_password`（公司政务网账号/密码、三类人员延期账号/密码），仅管理端编辑与弹窗可见。
   - 客户端 `/api/admin/companies` 响应中显式剔除上述敏感字段；`/api/admin/companies/{cid}/ops` 仅管理端可访问（客户端 403）。公司编辑与详情弹窗已接入。

7. **异常名单处置增强**
   - 版本化迁移为 `anomaly_hits` 新增 `resolution`（处置结论）、`handler`（处理人）、`handled_at`（处理日期）、`follow_note`（跟进备注）；`anomaly.ack_hits()` 支持写入这些字段。
   - 异常名单页面「标记已处理/修改处置」与「全部标记已处理」改为弹出处置表单（结论、处理人、日期、跟进备注）。
   - `anomaly.list_anomalies()` 查询返回处置字段；异常命中申诉清单导出 `export.anomaly_xlsx_bytes()` 增加「我司公司、处理状态、处置结论、处理人、处理日期、跟进备注」列；显示列设置新增处置信息列；整个系统导出的异常注册人员表同步带上处置字段。

8. **全系统导出异步化 + 缓存清理**
   - `jobs.py` 新增 `export` 任务类型 `_run_export()`：后台线程调用 `export.system_xlsx_bytes()`，输出到 `data/exports/qiaoan-system-export-<时间>.xlsx`，结果写入 job result。
   - 新接口：`POST /api/admin/export-all/jobs`（创建/复用导出任务）、`GET /api/admin/exports`（最近导出列表）、`GET /api/admin/exports/{filename}`（校验文件名后下载）。
   - 资料备份页面「后台生成整系统 Excel」按钮 + 任务进度轮询 + 最近导出文件下载列表；原同步接口保留兼容。
   - `cache_cleanup.cleanup()` 纳入 `data/exports/` 中超过保留天数的 `qiaoan-system-export-*.xlsx` 清理，并在结果中返回 `export_files` 数量。
   - 整系统导出新增工作表：预警处置、附件清单、公司变更记录、人员证书到期预警；异常注册人员表带处置信息。

9. **查询失败一键重试 + 失败原因分布**
   - 新接口 `GET /api/admin/jobs/{job_id}/failures`：统计失败项、按失败原因聚合分布、列出失败明细、判断是否可重试。
   - 新接口 `POST /api/admin/jobs/{job_id}/retry-failed`：对批量查询（refresh）、详尽信息（detail）、电话查询（phone）任务的失败项创建新任务（保留原参数；同类任务进行中返回 409 并给出活动任务 ID）。
   - 任务中心：有失败项的任务显示「失败 N」按钮，打开失败原因分布与明细弹窗，并支持「一键重试失败项」；任务明细状态映射补充 `ok/fail`。

10. **统一搜索入口**
    - 顶栏新增全局搜索框（管理端/客户端通用），支持按统一社会信用代码、公司名称、法人、电话、备注、分组、负责人搜索；下拉展示匹配公司（VIP/异常/负责人标签），点击后跳转 `/admin/companies?focus=<id>&q=<信用代码>`，列表高亮并滚动定位到该公司。
    - 新接口 `GET /api/global-search` 返回精简结果，不包含敏感账号字段。

11. **移动端响应式适配**
    - `app/static/app.css` 新增 900px / 560px 断点：顶栏自动换行、导航横向滚动、全局搜索自适应、页面/卡片间距缩小、统计卡两列、工具栏与输入框自适应、弹窗近全屏、表格保持横向滚动、日志与 toast 适配。
    - 未新增任何公开入口或免登录页面；权限与桌面端一致。

12. **安卓客户端（源码工程 + GitHub Actions 云端构建）**
    - 工程已并入仓库 `android/`（原主目录 `qiaoan-android/` 同步保留副本）：纯系统 WebView 封装，无第三方依赖；支持首次配置服务器地址（默认 `http://192.168.50.138:8692`，菜单可改）、保持网页登录 Cookie、文件选择上传附件、带 Cookie 调用系统下载器下载 Excel/zip/附件、返回键网页后退、刷新/修改服务器地址菜单。
    - 新增 `.github/workflows/android.yml`：`ubuntu-latest` + JDK 17 + Gradle 8.7 + Android SDK 34 构建 `assembleDebug`，上传 debug APK 为 Actions Artifact；支持 push 到 main（`android/**` 或工作流变更）与 `workflow_dispatch` 手动触发。
    - 由于本机仅有 JDK 21，未找到 Android SDK / Gradle，本次交付可直接用 Android Studio 打开构建的完整源码工程（`README.md` 写明构建命令与产物路径），未在本机产出 APK。

13. **代码结构拆分与迁移版本化**
    - 新增 `app/routes/features.py` 路由模块（人员证书预警、预警处置、公司 ops/附件、变更记录、异步导出、失败重试、全局搜索、人员证书预警页面），`main.py` 通过 `include_router` 接入；后续新模块继续放 `app/routes/`。
    - `db.py` 新增 `schema_migrations` 表与 `MIGRATIONS` 列表：v1 基线字段、v2 客户分组/负责人/账号字段、v3 异常命中处置字段；`_run_migrations()` 每条迁移只执行一次并记录版本；老库已有 vip 字段时只补记 v1 不重跑历史异常公司 UPDATE。
    - `config.VERSION` 升至 2.2.0。

### 涉及文件

- 新增：`app/services/ops.py`、`app/routes/__init__.py`、`app/routes/features.py`、`app/templates/admin/person_alerts.html`、`android/`（Android 源码工程）、`.github/workflows/android.yml`
- 修改：`app/db.py`、`app/fields.py`、`app/columns.py`、`app/config.py`、`app/main.py`、`app/services/companies.py`、`app/services/detail.py`、`app/services/anomaly.py`、`app/services/export.py`、`app/services/backup.py`、`app/services/cache_cleanup.py`、`app/services/jobs.py`、`app/templates/base.html`、`app/templates/admin/{dashboard,companies,alerts,anomalies,jobs,backup}.html`、`app/static/app.css`、`tests/test_core.py`、`CHANGELOG.md`

### 验证

- `python release_check.py` 全项通过：Python 编译、Jinja 模板解析、JS 语法检查、5 项核心单测（新增 test_05 覆盖迁移版本、人员证书预警、预警处置、变更记录、附件归档与备份包含附件、异步整系统导出、异常处置导出列）。
- 本机临时 uvicorn（独立临时 `QA_DATA_DIR`）冒烟通过：所有管理端页面 200；新增公司并编辑分组/负责人/账号；附件上传-下载-删除；预警处置保存与预警筛选字段；后台导出任务完成并下载 17 个工作表 xlsx；全局搜索定位；失败原因接口；客户端页面访问、`/admin` 跳公司列表、`/api/admin/companies` 不含政务网/延期账号密码、ops/导出/任务中心 403。
- 临时服务与临时数据已清理，未触碰真实数据库。
- 线上首次部署后深度验证发现 `/admin` 500：仪表盘模板用 `vip_persons.items` 被 Jinja 解析成字典方法而非 `items` 键，数据非空时下标访问报 `builtin_function_or_method object is not subscriptable`。已改为 `vip_persons['items']`，重新部署后线上复验 `/admin` 返回 200 且含人员证书预警入口；线上迁移版本 `[1, 2, 3]`，新表齐全，`/admin/companies`、`/admin/alerts`、`/admin/person-alerts`、`/admin/jobs`、`/admin/backup` 均 200，人员证书预警接口返回 200（含有效期人员 588 条），导出列表接口 200。
- 安卓工程并入 `android/` 并配置 GitHub Actions：首次构建因 `android-actions/setup-android@v3` 执行 `sdkmanager tools` 在 runner 新版本 cmdline-tools 下报 `Failed to find package 'tools'` 失败；改为直接使用 `ubuntu-latest` 预装 Android SDK 并执行 `sdkmanager --licenses` 后，工作流 `Build Android APK` 全部步骤成功（commit `97ec872`，run `52692773696`），产出 Artifact `qiaoan-android-debug`（`app-debug.apk`，16,721 bytes，调试签名，可直接安装），已下载到项目目录 `qiaoan-android-debug.apk`。

---

## 2026-12-30 2.1.0：长期运转加固（导出整个系统 / 自动回归检查 / 单机稳定性 / 部署验收）

### 背景

针对长期运转评估中的风险项做对应改进：外部平台依赖不处理；单机单进程做运维级加固；补齐发布前自动检查与核心回归测试；新增「整个系统 Excel 导出」；安全边界按用户意见不做针对性改造；源码版本管理由助手按工程惯例处理；运维监控能力增强以建议形式提出。

### 方案

1. **导出整个系统（管理端）**
   - `app/services/export.py` 新增 `system_xlsx_bytes()`，生成多工作表 Excel：
     - 导出说明、公司列表（全部字段含安许/资质到期时间与剩余天数）、异常公司、资质资格、注册人员、三类人员、特种工人、技术工人、职称人员、异常注册人员（含命中公司、VIP、处理状态）、任务记录、系统设置（token/密码/cookie 等敏感字段自动替换为 `***`）、备份记录。
   - `app/main.py` 新增 `GET /api/admin/export-all`（仅管理端，客户端 403），返回带时间戳文件名的 xlsx 并写审计日志。
   - `app/templates/admin/backup.html` 新增「导出整个系统（Excel 业务数据）」卡片与按钮，并说明该文件用于查看/分析/存档，完整恢复仍使用 zip 完整备份包。

2. **单机单进程稳定性加固**
   - `app/db.py` 新增 `quick_check()`（健康探活用）与 `maintenance()`：执行 `PRAGMA integrity_check`、`PRAGMA optimize`、`PRAGMA wal_checkpoint(TRUNCATE)`，返回完整性结果与主库/WAL 大小。
   - `app/services/scheduler.py` 每日自动执行一次数据库维护并记录到 `scheduler_runs`；新增调度器心跳 `status()`（启动时间、最近一次 tick 时间）。
   - `app/services/jobs.py` 新增 `shutdown_gracefully()`：服务停止时给运行中/排队任务发取消信号并最多等待 8 秒；未能结束的标记为已取消并说明可重新发起；自动补全任务未处理完的公司重新放回 `detail_queue`；线程结束后清理 `_THREADS` 引用。
   - `app/main.py` 的 lifespan 停机阶段调用 `shutdown_gracefully()`；`/healthz` 增加 `db_ok`、`scheduler_started`、`scheduler_last_tick`，数据库异常时返回 503，便于外部监控识别假活。
   - `docker-compose.yml` 增加 `init: true`（回收 Chromium 子进程）、`stop_grace_period: 20s`（配合优雅停机）、`logging` json-file 限制（单文件 10MB × 3）防止日志无限增长。
   - `deploy.py`：发布前自动执行 `release_check.py`，失败即中止；部署后轮询等待容器 `healthy` 且 `/healthz` 返回 `ok`（最多约 80 秒），不通过则打印最近容器日志并失败退出；不再在控制台打印服务器 `.env` 密码内容。

3. **发布前自动检查与核心回归测试**
   - 新增 `tests/test_core.py`（标准库 unittest，独立临时 `QA_DATA_DIR`）覆盖：数据库探活与维护、各模块显示列默认/隔离/校验、整个系统 Excel 导出（工作表、到期字段、敏感设置脱敏）、完整备份 zip 可读性。
   - 新增 `release_check.py`：Python 编译检查 + 全部 Jinja 模板解析 + 公共 JS 与模板内联 JS 语法检查（有 node 时） + 核心单元测试；可单独运行，也已接入 `deploy.py`。
   - `app/config.py` VERSION 2.0.1 → 2.1.0。

### 涉及文件

- `app/services/export.py`（新增 `system_xlsx_bytes`）
- `app/main.py`（`/api/admin/export-all`、healthz 增强、优雅停机）
- `app/db.py`（`quick_check`、`maintenance`）
- `app/services/scheduler.py`（每日数据库维护、调度心跳）
- `app/services/jobs.py`（`shutdown_gracefully`、线程引用清理）
- `app/templates/admin/backup.html`
- `docker-compose.yml`
- `deploy.py`、`release_check.py`（新增）、`tests/test_core.py`（新增）
- `app/config.py`、`CHANGELOG.md`

### 验证

- `python release_check.py` 全项通过：Python 编译、Jinja 解析、公共/内联 JS 语法、4 项 unittest 全部 OK。
- 本地临时服务验证：`/healthz` 返回 version 2.1.0 且包含 `db_ok`/`scheduler_started`；管理端 `GET /api/admin/export-all` 返回 200、xlsx 类型与带时间戳下载文件名；资料备份页出现导出入口；客户端访问该接口返回 403。

---

## 2026-12-30 2.0.1：全局列表居中、公司列表列宽自适应、导出强制含到期信息、各模块显示列自定义

### 现象与需求

1. 上一版只给公司列表 `#tbl` 加了居中样式，到期预警、异常人员名单、异常公司、任务中心、仪表盘、系统设置、资料备份等模块的列表仍左对齐。
2. 公司列表在默认 14 列等场景下出现列宽失衡：短列被撑宽、长文本列（公司名称/资质编号/备注/操作按钮）容易把表格撑得很宽或挤压其它列，需要列宽自适应。
3. 导出公司列表 / 到期预警清单时，导出列跟随自定义显示列；用户隐藏安许到期时间、资质到期时间等列后，导出文件会缺失到期信息，需要导出始终包含到期时间相关信息。
4. 显示列自定义此前只有公司列表支持，到期预警、异常人员名单、异常公司、任务中心都是固定表头，无法按用户需求增减列。

### 方案

1. **全局列表文字居中**
   - `app/static/app.css` 将公共 `.data` 表格的 `table.data th, table.data td` 的 `text-align` 从 `left` 改为 `center`，覆盖全站所有使用 `.data` 的列表及详情弹窗内表格（公司列表、到期预警、异常人员名单、异常公司、任务中心、仪表盘、系统设置、资料备份等）。
   - 删除 `companies.html` 中仅作用于公司列表的页面级居中样式，统一由全局 CSS 控制。

2. **公司列表列宽自适应**
   - 公司列表表格增加 `company-table` 类，单独设置 `table-layout: auto; width: 100%`。
   - `#tbl.company-table` 的表头/单元格允许自动换行（`white-space: normal; word-break: break-word; overflow-wrap: anywhere`），按列设置合理的最小宽度（名称/信用代码 150px、资质编号 120px、电话 115px 等），第一列复选框固定 34px，操作列限制在 150~240px 且按钮自动折行；列内 `.ellipsis` 不再强制单行溢出，改为完整换行展示。
   - `companies.html` 渲染表头/单元格时附带 `data-col="字段名"`，配合 CSS 按列类型分配宽度；该样式只作用于公司列表，不影响异常公司等其它也使用 `#tbl` 的页面。

3. **导出始终包含到期信息**
   - `/api/admin/companies/export` 在解析导出列（无论是前端传入 `columns` 还是取用户保存的显示列）后，强制补齐：`safety_valid_until`（安许到期时间）、`safety_days_left`（安许剩余天数）、`qual_valid_until`（资质到期时间）、`qual_days_left`（资质剩余天数），再去重追加到导出末尾。
   - 该接口同时承担公司列表导出、到期预警清单导出（`alarm=any`）以及 CSV/Excel 两种格式，因此这些导出均不再缺失到期时间信息。
   - 异常人员名单导出本身已固定包含「有效期至」，单公司详尽信息 Excel 概况/资质/人员分表已包含各到期/有效期字段，保持不变。

4. **各模块显示列自定义**
   - 新增 `app/columns.py` 统一定义各模块可选列、默认列与分组：
     - 到期预警：原 12 列 + 可选「安许状态」共 13 列；
     - 异常人员名单：9 列（姓名、注册类型、注册单位、注册专业、执业印章号、标注原因、有效期至、我司已售公司、命中状态；操作列固定显示）；
     - 异常公司：7 列（统一社会信用代码、公司名称、备注、纳入异常时间、异常说明、最近尝试时间、最近错误；勾选框与操作列固定）；
     - 任务中心：8 列（#、类型、标题、状态、进度、成功/失败、创建时间、开始/结束；操作列固定）。
   - `app/db.py` 的 `DEFAULT_SETTINGS.display` 新增对应配置键：`alerts_admin_columns`、`alerts_client_columns`、`anomalies_admin_columns`、`anomalies_client_columns`、`abnormal_admin_columns`、`jobs_admin_columns`；老数据库启动时通过 `_deep_merge` 自动补齐，无需迁移。
   - `/api/account/columns` 扩展支持 `module` 参数（缺省仍为 `companies`）：管理端与客户端分别保存到各自角色的配置键；`alerts`/`anomalies` 同时允许管理员和客户端自定义，`abnormal`/`jobs` 仅管理端可改，客户端调用返回 403；保存前按模块白名单校验并保持固定顺序，至少保留一列。
   - `app/static/app.js` 新增通用 `QA.openColumnSettings()` 弹窗，供到期预警、异常人员名单、异常公司、任务中心复用；支持分组勾选、全选/清空、保存后即时重绘当前列表。
   - `main.py` 页面路由把 `column_meta`（当前角色已选列 + 全部可选列）传给模板；四个模板改为动态渲染表头与行，工具栏新增「显示列设置」按钮，保存后页面即时生效，刷新后仍按账号角色持久化。
   - 系统设置保存 `display` 分区时同步校验各模块列配置，过滤非法字段并回退默认列。

### 涉及文件

- `app/columns.py`（新增）
- `app/db.py`
- `app/main.py`
- `app/static/app.css`
- `app/static/app.js`
- `app/templates/admin/companies.html`
- `app/templates/admin/alerts.html`
- `app/templates/admin/anomalies.html`
- `app/templates/admin/abnormal.html`
- `app/templates/admin/jobs.html`
- `app/config.py`（VERSION 2.0.0 → 2.0.1，用于刷新静态资源缓存）
- `CHANGELOG.md`

### 验证

- `py_compile app/columns.py app/db.py app/main.py app/services/export.py` 通过；Jinja 模板解析（companies/alerts/anomalies/abnormal/jobs）通过；`node --check app/static/app.js` 与模板内联脚本检查全部通过。
- 离线临时库验证：新配置键默认存在；`alerts` 客户端保存列只影响客户端、不影响管理端默认；非法字段被过滤、全非法时拒绝保存；保存后写入 SQLite 可正常读回。
- 本地临时服务（uvicorn，临时 `QA_DATA_DIR`）接口验证：
  - 管理端五个页面（公司列表/到期预警/异常人员名单/异常公司/任务中心）均返回 200，工具栏均含「显示列设置」按钮，除公司列表外均注入 `column_meta`；
  - 自定义公司显示列仅保留 `credit_code` 后，导出 CSV 表头仍包含「安许到期时间、安许剩余天数、资质到期时间、资质剩余天数」；
  - 管理员保存到期预警列 `["credit_code","note"]` 后，页面 `column_meta` 变为该两列；客户端到期预警仍保持默认 12 列，互不影响；
  - 客户端保存异常人员名单列成功；客户端尝试保存任务中心列返回 403。

---

## 2026-12-30 2.0：详尽信息后台自动补全（预取复用/会话复用）与公司列表文字居中

### 现象与需求

- 1.x 中「获取详细信息」需要单独发起并等待 13~25 秒/家；希望按 2.0 方案改进：普通公司刷新保持轻量，仅对「详情为空 / 详情过期」的公司在新录入或刷新后自动排队生成详细信息，并复用刷新阶段的会话/验证码和已抓到的详情页/资质数据，减少重复请求；每家详情只抓一次，之后查看秒开。
- 公司列表文字需要居中显示。

### 方案

1. **预取数据暂存（detail_prefetch）**
   - `hngcjs.HnFetcher.fetch()` 在原有摘要抓取（详情页、安许、资质）后，把详情页基本信息（含安许证书、考勤率）、资质原始行、当前会话 Cookie 与验证码令牌状态随记录返回为 `_prefetch`，并补了详情页考勤率解析与注册资本数值规范化，保证复用预取数据时基本信息字段与供应商解析结果一致。
   - `jobs._run_refresh()` 成功（ok/partial）后把 `_prefetch` 存入 `detail_prefetch` 表（`detail_auto.save_prefetch`）；单条超 2MB 不入库。
2. **后台自动补全队列（detail_queue）**
   - 新增 `app/services/detail_auto.py`：
     - `maybe_queue_after_refresh()`：仅对非异常、刷新成功，且详情为空或 `detail_fetched_at` 超过 `stale_days` 的公司入队；支持每天自动排队上限；同公司不重复入队。
     - `dispatch()`：调度器每 15 秒检查一次，在无同类详情任务运行时按批（默认 10 家）创建 `kind=detail` 任务，标题「自动补全详尽信息（N 家）」，管理端可在任务中心查看进度、暂停/取消。
     - `stats()`：设置页显示待制作队列、今日已自动排队、暂存预取数量。
     - 服务重启/同类任务冲突导致自动任务未执行时，把未处理公司放回队列，避免丢失补全机会。
   - 新增表 `detail_queue`、`detail_prefetch`（`db.py` 的 SCHEMA 中 `CREATE TABLE IF NOT EXISTS`，老库启动自动建表）。
   - `db.DEFAULT_SETTINGS` 新增 `detail_auto`：`enabled=True`、`stale_days=30`、`batch_size=10`、`daily_limit=0`；系统设置新增「详尽信息」标签页与保存校验；`/api/admin/settings` 支持该分区。
   - 缓存清理（`cache_cleanup.cleanup`）：清理超过 48 小时的 `detail_prefetch` 预取数据；设置页缓存统计补充预取条数。
3. **会话与重复请求复用（vendor/hnjz_company）**
   - `get_company(..., prefetched=...)` 接收预取数据并传给 `HnClient.get_company`：
     - 若带 `basic` 则直接使用刷新阶段解析的企业详情页基本信息，跳过重复的 `/company/enterpriseDetail` 请求；
     - 若带 `qual_rows` 且刷新时资质抓取成功，直接复用资质列表，跳过重复的 `/companyTab/compQualificationList` 请求；
     - 注入刷新阶段保存的 Cookie 与 `token_ready`；若验证码会话超出 20 分钟或服务端返回 3303，原客户端会自动重新过码，不影响正确性。
   - `detail.fetch_detail()` 抓取前读取 `detail_prefetch`（仅复用 24 小时内数据；Cookie/令牌超过 20 分钟剥离），落库成功后删除该公司的预取与队列项。
   - 当后台自动补全任务正在运行时，手动发起详情请求会被拦截并提示等待或由管理员到任务中心暂停/取消（单公司详情弹窗遇到自动任务时不再误轮询自动任务）。
4. **公司列表文字居中**
   - `companies.html` 增加 `#tbl th, #tbl td { text-align: center; }`，公司列表表头与表体文字全部居中（管理端/客户端共用）。
5. **版本号**
   - `config.VERSION` 由 `1.0.0` 升至 `2.0.0`。

### 涉及文件

- `app/services/detail_auto.py`（新增）
- `app/services/hngcjs.py`
- `app/services/detail.py`
- `app/services/jobs.py`
- `app/services/scheduler.py`
- `app/services/cache_cleanup.py`
- `app/db.py`
- `app/main.py`
- `app/vendor/hnjz_company/__init__.py`
- `app/vendor/hnjz_company/client.py`
- `app/templates/admin/settings.html`
- `app/templates/admin/companies.html`
- `app/config.py`
- `CHANGELOG.md`

### 验证

- `py_compile` 全部相关文件通过；Jinja 模板解析与 `node --check` 内联脚本检查通过。
- 离线临时库验证：
  - 新表 `detail_queue/detail_prefetch` 自动创建；
  - 详情为空、详情超过 45 天的公司入队成功；详情 5 天内、异常公司、重复入队均被拒绝；
  - `detail_prefetch` 存取正常；缓存清理删除超过 48 小时的预取数据；
  - `HnFetcher._parse_detail` 可正确解析考勤率「85%」「90%」。
- 部署到线上（`192.168.50.138:8692`，healthy，版本 2.0.0）后实测：
  - 单家刷新 `示例代码A` 6.0s，生成 `detail_prefetch`（30KB，26 条资质、2 个 Cookie、token_ready=true）；随后手动获取详情 9.9s 成功（注册 18、三类 13、特种 5），预取记录已自动清除，无 3303 重试日志；
  - 新公司 `示例代码B` 刷新 8.0s 后入队（原因「详情为空」），调度器自动创建任务 #74「自动补全详尽信息（1 家）」，6.7s 完成并落库，队列与预取均已清除；
  - 系统设置页出现「详尽信息」标签与队列统计；公司列表页面包含居中样式。

---

## 2026-12-30 详尽信息缓存清理、安许状态列、自定义显示列、批量获取详尽信息

### 需求与现象

1. **缓存清理**：详尽信息获取后会缓存过时的注册/三类/特种/技术/职称人员数据，需要提供定期清理过时缓存的选项。
2. **安许状态列**：公司列表缺少安许状态列。例如 `示例代码A` 应显示「无」，`示例代码C` 应显示「有效」；只展示网页原文，不按有效期推断或补全。
3. **自定义显示列**：公司列表需要提供自定义显示列选项（管理端与客户端只读列表都要可用）。
4. **批量获取详尽信息**：原「获取详尽信息」只允许单选，需要支持勾选多家公司批量制作。

### 方案

1. **缓存清理**
   - 新增 `app/services/cache_cleanup.py`：
     - 清理超过保留天数的 `company_details` / `company_persons` 详尽信息缓存，并清空对应公司的 `detail_fetched_at`；
     - 清理 `hn_cache.sqlite` 中超过保留天数的平台查询缓存；
     - 提供 `stats()` 缓存统计（详尽信息家数/人员条数/最早最新时间、平台缓存条数/大小）。
   - `db.DEFAULT_SETTINGS` 新增 `cache` 分区：`auto_clean`（默认开启）、`daily_time=03:30`、`keep_days=30`、`clean_detail`、`clean_platform`、`last_clean_at`、`last_clean_summary`。
   - 调度器每 15 秒检查一次，按 `daily_time` 每天定时执行清理并写入 `scheduler_runs`；后台清理只删除缓存，不删除公司记录和列表基本信息。
   - 系统设置新增「缓存清理」标签页：显示当前缓存统计、开关、执行时间、保留天数、清理范围，以及「保存缓存清理设置」「立即清理」按钮；管理端接口 `POST /api/admin/cache/cleanup`，保存校验 `keep_days` 1~3650、时间格式。
2. **安许状态列**
   - `fields.FIELD_DEFS` 将 `safety_status` 列名改为「安许状态」，并放到安许编号之后；默认管理端/客户端显示列都包含该列。
   - 一次性迁移：已保存的 `display.admin_columns` / `client_columns` 若缺少 `safety_status`，自动插入到 `safety_cert_no` 之后（`kv_store` 标记 `migration_safety_col_v1`，之后尊重用户自定义）。
   - `fields.safety_status_text()` 只取网页证书状态原文；网页证书状态为空且无安许证书（`fetch_status` 为 `ok/partial` 且 `safety_cert_no` 为空）时显示「无」，不按日期推断。`fields.decorate()`、详情弹窗、导出均走该显示值。
   - `hngcjs.fetch()` 与 `detail.fetch_detail()` 抓取后写入同样的「无」兜底；不做有效期推断。
   - 客户端的 `CLIENT_COLUMNS` 加入 `safety_status`。
3. **自定义显示列**
   - 新增 `display.client_columns`、`display.client_page_size` 默认设置；`GET /api/admin/companies` 按角色读取对应显示列。
   - 新增 `POST /api/account/columns`：管理端与客户端各自保存自己的显示列（及每页条数），互不影响，校验至少保留一列。
   - 公司列表工具栏「显示列设置」按钮对管理端和客户端都显示；弹窗标题/说明区分当前角色；客户端只读列表也支持勾选、全选本页。
4. **批量获取详尽信息**
   - 新增 `POST /api/admin/companies/detail-batch`（body: `{ids:[...]}`），与单公司接口共用 `_start_detail_job_for_ids()`：按所选公司创建 `kind=detail` 任务，item 为 `id:<cid>`，支持进度、暂停/继续/取消（管理端任务条）和失败项记录。
   - 公司列表勾选框对管理端与客户端都显示；工具栏按钮改为「获取详尽信息（批量）」。勾选 1 家时仍打开该公司的详情弹窗；勾选多家时创建批量任务。
   - 管理端沿用任务条展示批量进度；客户端不显示任务中心/任务条，仅在后台静默轮询自己发起的批量任务，完成后提示并刷新列表；若已有他人任务在跑，客户端只提示稍候，不暴露任务。
   - 任务日志/提示去掉「约 15~25 秒」之类的耗时估算文案。

### 涉及文件

- `app/services/cache_cleanup.py`（新增）
- `app/services/scheduler.py`
- `app/db.py`
- `app/fields.py`
- `app/services/hngcjs.py`
- `app/services/detail.py`
- `app/services/jobs.py`
- `app/main.py`
- `app/templates/admin/settings.html`
- `app/templates/admin/companies.html`
- `CHANGELOG.md`

### 验证

- `py_compile` 通过（main/db/fields/cache_cleanup/scheduler/detail/hngcjs/jobs）；
- Jinja 模板解析通过；`node --check` 检查 `companies.html` / `settings.html` 内联脚本通过；
- 离线临时库验证：新默认显示列含 `safety_status`；空状态无安许证书显示「无」、有效显示「有效」；缓存清理只删除超过保留天数的 1 家旧详尽信息与 1 条人员记录，保留新缓存；
- 已部署到线上（`192.168.50.138:8692`，容器 healthy）并验证：
  - 列表接口管理端/客户端列均包含 `safety_status`；`示例代码A` 显示「无」，`示例代码C` 显示「有效」；详情弹窗同值；
  - 系统设置页出现「缓存清理」标签、当前缓存统计与「立即清理」按钮，`POST /api/admin/cache/cleanup` 返回成功且未误删 22 家近期详尽信息；
  - 客户端 `POST /api/account/columns` 保存成功且不影响管理端显示列；
  - 批量接口实测 `POST /api/admin/companies/detail-batch` 勾选 2 家公司（任务 #67），约 30s 完成，成功 2 失败 0，两家详情均已更新落库。

---

## 2026-12-30 详尽信息制作耗时优化

### 现象

近期线上详尽信息任务实测耗时：河南则远约 16s、商丘窦葛约 23~27s、商丘邦兑约 20s；页面只有开始/结束两条日志，等待时间偏长。

### 原因

- 详尽信息一次需要依次请求企业详情页、过验证码、资质资格、证书办结档案、在建项目/业绩、注册人员（平台限制每页 10 条，31 人需 4 页）、职称/三类/特种/技术工人、信用等约 14~19 个接口；
- 客户端默认请求间隔为 1.0 秒，19 个请求仅节流等待就接近 19 秒，叠加接口响应后达到 20~27 秒。

### 优化与取舍

- 将详尽信息抓取默认请求间隔由 `1.0s` 调整为 `0.6s`（保留 `HN_REQUEST_INTERVAL` 环境变量覆盖能力，出现限流时可通过环境变量调回）。
- 实测验证：河南则远全流程 13.04s（由 16s 降到约 13s，约快 19%），无 warnings、无限流。
- 没有采用加大注册人员分页（实测 `registerPersonList` pageSize=20 会触发站点 429 限流并重试 4 次仍失败，保持平台稳定值 10）和并发抓取（避免并发请求触发平台风控、导致整次抓取失败）。

### 涉及文件

- `app/services/detail.py`

### 验证

- `py_compile` 通过；
- 平台实测 `HnClient(interval=0.6).get_company(河南则远)` 总耗时 13.04s、完成全部栏目无告警；
- 部署后容器健康检查通过。

---

## 2026-12-30 详尽信息：补齐注册/特种/技术/职称人员身份证号列

### 现象

查看 `示例代码D`（示例公司）的详尽信息时，所有人员都没有完整 18 位身份证号；其中注册人员、特种工人连脱敏身份证号也没有显示，疑似存在遗漏。

### 排查结论

- 重新检查四库平台该企业 14 个栏目接口的原始返回：
  - 三类人员 13 人：平台 `sfzh` 均为脱敏值（如 `410*************41`）；
  - 注册人员 31 人：平台 `idcard18` 均为脱敏值（如 `320************636`）；
  - 特种工人 5 人：平台 `sfzh` 均为脱敏值（如 `340*************08`）；
  - 职称人员 0 人、技术工人 0 人：平台接口返回为空，非解析遗漏；14 个栏目均无 warnings/失败；
  - 对整个原始返回递归扫描：不存在任何未脱敏的 18 位身份证号（脱敏字段共 98 处，全部为平台返回的 `*` 掩码），平台侧不提供完整号码，无法通过程序还原。
- 我司解析确实存在一处遗漏：`normalize_persons()` 原先只在三类人员映射 `id_card`，注册人员的 `idcard18`、特种工人的 `sfzh` 被 `_ID_KEYS` 过滤后没有进入详情表；技术工人/职称人员同样未映射身份证号；详情页 HTML 也只有三类人员表有「身份证号」列。

### 方案

- `detail.normalize_persons()`：
  - 新增 `_id_card_value()`，兼容 `idcard18/idcard/idCard/sfzh/zjhm/idNo/idno/idcard15`，统一去空白并大写；
  - 注册人员、特种工人、技术工人、职称人员均写入 `id_card`，并同步存入 `extra_json["身份证号"]`（与三类人员存储方式一致，不改表结构）；
  - 注册人员性别兼容 `sex` 字段，特种工人发证日期兼容 `fzsj` 字段。
- `detail.get_detail()`：所有人员类别统一从 `extra_json["身份证号"]` 取出 `id_card`，并在「其他/备注」文本中排除身份证号避免重复显示。
- `fields.PERSON_KINDS`：注册人员、特种工人、技术工人、职称人员导出列均新增「身份证号」列（详尽信息 Excel 与详情弹窗同步生效）。
- `detail/company_full.html`：注册人员、特种工人、技术工人、职称人员表格均新增「身份证号」列；页面增加说明「身份证号以平台返回为准，平台脱敏无法还原完整号码」。
- 线上存量 19 家详尽信息从已保存的 `data_json` 中回填脱敏身份证号，无需重新抓取平台。

### 涉及文件

- `app/services/detail.py`
- `app/fields.py`
- `app/templates/detail/company_full.html`

### 验证

- `detail.py`、`fields.py` 通过 `py_compile`，详情模板通过 Jinja 解析；
- 离线构造注册/特种人员记录验证：`idcard18`/`sfzh` 均正确进入 `id_card` 与 extra，原有 `certnum` 等其他字段不丢；
- 部署后对 `示例代码D` 存量数据执行回填，核对三类 13、注册 31、特种 5 人均展示脱敏身份证号；平台原始返回确认无完整号码。

---

## 2026-12-30 客户端：隐藏仪表盘/任务中心与进行中任务

### 现象

- 客户端顶部导航仍显示「仪表盘」「任务中心」；访问 `/admin` 会看到管理端仪表盘（含 VIP 提醒、进行中任务等）；
- 公司列表页会轮询 `/api/admin/jobs` 并把管理端正在运行的刷新/电话/详尽信息任务显示在顶部任务条，还可点进任务中心；
- `/admin/jobs` 页面及任务列表/详情接口对客户端只读账号也开放，客户端能看到正在进行的任务。

### 方案

- 页面导航 `base.html`：客户端导航移除「仪表盘」「任务中心」，只保留「公司列表 / 到期预警 / 异常人员名单」；
- 页面路由：
  - `/admin`（仪表盘）客户端访问直接重定向到 `/admin/companies`，客户端首页即公司列表；
  - `/admin/jobs`（任务中心）客户端访问直接重定向到 `/admin/companies`；
- 公司列表 `companies.html`：
  - 只读客户端不渲染顶部任务条 `#job-bar` 与「任务中心 →」按钮；
  - 页面初始化时客户端不调用 `checkActiveJob()`，不轮询全局任务列表；相关任务条 DOM 操作增加空值保护；
  - 客户端仍保留「获取/重新获取详尽信息」功能，弹窗内只轮询自己发起的详情任务进度。
- 任务接口权限：
  - `GET /api/admin/jobs` 改为仅管理端可访问；
  - `GET /api/admin/jobs/{job_id}` 客户端仅能访问自己发起的 `kind=detail` 任务，其它任务返回 403；
  - `POST /api/admin/companies/{cid}/detail` 遇到已有详情任务时，若为他人任务，对客户端不再返回 `active_job_id/job`，只提示稍后再试；自己发起的任务仍可继续轮询；
  - 任务暂停/继续/取消接口原本就仅管理端可用，保持不变。

### 涉及文件

- `app/templates/base.html`
- `app/main.py`
- `app/templates/admin/companies.html`

### 验证

- `app/main.py` 通过 `py_compile`；
- `base.html`、`companies.html` 通过 Jinja 模板解析与内联脚本 `node --check`；
- 逻辑核对：客户端登录后 `/`、`/admin`、`/admin/jobs` 均落到公司列表；客户端页面源码不再包含任务中心入口与任务条；`GET /api/admin/jobs` 返回 403，仅本账号详情任务可查询进度。

---

## 2026-12-30 到期预警：顶部预警方框点击筛选下方列表

### 现象

到期预警页顶部统计方框（预警范围内公司数、安许预警、资质预警、安许与资质同时预警、紧急、已过期）仅作统计展示，点击无反应；下方列表只能靠关键词搜索，无法按这些预警分类直接筛检。

### 方案

- 到期预警页把统计方框改为可点击筛选卡片，当前选中的卡片高亮，并在工具栏显示「当前筛选：xxx（N 家）」；
- 六个分类筛选规则：
  - 预警范围内公司数：全部预警公司；
  - 安许预警：`safety_alert.level >= 1`；
  - 资质预警：`qual_alert.level >= 1`；
  - 安许与资质同时预警：安许、资质均在预警范围；
  - 紧急（≤7天或已过期）：`max(safety_alert.level, qual_alert.level) >= 3`；
  - 已过期：`max(safety_alert.level, qual_alert.level) >= 4`；
- 统计数字始终基于接口返回的全部预警公司计算，点击分类只筛下方列表；再次点击已选中的分类可恢复显示全部；
- 关键词搜索重新加载后保持当前预警分类筛选。

### 涉及文件

- `app/templates/admin/alerts.html`

### 验证

- Jinja 模板解析通过，内联脚本通过 `node --check`；
- 逻辑核对：各分类计数与原统计口径一致；点击「安许预警」「已过期」等卡片后下方列表只显示对应公司，并显示当前筛选提示与家数。

---

## 2026-12-30 任务中心：运行中任务取消失效 / 取消滞后修复

### 现象

- 任务处于排队状态时点「取消」，随后任务仍照常开始运行；
- 运行中的批量查询、详尽信息、电话查询、异常名单同步任务点「取消」后，界面长时间仍显示运行中，必须等当前公司抓取/电话查询/长休息结束才停止，甚至看起来完全取消不了。

### 原因

- `_run_job()` 启动时把 `pause_requested=0, cancel_requested=0` 一起清零，排队阶段写入的 `cancel_requested=1` 会被覆盖；
- `cancel_job()` 只写标志，不更新界面可感知的状态/提示；
- 各任务只在「每家公司开始前」检查一次取消标志，真正耗时的抓取、详情请求、电话查询以及退避/长休息（可达数十秒到数分钟）内部没有取消检查；
- 抓取器/客户端内大量 `except Exception` 兜底捕获，普通异常形式的取消信号会被吞掉并记成普通失败。

### 方案

- 新增 `JobCancelled(BaseException)` 取消信号：不继承 `Exception`，可以穿透各模块的 `except Exception` 兜底，统一由 `_run_job()` 捕获并标记为 `cancelled`。
- `_run_job()` 启动时不再清空 `cancel_requested`；若排队阶段已被取消，进入任务后先检查标志并直接结束。
- `cancel_job()` 对未启动/无线程的任务立即标记取消；对运行中的任务写入「正在取消…」提示，并保留取消标志等待线程在 0.2 秒级内响应。
- `jobs._cancel_check(job_id)` 生成取消回调，传入各任务：
  - 批量刷新：`HnFetcher` 新增 `should_cancel`，`_gap()`、请求前、每次验证码/限流/网络重试等待改为可中断等待，最长 0.2 秒响应取消；
  - 详尽信息：`fetch_detail(..., should_cancel=...)` → `hnjz_company.get_company(..., should_cancel=...)`，客户端 `_throttle`、验证码、接口/页面重试等待均可中断；
  - 电话查询：`phone.lookup(..., should_cancel=...)` → `credit_phone.lookup` → `Engine.lookup` → `_query_source`/`Throttle.acquire`，节流等待、长休息、限流/解析退避等待均可中断；
  - 异常名单快速核对：`quick_search_by_company` 增加 `should_stop`，分页等待与 429 等待可立即停止并返回取消结果；全量同步沿用已有中断等待逻辑，取消后补充提示并写「任务已取消」日志；
  - 登录态检查：`check_login` 透传取消回调，节流等待可中断。
- 前端不需要额外改动：任务列表/详情仍按轮询刷新，取消后后端在 0.2 秒级内落为「已取消」，并清空当前处理项。

### 涉及文件

- `app/services/job_cancel.py`：新增 `JobCancelled` 取消信号。
- `app/services/jobs.py`：`cancel_job()`、`_run_job()`、`_finish_cancelled()`、`_cancel_check()`，以及刷新/详尽/电话/异常/登录态检查任务的取消回调透传。
- `app/services/hngcjs.py`：`HnFetcher` 支持 `should_cancel`、`_check_cancel()`、`_sleep()`，所有重试/间隔等待改为可中断。
- `app/services/detail.py`、`app/vendor/hnjz_company/__init__.py`、`app/vendor/hnjz_company/client.py`：详尽信息抓取透传取消回调，客户端等待可中断。
- `app/services/phone.py`、`app/vendor/credit_phone/__init__.py`、`app/vendor/credit_phone/engine.py`、`app/vendor/credit_phone/throttle.py`：电话查询透传取消回调，节流/退避等待可中断。
- `app/services/anomaly.py`：快速核对支持取消检查。

### 验证

- `py_compile` 全部改动文件通过；
- 离线测试：`HnFetcher._sleep(10)`、`HnClient._sleep(10)`、`Engine._sleep_cancelable(300)` 在取消回调触发后均约 0.20 秒抛出 `JobCancelled`；
- 模拟排队阶段已写 `cancel_requested=1` 的任务调用 `_run_job()`，任务直接标记 `cancelled`，未调用刷新逻辑；
- 生效后部署到服务器并核对容器健康状态。

---

## 2026-12-30 页面文案：去掉来源路径与工作逻辑类说明

### 现象

异常名单页标题下方显示「来源：hngcjs.hnjs.henan.gov.cn/site/sysCms/regPeersonError（平台每页固定 10 条，全量约 330+ 页，可断点续跑）」；设置页等位置也出现接口名、页码估算、429/3303、内部模块名等工作逻辑说明，面向业务使用显得杂乱。

### 方案

- 异常名单页：副标题改为「平台公示的异常注册人员名单，自动与我司已售公司比对并提示命中」；进度说明与开始确认框删去页数、间隔、预计耗时、断点续跑等技术描述，只保留「需要较长时间、可暂停/取消、下次从上次进度继续」。
- 设置页：异常名单标题去掉 `regPeersonError`；说明改为面向业务的同步周期/频率描述；分组标题改为「同步节奏」，去掉「每页固定 10 条」「按 336 页算」等表述；电话模块去掉「复用现成 credit_phone 模块」提示；OCR 说明去掉内部脚本细节。
- 任务中心：批量查询的 429/3303 技术提示改为普通业务提示「查询过于频繁可能被平台限制」。
- 异常公司页与公司列表页：去掉页面上的平台域名，只保留「四库平台 / 河南省四库一平台」的业务称谓。

### 涉及文件

- `app/templates/admin/anomalies.html`
- `app/templates/admin/settings.html`
- `app/templates/admin/jobs.html`
- `app/templates/admin/abnormal.html`
- `app/templates/admin/companies.html`

### 验证

- Jinja 模板解析通过；
- 全文检索确认页面中不再出现 `regPeersonError`、`平台每页固定`、`可断点续跑`、`hngcjs.hnjs.henan.gov.cn` 等来源路径/工作逻辑说明。

---

## 2026-12-30 公司列表：预警状态新增细分筛选

### 现象

公司列表「预警状态」下拉目前只有「有预警 / 安许到期预警 / 资质到期预警 / 紧急 / 已过期」，无法直接筛出「资质已过期」「安许已过期」「无资质」「无安许」「注册人员不足」等常见核查场景。

### 方案

- 前端 `#f-alarm` 下拉新增选项：
  - `qual_expired` 资质已过期
  - `safety_expired` 安许已过期
  - `no_qual` 无资质
  - `no_safety` 无安许
  - `insufficient` 注册人员不足
- 后端 `companies.filter_rows()` 对应增加筛选条件：
  - 资质已过期：`qual_alert.level == 4` 或资质状态包含「已过期」；
  - 安许已过期：`safety_alert.level == 4` 或安许证书状态包含「已过期」；
  - 无资质：资质证书编号为空且资质项数为 0，并排除「待首次查询」「查询失败」等未取得可信结果的记录；
  - 无安许：安许编号与安许有效期均为空，并排除未取得可信结果的记录；
  - 注册人员不足：`personnel_sufficient == '不足'`、资质状态含「注册人员不足」或异常标注数 > 0；
  - 保留原有 `any/alert/safety/qual/urgent/expired` 语义不变，页面 URL `?alarm=...` 可直接带入新值。

### 涉及文件

- `app/templates/admin/companies.html`：预警状态下拉新增 5 个选项。
- `app/services/companies.py`：`filter_rows()` 新增 5 种预警状态过滤逻辑。

### 验证

- `py_compile` + Jinja 模板解析通过；
- 用构造数据验证筛选结果：`safety_expired → [1]`、`qual_expired → [2]`、`no_qual → [3]`、`no_safety → [2,4]`、`insufficient → [4]`，待首次查询的空数据不会误入「无资质/无安许」；
- 生效后部署到服务器并核对容器健康状态。

---

## 2026-12-30 公司列表：每页显示条数（10~500）改完自动恢复 50

### 现象

在「显示列设置」里把「每页显示条数（10 ~ 500）」改成任意数字（如 100、300）并保存后，列表仍按 50 条显示，刷新页面也恢复 50。

### 原因

- 保存接口 `/api/admin/settings/display` 本身已把 `admin_page_size` 正确写入设置；但公司列表前端 `S.ps`（每页条数）只认 `localStorage` 或默认 `'50'`，且只接受 `50/100/200/all` 四种值。
- 每次请求列表都显式带上 `page_size=S.ps`（通常是 50），覆盖了服务端保存的 `admin_page_size`；「显示列设置」保存后也没有更新 `S.ps`、`localStorage` 和顶部「每页显示」下拉框，所以输入框再打开仍是旧值、列表又回到 50。

### 方案

- 新增 `normalizePs()`：支持 `10~500` 的整数和 `all/全部`。
- 新增 `syncPsSelect()`：顶部「每页显示」下拉框遇到非预设值（如 300）时自动补一个同名选项并选中，不再被截回 50。
- 页面首次加载若 `localStorage` 没有记录，不强行发 50，而是让后端按保存的 `admin_page_size` 返回，并同步回下拉框。
- 「显示列设置」保存时校验 10~500 的整数；保存成功后同步更新 `S.pageSize`、`S.ps`、`localStorage` 和下拉框，再刷新第 1 页。

### 涉及文件

- `app/templates/admin/companies.html`：`normalizePs()`、`syncPsSelect()`、初始化/URL 参数/加载后同步/下拉框 onchange/显示列设置保存逻辑。

### 验证

- Jinja 模板解析通过；
- 页面内联脚本通过 `node --check` 语法校验；
- 逻辑核对：保存 300 后请求带 `page_size=300`，下拉框自动出现并选中 300；刷新后从 `localStorage=300` 恢复；清空本地记录时由后端 `admin_page_size` 决定并回显。

---

## 2026-12-30 任务详情：新日志刷新导致明细滚动条重置

### 现象

任务详情弹窗每 1.5 秒轮询刷新一次，只要产生新日志（或进度变化），用户拖动的「明细」表格滚动条就会跳回顶部，无法边看后面的明细边等任务继续跑；日志区也每次被强制拉到底部。

### 原因

`app/templates/admin/jobs.html` 的 `renderJobModal()` 每次轮询都用整段 HTML 覆盖 `m.body.innerHTML`，浏览器会重建弹窗内所有节点，`.table-wrap` 的 `scrollTop`、弹窗 `mbody` 的滚动位置以及日志滚动位置自然全部丢失。

### 方案

- 首次打开任务详情时只建一次骨架（进度、基本信息、参数、明细、日志容器），后续轮询不再整体替换 `m.body.innerHTML`。
- 各区域按内容缓存比对，只在内容变化时更新：
  - 进度/基本信息/参数：变化才更新；
  - 明细：重绘 `.table-wrap` 前记录 `scrollTop/scrollLeft`，更新后恢复，用户拖动到哪里就停在哪里；
  - 日志：更新文本前判断用户是否位于底部（距底部 ≤ 8px）：位于底部则自动跟随最新日志；用户向上翻看旧日志时保持原滚动位置，不再拉回底部。

### 涉及文件

- `app/templates/admin/jobs.html`：重写 `renderJobModal()` 为骨架 + 增量更新，并保留明细与日志滚动状态。

### 验证

- Jinja 模板解析通过；
- 提取页面内联脚本用 `node --check` 校验通过；
- 逻辑检查：轮询内容未变时不动 DOM；有新明细时恢复表格滚动位置；日志位于底部时跟随、向上翻看时保持位置。

---

## 2026-12-30 电话模块：空结果缓存提供关闭选项

### 现象

「无电话号码公司获取」任务连续多家返回「未查到电话」。排查日志与缓存发现：这些公司此前查询时写入过 `phones=[]` 的空结果缓存（设置里缓存有效期 30 天），后续任务 `refresh=false` 会直接命中空缓存，不再访问企查查/天眼查；清除登录态也不会清除缓存。

### 方案

- 设置里新增开关 `cache_empty_enabled`（管理端位置：电话查询模块 → 「缓存『未查到电话』的空结果」），默认开启，保持原有行为。
- 关闭开关后：
  - **不写**：`Engine._cache_put()` 不再写入无电话/未查到的空结果；
  - **不读**：`Engine.lookup()` 遇到旧的 `phones=[]` 缓存直接视为未命中，强制重新访问网站，避免 30 天旧空缓存继续挡路；
  - 有电话的成功缓存不受影响，仍按 `ttl_success_days` 生效。
- `ttl_empty_days <= 0` 也等价于关闭空结果缓存，兼容直接填 0 的用法。
- 配置通过 `build_module_config()` 写入 `credit_phone_config.json` 的 `cache.empty_enabled`，沿用已有配置内容热更新机制，无需重启服务。

### 涉及文件

- `app/db.py`：电话默认设置新增 `cache_empty_enabled: True`。
- `app/services/phone.py`：生成模块配置时输出 `cache.empty_enabled`。
- `app/vendor/credit_phone/config.py`：默认配置新增 `cache.empty_enabled: True`。
- `app/vendor/credit_phone/engine.py`：新增 `_empty_cache_enabled()`；`lookup()` 忽略旧空缓存、`_cache_put()` 跳过写入空结果。
- `app/templates/admin/settings.html`：电话设置页新增开关与说明，ttl 输入框标注仅开关开启时生效。
- `README.md`：电话查询功能说明补充空结果缓存开关。

### 验证

- Python 语法编译 + Jinja 模板解析通过。
- 离线单元测试通过：
  - 开关开启：空结果写入缓存，下次查询命中缓存且不访问数据源；
  - 开关关闭：新空结果不写入；手动注入的旧空缓存不命中，`lookup()` 会重新调用数据源并取到电话；
  - `ttl_empty_days=0` 等价关闭；
  - 关闭空缓存时，带电话的成功缓存仍正常命中。

---

## 2026-12-30 电话模块：登录二维码裁切放大

### 现象

企查查 / 天眼查在无头浏览器扫码登录时，旧实现直接保存整页截图（约 `1416×808`），登录页里的二维码本身只有约 `180×180` 像素；管理端设置页再把整页图缩到 240px 宽展示，二维码实际只剩约 30~40px，手机几乎无法识别。

### 方案对比与选择

1. **只调大前端 `<img>` 宽度**：无效。整页截图同比例放大后二维码仍被页面背景占满，且大图加载慢。
2. **按网页 DOM 选择器截取二维码元素**：企查查 / 天眼查登录页可能改版，且二维码可能位于特定容器或后续改版为其他标签，选择器维护成本高。
3. **（采用）OpenCV 自动识别截图中的二维码并裁剪放大**：
   - 仍然先截整页，兼容无头浏览器和跨域登录页；
   - 用 `cv2.QRCodeDetector().detect()` 自动定位二维码四个定位点，不依赖网页 DOM；
   - 裁掉页面背景后灰度化，使用 Otsu 自动二值化，再最近邻放大到 `600×600`；
   - 四周加 `48px` 纯白静区（二维码扫码需要留白）；
   - 识别失败时自动退回整页截图，不影响旧流程。

之所以选 OpenCV：项目依赖 `ddddocr` 已间接安装 `opencv-python-headless` 和 `numpy`，不新增容器体积；同时比维护两套站点 DOM 选择器更稳。

### 代码改动

- `app/vendor/credit_phone/auth.py`
  - 新增 `_crop_qr_image(src, dst, size=600, quiet=48)`：自动识别、裁切、Otsu 二值化、放大、加白边、编码写 PNG。
  - `login()` 的 `qr_mode` 循环改为：`get_screenshot(raw)` → `_crop_qr_image(raw, tmp)` 成功则原子替换为 `qr_path`，失败则把整页图替换为 `qr_path`，并清理 `.raw.png` 临时文件。
- `app/static/app.css`
  - 二维码展示宽度从 `240px` 提到 `280px`（`max-width: 85vw` 兼容手机），底色改为纯白，避免灰底影响扫码。
- `app/templates/admin/settings.html`
  - 扫码说明改为「自动识别并裁切放大纯二维码（600×600）」。
- `app/services/phone.py` 等处无需改动：API 返回的仍是 `<source>_login.png`，前端轮询逻辑不变。

### 验证

- 在本机用无头 Edge 分别打开企查查、天眼查登录页，保存整页截图作为样本；
- 调用 `_crop_qr_image()` 后输出均为 `600×600`；
- 用 `cv2.QRCodeDetector().detectAndDecode()` 对新图再次解码成功（企查查、天眼查均可解出原始登录 URL），人工查看为清晰的黑白二维码大图。

---

## 2026-12-30 电话模块：取消每日上限后仍提示达到上限

### 现象

管理端把「企查查 / 天眼查 每日上限」改为 `0`（不限）并保存后，继续电话任务仍报：

```
[qcc] 今日请求次数已达上限 300，明天自动恢复
[tyc] 今日请求次数已达上限 220，明天自动恢复
```

### 根因（两层）

1. **配置热更新判断写错**：`app/services/phone.py` 的 `get_module()` 里写的是
   `credit_phone.get_engine().cfg.config_path != cfg_path` 才重建引擎。
   但配置文件路径每次都是同一个 `data/credit_phone_config.json`，虽然文件内容已重写，这个比较永远为假；
   已加载的旧引擎一直沿用 `daily_limit=300/220`，`credit_phone_config.json` 改了也没人重新读取。
2. **运行中的电话任务缓存了旧设置**：`app/services/jobs.py` 的 `_run_phone()` 在任务开始时
   `settings = db.get_settings()` 只读一次，之后每家都把这个旧的 `settings` 传给 `phone.lookup()`；
   用户中途改上限后，任务内仍按旧配置生成模块配置（即使上面第 1 点修好也会被旧 settings 覆盖）。

### 方案取舍

- 不选择重新调用 `credit_phone.configure()`：它会关闭当前浏览器会话并重建引擎，可能打断正在执行的查询。
- 新增 `credit_phone.reload_config()`：只重新读取配置文件，替换 `engine.cfg` 与 `engine.throttle.cfg`，保留浏览器会话、缓存和已登录 Cookie；正在执行的单条查询仍用旧配置跑完，下一条立即按新配置执行。
- `phone.get_module()` 改为比较**配置内容**（JSON 字符串）而非路径；内容变化时调用 `reload_config()`。
- `_run_phone()` 不再在任务开始时缓存 `settings`，每次调用 `phone.lookup()` 时由 `get_module()` 读取数据库最新设置，保证运行中/暂停后继续的任务都生效。

### 代码改动

- `app/vendor/credit_phone/__init__.py`
  - 新增并导出 `reload_config(config_path=None)`：加载新配置，持引擎锁替换 `cfg` 与 `throttle.cfg`。
- `app/services/phone.py`
  - 新增 `_CFG_TEXT` 缓存上次写入的配置文本；`get_module()` 在内容变化时调用 `reload_config()`；`close_module()` 重置 `_CFG_TEXT`。
  - `write_config_file()` 增加父目录创建，避免首次数据目录不存在时报错。
- `app/services/jobs.py`
  - `_run_phone()` 删除一次性 `settings` 变量，`phone.lookup()` 不再传 `settings=settings`。

### 验证

- 构造临时 `state.json`，伪造企查查当天已请求 300 次：
  - 配置 `daily_limit=300` 时 `throttle.acquire('qcc')` 抛 `DailyLimitExceeded`；
  - 调用 `credit_phone.reload_config()` 将配置改为 `daily_limit=0` 后，同一引擎、同一节流器 `acquire('qcc')` 正常通过。
- 用 `app.services.phone.get_module()` 依次传入 `qcc_daily_limit=300`、`0`：第二次调用后 `get_engine()` 仍是同一个引擎对象，但 `throttle._limits('qcc')['daily_limit']` 已变为 0（企查查、天眼查都验证）。
- 注意：`0` 只是取消**软件自己设置的每日请求上限**，并不绕过平台风控；最小间隔、长休息、风控冷却仍按设置生效。

---

## 2026-12-30 电话模块：企查查 / 天眼查分别「清除登录」

### 需求与设计

管理端「系统设置 → 电话模块 → 登录态与扫码登录」增加两个独立按钮，只清一个平台登录态，不能影响另一个平台。

流程设计（顺序很重要）：

1. 先关闭专用浏览器会话。因为 Chromium 退出/运行时可能把内存 Cookie 写回磁盘，必须先关闭再删库，否则删了又被写回。
2. 用 `sqlite3` 直接删除 `browser_profile` 中该域名的 Cookie：
   - 企查查只删 `host_key = 'qcc.com' OR host_key LIKE '%.qcc.com'`；
   - 天眼查只删 `.tianyancha.com` 相关行；另一个平台的行保留。
   - 兼容 `Default/Cookies`、`Default/Network/Cookies`、`Network/Cookies` 三种 Chromium 路径。
3. 清理 `auth_cookies.json` 中该平台的旧 Cookie，防止下次启动又被注入。
4. 写 `auth_status.json` 标记 `valid=False`、消息「已手动清除登录，请重新扫码登录」，不触发 webhook。
5. 清掉内存中该源的熔断冷却计数，删除旧登录二维码，更新页面登录进度为 `cleared`。

### 代码改动

- `app/vendor/credit_phone/auth.py`：新增 `clear_profile_cookies(cfg, source)`。
- `app/vendor/credit_phone/notify.py`：新增 `mark_cleared(cfg, source)`。
- `app/vendor/credit_phone/engine.py`：新增 `Engine.clear_login(source)`。
- `app/vendor/credit_phone/__init__.py`：导出 `clear_login(source)`。
- `app/services/phone.py`：新增 `clear_login(source)` 服务封装（清二维码、改登录进度）。
- `app/main.py`：新增管理端接口 `POST /api/admin/phone/clear-login`，记录审计日志 `phone_clear_login`。
- `app/templates/admin/settings.html`：工具栏新增「清除登录 · 企查查 / 天眼查」，状态行对应平台旁也有小按钮；点击走 `QA.confirmBox` 二次确认，成功后刷新登录状态。

### 验证

- 离线单测：临时 Cookies SQLite 同时含 `.qcc.com`、`www.qcc.com`、`.tianyancha.com`、`www.tianyancha.com`：
  - 清 qcc 后 qcc 2 行消失、tyc 2 行保留；
  - `auth_cookies.json` 仅删 qcc；`auth_status` qcc=False、tyc 保持 True；
  - 再清 tyc 后 Cookie 归零。
- 线上部署后检查：容器健康、路由存在、页面包含按钮、清除接口未登录返回 401；服务器企查查 / 天眼查 Cookie 均未被误删（没有在线上实际点击清除，避免把正在使用的登录态登出）。

---

## 2026-12-29 电话模块：双源负载均衡与速度优化

### 背景与思路

原来固定「先企查查，失败/无结果再天眼查」，当天眼查或企查查其中一个慢/被限流时整批任务都被拖住。改为双源负载均衡：

- **轮询主源**：按公司轮流把 qcc / tyc 作为第一查询源（`_rr_index`），主源查到电话立即停止，不再串行查两家；
- **失败快速切换**：双源都可用时 `fast_fail=True`，主源失败不再做 30~600 秒退避重试（`max_retries=0`），立刻切到另一家兜底；
- **坏源指数冷却熔断**：某源连续失败按 `fail_cooldown * 2^(n-1)` 冷却，封顶 `max_cooldown`；登录失效用 `login_cooldown`；冷却中的源被 `_order_pending()` 跳过，只有另一个也不可用时才回退尝试；
- **企查查掩码电话兜底**：企查查非 VIP 页面把手机号显示成 `131 更多 3` 时，若页面正文出现形如 `1[3-9]xxxxxxxxx@xxx.com` 的企业邮箱，用邮箱本地部 11 位手机号兜底（仅在已检测到电话被掩码且未抓到号码时启用，避免误抓普通邮箱/QQ 号）；
- **容器重建后 Chromium 锁清理**：挂载卷遗留的 `SingletonLock` 指向旧 hostname/PID 时，Chromium 会直接退出导致 `BrowserConnectError`；启动前检查锁目标是否失效并删除 `SingletonLock/SingletonSocket/SingletonCookie`；
- **工商登记状态识别与缓存**：`extract.detect_business_status()` 从详情页文本/JSON/状态标签识别「已注销 / 吊销 / 存续」等；`SourceResult` 新增 `reg_status`，`cache.py` 自动给旧库补 `reg_status` 列；电话查询到已注销时在任务里把公司纳入异常公司并标注「工商已注销」。

### 涉及文件

`app/vendor/credit_phone/{engine.py, config.py, browser.py, cache.py, extract.py, models.py, sources/base.py, notify.py, auth.py, __init__.py}`，`app/services/phone.py`，`app/services/jobs.py`，`app/services/companies.py`，`app/db.py`。

### 实测效果

- 离线压测双源正常 120 家：约 `12.66s → 6.39s`（约 1.98 倍）；单源坏掉 40 家：约 `15.33s → 2.78s`（约 5.51 倍）；200 家全部成功。
- 线上抽测 2 家未缓存公司各约 20.8 秒完成（一家企查查、一家天眼查），缓存命中约 0.08 秒。

---

## 2026-12-29 三类人员：字段级整合（不丢信息、保留完整身份证号）

### 问题本质

河南四库平台三类人员返回两个名单：

- `dataType=0`：河南省住建厅核发的安管证，编号形如 `豫建安A/B/C3（年）xxxxxxx`，含性别、职称、法定代表人标记；
- `dataType=1`：其他机构核发的证书，记录里的「证书编号」实际填的是 18 位身份证号。

同一人可能两边各有一条，这不是重复抓取。早期直接按人去重会丢掉另一本证书信息；用户明确要求**比对后整合不重复信息，且完整身份证号必须保留**。

### 方案

- 以「姓名 + 脱敏身份证号」作为同一人匹配键；
- 住建厅记录为主行，其他部门记录补充主行的空字段（性别、职称、类别、岗位、发证日期、有效期、发证单位等）；主行已有值不覆盖；
- 其他部门证书作为结构化列「其他部门证书」展示，并在「备注」中写整合说明/证书来源；
- 只在其他部门名单中的人单独保留一行，证书编号留空（不把身份证号当证书编号显示）；
- 完整 18 位身份证号保留在 `id_card` 字段，页面企业信息页三类人员表和 Excel 导出均包含「身份证号」列；不再在页面/日志/示例中硬编码真实人员信息。

### 涉及文件

- `app/vendor/hnjz_company/client.py`：两类名单抓取与字段级合并、完整身份证号回填、其他部门证书提取；
- `app/services/detail.py`：`normalize_persons()` 输出 `id_card`、`other_dept_cert`、`extra`（备注/整合说明）；
- `app/fields.py`：三类人员列新增「身份证号」「其他部门证书」，原「其他」改为「备注」；
- `app/services/export.py`、`app/templates/detail/company_full.html`：页面与 Excel 同步输出新列。

---

## 2026-12-29 其他功能批次

| 需求 | 实现思路 | 主要文件 |
|---|---|---|
| 公司列表自定义显示 50 / 100 / 200 / 全部 | `page_size=0` 或 `all/全部` 表示不分页，`companies.paginate()` 返回单页全部；管理端与客户端 API 都支持 | `app/services/companies.py`、`app/main.py`、公司列表模板 |
| 管理端添加公司查重 | 录入前按统一社会信用代码查重，已存在直接跳过并汇总提示 | `app/services/companies.py`、`app/main.py` |
| 四库无任何信息的公司纳入异常公司 | 刷新结果 `notfound` 且无名称/安许/资质信息时自动 `is_abnormal=1` 并写原因，异常公司不参加日常批量查询、客户端不可见，管理端可重新查询/恢复正常/删除 | `app/services/companies.py`、`app/db.py`、`abnormal.html` |
| VIP 客户组 | 公司表加 `vip / vip_since`；每天定时创建 VIP 刷新任务；主页置顶提示 VIP 命中异常名单及资质/安许 180 天内到期或已过期 | `app/db.py`、`app/services/companies.py`、`app/services/scheduler.py`、`dashboard.html` |
| 单公司获取详尽信息（注册/三类/特种/技术/职称人员） | 复用 `hnjz_company` 抓取，按四库信息模板落库并输出 HTML 页面 + 多分表 Excel；支持「重新获取」；客户端也可获取/查看，但下载导出仍按权限控制 | `app/services/detail.py`、`app/main.py`、`companies.html`、`company_full.html` |
| 任务中心「无电话号码获取」 | 筛出正常公司中 `phone/phones` 均为空的公司创建电话任务，接口 `POST /api/admin/company-phone/refresh-missing` | `app/services/companies.py`、`app/services/jobs.py`、`app/main.py`、`jobs.html` |
| 查电话发现公司已注销 → 异常公司 | 详情页识别登记状态并在结果/缓存中透传，任务层检测到 `deregistered` 调 `companies.mark_abnormal(cid, "工商已注销")` 并在任务日志说明 | `extract.py`、`cache.py`、`jobs.py`、`companies.py` |
| 客户端仅保留只读查询 | 客户端 API 服务端白名单裁剪字段并禁用复制/选择，仅电话可复制；客户端可看详情报但不能导出下载 | `app/main.py`、`client/index.html`、`app.css` |