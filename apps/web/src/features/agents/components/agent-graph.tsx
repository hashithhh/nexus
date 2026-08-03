"use client";

import { useMemo } from "react";
import {
  Background,
  BackgroundVariant,
  Handle,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { formatDistanceToNow } from "date-fns";
import { Code2, PenLine, Search, Waypoints, type LucideIcon } from "lucide-react";

import { useAgentsStore } from "@/store/agents-store";
import { cn } from "@/lib/utils";

const AGENT_META: Record<string, { icon: LucideIcon; role: string }> = {
  RouterAgent: { icon: Waypoints, role: "Routes every query" },
  ResearchAgent: { icon: Search, role: "Retrieval & analysis" },
  CodingAgent: { icon: Code2, role: "Code & execution" },
  WritingAgent: { icon: PenLine, role: "Drafting & editing" },
};

type AgentNodeData = {
  name: string;
  role: string;
  active: boolean;
  runCount: number;
  lastUsedAt?: number;
  avgMs?: number;
  isRouter?: boolean;
};

type AgentFlowNode = Node<AgentNodeData, "agent">;

function AgentNode({ data }: NodeProps<AgentFlowNode>) {
  const Icon = AGENT_META[data.name]?.icon ?? Waypoints;
  return (
    <div
      className={cn(
        "w-[190px] rounded-lg border bg-surface px-3.5 py-3 transition-shadow duration-300",
        data.active
          ? "border-nexus-cyan/60 shadow-glow-cyan"
          : "border-border shadow-elevated",
      )}
    >
      {!data.isRouter && (
        <Handle
          type="target"
          position={Position.Left}
          className="!h-1.5 !w-1.5 !border-0 !bg-border"
        />
      )}
      <div className="flex items-center gap-2.5">
        <div
          className={cn(
            "flex h-8 w-8 items-center justify-center rounded-md border",
            data.active
              ? "border-nexus-cyan/40 bg-nexus-cyan/10 text-nexus-cyan"
              : "bg-background/60 text-muted-foreground",
          )}
        >
          <Icon className="h-4 w-4" />
        </div>
        <div className="min-w-0">
          <p className="truncate text-[12.5px] font-medium">{data.name}</p>
          <p className="truncate text-[10.5px] text-subtle">{data.role}</p>
        </div>
      </div>
      <div className="mt-2 flex items-center gap-2 border-t pt-2">
        <span
          className={cn(
            "h-1.5 w-1.5 rounded-full",
            data.active ? "animate-pulse bg-nexus-cyan" : "bg-muted-foreground/30",
          )}
          aria-hidden
        />
        <span className="text-[10.5px] text-subtle">
          {data.active
            ? "Running"
            : data.lastUsedAt
              ? `Last run ${formatDistanceToNow(data.lastUsedAt, { addSuffix: true })}`
              : data.isRouter
                ? `${data.runCount} queries routed`
                : "Idle"}
        </span>
        {!data.active && data.avgMs !== undefined && (
          <span className="ml-auto font-mono text-[9.5px] tabular-nums text-subtle">
            ~{(data.avgMs / 1000).toFixed(1)}s
          </span>
        )}
      </div>
      {data.isRouter && (
        <Handle
          type="source"
          position={Position.Right}
          className="!h-1.5 !w-1.5 !border-0 !bg-border"
        />
      )}
    </div>
  );
}

const nodeTypes = { agent: AgentNode };

const WORKERS = ["ResearchAgent", "CodingAgent", "WritingAgent"] as const;

export default function AgentGraph() {
  const runs = useAgentsStore((s) => s.runs);

  const activeAgent = runs.find((r) => r.status === "running")?.agentName;
  const routerActive = runs.some((r) => r.status === "running" && !r.agentName);

  const { nodes, edges } = useMemo(() => {
    const stats = new Map<
      string,
      { count: number; last: number; totalMs: number; finished: number }
    >();
    for (const run of runs) {
      if (!run.agentName) continue;
      const entry =
        stats.get(run.agentName) ??
        { count: 0, last: 0, totalMs: 0, finished: 0 };
      entry.count += 1;
      entry.last = Math.max(entry.last, run.startedAt);
      if (run.endedAt) {
        entry.totalMs += run.endedAt - run.startedAt;
        entry.finished += 1;
      }
      stats.set(run.agentName, entry);
    }

    const nodes: AgentFlowNode[] = [
      {
        id: "RouterAgent",
        type: "agent",
        position: { x: 0, y: 150 },
        data: {
          name: "RouterAgent",
          role: AGENT_META.RouterAgent.role,
          active: routerActive || !!activeAgent,
          runCount: runs.length,
          isRouter: true,
        },
      },
      ...WORKERS.map((name, index) => {
        const stat = stats.get(name);
        return {
          id: name,
          type: "agent" as const,
          position: { x: 330, y: index * 150 },
          data: {
            name,
            role: AGENT_META[name].role,
            active: activeAgent === name,
            runCount: stat?.count ?? 0,
            lastUsedAt: stat?.last || undefined,
            avgMs: stat?.finished
              ? Math.round(stat.totalMs / stat.finished)
              : undefined,
          },
        };
      }),
    ];

    const edges: Edge[] = WORKERS.map((name) => ({
      id: `router-${name}`,
      source: "RouterAgent",
      target: name,
      animated: activeAgent === name,
      style:
        activeAgent === name
          ? { stroke: "hsl(186 100% 50%)", strokeWidth: 1.5 }
          : { stroke: "hsl(228 20% 22%)", strokeWidth: 1 },
    }));

    return { nodes, edges };
  }, [runs, activeAgent, routerActive]);

  return (
    <div className="h-[420px] overflow-hidden rounded-xl border bg-background/60">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        fitView
        fitViewOptions={{ padding: 0.25 }}
        nodesDraggable={false}
        nodesConnectable={false}
        elementsSelectable={false}
        zoomOnScroll={false}
        panOnDrag
        preventScrolling={false}
        colorMode="dark"
      >
        <Background
          variant={BackgroundVariant.Dots}
          gap={20}
          size={1}
          color="hsl(228 20% 16%)"
        />
      </ReactFlow>
    </div>
  );
}
