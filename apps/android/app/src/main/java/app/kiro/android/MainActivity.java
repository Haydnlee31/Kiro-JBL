package app.kiro.android;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.AppOpsManager;
import android.content.pm.ApplicationInfo;
import android.graphics.Insets;
import android.os.Build;
import android.os.Bundle;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.view.inputmethod.EditorInfo;
import android.webkit.CookieManager;
import android.webkit.WebBackForwardList;
import android.webkit.WebSettings;
import android.webkit.WebStorage;
import android.webkit.WebView;
import android.webkit.WebViewDatabase;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.window.OnBackInvokedDispatcher;

public final class MainActivity extends Activity {
    private static final String SERVER = "server";
    private final AppOpsManager.OnOpActiveChangedListener capture = (operation, uid, name, active) -> {
        if (uid == android.os.Process.myUid()) findViewById(R.id.root).setKeepScreenOn(active);
    };
    private boolean debug;
    private ServerOrigin origin;
    private WebView page;
    private NavigationClient navigation;
    private MicrophoneClient microphone;
    private AlertDialog serverDialog;
    private EditText address;
    private TextView title;
    private TextView detail;
    private Button primary;
    private Button secondary;
    private int permissionId;
    private boolean resumed;

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        getWindow().setDecorFitsSystemWindows(false);
        setContentView(R.layout.activity_main);
        findViewById(R.id.root).setOnApplyWindowInsetsListener((view, insets) -> {
            Insets edges = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout()
                    | WindowInsets.Type.ime());
            view.setPadding(edges.left, edges.top, edges.right, edges.bottom);
            return WindowInsets.CONSUMED;
        });
        if (Build.VERSION.SDK_INT >= 33) {
            getOnBackInvokedDispatcher().registerOnBackInvokedCallback(
                    OnBackInvokedDispatcher.PRIORITY_DEFAULT, this::back);
        }

        debug = (getApplicationInfo().flags & ApplicationInfo.FLAG_DEBUGGABLE) != 0;
        title = findViewById(R.id.title);
        detail = findViewById(R.id.detail);
        address = findViewById(R.id.address);
        primary = findViewById(R.id.primary);
        secondary = findViewById(R.id.secondary);
        address.setOnEditorActionListener((field, action, event) -> {
            if (action != EditorInfo.IME_ACTION_GO) return false;
            connect();
            return true;
        });
        findViewById(R.id.server).setOnClickListener(view -> serverOptions());
        getSystemService(AppOpsManager.class).startWatchingActive(
                new String[]{AppOpsManager.OPSTR_RECORD_AUDIO}, getMainExecutor(), capture);

        WebView.setWebContentsDebuggingEnabled(false);
        origin = ServerOrigin.parse(getPreferences(MODE_PRIVATE).getString(SERVER, null), debug);
        if (origin == null) setup(); else open();
    }

    private void setup() {
        findViewById(R.id.workspace).setVisibility(View.GONE);
        findViewById(R.id.panel).setVisibility(View.VISIBLE);
        findViewById(R.id.address_group).setVisibility(View.VISIBLE);
        title.setText(R.string.welcome);
        detail.setText(R.string.setup_detail);
        address.setText("");
        primary.setText(R.string.connect);
        primary.setOnClickListener(view -> connect());
        secondary.setVisibility(debug ? View.VISIBLE : View.GONE);
        secondary.setText(R.string.development);
        secondary.setOnClickListener(view -> {
            address.setText("http://localhost:3000");
            address.setSelection(address.length());
            detail.setText(R.string.development_detail);
        });
    }

    private void connect() {
        ServerOrigin candidate = ServerOrigin.parse(address.getText().toString(), debug);
        if (candidate == null) {
            address.setError(getString(R.string.invalid_address));
            address.requestFocus();
            return;
        }
        getWindow().getInsetsController().hide(WindowInsets.Type.ime());
        origin = candidate;
        getPreferences(MODE_PRIVATE).edit().putString(SERVER, origin.address).apply();
        open();
    }

    @SuppressLint("SetJavaScriptEnabled")
    private void open() {
        closePage();
        findViewById(R.id.panel).setVisibility(View.GONE);
        findViewById(R.id.workspace).setVisibility(View.VISIBLE);
        ((TextView) findViewById(R.id.connected_address)).setText(origin.address);
        ProgressBar progress = findViewById(R.id.progress);
        progress.setVisibility(View.VISIBLE);
        progress.setProgress(0);

        page = new WebView(this);
        page.setSaveEnabled(false);
        WebSettings settings = page.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setMediaPlaybackRequiresUserGesture(false);
        settings.setAllowContentAccess(false);
        settings.setAllowFileAccess(false);
        settings.setGeolocationEnabled(false);
        settings.setSafeBrowsingEnabled(true);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        settings.setSupportMultipleWindows(true);
        settings.setJavaScriptCanOpenWindowsAutomatically(false);
        settings.setCacheMode(WebSettings.LOAD_NO_CACHE);
        CookieManager cookies = CookieManager.getInstance();
        cookies.setAcceptCookie(true);
        cookies.setAcceptThirdPartyCookies(page, false);

        microphone = new MicrophoneClient(this, page, origin, progress, ++permissionId);
        microphone.setResumed(resumed);
        navigation = new NavigationClient(this, page, origin, microphone);
        page.setWebViewClient(navigation);
        page.setWebChromeClient(microphone);
        page.setDownloadListener((url, agent, disposition, type, length) -> {});
        ((FrameLayout) findViewById(R.id.browser)).addView(page);
        page.loadUrl(origin.address + "/");
    }

    private void serverOptions() {
        serverDialog = new AlertDialog.Builder(this)
                .setTitle(R.string.server)
                .setMessage(getString(R.string.server_detail, origin.address))
                .setNegativeButton(android.R.string.cancel, null)
                .setNeutralButton(R.string.forget, (dialog, button) -> confirmDisconnect())
                .setPositiveButton(R.string.reload, (dialog, button) -> open())
                .show();
    }

    private void confirmDisconnect() {
        serverDialog = new AlertDialog.Builder(this)
                .setTitle(getString(R.string.confirm_forget, origin.address))
                .setMessage(R.string.forget_detail)
                .setNegativeButton(android.R.string.cancel, null)
                .setPositiveButton(R.string.disconnect, (dialog, button) -> disconnect())
                .show();
    }

    private void disconnect() {
        if (page != null) page.clearCache(true);
        closePage();
        origin = null;
        WebStorage.getInstance().deleteAllData();
        WebViewDatabase.getInstance(this).clearHttpAuthUsernamePassword();
        CookieManager cookies = CookieManager.getInstance();
        setup();
        primary.setEnabled(false);
        address.setEnabled(false);
        secondary.setEnabled(false);
        cookies.removeAllCookies(removed -> {
            cookies.flush();
            getPreferences(MODE_PRIVATE).edit().remove(SERVER).apply();
            if (isDestroyed()) return;
            primary.setEnabled(true);
            address.setEnabled(true);
            secondary.setEnabled(true);
        });
    }

    void showProblem(WebView source, int heading, int message) {
        if (page != source) return;
        closePage();
        findViewById(R.id.workspace).setVisibility(View.GONE);
        findViewById(R.id.panel).setVisibility(View.VISIBLE);
        findViewById(R.id.address_group).setVisibility(View.GONE);
        title.setText(heading);
        detail.setText(getString(message, origin.address));
        primary.setText(heading == R.string.audio_stopped ? R.string.reopen : R.string.retry);
        primary.setOnClickListener(view -> open());
        secondary.setVisibility(View.VISIBLE);
        secondary.setText(R.string.forget);
        secondary.setOnClickListener(view -> confirmDisconnect());
    }

    private void closePage() {
        if (serverDialog != null) serverDialog.dismiss();
        if (page == null) return;
        WebView old = page;
        page = null;
        navigation.close();
        microphone.close();
        ((FrameLayout) findViewById(R.id.browser)).removeView(old);
        old.destroy();
        navigation = null;
        microphone = null;
        findViewById(R.id.root).setKeepScreenOn(false);
    }

    @Override public void onRequestPermissionsResult(int code, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(code, permissions, results);
        if (microphone != null) microphone.permissionResult(code, results);
    }

    @Override protected void onResume() {
        super.onResume();
        resumed = true;
        if (page != null) {
            page.onResume();
            microphone.setResumed(true);
        }
    }

    @Override protected void onPause() {
        resumed = false;
        if (page != null) {
            microphone.setResumed(false);
            page.onPause();
        }
        super.onPause();
    }

    @Override protected void onStop() {
        if (microphone != null) {
            microphone.cancelPending();
            if (microphone.granted()) showProblem(page, R.string.audio_stopped, R.string.audio_detail);
        }
        CookieManager.getInstance().flush();
        super.onStop();
    }

    @Override protected void onDestroy() {
        getSystemService(AppOpsManager.class).stopWatchingActive(capture);
        closePage();
        super.onDestroy();
    }

    @Override public void onBackPressed() {
        back();
    }

    private void back() {
        if (page != null && page.canGoBack()) {
            WebBackForwardList history = page.copyBackForwardList();
            int previous = history.getCurrentIndex() - 1;
            if (previous >= 0 && origin.contains(history.getItemAtIndex(previous).getUrl())) {
                page.goBack();
                return;
            }
        }
        finish();
    }
}
