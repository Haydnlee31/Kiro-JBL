package app.kiro.android;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.pm.PackageManager;
import android.view.View;
import android.webkit.PermissionRequest;
import android.webkit.WebChromeClient;
import android.webkit.WebView;
import android.widget.ProgressBar;
import android.widget.Toast;

final class MicrophoneClient extends WebChromeClient {
    private final Activity activity;
    private final WebView page;
    private final ServerOrigin origin;
    private final ProgressBar progress;
    private final int permissionId;
    private PermissionRequest pending;
    private AlertDialog prompt;
    private boolean resumed;
    private boolean granted;
    private boolean awaitingAndroid;
    private boolean approved;
    private boolean closed;

    MicrophoneClient(Activity activity, WebView page, ServerOrigin origin, ProgressBar progress, int permissionId) {
        this.activity = activity;
        this.page = page;
        this.origin = origin;
        this.progress = progress;
        this.permissionId = permissionId;
    }

    @Override public void onProgressChanged(WebView view, int percent) {
        if (closed) return;
        progress.setProgress(percent);
        progress.setVisibility(percent == 100 ? View.INVISIBLE : View.VISIBLE);
    }

    private boolean trusted(PermissionRequest request) {
        String[] resources = request.getResources();
        return !closed && resumed && !activity.isFinishing()
                && resources.length == 1 && PermissionRequest.RESOURCE_AUDIO_CAPTURE.equals(resources[0])
                && origin.contains(request.getOrigin().toString()) && origin.contains(page.getUrl());
    }

    @Override public void onPermissionRequest(PermissionRequest request) {
        if (!trusted(request) || pending != null || awaitingAndroid) {
            request.deny();
            return;
        }
        pending = request;
        if (granted && hasPermission()) {
            approve();
            return;
        }
        prompt = new AlertDialog.Builder(activity)
                .setTitle(R.string.microphone_title)
                .setMessage(activity.getString(R.string.microphone_detail, origin.address))
                .setNegativeButton(R.string.deny, (dialog, button) -> cancelPending())
                .setOnCancelListener(dialog -> cancelPending())
                .setPositiveButton(R.string.allow, (dialog, button) -> {
                    if (pending != request || !trusted(request)) {
                        cancelPending();
                    } else if (hasPermission()) {
                        approve();
                    } else {
                        awaitingAndroid = true;
                        activity.requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, permissionId);
                    }
                }).show();
    }

    private boolean hasPermission() {
        return activity.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED;
    }

    void permissionResult(int code, int[] results) {
        if (code != permissionId || !awaitingAndroid) return;
        awaitingAndroid = false;
        if (pending == null) return;
        if (results.length == 1 && results[0] == PackageManager.PERMISSION_GRANTED && hasPermission()) {
            approved = true;
            if (resumed) approve();
        } else {
            cancelPending();
            Toast.makeText(activity, R.string.denied, Toast.LENGTH_LONG).show();
        }
    }

    void setResumed(boolean resumed) {
        this.resumed = resumed;
        if (resumed && approved) approve();
    }

    private void approve() {
        PermissionRequest request = takePending();
        if (request == null) return;
        if (!trusted(request) || !hasPermission()) {
            request.deny();
            return;
        }
        granted = true;
        request.grant(new String[]{PermissionRequest.RESOURCE_AUDIO_CAPTURE});
    }

    boolean granted() {
        return granted;
    }

    @Override public void onPermissionRequestCanceled(PermissionRequest request) {
        if (request == pending) takePending();
    }

    private PermissionRequest takePending() {
        PermissionRequest request = pending;
        pending = null;
        approved = false;
        if (prompt != null) prompt.dismiss();
        prompt = null;
        return request;
    }

    void cancelPending() {
        PermissionRequest request = takePending();
        if (request != null) request.deny();
    }

    void close() {
        closed = true;
        cancelPending();
    }
}
