"use client";
import { useEffect, useState } from "react";
import { familyApi, type FamilyReview, type UiText } from "@/lib/family";
import { Button, Notice, Spinner, Switch } from "../ui";

export function FamilyRelease({
  sessionId,
  caregiver,
  t,
  onDone,
}: {
  sessionId: string;
  caregiver: string;
  t: UiText;
  onDone: () => void;
}) {
  const [data, setData] = useState<FamilyReview | null>(null),
    [recap, setRecap] = useState(false),
    [transcript, setTranscript] = useState(false),
    [busy, setBusy] = useState(false),
    [err, setErr] = useState("");
  useEffect(() => {
    let active = true;
    familyApi
      .review(sessionId)
      .then((v) => {
        if (active) {
          setData(v);
          setRecap(v.recap_shared);
          setTranscript(v.transcript_shared);
        }
      })
      .catch((e) => {
        if (active) setErr(e instanceof Error ? e.message : "");
      });
    return () => {
      active = false;
    };
  }, [sessionId]);
  return (
    <section className="rounded-xl border border-line bg-surface p-5 text-[17px]">
      <h2 className="text-title font-semibold">{t("Review before sharing", "分享前查看")}</h2>
      <p className="my-3 text-muted">
        {t(`Choose what ${caregiver} may see from this conversation.`, `选择允许${caregiver}查看的本次对话内容。`)}
      </p>
      {err && <Notice tone="warn">{err}</Notice>}
      {!data && !err && <Spinner label={t("Loading review", "正在加载")} />}
      {data?.can_share_recap && data.recap && (
        <div className="mb-4 rounded-lg bg-sunken p-4">
          <p className="mb-2 font-semibold">{t("Session recap", "对话摘要")}</p>
          <p className="mb-4 whitespace-pre-line">{data.recap}</p>
          <Switch size="lg" checked={recap} onChange={setRecap} label={t("Share this recap", "分享此摘要")} />
        </div>
      )}
      {data?.can_share_transcript && (
        <div className="mb-4">
          <details className="mb-3 rounded-md border border-line p-3">
            <summary className="cursor-pointer font-medium">
              {t("Read the full transcript", "查看完整对话")}
            </summary>
            <ol className="mt-3 grid gap-3">
              {data.transcript.map((v, index) => (
                <li key={index}>
                  <strong>{v.role === "patient" ? t("You", "您") : t("AI companion", "AI 陪伴助手")}</strong>
                  <p>{v.text}</p>
                </li>
              ))}
            </ol>
          </details>
          <Switch
            size="lg"
            checked={transcript}
            onChange={setTranscript}
            label={t("Share the full transcript", "分享完整对话")}
          />
        </div>
      )}
      {data && !data.can_share_recap && !data.can_share_transcript && (
        <p>{t("No recap or transcript can be shared for this session.", "本次对话未开启摘要或完整记录分享。")}</p>
      )}
      <div className="mt-5 flex flex-wrap gap-2">
        {data && (recap || transcript) && (
          <Button
            variant="primary"
            size="lg"
            loading={busy}
            onClick={async () => {
              setBusy(true);
              try {
                await familyApi.share(sessionId, recap, transcript, data.review_token);
                onDone();
              } catch (e) {
                setErr(e instanceof Error ? e.message : "");
              } finally {
                setBusy(false);
              }
            }}
          >
            {t("Share selected", "分享所选内容")}
          </Button>
        )}
        <Button size="lg" onClick={onDone} disabled={busy}>
          {t("Done", "完成")}
        </Button>
      </div>
    </section>
  );
}
