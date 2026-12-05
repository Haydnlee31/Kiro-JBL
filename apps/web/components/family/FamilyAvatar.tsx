import Image from "next/image";
import type { KiroAvatarState } from "../brand/KiroAvatar";
import sprout from "./family-sprout.webp";
import styles from "./FamilyAvatar.module.css";

/** Decorative beside the companion's name or live status. */
export function FamilyAvatar({ size, state = "idle" }: { size: number; state?: KiroAvatarState }) {
  return (
    <span
      className={styles.avatar}
      data-state={state}
      data-testid="family-avatar"
      style={{ width: size, height: size }}
      aria-hidden="true"
    >
      <Image className={styles.sprout} src={sprout} width={size} height={size} alt="" draggable={false} unoptimized />
    </span>
  );
}
