package com.oztemur.crowtowertv;

import android.app.Activity;
import android.app.AlertDialog;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.View;
import android.view.WindowManager;
import android.view.inputmethod.InputMethodManager;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebChromeClient;
import android.webkit.WebMessage;
import android.webkit.WebMessagePort;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.net.URI;
import java.net.URISyntaxException;
import java.util.Collections;

public final class TvActivity extends Activity {
    private static final int GOLD = Color.rgb(248, 217, 147);
    private static final int FOREST = Color.rgb(16, 25, 20);
    private static final int CREAM = Color.rgb(255, 246, 223);
    private final Handler handler = new Handler(Looper.getMainLooper());
    private volatile URI origin;
    private FrameLayout root;
    private WebView web;
    private View overlay;
    private View customVideo;
    private WebMessagePort livePort;
    private NativeLive nativeLive;
    private WebChromeClient.CustomViewCallback customCallback;
    private AlertDialog settings;
    private long generation;
    private boolean firstPageReady;
    private boolean backPending;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        root = new FrameLayout(this);
        root.setBackgroundColor(FOREST);
        setContentView(root);
        applyImmersiveMode();
        String savedUrl = getPreferences(MODE_PRIVATE).getString("origin", BuildConfig.DEFAULT_ORIGIN);
        try {
            origin = parseOrigin(savedUrl);
        } catch (IllegalArgumentException invalid) {
            origin = null;
        }
        createWeb();
        loadHotel();
    }

    private void createWeb() {
        web = new WebView(this);
        web.setBackgroundColor(FOREST);
        web.setFocusable(true);
        web.setFocusableInTouchMode(true);
        web.setOverScrollMode(View.OVER_SCROLL_NEVER);

        WebSettings browser = web.getSettings();
        browser.setJavaScriptEnabled(true);
        browser.setDomStorageEnabled(true);
        browser.setMediaPlaybackRequiresUserGesture(false);
        browser.setAllowFileAccess(false);
        browser.setAllowContentAccess(false);
        browser.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        browser.setSupportMultipleWindows(false);
        browser.setJavaScriptCanOpenWindowsAutomatically(false);
        browser.setUseWideViewPort(true);
        browser.setLoadWithOverviewMode(false);

        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return !request.isForMainFrame() || !allowedPage(request.getUrl());
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, String url) {
                return !allowedPage(Uri.parse(url));
            }

            @Override
            public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                if (sameOrigin(request.getUrl())) return null;
                return new WebResourceResponse("text/plain", "UTF-8", 403, "Blocked",
                    Collections.emptyMap(), new ByteArrayInputStream(new byte[0]));
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                if (view != web || firstPageReady || !allowedPage(Uri.parse(url))) return;
                long request = generation;
                view.evaluateJavascript("!!document.getElementById('tv-app')", found -> {
                    if (generation != request || view != web || !"true".equals(found)) return;
                    firstPageReady = true;
                    view.evaluateJavascript(
                        "document.addEventListener('error',event=>{const image=event.target;"
                        + "if(image instanceof HTMLImageElement&&image.matches('#now-playing-logo img'))"
                        + "image.parentElement.textContent='TV';},true);", null);
                    connectLiveBridge(view, request);
                    removeOverlay();
                    view.setVisibility(View.VISIBLE);
                    view.requestFocus();
                    applyImmersiveMode();
                });
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (view == web && request.isForMainFrame() && !firstPageReady) {
                    showConnectionError();
                }
            }

            @Override
            public void onReceivedHttpError(WebView view, WebResourceRequest request, WebResourceResponse error) {
                if (view == web && request.isForMainFrame() && !firstPageReady) {
                    showConnectionError();
                }
            }

            @Override
            public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
                if (view != web) return true;
                clearLiveBridge();
                root.removeView(view);
                view.destroy();
                web = null;
                showConnectionError();
                return true;
            }
        });

        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public Bitmap getDefaultVideoPoster() {
                return Bitmap.createBitmap(1, 1, Bitmap.Config.ARGB_8888);
            }

            @Override
            public void onShowCustomView(View video, CustomViewCallback callback) {
                if (customVideo != null) {
                    callback.onCustomViewHidden();
                    return;
                }
                customVideo = video;
                customCallback = callback;
                web.setVisibility(View.INVISIBLE);
                root.addView(video, new FrameLayout.LayoutParams(-1, -1));
                applyImmersiveMode();
            }

            @Override
            public void onHideCustomView() {
                dismissNativeVideo();
            }
        });

        root.addView(web, 0, new FrameLayout.LayoutParams(-1, -1));
    }

    private void connectLiveBridge(WebView view, long document) {
        String script;
        try (InputStream input = getAssets().open("live-bridge.js");
             ByteArrayOutputStream output = new ByteArrayOutputStream()) {
            byte[] buffer = new byte[4096];
            int count;
            while ((count = input.read(buffer)) != -1) output.write(buffer, 0, count);
            script = new String(output.toByteArray(), StandardCharsets.UTF_8);
        } catch (IOException ignored) {
            return;
        }
        view.evaluateJavascript(script, ignored -> {
            if (view != web || document != generation || !firstPageReady) return;
            WebMessagePort[] ports = view.createWebMessageChannel();
            livePort = ports[0];
            livePort.setWebMessageCallback(new WebMessagePort.WebMessageCallback() {
                @Override
                public void onMessage(WebMessagePort port, WebMessage message) {
                    if (port != livePort || document != generation || !firstPageReady || overlay != null) return;
                    try {
                        JSONObject selection = new JSONObject(message.getData());
                        long id = selection.getLong("id");
                        if (id < 1) return;
                        if (nativeLive == null) {
                            nativeLive = new NativeLive(TvActivity.this, origin.toString(), TvActivity.this::liveAction);
                            root.addView(nativeLive, new FrameLayout.LayoutParams(-1, -1));
                        }
                        nativeLive.select(id, selection.optString("name", "Live TV"), selection.optString("locale", "en"));
                    } catch (JSONException ignored) {
                        // Only channel selection messages are handled.
                    }
                }
            });
            view.postWebMessage(new WebMessage("AFRF live TV", new WebMessagePort[]{ports[1]}), Uri.parse(origin.toString()));
        });
    }

    private void liveAction(String action) {
        if ("focus".equals(action) || "browser".equals(action)) {
            removeNativeLive();
            if (web != null) web.requestFocus();
        }
        if (livePort != null) livePort.postMessage(new WebMessage(action));
    }

    private void removeNativeLive() {
        if (nativeLive == null) return;
        nativeLive.release();
        root.removeView(nativeLive);
        nativeLive = null;
    }

    private void clearLiveBridge() {
        removeNativeLive();
        if (livePort == null) return;
        livePort.close();
        livePort = null;
    }

    private void loadHotel() {
        clearLiveBridge();
        if (web == null) createWeb();
        firstPageReady = false;
        backPending = false;
        long request = ++generation;
        if (origin == null) {
            showStatus("Set a server address to get started.", true);
            return;
        }
        showStatus("Connecting to the hotel…", false);
        web.stopLoading();
        web.loadUrl(origin.toString() + "/tv");
        handler.postDelayed(() -> {
            if (request == generation && !firstPageReady && !isFinishing()) showConnectionError();
        }, 12000);
    }

    private void showConnectionError() {
        generation++;
        firstPageReady = false;
        showStatus("The hotel TV server is unavailable.", true);
    }

    private void showStatus(String message, boolean recovery) {
        removeOverlay();
        if (web != null) web.setVisibility(View.INVISIBLE);
        LinearLayout panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setGravity(Gravity.CENTER);
        panel.setPadding(dp(24), dp(20), dp(24), dp(20));
        panel.setBackgroundColor(FOREST);

        ImageView emblem = new ImageView(this);
        emblem.setImageResource(R.drawable.tv_icon);
        panel.addView(emblem, new LinearLayout.LayoutParams(dp(82), dp(82)));

        TextView title = label(getString(R.string.app_name), 32, CREAM);
        panel.addView(title);
        panel.addView(label(message, 21, GOLD));
        Button initialFocus = null;
        if (recovery) {
            if (origin != null) {
                panel.addView(label(origin + "  •  Connect to the TV network.", 16, CREAM));
            }
            LinearLayout actions = new LinearLayout(this);
            actions.setGravity(Gravity.CENTER);
            if (origin != null) {
                Button retry = new Button(this);
                retry.setText("Retry");
                retry.setOnClickListener(v -> loadHotel());
                actions.addView(retry);
                initialFocus = retry;
            }
            Button configure = new Button(this);
            configure.setText("Server address");
            configure.setOnClickListener(v -> openServerSettings());
            actions.addView(configure);
            if (initialFocus == null) initialFocus = configure;
            panel.addView(actions);
        }
        overlay = panel;
        root.addView(overlay, new FrameLayout.LayoutParams(-1, -1));
        if (initialFocus != null) initialFocus.requestFocus();
    }

    private TextView label(String text, int size, int color) {
        TextView view = new TextView(this);
        view.setText(text);
        view.setTextSize(size);
        view.setTextColor(color);
        view.setGravity(Gravity.CENTER);
        view.setPadding(0, dp(5), 0, dp(8));
        return view;
    }

    private void removeOverlay() {
        if (overlay == null) return;
        root.removeView(overlay);
        overlay = null;
    }

    private void openServerSettings() {
        if (settings != null && settings.isShowing()) return;
        EditText address = new EditText(this);
        address.setSingleLine(true);
        address.setInputType(android.text.InputType.TYPE_CLASS_TEXT | android.text.InputType.TYPE_TEXT_VARIATION_URI);
        address.setText(origin == null ? "" : origin.toString());
        address.setSelectAllOnFocus(true);
        LinearLayout content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setPadding(dp(24), dp(10), dp(24), 0);
        content.addView(address, new LinearLayout.LayoutParams(-1, -2));

        AlertDialog.Builder form = new AlertDialog.Builder(this)
            .setTitle("TV server address")
            .setView(content)
            .setNegativeButton("Cancel", null)
            .setPositiveButton("Connect", null);
        if (!BuildConfig.ALTERNATE_ORIGIN.isEmpty()) {
            form.setNeutralButton("Alternate LAN", (dialog, which) -> saveOrigin(parseOrigin(BuildConfig.ALTERNATE_ORIGIN)));
        }
        settings = form.create();
        settings.setOnShowListener(dialog -> settings.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
            try {
                URI updated = parseOrigin(address.getText().toString());
                settings.dismiss();
                saveOrigin(updated);
            } catch (IllegalArgumentException invalid) {
                address.setError("Enter a private IPv4 address, for example 192.168.1.10:8080");
            }
        }));
        settings.setOnDismissListener(dialog -> applyImmersiveMode());
        settings.show();
        address.requestFocus();
    }

    private void saveOrigin(URI updated) {
        origin = updated;
        getPreferences(MODE_PRIVATE).edit().putString("origin", updated.toString()).apply();
        loadHotel();
    }

    static URI parseOrigin(String value) {
        String input = value.trim();
        if (!input.contains("://")) input = "http://" + input;
        try {
            URI parsed = new URI(input);
            String host = parsed.getHost();
            String path = parsed.getRawPath();
            if (!("http".equals(parsed.getScheme()) || "https".equals(parsed.getScheme()))
                    || !isPrivateIpv4(host) || parsed.getRawUserInfo() != null
                    || parsed.getRawQuery() != null || parsed.getRawFragment() != null
                    || !("".equals(path) || "/".equals(path) || "/tv".equals(path))
                    || parsed.getPort() == 0 || parsed.getPort() > 65535) {
                throw new IllegalArgumentException("Invalid hotel address");
            }
            return new URI(parsed.getScheme(), null, host, parsed.getPort(), null, null, null);
        } catch (URISyntaxException invalid) {
            throw new IllegalArgumentException("Invalid hotel address", invalid);
        }
    }

    private static boolean isPrivateIpv4(String host) {
        if (host == null || !host.matches("[0-9]{1,3}(\\.[0-9]{1,3}){3}")) return false;
        String[] parts = host.split("\\.");
        for (String part : parts) {
            if (Integer.parseInt(part) > 255 || part.length() > 1 && part.charAt(0) == '0') return false;
        }
        int a = Integer.parseInt(parts[0]);
        int b = Integer.parseInt(parts[1]);
        return a == 10 || (a == 172 && b >= 16 && b <= 31) || (a == 192 && b == 168);
    }

    private boolean sameOrigin(Uri uri) {
        URI selected = origin;
        if (selected == null || !selected.getScheme().equals(uri.getScheme())
                || !selected.getHost().equals(uri.getHost()) || uri.getUserInfo() != null) return false;
        int implicitPort = "https".equals(selected.getScheme()) ? 443 : 80;
        int expected = selected.getPort() == -1 ? implicitPort : selected.getPort();
        return (uri.getPort() == -1 ? implicitPort : uri.getPort()) == expected;
    }

    private boolean allowedPage(Uri uri) {
        return sameOrigin(uri) && "/tv".equals(uri.getPath());
    }

    @Override
    public boolean dispatchKeyEvent(KeyEvent event) {
        int code = event.getKeyCode();
        if (code == KeyEvent.KEYCODE_MENU && (settings == null || !settings.isShowing())) {
            if (event.getAction() == KeyEvent.ACTION_UP) openServerSettings();
            return true;
        }

        if (nativeLive != null) return nativeLive.handleKey(event) || super.dispatchKeyEvent(event);

        if (firstPageReady && overlay == null && customVideo == null && web != null) {
            String key = null;
            switch (code) {
                case KeyEvent.KEYCODE_DPAD_UP: key = "ArrowUp"; break;
                case KeyEvent.KEYCODE_DPAD_DOWN: key = "ArrowDown"; break;
                case KeyEvent.KEYCODE_DPAD_LEFT: key = "ArrowLeft"; break;
                case KeyEvent.KEYCODE_DPAD_RIGHT: key = "ArrowRight"; break;
                case KeyEvent.KEYCODE_DPAD_CENTER:
                case KeyEvent.KEYCODE_ENTER:
                case KeyEvent.KEYCODE_NUMPAD_ENTER: key = "Enter"; break;
                default: break;
            }
            if (key != null) {
                if (event.getAction() == KeyEvent.ACTION_DOWN) {
                    boolean repeated = event.getRepeatCount() > 0;
                    if (!repeated || !"Enter".equals(key)) sendPageKey(key, repeated);
                }
                return true;
            }
        }
        return super.dispatchKeyEvent(event);
    }

    private void sendPageKey(String key, boolean repeat) {
        // Key names all come from the fixed switch above.
        String script = "(()=>{const el=document.activeElement||document.body;"
            + "const key='" + key + "';if(el.matches('input,textarea,[contenteditable=true]')){"
            + "if(key==='Enter')return 'keyboard';"
            + "if(key==='ArrowLeft'||key==='ArrowRight'){"
            + "try{const p=el.selectionStart+(key==='ArrowLeft'?-1:1);"
            + "el.setSelectionRange(Math.max(0,p),Math.max(0,p));}catch(e){}return 'handled';}}"
            + "el.dispatchEvent(new KeyboardEvent('keydown',{key,bubbles:true,cancelable:true,repeat:" + repeat + "}));"
            + "return 'handled';})()";
        WebView view = web;
        view.evaluateJavascript(script, result -> {
            if (view == web && "\"keyboard\"".equals(result)) {
                view.requestFocus();
                getSystemService(InputMethodManager.class).showSoftInput(view, InputMethodManager.SHOW_IMPLICIT);
            }
        });
    }

    @Override
    public void onBackPressed() {
        if (nativeLive != null) {
            liveAction("focus");
        } else if (customVideo != null) {
            dismissNativeVideo();
        } else if (web != null && firstPageReady && overlay == null) {
            if (backPending) return;
            backPending = true;
            web.evaluateJavascript("!((document.activeElement||document.body).dispatchEvent("
                + "new KeyboardEvent('keydown',{key:'Escape',bubbles:true,cancelable:true})))", handled -> {
                backPending = false;
                if (isFinishing() || isDestroyed()) return;
                if (!"true".equals(handled)) {
                    if (web != null && web.canGoBack()) web.goBack();
                    else finish();
                }
            });
        } else {
            finish();
        }
    }

    private void dismissNativeVideo() {
        if (customVideo == null) return;
        root.removeView(customVideo);
        customVideo = null;
        WebChromeClient.CustomViewCallback callback = customCallback;
        customCallback = null;
        if (callback != null) callback.onCustomViewHidden();
        if (web != null) {
            web.setVisibility(View.VISIBLE);
            web.requestFocus();
        }
        applyImmersiveMode();
    }

    private void applyImmersiveMode() {
        getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LAYOUT_STABLE
            | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
            | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_FULLSCREEN
            | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY);
    }

    @Override
    public void onWindowFocusChanged(boolean focused) {
        super.onWindowFocusChanged(focused);
        if (focused) applyImmersiveMode();
    }

    @Override
    protected void onPause() {
        if (nativeLive != null) nativeLive.suspend(true);
        if (web != null) web.onPause();
        super.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (web != null) web.onResume();
        if (nativeLive != null) nativeLive.suspend(false);
    }

    @Override
    protected void onDestroy() {
        clearLiveBridge();
        handler.removeCallbacksAndMessages(null);
        if (web != null) {
            root.removeView(web);
            web.destroy();
            web = null;
        }
        super.onDestroy();
    }

    private int dp(int pixels) {
        return Math.round(pixels * getResources().getDisplayMetrics().density);
    }
}