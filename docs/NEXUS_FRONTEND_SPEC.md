# NEXUS — Frontend Product Specification

**AI. Memory. Intelligence.**

> **Historical (July 2026 design blueprint).** Memory, team workspaces, live
> collaboration, the agent graph and the dashboard described here were removed
> on 2026-12-19. The design system and layout conventions still apply; for what
> the app does today see [ARCHITECTURE.md](ARCHITECTURE.md) and `apps/web/src`.
>
> The definitive design + engineering blueprint for the Nexus web application.
> Version 1.0 · July 2026 · Owner: Frontend
> Repo reality: `apps/web` (Next.js App Router, React Query, Zustand already in place). This spec upgrades it into a venture-grade product.

---

## 1. Product Vision

Nexus is not a chat app. It is an **intelligent research workspace** — a place where a team of AI agents plans, retrieves, reasons, and *remembers* on the user's behalf. The frontend must make three invisible systems feel tangible and trustworthy:

1. **Agents** — you can watch the system think (execution graph, timelines, reasoning).
2. **Memory** — the product visibly gets smarter about you (session + long-term memory, inspectable and controllable).
3. **Knowledge** — every answer is grounded (citations, retrieved chunks, similarity scores).

The emotional target: **calm confidence**. Linear's discipline, Vercel's restraint, Perplexity's groundedness — never ChatGPT's generic bubble UI.

### Design principles (non-negotiable)

| Principle | Concrete rule |
|---|---|
| Dark-first, near-monochrome | 90% of every screen is neutral (Slate Dark / Graphite / borders / text). Color is information, not decoration. |
| Gradient = brand moment | The Nexus gradient appears only on: logo, primary CTA, active/streaming states, and one accent per view. Never on large surfaces. |
| Density with air | Compact rows (Linear-style 32–40px), generous section spacing. 4px base grid, no arbitrary values. |
| Motion explains, never performs | Animations communicate state change (streaming, agent progress, panel open). 150–300ms, one easing curve. Respect `prefers-reduced-motion`. |
| Everything inspectable | Any AI output can be traced: message → agents that produced it → memories used → chunks retrieved. |
| Keyboard-first | ⌘K command palette, full shortcut map, visible focus rings. Power users never touch the mouse. |

---

## 2. Brand System

### 2.1 Palette (from the official brand sheet)

| Token | Hex | HSL | Role |
|---|---|---|---|
| Nexus Purple | `#8B5CFF` | `257 100% 68%` | Primary. CTAs, active states, focus ring |
| Deep Blue | `#2563FF` | `223 100% 57%` | Gradient partner, links, info |
| Cyan | `#00E5FF` | `186 100% 50%` | Data accents only — similarity scores, live indicators, charts |
| Electric Violet | `#D946EF` | `292 84% 61%` | Gradient partner only. Never used flat |
| Slate Dark | `#0B0F19` | `223 39% 7%` | App background |
| Graphite | `#141824` | `225 29% 11%` | Surfaces: cards, sidebar, panels |

Supporting neutrals (derived): elevated surface `#1A2030`, border `hsl(228 20% 15%)`, text-primary `#F4F6FB`, text-secondary `#9CA3B8`, text-muted `#5C637A`.

Semantic: success `#22C55E` · warning `#F59E0B` · danger `#EF4444` · info = Cyan.

### 2.2 Gradients

```css
--gradient-nexus:  linear-gradient(135deg, #8B5CFF 0%, #2563FF 100%);   /* brand: logo, primary CTA */
--gradient-aurora: linear-gradient(135deg, #2563FF 0%, #00E5FF 100%);   /* data/agents: graph edges, progress */
--gradient-violet: linear-gradient(135deg, #8B5CFF 0%, #D946EF 100%);   /* memory: highlights, memory badges */
--gradient-glow:   radial-gradient(ellipse 80% 50% at 50% -20%, hsl(257 100% 68% / 0.13), transparent);
```

**Usage law:** one gradient family per module. Chat/global = Nexus. Agents/RAG = Aurora. Memory = Violet. `--gradient-glow` is the only permitted large-area use (page-top ambient light).

### 2.3 Typography

| Role | Font | Usage |
|---|---|---|
| Display / Brand | **Space Grotesk** | Logo wordmark, page titles, empty-state headlines, stat numbers |
| UI / Body | **Inter** | Everything else — Space Grotesk is a display face; at 13px UI sizes Inter wins on legibility |
| Code | **JetBrains Mono** | Code blocks, IDs, tokens, similarity scores |

Loaded via `next/font/google` (zero layout shift, self-hosted):

```ts
// src/app/fonts.ts
import { Space_Grotesk, Inter, JetBrains_Mono } from "next/font/google";

export const display = Space_Grotesk({ subsets: ["latin"], variable: "--font-display" });
export const sans    = Inter({ subsets: ["latin"], variable: "--font-sans" });
export const mono    = JetBrains_Mono({ subsets: ["latin"], variable: "--font-mono" });
```

Type scale (rem): `12 / 13 (UI default) / 14 / 16 / 18 / 22 / 28 / 36`. Line-height 1.5 body, 1.2 display. Wordmark letter-spacing: `0.35em` uppercase.

### 2.4 Logo system

The mark (rebranded July 2026) is an angular N/X monogram: a **continuous main diagonal** crosses a **counter-diagonal broken at the center** — the "nexus point" — marked by a radiant white-cyan core. The left limb carries the brand gradient (violet `#7C3AED` → blue `#2563FF` → cyan `#00E5FF`); the right limb is silver-blue (`#E4E9FF` → `#93B4FF` → `#38BDF8`).

Source of truth: `src/components/brand/nexus-logo.tsx` (`NEXUS_MARK_PATHS` + `NexusMark`, `NexusLogo`, `NexusLockup`). Animated variants live in `nexus-logo-animated.tsx`: `NexusMarkAnimated` (staggered assembly + core ignition, auth surfaces), `NexusLockupAnimated`, and `NexusLoader` (light pulse travelling the diagonal, splash/loading). Static asset: `apps/web/public/brand/nexus-mark.svg`; favicon `src/app/icon.svg`; PWA manifest `src/app/manifest.ts`; OG image `src/app/opengraph-image.tsx`.

Variants: `mark` (favicon, sidebar collapsed, loading), `wordmark` (sidebar expanded, auth pages), `full lockup` with tagline `AI. MEMORY. INTELLIGENCE.` (auth pages, marketing only). Loading state: mark with a slow `pulse-glow` animation. Never recolor the mark; on light backgrounds use the gradient as-is, never flat black.

---

## 3. Design Tokens — `src/app/globals.css` (full replacement)

Dark is the **root default**; `.light` is the opt-in (Settings → Appearance, via `next-themes`).

```css
@tailwind base;
@tailwind components;
@tailwind utilities;

@layer base {
  :root {
    /* ── Neutrals (dark-first) ─────────────────────────── */
    --background: 223 39% 7%;            /* #0B0F19 Slate Dark */
    --surface: 225 29% 11%;              /* #141824 Graphite   */
    --surface-elevated: 226 27% 15%;     /* #1A2030            */
    --card: 225 29% 11%;
    --card-foreground: 223 47% 97%;
    --popover: 226 30% 9%;
    --popover-foreground: 223 47% 97%;
    --foreground: 223 47% 97%;           /* #F4F6FB */
    --muted: 227 22% 13%;
    --muted-foreground: 225 17% 67%;     /* #9CA3B8 */
    --subtle-foreground: 226 14% 42%;    /* #5C637A */
    --border: 228 20% 15%;
    --input: 228 20% 17%;

    /* ── Brand ─────────────────────────────────────────── */
    --primary: 257 100% 68%;             /* #8B5CFF Nexus Purple */
    --primary-foreground: 0 0% 100%;
    --nexus-purple: 257 100% 68%;
    --nexus-blue: 223 100% 57%;          /* #2563FF */
    --nexus-cyan: 186 100% 50%;          /* #00E5FF */
    --nexus-violet: 292 84% 61%;         /* #D946EF */

    --secondary: 228 22% 15%;
    --secondary-foreground: 225 17% 82%;
    --accent: 228 22% 16%;
    --accent-foreground: 223 47% 97%;
    --ring: 257 100% 68%;

    /* ── Semantic ──────────────────────────────────────── */
    --success: 142 71% 45%;
    --warning: 38 92% 50%;
    --destructive: 0 72% 51%;
    --destructive-foreground: 0 0% 100%;
    --info: 186 100% 50%;

    /* ── Gradients ─────────────────────────────────────── */
    --gradient-nexus:  linear-gradient(135deg, hsl(257 100% 68%) 0%, hsl(223 100% 57%) 100%);
    --gradient-aurora: linear-gradient(135deg, hsl(223 100% 57%) 0%, hsl(186 100% 50%) 100%);
    --gradient-violet: linear-gradient(135deg, hsl(257 100% 68%) 0%, hsl(292 84% 61%) 100%);
    --gradient-glow:   radial-gradient(ellipse 80% 50% at 50% -20%, hsl(257 100% 68% / 0.13), transparent);

    --radius: 0.625rem; /* 10px */
  }

  .light {
    --background: 0 0% 100%;
    --surface: 228 40% 98%;
    --surface-elevated: 0 0% 100%;
    --card: 0 0% 100%;
    --card-foreground: 223 39% 7%;
    --popover: 0 0% 100%;
    --popover-foreground: 223 39% 7%;
    --foreground: 223 39% 7%;
    --muted: 228 30% 95%;
    --muted-foreground: 226 14% 42%;
    --subtle-foreground: 225 12% 55%;
    --border: 228 20% 90%;
    --input: 228 20% 88%;
    --primary: 257 92% 58%;              /* darker purple for AA on white */
    --secondary: 228 30% 95%;
    --secondary-foreground: 223 39% 15%;
    --accent: 228 30% 94%;
    --accent-foreground: 223 39% 7%;
    --ring: 257 92% 58%;
  }
}

@layer base {
  * { @apply border-border; }
  html { @apply antialiased; }
  body { @apply bg-background text-foreground font-sans text-[13px] leading-relaxed; }

  ::selection { background: hsl(var(--nexus-purple) / 0.30); }

  /* Premium scrollbars */
  * { scrollbar-width: thin; scrollbar-color: hsl(var(--border)) transparent; }
  *::-webkit-scrollbar { width: 6px; height: 6px; }
  *::-webkit-scrollbar-thumb { background: hsl(var(--border)); border-radius: 3px; }
  *::-webkit-scrollbar-thumb:hover { background: hsl(var(--muted-foreground) / 0.4); }

  /* Single focus standard, app-wide */
  :focus-visible {
    @apply outline-none ring-2 ring-ring/70 ring-offset-2 ring-offset-background;
  }

  @media (prefers-reduced-motion: reduce) {
    *, *::before, *::after { animation-duration: 0.01ms !important; transition-duration: 0.01ms !important; }
  }
}

@layer utilities {
  .text-gradient-nexus  { background: var(--gradient-nexus);  @apply bg-clip-text text-transparent; }
  .text-gradient-violet { background: var(--gradient-violet); @apply bg-clip-text text-transparent; }
  .bg-glow { background-image: var(--gradient-glow); }
}
```

Spacing: strict 4px grid — allowed steps `1 1.5 2 2.5 3 4 5 6 8 10 12 16`. Z-index scale: `dropdown 50 · sticky 40 · panel 30 · toast 100 · modal 90 · commandk 95`.

---

## 4. Tailwind Configuration — `tailwind.config.ts` (full replacement)

```ts
import type { Config } from "tailwindcss";

const config: Config = {
  darkMode: ["class"],
  content: ["./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        border: "hsl(var(--border))",
        input: "hsl(var(--input))",
        ring: "hsl(var(--ring))",
        background: "hsl(var(--background))",
        foreground: "hsl(var(--foreground))",
        surface: { DEFAULT: "hsl(var(--surface))", elevated: "hsl(var(--surface-elevated))" },
        primary: { DEFAULT: "hsl(var(--primary))", foreground: "hsl(var(--primary-foreground))" },
        secondary: { DEFAULT: "hsl(var(--secondary))", foreground: "hsl(var(--secondary-foreground))" },
        destructive: { DEFAULT: "hsl(var(--destructive))", foreground: "hsl(var(--destructive-foreground))" },
        muted: { DEFAULT: "hsl(var(--muted))", foreground: "hsl(var(--muted-foreground))" },
        subtle: "hsl(var(--subtle-foreground))",
        accent: { DEFAULT: "hsl(var(--accent))", foreground: "hsl(var(--accent-foreground))" },
        card: { DEFAULT: "hsl(var(--card))", foreground: "hsl(var(--card-foreground))" },
        popover: { DEFAULT: "hsl(var(--popover))", foreground: "hsl(var(--popover-foreground))" },
        success: "hsl(var(--success))",
        warning: "hsl(var(--warning))",
        info: "hsl(var(--info))",
        nexus: {
          purple: "hsl(var(--nexus-purple))",
          blue: "hsl(var(--nexus-blue))",
          cyan: "hsl(var(--nexus-cyan))",
          violet: "hsl(var(--nexus-violet))",
        },
      },
      fontFamily: {
        sans: ["var(--font-sans)", "system-ui", "sans-serif"],
        display: ["var(--font-display)", "var(--font-sans)", "sans-serif"],
        mono: ["var(--font-mono)", "monospace"],
      },
      backgroundImage: {
        "gradient-nexus": "var(--gradient-nexus)",
        "gradient-aurora": "var(--gradient-aurora)",
        "gradient-violet": "var(--gradient-violet)",
        "gradient-glow": "var(--gradient-glow)",
      },
      boxShadow: {
        "glow-sm": "0 0 12px hsl(var(--nexus-purple) / 0.20)",
        glow: "0 0 24px hsl(var(--nexus-purple) / 0.28)",
        "glow-cyan": "0 0 16px hsl(var(--nexus-cyan) / 0.25)",
        elevated: "0 1px 0 0 hsl(0 0% 100% / 0.04) inset, 0 8px 24px hsl(223 39% 4% / 0.5)",
      },
      borderRadius: {
        lg: "var(--radius)",
        md: "calc(var(--radius) - 2px)",
        sm: "calc(var(--radius) - 4px)",
      },
      keyframes: {
        "fade-up": { from: { opacity: "0", transform: "translateY(6px)" }, to: { opacity: "1", transform: "none" } },
        "fade-in": { from: { opacity: "0" }, to: { opacity: "1" } },
        shimmer: { from: { backgroundPosition: "200% 0" }, to: { backgroundPosition: "-200% 0" } },
        "pulse-glow": {
          "0%, 100%": { opacity: "1", filter: "drop-shadow(0 0 6px hsl(257 100% 68% / 0.5))" },
          "50%": { opacity: "0.75", filter: "drop-shadow(0 0 14px hsl(257 100% 68% / 0.8))" },
        },
        "caret-blink": { "0%, 70%, 100%": { opacity: "1" }, "20%, 50%": { opacity: "0" } },
      },
      animation: {
        "fade-up": "fade-up 0.3s cubic-bezier(0.22, 1, 0.36, 1)",
        "fade-in": "fade-in 0.2s ease-out",
        shimmer: "shimmer 2s linear infinite",
        "pulse-glow": "pulse-glow 2.4s ease-in-out infinite",
        "caret-blink": "caret-blink 1.2s ease-out infinite",
      },
    },
  },
  plugins: [require("tailwindcss-animate")],
};

export default config;
```

---

## 5. Motion System — `src/lib/motion.ts`

One easing, four durations, shared variants. Framer Motion for orchestration; CSS animations for loops (cheaper).

```ts
export const EASE = [0.22, 1, 0.36, 1] as const;   // "nexus ease" — decisive out
export const DUR = { fast: 0.15, base: 0.2, slow: 0.3, panel: 0.35 } as const;

export const fadeUp = {
  initial: { opacity: 0, y: 8 },
  animate: { opacity: 1, y: 0, transition: { duration: DUR.slow, ease: EASE } },
  exit: { opacity: 0, y: 4, transition: { duration: DUR.fast } },
};

export const listStagger = {
  animate: { transition: { staggerChildren: 0.035 } },
};

export const panelSlide = (from: "right" | "left") => ({
  initial: { x: from === "right" ? 24 : -24, opacity: 0 },
  animate: { x: 0, opacity: 1, transition: { duration: DUR.panel, ease: EASE } },
  exit: { x: from === "right" ? 24 : -24, opacity: 0, transition: { duration: DUR.base } },
});
```

Rules: layout animations only via `layout` prop on small elements (badges, tabs indicator). Never animate `width/height` of the chat scroller. Wrap app in `<MotionConfig reducedMotion="user">`.

---

## 6. Application Architecture

### 6.1 Route map

```
/login  /register                     → (auth) group: centered card, bg-glow backdrop, full lockup logo
/(workspace)                          → AppShell (sidebar + topbar + context panel)
  /                                   → redirect → /chat
  /chat                               → new session
  /chat/[sessionId]                   → conversation
  /agents                             → runs list + live execution graph + timeline
  /memory                             → tabs: Session · Long-term · Timeline · Stats
  /knowledge                          → documents library + RAG chunk inspector
  /settings/{models|api|memory|appearance}
```

### 6.2 AppShell (the signature layout)

Three-column workspace, Linear-density:

```
┌──────────┬──────────────────────────────┬─────────────┐
│ Sidebar  │  Topbar (session title · ⌘K · status)      │
│ 264px    ├──────────────────────────────┬─────────────┤
│ collaps- │  Main content                │ Context     │
│ ible→72  │  (route)                     │ Panel       │
│          │                              │ 320–420px   │
│ nav      │                              │ resizable,  │
│ recent   │                              │ per-route   │
│ chats    │                              │ (sources,   │
│ ──────   │                              │ memory,     │
│ user     │                              │ agents)     │
└──────────┴──────────────────────────────┴─────────────┘
```

- Sidebar: logo, primary nav (Chat, Agents, Memory, Knowledge, Settings), recent sessions, user card. Collapses to icon rail (72px); state persisted in `ui-store`.
- Context panel: `react-resizable-panels`; content is route-driven (chat → Sources/Memory/Agents accordion; knowledge → chunk inspector). Closable; hidden < `lg`.
- Mobile (< `md`): sidebar becomes a Sheet drawer; context panel becomes a bottom sheet; chat is full-bleed.
- ⌘K command palette (`cmdk`): navigate, new chat, search memories, search documents, theme toggle.

### 6.3 Folder structure (feature-sliced, inside `apps/web/src`)

```
src/
├── app/                          # Routes ONLY — thin, no logic
│   ├── (auth)/login/page.tsx
│   ├── (auth)/register/page.tsx
│   ├── (workspace)/
│   │   ├── layout.tsx            # AppShell + providers guard
│   │   ├── chat/[[...sessionId]]/page.tsx
│   │   ├── agents/page.tsx
│   │   ├── memory/page.tsx
│   │   ├── knowledge/page.tsx
│   │   └── settings/[section]/page.tsx
│   ├── fonts.ts · globals.css · layout.tsx · providers.tsx
├── components/
│   ├── ui/                       # Primitives (shadcn, extended) — no business logic ever
│   ├── brand/                    # nexus-logo.tsx, gradient-text.tsx
│   ├── layout/                   # app-shell, sidebar, topbar, context-panel, command-menu
│   └── shared/                   # empty-state, error-boundary, stat-card, kbd, timeline
├── features/                     # One folder per module — owns its components/hooks/store
│   ├── chat/       {components, hooks, store.ts, lib}
│   ├── agents/     {components, hooks, store.ts}
│   ├── memory/     {components, hooks}
│   ├── rag/        {components, hooks}
│   └── settings/   {components, store.ts}
├── lib/
│   ├── api/                      # client.ts, sse.ts, endpoints/{auth,agents,memories,documents}.ts
│   ├── query-keys.ts · motion.ts · utils.ts · constants.ts · shortcuts.ts
├── stores/                       # auth-store.ts, ui-store.ts (global only; feature stores live in features/)
├── hooks/                        # use-media-query, use-shortcut, use-clipboard
└── types/                        # UI-only types; API types come from @research/ts-types
```

**Import law:** `app → features → components → lib`. Features never import other features (shared logic moves down to `lib`/`components/shared`). `components/ui` imports nothing above `lib`.

---

## 7. Module Specifications

### 7.1 AI Chat Workspace (`features/chat`)

The flagship surface. Components:

- **`MessageList`** — virtualized (`react-virtuoso`), pinned-to-bottom with "↓ New messages" pill when scrolled up. No avatars-on-every-line noise: role is communicated by alignment + a single small mark (NexusMark for assistant).
- **`Message`** — user: right-aligned quiet `surface` card. Assistant: full-width, no bubble (Perplexity-style document feel), with hover toolbar (copy, regenerate, view agents, feedback).
- **`MarkdownRenderer`** — `react-markdown` + `remark-gfm`; code via **Shiki** (`houston`/custom theme matching Graphite) with language badge + copy button + line numbers ≥ 10 lines.
- **`Citation`** — inline superscript chips `[1]` (cyan text, `surface-elevated` bg); hover → popover with source title, snippet, similarity score bar; click → opens Sources tab in the context panel scrolled to that chunk.
- **`StreamingIndicator`** — while streaming: gradient caret (`animate-caret-blink`) + "Nexus is reasoning · Researcher active" line fed by SSE agent events.
- **`ToolExecutionCard`** — collapsed row per tool call (`web_search`, `code_executor`, `memory_retrieve`…): spinner → ✓/✗, duration, expandable input/output (mono, 12px). Grouped when > 3.
- **`Composer`** — auto-growing textarea (max 10 lines), `Enter` send / `Shift+Enter` newline, attach button + drag-and-drop overlay (`react-dropzone` → `POST /documents`), attachment chips with upload progress, model chip (read-only display of active model from settings), stop-generation button while streaming.
- **`SessionSidebarList`** — recent sessions grouped by day, inline rename, delete with confirm, ⌘K searchable.

States: empty (logo mark + 3 suggested prompts, `bg-glow`), streaming, error (retry inline), offline banner.

### 7.2 Agent Visualization (`features/agents`)

- **`AgentGraph`** — `@xyflow/react` (React Flow v12). Custom `AgentNode`: Graphite card, status ring (idle `subtle` · running gradient-aurora animated dash · done `success` · failed `destructive`), agent icon, name, elapsed ms. Edges: animated dash while active, static 1px `border` otherwise. Auto-layout via `dagre` (LR). Controls: fit, zoom, minimap ≥ `xl` only. Read-only graph — nodes not draggable in run view.
- **`ExecutionTimeline`** — horizontal Gantt of node spans per run; click a span → selects node in graph + opens reasoning.
- **`ReasoningPanel`** — expandable per-node: streamed reasoning text, tool calls, token counts. Collapsed by default (progressive disclosure).
- **`RunsList`** — past runs table: query, agents used, duration, status, cost placeholder.
- Live data source: same SSE stream as chat (see §9.3). The graph animates in real time during a chat response; `/agents` route replays any historical run.

### 7.3 Memory Dashboard (`features/memory`)

- **Tabs:** `Session` · `Long-term` · `Timeline` · `Stats` (URL-synced `?tab=`).
- **`MemoryCard`** — content, type badge (violet-gradient outline: `episodic / semantic / procedural`), importance meter (5 dots), created/last-accessed, actions: edit (PATCH), delete (confirm dialog → `DELETE /memories/{id}`).
- **`MemorySearch`** — debounced semantic search (`POST /memories/search`) with similarity score bars (cyan), filter by type/importance/date.
- **`MemoryTimeline`** — vertical timeline grouped by day; extraction events show source session link.
- **`MemoryStats`** — stat cards (total, by type, avg importance, growth sparkline — `recharts`, cyan monotone).
- **Deletion controls:** single delete, multi-select bulk delete, "Forget everything from this session" — all destructive actions use `AlertDialog` with typed confirmation for bulk.

### 7.4 RAG Context Viewer (`features/rag`)

- **`SourcesPanel`** (chat context panel tab) — retrieved docs for the selected message, ranked; each row: title, source type icon, similarity bar (cyan, mono percentage).
- **`ChunkInspector`** — full-height view in `/knowledge`: document → chunk map (grid of chunk cells colored by retrieval frequency), click chunk → text with matched-query highlight, embedding metadata, "used in N answers".
- **`DocumentLibrary`** — uploads table (name, size, status: processing shimmer → ready, chunk count), upload zone, delete.

### 7.5 Settings (`features/settings`)

Sections (left nav within route): **Models** (provider/model select cards, temperature/max-tokens sliders), **API** (base URL, key management masked, connection test button hitting `/health`), **Memory** (extraction toggle, importance threshold slider, retention window, danger zone: wipe long-term memory), **Appearance** (theme dark/light/system via `next-themes`, reduced motion override, density compact/comfortable). Persisted in `settings-store` (Zustand + `persist`), server-relevant values sent as request params.

---

## 8. State Management Architecture

**Hard rule:** React Query owns *server state*; Zustand owns *client/UI state*; nothing is duplicated.

### React Query (`lib/query-keys.ts`)

```ts
export const qk = {
  me: ["auth", "me"] as const,
  sessions: ["sessions"] as const,
  messages: (sessionId: string) => ["sessions", sessionId, "messages"] as const,
  memories: (filters: MemoryFilters) => ["memories", filters] as const,
  memorySearch: (q: string) => ["memories", "search", q] as const,
  documents: ["documents"] as const,
  document: (id: string) => ["documents", id] as const,
  agentRuns: ["agent-runs"] as const,
};
```

Defaults: `staleTime: 30_000`, `retry: 1`, mutations invalidate narrowly (e.g., memory delete → `qk.memories`), optimistic updates for memory delete/edit and session rename.

### Zustand stores

| Store | Scope | Contents |
|---|---|---|
| `auth-store` (exists — keep) | global | tokens, user, hydration; persisted |
| `ui-store` | global | sidebar collapsed, context panel width/tab, theme density, command palette open |
| `chat-store` (`features/chat/store.ts`) | feature | draft input per session, attachment queue, **transient stream buffer** (tokens, active agent events) — committed to React Query cache on `done`, then cleared |
| `agents-store` | feature | live graph node/edge status map built from SSE events, selected node |
| `settings-store` | feature | model params, memory prefs; persisted |

Streaming flow: `useAgentStream` (below) writes into `chat-store` at token granularity (cheap re-renders, selectors), and on completion writes the final message into the React Query messages cache — the single source of truth afterwards.

---

## 9. API Integration Layer (`lib/api/`)

Grounded in the **actual FastAPI surface** (`apps/api/app/api/routers/`). Types imported from `@research/ts-types` / `@research/api-contracts` — never redefined in the app.

### 9.1 Endpoint map (verified)

| Domain | Endpoints |
|---|---|
| Auth | `POST /auth/register` · `POST /auth/login` · `POST /auth/refresh` · `GET /auth/me` · `POST /auth/logout` |
| Agents | `POST /agents/query` · `POST /agents/query/stream` (SSE) |
| Memories | `POST/GET /memories` · `GET/PATCH/DELETE /memories/{id}` · `POST /memories/search` |
| Memory pipeline | `POST /memory/extract` · `POST /memory/store` · `GET /memory/retrieve` · `POST /memory/process` |
| Documents | `POST /documents` (upload) · `POST /documents/search` · `GET/DELETE /documents/{id}` |
| Ops | `GET /health` · `GET /ready` |

### 9.2 Client core (`client.ts`)

Thin typed `fetch` wrapper — no axios. Responsibilities: base URL from env, JSON handling, auth header injection, **401 → single-flight refresh** (`POST /auth/refresh`, queue concurrent requests, replay once, logout on second failure), `ApiError` with status/code/detail for React Query `onError` → toast (sonner).

### 9.3 Streaming (`sse.ts` + `features/chat/hooks/use-agent-stream.ts`)

`POST /agents/query/stream` with `fetch` + `ReadableStream` (EventSource can't POST). Parser yields typed events:

```ts
type StreamEvent =
  | { type: "token"; content: string }
  | { type: "agent_status"; agent: string; status: "started" | "completed" | "failed" }
  | { type: "tool_call"; agent: string; tool: string; phase: "start" | "end"; payload?: unknown }
  | { type: "sources"; documents: RetrievedDoc[] }
  | { type: "done"; messageId: string; usage?: TokenUsage }
  | { type: "error"; message: string };
```

`useAgentStream(sessionId)` returns `{ send, stop, isStreaming }`; supports `AbortController` (stop button), feeds `chat-store` + `agents-store`. **Decision:** custom thin hook instead of Vercel AI SDK's `useChat` — our stream is a custom multi-event protocol (agent/tool/source events, not just text deltas); an adapter would fight the SDK. Revisit only if we later standardize on the AI SDK data-stream protocol backend-side.

### 9.4 Verified gaps (backend follow-ups, tracked in ROADMAP)

1. **No sessions/conversations API** — `session_id` exists in agent schemas, but there's no `GET /sessions` list or message history endpoint. Phase 2 ships history via local persistence (IndexedDB) behind a `SessionRepository` interface so swapping to the future API is one file.
2. **SSE event schema** — confirm `query/stream` actually emits `agent_status` / `tool_call` events (the live agent graph depends on it). If it's tokens-only today, add event types backend-side in Phase 5.
3. **Repo runs Next 14.2 / React 18** — spec targets Next 15; upgrade is Phase 0 (App Router already in use → low-risk codemod).

---

## 10. Reusable UI System (`components/ui`)

Keep the 5 existing primitives; complete the set (all shadcn-based, re-themed by the tokens above — no per-component color overrides):

`button` (adds `variant="gradient"` — the only gradient CTA) · `input` · `textarea` · `select` · `dialog` · `alert-dialog` · `dropdown-menu` · `popover` · `tooltip` · `tabs` · `badge` (+ `variant="gradient-outline"`) · `avatar` · `card` · `separator` · `skeleton` (shimmer) · `scroll-area` · `sheet` · `switch` · `slider` · `command` · `kbd` · `sonner` toaster · `progress`.

Shared composites (`components/shared`): `EmptyState` (mark + headline + action), `StatCard` (display-font number + delta), `SimilarityBar` (cyan, mono label), `StatusDot` (pulse when live), `Timeline`, `ConfirmDestructive` (typed confirmation), `ErrorBoundary` (per-route, mark + retry).

New dependencies (exact set — nothing speculative): `framer-motion` · `@xyflow/react` · `dagre` · `react-markdown` · `remark-gfm` · `shiki` · `react-virtuoso` · `react-resizable-panels` · `cmdk` · `sonner` · `next-themes` · `react-dropzone` · `recharts` · `date-fns` + missing Radix prims (`tabs`, `tooltip`, `popover`, `switch`, `slider`, `select`, `scroll-area`).

---

## 11. Accessibility & Responsiveness

- WCAG 2.1 AA: all text pairs pass on `#0B0F19`/`#141824` (secondary text `#9CA3B8` = 7.4:1 on Slate Dark). Purple on dark reserved for ≥ 14px bold or non-text.
- Full keyboard map: `⌘K` palette · `⌘/` shortcuts help · `⌘N` new chat · `⌘.` stop stream · `[` `]` toggle panels. Radix handles focus traps/ARIA; streaming region uses `aria-live="polite"` throttled to sentence boundaries.
- Breakpoints: `sm 640 · md 768 · lg 1024 · xl 1280 · 2xl 1536`. Chat usable at 360px. React Flow graph read-only + simplified below `md`.
- `prefers-reduced-motion` honored globally (MotionConfig + CSS override).

---

## 12. Implementation Plan

Each phase merges green: `type-check`, `lint`, build, and a manual accessibility pass.

| Phase | Scope | Acceptance criteria |
|---|---|---|
| **0 — Foundation** (branch `phase-4-frontend`) | Upgrade Next 15/React 18.3+, add deps (§10), fonts, `globals.css` + `tailwind.config.ts` from this spec, `NexusLogo`, favicon/OG assets, `next-themes` | App boots dark with brand tokens; logo renders; zero visual regressions on existing pages |
| **1 — Shell & UI kit** | AppShell (sidebar/topbar/context panel), command palette, complete `components/ui`, motion lib, auth pages restyled | Navigate all routes by keyboard; sidebar collapse persists; Lighthouse a11y ≥ 95 |
| **2 — Chat core** | MessageList (virtualized), Markdown/Shiki, Composer, `useAgentStream` + SSE parser, session persistence (IndexedDB repo), history sidebar | Stream a real `/agents/query/stream` response with stop/regenerate; 60fps during stream |
| **3 — Memory** | Dashboard tabs, semantic search, timeline, stats, deletion flows (optimistic) | Full CRUD against `/memories`; bulk delete with typed confirm; search P50 < 300ms perceived |
| **4 — RAG** | Citations in chat, SourcesPanel, ChunkInspector, DocumentLibrary + upload | Citation chip → source chunk round-trip works on real uploads |
| **5 — Agents** | React Flow graph, live SSE-driven statuses, timeline, reasoning panel, runs list | Graph animates during a live chat query (pending §9.4-2 backend events) |
| **6 — Settings & polish** | All settings sections, light theme QA, empty/error/offline states, mobile pass, perf budget (route JS < 180KB gz, chat TTI < 2s local) | Full product walkthrough with zero placeholder states |

---

## 13. Engineering Standards

- TypeScript `strict`; no `any` in `features/` or `lib/`; exhaustive switches on `StreamEvent`.
- Server Components by default; `"use client"` only at interactive leaves.
- No inline hex colors anywhere — tokens only (lint rule: `no-restricted-syntax` on `#[0-9a-f]{6}` in `tsx`).
- Every feature folder ships with its loading/empty/error states — a component isn't "done" with only the happy path.
- Components ≤ ~200 lines; extract hooks past that.
- Tests: Vitest + Testing Library for `lib/api` (incl. SSE parser with fixture streams) and stores; Playwright smoke for auth → chat → stream in Phase 2+.

---

*Nexus — connecting intelligence, creating impact.*
