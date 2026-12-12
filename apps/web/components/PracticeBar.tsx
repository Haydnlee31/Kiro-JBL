"use client";

import type { Me, PracticePair } from "@kiro/contracts";
import { ArrowRightLeft, Check, Copy, Smartphone } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { homeForRole } from "@/lib/session";
import { Button, Dialog, Notice, useToast } from "./ui";

export function PracticeBar({ me, leave }: { me: Me; leave: (path: string) => void }) {
  const { toast } = useToast();
  const [busy, setBusy] = useState(false);
  const [pairing, setPairing] = useState<PracticePair>();
  const [copied, setCopied] = useState(false);
  const [expired, setExpired] = useState(false);
  const chinese = me.preferred_language === "zh";
  const text = (english: string, mandarin: string) => chinese ? mandarin : english;
  const peer = me.role === "nurse" ? text("patient", "患者") : text("nurse", "护士");
  const formatTime = (time: string) => new Date(time).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });

  useEffect(() => {
    if (!pairing) return;
    setExpired(false);
    setCopied(false);
    const timeout = window.setTimeout(() => setExpired(true), Date.parse(pairing.expires_at) - Date.now());
    return () => window.clearTimeout(timeout);
  }, [pairing]);

  if (!me.practice_expires_at) return null;

  async function act(action: "switch" | "pair") {
    setBusy(true);
    try {
      if (action === "switch") {
        const other = await api.switchPractice();
        leave(homeForRole(other.role));
      } else {
        setPairing(await api.pairPractice());
        setBusy(false);
      }
    } catch (reason) {
      toast({ tone: "danger", title: reason instanceof Error ? reason.message : text("Try again.", "请重试。") });
      setBusy(false);
    }
  }

  async function copyCode(code: string) {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
    } catch {
      toast({ title: text("Select the code to copy it manually.", "请选中配对码并手动复制。") });
    }
  }

  return (
    <div className="safe-top shrink-0 border-b border-accent/10 bg-accent-soft text-accent-ink" data-testid="practice-bar">
      <div className="mx-auto flex min-h-11 max-w-6xl items-center justify-between gap-1 px-2 text-caption font-medium sm:px-4 sm:text-sm">
        <span className="px-1">
          {text("Practice", "体验模式")}
          <span className="ml-1 hidden md:inline">· {text("Simulated AI", "模拟 AI")} · {text("Ends", "结束时间")} {formatTime(me.practice_expires_at)}</span>
        </span>
        <div className="flex items-center gap-0.5 sm:gap-2">
          <button onClick={() => void act("switch")} disabled={busy} data-testid="switch-role"
            className="inline-flex min-h-11 items-center gap-1 rounded-sm px-2 hover:bg-accent/10 disabled:opacity-60">
            <ArrowRightLeft className="size-4" aria-hidden />{text(`View as ${peer}`, `切换为${peer}`)}
          </button>
          <button onClick={() => void act("pair")} disabled={busy} data-testid="pair-device"
            className="inline-flex min-h-11 items-center gap-1 rounded-sm px-2 hover:bg-accent/10 disabled:opacity-60">
            <Smartphone className="size-4" aria-hidden />{text("Pair device", "配对设备")}
          </button>
        </div>
      </div>
      {pairing && (
        <Dialog open title={text("Pair another device", "配对另一台设备")} onClose={() => setPairing(undefined)}
          footer={<Button onClick={() => setPairing(undefined)}>{text("Done", "完成")}</Button>}>
          <p className="text-body text-ink-2">
            {text(`Open Kiro on a second device or in a private window. Choose “Use a pairing code” to join as the ${peer}.`,
              `在另一台设备或隐私窗口中打开 Kiro。选择“Use a pairing code”，以${peer}身份加入。`)}
          </p>
          <div className="my-5 flex flex-col items-center gap-3 rounded-lg bg-sunken p-4 text-center">
            {expired ? (
              <Button loading={busy} onClick={() => void act("pair")}>{text("Code expired · Get a new code", "配对码已过期，重新获取")}</Button>
            ) : (
              <>
                <code className="font-mono text-2xl tracking-wide text-ink select-all" data-testid="pairing-code">
                  {pairing.code.slice(0, 5)} {pairing.code.slice(5)}
                </code>
                <span className="text-sm text-muted">{text("One use · Expires at", "仅一次有效 · 过期时间")} {formatTime(pairing.expires_at)}</span>
                <Button icon={copied ? <Check aria-hidden /> : <Copy aria-hidden />} onClick={() => void copyCode(pairing.code)}>
                  {copied ? text("Copied", "已复制") : text("Copy code", "复制配对码")}
                </Button>
              </>
            )}
          </div>
          <Notice>{text("Only pair with someone you trust. Both devices can see this practice clinic and switch roles.",
            "请仅与您信任的人配对。两台设备均可访问该体验诊所并切换角色。")}</Notice>
        </Dialog>
      )}
    </div>
  );
}
