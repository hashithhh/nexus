"use client";

import { useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { Brain, ChevronDown } from "lucide-react";

import { cn } from "@/lib/utils";

/** Collapsible reasoning trace (from `thinking` stream events). */
export function ReasoningDisclosure({
  text,
  live = false,
}: {
  text: string;
  live?: boolean;
}) {
  const [open, setOpen] = useState(false);
  if (!text) return null;

  return (
    <div className="mb-2.5">
      <button
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="inline-flex items-center gap-1.5 rounded-md px-1.5 py-1 text-[11px] text-subtle transition-colors hover:bg-accent/50 hover:text-muted-foreground"
      >
        <Brain
          className={cn("h-3 w-3", live && "animate-pulse text-nexus-violet")}
        />
        {live ? "Reasoning…" : "Reasoning"}
        <ChevronDown
          className={cn(
            "h-3 w-3 transition-transform duration-200",
            open && "rotate-180",
          )}
        />
      </button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: "auto", opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.2, ease: "easeOut" }}
            className="overflow-hidden"
          >
            <p className="mt-1 whitespace-pre-wrap border-l-2 border-nexus-violet/40 pl-3 text-[12px] italic leading-relaxed text-muted-foreground">
              {text}
            </p>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
