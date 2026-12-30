# 侨安业务管理系统 · 安卓客户端

一个轻量的 Android WebView 封装客户端，直接复用网页端功能（公司列表、到期预警、人员证书到期预警、异常名单、附件上传、导出下载等），不需要单独维护第二套业务接口。

## 功能

- 首次启动填写服务器地址（默认 `http://192.168.50.138:8692`，可在右上角菜单「修改服务器地址」中随时修改；支持反代地址如 `https://guanli.rzdbaba.cc.cd:2000/`，未写协议时非内网地址自动补 `https://`，并自动规范为站点根地址）
- 登录由 App 原生发起 HTTP 请求，拿到 `qa_session` 会话 Cookie 后写入 WebView CookieManager，再跳转列表页；避免安卓 WebView 对 fetch 响应 `Set-Cookie` 处理差异导致登录后仍提示未授权
- 支持反代 HTTP 身份验证弹窗（若反向代理额外配置了 Basic Auth）
- 复用网页端登录 Cookie，登录一次后可保持会话
- 支持 `<input type="file">` 选择附件并上传到公司附件归档
- 支持下载公司导出 Excel、完整备份 zip、附件等文件（自动携带登录 Cookie，保存到系统「下载」目录）
- 返回键优先网页后退；菜单可刷新页面 / 修改服务器地址
- 配合网页端 2.2.0 的移动端响应式样式，手机竖屏可用

## 本地构建

需要 Android Studio（推荐，自带 Android SDK 与 Gradle）或已安装 Android SDK + Gradle 8.x：

```powershell
# 方式一：Android Studio 打开 android 目录，等待 Gradle Sync 后 Build > Build APK(s)
# 方式二：命令行（需先配置 ANDROID_HOME 指向 Android SDK）
cd android
gradle assembleDebug
# 产物：app/build/outputs/apk/debug/app-debug.apk
```

> 本机（开发这台电脑）未安装 Android SDK / Gradle，因此使用 GitHub Actions 云端构建 APK。

## GitHub Actions 云端构建

仓库内置工作流 `.github/workflows/android.yml`：

- 推送 `android/**` 改动到 `main`，或在 GitHub 仓库 `Actions` 页面手动点击 `Build Android APK` → `Run workflow` 触发；
- 使用 Ubuntu 运行器 + JDK 17 + Gradle 8.7 + Android SDK 34 执行 `gradle assembleDebug`；
- 构建完成后，在该次运行页面底部 `Artifacts` 下载 `qiaoan-android-debug`（即 `app-debug.apk`，调试签名，可直接安装到安卓手机）。

## 安全说明

- 使用 HTTP 局域网地址时已开启 `usesCleartextTraffic`，仅用于内网访问；如需公网访问建议在服务器前加 HTTPS 反向代理后把地址改为 `https://`。
- 客户端只展示网页端允许客户端只读角色看到的内容，不内置任何账号密码或数据库。
- 附件上传/下载使用网页端登录态；客户端只读账号仍受网页端权限限制（不能编辑、删除、导出）。