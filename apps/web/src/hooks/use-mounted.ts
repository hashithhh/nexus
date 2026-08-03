"use client";

import { useEffect, useState } from "react";

/**
 * True after first client render. Used to gate UI that depends on
 * persisted client state (localStorage) so server and first client
 * paint stay identical.
 */
export function useMounted() {
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);
  return mounted;
}
