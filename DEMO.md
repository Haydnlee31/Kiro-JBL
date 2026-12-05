# Kiro — Judge Demo Guide

**Live App:** https://kiro-web-439556970557.asia-southeast1.run.app

This walkthrough takes **~5 minutes** and demonstrates Kiro's live bilingual nurse calling, real-time translation, clinical copilot, voice companion, and optional **Clone My Voice** replication.

---

## Setup (2 Devices or 2 Browser Profiles)

To experience a live call between a Mandarin-speaking patient and an English-speaking nurse, open the live URL on **two devices** (e.g., two phones, or a laptop + phone) — or two separate browser profiles (e.g., Chrome + Incognito):

| Device / Window | Account to Click on `/login` | Role & Language |
|---|---|---|
| **Device A** | **Mdm Lim** (`patient.lin@demo.kiro`) | Patient · Mandarin (`zh`) |
| **Device B** | **Nurse Aisha** (`nurse.aisha@demo.kiro`) | Nurse · English (`en`) |

> Password for all demo accounts is `kiro-demo`, or simply tap the one-click account button on `/login`.
> Allow **Microphone** access on both devices when prompted.

---

## 1. Live Bilingual Call & Real-Time Translation (Core Demo)

1. **Place the call:**
   - On **Device A (Mdm Lim)**, tap **Call Nurse Aisha** (or on **Device B (Nurse Aisha)**, select **Mdm Lim** from the patient list and tap **Call**).
   - On the other device, tap **Accept**.
2. **Turn on Live Captions (mutual consent):**
   - Tap **Turn on live captions** on **both** devices. Captions and translation only activate once both participants consent.
3. **Turn on Kiro's Interpreter Voice ("Hear Kiro"):**
   - Tap **Hear Kiro** on either or both devices. Kiro will softly duck the original speaker's voice and read the translated caption privately into your ear.
4. **Speak in your own language:**
   - On **Device A (Mdm Lim)**, speak in **Mandarin**, for example:
     > *"你好，我最近早上起床的时候有点头晕，下周四下午三点可以复诊吗？"*
   - On **Device B (Nurse Aisha)**, watch the Mandarin caption + English translation appear live and listen to Kiro speak the English translation.
   - Now reply on **Device B (Nurse Aisha)** in **English**, for example:
     > *"Thanks for telling me, Mdm Lim. Thursday at 3 pm works — please keep taking Medicine A after breakfast."*
   - On **Device A (Mdm Lim)**, watch the Mandarin translation appear and hear Kiro speak it in Mandarin.

> **Tip for noisy rooms:** Tap the **"Done speaking"** button right on the call screen as soon as you finish a sentence. This immediately commits your turn for translation instead of waiting for background silence.

---

## 2. Clinical Copilot (Nurse View)

While on the call (or right after hanging up), look at **Device B (Nurse Aisha)**:

- **Rolling Insights & Summary:** Kiro summarizes key symptoms, medication notes, and follow-up items for the clinician.
- **Appointment Suggestions:** Mentioning a follow-up date/time during the call triggers a staff-only appointment suggestion that Nurse Aisha can approve and send to Mdm Lim in one tap.
- **Human-Reviewed Drafts:** Nurse Aisha can generate a bilingual follow-up message draft; nothing is sent to Mdm Lim until the nurse reviews and taps **Send**.

---

## 3. Kiro Companion (Solo Patient Voice Check-In)

1. End the nurse call.
2. On **Device A (Mdm Lim)**, tap **Talk to Kiro** to start a solo voice check-in in Mandarin.
3. Speak naturally (or tap **Done speaking** after a sentence) — Kiro responds warmly in Mandarin, tracks daily well-being check-ins, and surfaces any clinical concerns for Nurse Aisha.

---

## 4. Optional: Clone My Voice (Gemini Voice Replication)

Want Kiro to translate in **your own voice** instead of a default voice?

1. **Open Voice Cloning:**
   - On **Device A (Mdm Lim)**, tap the **Clone my voice** card right on the home screen.
   - Or on **Device B (Nurse Aisha)**, tap the **Clone my voice** pill in the top bar.
2. **Record & Clone:**
   - Read the short on-screen prompt aloud (~10–15 seconds) and tap **Create my Kiro voice**.
   - Tap **Preview** to hear your replicated voice.
3. **Test it live:**
   - Start a call between Mdm Lim and Nurse Aisha with **Live captions** and **Hear Kiro** enabled.
   - When the person who cloned their voice speaks, the listener hears the translation spoken in the speaker's own replicated voice!

---

## All Demo Accounts

| Name | Role | Language | Email | Password |
|---|---|---|---|---|
| **Mdm Lim** | Patient | Mandarin (`zh`) | `patient.lin@demo.kiro` | `kiro-demo` |
| **Mr Tan** | Patient | English (`en`) | `patient.tan@demo.kiro` | `kiro-demo` |
| **Puan Siti** | Patient | Malay (`ms`) | `patient.siti@demo.kiro` | `kiro-demo` |
| **Nurse Aisha** | Nurse | English (`en`) | `nurse.aisha@demo.kiro` | `kiro-demo` |
| **Dr Chen** | Doctor | English (`en`) | `doctor.chen@demo.kiro` | `kiro-demo` |

---

## Quick Troubleshooting

- **No sound / mic icon crossed out:** Ensure both browsers granted Microphone permission (tap the padlock icon in the address bar) and tap once on the screen to unlock mobile audio playback.
- **Strict venue / public Wi-Fi:** Some guest or conference Wi-Fi networks enable *client/AP isolation* that blocks direct peer-to-peer WebRTC audio between two devices on the same Wi-Fi. If the screen shows a network-blocked banner, switch one device to mobile data (4G/5G) or a mobile hotspot.
