# 开发与变更记录

本文件记录每次需求对应的**问题现象、原因分析、方案取舍、涉及文件与验证方式**，方便以后接手的人理解「为什么这样改」，而不只是看到最终代码。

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