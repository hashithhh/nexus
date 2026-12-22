import { ImageResponse } from "next/og";

export const alt = "Nexus — Documents. Evidence. Answers.";
export const size = { width: 1200, height: 630 };
export const contentType = "image/png";

export default function OpengraphImage() {
  return new ImageResponse(
    (
      <div
        style={{
          width: "100%",
          height: "100%",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          backgroundColor: "#0B0F19",
          backgroundImage:
            "radial-gradient(ellipse 60% 45% at 50% 0%, rgba(139,92,255,0.18), rgba(11,15,25,0))",
        }}
      >
        <svg viewBox="0 0 64 64" width="260" height="260" fill="none">
          <defs>
            <linearGradient
              id="m"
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
              id="r"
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
            <radialGradient id="g" cx="0.5" cy="0.5" r="0.5">
              <stop offset="0" stopColor="#FFFFFF" stopOpacity="0.95" />
              <stop offset="0.4" stopColor="#A5E8FF" stopOpacity="0.5" />
              <stop offset="1" stopColor="#A5E8FF" stopOpacity="0" />
            </radialGradient>
          </defs>
          <path d="M8 8 L14.5 8 L14.5 56 L8 56 Z" fill="url(#m)" />
          <path d="M8 56 L14.5 56 L31 37 L24.5 37 Z" fill="url(#m)" />
          <path d="M49.5 8 L56 8 L56 56 L49.5 56 Z" fill="url(#r)" />
          <path d="M56 8 L49.5 8 L33 27 L39.5 27 Z" fill="url(#r)" />
          <path d="M8 8 L14.5 8 L56 56 L49.5 56 Z" fill="url(#m)" />
          <circle cx="32" cy="32" r="9" fill="url(#g)" />
        </svg>
      </div>
    ),
    size,
  );
}
