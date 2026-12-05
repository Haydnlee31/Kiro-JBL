"use client";
import { useEffect, useRef, useState } from "react";
import { ArrowRight, Check, Copy, Phone, Plus, UsersRound } from "lucide-react";
import { Button, Dialog, Notice, Spinner, Switch } from "../ui";
import { FamilyAvatar } from "./FamilyAvatar";
import {
  familyApi,
  grantLabels,
  type FamilyAgent,
  type FamilyHome,
  type FamilyInvite,
  type FamilyLink,
  type UiText,
  type VoiceCapabilities,
} from "@/lib/family";
import { ApiError } from "@/lib/api";
import type { CompanionSessionDetail } from "@kiro/contracts";

export function PatientFamilySettings({
  home,
  open,
  onClose,
  refresh,
  error,
  t,
  zh,
}: {
  home: FamilyHome | null;
  open: boolean;
  onClose: () => void;
  refresh: () => Promise<void>;
  error: string;
  t: UiText;
  zh: boolean;
}) {
  const [invite, setInvite] = useState<FamilyInvite | null>(null);
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState("");
  const liveCode =
    invite && home?.invitations.some((i) => i.id === invite.id) && Date.parse(invite.expires_at) > Date.now()
      ? invite
      : null;
  const active = home?.links.filter((l) => l.status === "active" || l.status === "pending") ?? [];
  const close = () => {
    setInvite(null);
    setCopied(false);
    setFailure("");
    onClose();
  };
  async function issue() {
    setBusy(true);
    setFailure("");
    try {
      const result = await familyApi.invite();
      await refresh();
      setInvite(result);
      setCopied(false);
    } catch (e) {
      setFailure(e instanceof Error ? e.message : "");
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog open={open} onClose={close} title={t("Family sharing", "家属分享")}>
      <div className="grid gap-5 text-[17px] leading-relaxed">
        <p>
          {t(
            "You choose who connects with you and what they can see.",
            "由您决定关联哪些家人，以及他们可以看到什么。",
          )}
        </p>
        {error && <Notice tone="danger">{error}</Notice>}
        {failure && <Notice tone="danger">{failure}</Notice>}
        {home && (
          <>
            <div className="rounded-lg bg-sunken p-4">
              <h3 className="text-lg font-semibold">{t("Invite a caregiver", "邀请家属")}</h3>
              <p className="mt-1 text-muted">
                {t(
                  "Give a one-time code to your caregiver. Confirm their name here after they enter it.",
                  "将一次性邀请码交给您信任的人。他们输入后，请在此确认其姓名。",
                )}
              </p>
              {liveCode && (
                <div className="my-3">
                  <p
                    className="break-all text-[25px] font-semibold tracking-wide nums"
                    data-testid="family-invitation-code"
                  >
                    {liveCode.code}
                  </p>
                  <Button
                    size="lg"
                    variant="ghost"
                    icon={copied ? <Check aria-hidden /> : <Copy aria-hidden />}
                    onClick={async () => {
                      try {
                        await navigator.clipboard.writeText(liveCode.code);
                        setCopied(true);
                      } catch {
                        setFailure(t("Copy the code shown above.", "请手动复制上方的邀请码。"));
                      }
                    }}
                  >
                    {copied ? t("Copied", "已复制") : t("Copy code", "复制邀请码")}
                  </Button>
                </div>
              )}
              <Button
                size="lg"
                className="mt-3"
                icon={<Plus aria-hidden />}
                onClick={() => void issue()}
                loading={busy}
              >
                {t("Create invitation code", "生成邀请码")}
              </Button>
              {home.invitations.map((i) => (
                <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-sm" key={i.id}>
                  <span>
                    {t("Expires", "有效至")}{" "}
                    {new Date(i.expires_at).toLocaleTimeString(zh ? "zh-SG" : "en-SG", {
                      hour: "2-digit",
                      minute: "2-digit",
                    })}
                  </span>
                  <Button
                    size="md"
                    variant="ghost"
                    onClick={async () => {
                      try {
                        await familyApi.cancelInvite(i.id);
                        await refresh();
                      } catch (e) {
                        setFailure(e instanceof Error ? e.message : "");
                      }
                    }}
                  >
                    {t("Cancel invitation", "撤销邀请")}
                  </Button>
                </div>
              ))}
            </div>
            {active.map((l) => (
              <PatientLink
                key={l.id}
                link={l}
                agent={home.agents.find((a) => a.link_id === l.id)}
                refresh={refresh}
                t={t}
              />
            ))}
          </>
        )}
        {!home && !error && <Spinner label={t("Loading family sharing", "正在加载家属分享")} />}
      </div>
    </Dialog>
  );
}
function PatientLink({
  link,
  agent,
  refresh,
  t,
}: {
  link: FamilyLink;
  agent?: FamilyAgent;
  refresh: () => Promise<void>;
  t: UiText;
}) {
  const [busy, setBusy] = useState(false),
    [err, setErr] = useState(""),
    [revoke, setRevoke] = useState(false);
  async function run(fn: () => Promise<unknown>) {
    setBusy(true);
    setErr("");
    try {
      await fn();
      await refresh();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "");
      await refresh();
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="border-t border-line pt-4">
      <h3 className="flex items-center gap-2 text-title font-semibold">
        <UsersRound aria-hidden size={22} />
        {link.caregiver_name}
      </h3>
      {link.caregiver_email && <p className="text-sm text-muted">{link.caregiver_email}</p>}
      {link.status === "pending" ? (
        <>
          <p className="my-3">
            {t(
              "Is this the person you invited? All sharing starts off.",
              "这是您邀请的人吗？所有分享初始都为关闭。",
            )}
          </p>
          <Button
            size="lg"
            variant="primary"
            loading={busy}
            onClick={() => void run(() => familyApi.confirm(link))}
          >
            {t("Confirm connection", "确认关联")}
          </Button>
        </>
      ) : (
        <>
          <p className="mt-2 text-muted">
            {t(
              "Changes apply to this caregiver. New sharing starts from the moment you allow it.",
              "此处的选择只适用于这位家属。新分享从您开启时生效。",
            )}
          </p>
          <div className="my-4 divide-y divide-line">
            {grantLabels.map(([k, en, cn]) => (
              <Switch
                key={k}
                className="py-3"
                checked={!!link.grants[k]}
                disabled={busy}
                labelPosition="start"
                size="lg"
                label={t(en, cn)}
                onChange={(v) => void run(() => familyApi.grants(link, { ...link.grants, [k]: v }))}
              />
            ))}
          </div>
          {agent && (agent.patient_voice_consent || (agent.voice_kind === "personal" && agent.voice_status === "ready")) && (
            <Switch
              labelPosition="start"
              checked={agent.patient_voice_consent}
              label={t("Allow this companion voice", "允许使用此助手声音")}
              description={t("You can still type with voice turned off.", "关闭语音后，您仍可以打字。")}
              size="lg"
              disabled={busy}
              onChange={(v) => void run(() => familyApi.voiceConsent(agent, v))}
            />
          )}
        </>
      )}
      {revoke ? (
        <div className="mt-4 rounded-md bg-danger-soft p-4">
          <p>
            {t(
              "End sharing, stop this companion and delete its family voice?",
              "要停止分享、停用此助手并删除家属声音吗？",
            )}
          </p>
          <div className="mt-3 flex flex-wrap gap-2">
            <Button onClick={() => setRevoke(false)}>{t("Keep connection", "保留关联")}</Button>
            <Button variant="destructive" loading={busy} onClick={() => void run(() => familyApi.revoke(link))}>
              {t("End connection", "解除关联")}
            </Button>
          </div>
        </div>
      ) : (
        <Button variant="ghost" className="mt-3" size="lg" onClick={() => setRevoke(true)}>
          {link.status === "pending" ? t("Decline request", "拒绝请求") : t("End this connection", "解除此关联")}
        </Button>
      )}
      {err && <Notice tone="danger">{err}</Notice>}
    </section>
  );
}

export function FamilyChoices({
  home,
  onSelect,
  t,
}: {
  home: FamilyHome | null;
  onSelect: (id: string) => void;
  t: UiText;
}) {
  const agents =
    home?.agents.filter((a) => a.enabled && home.links.some((l) => l.id === a.link_id && l.status === "active")) ??
    [];
  if (!agents.length) return null;
  return (
    <div className="grid gap-2">
      {agents.map((a) => (
        <button
          type="button"
          key={a.id}
          data-testid="family-agent-entry"
          onClick={() => onSelect(a.id)}
          className="flex min-h-[68px] items-center gap-3 rounded-2xl border border-line bg-surface px-4 py-3 text-left hover:bg-sunken"
        >
          <FamilyAvatar size={37} />
          <span className="min-w-0 flex-1">
            <strong className="block break-words text-[18px]">{a.name}</strong>
            <span className="block text-[15px] text-muted">
              {t("Family AI companion", "家属 AI 陪伴助手")} · {a.caregiver_name}
            </span>
          </span>
          <ArrowRight aria-hidden size={18} />
        </button>
      ))}
    </div>
  );
}
export function FamilyStart({
  language,
  agent,
  link,
  caps,
  t,
  onClose,
  onStart,
  onChanged,
  onCallNurse,
}: {
  agent: FamilyAgent;
  link: FamilyLink;
  caps: VoiceCapabilities | null;
  language: string;
  t: UiText;
  onClose: () => void;
  onStart: (d: CompanionSessionDetail) => void;
  onChanged: () => Promise<void>;
  onCallNurse: () => void;
}) {
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const open = useRef(true);
  useEffect(() => {
    open.current = true;
    return () => { open.current = false; };
  }, [agent.id]);
  const dialect = false;
  const voiceReady = (language === "en" || language === "zh") && agent.voice_kind === "personal" && agent.voice_status === "ready" && caps?.mode === "live";
  const permitted = grantLabels.filter(([k]) => link.grants[k]);
  async function start(voice: boolean) {
    setBusy(true);
    setErr("");
    try {
      const d = await familyApi.start(link, agent, voice);
      if (open.current) onStart(d);
    } catch (e) {
      if (!open.current) return;
      setErr(
        e instanceof ApiError && e.code === "different_companion_active"
          ? t(
              "Finish your current companion session before switching companions.",
              "请先结束目前的陪伴对话，再更换助手。",
            )
          : e instanceof Error
            ? e.message
            : "",
      );
      await onChanged();
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog open onClose={() => { open.current = false; onClose(); }} title={agent.name}>
      <div className="grid gap-5 text-[17px] leading-relaxed">
        <div className="flex items-start gap-3">
          <FamilyAvatar size={48} />
          <p>
            {voiceReady
              ? t(
                  `I’m an AI companion. If you choose voice, you’ll hear a computer-made version of ${agent.caregiver_name}’s voice.`,
                  `我是 AI 陪伴助手。如果您选择语音，会听到电脑合成的${agent.caregiver_name}的声音。`,
                )
              : dialect ? t(
                  `I’m an AI companion created by ${agent.caregiver_name}. We’ll chat by text in Mandarin.`,
                  `我是${agent.caregiver_name}创建的 AI 陪伴助手。我们会用华语文字聊天。`,
                ) : t(
                  `I’m an AI companion created by ${agent.caregiver_name}. You can chat with me by text.`,
                  `我是${agent.caregiver_name}创建的 AI 陪伴助手。您可以和我打字聊天。`,
                )}
          </p>
        </div>
        <div className="rounded-lg bg-sunken p-4">
          <h3 className="font-semibold">
            {t(`What ${agent.caregiver_name} can see`, `${agent.caregiver_name}能看到什么`)}
          </h3>
          {permitted.length ? (
            <>
              <ul className="mt-2 list-disc pl-5">
                {permitted.map(([k, en, cn]) => (
                  <li key={k}>{t(en, cn)}</li>
                ))}
              </ul>
              {(link.grants.summaries || link.grants.transcripts) && (
                <p className="mt-2">
                  {link.grants.summaries && link.grants.transcripts
                    ? t("After this chat, you can share its recap, its full transcript, both, or neither.", "聊天结束后，您可以选择分享摘要、完整记录、两者都分享或都不分享。")
                    : link.grants.summaries
                      ? t("After this chat, you can read the recap and decide whether to share it.", "聊天结束后，您可以先阅读摘要，再决定是否分享。")
                      : t("After this chat, you can read the full transcript and decide whether to share it.", "聊天结束后，您可以先阅读完整对话，再决定是否分享。")}
                </p>
              )}
            </>
          ) : (
            <p className="mt-1">
              {t(
                "You haven’t shared any categories. This caregiver cannot see this chat.",
                "您没有开启任何分享。这位家属无法查看这次聊天。",
              )}
            </p>
          )}
        </div>
        <p className="text-[16px] text-muted">
          {t(
            "Your clinic can review this chat and check-ins. Urgent concerns go to staff. AI services process your words to respond.",
            "护理团队可以查看聊天和日常记录。紧急情况会提醒医护人员。人工智能服务会处理您的话以作出回应。",
          )}
        </p>
        {voiceReady && (
          <>
            <p className="text-[15px] text-muted">
              {t(
                "For voice, Inworld receives the AI’s reply to produce the sound.",
                "如使用语音，Inworld 会接收 AI 的回复以生成声音。",
              )}
            </p>
            <Switch
              size="lg"
              checked={agent.patient_voice_consent}
              disabled={busy}
              label={t(
                `Allow this AI to use ${agent.caregiver_name}’s voice`,
                `允许此 AI 使用${agent.caregiver_name}的声音`,
              )}
              onChange={async (v) => {
                setBusy(true);
                setErr("");
                try {
                  await familyApi.voiceConsent(agent, v);
                  await onChanged();
                } catch (e) {
                  setErr(e instanceof Error ? e.message : "");
                } finally {
                  setBusy(false);
                }
              }}
            />
          </>
        )}
        {err && <Notice tone="danger">{err}</Notice>}
        {voiceReady && (
          <Button
            variant="primary"
            size="xl"
            disabled={!agent.patient_voice_consent || busy}
            onClick={() => void start(true)}
          >
            {t("Start voice chat", "开始语音聊天")}
          </Button>
        )}
        <Button
          size="xl"
          variant={voiceReady ? "secondary" : "primary"}
          loading={busy}
          onClick={() => void start(false)}
        >
          {t("Start text chat", "开始文字聊天")}
        </Button>
        <Button size="lg" variant="ghost" icon={<Phone aria-hidden />} onClick={() => { open.current = false; onCallNurse(); }}>
          {t("Call nurse", "呼叫护士")}
        </Button>
      </div>
    </Dialog>
  );
}
