"use client";
import { useState } from "react";
import { Ellipsis, UsersRound } from "lucide-react";
import { familyApi, grantLabels, type FamilyLink, type UiText } from "@/lib/family";
import { Button, Dialog, Field, IconButton, Input, Menu, MenuItem, Notice, cx } from "../ui";

export function InvitationForm({ t, onClaim }: { t: UiText; onClaim: (link: FamilyLink) => Promise<void> }) {
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState("");
  return (
    <form
      className="grid gap-5"
      onSubmit={async (event) => {
        event.preventDefault();
        if (busy) return;
        setBusy(true);
        setFailure("");
        try {
          await onClaim(await familyApi.accept(code.trim()));
        } catch (e) {
          setFailure(
            e instanceof Error ? e.message : t("Unable to use this invitation.", "暂时无法使用此邀请。"),
          );
        } finally {
          setBusy(false);
        }
      }}
    >
      <p className="text-[16px] leading-relaxed text-muted">
        {t(
          "Enter the code from your family member’s Family sharing screen. They’ll confirm it’s you before anything is shared.",
          "请输入家人在「家属分享」中提供的邀请码。家人确认您的身份后，才能选择分享内容。",
        )}
      </p>
      <Field label={t("Invitation code", "邀请码")} htmlFor="family-code">
        <Input
          id="family-code"
          autoComplete="one-time-code"
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          value={code}
          onChange={(event) => setCode(event.target.value)}
          required
          maxLength={100}
          size="lg"
        />
      </Field>
      {failure && <Notice tone="danger">{failure}</Notice>}
      <Button
        variant="primary"
        type="submit"
        disabled={!code.trim()}
        loading={busy}
        size="lg"
        className="justify-self-start"
      >
        {t("Request connection", "申请关联")}
      </Button>
    </form>
  );
}

export function PendingConnection({
  link,
  refresh,
  t,
}: {
  link: FamilyLink;
  refresh: () => Promise<void>;
  t: UiText;
}) {
  const [cancel, setCancel] = useState(false);
  return (
    <>
      <div className="flex items-start gap-3 py-3">
        <UsersRound aria-hidden size={22} className="mt-1 shrink-0 text-muted" />
        <div className="flex-1">
          <p className="font-medium">{t("Waiting for their confirmation", "等待对方确认")}</p>
          <p className="mt-1 text-sm leading-relaxed text-muted">
            {t(
              "Your family member can confirm your name in Kiro. Their care will appear here once you’re connected.",
              "家人可在 Kiro 中确认您的姓名。关联后即可在这里查看家人选择分享的内容。",
            )}
          </p>
        </div>
        <Menu
          label={t("Request options", "申请选项")}
          trigger={(p) => (
            <IconButton {...p} label={t("Request options", "申请选项")}>
              <Ellipsis />
            </IconButton>
          )}
        >
          <MenuItem onSelect={() => setCancel(true)}>{t("Withdraw request", "撤回申请")}</MenuItem>
        </Menu>
      </div>
      {cancel && <Disconnect link={link} t={t} refresh={refresh} onClose={() => setCancel(false)} />}
    </>
  );
}

export function ConnectionDetails({
  link,
  refresh,
  t,
}: {
  link: FamilyLink;
  refresh: () => Promise<void>;
  t: UiText;
}) {
  const [panel, setPanel] = useState<"access" | "disconnect" | null>(null);
  return (
    <>
      <Button
        variant="ghost"
        size="sm"
        className="min-h-11 px-2"
        aria-haspopup="dialog"
        onClick={(event) => {
          // WebKit leaves a pointer-activated button unfocused. Return here when the sheet closes.
          event.currentTarget.focus({ preventScroll: true });
          setPanel("access");
        }}
      >
        {t("View access", "查看权限")}
      </Button>
      <Dialog
        open={panel === "access"}
        onClose={() => setPanel(null)}
        title={t("Sharing with you", "与您分享的内容")}
      >
        <p className="text-muted">
          {t(
            `${link.patient_name} chooses what you can see. Recaps and transcripts appear only after a separate review and release.`,
            `${link.patient_name}自行决定您能查看的内容。摘要与完整记录需要由家人另行审阅并分享。`,
          )}
        </p>
        <dl className="mt-4 divide-y divide-line border-y border-line">
          {grantLabels.map(([key, en, cn]) => (
            <div key={key} className="flex items-baseline justify-between gap-4 py-3">
              <dt className="min-w-0">{t(en, cn)}</dt>
              <dd
                className={cx("shrink-0 text-sm", link.grants[key] ? "font-semibold text-ink" : "text-muted")}
              >
                {link.grants[key] ? t("Allowed", "已允许") : t("Off", "已关闭")}
              </dd>
            </div>
          ))}
        </dl>
        <Button className="mt-5" variant="ghost" onClick={() => setPanel("disconnect")}>
          {t("End this connection", "结束此关联")}
        </Button>
      </Dialog>
      {panel === "disconnect" && (
        <Disconnect link={link} refresh={refresh} t={t} onClose={() => setPanel("access")} />
      )}
    </>
  );
}

function Disconnect({
  link,
  refresh,
  t,
  onClose,
}: {
  link: FamilyLink;
  refresh: () => Promise<void>;
  t: UiText;
  onClose: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [reviewed] = useState(link);
  const pending = reviewed.status === "pending";
  const changed = reviewed.version !== link.version;
  return (
    <Dialog
      open
      onClose={onClose}
      dismissible={!busy}
      title={
        pending ? t("Withdraw your request?", "撤回关联申请？") : t("End this connection?", "解除此关联？")
      }
    >
      {!pending && <p className="mb-2 break-words font-semibold">{reviewed.patient_name}</p>}
      <p>
        {pending
          ? t("A new invitation will be needed to connect later.", "如需重新关联，之后需要新的邀请。")
          : t(
              "Family sharing and this companion stop immediately. Kiro will delete its family voice.",
              "家属分享与此助手将立即停止，Kiro 将删除关联的声音。",
            )}
      </p>
      {err && <Notice tone="danger">{err}</Notice>}
      {changed && (
        <Notice tone="warn">
          {t("This connection has changed. Go back to review it.", "关联信息已更改，请返回重新查看。")}
        </Notice>
      )}
      <div className="mt-5 flex flex-wrap gap-2">
        <Button onClick={onClose} disabled={busy}>
          {t("Go back", "返回")}
        </Button>
        <Button
          variant="destructive"
          loading={busy}
          disabled={changed}
          onClick={async () => {
            setBusy(true);
            try {
              await familyApi.revoke(reviewed);
              await refresh();
            } catch (e) {
              setErr(
                e instanceof Error ? e.message : t("Could not end this connection.", "无法结束此关联。"),
              );
            } finally {
              setBusy(false);
            }
          }}
        >
          {pending ? t("Withdraw request", "撤回申请") : t("End connection", "解除关联")}
        </Button>
      </div>
    </Dialog>
  );
}
