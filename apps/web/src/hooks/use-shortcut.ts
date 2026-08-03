"use client";

import { useEffect } from "react";

/**
 * Global keyboard shortcut. `combo` is e.g. "mod+k" (mod = ⌘ on macOS,
 * Ctrl elsewhere) or a bare key like "[". Bare-key shortcuts are ignored
 * while typing in inputs/textareas/contenteditable.
 */
export function useShortcut(
  combo: string,
  handler: (event: KeyboardEvent) => void,
) {
  useEffect(() => {
    const parts = combo.toLowerCase().split("+");
    const needsMod = parts.includes("mod");
    const key = parts[parts.length - 1];

    const onKeyDown = (event: KeyboardEvent) => {
      const hasMod = event.metaKey || event.ctrlKey;
      if (needsMod !== hasMod) return;
      if (event.key.toLowerCase() !== key) return;
      if (!needsMod && key !== "escape") {
        const target = event.target as HTMLElement | null;
        if (target?.closest("input, textarea, [contenteditable=true]")) return;
      }
      event.preventDefault();
      handler(event);
    };

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [combo, handler]);
}
