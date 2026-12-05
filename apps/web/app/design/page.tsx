"use client";
// Living reference for the Kiro design system. Every primitive and brand asset, in every state.
// Living reference for the design system: copy patterns from here.
import {
  Bell,
  CalendarClock,
  Check,
  ChevronRight,
  Globe,
  Inbox,
  LogOut,
  Mic,
  MicOff,
  MoreHorizontal,
  Phone,
  PhoneOff,
  Plus,
  Search,
  Send,
  Settings2,
  Sparkles,
  Volume2,
} from "lucide-react";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { KiroAvatar, KiroByline, type KiroAvatarState } from "@/components/brand/KiroAvatar";
import { KiroLogo, KiroMark, KiroWordmark } from "@/components/brand/Logo";
import { CallOrb, type OrbSignal } from "@/components/patient/CallOrb";
import { HumanCallDemo } from "@/components/patient/HumanCallDemo";
import {
  Avatar,
  Badge,
  Button,
  Card,
  CardHeader,
  Dialog,
  EmptyState,
  Field,
  IconButton,
  Input,
  Kbd,
  Menu,
  MenuItem,
  MenuLabel,
  MenuSeparator,
  Notice,
  Popover,
  SegmentedControl,
  Select,
  Sheet,
  Skeleton,
  Spinner,
  StatusDot,
  Switch,
  TabPanel,
  Tabs,
  Textarea,
  Toast,
  Tooltip,
  TranslatedToggle,
  cx,
  useToast,
} from "@/components/ui";

const STATES: KiroAvatarState[] = ["idle", "listening", "thinking", "speaking", "offline"];

/** A speech-like fake level: syllable bursts inside phrases, with pauses. */
function useFakeLevel() {
  const ref = useRef(0);
  useEffect(() => {
    let raf = 0;
    const t0 = performance.now();
    const tick = (now: number) => {
      const t = (now - t0) / 1000;
      const phrase = Math.sin(t * 0.9) > -0.35 ? 1 : 0; // talk, then pause
      const syl = Math.max(0, Math.sin(t * 11) * 0.5 + Math.sin(t * 6.3 + 1) * 0.4 + 0.25);
      ref.current = Math.min(1, phrase * syl * (0.75 + 0.25 * Math.sin(t * 2.1)));
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, []);
  return ref;
}

const NAV = [
  ["brand", "Brand"],
  ["avatar", "Kiro avatar"],
  ["call-orb", "Kiro on a call"],
  ["nurse-call", "Calling the nurse"],
  ["color", "Colour"],
  ["type", "Typography"],
  ["buttons", "Buttons"],
  ["badges", "Badges"],
  ["forms", "Forms"],
  ["nav", "Tabs"],
  ["surfaces", "Surfaces"],
  ["overlays", "Overlays"],
  ["patterns", "Patterns"],
] as const;

export default function DesignPage() {
  const level = useFakeLevel();
  return (
    <div className="min-h-dvh bg-bg">
      <header className="sticky top-0 z-30 border-b border-line bg-bg/85 backdrop-blur-md">
        <div className="mx-auto flex h-14 max-w-6xl items-center gap-4 px-4 sm:px-6">
          <KiroLogo size={22} />
          <span className="h-5 w-px bg-line-strong" />
          <span className="text-sm font-medium text-ink-2">Design system</span>
          <nav aria-label="Sections" className="ml-auto hidden gap-1 overflow-x-auto lg:flex">
            {NAV.map(([id, label]) => (
              <a key={id} href={`#${id}`} className="rounded-full px-2.5 py-1 text-caption font-medium text-muted hover:bg-sunken hover:text-ink">
                {label}
              </a>
            ))}
          </nav>
        </div>
      </header>

      <main className="mx-auto max-w-6xl px-4 pb-32 sm:px-6">
        <div className="py-14 sm:py-20">
          <p className="text-caption font-medium text-muted">Kiro · v1</p>
          <h1 className="mt-2 max-w-2xl text-display font-semibold text-ink">Calm, warm, unmistakably human-first.</h1>
          <p className="mt-4 max-w-xl text-[17px] leading-relaxed text-muted">
            Near-monochrome surfaces, hairline borders and generous space. Colour is reserved for Kiro itself — the dawn gradient
            — and for the few moments that need attention.
          </p>
        </div>

        <BrandSection />
        <AvatarSection level={level} />
        <CallOrbSection />
        <Section
          id="nurse-call"
          title="Calling the nurse"
          lead="The patient's screen on a call with a real person. The nurse is the centre and glows with their voice; Kiro sits small between them, captioning after both people opt in and reading the nurse's words aloud only when Listen to Kiro is on. Kiro offers Listen gently when the two speak different languages."
        >
          <HumanCallDemo />
        </Section>
        <ColorSection />
        <TypeSection />
        <ButtonSection />
        <BadgeSection />
        <FormSection />
        <NavSection />
        <SurfaceSection />
        <OverlaySection />
        <PatternSection level={level} />
      </main>
    </div>
  );
}

function Section({ id, title, lead, children }: { id: string; title: string; lead?: ReactNode; children: ReactNode }) {
  return (
    <section id={id} className="scroll-mt-20 border-t border-line py-14">
      <div className="mb-8 max-w-2xl">
        <h2 className="text-title font-semibold text-ink">{title}</h2>
        {lead && <p className="mt-2 text-[15px] leading-relaxed text-muted">{lead}</p>}
      </div>
      {children}
    </section>
  );
}

function Tile({ label, children, className, dark }: { label?: ReactNode; children: ReactNode; className?: string; dark?: boolean }) {
  return (
    <figure className={cx("flex flex-col overflow-hidden rounded-xl border border-line", dark ? "theme-dark" : "bg-surface")}>
      <div className={cx("flex flex-1 items-center justify-center p-8", className)}>{children}</div>
      {label && <figcaption className="border-t border-line px-4 py-2.5 text-caption text-muted">{label}</figcaption>}
    </figure>
  );
}

// ---------------------------------------------------------------------------------------------------------- brand

function BrandSection() {
  return (
    <Section
      id="brand"
      title="Brand"
      lead="The petal: a soft circle with one gently squared corner — a speech bubble at rest. The wordmark is drawn with round strokes; the dot of the i carries the dawn gradient."
    >
      <div className="grid gap-4 md:grid-cols-3">
        <Tile label="KiroLogo · light" className="min-h-48">
          <KiroLogo size={44} />
        </Tile>
        <Tile label="KiroLogo · theme=dark" className="min-h-48" dark>
          <KiroLogo size={44} theme="dark" />
        </Tile>
        <Tile label="KiroLogo · tone=mono (currentColor)" className="min-h-48 text-ink-2">
          <KiroLogo size={44} tone="mono" />
        </Tile>
      </div>
      <div className="mt-4 grid gap-4 md:grid-cols-[2fr_1fr]">
        <Tile label="KiroMark · 16 / 24 / 32 / 48 / 96" className="gap-8">
          {[16, 24, 32, 48, 96].map((s) => (
            <KiroMark key={s} size={s} />
          ))}
        </Tile>
        <Tile label="KiroWordmark" className="gap-6">
          <KiroWordmark height={40} />
          <KiroWordmark height={40} tone="mono" />
        </Tile>
      </div>
      <div className="mt-4 grid grid-cols-2 gap-4 sm:grid-cols-4">
        <Tile label="App icon (app/icon.svg)">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src="/icon.svg" alt="" width={56} height={56} />
        </Tile>
        <Tile label="Touch icon (app/apple-icon.png)">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src="/apple-icon.png" alt="" width={56} height={56} className="rounded-[13px] shadow-raised" />
        </Tile>
        <Tile label="Clear space ≥ ½ mark" className="p-6">
          <span className="rounded-md p-4 outline-1 outline-dashed outline-line-strong">
            <KiroMark size={32} />
          </span>
        </Tile>
        <Tile label="Mark on dawn-soft">
          <span className="bg-dawn-soft inline-flex rounded-2xl border border-line p-5">
            <KiroMark size={32} tone="mono" className="text-ink" />
          </span>
        </Tile>
      </div>
    </Section>
  );
}

// ---------------------------------------------------------------------------------------------------------- call orb

type OrbDemoState = "idle" | "listening" | "thinking" | "speaking";

// Syllables in phrases, with a voiced low band and a consonant burst at each onset: close enough to real speech to
// drive the orb's crest detector the way Kiro's audio does on a call.
function useFakeSpeech() {
  const signal = useRef<OrbSignal>({ level: 0, low: 0, mid: 0, high: 0, microphone: 0 });
  useEffect(() => {
    let raf = 0;
    let last = performance.now();
    let clock = 0;
    let phraseEnd = 0;
    let syllables: { start: number; dur: number; low: number; mid: number; high: number; amp: number }[] = [];
    const tick = (now: number) => {
      clock += Math.min(0.1, (now - last) / 1000);
      last = now;
      if (clock > phraseEnd) {
        syllables = [];
        let at = clock;
        for (let i = 0, n = 4 + Math.floor(Math.random() * 5); i < n; i++) {
          const dur = 0.13 + Math.random() * 0.14;
          syllables.push({ start: at, dur, low: 0.5 + Math.random() * 0.45, mid: 0.2 + Math.random() * 0.45, high: 0.2 + Math.random() * 0.6, amp: 0.6 + Math.random() * 0.4 });
          at += dur + 0.03 + Math.random() * 0.06;
        }
        phraseEnd = at + 0.35 + Math.random() * 0.4;
      }
      const s = { level: 0, low: 0, mid: 0, high: 0 };
      for (const x of syllables) {
        const phase = (clock - x.start) / x.dur;
        if (phase < 0 || phase > 1.35) continue;
        const env = phase < 1 ? Math.sin(Math.PI * Math.min(1, phase * 1.15)) ** 0.6 : Math.max(0, 1 - (phase - 1) / 0.35) * 0.25;
        s.level = Math.max(s.level, env * x.amp * 0.85);
        s.low = Math.max(s.low, env * x.low * 0.85);
        s.mid = Math.max(s.mid, env * x.mid * 0.85);
        s.high = Math.max(s.high, Math.exp(-phase * 9) * x.high * 0.85);
      }
      signal.current = { ...s, microphone: s.level * 0.6 };
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, []);
  return signal;
}

function CallOrbSection() {
  const [state, setState] = useState<OrbDemoState>("speaking");
  const speech = useFakeSpeech();
  const reflected = useRef<HTMLDivElement>(null);
  const silent = { level: 0, low: 0, mid: 0, high: 0, microphone: 0 };
  return (
    <Section
      id="call-orb"
      title="Kiro on a call"
      lead="In a voice call Kiro is a glass object rather than a picture: light bends through it, the dawn liquid inside stays level as it turns, and a filament of light rises with Kiro's voice. Drag it to spin it (it turns back to face you), press the glass to dent it. Falls back to the flat glass orb where 3D is unavailable; reduced motion shows a still frame."
    >
      <Tile label={`CallOrb · state="${state}" · simulated voice`} dark className="relative min-h-[560px] flex-col gap-6 overflow-hidden bg-[#100e16] py-16">
        <div ref={reflected} aria-hidden="true" className="pointer-events-none absolute inset-0 opacity-0" />
        <CallOrb
          state={state}
          compact={false}
          reflectedLight={reflected}
          label={`Kiro, ${state}`}
          readSignal={() => state === "speaking" ? { ...speech.current, microphone: 0 }
            : state === "listening" ? { ...silent, microphone: speech.current.microphone } : silent}
        />
        <div className="relative z-10">
          <SegmentedControl
            aria-label="Call orb state"
            size="sm"
            value={state}
            onChange={setState}
            options={(["idle", "listening", "thinking", "speaking"] as const).map((s) => ({ value: s, label: s }))}
          />
        </div>
      </Tile>
    </Section>
  );
}

// ---------------------------------------------------------------------------------------------------------- avatar

function AvatarSection({ level }: { level: React.RefObject<number> }) {
  const [hero, setHero] = useState<KiroAvatarState>("speaking");
  return (
    <Section
      id="avatar"
      title="Kiro avatar"
      lead="Kiro's presence: abstract, alive, never a face. Colours drift slowly at rest, gather when listening, swirl when thinking and swell with the voice when speaking. Offline is grey and still. Reduced motion freezes it."
    >
      <div className="grid gap-4 lg:grid-cols-[1.3fr_1fr]">
        <Tile label={`Hero · 240px · state="${hero}" · level = live fake voice`} className="min-h-[420px] flex-col gap-10 bg-dawn-soft">
          <KiroAvatar size={240} state={hero} level={level} label={`Kiro, ${hero}`} />
          <SegmentedControl
            aria-label="Avatar state"
            size="sm"
            value={hero}
            onChange={setHero}
            options={STATES.map((s) => ({ value: s, label: s }))}
          />
        </Tile>
        <Tile label="On dark (call screens)" dark className="min-h-[420px] flex-col gap-8">
          <KiroAvatar size={160} state="listening" level={level} label="Kiro, listening" />
          <p className="text-sm text-muted">Listening…</p>
        </Tile>
      </div>
      <div className="mt-4 grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-5">
        {STATES.map((s) => (
          <Tile key={s} label={s} className="min-h-44">
            <KiroAvatar size={104} state={s} level={s === "speaking" || s === "listening" ? level : undefined} label={`Kiro, ${s}`} />
          </Tile>
        ))}
      </div>
      <div className="mt-4 grid gap-4 md:grid-cols-[2fr_1fr]">
        <Tile label="Sizes · 20 / 24 / 32 / 40 / 56 / 72 / 120" className="gap-6">
          {[20, 24, 32, 40, 56, 72, 120].map((s) => (
            <KiroAvatar key={s} size={s} />
          ))}
        </Tile>
        <Tile label="KiroByline — any Kiro-authored content" className="flex-col items-start gap-3">
          <KiroByline />
          <KiroByline note="Translated" />
          <KiroByline state="thinking" note="Writing…" />
        </Tile>
      </div>
    </Section>
  );
}

// ---------------------------------------------------------------------------------------------------------- colour

const SWATCHES: [string, string, string][] = [
  ["bg", "bg-bg", "Page"],
  ["surface", "bg-surface", "Cards, panes"],
  ["sunken", "bg-sunken", "Wells, hover"],
  ["line", "bg-line", "Hairlines"],
  ["line-strong", "bg-line-strong", "Inputs"],
  ["faint", "bg-faint", "Decorative"],
  ["muted", "bg-muted", "Secondary text"],
  ["ink-2", "bg-ink-2", "Body text"],
  ["ink", "bg-ink", "Headings, primary"],
];
const SEMANTIC: [string, string, string, string][] = [
  ["accent", "bg-accent", "bg-accent-soft", "text-accent-ink"],
  ["success", "bg-success", "bg-success-soft", "text-success"],
  ["warn", "bg-warn", "bg-warn-soft", "text-warn"],
  ["danger", "bg-danger", "bg-danger-soft", "text-danger"],
];

function ColorSection() {
  return (
    <Section
      id="color"
      title="Colour"
      lead="Warm neutrals do almost all the work. Lilac accent marks selection, links, focus and 'on'. Semantic colours appear only with an icon or words."
    >
      <div className="bg-dawn relative h-28 overflow-hidden rounded-xl">
        <span className="absolute bottom-3 left-4 text-caption font-medium text-ink/70">bg-dawn · apricot → rose → lilac → dusk</span>
      </div>
      <div className="mt-4 grid grid-cols-3 gap-3 sm:grid-cols-5 lg:grid-cols-9">
        {SWATCHES.map(([name, cls, use]) => (
          <div key={name}>
            <div className={cx("h-16 rounded-lg border border-line", cls)} />
            <p className="mt-2 text-caption font-medium text-ink">{name}</p>
            <p className="text-[12px] text-muted">{use}</p>
          </div>
        ))}
      </div>
      <div className="mt-6 grid grid-cols-2 gap-3 lg:grid-cols-4">
        {SEMANTIC.map(([name, solid, soft, text]) => (
          <div key={name} className="overflow-hidden rounded-lg border border-line">
            <div className={cx("h-12", solid)} />
            <div className={cx("flex h-10 items-center px-3 text-caption font-medium", soft, text)}>
              {name} / {name}-soft
            </div>
          </div>
        ))}
      </div>
    </Section>
  );
}

// ---------------------------------------------------------------------------------------------------------- type

function TypeSection() {
  const rows: [string, string, ReactNode][] = [
    ["text-display · 36/40 · semibold", "text-display font-semibold", "Every conversation, understood."],
    ["text-title · 22/28 · semibold", "text-title font-semibold", "Thursday follow-up"],
    ["text-lg · 18 · semibold", "text-lg font-semibold", "Section heading"],
    ["text-body-lg · 18/26 — patient body", "text-body-lg", "Your nurse will call you back this afternoon."],
    ["text-body · 15/22 — nurse body", "text-body text-ink-2", "Patient reported mild dizziness after the new dose."],
    ["text-caption · 13/18 — meta", "text-caption text-muted", "Today, 3:42 pm · Translated"],
    ["font-mono", "font-mono text-sm text-ink-2", "KIRO-2291 · 00:04:12"],
  ];
  return (
    <Section id="type" title="Typography" lead="Geist for Latin text; PingFang SC / Hiragino / Noto Sans SC for Chinese. Tight tracking on headings, relaxed leading on reading text.">
      <div className="divide-y divide-line rounded-xl border border-line bg-surface">
        {rows.map(([meta, cls, sample]) => (
          <div key={meta} className="grid gap-1 px-5 py-4 sm:grid-cols-[260px_1fr] sm:items-baseline sm:gap-6">
            <span className="text-caption text-muted">{meta}</span>
            <span className={cx("text-ink", cls)}>{sample}</span>
          </div>
        ))}
        <div className="grid gap-1 px-5 py-4 sm:grid-cols-[260px_1fr] sm:items-baseline sm:gap-6">
          <span className="text-caption text-muted">Chinese · text-body-lg</span>
          <span lang="zh" className="text-body-lg text-ink">
            护士今天下午会给您回电话。星期四下午三点复诊。
          </span>
        </div>
      </div>
    </Section>
  );
}

// ---------------------------------------------------------------------------------------------------------- buttons

function ButtonSection() {
  const variants = ["primary", "secondary", "ghost", "danger", "destructive", "accent"] as const;
  return (
    <Section
      id="buttons"
      title="Buttons"
      lead="Pills. One primary per view. Nurse screens use sm/md (36–40px, 44 on touch); patient screens use lg (48) and xl (56) for the main action."
    >
      <Card padding="lg" className="space-y-6">
        <div className="flex flex-wrap items-center gap-3">
          {variants.map((v) => (
            <Button key={v} variant={v}>
              {v}
            </Button>
          ))}
        </div>
        <div className="flex flex-wrap items-center gap-3">
          {(["xs", "sm", "md", "lg", "xl"] as const).map((s) => (
            <Button key={s} variant="primary" size={s} icon={<Phone aria-hidden />}>
              Size {s}
            </Button>
          ))}
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <Button variant="secondary" icon={<Plus aria-hidden />}>
            With icon
          </Button>
          <Button variant="secondary" iconRight={<ChevronRight aria-hidden />}>
            Trailing icon
          </Button>
          <Button variant="primary" loading>
            Sending
          </Button>
          <Button variant="secondary" disabled>
            Disabled
          </Button>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <IconButton label="Mute" size="sm">
            <Mic aria-hidden />
          </IconButton>
          <IconButton label="Search">
            <Search aria-hidden />
          </IconButton>
          <IconButton label="Settings" variant="secondary">
            <Settings2 aria-hidden />
          </IconButton>
          <IconButton label="Unmute" variant="primary" size="lg">
            <MicOff aria-hidden />
          </IconButton>
          <IconButton label="End call" variant="destructive" size="xl">
            <PhoneOff aria-hidden />
          </IconButton>
          <IconButton label="Accept call" variant="accent" size="xl">
            <Phone aria-hidden />
          </IconButton>
        </div>
      </Card>
    </Section>
  );
}

// ---------------------------------------------------------------------------------------------------------- badges

function BadgeSection() {
  return (
    <Section id="badges" title="Badges & status" lead="Short state words. Never colour alone — always text, and an icon or a dot shape where it helps.">
      <Card padding="lg" className="space-y-5">
        <div className="flex flex-wrap items-center gap-2">
          <Badge>Neutral</Badge>
          <Badge tone="accent">Selected</Badge>
          <Badge tone="success" icon={<Check aria-hidden />}>
            Confirmed
          </Badge>
          <Badge tone="warn">Requested</Badge>
          <Badge tone="danger">Missed call</Badge>
          <Badge tone="outline">Draft</Badge>
          <Badge tone="kiro" icon={<KiroAvatar size={14} />}>
            Kiro
          </Badge>
          <Badge size="sm">sm</Badge>
        </div>
        <div className="flex flex-wrap items-center gap-6">
          <StatusDot on label="Online" />
          <StatusDot on pulse label="Live" tone="danger" />
          <StatusDot on={false} label="Offline" />
          <span className="inline-flex items-center gap-1.5 text-caption text-muted">
            Press <Kbd>⌘</Kbd>
            <Kbd>K</Kbd> to search
          </span>
        </div>
      </Card>
    </Section>
  );
}

// ---------------------------------------------------------------------------------------------------------- forms

function FormSection() {
  const [a, setA] = useState(true);
  const [b, setB] = useState(false);
  const [c, setC] = useState(true);
  return (
    <Section id="forms" title="Forms" lead="Labels above, hints below, errors replace hints. Use size='lg' (48px, 17px text) on patient screens.">
      <div className="grid gap-4 lg:grid-cols-2">
        <Card padding="lg" className="space-y-4">
          <Field label="Email" htmlFor="d-email" hint="We never share it.">
            <Input id="d-email" placeholder="you@example.com" />
          </Field>
          <Field label="Patient message" htmlFor="d-ta" optional>
            <Textarea id="d-ta" placeholder="Write a reply…" />
          </Field>
          <Field label="Language" htmlFor="d-sel">
            <Select id="d-sel" defaultValue="zh">
              <option value="zh">中文 (Mandarin)</option>
              <option value="en">English</option>
            </Select>
          </Field>
          <Field label="Date of birth" htmlFor="d-err" error="Use the format DD/MM/YYYY.">
            <Input id="d-err" invalid defaultValue="31-02" />
          </Field>
          <Field label="Large · patient" htmlFor="d-lg">
            <Input id="d-lg" size="lg" placeholder="Type a message" />
          </Field>
        </Card>
        <Card padding="lg" className="space-y-6">
          <Switch checked={a} onChange={setA} label="Show captions" description="Both of you must agree before captions start." />
          <div className="divide-y divide-line rounded-lg border border-line">
            <div className="px-4 py-3">
              <Switch labelPosition="start" checked={b} onChange={setB} label="Hear Kiro" description="Kiro speaks the translation into your ear." />
            </div>
            <div className="px-4 py-3">
              <Switch labelPosition="start" checked={c} onChange={setC} label="Daily check-in" />
            </div>
          </div>
          <Switch size="lg" checked={c} onChange={setC} label="Large switch (patient)" />
          <Switch checked={false} onChange={() => {}} disabled label="Disabled" />
        </Card>
      </div>
    </Section>
  );
}

// ---------------------------------------------------------------------------------------------------------- nav

function NavSection() {
  const [tab, setTab] = useState<"patient" | "kiro" | "summary" | "booking">("kiro");
  const [pill, setPill] = useState<"all" | "calls" | "messages">("all");
  const [lang, setLang] = useState<"zh" | "en">("zh");
  return (
    <Section id="nav" title="Tabs & segmented control" lead="Tabs switch views of the same thing (role=tablist, arrow keys). Segmented controls pick one value (role=radiogroup).">
      <Card padding="lg" className="space-y-8">
        <div>
          <Tabs
            aria-label="Side panel"
            idBase="demo-tabs"
            value={tab}
            onChange={setTab}
            items={[
              { id: "patient", label: "Patient" },
              { id: "kiro", label: "Kiro", icon: <Sparkles aria-hidden /> },
              { id: "summary", label: "Summary" },
              { id: "booking", label: "Booking", count: 2 },
            ]}
          />
          <TabPanel idBase="demo-tabs" id={tab} className="pt-4 text-[15px] text-muted">
            Panel for “{tab}”.
          </TabPanel>
        </div>
        <div className="flex flex-wrap items-center gap-6">
          <Tabs
            aria-label="Inbox filter"
            variant="pill"
            size="sm"
            value={pill}
            onChange={setPill}
            items={[
              { id: "all", label: "All" },
              { id: "calls", label: "Calls", count: 1 },
              { id: "messages", label: "Messages" },
            ]}
          />
          <SegmentedControl
            aria-label="Language"
            value={lang}
            onChange={setLang}
            options={[
              { value: "zh", label: "中文" },
              { value: "en", label: "English" },
            ]}
          />
          <SegmentedControl
            aria-label="Language (patient)"
            size="lg"
            value={lang}
            onChange={setLang}
            options={[
              { value: "zh", label: "中文" },
              { value: "en", label: "English" },
            ]}
          />
        </div>
      </Card>
    </Section>
  );
}

// ---------------------------------------------------------------------------------------------------------- surfaces

function SurfaceSection() {
  return (
    <Section id="surfaces" title="Surfaces & feedback" lead="Cards are hairline-bordered, barely shadowed. Empty states are calm and say what happens next. Notices are for real state and errors — never disclaimers.">
      <div className="grid gap-4 lg:grid-cols-3">
        <Card>
          <CardHeader
            icon={<CalendarClock aria-hidden />}
            title="Follow-up appointment"
            description="Thu 4 Dec · 3:00 pm SGT"
            action={<Badge tone="success">Confirmed</Badge>}
          />
          <p className="text-[15px] text-ink-2">Bring your medication list and arrive 10 minutes early.</p>
        </Card>
        <Card interactive selected>
          <CardHeader title="Interactive · selected" description="hover:border-line-strong, selected ring" />
          <Skeleton lines={3} />
        </Card>
        <Card padding="none">
          <EmptyState icon={<Inbox aria-hidden />} title="No conversations yet" action={<Button size="sm">Refresh</Button>}>
            New messages and calls from your patients will appear here.
          </EmptyState>
        </Card>
      </div>
      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <div className="space-y-3">
          <Notice tone="danger" title="Couldn't send">
            The connection dropped. Your message is saved — try again.
          </Notice>
          <Notice tone="warn">The nurse is on another call. You can leave a message.</Notice>
          <Notice tone="success">Appointment booked for Thursday at 3:00 pm.</Notice>
          <Notice>Captions are off. Turn them on from the call controls.</Notice>
        </div>
        <Card className="flex flex-col items-start gap-4">
          <div className="flex items-center gap-6">
            <Spinner />
            <Spinner size="lg" hideLabel />
            <Spinner size="sm" label="Syncing" />
          </div>
          <Toast tone="success" title="Message sent" description="Patient Lin will see it in their language." onDismiss={() => {}} />
          <Toast title="Call ended" action={{ label: "Undo", onClick: () => {} }} />
        </Card>
      </div>
    </Section>
  );
}

// ---------------------------------------------------------------------------------------------------------- overlays

function OverlaySection() {
  const [dialog, setDialog] = useState(false);
  const [sheet, setSheet] = useState<null | "right" | "bottom">(null);
  const [hear, setHear] = useState(true);
  const [captions, setCaptions] = useState(true);
  const { toast } = useToast();
  return (
    <Section id="overlays" title="Overlays" lead="Dialogs for decisions, sheets for detail and pickers, menus for settings and overflow actions. All trap or return focus and close with Escape.">
      <Card padding="lg" className="flex flex-wrap items-center gap-3">
        <Button variant="secondary" onClick={() => setDialog(true)}>
          Open dialog
        </Button>
        <Button variant="secondary" onClick={() => setSheet("right")}>
          Side sheet
        </Button>
        <Button variant="secondary" onClick={() => setSheet("bottom")}>
          Bottom sheet
        </Button>
        <Menu
          label="Settings"
          trigger={(p) => (
            <IconButton {...p} label="Settings" variant="secondary">
              <Settings2 aria-hidden />
            </IconButton>
          )}
        >
          <MenuLabel>Call</MenuLabel>
          <MenuItem icon={<Volume2 />} checked={hear} onSelect={() => setHear((v) => !v)}>
            Hear Kiro
          </MenuItem>
          <MenuItem icon={<Globe />} checked={captions} onSelect={() => setCaptions((v) => !v)}>
            Captions
          </MenuItem>
          <MenuSeparator />
          <MenuItem icon={<Bell />} description="Daily at 9:00 am">
            Reminders
          </MenuItem>
          <MenuItem icon={<LogOut />} danger>
            Sign out
          </MenuItem>
        </Menu>
        <Menu
          align="start"
          label="More"
          trigger={(p) => (
            <IconButton {...p} label="More actions">
              <MoreHorizontal aria-hidden />
            </IconButton>
          )}
        >
          <MenuItem>Mark as read</MenuItem>
          <MenuItem>Copy transcript</MenuItem>
        </Menu>
        <Popover
          trigger={(p) => (
            <Button {...p} variant="ghost">
              Popover
            </Button>
          )}
        >
          <div className="w-64 p-2 text-sm text-ink-2">Any small floating content: a slot picker, a filter, a quick note.</div>
        </Popover>
        <Tooltip content="Kiro wrote this from the call">
          <Button variant="ghost">Tooltip</Button>
        </Tooltip>
        <Button variant="primary" onClick={() => toast({ title: "Reply sent", tone: "success", description: "Delivered in 中文." })}>
          Show toast
        </Button>
      </Card>

      <Dialog
        open={dialog}
        onClose={() => setDialog(false)}
        title="End this call?"
        description="Captions stop and Kiro prepares a summary for you to review."
        size="sm"
        footer={
          <>
            <Button variant="ghost" onClick={() => setDialog(false)}>
              Cancel
            </Button>
            <Button variant="destructive" onClick={() => setDialog(false)}>
              End call
            </Button>
          </>
        }
      >
        <p className="text-[15px] text-ink-2">You can still message the patient afterwards.</p>
      </Dialog>
      <Sheet open={sheet !== null} side={sheet ?? "right"} onClose={() => setSheet(null)} title="Patient details" description="Lin Mei · 72 · Mandarin">
        <div className="space-y-3">
          <Skeleton lines={4} />
          <Skeleton className="h-24" />
        </div>
      </Sheet>
    </Section>
  );
}

// ---------------------------------------------------------------------------------------------------------- patterns

function PatternSection({ level }: { level: React.RefObject<number> }) {
  const [orig, setOrig] = useState(false);
  return (
    <Section
      id="patterns"
      title="Patterns"
      lead="How the pieces combine. Nurse: three panes (inbox · conversation · Kiro). Patient: one column, big type, one obvious action. Kiro content always carries the Kiro avatar; translations carry a quiet 'Translated' link."
    >
      {/* Nurse three-pane */}
      <div className="overflow-hidden rounded-2xl border border-line bg-surface shadow-raised">
        <div className="grid min-h-[440px] grid-cols-1 md:grid-cols-[240px_1fr] xl:grid-cols-[260px_1fr_320px]">
          <aside className="hidden border-r border-line bg-bg md:block">
            <div className="flex h-14 items-center justify-between border-b border-line px-4">
              <KiroLogo size={20} />
              <Avatar name="Nurse Aisha" size="xs" />
            </div>
            <div className="p-2">
              {[
                ["Lin Mei", "Missed call · 2m", true],
                ["Tan Wei", "Thanks, see you Thursday", false],
                ["Rahman S.", "Booking requested", false],
              ].map(([n, sub, active]) => (
                <div key={n as string} className={cx("flex items-center gap-3 rounded-lg px-3 py-2.5", active ? "bg-surface shadow-card ring-1 ring-line" : "hover:bg-sunken")}>
                  <Avatar name={n as string} size="sm" />
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-sm font-medium text-ink">{n}</p>
                    <p className={cx("truncate text-caption", active ? "text-danger" : "text-muted")}>{sub}</p>
                  </div>
                </div>
              ))}
            </div>
          </aside>
          <section className="flex flex-col">
            <div className="flex h-14 items-center gap-3 border-b border-line px-5">
              <Avatar name="Lin Mei" size="sm" />
              <div className="min-w-0 flex-1">
                <p className="text-sm font-semibold text-ink">Lin Mei</p>
                <p className="text-caption text-muted">中文 · Patient</p>
              </div>
              <Button size="sm" variant="primary" icon={<Phone aria-hidden />}>
                Call
              </Button>
            </div>
            <div className="flex-1 space-y-5 px-5 py-6">
              <div className="max-w-[80%]">
                <div className="rounded-2xl rounded-bl-md bg-sunken px-4 py-2.5 text-[15px] text-ink">
                  {orig ? <span lang="zh">我早上吃药以后有点头晕。</span> : "I felt a little dizzy after taking my medicine this morning."}
                </div>
                <TranslatedToggle className="mt-1.5 ml-1" showingOriginal={orig} onToggle={() => setOrig((o) => !o)} />
              </div>
              <div className="ml-auto max-w-[80%] rounded-2xl rounded-br-md bg-ink px-4 py-2.5 text-[15px] text-bg">
                Thank you for telling me. Are you feeling dizzy right now?
              </div>
            </div>
            <div className="border-t border-line p-3">
              <div className="flex items-center gap-2 rounded-full border border-line-strong bg-surface py-1 pr-1 pl-4 shadow-card">
                <span className="flex-1 text-[15px] text-muted">Write a message…</span>
                <IconButton label="Send" variant="primary" size="sm">
                  <Send aria-hidden />
                </IconButton>
              </div>
            </div>
          </section>
          <aside className="hidden border-l border-line bg-bg xl:block">
            <div className="flex h-14 items-center gap-2 border-b border-line px-4">
              <KiroAvatar size={22} />
              <p className="text-sm font-semibold text-ink">Kiro</p>
            </div>
            <div className="space-y-3 p-4">
              <Card padding="sm" className="space-y-2">
                <KiroByline note="Suggestion" />
                <p className="text-sm text-ink-2">Offer the nearest free slot: Thu 4 Dec, 3:00 pm with Dr Chen.</p>
                <div className="flex gap-2 pt-1">
                  <Button size="xs" variant="primary">
                    Send offer
                  </Button>
                  <Button size="xs" variant="ghost">
                    Change
                  </Button>
                </div>
              </Card>
              <Card padding="sm" className="space-y-1.5">
                <p className="text-caption font-medium text-muted">Notes</p>
                <p className="text-sm text-ink-2">Dizziness after morning dose; started new medication on Monday.</p>
              </Card>
            </div>
          </aside>
        </div>
      </div>

      {/* Patient phone */}
      <div className="mt-6 grid gap-6 md:grid-cols-2">
        <div className="mx-auto w-full max-w-[380px] overflow-hidden rounded-[36px] border border-line bg-bg shadow-raised">
          <div className="flex items-center justify-between px-5 pt-5">
            <KiroLogo size={22} />
            <IconButton label="Settings" size="lg">
              <Settings2 aria-hidden />
            </IconButton>
          </div>
          <div className="px-5 pt-6 pb-6">
            <p lang="zh" className="text-title font-semibold text-ink">
              林女士，下午好
            </p>
            <p lang="zh" className="mt-1 text-body-lg text-muted">
              Aisha 护士今天在线。
            </p>
            <Button variant="primary" size="xl" className="mt-6 w-full" icon={<Phone aria-hidden />}>
              <span lang="zh">打给护士</span>
            </Button>
            <div className="mt-4 flex items-center gap-3 rounded-2xl border border-line bg-surface p-4 shadow-card">
              <KiroAvatar size={48} state="idle" />
              <div className="min-w-0 flex-1" lang="zh">
                <p className="text-[17px] font-semibold text-ink">和 Kiro 聊聊</p>
                <p className="text-[15px] text-muted">今天过得怎么样？</p>
              </div>
              <ChevronRight aria-hidden className="size-5 text-faint" />
            </div>
          </div>
        </div>
        <div className="theme-dark mx-auto flex w-full max-w-[380px] flex-col items-center overflow-hidden rounded-[36px] border border-line px-6 py-10">
          <Badge tone="neutral" className="mb-10">
            <span className="nums">04:12</span>
          </Badge>
          <Avatar name="Nurse Aisha" size="xl" />
          <p className="mt-5 text-title font-semibold">Nurse Aisha</p>
          <p className="mt-1 flex items-center gap-2 text-sm text-muted">
            <KiroAvatar size={18} state="speaking" level={level} /> Kiro is translating
          </p>
          <div className="mt-8 w-full rounded-2xl bg-sunken px-4 py-3 text-[17px] leading-relaxed" lang="zh">
            星期四下午三点可以吗？
          </div>
          <div className="mt-10 flex items-center gap-5">
            <IconButton label="Mute" variant="secondary" size="xl">
              <Mic aria-hidden />
            </IconButton>
            <IconButton label="End call" variant="destructive" size="xl">
              <PhoneOff aria-hidden />
            </IconButton>
            <IconButton label="Hear Kiro" variant="secondary" size="xl">
              <Volume2 aria-hidden />
            </IconButton>
          </div>
        </div>
      </div>
    </Section>
  );
}
