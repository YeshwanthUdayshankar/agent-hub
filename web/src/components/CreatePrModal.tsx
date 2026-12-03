import { useEffect, useState } from "react";
import { Check, Copy, ExternalLink, GitPullRequest, Loader2, Shield, X } from "lucide-react";
import { api } from "../api";
import type { CreatePrResponse } from "../types";

interface Props {
  target: { kind: "run"; runId: string } | { kind: "goal"; campaignId: string; repoId?: string };
  onClose: () => void;
}

export function CreatePrModal({ target, onClose }: Props) {
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [preview, setPreview] = useState<CreatePrResponse | null>(null);
  const [result, setResult] = useState<CreatePrResponse | null>(null);
  const [title, setTitle] = useState("");
  const [baseBranch, setBaseBranch] = useState("main");
  const [bodyMd, setBodyMd] = useState("");
  const [draft, setDraft] = useState(false);
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    const loadPreview = async () => {
      setLoading(true);
      setError(null);
      try {
        const res =
          target.kind === "run"
            ? await api.createRunPr(target.runId, { dry_run: true })
            : await api.createGoalPr(target.campaignId, { repo_id: target.repoId, dry_run: true });
        if (!active) return;
        setPreview(res);
        setTitle(res.title);
        setBaseBranch(res.base_branch);
        setBodyMd(res.body_md);
      } catch (e) {
        if (!active) return;
        setError(e instanceof Error ? e.message : String(e));
      } finally {
        if (active) setLoading(false);
      }
    };
    void loadPreview();
    return () => {
      active = false;
    };
  }, [target]);

  const handleSubmit = async () => {
    setSubmitting(true);
    setError(null);
    try {
      const res =
        target.kind === "run"
          ? await api.createRunPr(target.runId, {
              title: title.trim(),
              body_md: bodyMd,
              base_branch: baseBranch.trim(),
              draft,
              dry_run: false,
            })
          : await api.createGoalPr(target.campaignId, {
              repo_id: target.repoId,
              title: title.trim(),
              body_md: bodyMd,
              base_branch: baseBranch.trim(),
              draft,
              dry_run: false,
            });
      setResult(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSubmitting(false);
    }
  };

  const handleCopyBody = async () => {
    try {
      await navigator.clipboard.writeText(bodyMd);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // ignore clipboard errors
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4">
      <div className="flex max-h-[90vh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border border-slate-700 bg-slate-900 shadow-2xl">
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-3.5">
          <div className="flex items-center gap-2 text-sm font-bold text-white">
            <GitPullRequest className="h-4 w-4 text-sky-400" />
            Create Pull Request from Isolated Worktree
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1 text-slate-400 hover:bg-slate-800 hover:text-white"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 space-y-3.5 overflow-y-auto p-5 text-xs">
          {loading ? (
            <div className="flex items-center gap-2 py-8 text-slate-400">
              <Loader2 className="h-4 w-4 animate-spin text-sky-400" />
              Preparing PR metadata &amp; Security Provenance Scorecard...
            </div>
          ) : error && !preview ? (
            <div className="rounded-xl border border-rose-700/60 bg-rose-950/40 p-3 text-rose-200">{error}</div>
          ) : result ? (
            <div className="space-y-3">
              <div className="rounded-xl border border-emerald-700/60 bg-emerald-950/35 p-4 text-emerald-200">
                <div className="font-semibold">
                  {result.pr_url ? "Pull Request created!" : "Branch pushed to origin!"}
                </div>
                <div className="mt-1 font-mono text-[11px] text-emerald-300/90">
                  {result.repo_name}: {result.branch} → {result.base_branch}
                </div>
                {(result.pr_url || result.compare_url) && (
                  <a
                    href={result.pr_url || result.compare_url || "#"}
                    target="_blank"
                    rel="noreferrer"
                    className="mt-2.5 inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500"
                  >
                    <ExternalLink className="h-3.5 w-3.5" />
                    {result.pr_url ? "Open Pull Request" : "Open Compare URL"}
                  </a>
                )}
              </div>
              {result.notes.length > 0 && (
                <div className="rounded-lg border border-slate-800 bg-slate-950 p-3 text-[11px] text-slate-300">
                  {result.notes.map((n, i) => (
                    <div key={i}>{n}</div>
                  ))}
                </div>
              )}
            </div>
          ) : preview ? (
            <>
              <div className="flex flex-wrap items-center gap-2 rounded-lg border border-slate-800 bg-slate-950/70 px-3 py-2 font-mono text-[11px] text-slate-300">
                <span className="text-sky-300">{preview.repo_name}</span>
                <span>·</span>
                <span>{preview.branch}</span>
                <span>→</span>
                <span className="text-emerald-300">{baseBranch}</span>
                <span className="ml-auto rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-400">
                  {preview.changed_files.length} changed file(s)
                </span>
              </div>

              {error && (
                <div className="rounded-lg border border-rose-700/60 bg-rose-950/40 px-3 py-2 text-rose-200">
                  {error}
                </div>
              )}

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <div className="sm:col-span-2">
                  <label className="mb-1 block font-medium text-slate-300">PR Title</label>
                  <input
                    value={title}
                    onChange={(e) => setTitle(e.target.value)}
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white focus:border-sky-500 focus:outline-none"
                  />
                </div>
                <div>
                  <label className="mb-1 block font-medium text-slate-300">Base Branch</label>
                  <input
                    value={baseBranch}
                    onChange={(e) => setBaseBranch(e.target.value)}
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 font-mono text-xs text-white focus:border-sky-500 focus:outline-none"
                  />
                </div>
              </div>

              <div>
                <div className="mb-1 flex items-center justify-between">
                  <label className="inline-flex items-center gap-1.5 font-medium text-slate-300">
                    <Shield className="h-3.5 w-3.5 text-emerald-400" />
                    PR Description &amp; Security Provenance Scorecard
                  </label>
                  <button
                    type="button"
                    onClick={() => void handleCopyBody()}
                    className="inline-flex items-center gap-1 rounded border border-slate-700 px-2 py-0.5 text-[11px] text-slate-300 hover:bg-slate-800"
                  >
                    {copied ? <Check className="h-3 w-3 text-emerald-400" /> : <Copy className="h-3 w-3" />}
                    {copied ? "Copied" : "Copy .md"}
                  </button>
                </div>
                <textarea
                  rows={11}
                  value={bodyMd}
                  onChange={(e) => setBodyMd(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 p-2.5 font-mono text-[11px] text-slate-200 focus:border-sky-500 focus:outline-none"
                />
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2">
                <label className="flex items-center gap-1.5 text-slate-300 cursor-pointer">
                  <input type="checkbox" checked={draft} onChange={(e) => setDraft(e.target.checked)} />
                  <span>Open as Draft PR</span>
                </label>
                <span className="text-[11px] text-slate-400">
                  {preview.provider === "github"
                    ? preview.gh_available
                      ? "gh CLI detected — will commit, push & open PR directly"
                      : "gh CLI not found — will push branch & return compare URL"
                    : preview.remote_url
                    ? `Remote: ${preview.provider}`
                    : "No git 'origin' remote configured (copy commands/markdown)"}
                </span>
              </div>
            </>
          ) : null}
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-slate-800 px-5 py-3">
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-slate-700 px-3.5 py-1.5 text-xs text-slate-300 hover:bg-slate-800"
          >
            Close
          </button>
          {preview && !result && (
            <button
              type="button"
              disabled={submitting || !preview.remote_url || !title.trim()}
              onClick={() => void handleSubmit()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-sky-500 disabled:opacity-45"
            >
              {submitting ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <GitPullRequest className="h-3.5 w-3.5" />
              )}
              {submitting ? "Pushing & Opening PR..." : "Commit, Push & Create PR"}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
