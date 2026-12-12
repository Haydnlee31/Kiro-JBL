# Kiro for Android

Kiro runs the patient, caregiver and staff web app inside an Android system WebView. The APK does not include a clinic, database, login, media server or provider credentials. You need **Android 11 or newer**, an up-to-date Android System WebView and a running Kiro web server. Use test accounts and synthetic data with a debug build.

## Install and connect

The local debug APK is `apps/android/app/build/outputs/apk/debug/app-debug.apk`. Build it below if it is missing; APKs and signing keys stay out of Git. With Android platform-tools on your path and an authorized test device or emulator attached, run from the repository root:

```sh
adb devices
adb install -r apps/android/app/build/outputs/apk/debug/app-debug.apk
adb shell am start -n app.kiro.android.debug/app.kiro.android.MainActivity
```

If using a phone without `adb`, transfer the APK from a trusted build to the phone, open it and follow Android’s installer prompts. Different machines and CI runs may use different debug signing keys. Android will not replace an installed app signed with a different key. Prefer rebuilding with the original key; uninstalling first discards this installation’s local data.

1. Enter the **Next.js web origin**, e.g. `https://kiro.example.org`, not the FastAPI or LiveKit URL. Supply only the scheme, hostname and optional port. Verify the hostname with the operator before connecting. There is no built-in public instance.
2. Tap **Connect**. If the web operator enabled the optional Kiro demo password, enter it first. Then use your usual Kiro account. The native bar shows the selected server. **Server → Reload** reopens its home page.
3. Start a call or Companion. Check the origin in the microphone prompt, then grant Android microphone access while using the app. Denying access leaves non-voice features available. If Android stops prompting, review **Settings → Apps → Kiro → Permissions → Microphone**.
4. Keep Kiro visible during calls. After microphone access has been granted, leaving the app or locking the phone closes that WebView to stop capture, including any live session. On return, tap **Reopen Kiro** and rejoin if needed. There is no background calling service, incoming-call push or offline copy of clinical records.
5. To change servers, sign out in Kiro first, then choose **Server → Change server → Disconnect**. This removes local cookies and web storage; it is not a server-side logout. A failed page load offers **Try again** and **Change server** without requiring a reinstall.

## Local emulator or USB test phone

For the isolated practice clinic, start `./scripts/practice.sh` or `uv run --frozen python scripts/local.py practice` on the host. Enable USB debugging on your test phone, authorize your own workstation, then run from the repository root:

```sh
adb install -r apps/android/app/build/outputs/apk/debug/app-debug.apk
adb reverse tcp:3017 tcp:3017
adb reverse tcp:8017 tcp:8017
```

Enter **`http://localhost:3017`** manually in the debug app. Start practice, or use the pairing code from a different browser to join the same clinic. Run `adb reverse --remove tcp:3017` and `adb reverse --remove tcp:8017` when finished.

Alternatively, start the synthetic development stack (`./scripts/dev.sh`) on the host. The web app listens on `3000` and proxies `/api` to FastAPI on `8000`. The API’s `WEB_ORIGIN` must be `http://localhost:3000` and its `WS_PUBLIC_URL` must resolve to `ws://localhost:8000` **from the Android device**. Forward both ports:

```sh
adb reverse tcp:3000 tcp:3000
adb reverse tcp:8000 tcp:8000
adb reverse --list
```

In the debug app tap **Use local test server → Connect** or enter `http://localhost:3000`. Use `adb -s SERIAL` before `reverse` and `install` when multiple devices are attached. Repeat port forwarding after reconnecting the device. `localhost` preserves the browser’s secure-context exception for microphone capture and the server’s exact origin check. Do not substitute `10.0.2.2`, a LAN HTTP address or an untrusted certificate. Release builds accept HTTPS only.

For an HTTPS instance use a certificate valid for the configured name and trusted by Android. The Next.js `/api` rewrite must point to the correct API. Set the API’s `WEB_ORIGIN` to that exact HTTPS origin and advertise a device-reachable `wss://` address for events, assist and signaling. A successful login alone does not verify the WebSocket route.

## Calls and session handling

Kiro signs in via its existing first-party `/api` requests. The WebView keeps the HttpOnly session cookie in its own profile. CSRF, session renewal, event tickets, media tokens and sign-out remain web/server responsibilities. Native code does not read cookies, intercept credentials from the login page, inject JavaScript or provide a JavaScript bridge.

The web app chooses the call transport from the authenticated media response. For LiveKit, configure `CALL_MEDIA_PROVIDER=livekit` and `LIVEKIT_URL=wss://…` on the API, with `LIVEKIT_API_KEY` and `LIVEKIT_API_SECRET` **only on the server**. Use a reachable LiveKit endpoint and media network path. If using a local `ws://localhost:7880` development endpoint, also reverse `tcp:7880`; `adb reverse` forwards TCP signaling, **not** WebRTC UDP media. Both callers still need reachable ICE candidates or a usable relay. Direct WebRTC also needs a working network path between peers.

The app pins web navigation and microphone permission to the chosen scheme, host and effective port, not to a static certificate. Android validates TLS. Off-site page navigation, pop-ups, file/content access, third-party cookies, mixed content and non-microphone web permissions are blocked. A deliberate tap on a numeric `tel:` link opens the system dialer without placing a call. HTTPS subresources and browser media connections are distinct from top-level navigation; only connect to a trusted Kiro deployment. Android backups, screenshots and WebView debugging are disabled. A debuggable APK is not a production distribution.

## Build from source

Use JDK 21, Android SDK Platform 36, Build Tools 35.0.0 and platform-tools. Provision them using Android Studio’s SDK Manager under your own SDK terms. Point `ANDROID_HOME` at that SDK or set `sdk.dir` in the ignored `apps/android/local.properties`. The checked-in Gradle 8.11.1 wrapper verifies its distribution checksum. SDK auto-download is off. No Node, Python, Android app secrets or running Kiro service is required to build.

```sh
cd apps/android
./gradlew --no-daemon :app:testDebugUnitTest :app:assembleDebug
"$ANDROID_HOME/build-tools/35.0.0/apksigner" verify --verbose app/build/outputs/apk/debug/app-debug.apk
./gradlew --no-daemon :app:assembleRelease
```

On Windows use `gradlew.bat`. The debug package is `app.kiro.android.debug`; release uses `app.kiro.android` and is unsigned until the distributor provides signing. Alternatively, run **Actions → Android debug APK → Run workflow** on GitHub and extract `app-debug.apk` from `kiro-android-debug`. The workflow only uploads the verified debug package, not a hosted instance or release key.

## Device smoke test

- Try an invalid address and an unreachable server; confirm the native retry and server-change controls work. Check that a certificate error cannot be bypassed.
- Sign in, reopen Kiro and confirm the same account is present. Sign out and verify Back does not reveal an authenticated screen. Repeat on another role.
- Use two separate accounts on two devices. Test both directions of a real voice call, mute/unmute, speaker or headset playback, captions, Companion and call end. Repeat against a LiveKit-enabled API. Confirm Android’s recording indicator clears after ending or backgrounding a call.
- Deny the microphone, then retry after granting it. Interrupt connectivity and reconnect. Check the browser origin, WebSocket address and ICE/TURN reachability separately if voice fails.

The JVM tests exercise origin parsing, native setup and retry, navigation blocking, permission cancellation and resume, background teardown and cookie removal. Robolectric does not run a real Chromium media engine; physical-device or emulator testing is still required for microphones, audio routing and live media.
