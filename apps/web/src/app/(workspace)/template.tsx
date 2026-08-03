"use client";

import { motion } from "framer-motion";

import { EASE } from "@/lib/motion";

/** Per-navigation fade-up for workspace pages. Honors reduced motion. */
export default function WorkspaceTemplate({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <motion.div
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.25, ease: EASE }}
      className="h-full"
    >
      {children}
    </motion.div>
  );
}
