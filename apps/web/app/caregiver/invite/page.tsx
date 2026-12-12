"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import type { Me } from "@kiro/contracts";
import { KiroLogo } from "@/components/brand/Logo";
import { CaregiverAccountForm } from "@/components/family/CaregiverAccountForm";
import { Button, Notice } from "@/components/ui";
import { api, ApiError, setCsrfToken } from "@/lib/api";
import { familyApi } from "@/lib/family";
import { homeForRole, useBrowserAccount } from "@/lib/session";

export default function FamilyInvitation() {
  const router = useRouter();
  const [code, setCode] = useState("");
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadFailed, setLoadFailed] = useState(false);
  const [reload, setReload] = useState(0);
  const [create, setCreate] = useState(false);
  const [signupAllowed, setSignupAllowed] = useState(false);
  const [zh, setZh] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [expired, setExpired] = useState(false);
  const t = (en: string, cn: string) => zh ? cn : en;

  useBrowserAccount(me, !loading && !busy, true);

  useEffect(() => {
    let current = true;
    // Fragments are never included in the initial HTTP request, server logs, or Referer header.
    // Opening the link reads no patient data and performs no claim.
    const read = () => {
      const token = window.location.hash.slice(1);
      setCode(/^[A-Za-z0-9_-]{24}$/.test(token) ? token : "");
      setExpired(false);
      setError("");
    };
    read();
    window.addEventListener("hashchange", read);
    setLoading(true);
    setLoadFailed(false);
    api.signInOptions().then((options) => {
      if (!current) return;
      setSignupAllowed(options.caregiver_signup);
      setCreate(options.caregiver_signup);
      return api.me();
    }).then((identity) => {
      if (!current || !identity) return;
      setCsrfToken(identity.csrf_token);
      setMe(identity);
      if (identity.preferred_language === "zh") setZh(true);
    }).catch((e) => {
      if (current && !(e instanceof ApiError && e.status === 401)) setLoadFailed(true);
    }).finally(() => { if (current) setLoading(false); });
    return () => {
      current = false;
      window.removeEventListener("hashchange", read);
    };
  }, [reload]);

  async function requestConnection() {
    try {
      const link = await familyApi.accept(code);
      router.replace(`/caregiver#member=${link.id}`);
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) setExpired(true);
      else if (e instanceof ApiError && e.code === "already_linked") router.replace("/caregiver");
      else throw e;
    }
  }

  async function join(form?: FormData) {
    setBusy(true);
    setError("");
    try {
      let actor = me;
      if (form) {
        const email = String(form.get("email")).trim();
        const password = String(form.get("password"));
        actor = create ? await familyApi.signup(String(form.get("name")).trim(), email, password) : await api.login(email, password);
        setCsrfToken(actor.csrf_token);
        setMe(actor);
      }
      if (actor?.role === "caregiver") await requestConnection();
    } catch (e) {
      setError(e instanceof Error ? e.message : t("Please try again.", "请重试。"));
    } finally { setBusy(false); }
  }

  async function changeAccount() {
    setBusy(true);
    setError("");
    try {
      await api.logout();
      setCsrfToken("");
      setMe(null);
      setCreate(false);
    } catch {
      setError(t("Couldn’t sign out. Please try again.", "暂时无法退出，请重试。"));
    } finally { setBusy(false); }
  }

  const unavailable = !code || expired;
  return (
    <main lang={zh ? "zh" : "en"} className="safe-top min-h-dvh bg-bg px-5 text-ink">
      <header className="mx-auto flex h-20 max-w-5xl items-center justify-between">
        <KiroLogo size={27} />
        <Button variant="ghost" className="min-h-11 min-w-11" onClick={() => setZh(!zh)}>{zh ? "English" : "中文"}</Button>
      </header>
      <section className="mx-auto max-w-[470px] py-10 sm:py-20" aria-busy={loading}>
        <h1 className="text-[32px] leading-tight font-semibold tracking-tight">{t("Family invitation", "家属邀请")}</h1>
        {loading ? <p className="mt-4 text-muted">{t("Opening invitation…", "正在打开邀请…")}</p>
         : loadFailed ? <Notice tone="danger" className="mt-5" action={<Button onClick={() => setReload(reload + 1)}>{t("Try again", "重试")}</Button>}>{t("Couldn’t reach Kiro.", "无法连接 Kiro。")}</Notice>
         : unavailable ? <>
          <p role="status" className="my-5 text-lg text-ink-2">{t("This invitation is unavailable. Ask your family member for a fresh link.", "这份邀请已无法使用。请家人发送新的邀请链接。")}</p>
          <Link className="inline-flex min-h-11 items-center text-accent-ink underline underline-offset-4" href={me ? homeForRole(me.role) : "/login"}>{t("Open Kiro", "打开 Kiro")}</Link>
         </> : <>
          <p className="mt-3 text-lg text-ink-2">{t("Your family member will see your name and email, then decide whether to connect and what to share.", "您的家人会看到您的姓名和邮箱，然后确认是否关联、分享哪些内容。")}</p>
          {error && <Notice tone="danger" className="mt-5">{error}</Notice>}
          {me ? me.role === "caregiver" ? (
            <div className="mt-7 grid gap-3">
              <p className="break-words text-muted">{t("Signed in as", "当前登录为")} {me.display_name}</p>
              <Button variant="primary" size="lg" loading={busy} onClick={() => void join()}>{t("Request connection", "请求关联")}</Button>
              <Button variant="ghost" className="min-h-11" disabled={busy} onClick={() => void changeAccount()}>{t("Use another account", "使用其他账号")}</Button>
            </div>
          ) : (
            <div className="mt-7 grid gap-3">
              <p className="break-words text-muted">{t("You’re signed in as", "当前登录为")} {me.display_name}. {t("Use a caregiver account to accept this invitation.", "请使用家属账号接受邀请。")}</p>
              <Button className="min-h-11" loading={busy} onClick={() => void changeAccount()}>{t("Use a caregiver account", "使用家属账号")}</Button>
              <Link className="inline-flex min-h-11 items-center justify-center py-2 text-center text-accent-ink underline" href={homeForRole(me.role)}>{t("Return to my account", "返回我的账号")}</Link>
            </div>
          ) : <>
            <CaregiverAccountForm create={create} t={t} busy={busy} onSubmit={join}
              submitLabel={create ? t("Create account and request connection", "创建账号并请求关联") : t("Sign in and request connection", "登录并请求关联")} />
            {signupAllowed ? (
              <Button variant="ghost" disabled={busy} className="mt-3 min-h-11 w-full" onClick={() => { setCreate(!create); setError(""); }}>
                {create ? t("I already have an account", "我已有账号") : t("Create a caregiver account", "创建家属账号")}
              </Button>
            ) : <p className="mt-4 text-muted">{t("Need a verified family account? Contact the clinic.", "需要经过验证的家属账号？请联系诊所。")}</p>}
          </>}
         </>}
      </section>
    </main>
  );
}
