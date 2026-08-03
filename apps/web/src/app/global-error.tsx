"use client";

// Root-level boundary: replaces the entire document when the root layout
// itself throws, so it must render its own <html>/<body> and cannot rely
// on app providers or fonts.
export default function GlobalError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <html lang="en">
      <body
        style={{
          margin: 0,
          minHeight: "100vh",
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          justifyContent: "center",
          gap: 12,
          background: "#0B0F19",
          color: "#F4F6FB",
          fontFamily: "system-ui, sans-serif",
          textAlign: "center",
          padding: 16,
        }}
      >
        <svg viewBox="0 0 64 64" width="48" height="48" fill="none" aria-hidden>
          <defs>
            <linearGradient
              id="nx-ge"
              x1="8"
              y1="8"
              x2="56"
              y2="56"
              gradientUnits="userSpaceOnUse"
            >
              <stop offset="0" stopColor="#7C3AED" />
              <stop offset="0.75" stopColor="#2563FF" />
              <stop offset="1" stopColor="#00E5FF" />
            </linearGradient>
          </defs>
          <path
            fill="url(#nx-ge)"
            d="M8 8 L14.5 8 L14.5 56 L8 56 Z M8 56 L14.5 56 L31 37 L24.5 37 Z M49.5 8 L56 8 L56 56 L49.5 56 Z M56 8 L49.5 8 L33 27 L39.5 27 Z M8 8 L14.5 8 L56 56 L49.5 56 Z"
          />
        </svg>
        <h1 style={{ fontSize: 18, fontWeight: 600, margin: 0 }}>
          Nexus hit an unexpected error
        </h1>
        <p style={{ fontSize: 13, color: "#9CA3B8", maxWidth: 360, margin: 0 }}>
          Reload to continue — your conversations and memories are safe.
          {error.digest ? ` (ref ${error.digest})` : ""}
        </p>
        <button
          onClick={reset}
          style={{
            marginTop: 8,
            padding: "8px 20px",
            borderRadius: 8,
            border: 0,
            cursor: "pointer",
            color: "#fff",
            fontSize: 13,
            fontWeight: 500,
            background: "linear-gradient(135deg, #8B5CFF, #2563FF)",
          }}
        >
          Reload Nexus
        </button>
      </body>
    </html>
  );
}
