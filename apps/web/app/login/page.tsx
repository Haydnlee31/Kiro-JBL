"use client";

import type { Me, PracticeStart, SignInOptions } from "@kiro/contracts";
import { ArrowLeft, ArrowRight, Check, Link2, ShieldCheck, Stethoscope, UserRound } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { KiroAvatar } from "@/components/brand/KiroAvatar";
import { KiroLogo } from "@/components/brand/Logo";
import { Avatar, Button, Field, Input, Notice, Select, Spinner } from "@/components/ui";
import { api, ApiError, setCsrfToken } from "@/lib/api";
import { homeForRole } from "@/lib/session";

const roles = [
  { role: "patient", name: "Patient", icon: UserRound, hint: "Message a nurse" },
  { role: "nurse", name: "Nurse", icon: Stethoscope, hint: "Review and reply" },
] as const;

function WelcomePanel() {
  return (
    <aside aria-hidden className="hidden p-4 lg:flex">
      <div className="bg-dawn-soft relative flex w-full flex-col items-center justify-center overflow-hidden rounded-[32px] border border-line px-8 py-14">
        <div className="relative grid aspect-square w-full max-w-[420px] place-items-center">
          <div className="absolute inset-0 rounded-full border border-dawn-3/20" />
          <div className="absolute inset-[12%] rounded-full border border-dawn-3/30" />
          <KiroAvatar size={196} />
          <div className="absolute top-[9%] left-0 rounded-3xl rounded-bl-md border border-white bg-white/90 px-5 py-3.5 text-lg shadow-raised">
            <span lang="zh">星期五可以吗？</span>
            <span className="mt-0.5 block text-sm text-muted">Would Friday work?</span>
          </div>
          <div className="absolute right-0 bottom-[9%] rounded-3xl rounded-br-md bg-accent-ink px-5 py-3.5 text-lg text-white shadow-raised">
            Yes, see you then!
          </div>
        </div>
        <p className="mt-10 text-center text-[clamp(28px,2.7vw,44px)] leading-[1.12] font-semibold tracking-[-0.04em]">
          Talk to your care team<br />in <span className="text-dawn">your language.</span>
        </p>
        <p className="mt-5 text-center text-[15px] text-muted">English <span aria-hidden> · </span> 中文 <span aria-hidden> · </span> Bahasa Melayu</p>
      </div>
    </aside>
  );
}

export default function LoginPage() {
  const router = useRouter();
  const [options, setOptions] = useState<SignInOptions>();
  const [attempt, setAttempt] = useState(0);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [joining, setJoining] = useState(false);
  const [role, setRole] = useState<PracticeStart["role"]>("patient");
  const [language, setLanguage] = useState<PracticeStart["language"]>("en");

  useEffect(() => {
    let active = true;
    void api.signInOptions().then((result) => {
      if (active) setOptions(result);
    }).catch(() => {
      if (active) setError("Kiro couldn’t connect to the server. Check your connection and try again.");
    });
    return () => { active = false; };
  }, [attempt]);

  async function enter(key: string, signIn: () => Promise<Me>) {
    if (busy) return;
    setBusy(key);
    setError("");
    try {
      const account = await signIn();
      setCsrfToken(account.csrf_token);
      router.replace(homeForRole(account.role));
    } catch (reason) {
      setError(reason instanceof ApiError ? reason.message : "Could not sign in. Please try again.");
      setBusy("");
    }
  }

  function toggleJoining() {
    setError("");
    setJoining(!joining);
  }

  return (
    <main className="safe-top grid min-h-dvh bg-surface lg:grid-cols-[minmax(0,1fr)_minmax(0,1.05fr)]">
      <section className="safe-bottom flex min-w-0 flex-col px-5 sm:px-10">
        <header className="flex items-center justify-between py-6 sm:py-8">
          <KiroLogo size={28} />
          <span className="lg:hidden"><KiroAvatar size={40} /></span>
        </header>
        <div className="mx-auto flex w-full max-w-[408px] flex-1 flex-col justify-center pt-4 pb-10 sm:pb-20">
          {!options ? (
            error ? (
              <Notice tone="danger" action={<Button onClick={() => { setError(""); setAttempt(attempt + 1); }}>Retry</Button>}>{error}</Notice>
            ) : <Spinner label="Connecting to Kiro…" />
          ) : options.practice ? (
            <>
              <h1 className="text-[32px] leading-[1.14] font-semibold tracking-[-0.035em] text-balance">
                {joining ? "Join a practice clinic" : "Try a practice clinic"}
              </h1>
              <p className="mt-3 leading-relaxed text-muted">
                {joining ? "On the other device, choose Pair device. Enter its one-time code to join as the other person."
                  : "Explore a private clinic with sample records. Switch roles or pair another device to try a call."}
              </p>
              {joining ? (
                <form className="mt-7 grid gap-4" onSubmit={(event) => {
                  event.preventDefault();
                  const code = new FormData(event.currentTarget).get("code");
                  void enter("join", () => api.joinPractice(String(code)));
                }}>
                  <Field label="Pairing code" htmlFor="code">
                    <Input id="code" name="code" className="font-mono tracking-wider uppercase" autoComplete="one-time-code"
                      autoCapitalize="characters" spellCheck={false} size="lg" maxLength={32} required placeholder="XXXXX XXXXX" />
                  </Field>
                  {error && <Notice tone="danger" role="alert">{error}</Notice>}
                  <Button type="submit" variant="primary" size="lg" loading={!!busy}>Join clinic</Button>
                  <Button type="button" variant="ghost" size="lg" disabled={!!busy} icon={<ArrowLeft aria-hidden />} onClick={toggleJoining}>
                    Start your own clinic
                  </Button>
                </form>
              ) : (
                <form className="mt-7 grid gap-5" onSubmit={(event) => {
                  event.preventDefault();
                  void enter("start", () => api.startPractice({ role, language }));
                }}>
                  <fieldset className="grid grid-cols-2 gap-3" disabled={!!busy}>
                    <legend className="mb-2 text-sm font-medium">Start as</legend>
                    {roles.map(({ role: value, name, icon: Icon, hint }) => (
                      <label key={value} className="relative flex cursor-pointer flex-col rounded-lg border border-line-strong p-3 transition-colors has-checked:border-accent has-checked:bg-accent-soft has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-accent sm:p-4">
                        <input className="sr-only" type="radio" name="role" value={value} checked={role === value} onChange={() => setRole(value)} />
                        <Icon aria-hidden className="mb-3 size-5 text-accent-ink" />
                        {role === value && <Check aria-hidden className="absolute top-3 right-3 size-5 rounded-full bg-accent p-0.5 text-white" />}
                        <span className="font-semibold">{name}</span>
                        <span className="mt-0.5 text-caption text-muted">{hint}</span>
                      </label>
                    ))}
                  </fieldset>
                  <Field label="Patient language" htmlFor="language">
                    <Select size="lg" id="language" value={language} disabled={!!busy}
                      onChange={(event) => setLanguage(event.target.value as PracticeStart["language"])}>
                      <option value="en">English</option>
                      <option value="zh">中文 · Mandarin</option>
                      <option value="ms">Bahasa Melayu · Malay</option>
                    </Select>
                  </Field>
                  {error && <Notice tone="danger" role="alert">{error}</Notice>}
                  <div className="grid gap-1">
                    <Button type="submit" variant="primary" size="lg" loading={!!busy} iconRight={<ArrowRight aria-hidden />}>Start practice</Button>
                    <Button type="button" variant="ghost" size="lg" icon={<Link2 aria-hidden />} disabled={!!busy} onClick={toggleJoining}>Use a pairing code</Button>
                  </div>
                </form>
              )}
              <p className="mt-5 flex items-start gap-2 border-t border-line pt-4 text-sm leading-relaxed text-muted">
                <ShieldCheck aria-hidden className="mt-0.5 size-[18px] shrink-0" />
                Practice only. Replies are simulated, only sample phrases are translated, and no care team is monitoring. Don’t enter real personal or medical details.
              </p>
            </>
          ) : (
            <>
              <h1 className="text-[32px] leading-tight font-semibold tracking-[-0.035em]">Welcome to Kiro</h1>
              <p className="mt-2 text-muted">Sign in with your clinic or family account.</p>
              <form className="mt-7 grid gap-4" onSubmit={(event) => {
                event.preventDefault();
                const data = new FormData(event.currentTarget);
                void enter("login", () => api.login(String(data.get("email")), String(data.get("password"))));
              }}>
                <Field label="Email" htmlFor="email">
                  <Input id="email" name="email" type="email" size="lg" autoComplete="username" maxLength={200} placeholder="you@example.com" required />
                </Field>
                <Field label="Password" htmlFor="password">
                  <Input id="password" name="password" type="password" size="lg" autoComplete="current-password" maxLength={256} required />
                </Field>
                {error && <Notice tone="danger" role="alert">{error}</Notice>}
                <Button type="submit" variant="primary" size="lg" disabled={!!busy} loading={busy === "login"} data-testid="login-submit">Sign in</Button>
              </form>
              <p className="mt-5 text-center text-[15px] text-muted">
                {options.caregiver_signup ? (
                  <>Caring for someone?{" "}
                    <Link href="/caregiver/signup" className="inline-block py-2 font-medium text-accent-ink underline-offset-4 hover:underline">Create a family account</Link>
                  </>
                ) : "Need an account or a password reset? Contact your clinic."}
              </p>
              {options.demo_accounts.length > 0 && (
                <section className="mt-6 border-t border-line pt-5">
                  <h2 className="mb-3 text-sm font-medium text-muted">Development accounts · Fictional data</h2>
                  <ul className="grid gap-2 min-[390px]:grid-cols-2">
                    {options.demo_accounts.map((account) => (
                      <li key={account.email}>
                        <button type="button" data-testid={`demo-${account.email.split("@")[0]}`} disabled={!!busy}
                          onClick={() => void enter(account.email, () => api.demoLogin(account.email))}
                          className="flex min-h-14 w-full items-center gap-2.5 rounded-md border border-line px-2.5 py-2 text-left hover:bg-sunken disabled:opacity-60">
                          {busy === account.email ? <Spinner hideLabel label="Signing in" /> : <Avatar name={account.display_name} size="sm" />}
                          <span>
                            <span className="block text-[15px] font-medium">{account.display_name}</span>
                            <span className="block text-caption text-muted capitalize">{account.role} · {account.ui_language.toUpperCase()}</span>
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                </section>
              )}
            </>
          )}
        </div>
      </section>
      <WelcomePanel />
    </main>
  );
}
