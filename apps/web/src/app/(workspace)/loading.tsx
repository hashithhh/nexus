import { NexusLoader } from "@/components/brand/nexus-logo-animated";

export default function WorkspaceLoading() {
  return (
    <div className="flex h-full items-center justify-center">
      <NexusLoader gradientId="nx-route-loading" />
    </div>
  );
}
