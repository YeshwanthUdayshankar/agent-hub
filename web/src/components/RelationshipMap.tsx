import { useMemo, useState } from "react";
import {
  Bot,
  Clock,
  Cpu,
  FileText,
  FolderGit2,
  Link2,
  Play,
  Sparkles,
  Terminal,
  Eye,
  EyeOff,
} from "lucide-react";
import type {
  AssetInfo,
  AssetLinkInfo,
  RepoInfo,
  RunRecord,
  RunnerAdapterInfo,
  ScheduleRecord,
} from "../types";

interface Props {
  repos: RepoInfo[];
  assets: AssetInfo[];
  links: AssetLinkInfo[];
  schedules: ScheduleRecord[];
  runs: RunRecord[];
  runners: RunnerAdapterInfo[];
  onOpenRepo: (repoId: string) => void;
  onOpenAsset: (asset: AssetInfo) => void;
  onRunAsset: (asset: AssetInfo) => void;
  onAttachAsset: (asset: AssetInfo) => void;
}

type NodeKind = "schedule" | "runtime" | "skill" | "subagent" | "cli-engine" | "instruction" | "repo";
type EdgeKind = "owns" | "shared" | "schedules" | "runtime" | "runs-on";

interface GraphNode {
  id: string;
  kind: NodeKind;
  col: 0 | 1 | 2;
  label: string;
  sublabel: string;
  badge?: string;
  x: number;
  y: number;
  refRepo?: RepoInfo;
  refAsset?: AssetInfo;
  refSchedule?: ScheduleRecord;
  refRunner?: RunnerAdapterInfo;
}

interface GraphEdge {
  id: string;
  from: string;
  to: string;
  kind: EdgeKind;
  label: string;
}

const NODE_W = 248;
const NODE_H = 54;
const COL_X: Record<0 | 1 | 2, number> = { 0: 36, 1: 420, 2: 804 };
const ROW_GAP = 16;
const TOP_PAD = 56;

const KIND_STYLES: Record<
  NodeKind,
  { border: string; bg: string; badge: string; accent: string; title: string }
> = {
  schedule: {
    border: "border-cyan-500/60",
    bg: "bg-cyan-950/40",
    badge: "bg-cyan-500/20 text-cyan-300",
    accent: "#22d3ee",
    title: "Schedule",
  },
  runtime: {
    border: "border-indigo-500/60",
    bg: "bg-indigo-950/40",
    badge: "bg-indigo-500/20 text-indigo-300",
    accent: "#818cf8",
    title: "Coding CLI Runtime",
  },
  skill: {
    border: "border-amber-500/60",
    bg: "bg-amber-950/35",
    badge: "bg-amber-500/20 text-amber-300",
    accent: "#fbbf24",
    title: "Skill (SKILL.md)",
  },
  subagent: {
    border: "border-violet-500/60",
    bg: "bg-violet-950/35",
    badge: "bg-violet-500/20 text-violet-300",
    accent: "#a78bfa",
    title: "Subagent",
  },
  "cli-engine": {
    border: "border-emerald-500/60",
    bg: "bg-emerald-950/35",
    badge: "bg-emerald-500/20 text-emerald-300",
    accent: "#34d399",
    title: "CLI Engine",
  },
  instruction: {
    border: "border-slate-600/70",
    bg: "bg-slate-900/70",
    badge: "bg-slate-700/60 text-slate-300",
    accent: "#94a3b8",
    title: "Instruction",
  },
  repo: {
    border: "border-sky-500/60",
    bg: "bg-sky-950/35",
    badge: "bg-sky-500/20 text-sky-300",
    accent: "#38bdf8",
    title: "Repository",
  },
};

const EDGE_STYLES: Record<EdgeKind, { stroke: string; dash?: string; label: string }> = {
  owns: { stroke: "#64748b", label: "Defined in repo" },
  shared: { stroke: "#38bdf8", dash: "6 4", label: "Shared (symlink / copy)" },
  schedules: { stroke: "#22d3ee", dash: "4 3", label: "Triggered by schedule" },
  runtime: { stroke: "#818cf8", dash: "3 3", label: "Executed by CLI runtime" },
  "runs-on": { stroke: "#34d399", label: "Targets / runs on repo" },
};

function NodeIcon({ kind }: { kind: NodeKind }) {
  const cls = "h-4 w-4 shrink-0";
  switch (kind) {
    case "schedule":
      return <Clock className={`${cls} text-cyan-400`} />;
    case "runtime":
      return <Terminal className={`${cls} text-indigo-400`} />;
    case "skill":
      return <Sparkles className={`${cls} text-amber-400`} />;
    case "subagent":
      return <Bot className={`${cls} text-violet-400`} />;
    case "cli-engine":
      return <Cpu className={`${cls} text-emerald-400`} />;
    case "instruction":
      return <FileText className={`${cls} text-slate-400`} />;
    case "repo":
      return <FolderGit2 className={`${cls} text-sky-400`} />;
  }
}

export function RelationshipMap({
  repos,
  assets,
  links,
  schedules,
  runs,
  runners,
  onOpenRepo,
  onOpenAsset,
  onRunAsset,
  onAttachAsset,
}: Props) {
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [showIsolatedRepos, setShowIsolatedRepos] = useState(false);
  const [showInstructions, setShowInstructions] = useState(true);
  const [edgeFilter, setEdgeFilter] = useState<"all" | "shared" | "execution">("all");

  const { nodes, edges, svgHeight } = useMemo(() => {
    const rawNodes: Omit<GraphNode, "x" | "y">[] = [];
    const rawEdges: GraphEdge[] = [];
    const edgeSet = new Set<string>();

    const addEdge = (from: string, to: string, kind: EdgeKind, label: string) => {
      const key = `${from}->${to}:${kind}`;
      if (edgeSet.has(key) || from === to) return;
      edgeSet.add(key);
      rawEdges.push({ id: key, from, to, kind, label });
    };

    // Deduplicate symlinked/copied target instances: keep canonical assets as nodes
    // and draw `shared` edges from canonical source asset -> target repo!
    const linkedTargetPaths = new Set(links.map((l) => l.target_path));
    const assetByPath = new Map(assets.map((a) => [a.path, a]));
    const assetById = new Map(assets.map((a) => [a.id, a]));
    const repoByPath = new Map(repos.map((r) => [r.path, r]));

    const canonicalAssets = assets.filter((a) => {
      if (a.kind === "instruction" && !showInstructions) return false;
      // If this asset is a symlink or tracked copy whose canonical source also exists in catalog, represent as edge instead of duplicate node
      if (a.symlink_target && assetByPath.has(a.symlink_target)) return false;
      if (linkedTargetPaths.has(a.path)) {
        const lnk = links.find((l) => l.target_path === a.path);
        if (lnk && (assetById.has(lnk.source_asset_id) || assetByPath.has(lnk.source_path))) {
          return false;
        }
      }
      return true;
    });

    const canonicalIds = new Set(canonicalAssets.map((a) => `asset:${a.id}`));

    // Column 0: Schedules + Available Coding CLIs
    for (const s of schedules) {
      rawNodes.push({
        id: `schedule:${s.id}`,
        kind: "schedule",
        col: 0,
        label: s.name,
        sublabel: s.cron_expr,
        badge: s.enabled ? "active" : "paused",
        refSchedule: s,
      });
    }

    const readyRunners = runners.filter((r) => r.available);
    const hasSkillOrSubagent = canonicalAssets.some((a) => a.kind === "skill" || a.kind === "subagent");
    if (hasSkillOrSubagent || schedules.some((s) => s.adapter === "coding-cli")) {
      for (const r of readyRunners) {
        rawNodes.push({
          id: `runtime:${r.id}`,
          kind: "runtime",
          col: 0,
          label: r.name,
          sublabel: r.version || r.id,
          badge: "CLI",
          refRunner: r,
        });
      }
    }

    // Column 1: Canonical Skills, Subagents, CLI Engines, Instructions
    const kindOrder: Record<AssetInfo["kind"], number> = {
      "cli-engine": 0,
      subagent: 1,
      skill: 2,
      instruction: 3,
    };
    const sortedAssets = [...canonicalAssets].sort(
      (a, b) => kindOrder[a.kind] - kindOrder[b.kind] || a.name.localeCompare(b.name)
    );
    for (const a of sortedAssets) {
      rawNodes.push({
        id: `asset:${a.id}`,
        kind: a.kind,
        col: 1,
        label: a.name,
        sublabel: a.repo_name || a.scope,
        badge: a.kind === "cli-engine" ? "engine" : a.kind,
        refAsset: a,
      });
    }

    // Build edges first so we know which repos are connected
    const connectedRepoIds = new Set<string>();

    // 1. Asset defined-in Repo
    for (const a of sortedAssets) {
      if (a.repo_id) {
        connectedRepoIds.add(a.repo_id);
        addEdge(`asset:${a.id}`, `repo:${a.repo_id}`, "owns", "Defined in");
      }
    }

    // 2. Shared links (tracked copy/symlink in asset_links)
    for (const lnk of links) {
      const srcAsset = assetById.get(lnk.source_asset_id) || assetByPath.get(lnk.source_path);
      if (!srcAsset) continue;
      const srcNodeId = `asset:${srcAsset.id}`;
      if (!canonicalIds.has(srcNodeId)) continue;
      let targetRepoId = lnk.target_repo_id;
      if (!targetRepoId) {
        const matched = repos.find((r) => lnk.target_path.startsWith(r.path + "/"));
        if (matched) targetRepoId = matched.id;
      }
      if (targetRepoId) {
        connectedRepoIds.add(targetRepoId);
        addEdge(srcNodeId, `repo:${targetRepoId}`, "shared", `Attached (${lnk.mode})`);
      }
    }

    // 3. Untracked filesystem symlinks discovered by scanner
    for (const a of assets) {
      if (a.symlink_target && a.repo_id) {
        const srcAsset = assetByPath.get(a.symlink_target);
        if (srcAsset && canonicalIds.has(`asset:${srcAsset.id}`)) {
          connectedRepoIds.add(a.repo_id);
          addEdge(`asset:${srcAsset.id}`, `repo:${a.repo_id}`, "shared", "Symlinked to");
        }
      }
    }

    // 4. Coding CLI Runtime -> Skills & Subagents (capable of running them)
    for (const r of readyRunners) {
      for (const a of sortedAssets) {
        if (a.kind === "skill" || a.kind === "subagent") {
          addEdge(`runtime:${r.id}`, `asset:${a.id}`, "runtime", `Runs via ${r.id}`);
        }
      }
    }

    // 5. Schedules -> Asset (or Runtime) & Asset -> Target Repo
    for (const s of schedules) {
      const schedNodeId = `schedule:${s.id}`;
      if (s.asset_id && canonicalIds.has(`asset:${s.asset_id}`)) {
        addEdge(schedNodeId, `asset:${s.asset_id}`, "schedules", `Cron ${s.cron_expr}`);
        if (s.target_repo_id) {
          connectedRepoIds.add(s.target_repo_id);
          addEdge(`asset:${s.asset_id}`, `repo:${s.target_repo_id}`, "runs-on", `Scheduled (${s.name})`);
        }
      } else if (s.target_repo_id) {
        connectedRepoIds.add(s.target_repo_id);
        addEdge(schedNodeId, `repo:${s.target_repo_id}`, "schedules", `Cron ${s.cron_expr}`);
      }
    }

    // 6. Recent Runs -> Target Repo (shows cross-repo engine/agent executions!)
    for (const rn of runs.slice(0, 30)) {
      let targetRepoId = rn.target_repo_id;
      if (!targetRepoId && repoByPath.has(rn.target_path)) {
        targetRepoId = repoByPath.get(rn.target_path)!.id;
      }
      if (rn.asset_id && canonicalIds.has(`asset:${rn.asset_id}`) && targetRepoId) {
        connectedRepoIds.add(targetRepoId);
        addEdge(`asset:${rn.asset_id}`, `repo:${targetRepoId}`, "runs-on", `Ran (${rn.status})`);
      }
    }

    // Column 2: Repositories (connected repos first; isolated repos optional)
    const visibleRepos = repos.filter(
      (r) => showIsolatedRepos || connectedRepoIds.size === 0 || connectedRepoIds.has(r.id)
    );
    for (const r of visibleRepos) {
      const totalAssets = Object.values(r.asset_counts).reduce((acc, n) => acc + n, 0);
      rawNodes.push({
        id: `repo:${r.id}`,
        kind: "repo",
        col: 2,
        label: r.name,
        sublabel: r.git_branch ? `${r.git_branch}${r.git_dirty ? "*" : ""}` : "folder",
        badge: totalAssets > 0 ? `${totalAssets} assets` : undefined,
        refRepo: r,
      });
    }

    const nodeIds = new Set(rawNodes.map((n) => n.id));
    const filteredEdges = rawEdges.filter((e) => {
      if (!nodeIds.has(e.from) || !nodeIds.has(e.to)) return false;
      if (edgeFilter === "shared") return e.kind === "shared" || e.kind === "owns";
      if (edgeFilter === "execution")
        return e.kind === "schedules" || e.kind === "runs-on" || e.kind === "runtime";
      return true;
    });

    // Compute clean vertical layout per column
    const byCol: Record<0 | 1 | 2, Omit<GraphNode, "x" | "y">[]> = { 0: [], 1: [], 2: [] };
    for (const n of rawNodes) byCol[n.col].push(n);

    const maxRows = Math.max(byCol[0].length, byCol[1].length, byCol[2].length, 1);
    const totalH = TOP_PAD + maxRows * (NODE_H + ROW_GAP) + 32;

    const positioned: GraphNode[] = [];
    for (const col of [0, 1, 2] as const) {
      const items = byCol[col];
      const colHeight = items.length * (NODE_H + ROW_GAP) - ROW_GAP;
      const startY = TOP_PAD + Math.max(0, Math.floor((totalH - TOP_PAD - 32 - colHeight) / 2));
      items.forEach((item, idx) => {
        positioned.push({
          ...item,
          x: COL_X[col],
          y: startY + idx * (NODE_H + ROW_GAP),
        });
      });
    }

    return { nodes: positioned, edges: filteredEdges, svgHeight: Math.max(420, totalH) };
  }, [repos, assets, links, schedules, runs, runners, showIsolatedRepos, showInstructions, edgeFilter]);

  const nodeMap = useMemo(() => new Map(nodes.map((n) => [n.id, n])), [nodes]);
  const activeId = hoveredId || selectedId;

  const activeNeighborhood = useMemo(() => {
    if (!activeId) return null;
    const connectedNodes = new Set<string>([activeId]);
    const connectedEdges = new Set<string>();
    // 1-hop + 2-hop trace so clicking a Schedule highlights Schedule -> Asset -> Target Repo
    for (const e of edges) {
      if (e.from === activeId || e.to === activeId) {
        connectedNodes.add(e.from);
        connectedNodes.add(e.to);
        connectedEdges.add(e.id);
      }
    }
    if (activeId.startsWith("schedule:")) {
      for (const e of edges) {
        if (connectedNodes.has(e.from) && e.kind === "runs-on") {
          connectedNodes.add(e.to);
          connectedEdges.add(e.id);
        }
      }
    }
    return { nodes: connectedNodes, edges: connectedEdges };
  }, [activeId, edges]);

  const selectedNode = selectedId ? nodeMap.get(selectedId) || null : null;
  const selectedConnections = useMemo(() => {
    if (!selectedNode) return [];
    return edges
      .filter((e) => e.from === selectedNode.id || e.to === selectedNode.id)
      .map((e) => {
        const isOut = e.from === selectedNode.id;
        const other = nodeMap.get(isOut ? e.to : e.from);
        return { edge: e, direction: isOut ? "→" : "←", other };
      })
      .filter((x) => x.other !== undefined);
  }, [selectedNode, edges, nodeMap]);

  const hiddenRepoCount = repos.length - nodes.filter((n) => n.kind === "repo").length;

  return (
    <div className="space-y-4">
      {/* Header & Controls */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-base font-bold text-white">Relationship Map</h2>
          <p className="text-xs text-slate-400">
            Visual graph of how Runtimes, Schedules, Skills, Subagents, CLI Engines, and Repositories connect. Click any node to trace its links.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="flex rounded-lg border border-slate-800 bg-slate-900 p-0.5 text-xs">
            {(
              [
                { id: "all", label: "All Links" },
                { id: "shared", label: "Ownership & Sharing" },
                { id: "execution", label: "Schedules & Execution" },
              ] as const
            ).map((f) => (
              <button
                key={f.id}
                onClick={() => setEdgeFilter(f.id)}
                className={`rounded-md px-2.5 py-1 text-xs font-medium transition ${
                  edgeFilter === f.id
                    ? "bg-sky-500/20 text-sky-200"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                {f.label}
              </button>
            ))}
          </div>

          <button
            onClick={() => setShowInstructions((v) => !v)}
            className="flex items-center gap-1.5 rounded-lg border border-slate-800 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-300 hover:bg-slate-800"
          >
            {showInstructions ? <Eye className="h-3.5 w-3.5 text-sky-400" /> : <EyeOff className="h-3.5 w-3.5" />}
            Instructions
          </button>

          <button
            onClick={() => setShowIsolatedRepos((v) => !v)}
            className="flex items-center gap-1.5 rounded-lg border border-slate-800 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-300 hover:bg-slate-800"
          >
            {showIsolatedRepos ? <Eye className="h-3.5 w-3.5 text-sky-400" /> : <EyeOff className="h-3.5 w-3.5" />}
            {showIsolatedRepos
              ? "Hide Empty Repos"
              : `Show All Repos${hiddenRepoCount > 0 ? ` (+${hiddenRepoCount})` : ""}`}
          </button>
        </div>
      </div>

      {/* Legend */}
      <div className="flex flex-wrap items-center gap-4 rounded-xl border border-slate-800/80 bg-slate-900/40 px-4 py-2 text-[11px] text-slate-400">
        {(Object.entries(EDGE_STYLES) as [EdgeKind, { stroke: string; dash?: string; label: string }][]).map(
          ([k, st]) => (
            <span key={k} className="flex items-center gap-1.5">
              <svg width="24" height="8" className="shrink-0">
                <line
                  x1="0"
                  y1="4"
                  x2="24"
                  y2="4"
                  stroke={st.stroke}
                  strokeWidth="2"
                  strokeDasharray={st.dash}
                />
              </svg>
              <span>{st.label}</span>
            </span>
          )
        )}
      </div>

      {/* Interactive Graph Canvas */}
      <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-950/90 p-3">
        <div className="relative" style={{ width: 1088, height: svgHeight }}>
          {/* Column Headers */}
          <div
            className="absolute top-2 text-[11px] font-semibold uppercase tracking-wider text-slate-500"
            style={{ left: COL_X[0] }}
          >
            1 · Triggers &amp; Agent Runtimes
          </div>
          <div
            className="absolute top-2 text-[11px] font-semibold uppercase tracking-wider text-slate-500"
            style={{ left: COL_X[1] }}
          >
            2 · Agents, Skills &amp; CLI Engines
          </div>
          <div
            className="absolute top-2 text-[11px] font-semibold uppercase tracking-wider text-slate-500"
            style={{ left: COL_X[2] }}
          >
            3 · Target Repositories
          </div>

          {/* SVG Curved Bezier Edges */}
          <svg
            width={1088}
            height={svgHeight}
            className="pointer-events-none absolute inset-0"
          >
            {edges.map((e) => {
              const fromNode = nodeMap.get(e.from);
              const toNode = nodeMap.get(e.to);
              if (!fromNode || !toNode) return null;
              const x1 = fromNode.x + NODE_W;
              const y1 = fromNode.y + NODE_H / 2;
              const x2 = toNode.x;
              const y2 = toNode.y + NODE_H / 2;
              const dx = Math.max(60, (x2 - x1) * 0.45);
              const d = `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
              const style = EDGE_STYLES[e.kind];
              const isHighlighted = activeNeighborhood ? activeNeighborhood.edges.has(e.id) : false;
              const isDimmed = activeNeighborhood ? !isHighlighted : false;
              return (
                <path
                  key={e.id}
                  d={d}
                  fill="none"
                  stroke={style.stroke}
                  strokeWidth={isHighlighted ? 2.6 : 1.5}
                  strokeDasharray={style.dash}
                  opacity={isDimmed ? 0.12 : isHighlighted ? 1 : 0.65}
                />
              );
            })}
          </svg>

          {/* Interactive HTML Nodes positioned over SVG */}
          {nodes.map((node) => {
            const st = KIND_STYLES[node.kind];
            const isSelected = selectedId === node.id;
            const isDimmed = activeNeighborhood ? !activeNeighborhood.nodes.has(node.id) : false;
            return (
              <button
                key={node.id}
                type="button"
                data-node-id={node.id}
                onClick={() => setSelectedId((cur) => (cur === node.id ? null : node.id))}
                onMouseEnter={() => setHoveredId(node.id)}
                onMouseLeave={() => setHoveredId(null)}
                style={{
                  left: node.x,
                  top: node.y,
                  width: NODE_W,
                  height: NODE_H,
                  opacity: isDimmed ? 0.25 : 1,
                }}
                className={`absolute flex items-center justify-between gap-2 rounded-lg border px-3 text-left transition-all ${
                  st.border
                } ${st.bg} ${
                  isSelected ? "ring-2 ring-sky-400 shadow-lg shadow-sky-950/60" : "hover:brightness-125"
                }`}
              >
                <div className="flex min-w-0 items-center gap-2.5">
                  <NodeIcon kind={node.kind} />
                  <div className="min-w-0">
                    <div className="truncate text-xs font-semibold text-white">{node.label}</div>
                    <div className="truncate font-mono text-[10px] text-slate-400">{node.sublabel}</div>
                  </div>
                </div>
                {node.badge && (
                  <span className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-medium ${st.badge}`}>
                    {node.badge}
                  </span>
                )}
              </button>
            );
          })}
        </div>
      </div>

      {/* Selected Node Inspector */}
      {selectedNode && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2.5">
              <NodeIcon kind={selectedNode.kind} />
              <div>
                <div className="flex items-center gap-2">
                  <h3 className="text-sm font-bold text-white">{selectedNode.label}</h3>
                  <span className={`rounded px-2 py-0.5 text-[10px] font-medium ${KIND_STYLES[selectedNode.kind].badge}`}>
                    {KIND_STYLES[selectedNode.kind].title}
                  </span>
                </div>
                <p className="font-mono text-[11px] text-slate-400">{selectedNode.sublabel}</p>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {selectedNode.refRepo && (
                <button
                  onClick={() => onOpenRepo(selectedNode.refRepo!.id)}
                  className="rounded-lg border border-slate-700 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800"
                >
                  Open Repository
                </button>
              )}
              {selectedNode.refAsset && (
                <>
                  <button
                    onClick={() => onOpenAsset(selectedNode.refAsset!)}
                    className="rounded-lg border border-slate-700 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800"
                  >
                    Inspect Definition
                  </button>
                  {(selectedNode.refAsset.kind === "skill" || selectedNode.refAsset.kind === "subagent") && (
                    <button
                      onClick={() => onAttachAsset(selectedNode.refAsset!)}
                      className="flex items-center gap-1 rounded-lg border border-sky-600/60 bg-sky-500/10 px-3 py-1.5 text-xs font-medium text-sky-200 hover:bg-sky-500/20"
                    >
                      <Link2 className="h-3.5 w-3.5" /> Attach to Repos
                    </button>
                  )}
                  {selectedNode.refAsset.kind !== "instruction" && (
                    <button
                      onClick={() => onRunAsset(selectedNode.refAsset!)}
                      className="flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500"
                    >
                      <Play className="h-3.5 w-3.5" /> Run...
                    </button>
                  )}
                </>
              )}
            </div>
          </div>

          <div className="mt-3 border-t border-slate-800 pt-3">
            <div className="mb-2 text-xs font-semibold text-slate-300">
              Connections ({selectedConnections.length})
            </div>
            <div className="flex flex-wrap gap-2">
              {selectedConnections.map(({ edge, direction, other }) => (
                <button
                  key={edge.id}
                  onClick={() => other && setSelectedId(other.id)}
                  className="flex items-center gap-1.5 rounded-lg border border-slate-800 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 hover:border-sky-500/50"
                >
                  <span className="text-slate-500">{direction}</span>
                  <span className="text-[11px] text-sky-300">{edge.label}</span>
                  <span className="font-semibold text-white">{other?.label}</span>
                </button>
              ))}
              {selectedConnections.length === 0 && (
                <span className="text-xs text-slate-500">No active connections under the current filter.</span>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
