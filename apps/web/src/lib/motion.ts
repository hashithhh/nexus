export const EASE: [number, number, number, number] = [0.22, 1, 0.36, 1];

export const DUR = {
  fast: 0.15,
  base: 0.2,
  slow: 0.3,
  panel: 0.35,
} as const;

export const fadeUp = {
  initial: { opacity: 0, y: 8 },
  animate: { opacity: 1, y: 0, transition: { duration: DUR.slow, ease: EASE } },
  exit: { opacity: 0, y: 4, transition: { duration: DUR.fast } },
};

export const fadeIn = {
  initial: { opacity: 0 },
  animate: { opacity: 1, transition: { duration: DUR.base, ease: EASE } },
  exit: { opacity: 0, transition: { duration: DUR.fast } },
};

export const listStagger = {
  animate: { transition: { staggerChildren: 0.035 } },
};

export const panelSlide = (from: "right" | "left") => ({
  initial: { x: from === "right" ? 24 : -24, opacity: 0 },
  animate: {
    x: 0,
    opacity: 1,
    transition: { duration: DUR.panel, ease: EASE },
  },
  exit: {
    x: from === "right" ? 24 : -24,
    opacity: 0,
    transition: { duration: DUR.base },
  },
});
