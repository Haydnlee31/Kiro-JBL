"use client";
// Account menu. Demo controls (scheduler, clock, Kiro memory, fault injection) appear only when the server has them enabled.
import { BrainCircuit, Clock, FastForward, LogOut, Mic, Play, RotateCcw, Unplug } from "lucide-react";
import { useEffect, useState } from "react";
import type { Me } from "@kiro/contracts";
import { api } from "@/lib/api";
import { personName } from "@/lib/format";
import { MyVoiceDialog } from "../MyVoiceDialog";
import { Avatar, Menu, MenuItem, MenuLabel, MenuSeparator, useToast } from "../ui";

export function SettingsMenu({ me, onSignOut }: { me: Me; onSignOut: () => void }) {
  const { toast } = useToast();
  const [demo, setDemo] = useState(false);
  const [asrDown, setAsrDown] = useState(false);
  const [offset, setOffset] = useState(0);
  const [voiceOpen, setVoiceOpen] = useState(false);
  useEffect(() => {
    void api.demoEnabled().then((on) => {
      setDemo(on);
      if (!on) return;
      void api.faults().then((f) => setAsrDown(!!f.asr)).catch(() => {});
      void api
        .status()
        .then((s) => setOffset(s.clock?.mode === "offset" ? Number(s.clock.seconds ?? 0) : 0))
        .catch(() => {});
    });
  }, []);

  async function run(label: string, fn: () => Promise<unknown>) {
    try {
      await fn();
      toast({ title: label, tone: "success", duration: 2500 });
    } catch (e) {
      toast({ title: "Didn't work", description: e instanceof Error ? e.message : undefined, tone: "danger" });
    }
  }
  async function resetMemory() {
    try {
      const r = await api.resetKiroMemory();
      const n = (x: number, one: string, many: string) => `${x} ${x === 1 ? one : many}`;
      toast({
        title: "Kiro memory reset",
        description: `Cleared ${n(r.memories, "memory", "memories")}, ${n(r.summaries, "summary", "summaries")} and ${n(r.suggestions, "waiting suggestion", "waiting suggestions")}.`,
        tone: "success",
        duration: 4000,
      });
    } catch (e) {
      toast({ title: "Didn't work", description: e instanceof Error ? e.message : undefined, tone: "danger" });
    }
  }
  const advance = (sec: number, label: string) =>
    run(label, async () => {
      await api.demoClock({ mode: "offset", seconds: offset + sec });
      setOffset(offset + sec);
    });

  const name = personName(me.display_name);
  return (
    <>
    <Menu
      align="end"
      label="Account"
      className="w-64"
      trigger={(p) => (
        <button {...p} type="button" title="Account and settings" className="rounded-full transition-opacity hover:opacity-80" data-testid="settings-menu">
          <Avatar name={name} size="sm" />
          <span className="sr-only">Account and settings</span>
        </button>
      )}
    >
      <div className="px-2.5 pt-1.5 pb-2">
        <p className="text-sm font-medium text-ink">{name}</p>
        <p className="text-caption text-muted capitalize">{me.role}</p>
      </div>
      <MenuSeparator />
      <MenuItem icon={<Mic />} onSelect={() => setVoiceOpen(true)} data-testid="staff-my-voice">
        My voice (translation)
      </MenuItem>
      {demo && (
        <>
          <MenuSeparator />
          <MenuLabel>Demo controls</MenuLabel>
          <MenuItem icon={<Play />} onSelect={() => void run("Reminders processed", () => api.runScheduler())} data-testid="demo-run-scheduler">
            Run reminders now
          </MenuItem>
          <MenuItem icon={<FastForward />} onSelect={() => void advance(3600, "Clock moved 1 hour ahead")}>
            Clock +1 hour
          </MenuItem>
          <MenuItem icon={<Clock />} onSelect={() => void advance(86400, "Clock moved 1 day ahead")}>
            Clock +1 day
          </MenuItem>
          {offset !== 0 && (
            <MenuItem
              icon={<RotateCcw />}
              onSelect={() =>
                void run("Clock reset", async () => {
                  await api.demoClock({ mode: "real" });
                  setOffset(0);
                })
              }
            >
              Reset clock
            </MenuItem>
          )}
          <MenuItem icon={<BrainCircuit />} onSelect={() => void resetMemory()} data-testid="demo-reset-kiro-memory">
            Reset Kiro memory
          </MenuItem>
          <MenuItem
            icon={<Unplug />}
            checked={asrDown}
            onSelect={() =>
              void api
                .setFaults({ asr: !asrDown })
                .then((f) => setAsrDown(!!f.asr))
                .catch(() => {})
            }
          >
            Simulate caption outage
          </MenuItem>
        </>
      )}
      <MenuSeparator />
      <MenuItem icon={<LogOut />} onSelect={onSignOut} data-testid="sign-out">
        Sign out
      </MenuItem>
    </Menu>
    <MyVoiceDialog open={voiceOpen} onClose={() => setVoiceOpen(false)} />
    </>
  );
}
