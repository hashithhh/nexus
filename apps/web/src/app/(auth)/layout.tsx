import { NexusLockupAnimated } from "@/components/brand/nexus-logo-animated";

export default function AuthLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <main className="bg-glow relative flex min-h-screen flex-col items-center justify-center px-4 py-12">
      <NexusLockupAnimated className="mb-10" />
      <div className="w-full max-w-md animate-fade-up">{children}</div>
    </main>
  );
}
