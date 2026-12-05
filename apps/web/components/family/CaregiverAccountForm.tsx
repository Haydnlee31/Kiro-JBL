"use client";
import type { FormEvent } from "react";
import { Button, Field, Input } from "@/components/ui";
import type { UiText } from "@/lib/family";

export function CaregiverAccountForm({ create, busy, submitLabel, t, onSubmit }: {
  create: boolean;
  busy: boolean;
  submitLabel: string;
  t: UiText;
  onSubmit: (form: FormData) => Promise<void>;
}) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!busy) void onSubmit(new FormData(event.currentTarget));
  }
  return (
    <form className="mt-7 grid grid-cols-1 gap-5" onSubmit={submit}>
      {create && (
        <Field label={t("Your name", "您的姓名")} htmlFor="family-name">
          <Input id="family-name" name="name" required autoComplete="name" maxLength={80} size="lg" />
        </Field>
      )}
      <Field label={t("Email", "电子邮箱")} htmlFor="family-email">
        <Input id="family-email" name="email" type="email" required autoComplete="username" maxLength={200} size="lg" />
      </Field>
      <Field label={t("Password", "密码")} htmlFor="family-password">
        <Input id="family-password" name="password" type="password" required size="lg"
          autoComplete={create ? "new-password" : "current-password"} minLength={create ? 8 : undefined} />
      </Field>
      <Button type="submit" variant="primary" size="lg" loading={busy} className="h-auto min-h-12 py-3">
        <span className="min-w-0 text-balance whitespace-normal">{submitLabel}</span>
      </Button>
    </form>
  );
}
