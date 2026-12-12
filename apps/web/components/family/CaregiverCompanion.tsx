"use client";
import { useState } from "react";
import { Ellipsis } from "lucide-react";
import { FamilyAvatar } from "./FamilyAvatar";
import { Button, Dialog, Field, IconButton, Input, Notice, Switch } from "../ui";
import { ApiError } from "@/lib/api";
import { familyApi, type FamilyAgent, type FamilyLink, type UiText } from "@/lib/family";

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
  t,
  refresh,
}: {
  agent: FamilyAgent;
  t: UiText;
  refresh: () => Promise<void>;
}) {
  const [panel, setPanel] = useState<"manage" | "remove-agent" | null>(null);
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
  return (
    <>
      <div className="flex items-start gap-3 rounded-xl bg-sunken p-5 sm:p-6">
        <FamilyAvatar size={44} />
        <div className="min-w-0 flex-1 pt-0.5">
          <h3 className="break-words text-[20px] leading-snug font-semibold tracking-tight">{agent.name}</h3>
          <p className="mt-1 text-sm leading-relaxed text-muted">
            {agent.enabled ? t("Available for text chat", "可进行文字聊天") : t("Companion is off", "助手已停用")}
          </p>
        </div>
        <IconButton
          label={t("Companion settings", "助手设置")}
          aria-haspopup="dialog"
          className="-mt-1 -mr-1"
          onClick={(event) => {
            event.currentTarget.focus({ preventScroll: true });
            setEdit(null);
            setReviewed(null);
            setErr("");
            setPanel("manage");
          }}
        >
          <Ellipsis aria-hidden />
        </IconButton>
      </div>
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
        open={panel === "remove-agent"}
        onClose={() => setPanel("manage")}
        dismissible={!busy}
        title={t("Delete this companion?", "删除此助手？")}
      >
        <p className="mb-2 break-words font-semibold">{reviewed?.name}</p>
        <p>
          {t(
            "Active chats will end and Kiro will permanently remove this companion.",
            "正在进行的对话会结束，Kiro 将永久移除此助手。",
          )}
        </p>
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
            onClick={() => reviewed && void act(() => familyApi.deleteAgent(reviewed))}
          >
            {t("Delete companion", "删除助手")}
          </Button>
        </div>
      </Dialog>
    </>
  );
}
