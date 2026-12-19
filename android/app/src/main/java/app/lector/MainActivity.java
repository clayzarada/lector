package app.lector;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Insets;
import android.net.Uri;
import android.os.Bundle;
import android.os.Environment;
import android.provider.Settings;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.webkit.JavascriptInterface;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.window.OnBackInvokedDispatcher;

import java.io.IOException;
import java.io.InputStream;

/** Lector on the phone: the same screens as the PC app (from Lector/static), answered by Store instead of the
 *  Python server. Pages load from https://appassets.androidplatform.net/, an address reserved for app files. */
public class MainActivity extends Activity {
    static final String HOST = "appassets.androidplatform.net";
    WebView web;
    Store store;
    boolean askedForFiles;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        store = new Store(this);

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.rgb(0xf6, 0xf1, 0xe7));
        web = new WebView(this);
        root.addView(web);
        setContentView(root);
        // keep the page clear of the status bar, the navigation bar and the keyboard
        root.setOnApplyWindowInsetsListener((v, insets) -> {
            Insets b = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.ime()
                    | WindowInsets.Type.displayCutout());
            v.setPadding(b.left, b.top, b.right, b.bottom);
            return WindowInsets.CONSUMED;
        });
        WindowInsetsController c = getWindow().getInsetsController();
        if (c != null) {
            int light = WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                    | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
            c.setSystemBarsAppearance(light, light);
        }

        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setTextZoom(100);
        web.addJavascriptInterface(new Bridge(), "LectorNative");
        web.setWebViewClient(new WebViewClient() {
            @Override
            public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest req) {
                Uri u = req.getUrl();
                if (!HOST.equals(u.getHost())) return null;
                String path = u.getPath() == null ? "/" : u.getPath();
                String asset = path.equals("/") ? "index.html"
                        : path.startsWith("/static/") ? path.substring(8) : path.substring(1);
                try {
                    InputStream in = getAssets().open(asset);
                    return new WebResourceResponse(mime(asset), "utf-8", in);
                } catch (IOException e) {
                    return new WebResourceResponse("text/plain", "utf-8", 404, "Not found", null, null);
                }
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest req) {
                if (HOST.equals(req.getUrl().getHost())) return false;
                startActivity(new Intent(Intent.ACTION_VIEW, req.getUrl()));
                return true;
            }
        });
        web.loadUrl("https://" + HOST + "/");

        getOnBackInvokedDispatcher().registerOnBackInvokedCallback(OnBackInvokedDispatcher.PRIORITY_DEFAULT, () ->
                web.evaluateJavascript("window.lectorBack ? lectorBack() : false", v -> {
                    if (!"true".equals(v)) finish();
                }));
        askForFiles();
    }

    /** Reading the library the PC puts in Documents/Lector needs "All files access" (asked once). */
    void askForFiles() {
        if (Environment.isExternalStorageManager() || askedForFiles) return;
        askedForFiles = true;
        try {
            startActivity(new Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION,
                    Uri.parse("package:" + getPackageName())));
        } catch (Exception e) {
            startActivity(new Intent(Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION));
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        new Thread(() -> {
            boolean changed = store.refresh();
            runOnUiThread(() -> web.evaluateJavascript(
                    "window.onLectorResume && onLectorResume(" + changed + ")", null));
        }).start();
    }

    @Override
    protected void onPause() {
        super.onPause();
        new Thread(store::writePhoneJson).start();
    }

    static String mime(String name) {
        String n = name.toLowerCase();
        if (n.endsWith(".html")) return "text/html";
        if (n.endsWith(".js")) return "application/javascript";
        if (n.endsWith(".css")) return "text/css";
        if (n.endsWith(".png")) return "image/png";
        if (n.endsWith(".ico")) return "image/x-icon";
        if (n.endsWith(".woff2")) return "font/woff2";
        if (n.endsWith(".svg")) return "image/svg+xml";
        if (n.endsWith(".json")) return "application/json";
        return "application/octet-stream";
    }

    /** window.LectorNative.call(method, path, body) from app.js: answered synchronously from SQLite. */
    class Bridge {
        @JavascriptInterface
        public String call(String method, String path, String body) {
            return store.handle(method, path, body);
        }
    }
}
