import { useCallback, useEffect, useState } from "react";
import {
  X,
  FolderPlus,
  FolderOpen,
  FolderGit2,
  Trash2,
  Check,
  ChevronRight,
  CornerLeftUp,
  Sparkles,
  Plus,
  AlertTriangle,
} from "lucide-react";
import { api } from "../api";
import type { DirectoryBrowseResponse, WorkspaceConfigInfo } from "../types";

interface Props {
  isFirstTime?: boolean;
  initialRoots?: string[];
  onClose: () => void;
  onSaved: (scan: { repos: number; assets: number }) => void;
}

export function WorkspaceSetupModal({
  isFirstTime = false,
  initialRoots = [],
  onClose,
  onSaved,
}: Props) {
  const [config, setConfig] = useState<WorkspaceConfigInfo | null>(null);
  const [roots, setRoots] = useState<string[]>(initialRoots);
  const [includeGlobal, setIncludeGlobal] = useState<boolean>(true);
  const [manualPath, setManualPath] = useState<string>("");
  const [showBrowser, setShowBrowser] = useState<boolean>(false);
  const [browseData, setBrowseData] = useState<DirectoryBrowseResponse | null>(null);
  const [browseLoading, setBrowseLoading] = useState<boolean>(false);
  const [browseError, setBrowseError] = useState<string | null>(null);
  const [saving, setSaving] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void (async () => {
      try {
        const info = await api.workspaceConfig();
        setConfig(info);
        setRoots((prev) => Array.from(new Set([...info.roots, ...prev])));
        setIncludeGlobal(info.include_global_dirs);
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    })();
  }, []);

  const loadDirectory = useCallback(async (dirPath?: string) => {
    setBrowseLoading(true);
    setBrowseError(null);
    try {
      const res = await api.browseDirectories(dirPath);
      setBrowseData(res);
    } catch (e) {
      setBrowseError(e instanceof Error ? e.message : String(e));
    } finally {
      setBrowseLoading(false);
    }
  }, []);

  const openBrowser = () => {
    setShowBrowser((prev) => {
      const next = !prev;
      if (next && !browseData) {
        void loadDirectory(roots[0] || undefined);
      }
      return next;
    });
  };

  const addRoot = (candidate: string) => {
    const clean = candidate.trim();
    if (!clean) return;
    setError(null);
    setRoots((prev) => (prev.includes(clean) ? prev : [...prev, clean]));
  };

  const handleAddManual = () => {
    if (!manualPath.trim()) return;
    addRoot(manualPath);
    setManualPath("");
  };

  const removeRoot = (target: string) => {
    setRoots((prev) => prev.filter((r) => r !== target));
  };

  const handleSave = async () => {
    if (roots.length === 0) {
      setError("Add at least one local folder to monitor.");
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const res = await api.updateWorkspaceRoots({
        roots,
        include_global_dirs: includeGlobal,
        complete_onboarding: true,
      });
      onSaved(res.scan);
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  };

  const handleSkip = async () => {
    try {
      if (isFirstTime) {
        await api.dismissOnboarding();
      }
    } catch {
      // ignore
    }
    onClose();
  };

  const detailByPath = new Map((config?.root_details || []).map((d) => [d.path, d]));
  const availableSuggestions = (config?.suggested_dirs || []).filter((d) => !roots.includes(d));

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4">
      <div className="w-full max-w-2xl rounded-xl border border-slate-800 bg-slate-900 shadow-2xl">
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-sky-500/15 text-sky-400">
              {isFirstTime ? <Sparkles className="h-4 w-4" /> : <FolderPlus className="h-4 w-4" />}
            </div>
            <div>
              <h2 className="text-base font-semibold text-white">
                {isFirstTime ? "Welcome to Agent Hub — Choose Folders to Monitor" : "Manage Monitored Folders"}
              </h2>
              <p className="text-xs text-slate-400">
                Add one or more local workspace folders. Agent Hub discovers Git repos, SKILL.md skills, subagents, AGENTS.md, and CLI engines automatically.
              </p>
            </div>
          </div>
          <button onClick={() => void handleSkip()} className="text-slate-400 hover:text-white">
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="max-h-[75vh] space-y-4 overflow-y-auto p-5">
          {/* Quick 3-step onboarding tips */}
          <div className="grid grid-cols-1 gap-2 rounded-lg border border-sky-800/40 bg-sky-950/20 p-3 text-[11px] text-sky-100 sm:grid-cols-3">
            <div>
              <div className="font-semibold text-sky-300">1. Add multiple folders</div>
              <p className="mt-0.5 text-slate-300">
                Monitor as many workspace roots as you like (e.g. work repos, personal projects, skill packs).
              </p>
            </div>
            <div>
              <div className="font-semibold text-sky-300">2. Auto-discover assets</div>
              <p className="mt-0.5 text-slate-300">
                Each folder is scanned for Git repos, skills, subagents, instructions, and Python/Node CLI engines.
              </p>
            </div>
            <div>
              <div className="font-semibold text-sky-300">3. Saved locally</div>
              <p className="mt-0.5 text-slate-300">
                Persisted to <code className="font-mono text-sky-300">config.yaml</code> and rescanned live immediately.
              </p>
            </div>
          </div>

          {/* Currently monitored folders list */}
          <div>
            <div className="mb-1.5 flex items-center justify-between">
              <label className="text-xs font-semibold text-slate-200">
                Monitored Folders ({roots.length})
              </label>
              {config?.config_path && (
                <span className="truncate font-mono text-[10px] text-slate-500">
                  Saved in {config.config_path}
                </span>
              )}
            </div>
            <div className="space-y-1.5">
              {roots.map((r) => {
                const det = detailByPath.get(r);
                const missing = det ? !det.exists : false;
                return (
                  <div
                    key={r}
                    className={`flex items-center justify-between gap-2 rounded-lg border px-3 py-2 text-xs ${
                      missing
                        ? "border-rose-500/40 bg-rose-950/20 text-rose-200"
                        : "border-slate-800 bg-slate-950 text-slate-200"
                    }`}
                  >
                    <div className="flex min-w-0 flex-1 items-center gap-2">
                      {missing ? (
                        <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-rose-400" />
                      ) : (
                        <FolderOpen className="h-3.5 w-3.5 shrink-0 text-sky-400" />
                      )}
                      <span className="truncate font-mono" title={r}>
                        {r}
                      </span>
                    </div>
                    <div className="flex shrink-0 items-center gap-2">
                      {det && det.exists && (
                        <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                          {det.repo_count} repo{det.repo_count === 1 ? "" : "s"}
                        </span>
                      )}
                      {missing && (
                        <span className="rounded bg-rose-500/20 px-1.5 py-0.5 text-[10px] text-rose-300">
                          not found
                        </span>
                      )}
                      <button
                        type="button"
                        onClick={() => removeRoot(r)}
                        className="rounded p-1 text-slate-400 hover:bg-rose-950 hover:text-rose-300"
                        title={`Stop monitoring ${r}`}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                );
              })}
              {roots.length === 0 && (
                <div className="rounded-lg border border-dashed border-slate-700 bg-slate-950/50 p-4 text-center text-xs text-slate-400">
                  No folders added yet. Paste a folder path below, click a suggested directory, or browse your machine.
                </div>
              )}
            </div>
          </div>

          {/* Add folder via path input or local folder browser */}
          <div className="space-y-2">
            <label className="block text-xs font-semibold text-slate-200">
              Add Another Folder to Monitor
            </label>
            <div className="flex flex-wrap gap-2">
              <input
                value={manualPath}
                onChange={(e) => setManualPath(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    handleAddManual();
                  }
                }}
                placeholder="/path/to/your/projects or ~/work"
                className="min-w-0 flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-white placeholder:text-slate-500 focus:border-sky-500 focus:outline-none"
              />
              <button
                type="button"
                onClick={handleAddManual}
                disabled={!manualPath.trim()}
                className="flex items-center gap-1 rounded-lg bg-sky-600 px-3 py-2 text-xs font-semibold text-white hover:bg-sky-500 disabled:opacity-40"
              >
                <Plus className="h-3.5 w-3.5" /> Add Folder
              </button>
              <button
                type="button"
                onClick={openBrowser}
                className="flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs font-medium text-slate-200 hover:bg-slate-800"
              >
                <FolderOpen className="h-3.5 w-3.5 text-amber-400" />
                {showBrowser ? "Hide Browser" : "Browse..."}
              </button>
            </div>

            {/* 1-click suggested folders */}
            {availableSuggestions.length > 0 && (
              <div className="pt-1">
                <div className="mb-1 text-[11px] text-slate-400">Detected local folders (click to add):</div>
                <div className="flex flex-wrap gap-1.5">
                  {availableSuggestions.map((dir) => (
                    <button
                      key={dir}
                      type="button"
                      onClick={() => addRoot(dir)}
                      className="flex items-center gap-1 rounded-md border border-slate-700 bg-slate-950 px-2 py-1 font-mono text-[11px] text-slate-300 hover:border-sky-500/60 hover:text-sky-200"
                    >
                      <Plus className="h-3 w-3 text-sky-400" />
                      {dir}
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>

          {/* Built-in local directory browser */}
          {showBrowser && (
            <div className="rounded-lg border border-slate-800 bg-slate-950 p-3 text-xs">
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-2">
                <div className="flex min-w-0 flex-1 items-center gap-2">
                  {browseData?.parent_path && (
                    <button
                      type="button"
                      onClick={() => void loadDirectory(browseData.parent_path!)}
                      className="rounded border border-slate-700 p-1 text-slate-300 hover:bg-slate-800"
                      title="Go up one folder"
                    >
                      <CornerLeftUp className="h-3.5 w-3.5" />
                    </button>
                  )}
                  <span className="truncate font-mono text-[11px] text-slate-300">
                    {browseData?.current_path || "Loading..."}
                  </span>
                </div>
                {browseData?.current_path && (
                  <button
                    type="button"
                    onClick={() => addRoot(browseData.current_path)}
                    disabled={roots.includes(browseData.current_path)}
                    className="flex shrink-0 items-center gap-1 rounded-md bg-emerald-600/90 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-emerald-500 disabled:opacity-40"
                  >
                    {roots.includes(browseData.current_path) ? (
                      <>
                        <Check className="h-3 w-3" /> Added
                      </>
                    ) : (
                      <>
                        <Plus className="h-3 w-3" /> Monitor This Folder
                      </>
                    )}
                  </button>
                )}
              </div>

              {browseError && (
                <div className="mb-2 rounded border border-rose-500/40 bg-rose-950/40 px-2.5 py-1.5 text-[11px] text-rose-200">
                  {browseError}
                </div>
              )}

              <div className="max-h-48 space-y-1 overflow-y-auto">
                {browseLoading ? (
                  <div className="py-4 text-center text-slate-500">Loading folders...</div>
                ) : browseData && browseData.entries.length > 0 ? (
                  browseData.entries.map((entry) => {
                    const isAdded = roots.includes(entry.path);
                    return (
                      <div
                        key={entry.path}
                        className="flex items-center justify-between gap-2 rounded px-2 py-1 hover:bg-slate-900"
                      >
                        <button
                          type="button"
                          onClick={() => void loadDirectory(entry.path)}
                          className="flex min-w-0 flex-1 items-center gap-2 text-left text-slate-200"
                        >
                          {entry.is_git ? (
                            <FolderGit2 className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
                          ) : (
                            <FolderOpen className="h-3.5 w-3.5 shrink-0 text-sky-400" />
                          )}
                          <span className="truncate font-mono text-[11px]">{entry.name}</span>
                          {entry.is_git && (
                            <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[9px] text-emerald-300">
                              git repo
                            </span>
                          )}
                          <ChevronRight className="ml-auto h-3 w-3 shrink-0 text-slate-600" />
                        </button>
                        <button
                          type="button"
                          onClick={() => addRoot(entry.path)}
                          disabled={isAdded}
                          className={`shrink-0 rounded px-2 py-0.5 text-[10px] font-medium ${
                            isAdded
                              ? "bg-emerald-500/15 text-emerald-300"
                              : "border border-slate-700 text-slate-300 hover:border-sky-500 hover:text-sky-200"
                          }`}
                        >
                          {isAdded ? "Added" : "+ Add"}
                        </button>
                      </div>
                    );
                  })
                ) : (
                  <div className="py-4 text-center text-slate-500">No visible subfolders here.</div>
                )}
              </div>
            </div>
          )}

          {/* Global agent dirs toggle */}
          <label className="flex items-start gap-2 rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2.5 text-xs text-slate-300 cursor-pointer">
            <input
              type="checkbox"
              className="mt-0.5"
              checked={includeGlobal}
              onChange={(e) => setIncludeGlobal(e.target.checked)}
            />
            <div>
              <div className="font-medium text-slate-200">
                Also monitor global agent directories
              </div>
              <div className="text-[11px] text-slate-400">
                Scans <code className="font-mono">~/.agents</code>, <code className="font-mono">~/.claude</code>, and{" "}
                <code className="font-mono">~/.gemini</code> for global skills and subagents.
              </div>
            </div>
          </label>

          {error && (
            <div className="rounded-lg border border-rose-800 bg-rose-950/50 px-3 py-2 text-xs text-rose-200">
              {error}
            </div>
          )}
        </div>

        <div className="flex items-center justify-between gap-2 border-t border-slate-800 px-5 py-3">
          <button
            type="button"
            onClick={() => void handleSkip()}
            className="rounded-lg border border-slate-700 px-3.5 py-1.5 text-xs font-medium text-slate-300 hover:bg-slate-800"
          >
            {isFirstTime ? "Skip for now" : "Cancel"}
          </button>
          <button
            type="button"
            onClick={() => void handleSave()}
            disabled={saving || roots.length === 0}
            className="flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
          >
            <Check className="h-3.5 w-3.5" />
            {saving ? "Saving & Scanning..." : "Save & Scan Folders"}
          </button>
        </div>
      </div>
    </div>
  );
}
