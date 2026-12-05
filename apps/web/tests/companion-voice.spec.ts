import { expect, test } from "@playwright/test";
import { companionCallStatus } from "../lib/companion";

const connected = {
  state: "connected", agentAudio: "ready", playbackBlocked: false,
  micReady: true, micError: null, muted: false,
} as const;

test("the room alone cannot report listening or speaking", () => {
  expect(companionCallStatus({ ...connected, agentAudio: "waiting" }, "starting", "listening")).toBe("waiting-for-agent");
  expect(companionCallStatus({ ...connected, agentAudio: "delayed" }, "live", "speaking")).toBe("agent-delayed");
  expect(companionCallStatus(connected, "live", "idle")).toBe("listening");
});

test("listening requires a live microphone and healthy voice service", () => {
  expect(companionCallStatus({ ...connected, micReady: false }, "live", "idle")).toBe("waiting-for-mic");
  expect(companionCallStatus({ ...connected, micError: "denied" }, "live", "listening")).toBe("mic-off");
  expect(companionCallStatus({ ...connected, muted: true }, "live", "listening")).toBe("mic-off");
  expect(companionCallStatus({ ...connected, muted: true }, "live", "speaking")).toBe("speaking");
  expect(companionCallStatus({ ...connected, playbackBlocked: true }, "live", "speaking")).toBe("sound-blocked");
  expect(companionCallStatus(connected, "degraded", "listening")).toBe("voice-trouble");
});
