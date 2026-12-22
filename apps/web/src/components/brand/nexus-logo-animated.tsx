"use client";

import { motion } from "framer-motion";

import {
  NexusGradientDefs,
  NEXUS_MARK_PATHS,
} from "@/components/brand/nexus-logo";
import { EASE } from "@/lib/motion";
import { cn } from "@/lib/utils";

const strokeOrder = [
  NEXUS_MARK_PATHS.leftBar,
  NEXUS_MARK_PATHS.lowerProng,
  NEXUS_MARK_PATHS.rightBar,
  NEXUS_MARK_PATHS.upperProng,
  NEXUS_MARK_PATHS.diagonal,
];

const rightFill = (id: string, index: number) =>
  index === 2 || index === 3 ? `url(#${id}-right)` : `url(#${id}-main)`;

/**
 * Mount animation: limbs assemble with a stagger, then the core
 * ignites with a spring. Used on auth pages and first-run surfaces.
 */
export function NexusMarkAnimated({
  className,
  gradientId = "nx-anim",
}: {
  className?: string;
  gradientId?: string;
}) {
  return (
    <svg
      viewBox="0 0 64 64"
      fill="none"
      aria-hidden
      className={cn("h-14 w-14 shrink-0", className)}
    >
      <NexusGradientDefs id={gradientId} />
      {strokeOrder.map((d, i) => (
        <motion.path
          key={d}
          d={d}
          fill={rightFill(gradientId, i)}
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          transition={{ duration: 0.45, delay: 0.08 * i, ease: EASE }}
        />
      ))}
      <motion.g style={{ transformOrigin: "32px 32px" }}>
        <motion.circle
          cx="32"
          cy="32"
          r="9"
          fill={`url(#${gradientId}-glow)`}
          initial={{ opacity: 0, scale: 0 }}
          animate={{ opacity: 1, scale: 1 }}
          transition={{
            delay: 0.5,
            type: "spring",
            stiffness: 260,
            damping: 16,
          }}
        />
      </motion.g>
    </svg>
  );
}

/** Animated full lockup for auth and first-run surfaces. */
export function NexusLockupAnimated({ className }: { className?: string }) {
  return (
    <div className={cn("flex flex-col items-center gap-3", className)}>
      <NexusMarkAnimated className="h-14 w-14" gradientId="nx-lockup-anim" />
      <motion.div
        className="flex flex-col items-center gap-1.5"
        initial={{ opacity: 0, y: 6 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ delay: 0.35, duration: 0.4, ease: EASE }}
      >
        <span className="pl-[0.35em] font-display text-xl font-semibold tracking-[0.35em] text-foreground">
          NEXUS
        </span>
        <span className="pl-[0.3em] font-display text-[10px] tracking-[0.3em] text-muted-foreground">
          DOCUMENTS. EVIDENCE. ANSWERS.
        </span>
      </motion.div>
    </div>
  );
}

/**
 * Loading state: the mark with a light pulse travelling down the main
 * diagonal — "intelligence in motion". Used for splash and page loads.
 */
export function NexusLoader({
  className,
  gradientId = "nx-loader",
  label = "Loading Nexus",
}: {
  className?: string;
  gradientId?: string;
  label?: string;
}) {
  const p = NEXUS_MARK_PATHS;
  return (
    <div role="status" aria-label={label} className="inline-flex">
      <svg
        viewBox="0 0 64 64"
        fill="none"
        className={cn("h-10 w-10 shrink-0", className)}
      >
        <NexusGradientDefs id={gradientId} />
        <path d={p.leftBar} fill={`url(#${gradientId}-main)`} />
        <path d={p.lowerProng} fill={`url(#${gradientId}-main)`} />
        <path d={p.rightBar} fill={`url(#${gradientId}-right)`} />
        <path d={p.upperProng} fill={`url(#${gradientId}-right)`} />
        <path d={p.diagonal} fill={`url(#${gradientId}-main)`} />
        <motion.circle
          r="4"
          fill="#FFFFFF"
          initial={false}
          animate={{
            cx: [11, 32, 52.75],
            cy: [11, 32, 52.75],
            opacity: [0, 0.9, 0],
          }}
          transition={{ duration: 1.4, repeat: Infinity, ease: "easeInOut" }}
        />
        <motion.g style={{ transformOrigin: "32px 32px" }}>
          <motion.circle
            cx="32"
            cy="32"
            r="9"
            fill={`url(#${gradientId}-glow)`}
            animate={{ opacity: [0.5, 1, 0.5], scale: [1, 1.12, 1] }}
            transition={{ duration: 2, repeat: Infinity, ease: "easeInOut" }}
          />
        </motion.g>
      </svg>
      <span className="sr-only">{label}</span>
    </div>
  );
}
