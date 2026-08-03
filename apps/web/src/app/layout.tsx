import type { Metadata, Viewport } from "next";
import "./globals.css";
import { display, mono, sans } from "./fonts";
import { Providers } from "@/providers";

export const viewport: Viewport = {
  themeColor: "#0B0F19",
};

export const metadata: Metadata = {
  metadataBase: new URL(
    process.env.NEXT_PUBLIC_APP_URL ?? "http://localhost:3000",
  ),
  title: {
    default: "Nexus",
    template: "%s · Nexus",
  },
  description:
    "Nexus is your intelligent research companion — agents, knowledge, and context to accelerate breakthroughs.",
  applicationName: "Nexus",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html
      lang="en"
      suppressHydrationWarning
      className={`${sans.variable} ${display.variable} ${mono.variable}`}
    >
      <body>
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
