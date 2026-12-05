import { cx } from "./ui";
import styles from "./patient/HumanCall.module.css";

export type StateKey = "ringing" | "incoming" | "connecting" | "connected" | "reconnecting" | "dropped";

function initials(name: string) {
  return name
    .replace(/\(.*?\)/g, "")
    .trim()
    .split(/\s+/)
    .slice(-2)
    .map((w) => w[0])
    .join("")
    .toUpperCase();
}

/** The other person, glowing with their voice. */
export function Portrait({ name, big, ringing, waiting }: { name: string; big: boolean; ringing: boolean; waiting: boolean }) {
  return (
    <div className={styles.portrait} data-big={big || undefined} data-dim={waiting || undefined} aria-hidden>
      {ringing ? (
        <>
          <span className="anim-ring absolute inset-0 rounded-full border border-ink/40" />
          <span className="anim-ring absolute inset-0 rounded-full border border-ink/25 [animation-delay:0.8s]" />
        </>
      ) : (
        <>
          <span className={styles.ring} />
          <span className={styles.ring} />
          <span className={styles.ring} />
        </>
      )}
      {waiting && <span className={styles.spin} />}
      <span className={styles.face}>{initials(name)}</span>
    </div>
  );
}

export function StateLine({ stateKey, label, big }: { stateKey: StateKey | null; label: string; big?: boolean }) {
  return (
    <p
      className={cx("inline-flex items-center gap-2 text-muted nums", big ? "text-[18px]" : "text-[15px]")}
      data-testid="call-state"
      data-state={stateKey === "incoming" ? "ringing" : stateKey ?? "none"}
      role="status"
    >
      {stateKey === "connected" ? (
        <span aria-hidden className="size-2 rounded-full bg-success" />
      ) : (
        <span aria-hidden className="size-2 rounded-full bg-muted anim-pulse" />
      )}
      {label}
    </p>
  );
}

export function RoundAction({
  label,
  icon,
  onClick,
  tone,
  disabled,
  loading,
  pressed,
  testId,
  className,
  extra,
}: {
  label: string;
  icon: React.ReactNode;
  onClick: () => void;
  tone: "plain" | "on" | "end" | "answer";
  disabled?: boolean;
  loading?: boolean;
  pressed?: boolean;
  testId: string;
  className?: string;
  extra?: React.ReactNode;
}) {
  return (
    <div className="flex w-20 flex-col items-center gap-2">
      <button
        type="button"
        onClick={onClick}
        disabled={disabled || loading}
        aria-pressed={pressed}
        aria-label={label}
        data-testid={testId}
        className={cx(
          "relative inline-flex size-[68px] items-center justify-center rounded-full transition-[background-color,transform] duration-150 active:scale-95 disabled:opacity-40 [&_svg]:size-7",
          tone === "plain" && "bg-raised text-ink ring-1 ring-line-strong hover:bg-sunken",
          tone === "on" && "bg-ink text-bg",
          tone === "end" && "bg-danger text-white hover:bg-danger-hover",
          tone === "answer" && "bg-success text-bg hover:opacity-90",
          className,
        )}
      >
        {extra}
        {loading ? <span aria-hidden className="size-6 animate-spin rounded-full border-2 border-current border-t-transparent" /> : icon}
      </button>
      <span aria-hidden className="text-center text-[15px] leading-tight font-medium text-ink-2">
        {label}
      </span>
    </div>
  );
}
