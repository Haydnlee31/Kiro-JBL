package app.kiro.android;

import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.graphics.Bitmap;
import android.net.http.SslError;
import android.text.InputType;
import android.view.View;
import android.view.inputmethod.EditorInfo;
import android.webkit.HttpAuthHandler;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.SslErrorHandler;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;
import android.widget.Toast;

import java.io.ByteArrayInputStream;

final class NavigationClient extends WebViewClient {
    private final MainActivity activity;
    private final WebView page;
    private final ServerOrigin origin;
    private final MicrophoneClient microphone;
    private final Runnable timeout = () -> fail(R.string.connection_detail);
    private HttpAuthHandler challenge;
    private AlertDialog authDialog;
    private boolean loadingHome = true;
    private boolean closed;

    NavigationClient(MainActivity activity, WebView page, ServerOrigin origin, MicrophoneClient microphone) {
        this.activity = activity;
        this.page = page;
        this.origin = origin;
        this.microphone = microphone;
        startTimeout();
    }

    @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
        if (closed) return true;
        String url = request.getUrl().toString();
        if (origin.contains(url)) return false;
        if (request.isForMainFrame() && request.hasGesture() && !request.isRedirect()
                && origin.contains(view.getUrl()) && url.matches("tel:\\+?[0-9]{2,15}")) {
            try {
                activity.startActivity(new Intent(Intent.ACTION_DIAL, request.getUrl()));
            } catch (ActivityNotFoundException exception) {
                Toast.makeText(activity, R.string.dialer_missing, Toast.LENGTH_LONG).show();
            }
        } else if (request.isForMainFrame()) {
            Toast.makeText(activity, R.string.off_site, Toast.LENGTH_SHORT).show();
        }
        return true;
    }

    @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
        if (origin.contains(request.getUrl().toString())) return null;
        if (!request.isForMainFrame() && "https".equals(request.getUrl().getScheme())) return null;
        return new WebResourceResponse("text/plain", "UTF-8", 403, "Forbidden", null,
                new ByteArrayInputStream(new byte[0]));
    }

    @Override public void onPageStarted(WebView view, String url, Bitmap favicon) {
        if (closed) return;
        microphone.cancelPending();
        if (!origin.contains(url)) {
            view.stopLoading();
            blocked();
            return;
        }
        loadingHome = url.equals(origin.address + "/");
        startTimeout();
    }

    @Override public void onPageCommitVisible(WebView view, String url) {
        if (closed) return;
        page.removeCallbacks(timeout);
        loadingHome = false;
        if (!origin.contains(url)) blocked();
    }

    @Override public void onReceivedSslError(WebView view, SslErrorHandler handler, SslError error) {
        handler.cancel();
        if (origin.contains(error.getUrl())) blocked();
    }

    @Override public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
        if (!request.isForMainFrame()) return;
        if (error.getErrorCode() == ERROR_FAILED_SSL_HANDSHAKE) blocked();
        else fail(R.string.connection_detail);
    }

    @Override public void onReceivedHttpError(WebView view, WebResourceRequest request, WebResourceResponse response) {
        if (request.isForMainFrame() && challenge == null) fail(R.string.server_error);
    }

    @Override public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
        fail(R.string.connection_detail);
        return true;
    }

    @Override public void onReceivedHttpAuthRequest(WebView view, HttpAuthHandler handler, String host, String realm) {
        if (closed || !loadingHome || challenge != null || !origin.host.equalsIgnoreCase(host)
                || !"Kiro demo".equals(realm)) {
            handler.cancel();
            return;
        }
        page.removeCallbacks(timeout);
        challenge = handler;
        EditText password = new EditText(activity);
        password.setHint(R.string.site_password);
        password.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        password.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
        password.setImeOptions(EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING);
        password.setSaveEnabled(false);
        authDialog = new AlertDialog.Builder(activity)
                .setTitle(R.string.site_password)
                .setMessage(activity.getString(R.string.site_prompt, origin.address))
                .setView(password)
                .setNegativeButton(android.R.string.cancel, (dialog, button) -> fail(R.string.server_error))
                .setOnCancelListener(dialog -> fail(R.string.server_error))
                .setPositiveButton(R.string.connect, (dialog, button) -> {
                    if (closed || challenge != handler || !loadingHome) return;
                    challenge = null;
                    authDialog = null;
                    startTimeout();
                    handler.proceed("kiro", password.getText().toString());
                    password.getText().clear();
                }).show();
    }

    private void startTimeout() {
        page.removeCallbacks(timeout);
        page.postDelayed(timeout, 35_000);
    }

    private void fail(int message) {
        if (!closed) activity.showProblem(page, R.string.connection_error, message);
    }

    private void blocked() {
        if (!closed) activity.showProblem(page, R.string.secure_error, R.string.secure_detail);
    }

    void close() {
        closed = true;
        page.removeCallbacks(timeout);
        if (authDialog != null) authDialog.dismiss();
        if (challenge != null) challenge.cancel();
    }
}
