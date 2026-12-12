"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { ArrowLeft } from "lucide-react";
import { KiroLogo } from "@/components/brand/Logo";
import { Button, Notice } from "@/components/ui";
import { CaregiverAccountForm } from "@/components/family/CaregiverAccountForm";
import { familyApi } from "@/lib/family";
import { api, setCsrfToken } from "@/lib/api";

export default function CaregiverSignup() {
  const router = useRouter();
  const [zh, setZh] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [allowed, setAllowed] = useState(false);
  useEffect(() => {
    let current = true;
    api.signInOptions().then((options) => {
      if (!current) return;
      if (options.caregiver_signup) setAllowed(true);
      else router.replace("/login");
    }).catch(() => { if (current) router.replace("/login"); });
    return () => { current = false; };
  }, [router]);
  const t = (en: string, cn: string) => (zh ? cn : en);
  if (!allowed) return <main className="grid min-h-dvh place-items-center" role="status">Checking account options…</main>;
  return (
    <main lang={zh ? "zh" : "en"} className="safe-top min-h-dvh bg-bg px-5 text-ink">
      <header className="mx-auto flex h-20 max-w-5xl items-center justify-between">
        <KiroLogo size={27} />
        <Button onClick={() => setZh(!zh)} variant="ghost">
          {zh ? "English" : "中文"}
        </Button>
      </header>
      <section className="mx-auto max-w-[470px] py-10 sm:py-20">
        <Link href="/login" className="mb-8 inline-flex items-center gap-2 py-2 text-muted hover:text-ink">
          <ArrowLeft size={16} aria-hidden />
          {t("Sign in", "登录")}
        </Link>
        <h1 className="text-[32px] leading-tight font-semibold tracking-tight">
          {t("Create a caregiver account", "创建家属账号")}
        </h1>
        <p className="mt-3 text-lg text-muted">
          {t(
            "Your family member chooses what to share and confirms your connection in Kiro.",
            "您的家人会在 Kiro 中确认与您的关联，并选择要分享的内容。",
          )}
        </p>
        {error && <Notice tone="danger" className="mt-5">{error}</Notice>}
        <CaregiverAccountForm create t={t} busy={busy} submitLabel={t("Create account", "创建账号")}
          onSubmit={async (data) => {
            setBusy(true);
            setError("");
            try {
              const me = await familyApi.signup(String(data.get("name")).trim(), String(data.get("email")).trim(), String(data.get("password")));
              setCsrfToken(me.csrf_token);
              router.replace("/caregiver");
            } catch (e) {
              setError(e instanceof Error ? e.message : t("Could not create your account.", "无法创建账号。"));
            } finally {
              setBusy(false);
            }
          }}
        />
      </section>
    </main>
  );
}
