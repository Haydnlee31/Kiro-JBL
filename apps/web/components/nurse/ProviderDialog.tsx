"use client";

import type { ProviderOptions, ProviderSelection } from "@kiro/contracts";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { Button, Dialog, useToast } from "../ui";

const names = { openai: "OpenAI", gemini: "Google Gemini" };
type Selection = ProviderSelection["provider"];

export function ProviderDialog({ onClose }: { onClose: () => void }) {
  const { toast } = useToast();
  const [options, setOptions] = useState<ProviderOptions>();
  const [selected, setSelected] = useState<Selection>("default");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    let cancelled = false;
    void api.providerOptions().then((data) => {
      if (cancelled) return;
      setOptions(data);
      setSelected(data.overridden ? data.active : "default");
    }).catch(() => setError("Could not load the clinic settings. Close this window and try again."));
    return () => { cancelled = true; };
  }, []);

  async function save() {
    setSaving(true);
    setError("");
    try {
      const data = await api.selectProvider(selected);
      toast({ tone: "success", title: `New AI requests now use ${names[data.active]}` });
      onClose();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not change provider. Please try again.");
      setSaving(false);
    }
  }

  const current = options?.overridden ? options.active : "default";
  return (
    <Dialog
      open
      onClose={onClose}
      dismissible={!saving}
      title="Clinic AI provider"
      description="This setting changes who processes text and speech for everyone in this clinic."
      footer={
        <>
          <Button variant="ghost" disabled={saving} onClick={onClose}>Cancel</Button>
          <Button variant="primary" loading={saving} disabled={!options || selected === current} onClick={save}>
            Apply to clinic
          </Button>
        </>
      }
    >
      {options ? (
        <fieldset className="grid gap-2" disabled={saving}>
          <legend className="mb-3 text-sm text-muted">Currently using {names[options.active]}</legend>
          {(["default", "gemini", "openai"] as const).map((choice) => {
            const provider = choice === "default" ? options.default : choice;
            const ready = options.configured.includes(provider);
            return (
              <label key={choice} className="flex min-h-14 cursor-pointer items-center gap-3 rounded-xl border border-line p-3 text-sm text-ink has-checked:border-accent has-checked:bg-sunken has-disabled:cursor-default has-disabled:opacity-60">
                <input type="radio" name="provider" className="size-4 accent-accent" checked={selected === choice}
                  onChange={() => setSelected(choice)} disabled={!ready} />
                <span>{choice === "default" ? `Server default (${names[provider]})` : names[provider]}</span>
                {!ready && <span className="ml-auto text-xs">No API key</span>}
              </label>
            );
          })}
          <p className="mt-2 text-sm leading-relaxed text-muted">
            Only use an approved provider. New requests switch immediately. Voice connections already open
            stay on their current provider until reconnected.
          </p>
        </fieldset>
      ) : !error && <p role="status">Loading settings…</p>}
      {error && <p className="mt-3 text-sm text-danger" role="alert">{error}</p>}
    </Dialog>
  );
}
