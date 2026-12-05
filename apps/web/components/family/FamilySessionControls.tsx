"use client";

import { useState } from "react";
import { familyApi, grantLabels, type FamilyAgent, type FamilyLink, type UiText } from "@/lib/family";
import { Button, Notice } from "../ui";

export function FamilySessionControls({
  agent,
  link,
  stopAudio,
  refresh,
  t,
}: {
  agent: FamilyAgent;
  link: FamilyLink;
  stopAudio: () => void;
  refresh: () => Promise<void>;
  t: UiText;
}) {
  const [expanded, setExpanded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const shared = grantLabels.filter(([key]) => link.grants[key]);

  async function withdraw(update: () => Promise<unknown>) {
    setBusy(true);
    setError("");
    try {
      await update();
    } catch (e) {
      setError(e instanceof Error ? e.message : t("Please try again.", "请重试。"));
    } finally {
      await refresh();
      setBusy(false);
    }
  }

  return (
    <div className="mb-2">
      <button
        type="button"
        aria-expanded={expanded}
        onClick={() => setExpanded(!expanded)}
        className="min-h-11 px-2 font-medium text-accent-ink underline underline-offset-4"
      >
        {t("Sharing & voice", "分享与语音")}
      </button>
      {expanded && (
        <div className="rounded-lg border border-line bg-surface p-3">
          <p>
            {shared.length
              ? t("Turn off a category at any time.", "您可以随时关闭分享项目。")
              : t("All sharing is off.", "所有分享均已关闭。")}
          </p>
          {shared.map(([key, en, cn]) => (
            <Button
              key={key}
              className="m-1"
              disabled={busy}
              onClick={() => void withdraw(() => familyApi.grants(link, { ...link.grants, [key]: false }))}
            >
              {t("Stop sharing", "停止分享")} · {t(en, cn)}
            </Button>
          ))}
          {agent.patient_voice_consent && (
            <Button
              size="lg"
              variant="danger"
              disabled={busy}
              onClick={() => {
                stopAudio();
                void withdraw(() => familyApi.voiceConsent(agent, false));
              }}
            >
              {t("Withdraw voice permission", "撤回声音许可")}
            </Button>
          )}
          {error && <Notice tone="danger">{error}</Notice>}
        </div>
      )}
    </div>
  );
}
