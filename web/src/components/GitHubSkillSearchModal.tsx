import { useRef, useState } from "react";
import {
  AlertCircle,
  Bot,
  CheckCircle2,
  ExternalLink,
  FileText,
  FolderGit2,
  Plus,
  Search,
  Shield,
  Sparkles,
  Star,
  X,
} from "lucide-react";
import { api } from "../api";
import type {
  AssetInfo,
  GitHubDiscoveredAsset,
  GitHubRepoPreviewResponse,
  GitHubRepoSearchItem,
} from "../types";

interface Props {
  onClose: () => void;
  onImported: (asset: AssetInfo | null) => void;
}

const QUICK_TOPICS = [
  "agent-skills",
  "claude-skills",
  "playwright",
  "fastapi",
  "security",
  "mcp",
];

export function GitHubSkillSearchModal({ onClose, onImported }: Props) {
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState<"smart" | "skills" | "all">("smart");
  const [sort, setSort] = useState<"relevance" | "stars" | "updated">("relevance");
  const [searching, setSearching] = useState(false);
  const [hasSearched, setHasSearched] = useState(false);
  const [results, setResults] = useState<GitHubRepoSearchItem[]>([]);
  const [totalCount, setTotalCount] = useState(0);
  const [effectiveQuery, setEffectiveQuery] = useState("");

  const [selectedRepoName, setSelectedRepoName] = useState<string | null>(null);
  const [loadingPreview, setLoadingPreview] = useState(false);
  const [preview, setPreview] = useState<GitHubRepoPreviewResponse | null>(null);
  const [detailTab, setDetailTab] = useState<"readme" | "draft">("readme");

  const [sourceMode, setSourceMode] = useState<"native" | "synthesize">("synthesize");
  const [selectedNative, setSelectedNative] = useState<GitHubDiscoveredAsset | null>(null);
  const [nativeFileContent, setNativeFileContent] = useState<string>("");
  const [targetKind, setTargetKind] = useState<"skill" | "subagent" | "clone">("skill");
  const [wrapperKind, setWrapperKind] = useState<"auto" | "skill" | "mcp">("auto");
  const [customName, setCustomName] = useState("");
  const [customDescription, setCustomDescription] = useState("");
  const [customMarkdown, setCustomMarkdown] = useState<string | null>(null);
  const [overwrite, setOverwrite] = useState(false);
  const [allowRisky, setAllowRisky] = useState(false);
  const [pinForAllGoals, setPinForAllGoals] = useState(false);

  const [importing, setImporting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const searchSeqRef = useRef(0);
  const previewSeqRef = useRef(0);

  const runSearch = async (
    overrideQuery?: string,
    overrideMode?: "smart" | "skills" | "all",
    overrideSort?: "relevance" | "stars" | "updated"
  ) => {
    const qVal = overrideQuery !== undefined ? overrideQuery : query;
    const mVal = overrideMode || mode;
    const sVal = overrideSort || sort;
    const seq = ++searchSeqRef.current;
    setSearching(true);
    setError(null);
    try {
      const res = await api.searchGitHubSkills({
        q: qVal.trim(),
        mode: mVal,
        sort: sVal,
        limit: 15,
      });
      if (seq !== searchSeqRef.current) return;
      setResults(res.items);
      setTotalCount(res.total_count);
      setEffectiveQuery(res.effective_query || "");
      setHasSearched(true);
    } catch (e) {
      if (seq !== searchSeqRef.current) return;
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      if (seq === searchSeqRef.current) {
        setSearching(false);
      }
    }
  };

  const loadNativeAssetPreview = async (repoFullName: string, asset: GitHubDiscoveredAsset) => {
    setSelectedNative(asset);
    setSourceMode("native");
    setTargetKind(asset.kind);
    setCustomName("");
    setCustomDescription("");
    setCustomMarkdown(null);
    try {
      const fileRes = await api.fetchGitHubRepoFile(repoFullName, asset.path);
      setNativeFileContent(fileRes.content);
    } catch {
      setNativeFileContent("");
    }
  };

  const handleSelectRepo = async (item: GitHubRepoSearchItem) => {
    const seq = ++previewSeqRef.current;
    setSelectedRepoName(item.full_name);
    setLoadingPreview(true);
    setError(null);
    setPreview(null);
    setDetailTab("readme");
    setCustomMarkdown(null);
    setOverwrite(false);
    setAllowRisky(false);
    try {
      const prev = await api.previewGitHubSkillRepo(item.full_name);
      if (seq !== previewSeqRef.current) return;
      setPreview(prev);
      setWrapperKind(prev.repo.recommended_wrapper || "auto");
      if (prev.discovered_assets.length > 0) {
        const first = prev.discovered_assets[0];
        await loadNativeAssetPreview(item.full_name, first);
      } else {
        setSelectedNative(null);
        setNativeFileContent("");
        setSourceMode("synthesize");
        setTargetKind("skill");
        setCustomName(prev.repo.name);
        setCustomDescription(prev.repo.short_summary);
      }
    } catch (e) {
      if (seq !== previewSeqRef.current) return;
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      if (seq === previewSeqRef.current) {
        setLoadingPreview(false);
      }
    }
  };

  const switchToSynthesize = (kind: "skill" | "subagent") => {
    setSourceMode("synthesize");
    setSelectedNative(null);
    setTargetKind(kind);
    setCustomMarkdown(null);
    if (preview) {
      if (!customName.trim()) setCustomName(preview.repo.name);
      if (!customDescription.trim()) setCustomDescription(preview.repo.short_summary);
    }
  };

  const activeDraftMarkdown = (() => {
    if (customMarkdown !== null) return customMarkdown;
    if (sourceMode === "native") return nativeFileContent;
    if (!preview) return "";
    return targetKind === "subagent"
      ? preview.synthesized_subagent_md
      : preview.synthesized_skill_md;
  })();

  const handleImport = async () => {
    if (!preview) return;
    setImporting(true);
    setError(null);
    try {
      if (targetKind === "clone") {
        const res = await api.cloneGitHubRepoAndBuild({
          repo: preview.repo.full_name,
          wrapper_kind: wrapperKind,
          name: customName.trim() || null,
          description: customDescription.trim() || null,
          overwrite,
          allow_risky: allowRisky,
          pin_for_all_goals: pinForAllGoals,
        });
        onImported(res.asset);
      } else {
        const res = await api.importGitHubSkillOrAgent({
          repo: preview.repo.full_name,
          kind: targetKind,
          source_mode: sourceMode,
          source_path: sourceMode === "native" ? selectedNative?.path || null : null,
          supporting_files:
            sourceMode === "native" && selectedNative ? selectedNative.supporting_files : null,
          name: customName.trim() || null,
          description: customDescription.trim() || null,
          content_md: customMarkdown !== null ? customMarkdown : null,
          overwrite,
          allow_risky: allowRisky,
          pin_for_all_goals: pinForAllGoals,
        });
        onImported(res.asset);
      }
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg);
    } finally {
      setImporting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm">
      <div className="flex max-h-[92vh] w-full max-w-6xl flex-col overflow-hidden rounded-2xl border border-slate-800 bg-slate-900 shadow-2xl">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
          <div className="flex items-center gap-2.5">
            <FolderGit2 className="h-5 w-5 text-sky-400" />
            <div>
              <h2 className="text-base font-semibold text-white">
                Search GitHub for Skills &amp; Agent Repos
              </h2>
              <p className="text-xs text-slate-400">
                Discover skill repositories, review summaries &amp; READMEs, and add ready-to-use Skills or Subagents to your Library
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Search Controls */}
        <div className="border-b border-slate-800 bg-slate-950/60 px-5 py-3.5 space-y-2.5">
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void runSearch();
            }}
            className="flex flex-wrap items-center gap-2"
          >
            <div className="relative min-w-[240px] flex-1">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
              <input
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search GitHub skill repos (e.g. playwright, fastapi, mcp, security, or owner/repo)..."
                className="w-full rounded-lg border border-slate-700 bg-slate-950 py-2 pl-9 pr-3 text-xs text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
              />
            </div>

            <div className="flex items-center rounded-lg border border-slate-800 bg-slate-900 p-0.5 text-xs">
              <button
                type="button"
                onClick={() => {
                  setMode("smart");
                  if (hasSearched) void runSearch(undefined, "smart", undefined);
                }}
                className={`rounded-md px-2.5 py-1.5 font-medium transition ${
                  mode === "smart"
                    ? "bg-sky-500/20 text-sky-200"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                Smart Discovery
              </button>
              <button
                type="button"
                onClick={() => {
                  setMode("skills");
                  if (hasSearched) void runSearch(undefined, "skills", undefined);
                }}
                className={`rounded-md px-2.5 py-1.5 font-medium transition ${
                  mode === "skills"
                    ? "bg-sky-500/20 text-sky-200"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                Skill &amp; Agent Repos
              </button>
              <button
                type="button"
                onClick={() => {
                  setMode("all");
                  if (hasSearched) void runSearch(undefined, "all", undefined);
                }}
                className={`rounded-md px-2.5 py-1.5 font-medium transition ${
                  mode === "all"
                    ? "bg-sky-500/20 text-sky-200"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                All GitHub Repos
              </button>
            </div>

            <select
              value={sort}
              onChange={(e) => {
                const next = e.target.value as "relevance" | "stars" | "updated";
                setSort(next);
                if (hasSearched) void runSearch(undefined, undefined, next);
              }}
              className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs text-slate-200"
            >
              <option value="relevance">Sort: Best Match</option>
              <option value="stars">Sort: Most Stars</option>
              <option value="updated">Sort: Recently Updated</option>
            </select>

            <button
              type="submit"
              disabled={searching}
              className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-4 py-2 text-xs font-semibold text-white hover:bg-sky-500 disabled:opacity-50"
            >
              <Search className="h-3.5 w-3.5" />
              {searching ? "Searching..." : "Search GitHub"}
            </button>
          </form>

          <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
            <span className="text-slate-500">Quick topics:</span>
            {QUICK_TOPICS.map((topic) => (
              <button
                key={topic}
                type="button"
                onClick={() => {
                  setQuery(topic);
                  void runSearch(topic);
                }}
                className="rounded-md border border-slate-800 bg-slate-900 px-2 py-0.5 font-mono text-[10px] text-slate-300 hover:border-sky-500/50 hover:text-sky-200"
              >
                {topic}
              </button>
            ))}
          </div>

          {error && (
            <div className="flex items-start gap-2 rounded-lg border border-rose-700/60 bg-rose-950/50 px-3 py-2 text-xs text-rose-200">
              <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <span>{error}</span>
            </div>
          )}
        </div>

        {/* Split Results + Preview Body */}
        <div className="grid min-h-0 flex-1 grid-cols-1 divide-y divide-slate-800 overflow-hidden lg:grid-cols-12 lg:divide-x lg:divide-y-0">
          {/* Left Column: Search Results */}
          <div className="overflow-y-auto p-4 space-y-2.5 lg:col-span-5">
            {hasSearched && (
              <div className="flex flex-wrap items-center justify-between gap-1 text-[11px] text-slate-400 px-1">
                <span>
                  Showing {results.length} of {totalCount.toLocaleString()} repositories
                </span>
                {effectiveQuery && (
                  <span className="font-mono text-[10px] text-slate-500">
                    q: {effectiveQuery}
                  </span>
                )}
              </div>
            )}

            {!hasSearched && !searching && (
              <div className="rounded-xl border border-slate-800 bg-slate-950/50 p-6 text-center space-y-2">
                <Sparkles className="mx-auto h-6 w-6 text-sky-400" />
                <div className="text-xs font-medium text-slate-200">
                  Search GitHub for SKILL.md Packs, Subagents, or Any Tool Repo
                </div>
                <p className="text-[11px] text-slate-400">
                  Enter keywords above, paste an <code className="font-mono text-sky-300">owner/repo</code>, or click a quick topic to inspect summaries &amp; READMEs.
                </p>
              </div>
            )}

            {hasSearched && !searching && results.length === 0 && (
              <div className="rounded-xl border border-slate-800 bg-slate-950/50 p-6 text-center text-xs text-slate-400">
                No GitHub repositories matched your query.
              </div>
            )}

            {results.map((item) => {
              const active = selectedRepoName === item.full_name;
              return (
                <button
                  key={item.full_name}
                  type="button"
                  onClick={() => void handleSelectRepo(item)}
                  className={`w-full rounded-xl border p-3.5 text-left transition ${
                    active
                      ? "border-sky-500 bg-sky-500/10"
                      : "border-slate-800 bg-slate-950/50 hover:border-slate-700"
                  }`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <span className="font-mono text-xs font-semibold text-white break-all">
                      {item.full_name}
                    </span>
                    <span className="inline-flex shrink-0 items-center gap-1 rounded bg-slate-800 px-1.5 py-0.5 text-[10px] font-medium text-amber-300">
                      <Star className="h-3 w-3" />
                      {item.stargazers_count.toLocaleString()}
                    </span>
                  </div>
                  <p className="mt-1.5 line-clamp-2 text-[11px] text-slate-300">
                    {item.short_summary}
                  </p>
                  <div className="mt-2 flex flex-wrap items-center gap-1.5">
                    {item.already_cloned && (
                      <span className="rounded bg-emerald-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-300">
                        Already Cloned
                      </span>
                    )}
                    {item.recommended_wrapper === "mcp" && (
                      <span className="rounded bg-violet-500/20 px-1.5 py-0.5 text-[10px] font-medium text-violet-200">
                        MCP Ready
                      </span>
                    )}
                    {item.language && (
                      <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">
                        {item.language}
                      </span>
                    )}
                    {item.license_spdx && (
                      <span className="rounded bg-slate-800/80 px-1.5 py-0.5 text-[10px] text-slate-400">
                        {item.license_spdx}
                      </span>
                    )}
                    {item.skill_signals.slice(0, 2).map((sig) => (
                      <span
                        key={sig}
                        className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-amber-300"
                      >
                        {sig}
                      </span>
                    ))}
                    {item.topics.slice(0, 3).map((t) => (
                      <span
                        key={t}
                        className="rounded border border-sky-500/25 bg-sky-500/10 px-1.5 py-0.5 font-mono text-[10px] text-sky-200"
                      >
                        {t}
                      </span>
                    ))}
                  </div>
                </button>
              );
            })}
          </div>

          {/* Right Column: Selected Repo Summary, README & Add Skill/Agent Panel */}
          <div className="overflow-y-auto p-5 lg:col-span-7">
            {loadingPreview && (
              <div className="flex h-full items-center justify-center py-16 text-xs text-slate-400">
                Loading repository summary, README &amp; skill tree...
              </div>
            )}

            {!loadingPreview && !preview && (
              <div className="flex h-full flex-col items-center justify-center py-16 text-center text-xs text-slate-500">
                <FileText className="mb-2 h-7 w-7 text-slate-600" />
                <p>Select a repository on the left to inspect its summary, README, and discovered skills.</p>
              </div>
            )}

            {!loadingPreview && preview && (
              <div className="space-y-4">
                {/* Repo Summary Header */}
                <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-4 space-y-2.5">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <h3 className="font-mono text-sm font-bold text-white">
                          {preview.repo.full_name}
                        </h3>
                        <a
                          href={preview.repo.html_url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 rounded border border-slate-700 px-2 py-0.5 text-[10px] text-sky-300 hover:bg-slate-800"
                        >
                          GitHub <ExternalLink className="h-2.5 w-2.5" />
                        </a>
                      </div>
                      <p className="mt-1 text-xs text-slate-200">
                        {preview.repo.short_summary}
                      </p>
                    </div>
                    <div
                      className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-[11px] font-semibold ${
                        preview.security.trust_score >= 85
                          ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
                          : "border-amber-500/40 bg-amber-500/10 text-amber-300"
                      }`}
                    >
                      <Shield className="h-3.5 w-3.5" />
                      Trust {preview.security.trust_score}/100
                    </div>
                  </div>

                  {preview.security.findings.length > 0 && (
                    <div className="rounded-lg border border-amber-700/50 bg-amber-950/30 p-2.5 text-[11px] text-amber-200 space-y-1">
                      <div className="font-semibold">
                        Static Zero-Trust Findings ({preview.security.findings.length}):
                      </div>
                      {preview.security.findings.slice(0, 3).map((f, idx) => (
                        <div key={`${f.rule_id}-${idx}`} className="font-mono text-[10px]">
                          [{f.severity.toUpperCase()}] {f.file_path}:{f.start_line} — {f.message}
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                {/* Discovered Native Skills/Subagents OR Synthesize Selector */}
                <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-4 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-white">
                      Configure Skill or Agent to Add
                    </span>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => {
                          setTargetKind("skill");
                          if (sourceMode === "native" && selectedNative?.kind !== "skill") {
                            switchToSynthesize("skill");
                          } else {
                            setCustomMarkdown(null);
                          }
                        }}
                        className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium transition ${
                          targetKind === "skill"
                            ? "border-amber-500/50 bg-amber-500/15 text-amber-200"
                            : "border-slate-700 bg-slate-900 text-slate-400 hover:text-slate-200"
                        }`}
                      >
                        <Sparkles className="h-3.5 w-3.5" /> Add as Skill
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setTargetKind("subagent");
                          if (sourceMode === "native" && selectedNative?.kind !== "subagent") {
                            switchToSynthesize("subagent");
                          } else {
                            setCustomMarkdown(null);
                          }
                        }}
                        className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium transition ${
                          targetKind === "subagent"
                            ? "border-violet-500/50 bg-violet-500/15 text-violet-200"
                            : "border-slate-700 bg-slate-900 text-slate-400 hover:text-slate-200"
                        }`}
                      >
                        <Bot className="h-3.5 w-3.5" /> Add as Subagent
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setTargetKind("clone");
                          if (!customName.trim() && preview) setCustomName(preview.repo.name);
                          if (!customDescription.trim() && preview) setCustomDescription(preview.repo.short_summary);
                        }}
                        className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium transition ${
                          targetKind === "clone"
                            ? "border-emerald-500/60 bg-emerald-500/15 text-emerald-200"
                            : "border-slate-700 bg-slate-900 text-slate-400 hover:text-slate-200"
                        }`}
                      >
                        <FolderGit2 className="h-3.5 w-3.5" /> Clone &amp; Build Skill/MCP
                      </button>
                    </div>
                  </div>

                  {targetKind === "clone" && (
                    <div className="space-y-2 rounded-lg border border-emerald-700/40 bg-emerald-950/20 p-3 text-xs">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="text-emerald-200 font-medium">
                          {preview.repo.already_cloned
                            ? "Repository is already cloned locally — build or refresh its Skill / MCP Agent wrapper"
                            : "Hardened shallow clone into Agent Hub's managed repos folder + Zero-Trust scan"}
                        </div>
                        <select
                          value={wrapperKind}
                          onChange={(e) => setWrapperKind(e.target.value as "auto" | "skill" | "mcp")}
                          className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-200"
                        >
                          <option value="auto">Wrapper: Auto-detect Skill or MCP</option>
                          <option value="skill">Wrapper: Grounded Skill (SKILL.md)</option>
                          <option value="mcp">Wrapper: MCP Agent + Companion Skill</option>
                        </select>
                      </div>
                      {preview.target_clone_path && (
                        <div className="font-mono text-[10px] text-slate-300">
                          Local clone path: <span className="text-sky-300">{preview.target_clone_path}</span> (usable read-only from any target repo)
                        </div>
                      )}
                    </div>
                  )}

                  {targetKind !== "clone" && preview.discovered_assets.length > 0 && (
                    <div className="space-y-1.5">
                      <div className="text-[11px] font-medium text-slate-400">
                        Discovered Native Files in Repository ({preview.discovered_assets.length}):
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        {preview.discovered_assets.map((da) => {
                          const isSel =
                            sourceMode === "native" && selectedNative?.path === da.path;
                          return (
                            <button
                              key={da.path}
                              type="button"
                              onClick={() => void loadNativeAssetPreview(preview.repo.full_name, da)}
                              className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 font-mono text-[11px] transition ${
                                isSel
                                  ? "border-emerald-500/60 bg-emerald-500/15 text-emerald-200"
                                  : "border-slate-800 bg-slate-900 text-slate-300 hover:border-slate-700"
                              }`}
                            >
                              {isSel && <CheckCircle2 className="h-3 w-3 text-emerald-400" />}
                              <span>{da.path}</span>
                              {da.supporting_files.length > 0 && (
                                <span className="rounded bg-slate-800 px-1 py-0.5 text-[9px] text-slate-300">
                                  +{da.supporting_files.length} files
                                </span>
                              )}
                            </button>
                          );
                        })}
                        <button
                          type="button"
                          onClick={() => switchToSynthesize(targetKind === "subagent" ? "subagent" : "skill")}
                          className={`rounded-lg border px-2.5 py-1 text-[11px] font-medium transition ${
                            sourceMode === "synthesize"
                              ? "border-sky-500/60 bg-sky-500/15 text-sky-200"
                              : "border-slate-800 bg-slate-900 text-slate-400 hover:text-slate-200"
                          }`}
                        >
                          Synthesize from README
                        </button>
                      </div>
                    </div>
                  )}

                  <div className="grid gap-2.5 sm:grid-cols-2">
                    <div>
                      <label className="mb-1 block text-[11px] font-medium text-slate-400">
                        {sourceMode === "native" ? "Name Override (optional)" : "Name"}
                      </label>
                      <input
                        type="text"
                        value={customName}
                        onChange={(e) => setCustomName(e.target.value)}
                        placeholder={
                          sourceMode === "native" && selectedNative
                            ? `${selectedNative.suggested_name} (uses frontmatter name)`
                            : preview.repo.name
                        }
                        className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white placeholder-slate-500"
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-[11px] font-medium text-slate-400">
                        {sourceMode === "native" ? "Description Override (optional)" : "Short Summary"}
                      </label>
                      <input
                        type="text"
                        value={customDescription}
                        onChange={(e) => setCustomDescription(e.target.value)}
                        placeholder={preview.repo.short_summary}
                        className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white placeholder-slate-500"
                      />
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                    <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-400">
                      <label className="inline-flex items-center gap-1.5 cursor-pointer">
                        <input
                          type="checkbox"
                          checked={overwrite}
                          onChange={(e) => setOverwrite(e.target.checked)}
                        />
                        <span>Overwrite if exists</span>
                      </label>
                      {preview.security.findings.some((f) => f.severity === "critical") && (
                        <label className="inline-flex items-center gap-1.5 cursor-pointer text-rose-300">
                          <input
                            type="checkbox"
                            checked={allowRisky}
                            onChange={(e) => setAllowRisky(e.target.checked)}
                          />
                          <span>Allow despite critical findings</span>
                        </label>
                      )}
                      <label className="inline-flex items-center gap-1.5 text-[11px] font-medium text-violet-300">
                        <input
                          type="checkbox"
                          checked={pinForAllGoals}
                          onChange={(e) => setPinForAllGoals(e.target.checked)}
                          className="rounded border-violet-500/60 bg-slate-950"
                        />
                        Pin as default methodology for all Goals
                      </label>
                    </div>
                    <button
                      type="button"
                      disabled={importing}
                      onClick={() => void handleImport()}
                      className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
                    >
                      <Plus className="h-3.5 w-3.5" />
                      {importing
                        ? targetKind === "clone"
                          ? "Cloning & Building..."
                          : "Adding to Library..."
                        : targetKind === "clone"
                        ? "Clone Repo & Build Capability"
                        : targetKind === "subagent"
                        ? "Add Subagent to Library"
                        : "Add Skill to Library"}
                    </button>
                  </div>
                </div>

                {/* README & Markdown Preview Tabs */}
                <div className="space-y-2">
                  <div className="flex items-center gap-1 rounded-lg border border-slate-800 bg-slate-950 p-0.5 text-xs w-fit">
                    <button
                      type="button"
                      onClick={() => setDetailTab("readme")}
                      className={`rounded-md px-3 py-1 font-medium transition ${
                        detailTab === "readme"
                          ? "bg-sky-500/20 text-sky-200"
                          : "text-slate-400 hover:text-slate-200"
                      }`}
                    >
                      Repository README
                    </button>
                    <button
                      type="button"
                      onClick={() => setDetailTab("draft")}
                      className={`rounded-md px-3 py-1 font-medium transition ${
                        detailTab === "draft"
                          ? "bg-sky-500/20 text-sky-200"
                          : "text-slate-400 hover:text-slate-200"
                      }`}
                    >
                      {targetKind === "subagent" ? "Subagent Markdown" : "SKILL.md Preview"}
                    </button>
                  </div>

                  {detailTab === "readme" ? (
                    <pre className="max-h-80 overflow-y-auto whitespace-pre-wrap rounded-xl border border-slate-800 bg-slate-950/90 p-4 font-mono text-[11px] leading-relaxed text-slate-300">
                      {preview.readme || "(No README.md found in repository)"}
                    </pre>
                  ) : (
                    <textarea
                      value={activeDraftMarkdown}
                      onChange={(e) => setCustomMarkdown(e.target.value)}
                      rows={14}
                      className="w-full rounded-xl border border-slate-700 bg-slate-950 p-3.5 font-mono text-[11px] leading-relaxed text-slate-200 focus:border-sky-500 focus:outline-none"
                    />
                  )}
                </div>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
