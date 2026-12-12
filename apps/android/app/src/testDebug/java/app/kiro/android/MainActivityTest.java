package app.kiro.android;

import static android.webkit.PermissionRequest.RESOURCE_AUDIO_CAPTURE;
import static android.webkit.PermissionRequest.RESOURCE_VIDEO_CAPTURE;
import static org.junit.Assert.*;
import static org.robolectric.Shadows.shadowOf;

import android.Manifest;
import android.app.AlertDialog;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Looper;
import android.view.View;
import android.view.WindowManager;
import android.webkit.CookieManager;
import android.webkit.PermissionRequest;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.TextView;

import java.time.Duration;
import java.util.Map;

import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.android.controller.ActivityController;
import org.robolectric.annotation.Config;
import org.robolectric.shadows.ShadowAlertDialog;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = {30, 35})
public class MainActivityTest {
    private static final String SITE = "https://clinic.example";
    private ActivityController<MainActivity> controller;
    private MainActivity activity;
    private FrameLayout browser;

    @Before public void launch() {
        controller = Robolectric.buildActivity(MainActivity.class).setup();
        activity = controller.get();
        browser = activity.findViewById(R.id.browser);
    }

    @After public void close() {
        controller.close();
    }

    private WebView connect(String address) {
        ((EditText) activity.findViewById(R.id.address)).setText(address);
        activity.findViewById(R.id.primary).performClick();
        return (WebView) browser.getChildAt(0);
    }

    @Test public void requiresAnExplicitValidServerAndUsesHardenedSettings() {
        assertEquals(0, browser.getChildCount());
        assertNull(connect("http://clinic.example"));
        WebView page = connect(SITE);
        assertEquals(SITE + "/", page.getUrl());
        assertTrue((activity.getWindow().getAttributes().flags & WindowManager.LayoutParams.FLAG_SECURE) != 0);
        WebSettings settings = page.getSettings();
        assertTrue(settings.getJavaScriptEnabled());
        assertTrue(settings.getDomStorageEnabled());
        assertFalse(settings.getMediaPlaybackRequiresUserGesture());
        assertFalse(settings.getAllowContentAccess());
        assertFalse(settings.getAllowFileAccess());
        assertEquals(WebSettings.MIXED_CONTENT_NEVER_ALLOW, settings.getMixedContentMode());
    }

    @Test public void blocksOffsiteNavigationsIncludingPostRequestsAndRedirects() {
        WebView page = connect(SITE);
        WebResourceRequest request = new WebResourceRequest() {
            @Override public Uri getUrl() { return Uri.parse(SITE + ".evil/sign-in"); }
            @Override public boolean isForMainFrame() { return true; }
            @Override public boolean isRedirect() { return true; }
            @Override public boolean hasGesture() { return true; }
            @Override public String getMethod() { return "POST"; }
            @Override public Map<String, String> getRequestHeaders() { return Map.of(); }
        };
        assertTrue(page.getWebViewClient().shouldOverrideUrlLoading(page, request));
        assertEquals(403, page.getWebViewClient().shouldInterceptRequest(page, request).getStatusCode());
        page.getWebViewClient().onPageStarted(page, request.getUrl().toString(), null);
        assertTrue(shadowOf(page).wasDestroyCalled());
        assertEquals(0, browser.getChildCount());
    }

    @Test public void timeoutReplacesThePageAndRetryUsesOnlyTheSavedOrigin() {
        WebView page = connect(SITE);
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(36));
        assertTrue(shadowOf(page).wasDestroyCalled());
        assertEquals(View.VISIBLE, activity.findViewById(R.id.panel).getVisibility());
        activity.findViewById(R.id.primary).performClick();
        assertEquals(SITE + "/", ((WebView) browser.getChildAt(0)).getUrl());
    }

    @Test public void microphoneRequiresAnExactOriginAudioOnlyAndExplicitConsent() {
        shadowOf(activity.getApplication()).grantPermissions(Manifest.permission.RECORD_AUDIO);
        WebView page = connect(SITE);
        Capture foreign = new Capture("https://other.example", RESOURCE_AUDIO_CAPTURE);
        Capture camera = new Capture(SITE, RESOURCE_AUDIO_CAPTURE, RESOURCE_VIDEO_CAPTURE);
        Capture audio = new Capture(SITE, RESOURCE_AUDIO_CAPTURE);
        page.getWebChromeClient().onPermissionRequest(foreign);
        page.getWebChromeClient().onPermissionRequest(camera);
        assertTrue(foreign.denied && camera.denied);
        page.getWebChromeClient().onPermissionRequest(audio);
        assertNull(audio.allowed);
        ShadowAlertDialog.getLatestAlertDialog().getButton(AlertDialog.BUTTON_POSITIVE).performClick();
        shadowOf(Looper.getMainLooper()).idle();
        assertArrayEquals(new String[]{RESOURCE_AUDIO_CAPTURE}, audio.allowed);
        controller.pause().stop();
        assertTrue(shadowOf(page).wasDestroyCalled());
        assertEquals(activity.getString(R.string.audio_stopped),
                ((TextView) activity.findViewById(R.id.title)).getText().toString());
    }

    @Test public void navigationCancelsAnOutstandingMicrophonePrompt() {
        WebView page = connect(SITE);
        Capture audio = new Capture(SITE, RESOURCE_AUDIO_CAPTURE);
        page.getWebChromeClient().onPermissionRequest(audio);
        AlertDialog dialog = ShadowAlertDialog.getLatestAlertDialog();
        page.getWebViewClient().onPageStarted(page, SITE + "/login", null);
        assertFalse(dialog.isShowing());
        assertTrue(audio.denied);
        assertNull(audio.allowed);
    }

    @Test public void systemPermissionResultWaitsForTheSamePageToResume() {
        shadowOf(activity.getApplication()).denyPermissions(Manifest.permission.RECORD_AUDIO);
        WebView page = connect(SITE);
        Capture audio = new Capture(SITE, RESOURCE_AUDIO_CAPTURE);
        page.getWebChromeClient().onPermissionRequest(audio);
        clickDialog(AlertDialog.BUTTON_POSITIVE);
        var request = shadowOf(activity).getLastRequestedPermission();
        assertArrayEquals(new String[]{Manifest.permission.RECORD_AUDIO}, request.requestedPermissions);
        controller.pause();
        shadowOf(activity.getApplication()).grantPermissions(Manifest.permission.RECORD_AUDIO);
        activity.onRequestPermissionsResult(request.requestCode, request.requestedPermissions,
                new int[]{PackageManager.PERMISSION_GRANTED});
        assertNull(audio.allowed);
        controller.resume();
        assertArrayEquals(new String[]{RESOURCE_AUDIO_CAPTURE}, audio.allowed);
    }

    @Test public void changingServersDropsThePageAndItsCookiesBeforeReconnecting() {
        WebView page = connect(SITE);
        CookieManager cookies = CookieManager.getInstance();
        cookies.setCookie(SITE, "session=testing");
        assertNotNull(cookies.getCookie(SITE));
        activity.findViewById(R.id.server).performClick();
        clickDialog(AlertDialog.BUTTON_NEUTRAL);
        clickDialog(AlertDialog.BUTTON_POSITIVE);
        assertTrue(shadowOf(page).wasDestroyCalled());
        assertNull(cookies.getCookie(SITE));
        assertEquals("https://other.example/", connect("https://other.example").getUrl());
    }

    private static void clickDialog(int button) {
        ShadowAlertDialog.getLatestAlertDialog().getButton(button).performClick();
        shadowOf(Looper.getMainLooper()).idle();
    }

    private static final class Capture extends PermissionRequest {
        private final Uri origin;
        private final String[] resources;
        private String[] allowed;
        private boolean denied;

        Capture(String origin, String... resources) {
            this.origin = Uri.parse(origin);
            this.resources = resources;
        }

        @Override public Uri getOrigin() { return origin; }
        @Override public String[] getResources() { return resources; }
        @Override public void grant(String[] resources) { allowed = resources; }
        @Override public void deny() { denied = true; }
    }
}
