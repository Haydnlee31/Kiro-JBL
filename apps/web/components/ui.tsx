"use client";
// Kiro UI primitives. One file on purpose: screens import from "@/components/ui" (or "../ui").
// Shared UI primitives; the live reference is /design.
import { AlertTriangle, Check, CheckCircle2, ChevronDown, Info, X } from "lucide-react";
import {
  type ButtonHTMLAttributes,
  type HTMLAttributes,
  type InputHTMLAttributes,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactElement,
  type ReactNode,
  type Ref,
  type TextareaHTMLAttributes,
  type SelectHTMLAttributes,
  cloneElement,
  createContext,
  forwardRef,
  useCallback,
  useContext,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from "react";

export function cx(...c: (string | false | null | undefined)[]) {
  return c.filter(Boolean).join(" ");
}

// =============================================================================================== Button

export type ButtonVariant = "primary" | "secondary" | "ghost" | "danger" | "destructive" | "accent";
export type ButtonSize = "xs" | "sm" | "md" | "lg" | "xl";

const buttonVariants: Record<ButtonVariant, string> = {
  // Near-black pill. The default call to action. Adapts inside .theme-dark (ink becomes light).
  primary: "bg-ink text-bg hover:bg-ink/85 shadow-[inset_0_1px_0_rgb(255_255_255/0.14)]",
  secondary: "bg-surface text-ink border border-line-strong shadow-card hover:bg-sunken",
  ghost: "text-ink-2 hover:bg-sunken hover:text-ink",
  // Quiet destructive (decline, remove). Use `destructive` for the one irreversible red action (End call).
  danger: "bg-surface text-danger border border-line-strong hover:bg-danger-soft hover:border-danger/30",
  destructive: "bg-danger text-white hover:bg-danger-hover",
  accent: "bg-accent text-white hover:bg-accent-hover",
};
const buttonSizes: Record<ButtonSize, string> = {
  xs: "h-8 px-3 text-caption gap-1.5 [&_svg]:size-3.5",
  sm: "h-9 px-3.5 text-sm gap-1.5 [&_svg]:size-4",
  md: "h-10 pointer-coarse:h-11 px-4 text-[15px] gap-2 [&_svg]:size-4",
  lg: "h-12 px-6 text-base gap-2 [&_svg]:size-5", // patient default (48px)
  xl: "h-14 px-7 text-lg gap-2.5 [&_svg]:size-5", // patient hero action (56px)
};

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  loading?: boolean;
  /** Leading icon (lucide, aria-hidden). Replaced by a spinner while loading. */
  icon?: ReactNode;
  iconRight?: ReactNode;
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = "secondary", size = "md", loading, icon, iconRight, className, children, disabled, ...rest },
  ref,
) {
  return (
    <button
      ref={ref}
      className={cx(
        "inline-flex shrink-0 select-none items-center justify-center rounded-full font-medium whitespace-nowrap",
        "transition-[background-color,border-color,color,box-shadow,transform] duration-150 active:scale-[0.985]",
        "disabled:pointer-events-none disabled:opacity-45 [&_svg]:shrink-0",
        buttonVariants[variant],
        buttonSizes[size],
        className,
      )}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      {...rest}
    >
      {loading ? <SpinnerIcon className="size-4" /> : icon}
      {children}
      {iconRight}
    </button>
  );
});

export type IconButtonVariant = "ghost" | "secondary" | "primary" | "destructive" | "accent";
export interface IconButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  /** Required accessible name (also shown as the native tooltip unless `title={null}`-like hideTitle). */
  label: string;
  size?: "sm" | "md" | "lg" | "xl";
  variant?: IconButtonVariant;
  hideTitle?: boolean;
}

export const IconButton = forwardRef<HTMLButtonElement, IconButtonProps>(function IconButton(
  { label, children, className, size = "md", variant = "ghost", hideTitle, type = "button", ...rest },
  ref,
) {
  return (
    <button
      ref={ref}
      type={type}
      aria-label={label}
      title={hideTitle ? undefined : label}
      className={cx(
        "inline-flex shrink-0 items-center justify-center rounded-full transition-colors duration-150 active:scale-[0.97] disabled:pointer-events-none disabled:opacity-40",
        variant === "ghost" && "text-ink-2 hover:bg-sunken hover:text-ink",
        variant === "secondary" && "border border-line-strong bg-surface text-ink shadow-card hover:bg-sunken",
        variant === "primary" && "bg-ink text-bg hover:bg-ink/85",
        variant === "destructive" && "bg-danger text-white hover:bg-danger-hover",
        variant === "accent" && "bg-accent text-white hover:bg-accent-hover",
        size === "sm" && "size-8 [&_svg]:size-4",
        size === "md" && "size-10 pointer-coarse:size-11 [&_svg]:size-[18px]",
        size === "lg" && "size-12 [&_svg]:size-5",
        size === "xl" && "size-16 [&_svg]:size-6",
        className,
      )}
      {...rest}
    >
      {children}
    </button>
  );
});

// =============================================================================================== Badge / Pill

export type BadgeTone = "neutral" | "accent" | "success" | "warn" | "danger" | "outline" | "kiro";
const badgeTones: Record<BadgeTone, string> = {
  neutral: "bg-sunken text-ink-2",
  accent: "bg-accent-soft text-accent-ink",
  success: "bg-success-soft text-success",
  warn: "bg-warn-soft text-warn",
  danger: "bg-danger-soft text-danger",
  outline: "border border-line-strong text-ink-2",
  kiro: "bg-dawn-soft text-ink-2 ring-1 ring-inset ring-line",
};

export function Badge({
  tone = "neutral",
  size = "md",
  icon,
  children,
  className,
  ...rest
}: { tone?: BadgeTone; size?: "sm" | "md"; icon?: ReactNode; children: ReactNode; className?: string } & HTMLAttributes<HTMLSpanElement>) {
  return (
    <span
      className={cx(
        "inline-flex items-center gap-1 rounded-full font-medium whitespace-nowrap [&_svg]:size-3.5 [&_svg]:shrink-0",
        size === "md" ? "h-6 px-2.5 text-caption" : "h-5 px-2 text-[12px]",
        badgeTones[tone],
        className,
      )}
      {...rest}
    >
      {icon}
      {children}
    </span>
  );
}
/** Alias: a Pill is a Badge. */
export const Pill = Badge;

/** Online/offline etc. Always a shape + text, never colour alone. */
export function StatusDot({
  on,
  label,
  tone,
  pulse,
  className,
}: {
  on: boolean;
  label: ReactNode;
  tone?: "success" | "accent" | "warn" | "danger";
  pulse?: boolean;
  className?: string;
}) {
  const color = { success: "bg-success", accent: "bg-accent", warn: "bg-warn", danger: "bg-danger" }[tone ?? "success"];
  return (
    <span className={cx("inline-flex items-center gap-1.5 text-caption font-medium text-ink-2", className)}>
      <span aria-hidden className="relative inline-flex size-2">
        {on && pulse && <span className={cx("anim-ring absolute inset-0 rounded-full", color)} />}
        <span className={cx("relative inline-block size-2 rounded-full", on ? color : "border-[1.5px] border-muted bg-transparent")} />
      </span>
      {label}
    </span>
  );
}

// =============================================================================================== Spinner / Skeleton

function SpinnerIcon({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" aria-hidden className={cx("animate-spin", className)}>
      <circle cx="12" cy="12" r="9" stroke="currentColor" strokeOpacity="0.18" strokeWidth="2.5" />
      <path d="M21 12a9 9 0 0 0-9-9" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" />
    </svg>
  );
}

export function Spinner({
  label = "Loading",
  hideLabel,
  size = "md",
  className,
}: {
  label?: string;
  hideLabel?: boolean;
  size?: "sm" | "md" | "lg";
  className?: string;
}) {
  return (
    <span role="status" className={cx("inline-flex items-center gap-2 text-sm text-muted", className)}>
      <SpinnerIcon className={size === "sm" ? "size-3.5" : size === "lg" ? "size-6" : "size-4"} />
      <span className={hideLabel ? "sr-only" : undefined}>{label}</span>
    </span>
  );
}

export function Skeleton({ className, lines }: { className?: string; lines?: number }) {
  if (lines && lines > 1)
    return (
      <div aria-hidden className={cx("flex flex-col gap-2", className)}>
        {Array.from({ length: lines }, (_, i) => (
          <div key={i} className="skeleton h-3.5" style={{ width: i === lines - 1 ? "60%" : "100%" }} />
        ))}
      </div>
    );
  return <div aria-hidden className={cx("skeleton h-4", className)} />;
}

// =============================================================================================== Notice / Empty

/**
 * Quiet inline message for errors, state and outcomes. NOT for disclaimers ("may be inaccurate", "demo", …):
 * those are not shown in the product UI.
 */
export function Notice({
  tone = "neutral",
  title,
  children,
  action,
  className,
  role,
  icon,
}: {
  tone?: "neutral" | "warn" | "danger" | "success";
  title?: ReactNode;
  children?: ReactNode;
  action?: ReactNode;
  className?: string;
  role?: string;
  icon?: ReactNode;
}) {
  const Icon = tone === "danger" || tone === "warn" ? AlertTriangle : tone === "success" ? CheckCircle2 : Info;
  return (
    <div
      role={role ?? (tone === "danger" ? "alert" : undefined)}
      className={cx(
        "flex gap-3 rounded-lg border px-4 py-3 text-[15px]",
        tone === "danger" && "border-danger/20 bg-danger-soft",
        tone === "warn" && "border-warn/20 bg-warn-soft",
        tone === "success" && "border-success/20 bg-success-soft",
        tone === "neutral" && "border-line bg-sunken",
      )}
    >
      <span
        aria-hidden
        className={cx(
          "mt-0.5 shrink-0 [&_svg]:size-4",
          tone === "danger" ? "text-danger" : tone === "warn" ? "text-warn" : tone === "success" ? "text-success" : "text-muted",
        )}
      >
        {icon ?? <Icon />}
      </span>
      <div className={cx("min-w-0 flex-1", className)}>
        {title && <p className="font-medium text-ink">{title}</p>}
        {children && <div className={title ? "mt-0.5 text-ink-2" : "text-ink-2"}>{children}</div>}
        {action && <div className="mt-2.5">{action}</div>}
      </div>
    </div>
  );
}

/** Polished empty state: soft icon tile, title, one line of help, optional action. */
export function EmptyState({
  icon,
  title,
  children,
  action,
  size = "md",
  className,
}: {
  icon?: ReactNode;
  title: ReactNode;
  children?: ReactNode;
  action?: ReactNode;
  size?: "sm" | "md";
  className?: string;
}) {
  return (
    <div className={cx("flex flex-col items-center justify-center text-center", size === "md" ? "gap-3 px-6 py-14" : "gap-2 px-4 py-8", className)}>
      {icon && (
        <div
          aria-hidden
          className={cx(
            "mb-1 flex items-center justify-center rounded-2xl border border-line bg-surface text-muted shadow-raised",
            size === "md" ? "size-12 [&_svg]:size-5" : "size-10 [&_svg]:size-[18px]",
          )}
        >
          {icon}
        </div>
      )}
      <p className={cx("font-medium text-ink", size === "md" ? "text-base" : "text-[15px]")}>{title}</p>
      {children && <div className="max-w-sm text-[15px] leading-relaxed text-muted">{children}</div>}
      {action && <div className="mt-2">{action}</div>}
    </div>
  );
}
/** Back-compat name. */
export function Empty(props: { icon?: ReactNode; title: string; children?: ReactNode; action?: ReactNode }) {
  return <EmptyState size="sm" {...props} />;
}

// =============================================================================================== Card

export function Card({
  padding = "md",
  interactive,
  selected,
  className,
  children,
  ...rest
}: {
  padding?: "none" | "sm" | "md" | "lg";
  interactive?: boolean;
  selected?: boolean;
  className?: string;
  children?: ReactNode;
} & HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cx(
        "rounded-xl border bg-surface shadow-card",
        selected ? "border-ink/40 ring-1 ring-ink/10" : "border-line",
        interactive && "transition-[border-color,box-shadow] duration-150 hover:border-line-strong hover:shadow-raised",
        padding === "sm" && "p-3",
        padding === "md" && "p-5",
        padding === "lg" && "p-6 sm:p-8",
        className,
      )}
      {...rest}
    >
      {children}
    </div>
  );
}

export function CardHeader({
  title,
  description,
  action,
  icon,
  className,
}: {
  title: ReactNode;
  description?: ReactNode;
  action?: ReactNode;
  icon?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cx("mb-4 flex items-start gap-3", className)}>
      {icon && (
        <span aria-hidden className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-sunken text-ink-2 [&_svg]:size-[18px]">
          {icon}
        </span>
      )}
      <div className="min-w-0 flex-1">
        <h3 className="text-[15px] font-semibold text-ink">{title}</h3>
        {description && <p className="mt-0.5 text-sm text-muted">{description}</p>}
      </div>
      {action && <div className="shrink-0">{action}</div>}
    </div>
  );
}

// =============================================================================================== Avatar (people)

const avatarSizes = {
  xs: "size-6 text-[10px]",
  sm: "size-8 text-[12px]",
  md: "size-10 text-sm",
  lg: "size-16 text-xl",
  xl: "size-24 text-3xl",
} as const;

/** People are neutral initials. Only Kiro is coloured (use <KiroAvatar/> for Kiro). */
export function Avatar({ name, size = "md", className }: { name: string; size?: keyof typeof avatarSizes; className?: string }) {
  const initials = name
    .replace(/\(.*?\)/g, "")
    .trim()
    .split(/\s+/)
    .slice(-2)
    .map((w) => w[0])
    .join("")
    .toUpperCase();
  return (
    <span
      aria-hidden
      className={cx(
        "inline-flex shrink-0 select-none items-center justify-center rounded-full bg-sunken font-medium tracking-tight text-ink-2 ring-1 ring-inset ring-line",
        avatarSizes[size],
        className,
      )}
    >
      {initials}
    </span>
  );
}

// =============================================================================================== Form controls

export function Field({
  label,
  hint,
  error,
  optional,
  children,
  htmlFor,
  className,
}: {
  label: ReactNode;
  hint?: ReactNode;
  error?: ReactNode;
  optional?: boolean;
  children: ReactNode;
  htmlFor?: string;
  className?: string;
}) {
  return (
    <div className={cx("flex flex-col gap-1.5", className)}>
      <label htmlFor={htmlFor} className="text-sm font-medium text-ink-2">
        {label}
        {optional && <span className="ml-1 font-normal text-muted">(optional)</span>}
      </label>
      {children}
      {error ? (
        <p className="text-caption text-danger" role="alert">
          {error}
        </p>
      ) : (
        hint && <p className="text-caption text-muted">{hint}</p>
      )}
    </div>
  );
}

const controlBase =
  "w-full rounded-md border border-line-strong bg-surface text-ink shadow-card placeholder:text-muted transition-[border-color,box-shadow] duration-150 hover:border-ink/25 focus:border-accent focus:outline-none focus:ring-[3px] focus:ring-accent/15 disabled:opacity-50 aria-[invalid=true]:border-danger aria-[invalid=true]:focus:ring-danger/15";

/** Class string for raw <input>/<select>. Prefer <Input/> in new code. */
export const inputCls = cx(controlBase, "h-10 pointer-coarse:h-11 px-3.5 text-[15px]");
export const textareaCls = cx(controlBase, "min-h-24 px-3.5 py-2.5 text-[15px] leading-relaxed");
const inputLg = "h-12 px-4 text-[17px]";

export const Input = forwardRef<HTMLInputElement, Omit<InputHTMLAttributes<HTMLInputElement>, "size"> & { size?: "md" | "lg"; invalid?: boolean }>(
  function Input({ size = "md", invalid, className, ...rest }, ref) {
    return (
      <input
        ref={ref}
        aria-invalid={invalid || undefined}
        className={cx(size === "lg" ? cx(controlBase, inputLg) : inputCls, className)}
        {...rest}
      />
    );
  },
);

export const Textarea = forwardRef<
  HTMLTextAreaElement,
  TextareaHTMLAttributes<HTMLTextAreaElement> & { size?: "md" | "lg"; invalid?: boolean }
>(function Textarea({ size = "md", invalid, className, ...rest }, ref) {
  return (
    <textarea
      ref={ref}
      aria-invalid={invalid || undefined}
      className={cx(textareaCls, size === "lg" && "px-4 py-3 text-[17px]", className)}
      {...rest}
    />
  );
});

export const Select = forwardRef<HTMLSelectElement, Omit<SelectHTMLAttributes<HTMLSelectElement>, "size"> & { size?: "md" | "lg" }>(
  function Select({ size = "md", className, children, ...rest }, ref) {
    return (
      <span className={cx("relative block", className)}>
        <select ref={ref} className={cx(size === "lg" ? cx(controlBase, inputLg) : inputCls, "appearance-none pr-10")} {...rest}>
          {children}
        </select>
        <ChevronDown aria-hidden className="pointer-events-none absolute top-1/2 right-3.5 size-4 -translate-y-1/2 text-muted" />
      </span>
    );
  },
);

export function Switch({
  checked,
  onChange,
  label,
  description,
  disabled,
  testId,
  size = "md",
  labelPosition = "end",
  hideLabel,
  className,
}: {
  checked: boolean;
  onChange: (v: boolean) => void;
  label: ReactNode;
  description?: ReactNode;
  disabled?: boolean;
  testId?: string;
  size?: "md" | "lg";
  /** "start" puts the text on the left and the switch on the right (settings rows). */
  labelPosition?: "start" | "end";
  hideLabel?: boolean;
  className?: string;
}) {
  const id = useId();
  const lg = size === "lg";
  const control = (
    <button
      id={id}
      type="button"
      role="switch"
      aria-checked={checked}
      aria-describedby={description ? `${id}-d` : undefined}
      aria-label={hideLabel && typeof label === "string" ? label : undefined}
      disabled={disabled}
      data-testid={testId}
      onClick={() => onChange(!checked)}
      className={cx(
        "relative inline-flex shrink-0 items-center rounded-full transition-colors duration-200 disabled:opacity-45",
        lg ? "h-8 w-[52px]" : "h-6 w-10",
        labelPosition === "end" && !!description && "mt-0.5",
        checked ? "bg-accent" : "bg-line-strong",
      )}
    >
      <span
        aria-hidden
        className={cx(
          "inline-block rounded-full bg-white shadow-[0_1px_3px_rgb(0_0_0/0.2)] transition-transform duration-200 ease-[var(--ease-out)]",
          lg ? "size-6" : "size-[18px]",
          checked ? (lg ? "translate-x-[24px]" : "translate-x-[19px]") : "translate-x-[3px]",
        )}
      />
    </button>
  );
  if (hideLabel) return <span className={className}>{control}</span>;
  const text = (
    <label htmlFor={id} className="min-w-0 flex-1 cursor-pointer">
      <span className={cx("block font-medium text-ink", lg && "text-[17px]")}>
        {label} <span className="sr-only">{checked ? "(on)" : "(off)"}</span>
      </span>
      {description && (
        <span id={`${id}-d`} className="mt-0.5 block text-sm text-muted">
          {description}
        </span>
      )}
    </label>
  );
  return (
    <div className={cx("flex gap-3", labelPosition === "start" ? "items-center justify-between" : description ? "items-start" : "items-center", className)}>
      {labelPosition === "start" ? (
        <>
          {text}
          {control}
        </>
      ) : (
        <>
          {control}
          {text}
        </>
      )}
    </div>
  );
}

// =============================================================================================== Tabs / SegmentedControl

export interface TabItem<T extends string> {
  id: T;
  label: ReactNode;
  icon?: ReactNode;
  count?: number;
  disabled?: boolean;
}

function rovingKey<T>(e: ReactKeyboardEvent, list: T[], idx: number, select: (t: T, i: number) => void) {
  let n = -1;
  if (e.key === "ArrowRight" || e.key === "ArrowDown") n = (idx + 1) % list.length;
  else if (e.key === "ArrowLeft" || e.key === "ArrowUp") n = (idx - 1 + list.length) % list.length;
  else if (e.key === "Home") n = 0;
  else if (e.key === "End") n = list.length - 1;
  if (n < 0) return;
  e.preventDefault();
  select(list[n], n);
}

/**
 * Tabs (role=tablist). `variant="underline"` for page/pane sections, `"pill"` for compact panels.
 * Pair each tab with <TabPanel idBase={…} id={…}> so aria-controls/labelledby line up.
 */
export function Tabs<T extends string>({
  items,
  value,
  onChange,
  variant = "underline",
  size = "md",
  idBase,
  className,
  "aria-label": ariaLabel,
}: {
  items: TabItem<T>[];
  value: T;
  onChange: (id: T) => void;
  variant?: "underline" | "pill";
  size?: "sm" | "md";
  idBase?: string;
  className?: string;
  "aria-label"?: string;
}) {
  const auto = useId();
  const base = idBase ?? auto;
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const enabled = items.filter((i) => !i.disabled);
  return (
    <div
      role="tablist"
      aria-label={ariaLabel}
      className={cx(
        "flex items-center",
        variant === "underline" ? "gap-5 border-b border-line" : "gap-1 rounded-full bg-sunken p-1",
        className,
      )}
    >
      {items.map((t, i) => {
        const active = t.id === value;
        return (
          <button
            key={t.id}
            ref={(el) => {
              refs.current[i] = el;
            }}
            id={`${base}-tab-${t.id}`}
            type="button"
            role="tab"
            aria-selected={active}
            aria-controls={idBase ? `${base}-panel-${t.id}` : undefined}
            tabIndex={active ? 0 : -1}
            disabled={t.disabled}
            onClick={() => onChange(t.id)}
            onKeyDown={(e) =>
              rovingKey(e, enabled, enabled.indexOf(t), (n) => {
                onChange(n.id);
                refs.current[items.indexOf(n)]?.focus();
              })
            }
            className={cx(
              "relative inline-flex items-center gap-1.5 font-medium whitespace-nowrap transition-colors duration-150 disabled:opacity-40 [&_svg]:size-4",
              variant === "underline" &&
                cx(
                  size === "sm" ? "h-9 text-sm" : "h-11 text-[15px]",
                  "-mb-px border-b-2",
                  active ? "border-ink text-ink" : "border-transparent text-muted hover:text-ink",
                ),
              variant === "pill" &&
                cx(
                  size === "sm" ? "h-7 px-3 text-caption" : "h-8 px-3.5 text-sm",
                  "rounded-full",
                  active ? "bg-surface text-ink shadow-[0_1px_2px_rgb(0_0_0/0.08),0_0_0_1px_var(--color-line)]" : "text-muted hover:text-ink",
                ),
            )}
          >
            {t.icon}
            {t.label}
            {t.count != null && t.count > 0 && (
              <span
                className={cx(
                  "nums ml-0.5 inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-full px-1 text-[11px] font-semibold",
                  active ? "bg-ink text-bg" : "bg-line text-ink-2",
                )}
              >
                {t.count}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}

export function TabPanel({
  idBase,
  id,
  hidden,
  children,
  className,
}: {
  idBase: string;
  id: string;
  hidden?: boolean;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div role="tabpanel" id={`${idBase}-panel-${id}`} aria-labelledby={`${idBase}-tab-${id}`} hidden={hidden} className={className}>
      {children}
    </div>
  );
}

/** Mutually exclusive choice (role=radiogroup), e.g. language or a view mode. */
export function SegmentedControl<T extends string>({
  options,
  value,
  onChange,
  size = "md",
  fullWidth,
  className,
  "aria-label": ariaLabel,
}: {
  options: { value: T; label: ReactNode; icon?: ReactNode; disabled?: boolean }[];
  value: T;
  onChange: (v: T) => void;
  size?: "sm" | "md" | "lg";
  fullWidth?: boolean;
  className?: string;
  "aria-label": string;
}) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  return (
    <div
      role="radiogroup"
      aria-label={ariaLabel}
      className={cx("inline-flex gap-1 rounded-full bg-sunken p-1", fullWidth && "flex w-full", className)}
    >
      {options.map((o, i) => {
        const active = o.value === value;
        return (
          <button
            key={o.value}
            ref={(el) => {
              refs.current[i] = el;
            }}
            type="button"
            role="radio"
            aria-checked={active}
            tabIndex={active ? 0 : -1}
            disabled={o.disabled}
            onClick={() => onChange(o.value)}
            onKeyDown={(e) =>
              rovingKey(e, options, i, (n, ni) => {
                onChange(n.value);
                refs.current[ni]?.focus();
              })
            }
            className={cx(
              "inline-flex items-center justify-center gap-1.5 rounded-full font-medium whitespace-nowrap transition-[background-color,color,box-shadow] duration-150 disabled:opacity-40 [&_svg]:size-4",
              fullWidth && "flex-1",
              size === "sm" && "h-7 px-3 text-caption",
              size === "md" && "h-8 px-3.5 text-sm",
              size === "lg" && "h-11 px-5 text-base",
              active ? "bg-surface text-ink shadow-[0_1px_2px_rgb(0_0_0/0.08),0_0_0_1px_var(--color-line)]" : "text-muted hover:text-ink",
            )}
          >
            {o.icon}
            {o.label}
          </button>
        );
      })}
    </div>
  );
}

// =============================================================================================== Dialog / Sheet

const modalStack: HTMLElement[] = [];
let originalOverflow = "";

function useFocusTrap(open: boolean, node: React.RefObject<HTMLElement | null>, onEscape: (() => void) | null) {
  const esc = useRef(onEscape);
  esc.current = onEscape;
  useEffect(() => {
    if (!open) return;
    const prev = document.activeElement as HTMLElement | null;
    const el = node.current;
    if (!el) return;
    if (!modalStack.length) originalOverflow = document.body.style.overflow;
    modalStack.push(el);
    document.body.style.overflow = "hidden";
    const focusables = () =>
      Array.from(
        el.querySelectorAll<HTMLElement>(
          'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), details > summary:first-of-type, [tabindex]:not([tabindex="-1"])',
        ),
      ).filter((f) => f.tabIndex >= 0 && !f.matches(":disabled") && f.getClientRects().length > 0);
    const auto = el.querySelector<HTMLElement>("[data-autofocus]");
    (auto ?? focusables().find((f) => !f.hasAttribute("data-dialog-close")) ?? focusables()[0] ?? el).focus();
    const onKey = (e: KeyboardEvent) => {
      if (modalStack.at(-1) !== el || e.defaultPrevented) return;
      if (e.key === "Escape" && esc.current) {
        e.preventDefault();
        esc.current();
      }
      if (e.key !== "Tab") return;
      const f = focusables();
      const first = f[0] ?? el;
      const last = f.at(-1) ?? el;
      const current = document.activeElement as HTMLElement | null;
      if (!current || !f.includes(current) || current === (e.shiftKey ? first : last)) {
        e.preventDefault();
        (e.shiftKey ? last : first).focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      const wasTop = modalStack.at(-1) === el;
      modalStack.splice(modalStack.indexOf(el), 1);
      const top = modalStack.at(-1);
      if (!top) document.body.style.overflow = originalOverflow;
      if (wasTop) {
        if (prev?.isConnected && (!top || top.contains(prev))) prev.focus();
        else top?.focus();
      }
    };
  }, [open, node]);
}

interface ModalProps {
  open: boolean;
  onClose: () => void;
  title?: ReactNode;
  description?: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
  labelledBy?: string;
  className?: string;
  dismissible?: boolean;
}

/**
 * Modal dialog: focus trap, Escape and backdrop click to close (when dismissible), scroll lock.
 * Bottom sheet on phones, centred card from `sm` up.
 */
export function Dialog({
  size = "md",
  ...p
}: ModalProps & {
  size?: "sm" | "md" | "lg";
}) {
  return <Modal {...p} placement="center" size={size} />;
}

/** Side sheet (desktop detail panels, settings) or bottom sheet (patient pickers). */
export function Sheet({ side = "right", ...p }: ModalProps & { side?: "right" | "bottom" }) {
  return <Modal {...p} placement={side} size="md" />;
}

function Modal({
  open,
  onClose,
  title,
  description,
  children,
  footer,
  labelledBy,
  className,
  dismissible = true,
  placement,
  size,
}: ModalProps & { placement: "center" | "right" | "bottom"; size: "sm" | "md" | "lg" }) {
  const ref = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const descId = useId();
  useFocusTrap(open, ref, dismissible ? onClose : null);
  if (!open) return null;
  return (
    <div
      className={cx(
        "anim-overlay fixed inset-0 z-50 flex bg-overlay backdrop-blur-[2px]",
        placement === "center" && "items-end justify-center sm:items-center sm:p-6",
        placement === "bottom" && "items-end justify-center",
        placement === "right" && "items-stretch justify-end",
      )}
      onMouseDown={(e) => {
        if (dismissible && e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={ref}
        role="dialog"
        aria-modal="true"
        aria-labelledby={labelledBy ?? (title ? titleId : undefined)}
        aria-describedby={description ? descId : undefined}
        tabIndex={-1}
        className={cx(
          "flex max-h-[92dvh] w-full flex-col bg-surface shadow-pop outline-none",
          placement === "center" &&
            cx(
              "anim-sheet-up rounded-t-2xl sm:rounded-2xl",
              size === "sm" && "sm:max-w-sm",
              size === "md" && "sm:max-w-lg",
              size === "lg" && "sm:max-w-2xl",
            ),
          placement === "bottom" && "anim-sheet-up rounded-t-2xl sm:max-w-lg",
          placement === "right" && "anim-sheet-left h-dvh max-h-dvh max-w-md border-l border-line",
          className,
        )}
      >
        {placement !== "right" && (
          <span aria-hidden className="mx-auto mt-2.5 h-1 w-9 shrink-0 rounded-full bg-line-strong sm:hidden" />
        )}
        {(title || dismissible) && (
          <div className="flex shrink-0 items-start justify-between gap-3 px-6 pt-5 pb-1">
            <div className="min-w-0">
              {title && (
                <h2 id={titleId} className="text-lg font-semibold tracking-tight text-ink">
                  {title}
                </h2>
              )}
              {description && (
                <p id={descId} className="mt-1 text-[15px] text-muted">
                  {description}
                </p>
              )}
            </div>
            {dismissible && (
              <IconButton label="Close" onClick={onClose} size="sm" className="-mr-2 -mt-1" data-dialog-close>
                <X aria-hidden />
              </IconButton>
            )}
          </div>
        )}
        <div className="min-h-0 flex-1 overflow-y-auto px-6 pt-3 pb-6">{children}</div>
        {footer && (
          <div className="safe-bottom flex shrink-0 flex-wrap justify-end gap-2 border-t border-line px-6 pt-4">{footer}</div>
        )}
      </div>
    </div>
  );
}

// =============================================================================================== Popover / Menu

export interface TriggerProps {
  ref: Ref<HTMLButtonElement>;
  onClick: () => void;
  "aria-expanded": boolean;
  "aria-haspopup": "menu" | "dialog";
  "aria-controls": string;
}

function useDismiss(open: boolean, root: React.RefObject<HTMLElement | null>, close: () => void) {
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (root.current && !root.current.contains(e.target as Node)) close();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") close();
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open, root, close]);
}

/** Non-modal floating panel anchored to a trigger. Escape / outside click closes and returns focus. */
export function Popover({
  trigger,
  children,
  align = "start",
  side = "bottom",
  className,
  role = "dialog",
  label,
}: {
  trigger: (p: TriggerProps) => ReactNode;
  children: ReactNode | ((close: () => void) => ReactNode);
  align?: "start" | "end";
  side?: "bottom" | "top";
  className?: string;
  role?: "dialog" | "menu";
  label?: string;
}) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const btn = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const id = useId();
  const close = useCallback(() => {
    setOpen(false);
    btn.current?.focus();
  }, []);
  useDismiss(open, root, close);
  useEffect(() => {
    if (!open) return;
    const first = panel.current?.querySelector<HTMLElement>('[role="menuitem"],[role="menuitemcheckbox"],button,[href],input,[tabindex]');
    first?.focus();
  }, [open]);
  return (
    <div ref={root} className="relative inline-flex">
      {trigger({
        ref: btn,
        onClick: () => setOpen((o) => !o),
        "aria-expanded": open,
        "aria-haspopup": role === "menu" ? "menu" : "dialog",
        "aria-controls": id,
      })}
      {open && (
        <div
          ref={panel}
          id={id}
          role={role}
          aria-label={label}
          className={cx(
            "anim-pop absolute z-40 min-w-56 rounded-xl border border-line bg-surface p-1.5 shadow-pop",
            side === "bottom" ? "top-full mt-2" : "bottom-full mb-2",
            align === "start" ? "left-0" : "right-0",
            className,
          )}
          onKeyDown={(e) => {
            if (role !== "menu") return;
            const items = Array.from(
              panel.current?.querySelectorAll<HTMLElement>('[role="menuitem"]:not([aria-disabled="true"]),[role="menuitemcheckbox"]:not([aria-disabled="true"])') ?? [],
            );
            const i = items.indexOf(document.activeElement as HTMLElement);
            rovingKey(e, items, Math.max(i, 0), (n) => n.focus());
            if (e.key === "Tab") setOpen(false);
          }}
        >
          <MenuCtx.Provider value={close}>{typeof children === "function" ? children(close) : children}</MenuCtx.Provider>
        </div>
      )}
    </div>
  );
}

const MenuCtx = createContext<() => void>(() => {});

/** Dropdown menu (settings, overflow actions). Children: MenuItem / MenuSeparator / MenuLabel. */
export function Menu({
  trigger,
  children,
  align = "end",
  side = "bottom",
  label,
  className,
}: {
  trigger: (p: TriggerProps) => ReactNode;
  children: ReactNode;
  align?: "start" | "end";
  side?: "bottom" | "top";
  label?: string;
  className?: string;
}) {
  return (
    <Popover trigger={trigger} align={align} side={side} role="menu" label={label} className={className}>
      {children}
    </Popover>
  );
}

export function MenuItem({
  icon,
  children,
  description,
  onSelect,
  danger,
  disabled,
  checked,
  keepOpen,
  trailing,
  "data-testid": testId,
}: {
  icon?: ReactNode;
  children: ReactNode;
  description?: ReactNode;
  onSelect?: () => void;
  danger?: boolean;
  disabled?: boolean;
  /** When set, the item is a checkbox item (role=menuitemcheckbox) and shows a switch. Stays open on toggle. */
  checked?: boolean;
  keepOpen?: boolean;
  trailing?: ReactNode;
  "data-testid"?: string;
}) {
  const close = useContext(MenuCtx);
  const isCheck = checked !== undefined;
  return (
    <div
      role={isCheck ? "menuitemcheckbox" : "menuitem"}
      aria-checked={isCheck ? checked : undefined}
      aria-disabled={disabled || undefined}
      tabIndex={-1}
      data-testid={testId}
      onClick={() => {
        if (disabled) return;
        onSelect?.();
        if (!keepOpen && !isCheck) close();
      }}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          (e.currentTarget as HTMLElement).click();
        }
      }}
      className={cx(
        "flex min-h-9 cursor-pointer select-none items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-sm outline-none transition-colors duration-100",
        "focus-visible:bg-sunken focus-visible:outline-none hover:bg-sunken",
        danger ? "text-danger" : "text-ink",
        disabled && "pointer-events-none opacity-45",
      )}
    >
      {icon && <span aria-hidden className={cx("shrink-0 [&_svg]:size-4", danger ? "text-danger" : "text-muted")}>{icon}</span>}
      <span className="min-w-0 flex-1">
        <span className="block">{children}</span>
        {description && <span className="block text-caption text-muted">{description}</span>}
      </span>
      {trailing}
      {isCheck && (
        <span
          aria-hidden
          className={cx(
            "relative inline-flex h-5 w-8 shrink-0 items-center rounded-full transition-colors duration-200",
            checked ? "bg-accent" : "bg-line-strong",
          )}
        >
          <span
            className={cx(
              "inline-block size-3.5 rounded-full bg-white shadow-sm transition-transform duration-200",
              checked ? "translate-x-[15px]" : "translate-x-[3px]",
            )}
          />
        </span>
      )}
    </div>
  );
}

export function MenuSeparator() {
  return <div role="separator" className="-mx-1.5 my-1.5 h-px bg-line" />;
}

export function MenuLabel({ children }: { children: ReactNode }) {
  return <div className="px-2.5 pt-2 pb-1 text-caption font-medium text-muted">{children}</div>;
}

// =============================================================================================== Tooltip / Kbd

/** Lightweight tooltip on hover/focus. For supplementary text only; never the only label of a control. */
export function Tooltip({
  content,
  children,
  side = "top",
}: {
  content: ReactNode;
  children: ReactElement<{ "aria-describedby"?: string }>;
  side?: "top" | "bottom";
}) {
  const id = useId();
  return (
    <span className="group/tt relative inline-flex">
      {cloneElement(children, { "aria-describedby": id })}
      <span
        role="tooltip"
        id={id}
        className={cx(
          "pointer-events-none absolute left-1/2 z-50 w-max max-w-64 -translate-x-1/2 rounded-md bg-ink px-2 py-1 text-caption font-medium text-bg opacity-0 shadow-pop transition-opacity duration-150",
          "group-hover/tt:opacity-100 group-hover/tt:delay-300 group-focus-within/tt:opacity-100",
          side === "top" ? "bottom-full mb-2" : "top-full mt-2",
        )}
      >
        {content}
      </span>
    </span>
  );
}

export function Kbd({ children }: { children: ReactNode }) {
  return (
    <kbd className="inline-flex h-5 min-w-5 items-center justify-center rounded-[5px] border border-line-strong bg-surface px-1 font-sans text-[11px] font-medium text-muted shadow-[0_1px_0_var(--color-line-strong)]">
      {children}
    </kbd>
  );
}

// =============================================================================================== Provenance

/**
 * The quiet provenance affordance for translated text: "Translated · Show original". This replaces disclaimer
 * banners. Pass localized labels on patient screens.
 */
export function TranslatedToggle({
  showingOriginal,
  onToggle,
  labels = { translated: "Translated", original: "Original", showOriginal: "Show original", showTranslation: "Show translation" },
  className,
}: {
  showingOriginal: boolean;
  onToggle: () => void;
  labels?: { translated: string; original: string; showOriginal: string; showTranslation: string };
  className?: string;
}) {
  return (
    <span className={cx("inline-flex items-center gap-1.5 text-caption text-muted", className)}>
      <span>{showingOriginal ? labels.original : labels.translated}</span>
      <span aria-hidden className="text-faint">
        ·
      </span>
      <button
        type="button"
        onClick={onToggle}
        aria-pressed={showingOriginal}
        className="rounded-sm font-medium text-ink-2 underline decoration-line-strong underline-offset-[3px] hover:text-ink hover:decoration-ink"
      >
        {showingOriginal ? labels.showTranslation : labels.showOriginal}
      </button>
    </span>
  );
}

// =============================================================================================== Toast

export type ToastTone = "neutral" | "success" | "danger";
export interface ToastInput {
  title: ReactNode;
  description?: ReactNode;
  tone?: ToastTone;
  icon?: ReactNode;
  action?: { label: string; onClick: () => void };
  /** ms; 0 keeps it until dismissed. Default 5000. */
  duration?: number;
}
interface ToastItem extends ToastInput {
  id: number;
}
interface ToastApi {
  toast: (t: ToastInput) => number;
  dismiss: (id: number) => void;
}
const ToastCtx = createContext<ToastApi>({ toast: () => -1, dismiss: () => {} });

/** Mounted once in app/layout.tsx. Use `const { toast } = useToast()` anywhere below it. */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const seq = useRef(0);
  const dismiss = useCallback((id: number) => setItems((xs) => xs.filter((x) => x.id !== id)), []);
  const toast = useCallback(
    (t: ToastInput) => {
      const id = ++seq.current;
      setItems((xs) => [...xs.slice(-3), { ...t, id }]);
      const d = t.duration ?? 5000;
      if (d > 0) window.setTimeout(() => dismiss(id), d);
      return id;
    },
    [dismiss],
  );
  const api = useMemo(() => ({ toast, dismiss }), [toast, dismiss]);
  return (
    <ToastCtx.Provider value={api}>
      {children}
      <div
        aria-live="polite"
        aria-atomic="false"
        className="pointer-events-none fixed inset-x-0 bottom-0 z-[60] flex flex-col items-center gap-2 px-4 pb-[max(16px,env(safe-area-inset-bottom))] sm:items-end sm:px-6 sm:pb-6"
      >
        {items.map((t) => (
          <Toast key={t.id} {...t} onDismiss={() => dismiss(t.id)} />
        ))}
      </div>
    </ToastCtx.Provider>
  );
}

export function useToast() {
  return useContext(ToastCtx);
}

/** Presentational toast (also usable standalone). */
export function Toast({
  title,
  description,
  tone = "neutral",
  icon,
  action,
  onDismiss,
}: ToastInput & { onDismiss?: () => void }) {
  const ic =
    icon ??
    (tone === "success" ? (
      <Check aria-hidden className="size-4 text-success" />
    ) : tone === "danger" ? (
      <AlertTriangle aria-hidden className="size-4 text-danger" />
    ) : null);
  return (
    <div
      role={tone === "danger" ? "alert" : "status"}
      className="anim-sheet-up pointer-events-auto flex w-full max-w-sm items-start gap-3 rounded-xl border border-line bg-surface px-4 py-3 shadow-pop"
    >
      {ic && <span className="mt-0.5 shrink-0">{ic}</span>}
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium text-ink">{title}</p>
        {description && <p className="mt-0.5 text-sm text-muted">{description}</p>}
      </div>
      {action && (
        <button
          type="button"
          onClick={() => {
            action.onClick();
            onDismiss?.();
          }}
          className="shrink-0 rounded-md px-1.5 py-0.5 text-sm font-medium text-accent-ink hover:bg-accent-soft"
        >
          {action.label}
        </button>
      )}
      {onDismiss && (
        <button type="button" aria-label="Dismiss" onClick={onDismiss} className="-mr-1 shrink-0 rounded-md p-0.5 text-muted hover:text-ink">
          <X aria-hidden className="size-4" />
        </button>
      )}
    </div>
  );
}
