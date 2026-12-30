package com.qiaoan.manager;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.DownloadManager;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.os.Environment;
import android.text.InputType;
import android.view.Menu;
import android.view.MenuItem;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.CookieManager;
import android.webkit.DownloadListener;
import android.webkit.HttpAuthHandler;
import android.webkit.JavascriptInterface;
import android.webkit.URLUtil;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.Toast;

import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * 侨安业务管理系统安卓客户端（WebView 封装）。
 *
 * 特点：
 *  - 服务器地址保存在本机 SharedPreferences，首次启动/菜单可修改，不写死部署环境；
 *  - 登录走原生 HTTP 请求，拿到会话 Cookie 后写入 CookieManager，避免安卓 WebView
 *    对 fetch 响应 Set-Cookie 处理不一致导致的“登录成功但接口未授权”问题；
 *  - 支持 HTTP 身份验证弹窗（兼容反代额外认证）；
 *  - 复用 Cookie 保持登录态；
 *  - 支持附件归档的 input type=file 文件选择；
 *  - 支持 Excel / zip 备份等文件下载（带上网页登录 Cookie 交给系统 DownloadManager）。
 */
public class MainActivity extends Activity {
    private static final int REQ_FILE = 1001;
    private static final String PREFS = "qiaoan_prefs";
    private static final String KEY_SERVER = "server_url";
    private static final String DEFAULT_SERVER = "http://192.168.50.138:8692";

    private static final String BIND_LOGIN_JS =
            "(function(){" +
            "if(window.__qaNativeBound)return;" +
            "var f=document.getElementById('login-form');if(!f)return;" +
            "var nf=f.cloneNode(true);f.parentNode.replaceChild(nf,f);" +
            "window.__qaNativeBound=true;" +
            "window.__qaNativeResult=function(ok,msg){if(ok)return;var e=document.getElementById('login-err');var b=document.getElementById('login-btn');if(e)e.textContent=msg||'登录失败';if(b){b.disabled=false;b.textContent='登 录';}};" +
            "nf.addEventListener('submit',function(e){e.preventDefault();" +
            "var u=document.getElementById('username').value.trim();var p=document.getElementById('password').value;" +
            "var e2=document.getElementById('login-err');var b=document.getElementById('login-btn');" +
            "if(e2)e2.textContent='';if(b){b.disabled=true;b.textContent='登录中…';}" +
            "if(window.QiaoanAndroid&&window.QiaoanAndroid.login){window.QiaoanAndroid.login(u,p);}else{if(e2)e2.textContent='客户端登录组件不可用';if(b){b.disabled=false;b.textContent='登 录';}}" +
            "},false);})();";

    private WebView webView;
    private ProgressBar progress;
    private ValueCallback<Uri[]> filePathCallback;
    private String serverUrl;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().setStatusBarColor(Color.parseColor("#163C5E"));
        setContentView(R.layout.activity_main);

        webView = findViewById(R.id.webview);
        progress = findViewById(R.id.progress);

        WebSettings s = webView.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setAllowFileAccess(true);
        s.setLoadWithOverviewMode(true);
        s.setUseWideViewPort(true);
        s.setSupportZoom(true);
        s.setBuiltInZoomControls(true);
        s.setDisplayZoomControls(false);
        s.setCacheMode(WebSettings.LOAD_DEFAULT);
        s.setUserAgentString(s.getUserAgentString() + " QiaoanAndroid/2.2.1");

        CookieManager cm = CookieManager.getInstance();
        cm.setAcceptCookie(true);
        cm.setAcceptThirdPartyCookies(webView, true);

        webView.addJavascriptInterface(new NativeBridge(), "QiaoanAndroid");

        webView.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, String url) {
                return handleUrl(url);
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                CookieManager.getInstance().flush();
                if (url != null) {
                    String path = Uri.parse(url).getPath();
                    if (path != null && path.startsWith("/login")) {
                        view.evaluateJavascript(BIND_LOGIN_JS, null);
                    }
                }
            }

            @Override
            public void onReceivedHttpAuthRequest(WebView view, final HttpAuthHandler handler,
                                                  String host, String realm) {
                final EditText user = new EditText(MainActivity.this);
                user.setHint("用户名");
                final EditText pass = new EditText(MainActivity.this);
                pass.setHint("密码");
                pass.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
                LinearLayout box = new LinearLayout(MainActivity.this);
                box.setOrientation(LinearLayout.VERTICAL);
                int pad = (int) (16 * getResources().getDisplayMetrics().density);
                box.setPadding(pad, pad / 2, pad, 0);
                box.addView(user);
                box.addView(pass);
                new AlertDialog.Builder(MainActivity.this)
                        .setTitle("服务器要求身份验证")
                        .setMessage(host + (realm != null && !realm.isEmpty() ? "\n" + realm : ""))
                        .setView(box)
                        .setPositiveButton("确定", (d, w) -> handler.proceed(
                                user.getText().toString(), pass.getText().toString()))
                        .setNegativeButton("取消", (d, w) -> handler.cancel())
                        .show();
            }
        });

        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onProgressChanged(WebView view, int newProgress) {
                if (newProgress >= 100) {
                    progress.setVisibility(View.GONE);
                } else {
                    progress.setVisibility(View.VISIBLE);
                    progress.setProgress(newProgress);
                }
            }

            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback,
                                             FileChooserParams params) {
                if (filePathCallback != null) {
                    filePathCallback.onReceiveValue(null);
                }
                filePathCallback = callback;
                try {
                    Intent i = new Intent(Intent.ACTION_GET_CONTENT);
                    i.addCategory(Intent.CATEGORY_OPENABLE);
                    i.setType("*/*");
                    i.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
                    startActivityForResult(Intent.createChooser(i, "选择文件"), REQ_FILE);
                } catch (Exception e) {
                    filePathCallback = null;
                    Toast.makeText(MainActivity.this, "无法打开文件选择器", Toast.LENGTH_SHORT).show();
                    return false;
                }
                return true;
            }
        });

        webView.setDownloadListener(new DownloadListener() {
            @Override
            public void onDownloadStart(String url, String userAgent, String contentDisposition,
                                        String mimetype, long contentLength) {
                try {
                    DownloadManager.Request req = new DownloadManager.Request(Uri.parse(url));
                    String cookie = CookieManager.getInstance().getCookie(url);
                    if (cookie != null && !cookie.isEmpty()) {
                        req.addRequestHeader("Cookie", cookie);
                    }
                    req.addRequestHeader("User-Agent", userAgent);
                    String name = URLUtil.guessFileName(url, contentDisposition, mimetype);
                    req.setTitle(name);
                    req.setDescription("侨安业务管理系统下载");
                    req.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
                    req.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, name);
                    DownloadManager dm = (DownloadManager) getSystemService(Context.DOWNLOAD_SERVICE);
                    if (dm != null) {
                        dm.enqueue(req);
                        Toast.makeText(MainActivity.this, "已开始下载：" + name, Toast.LENGTH_LONG).show();
                    }
                } catch (Exception e) {
                    Toast.makeText(MainActivity.this, "下载失败：" + e.getMessage(), Toast.LENGTH_LONG).show();
                }
            }
        });

        SharedPreferences sp = getSharedPreferences(PREFS, MODE_PRIVATE);
        serverUrl = sp.getString(KEY_SERVER, "");
        if (serverUrl.isEmpty()) {
            serverUrl = DEFAULT_SERVER;
            showServerDialog(true);
        } else {
            webView.loadUrl(serverUrl);
        }
    }

    private boolean handleUrl(String url) {
        if (url == null) return false;
        if (url.startsWith("http://") || url.startsWith("https://")) {
            try {
                String host = Uri.parse(url).getHost();
                String baseHost = Uri.parse(serverUrl).getHost();
                if (host != null && host.equals(baseHost)) {
                    return false;  // 同一服务器页面继续在 App 内打开
                }
            } catch (Exception ignored) { }
            try {
                startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
            } catch (Exception ignored) { }
            return true;
        }
        if (url.startsWith("tel:") || url.startsWith("mailto:")) {
            try {
                startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
            } catch (Exception ignored) { }
            return true;
        }
        return false;
    }

    private static String normalizeServerUrl(String raw) {
        String u = raw == null ? "" : raw.trim();
        if (u.isEmpty()) return DEFAULT_SERVER;
        if (!u.startsWith("http://") && !u.startsWith("https://")) {
            String low = u.toLowerCase();
            boolean local = low.startsWith("localhost")
                    || low.startsWith("127.")
                    || low.startsWith("192.168.")
                    || low.startsWith("10.")
                    || low.startsWith("172.")
                    || low.startsWith("[::1]");
            u = (local ? "http://" : "https://") + u;
        }
        try {
            Uri p = Uri.parse(u);
            if (p.getScheme() != null && p.getHost() != null) {
                String port = p.getPort() > 0 ? ":" + p.getPort() : "";
                u = p.getScheme() + "://" + p.getHost() + port;
            }
        } catch (Exception ignored) { }
        while (u.endsWith("/")) u = u.substring(0, u.length() - 1);
        return u;
    }

    private void showServerDialog(boolean firstRun) {
        SharedPreferences sp = getSharedPreferences(PREFS, MODE_PRIVATE);
        final EditText input = new EditText(this);
        input.setSingleLine(true);
        input.setInputType(InputType.TYPE_TEXT_VARIATION_URI);
        input.setText(serverUrl != null && !serverUrl.isEmpty() ? serverUrl : DEFAULT_SERVER);
        input.setSelection(input.getText().length());
        input.setHint(R.string.server_hint);

        FrameLayout wrap = new FrameLayout(this);
        int pad = (int) (16 * getResources().getDisplayMetrics().density);
        wrap.setPadding(pad, pad / 2, pad, 0);
        wrap.addView(input, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        AlertDialog.Builder b = new AlertDialog.Builder(this)
                .setTitle(R.string.server_title)
                .setMessage(R.string.server_tip)
                .setView(wrap)
                .setPositiveButton(R.string.ok, (d, w) -> {
                    String u = normalizeServerUrl(input.getText().toString());
                    serverUrl = u;
                    sp.edit().putString(KEY_SERVER, u).apply();
                    webView.loadUrl(u);
                })
                .setNegativeButton(R.string.cancel, null);
        AlertDialog dialog = b.create();
        dialog.setCanceledOnTouchOutside(false);
        dialog.show();
        if (firstRun) {
            dialog.setCancelable(false);
        }
    }

    private class NativeBridge {
        @JavascriptInterface
        public void login(final String username, final String password) {
            runOnUiThread(() -> doNativeLogin(username, password));
        }
    }

    private void doNativeLogin(final String username, final String password) {
        final String baseUrl = serverUrl;
        final String ua = webView.getSettings().getUserAgentString();
        new Thread(() -> {
            boolean ok = false;
            String err = null;
            String redirect = "/";
            java.util.ArrayList<String> cookies = new java.util.ArrayList<>();
            HttpURLConnection conn = null;
            try {
                URL url = new URL(baseUrl + "/api/login");
                conn = (HttpURLConnection) url.openConnection();
                conn.setRequestMethod("POST");
                conn.setConnectTimeout(15000);
                conn.setReadTimeout(25000);
                conn.setDoOutput(true);
                conn.setRequestProperty("Content-Type", "application/json; charset=utf-8");
                conn.setRequestProperty("Accept", "application/json");
                conn.setRequestProperty("User-Agent", ua);
                String payload = "{\"username\":" + jsonQuote(username)
                        + ",\"password\":" + jsonQuote(password) + "}";
                try (OutputStream os = conn.getOutputStream()) {
                    os.write(payload.getBytes(StandardCharsets.UTF_8));
                }
                int code = conn.getResponseCode();
                InputStream is = (code >= 200 && code < 300) ? conn.getInputStream() : conn.getErrorStream();
                String body = readAll(is);
                if (code == 200) {
                    boolean hasSession = false;
                    Map<String, List<String>> hs = conn.getHeaderFields();
                    if (hs != null) {
                        for (Map.Entry<String, List<String>> en : hs.entrySet()) {
                            if (en.getKey() != null && en.getKey().equalsIgnoreCase("Set-Cookie")
                                    && en.getValue() != null) {
                                for (String cookie : en.getValue()) {
                                    if (cookie == null) continue;
                                    cookies.add(cookie);
                                    if (cookie.toLowerCase().startsWith("qa_session=")) hasSession = true;
                                }
                            }
                        }
                    }
                    if (hasSession) {
                        String r = extractJsonString(body, "redirect");
                        if (r != null && !r.isEmpty()) redirect = r;
                        ok = true;
                    } else {
                        err = "登录成功但未收到会话 Cookie（请检查反向代理是否透传 Set-Cookie）";
                    }
                } else {
                    String msg = extractJsonString(body, "message");
                    if (msg == null || msg.isEmpty()) msg = extractJsonString(body, "detail");
                    if (msg == null || msg.isEmpty()) msg = "登录失败（HTTP " + code + "）";
                    if (code == 401) msg = msg + "（HTTP 401）";
                    err = msg;
                }
            } catch (Exception ex) {
                err = "网络或证书错误：" + ex.getClass().getSimpleName()
                        + (ex.getMessage() != null ? " - " + ex.getMessage() : "");
            } finally {
                if (conn != null) conn.disconnect();
            }
            final boolean fok = ok;
            final String ferr = err;
            final String fred = redirect;
            final java.util.ArrayList<String> fCookies = cookies;
            runOnUiThread(() -> {
                for (String c : fCookies) {
                    CookieManager.getInstance().setCookie(baseUrl, c);
                }
                CookieManager.getInstance().flush();
                if (fok) {
                    if (fred.startsWith("http://") || fred.startsWith("https://")) {
                        webView.loadUrl(fred);
                    } else {
                        webView.loadUrl(baseUrl + (fred.startsWith("/") ? fred : "/" + fred));
                    }
                } else {
                    webView.evaluateJavascript(
                            "window.__qaNativeResult && window.__qaNativeResult(false,"
                                    + jsonQuote(ferr) + ")", null);
                }
            });
        }).start();
    }

    private static String readAll(InputStream is) throws Exception {
        if (is == null) return "";
        try (BufferedReader br = new BufferedReader(new InputStreamReader(is, StandardCharsets.UTF_8))) {
            StringBuilder sb = new StringBuilder();
            String line;
            while ((line = br.readLine()) != null) sb.append(line);
            return sb.toString();
        }
    }

    private static String jsonQuote(String s) {
        if (s == null) return "\"\"";
        StringBuilder sb = new StringBuilder("\"");
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            switch (c) {
                case '"': sb.append("\\\""); break;
                case '\\': sb.append("\\\\"); break;
                case '\n': sb.append("\\n"); break;
                case '\r': sb.append("\\r"); break;
                case '\t': sb.append("\\t"); break;
                default:
                    if (c < 0x20) sb.append(String.format("\\u%04x", (int) c));
                    else sb.append(c);
            }
        }
        return sb.append("\"").toString();
    }

    private static String extractJsonString(String json, String key) {
        if (json == null) return null;
        try {
            Pattern p = Pattern.compile("\"" + Pattern.quote(key) + "\"\\s*:\\s*\"((?:\\\\.|[^\"\\\\])*)\"");
            Matcher m = p.matcher(json);
            if (!m.find()) return null;
            String raw = m.group(1);
            return raw.replace("\\\"", "\"")
                    .replace("\\\\", "\\")
                    .replace("\\n", "\n")
                    .replace("\\r", "")
                    .replace("\\t", "\t")
                    .replace("\\/", "/");
        } catch (Exception e) {
            return null;
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode != REQ_FILE) return;
        if (filePathCallback == null) return;
        Uri[] results = null;
        if (resultCode == RESULT_OK && data != null) {
            if (data.getClipData() != null) {
                int n = data.getClipData().getItemCount();
                results = new Uri[n];
                for (int i = 0; i < n; i++) {
                    results[i] = data.getClipData().getItemAt(i).getUri();
                }
            } else if (data.getData() != null) {
                results = new Uri[]{data.getData()};
            }
        }
        filePathCallback.onReceiveValue(results);
        filePathCallback = null;
    }

    @Override
    public boolean onCreateOptionsMenu(Menu menu) {
        menu.add(0, 1, 0, R.string.menu_refresh);
        menu.add(0, 2, 1, R.string.menu_server);
        return super.onCreateOptionsMenu(menu);
    }

    @Override
    public boolean onOptionsItemSelected(MenuItem item) {
        if (item.getItemId() == 1) {
            webView.reload();
            return true;
        }
        if (item.getItemId() == 2) {
            showServerDialog(false);
            return true;
        }
        return super.onOptionsItemSelected(item);
    }

    @Override
    public void onBackPressed() {
        if (webView != null && webView.canGoBack()) {
            webView.goBack();
        } else {
            super.onBackPressed();
        }
    }

    @Override
    protected void onDestroy() {
        if (webView != null) {
            CookieManager.getInstance().flush();
            webView.stopLoading();
            webView.setWebChromeClient(null);
            webView.setWebViewClient(null);
            webView.destroy();
        }
        super.onDestroy();
    }
}