"use client";
import { useState } from "react";
import { FamilyAvatar } from "./FamilyAvatar";
import { Button, Dialog, Field, Input, Notice, Switch } from "../ui";
import { ApiError } from "@/lib/api";
import {
  familyApi,
  type FamilyAgent,
  type FamilyLink,
  type UiText,
  type VoiceCapabilities,
} from "@/lib/family";
import { VoiceStudio } from "./VoiceStudio";

export function CreateAgent({
  link,
  refresh,
  t,
}: {
  link: FamilyLink;
  refresh: () => Promise<void>;
  t: UiText;
}) {
  const [name, setName] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <form
      className="grid gap-4 rounded-xl bg-sunken p-5 sm:p-6"
      onSubmit={async (event) => {
        event.preventDefault();
        if (busy) return;
        setBusy(true);
        setErr("");
        try {
          await familyApi.createAgent(link, name.trim());
          await refresh();
        } catch (e) {
          setErr(e instanceof Error ? e.message : t("Could not create this companion.", "无法创建此助手。"));
        } finally {
          setBusy(false);
        }
      }}
    >
      <FamilyAvatar size={45} />
      <p className="max-w-md leading-relaxed text-muted">
        {t(
          `Give the AI a name. ${link.patient_name} decides when to chat with it.`,
          `为 AI 助手起个名字。${link.patient_name}可自行选择何时与它聊天。`,
        )}
      </p>
      <Field label={t("Companion name", "助手名称")} htmlFor="agent-name">
        <Input
          id="agent-name"
          maxLength={80}
          required
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
      </Field>
      {err && <Notice tone="danger">{err}</Notice>}
      <Button
        variant="primary"
        type="submit"
        className="justify-self-start"
        loading={busy}
        disabled={!name.trim()}
      >
        {t("Create companion", "创建助手")}
      </Button>
    </form>
  );
}

export function AgentManager({
  agent,
  caps,
  t,
  zh,
  refresh,
}: {
  agent: FamilyAgent;
  caps: VoiceCapabilities | null;
  t: UiText;
  zh: boolean;
  refresh: () => Promise<void>;
}) {
  const [panel, setPanel] = useState<"manage" | "remove-voice" | "remove-agent" | null>(null);
  const [edit, setEdit] = useState<{ base: FamilyAgent; name: string } | null>(null);
  const [reviewed, setReviewed] = useState<FamilyAgent | null>(null);
  const name = edit?.name ?? agent.name;
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  async function act(fn: () => Promise<unknown>, next: typeof panel = null) {
    setBusy(true);
    setErr("");
    try {
      await fn();
      await refresh();
      setPanel(next);
    } catch (e) {
      if (e instanceof ApiError && (e.status === 404 || e.status === 409)) {
        await refresh();
        setEdit(null);
        setReviewed(null);
        setPanel("manage");
        setErr(
          t(
            "The companion settings changed. Review them and try again.",
            "助手设置已更改，请重新确认后再试。",
          ),
        );
      } else {
        setErr(e instanceof Error ? e.message : t("Could not save changes.", "无法保存更改。"));
      }
    } finally {
      setBusy(false);
    }
  }
  const deleteVoice = panel === "remove-voice";
  const personal = reviewed?.voice_kind === "personal";
  const removableVoice = ["ready", "paused", "enrolling"].includes(agent.voice_status);
  return (
    <>
      <VoiceStudio
        agent={agent}
        caps={caps}
        t={t}
        zh={zh}
        refresh={refresh}
        onManage={() => {
          setEdit(null);
          setReviewed(null);
          setErr("");
          setPanel("manage");
        }}
      />
      <Dialog
        open={panel === "manage"}
        dismissible={!busy}
        onClose={() => setPanel(null)}
        title={t("Companion settings", "助手设置")}
      >
        <div className="grid gap-5">
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (edit && name.trim() && !busy)
                void act(() => familyApi.updateAgent(edit.base, { name: name.trim() }));
            }}
          >
            <Field htmlFor="agent-rename" label={t("Companion name", "助手名称")}>
              <Input
                id="agent-rename"
                value={name}
                maxLength={80}
                size="lg"
                onChange={(e) => setEdit({ base: edit?.base ?? agent, name: e.target.value })}
              />
            </Field>
            {name.trim() !== agent.name && (
              <Button className="mt-3" type="submit" variant="primary" loading={busy} disabled={!name.trim()}>
                {t("Save name", "保存名称")}
              </Button>
            )}
          </form>
          <Switch
            checked={agent.enabled}
            disabled={busy}
            label={t("Offer companion to patient", "向家人提供此助手")}
            description={t("Turning this off ends an active chat.", "关闭后会结束正在进行的聊天。")}
            onChange={(enabled) => void act(() => familyApi.updateAgent(agent, { enabled }), "manage")}
          />
          <div className="grid border-t border-line pt-3">
            {removableVoice && (
              <button
                className="min-h-11 px-1 text-left text-sm text-muted hover:text-danger"
                onClick={() => {
                  setErr("");
                  setReviewed(agent);
                  setPanel("remove-voice");
                }}
              >
                {t("Delete voice", "删除声音")}
              </button>
            )}
            <button
              className="min-h-11 px-1 text-left text-sm text-muted hover:text-danger"
              onClick={() => {
                setErr("");
                setReviewed(agent);
                setPanel("remove-agent");
              }}
            >
              {t("Delete companion", "删除助手")}
            </button>
          </div>
          {err && <Notice tone="danger">{err}</Notice>}
        </div>
      </Dialog>
      <Dialog
        open={panel === "remove-voice" || panel === "remove-agent"}
        onClose={() => setPanel("manage")}
        dismissible={!busy}
        title={
          deleteVoice ? t("Delete this voice?", "删除此声音？") : t("Delete this companion?", "删除此助手？")
        }
      >
        <p className="mb-2 break-words font-semibold">{reviewed?.name}</p>
        <p>
          {deleteVoice
            ? personal
              ? t(
                  "Voice chats stop immediately. Text chat stays available.",
                  "语音对话将立即停止，仍可进行文字聊天。",
                )
              : t(
                  "This removes the sample from this companion. Text chat stays available.",
                  "这个示例声音将从助手中移除，仍可进行文字聊天。",
                )
            : t(
                "Active chats will end and Kiro will permanently remove this companion.",
                "正在进行的对话会结束，Kiro 将永久移除此助手。",
              )}
        </p>
        {personal && (
          <p className="mt-2">
            {t(
              "Kiro will ask Inworld to delete its copy of your voice.",
              "Kiro 会要求 Inworld 删除您的声音副本。",
            )}
          </p>
        )}
        {err && (
          <Notice className="mt-3" tone="danger">
            {err}
          </Notice>
        )}
        <div className="mt-5 flex flex-wrap gap-2">
          <Button disabled={busy} onClick={() => setPanel("manage")}>
            {t("Go back", "返回")}
          </Button>
          <Button
            variant="destructive"
            loading={busy}
            disabled={!reviewed}
            onClick={() =>
              reviewed &&
              void act(() =>
                deleteVoice ? familyApi.voiceAction(reviewed, "delete") : familyApi.deleteAgent(reviewed),
              )
            }
          >
            {deleteVoice ? t("Delete voice", "删除声音") : t("Delete companion", "删除助手")}
          </Button>
        </div>
      </Dialog>
    </>
  );
}
