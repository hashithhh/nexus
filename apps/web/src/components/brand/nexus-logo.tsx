import { cn } from "@/lib/utils";

/**
 * Nexus mark geometry (viewBox 0 0 64 64).
 *
 * The mark is an angular N/X monogram: a continuous main diagonal crosses
 * a counter-diagonal that breaks at the center — the "nexus point" —
 * marked by a radiant core. Left limb carries the brand gradient
 * (purple → blue → cyan); right limb is silver-blue.
 */
export const NEXUS_MARK_PATHS = {
  leftBar: "M8 8 L14.5 8 L14.5 56 L8 56 Z",
  lowerProng: "M8 56 L14.5 56 L31 37 L24.5 37 Z",
  rightBar: "M49.5 8 L56 8 L56 56 L49.5 56 Z",
  upperProng: "M56 8 L49.5 8 L33 27 L39.5 27 Z",
  diagonal: "M8 8 L14.5 8 L56 56 L49.5 56 Z",
} as const;

export function NexusGradientDefs({ id }: { id: string }) {
  return (
    <defs>
      <linearGradient
        id={`${id}-main`}
        x1="8"
        y1="8"
        x2="56"
        y2="56"
        gradientUnits="userSpaceOnUse"
      >
        <stop offset="0" stopColor="#7C3AED" />
        <stop offset="0.45" stopColor="#6D5BFF" />
        <stop offset="0.75" stopColor="#2563FF" />
        <stop offset="1" stopColor="#00E5FF" />
      </linearGradient>
      <linearGradient
        id={`${id}-right`}
        x1="56"
        y1="8"
        x2="42"
        y2="54"
        gradientUnits="userSpaceOnUse"
      >
        <stop offset="0" stopColor="#E4E9FF" />
        <stop offset="0.5" stopColor="#93B4FF" />
        <stop offset="1" stopColor="#38BDF8" />
      </linearGradient>
      <radialGradient id={`${id}-glow`} cx="0.5" cy="0.5" r="0.5">
        <stop offset="0" stopColor="#FFFFFF" stopOpacity="0.95" />
        <stop offset="0.4" stopColor="#A5E8FF" stopOpacity="0.5" />
        <stop offset="1" stopColor="#A5E8FF" stopOpacity="0" />
      </radialGradient>
    </defs>
  );
}

interface NexusMarkProps {
  className?: string;
  /** Unique per-instance gradient id when multiple marks render on one page */
  gradientId?: string;
}

export function NexusMark({ className, gradientId = "nx" }: NexusMarkProps) {
  const p = NEXUS_MARK_PATHS;
  return (
    <svg
      viewBox="0 0 64 64"
      fill="none"
      aria-hidden
      className={cn("h-6 w-6 shrink-0", className)}
    >
      <NexusGradientDefs id={gradientId} />
      <path d={p.leftBar} fill={`url(#${gradientId}-main)`} />
      <path d={p.lowerProng} fill={`url(#${gradientId}-main)`} />
      <path d={p.rightBar} fill={`url(#${gradientId}-right)`} />
      <path d={p.upperProng} fill={`url(#${gradientId}-right)`} />
      <path d={p.diagonal} fill={`url(#${gradientId}-main)`} />
      <circle cx="32" cy="32" r="9" fill={`url(#${gradientId}-glow)`} />
    </svg>
  );
}

interface NexusLogoProps {
  collapsed?: boolean;
  className?: string;
}

export function NexusLogo({ collapsed = false, className }: NexusLogoProps) {
  return (
    <div className={cn("flex items-center gap-2.5", className)} aria-label="Nexus">
      <NexusMark className="h-7 w-7" gradientId="nx-logo" />
      {!collapsed && (
        <span className="font-display text-[15px] font-semibold tracking-[0.35em] text-foreground">
          NEXUS
        </span>
      )}
    </div>
  );
}

export function NexusLockup({ className }: { className?: string }) {
  return (
    <div className={cn("flex flex-col items-center gap-3", className)}>
      <NexusMark className="h-14 w-14" gradientId="nx-lockup" />
      <div className="flex flex-col items-center gap-1.5">
        <span className="pl-[0.35em] font-display text-xl font-semibold tracking-[0.35em] text-foreground">
          NEXUS
        </span>
        <span className="pl-[0.3em] font-display text-[10px] tracking-[0.3em] text-muted-foreground">
          DOCUMENTS. EVIDENCE. ANSWERS.
        </span>
      </div>
    </div>
  );
}
