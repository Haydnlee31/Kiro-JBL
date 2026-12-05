"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { Check, ChevronDown, CircleUserRound, Languages, LogOut, Plus } from "lucide-react";
import { KiroLogo } from "../brand/Logo";
import {
  Avatar,
  Button,
  Dialog,
  IconButton,
  Menu,
  MenuItem,
  MenuLabel,
  MenuSeparator,
  Notice,
  Spinner,
  cx,
} from "../ui";
import { useSession } from "@/lib/session";
import { familyApi, type FamilyLink, type UiText, type VoiceCapabilities } from "@/lib/family";
import { useFamilyHome } from "@/lib/familyState";
import { AgentManager, CreateAgent } from "./CaregiverCompanion";
import { ConnectionDetails, InvitationForm, PendingConnection } from "./CaregiverConnections";
import { SharedCare } from "./SharedCare";

export function CaregiverDashboard() {
  const { me, error: sessionError, signOut } = useSession("caregiver");
  const { home: snapshot, error, refresh, revision, poll, offline, expired } = useFamilyHome(!!me);
  const home = offline || expired ? null : snapshot;
  const [caps, setCaps] = useState<VoiceCapabilities | null>(null);
  // A fragment carries only the link identifier; clinical reads always use a membership from the server.
  const [selected, setSelected] = useState<string | null>("");
  const [claimedMember, setClaimedMember] = useState<string | null>(null);
  useEffect(() => {
    const read = () => {
      const hash = window.location.hash;
      const match = /^#member=([0-9a-f-]{36})$/i.exec(hash);
      setClaimedMember(null);
      setSelected(hash ? (match?.[1] ?? null) : "");
    };
    read();
    window.addEventListener("hashchange", read);
    return () => window.removeEventListener("hashchange", read);
  }, []);
  function chooseMember(id: string | null) {
    const url = new URL(window.location.href);
    url.hash = id ? "member=" + id : "";
    window.history.replaceState(window.history.state, "", url);
    setClaimedMember(null);
    setSelected(id);
  }
  const [invite, setInvite] = useState(false);
  const [zh, setZh] = useState(false);
  const t: UiText = (en, cn) => (zh ? cn : en);
  useEffect(() => {
    if (!me) return;
    let mounted = true;
    setZh(me.preferred_language.startsWith("zh"));
    familyApi
      .capabilities()
      .then((value) => {
        if (mounted) setCaps(value);
      })
      .catch(() => {
        if (mounted) setCaps(null);
      });
    return () => {
      mounted = false;
    };
  }, [me]);
  const active = home?.links.filter((link) => link.status === "active") ?? [];
  const pending = home?.links.filter((link) => link.status === "pending") ?? [];
  const memberships = [...active, ...pending];
  const target = memberships.find((candidate) => candidate.id === selected);
  const claimIsVisible = memberships.some((candidate) => candidate.id === claimedMember);
  const unavailableSelection = selected === null || (!!selected && !target);
  const directory = unavailableSelection && memberships.length > 0;
  const current = directory ? undefined : (target ?? memberships[0]);
  const link = current?.status === "active" ? current : undefined;
  useEffect(() => {
    if (!home) return;
    // A socket refresh can supersede the fetch started by a manual claim.
    // Select the new request once it appears in the same snapshot used to render it.
    if (claimedMember && claimIsVisible) {
      chooseMember(claimedMember);
    } else if (unavailableSelection && window.location.hash) {
      chooseMember(null);
    }
  }, [home, claimedMember, claimIsVisible, unavailableSelection]);
  function memberLabel(person: FamilyLink) {
    if (person.status === "active") return person.patient_name;
    const n = pending.findIndex((item) => item.id === person.id) + 1;
    return pending.length > 1
      ? t(`Pending request ${n}`, `待确认的申请 ${n}`)
      : t("Pending request", "待确认的申请");
  }
  const agent = home?.agents.find((candidate) => candidate.link_id === link?.id);
  async function onClaim(claim: FamilyLink) {
    setInvite(false);
    setClaimedMember(claim.id);
    await refresh(true);
  }
  if (sessionError)
    return (
      <main className="p-7">
        <Notice tone="danger">{sessionError}</Notice>
      </main>
    );
  if (!me)
    return (
      <main className="grid min-h-dvh place-items-center">
        <Spinner label="Loading your workspace" />
      </main>
    );

  if (expired)
    return (
      <main lang={zh ? "zh" : "en"} className="mx-auto grid min-h-dvh max-w-lg content-center gap-6 px-5">
        <KiroLogo size={26} />
        <Notice
          tone="warn"
          action={
            <Link
              className="inline-flex min-h-11 items-center rounded-md px-2 font-medium text-accent-ink underline"
              href="/login"
            >
              {t("Sign in", "登录")}
            </Link>
          }
        >
          {t("Your session has ended. Sign in to see shared care.", "登录已过期。请重新登录以查看分享内容。")}
        </Notice>
      </main>
    );

  const account = (mobile: boolean) => (
    <Menu
      label={t("Account", "账号")}
      align={mobile ? "end" : "start"}
      side={mobile ? "bottom" : "top"}
      trigger={(p) => (
        <button
          {...p}
          aria-label={
            mobile ? t("Account", "账号") : t(`${me.display_name} account`, `${me.display_name}的账号`)
          }
          className="flex min-h-11 min-w-11 items-center justify-center gap-2 rounded-lg px-1 text-left hover:bg-sunken md:w-full md:justify-start md:px-2"
        >
          <CircleUserRound size={23} strokeWidth={1.65} aria-hidden />
          {!mobile && (
            <>
              <span className="min-w-0 flex-1 truncate text-sm font-medium">{me.display_name}</span>
              <ChevronDown size={16} aria-hidden />
            </>
          )}
        </button>
      )}
    >
      <MenuLabel>{me.display_name}</MenuLabel>
      {mobile && memberships.length > 0 && (
        <MenuItem onSelect={() => setInvite(true)} icon={<Plus />}>
          {t("Add family member", "添加家人")}
        </MenuItem>
      )}
      <MenuItem onSelect={() => setZh(!zh)} icon={<Languages />}>
        {zh ? "English" : "中文"}
      </MenuItem>
      <MenuSeparator />
      <MenuItem onSelect={() => void signOut(zh)} icon={<LogOut />}>
        {t("Sign out", "退出登录")}
      </MenuItem>
    </Menu>
  );

  return (
    <div
      lang={zh ? "zh" : "en"}
      className="min-h-dvh bg-surface text-ink md:grid md:grid-cols-[202px_minmax(0,1fr)] lg:grid-cols-[232px_minmax(0,1fr)]"
    >
      <aside className="border-b border-line bg-bg px-4 py-2 md:sticky md:top-0 md:flex md:h-dvh md:flex-col md:border-r md:border-b-0 md:px-4 md:py-6">
        <div className="flex items-center justify-between md:px-2">
          <KiroLogo size={25} />
          <div className="md:hidden">{account(true)}</div>
        </div>
        <div className="mt-8 hidden min-h-0 flex-1 flex-col md:flex">
          <p className="mb-2 px-2 text-caption font-medium text-muted">{t("Family members", "我的家人")}</p>
          <nav aria-label={t("Family members", "我的家人")} className="min-h-0 overflow-y-auto">
            {memberships.map((person) => {
              const name = memberLabel(person);
              const row = (
                <>
                  <Avatar name={name} size="xs" />
                  <span className="min-w-0 truncate">{name}</span>
                </>
              );
              return memberships.length === 1 && !directory ? (
                <div
                  key={person.id}
                  className="flex min-h-11 items-center gap-2.5 rounded-lg bg-sunken px-2.5 text-sm font-semibold"
                >
                  {row}
                </div>
              ) : (
                <button
                  key={person.id}
                  type="button"
                  aria-current={current?.id === person.id ? "page" : undefined}
                  className={cx(
                    "flex min-h-11 w-full items-center gap-2.5 rounded-lg px-2.5 text-left text-sm font-medium hover:bg-sunken",
                    current?.id === person.id && "bg-sunken text-ink",
                  )}
                  onClick={() => chooseMember(person.id)}
                >
                  {row}
                </button>
              );
            })}
            {memberships.length > 0 && (
              <button
                type="button"
                onClick={() => setInvite(true)}
                className="mt-1.5 flex min-h-11 w-full items-center gap-2.5 rounded-lg px-2.5 text-left text-sm text-muted hover:bg-sunken hover:text-ink"
              >
                <Plus size={17} aria-hidden />
                {t("Add family member", "添加家人")}
              </button>
            )}
          </nav>
        </div>
        <div className="hidden border-t border-line pt-3 md:block">{account(false)}</div>
      </aside>
      <main className="mx-auto w-full min-w-0 max-w-[1210px] px-5 pt-6 pb-16 sm:px-8 md:px-8 md:pt-10 lg:px-12 xl:px-16">
        {offline && (
          <Notice role="status">
            {t(
              "Connection lost. Shared care will return when Kiro reconnects.",
              "连接已断开，重新连接 Kiro 后即可查看分享内容。",
            )}
          </Notice>
        )}
        {!offline && error && (
          <Notice
            tone="danger"
            action={<Button onClick={() => void refresh(true)}>{t("Try again", "重试")}</Button>}
          >
            {error}
          </Notice>
        )}
        {!home && !error && !offline && (
          <Spinner label={t("Loading family connections", "正在加载家属关联")} />
        )}
        {!!home?.pending_voice_deletions && (
          <Notice role="status" className="mb-5">
            {t(
              "Your removed voice is unavailable. Deletion is still in progress.",
              "已移除的声音无法再使用。删除仍在进行中。",
            )}
          </Notice>
        )}
        {home && (
          <>
            <header className="mb-6 border-b border-line pb-4 md:mb-7 md:pb-6">
              <p className="mb-2 text-sm font-medium text-muted">{t("Family care", "家人照护")}</p>
              <div className="flex items-center justify-between gap-3">
                <h1 className="min-w-0 break-words text-[30px] leading-tight font-semibold tracking-tight sm:text-[32px]">
                  {directory
                    ? t("Choose a family member", "选择家人")
                    : link?.patient_name ||
                      (pending.length
                        ? t("Waiting for confirmation", "等待家人确认")
                        : t("Connect with your family member", "关联您的家人"))}
                </h1>
                {!directory && memberships.length > 1 && (
                  <div className="shrink-0 md:hidden">
                    <Menu
                      align="end"
                      label={t("Choose a family member", "选择家人")}
                      trigger={(p) => (
                        <IconButton {...p} label={t("Choose a family member", "选择家人")}>
                          <ChevronDown />
                        </IconButton>
                      )}
                    >
                      {memberships.map((person) => (
                        <MenuItem
                          key={person.id}
                          trailing={current?.id === person.id ? <Check size={16} aria-hidden /> : null}
                          onSelect={() => chooseMember(person.id)}
                        >
                          {memberLabel(person)}
                        </MenuItem>
                      ))}
                    </Menu>
                  </div>
                )}
              </div>
            </header>
            {directory && (
              <ul className="max-w-lg divide-y divide-line">
                {memberships.map((person) => (
                  <li key={person.id}>
                    <button
                      className="flex min-h-12 w-full items-center gap-3 rounded-md px-2 text-left font-medium hover:bg-sunken"
                      onClick={() => chooseMember(person.id)}
                    >
                      <Avatar name={memberLabel(person)} size="sm" />
                      {memberLabel(person)}
                    </button>
                  </li>
                ))}
              </ul>
            )}
            {link && (
              <div className="grid items-start gap-y-8 lg:grid-cols-[minmax(0,0.9fr)_minmax(0,1.12fr)] lg:gap-x-8 xl:gap-x-12">
                <section aria-labelledby="care-companion-heading" className="min-w-0">
                  <h2
                    id="care-companion-heading"
                    className="mb-3 flex min-h-11 items-center text-xl font-semibold tracking-tight"
                  >
                    {t("Family companion", "家属陪伴助手")}
                  </h2>
                  {agent ? (
                    <AgentManager
                      key={agent.id}
                      agent={agent}
                      caps={caps}
                      t={t}
                      zh={zh}
                      refresh={() => refresh()}
                    />
                  ) : (
                    <CreateAgent key={link.id} link={link} t={t} refresh={() => refresh()} />
                  )}
                </section>
                <section className="min-w-0" aria-labelledby="care-shared-heading">
                  <div className="mb-3 flex min-h-11 items-center justify-between gap-3">
                    <h2 id="care-shared-heading" className="text-xl font-semibold tracking-tight">
                      {t("Shared care", "家人分享")}
                    </h2>
                    <ConnectionDetails key={link.id} link={link} t={t} refresh={() => refresh(true)} />
                  </div>
                  <SharedCare key={link.id} link={link} revision={revision} poll={poll} t={t} zh={zh} />
                </section>
              </div>
            )}
            {current?.status === "pending" && (
              <section aria-label={t("Pending connections", "待确认的关联")} className="max-w-lg">
                <PendingConnection key={current.id} link={current} refresh={() => refresh(true)} t={t} />
              </section>
            )}
            {!memberships.length && (
              <div className="max-w-md">
                <InvitationForm t={t} onClaim={onClaim} />
              </div>
            )}
          </>
        )}
      </main>
      <Dialog
        open={invite && !!home}
        onClose={() => setInvite(false)}
        title={t("Add a family member", "添加家人")}
      >
        <InvitationForm t={t} onClaim={onClaim} />
      </Dialog>
    </div>
  );
}
