"use client";

import { format, startOfDay, subDays } from "date-fns";
import {
  Area,
  AreaChart,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip as ChartTooltip,
  XAxis,
  YAxis,
} from "recharts";

import { importanceOf } from "@/features/memory/lib";
import type { MemoryRead } from "@/lib/api-types";

const TYPE_COLORS: Record<string, string> = {
  fact: "hsl(186 100% 50%)",
  preference: "hsl(257 100% 68%)",
  summary: "hsl(38 92% 50%)",
  interaction: "hsl(225 17% 47%)",
};

function StatCard({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-lg border bg-surface p-4">
      <p className="text-[11px] font-medium uppercase tracking-wider text-subtle">
        {label}
      </p>
      <p className="mt-1 font-display text-2xl font-semibold tabular-nums">
        {value}
      </p>
      {hint && <p className="mt-0.5 text-[11px] text-subtle">{hint}</p>}
    </div>
  );
}

export default function MemoryStats({ memories }: { memories: MemoryRead[] }) {
  const byType = new Map<string, number>();
  for (const memory of memories) {
    byType.set(memory.memory_type, (byType.get(memory.memory_type) ?? 0) + 1);
  }
  const pieData = [...byType.entries()].map(([name, value]) => ({
    name,
    value,
  }));

  const importances = memories
    .map(importanceOf)
    .filter((v): v is number => v !== null);
  const avgImportance = importances.length
    ? importances.reduce((a, b) => a + b, 0) / importances.length
    : null;

  const days = 30;
  const today = startOfDay(new Date()).getTime();
  const counts = new Map<number, number>();
  for (let i = 0; i < days; i++) {
    counts.set(startOfDay(subDays(new Date(), i)).getTime(), 0);
  }
  for (const memory of memories) {
    const day = startOfDay(new Date(memory.created_at)).getTime();
    if (counts.has(day)) counts.set(day, (counts.get(day) ?? 0) + 1);
  }
  const areaData = [...counts.entries()]
    .sort(([a], [b]) => a - b)
    .map(([day, count]) => ({
      day: format(new Date(day), "MMM d"),
      count,
      isToday: day === today,
    }));

  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-3">
        <StatCard label="Total memories" value={String(memories.length)} />
        <StatCard
          label="Types"
          value={String(byType.size)}
          hint={pieData.map((d) => d.name).join(" · ") || undefined}
        />
        <StatCard
          label="Avg importance"
          value={avgImportance !== null ? avgImportance.toFixed(2) : "—"}
          hint={avgImportance !== null ? "scale 0–1" : "no importance metadata"}
        />
      </div>

      <div className="grid gap-3 lg:grid-cols-5">
        <div className="rounded-lg border bg-surface p-4 lg:col-span-3">
          <p className="mb-3 text-[11px] font-medium uppercase tracking-wider text-subtle">
            Memories · last 30 days
          </p>
          <div className="h-48">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={areaData} margin={{ top: 4, right: 4, bottom: 0, left: -22 }}>
                <defs>
                  <linearGradient id="mem-area" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="hsl(186 100% 50%)" stopOpacity={0.25} />
                    <stop offset="100%" stopColor="hsl(186 100% 50%)" stopOpacity={0} />
                  </linearGradient>
                </defs>
                <XAxis
                  dataKey="day"
                  tick={{ fontSize: 10, fill: "hsl(226 14% 42%)" }}
                  tickLine={false}
                  axisLine={false}
                  interval="preserveStartEnd"
                />
                <YAxis
                  allowDecimals={false}
                  tick={{ fontSize: 10, fill: "hsl(226 14% 42%)" }}
                  tickLine={false}
                  axisLine={false}
                />
                <ChartTooltip
                  cursor={{ stroke: "hsl(228 20% 25%)" }}
                  contentStyle={{
                    background: "hsl(226 30% 9%)",
                    border: "1px solid hsl(228 20% 15%)",
                    borderRadius: 8,
                    fontSize: 12,
                  }}
                />
                <Area
                  type="monotone"
                  dataKey="count"
                  stroke="hsl(186 100% 50%)"
                  strokeWidth={1.5}
                  fill="url(#mem-area)"
                />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="rounded-lg border bg-surface p-4 lg:col-span-2">
          <p className="mb-3 text-[11px] font-medium uppercase tracking-wider text-subtle">
            By type
          </p>
          {pieData.length === 0 ? (
            <p className="py-10 text-center text-[13px] text-subtle">
              No memories yet
            </p>
          ) : (
            <div className="flex items-center gap-4">
              <div className="h-40 w-40 shrink-0">
                <ResponsiveContainer width="100%" height="100%">
                  <PieChart>
                    <Pie
                      data={pieData}
                      dataKey="value"
                      nameKey="name"
                      innerRadius={42}
                      outerRadius={64}
                      paddingAngle={3}
                      strokeWidth={0}
                    >
                      {pieData.map((entry) => (
                        <Cell
                          key={entry.name}
                          fill={
                            TYPE_COLORS[entry.name] ?? TYPE_COLORS.interaction
                          }
                        />
                      ))}
                    </Pie>
                    <ChartTooltip
                      contentStyle={{
                        background: "hsl(226 30% 9%)",
                        border: "1px solid hsl(228 20% 15%)",
                        borderRadius: 8,
                        fontSize: 12,
                      }}
                    />
                  </PieChart>
                </ResponsiveContainer>
              </div>
              <ul className="space-y-1.5">
                {pieData.map((entry) => (
                  <li key={entry.name} className="flex items-center gap-2 text-[12px]">
                    <span
                      aria-hidden
                      className="h-2 w-2 rounded-full"
                      style={{
                        background:
                          TYPE_COLORS[entry.name] ?? TYPE_COLORS.interaction,
                      }}
                    />
                    <span className="capitalize text-muted-foreground">
                      {entry.name}
                    </span>
                    <span className="font-mono text-[11px] tabular-nums text-subtle">
                      {entry.value}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
