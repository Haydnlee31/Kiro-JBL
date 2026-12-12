# Kiro

Kiro helps patients and care teams message and call across English, Mandarin and Malay. A patient can see a translation alongside the original, ask for a callback or respond to an appointment offer. Staff review drafts and proposed changes before acting. Patients control what a linked caregiver can see.

**Try it with fictional information.** The practice clinic has no care team, does not monitor messages and cannot arrange real care. A private clinic deployment needs independent clinical, security and privacy review before use with real patients. Kiro is not an emergency service.

## Try a private practice clinic

From this checkout on macOS or Linux, with Docker Compose v2, Bash and OpenSSL installed:

```sh
./scripts/practice.sh
```

Open **[localhost:3017](http://localhost:3017)** once the services are ready. The first run builds the images. No cloud account, API keys, signup or `.env` file are needed. Ports `3017` and `8017` must be free.

1. Choose **Patient**, select Mandarin or Malay and press **Start practice**. Send the sample appointment request.
2. Use **View as** in the practice bar to switch to the nurse. Read the translation, check the original and send a reply. Switch back to see what the patient receives.
3. For a two-person call, choose **Pair device**. Open Kiro in a **private window or a different browser profile**, select **Use a pairing code**, and enter the code within five minutes. Allow the microphone on both sides and use headphones. Ordinary tabs share one sign-in.

Each new clinic gets its own sample records for two hours. Paired people share that clinic. Practice uses preset translations and simulated AI, not live transcription, generated voices or arbitrary translation. The microphone call between people is real. Press `Ctrl-C` in the terminal to stop the stack and remove its temporary database.

Already running a local development PostgreSQL server? Use the [source launcher](docs/testing.md) instead. For a small remote group, use the [HTTPS trial instructions](docs/operations.md#private-https-trial) on a separate host.

## Set up a clinic pilot

| Need | What to configure |
| --- | --- |
| Deploy Kiro | [Operations](docs/operations.md): one web service, one always-on API, one worker, PostgreSQL and an HTTPS reverse proxy. No Firebase project required. |
| Create accounts | [Provisioning](docs/provision.md): create the clinic, staff and patient logins; verify caregivers; transfer responsibility and revoke access. |
| Switch AI providers | [Providers](docs/providers.md): Gemini is the default. Supply approved keys and allowlist staff who can choose **Account and settings → Clinic AI provider → OpenAI**. Changes are clinic-wide, audited and never automatic failover. |
| Make calls | [LiveKit and direct WebRTC](docs/livekit.md): use a LiveKit Cloud project, self-host an SFU or configure a TURN relay. Both participants must opt in before AI captions start. |
| Install on Android | [Android](docs/android.md): build the Android 11+ client or run the **Android debug APK** workflow. Connect to your Kiro web origin. There is no built-in public server. |
| Offer appointments | [Calendar](docs/calendar.md): disabled by default in production. Optionally publish slots in Kiro’s own calendar; no external EHR writes. |
| Manage data | [Retention](docs/retention.md): understand transcript deletion, retained records and expired practice clinics. |

**Upgrading an older installation?** Read [voice retirement](docs/voice-retirement.md) before migrating. The new version uses stock voices only. Family companion chats are text-only. Removing the enrollment code does not delete copies at previous providers.

## Develop and verify

`apps/web` contains the Next.js client, `apps/android` the Android WebView host, `services/api` the FastAPI service and migrations, `services/worker` the background jobs and speech adapters, and `packages/contracts` the generated TypeScript API. Use [testing and troubleshooting](docs/testing.md) for setup, browser journeys, provider simulations and release checks.
