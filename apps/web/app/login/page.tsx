"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { ArrowRight } from "lucide-react";
import type { ApiSchema } from "@kiro/contracts";
import { api, ApiError, request, setCsrfToken } from "@/lib/api";
import { homeForRole } from "@/lib/session";
import { KiroAvatar } from "@/components/brand/KiroAvatar";
import { KiroLogo } from "@/components/brand/Logo";
import { Avatar, Button, Field, Input, Notice, Spinner } from "@/components/ui";

// Quick sign-in for the seeded accounts. The server decides each account's role; this list only fills the form.
const QUICK_ACCOUNTS = [
  { email: "patient.lin@demo.kiro", name: "Mdm Lin", hint: "Patient · 中文" },
  { email: "patient.tan@demo.kiro", name: "Mr Tan", hint: "Patient · English" },
  { email: "patient.lim@demo.kiro", name: "Mr Lim", hint: "Patient · 中文" },
  { email: "patient.siti@demo.kiro", name: "Puan Siti", hint: "Patient · Bahasa Melayu" },
  { email: "nurse.aisha@demo.kiro", name: "Nurse Aisha", hint: "Nurse" },
  { email: "nurse.ben@demo.kiro", name: "Nurse Ben", hint: "Nurse" },
  { email: "doctor.chen@demo.kiro", name: "Dr Chen", hint: "Doctor" },
];
const CAREGIVER_ACCOUNT = { email: "caregiver.mei@demo.kiro", name: "Mei Tan", hint: "Family caregiver" };
const QUICK_PASSWORD = "kiro-demo";

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [hasFamilyExample, setHasFamilyExample] = useState(false);
  useEffect(() => {
    let current = true;
    void request<ApiSchema<"DemoSignInOptions">>("GET", "/v1/auth/demo-options")
      .then((options) => { if (current) setHasFamilyExample(options.family_example); })
      .catch(() => {});
    return () => { current = false; };
  }, []);
  const accounts = hasFamilyExample ? [...QUICK_ACCOUNTS, CAREGIVER_ACCOUNT] : QUICK_ACCOUNTS;

  async function signIn(e: string, p: string, key: string) {
    setBusy(key);
    setError(null);
    try {
      const me = await api.login(e, p);
      setCsrfToken(me.csrf_token);
      // The server decides the role; we only route to the matching screen.
      router.replace(homeForRole(me.role));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not sign in.");
      setBusy(null);
    }
  }

  return (
    <main className="safe-top grid min-h-dvh bg-surface lg:grid-cols-[minmax(0,1fr)_minmax(0,1.05fr)]">
      {/* Form column */}
      <section className="flex min-h-dvh flex-col px-5 py-6 sm:px-10">
        <header className="flex items-center">
          <KiroLogo size={26} />
        </header>

        <div className="mx-auto flex w-full max-w-[380px] flex-1 flex-col justify-center py-10">
          <div className="mb-8 flex justify-center lg:hidden">
            <KiroAvatar size={88} state="idle" />
          </div>
          <h1 className="text-[28px] leading-9 font-semibold tracking-[-0.025em] text-ink">Welcome to Kiro</h1>
          <p className="mt-2 text-[15px] text-muted">Sign in to talk with your care team.</p>

          <form
            className="mt-8 flex flex-col gap-4"
            onSubmit={(ev) => {
              ev.preventDefault();
              void signIn(email, password, "form");
            }}
          >
            <Field label="Email" htmlFor="email">
              <Input
                id="email"
                type="email"
                size="lg"
                autoComplete="username"
                placeholder="you@example.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
              />
            </Field>
            <Field label="Password" htmlFor="password">
              <Input
                id="password"
                type="password"
                size="lg"
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
              />
            </Field>
            {error && <Notice tone="danger">{error}</Notice>}
            <Button type="submit" variant="primary" size="lg" className="mt-1 w-full" loading={busy === "form"} data-testid="login-submit">
              Sign in
            </Button>
          </form>

          <Link href="/caregiver/signup" className="mt-4 block py-2 text-center text-[15px] font-medium text-accent-ink underline underline-offset-4">Create a family caregiver account</Link>

          <div className="mt-10">
            <div className="mb-3 flex items-center gap-3 text-caption text-muted">
              <span className="h-px flex-1 bg-line" />
              <span>Quick sign-in</span>
              <span className="h-px flex-1 bg-line" />
            </div>
            <ul className="overflow-hidden rounded-xl border border-line bg-surface shadow-card">
              {accounts.map((a) => (
                <li key={a.email} className="border-b border-line last:border-b-0">
                  <button
                    type="button"
                    data-testid={`demo-${a.email.split("@")[0]}`}
                    disabled={!!busy}
                    onClick={() => void signIn(a.email, QUICK_PASSWORD, a.email)}
                    className="group flex min-h-14 w-full items-center gap-3 px-4 py-2.5 text-left transition-colors duration-150 hover:bg-sunken focus-visible:-outline-offset-2 disabled:opacity-60"
                  >
                    <Avatar name={a.name} size="sm" />
                    <span className="min-w-0 flex-1">
                      <span className="block text-[15px] font-medium text-ink">{a.name}</span>
                      <span className="block text-caption text-muted">{a.hint}</span>
                    </span>
                    {busy === a.email ? (
                      <Spinner hideLabel label={`Signing in as ${a.name}`} />
                    ) : (
                      <ArrowRight aria-hidden className="size-4 text-faint transition-calm group-hover:translate-x-0.5 group-hover:text-ink" />
                    )}
                  </button>
                </li>
              ))}
            </ul>
          </div>
        </div>
      </section>

      {/* Brand column (desktop) */}
      <aside aria-hidden className="relative hidden p-3 lg:block">
        <div className="bg-dawn-soft relative flex h-full flex-col items-center justify-center overflow-hidden rounded-[28px] border border-line bg-bg">
          <KiroAvatar size={232} state="idle" />
          <p className="mt-14 max-w-sm text-center text-[26px] leading-[1.25] font-medium tracking-[-0.02em] text-ink">
            Every conversation,
            <br />
            <span className="text-dawn">understood.</span>
          </p>
          <p className="mt-4 max-w-xs text-center text-[15px] text-muted">
            A calm companion between patients and the people who care for them.
          </p>
        </div>
      </aside>
    </main>
  );
}
