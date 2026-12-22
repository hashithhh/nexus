/** "p. 3" or "pp. 3–4" for a PDF passage. Empty for files without pages. */
export function pageLabel(start: unknown, end: unknown): string {
  if (typeof start !== "number") return "";
  return typeof end === "number" && end > start
    ? `pp. ${start}–${end}`
    : `p. ${start}`;
}
