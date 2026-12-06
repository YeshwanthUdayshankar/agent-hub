import { useEffect, useMemo, useState } from "react";
import { Download, Package, Plus, Search, Tag, X } from "lucide-react";
import { api } from "../api";
import type { InventoryComponentRecord } from "../types";

interface Props {
  subjectKind: "repo" | "asset";
  subjectId: string;
  subjectName: string;
  initialTags: string[];
  initialCustomTags: string[];
  onClose: () => void;
  onTagsSaved: () => void;
}

const CUSTOM_PRESETS = [
  "tier:production",
  "exposure:internet-facing",
  "data:pii",
  "sensitivity:high",
  "ignore:archived",
];

export function tagChipStyle(tag: string): string {
  if (tag.startsWith("lang:")) return "border-sky-500/35 bg-sky-500/10 text-sky-200";
  if (tag.startsWith("framework:")) return "border-violet-500/35 bg-violet-500/10 text-violet-200";
  if (tag.startsWith("infra:") || tag.startsWith("ci:"))
    return "border-amber-500/35 bg-amber-500/10 text-amber-200";
  if (tag.startsWith("surface:")) return "border-rose-500/35 bg-rose-500/10 text-rose-200";
  if (tag.startsWith("posture:")) return "border-emerald-500/35 bg-emerald-500/10 text-emerald-200";
  if (tag.startsWith("ai:")) return "border-indigo-500/35 bg-indigo-500/10 text-indigo-200";
  return "border-teal-500/40 bg-teal-500/15 text-teal-200";
}

export function InventoryDrawerModal({
  subjectKind,
  subjectId,
  subjectName,
  initialTags,
  initialCustomTags,
  onClose,
  onTagsSaved,
}: Props) {
  const [components, setComponents] = useState<InventoryComponentRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [customTags, setCustomTags] = useState<string[]>(initialCustomTags);
  const [newTag, setNewTag] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveMsg, setSaveMsg] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [ecoFilter, setEcoFilter] = useState<string>("all");
  const [directOnly, setDirectOnly] = useState(false);

  useEffect(() => {
    let active = true;
    setLoading(true);
    api
      .inventoryComponents({ subject_kind: subjectKind, subject_id: subjectId })
      .then((list) => {
        if (active) setComponents(list);
      })
      .catch(() => {
        if (active) setComponents([]);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [subjectKind, subjectId]);

  const autoTags = useMemo(
    () => initialTags.filter((t) => !initialCustomTags.includes(t)),
    [initialTags, initialCustomTags]
  );

  const ecosystems = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const c of components) {
      counts[c.ecosystem] = (counts[c.ecosystem] || 0) + 1;
    }
    return counts;
  }, [components]);

  const filteredComponents = useMemo(() => {
    const ql = q.trim().toLowerCase();
    return components.filter((c) => {
      if (directOnly && !c.is_direct) return false;
      if (ecoFilter !== "all" && c.ecosystem !== ecoFilter) return false;
      if (ql && !c.name.toLowerCase().includes(ql) && !c.purl.toLowerCase().includes(ql)) {
        return false;
      }
      return true;
    });
  }, [components, directOnly, ecoFilter, q]);

  const addCustomTag = (raw: string) => {
    const cleaned = raw.trim().toLowerCase().replace(/[^a-z0-9:._/-]+/g, "-");
    if (!cleaned || customTags.includes(cleaned)) return;
    setCustomTags((prev) => [...prev, cleaned]);
    setNewTag("");
  };

  const handleSaveTags = async () => {
    setSaving(true);
    setSaveMsg(null);
    try {
      if (subjectKind === "repo") {
        await api.updateRepoTags(subjectId, customTags);
      } else {
        await api.updateAssetTags(subjectId, customTags);
      }
      setSaveMsg("Saved custom tags.");
      onTagsSaved();
    } catch (err) {
      setSaveMsg(err instanceof Error ? err.message : "Failed to save tags");
    } finally {
      setSaving(false);
    }
  };

  const sbomUrl =
    subjectKind === "repo"
      ? `/api/inventory/sbom?repo_id=${encodeURIComponent(subjectId)}`
      : "/api/inventory/sbom";

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-sm"
      onClick={onClose}
    >
      <div
        className="flex max-h-[88vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl border border-slate-700 bg-slate-950 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
          <div className="flex items-center gap-2.5">
            <Package className="h-5 w-5 text-sky-400" />
            <div>
              <h2 className="text-sm font-bold text-white">
                Inventory Tags &amp; SBOM — {subjectName}
              </h2>
              <p className="text-[11px] text-slate-400">
                Deterministic zero-execution fingerprint · {components.length} detected component
                {components.length === 1 ? "" : "s"}
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <a
              href={sbomUrl}
              download={`${subjectName}-cyclonedx-sbom.json`}
              className="flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-[11px] font-medium text-slate-200 hover:bg-slate-800"
            >
              <Download className="h-3.5 w-3.5" /> CycloneDX SBOM
            </a>
            <button
              onClick={onClose}
              className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className="space-y-5 overflow-y-auto p-5">
          {/* Auto-detected Tags */}
          <div>
            <div className="mb-2 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
              <Tag className="h-3.5 w-3.5" /> Auto-Detected Tags ({autoTags.length})
            </div>
            <div className="flex flex-wrap gap-1.5">
              {autoTags.length === 0 ? (
                <span className="text-xs text-slate-500">No auto-detected tags yet.</span>
              ) : (
                autoTags.map((t) => (
                  <span
                    key={t}
                    className={`rounded-md border px-2 py-0.5 font-mono text-[11px] ${tagChipStyle(t)}`}
                  >
                    {t}
                  </span>
                ))
              )}
            </div>
          </div>

          {/* Custom Business Context Tags */}
          <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-3.5">
            <div className="mb-2 flex items-center justify-between">
              <span className="text-[11px] font-semibold uppercase tracking-wider text-teal-300">
                Custom Business Context Tags (Preserved Across Rescans)
              </span>
              {saveMsg && <span className="text-[11px] text-emerald-300">{saveMsg}</span>}
            </div>
            <div className="mb-2.5 flex flex-wrap gap-1.5">
              {customTags.map((t) => (
                <span
                  key={t}
                  className="inline-flex items-center gap-1 rounded-md border border-teal-500/40 bg-teal-500/15 px-2 py-0.5 font-mono text-[11px] text-teal-200"
                >
                  {t}
                  <button
                    type="button"
                    onClick={() => setCustomTags((prev) => prev.filter((x) => x !== t))}
                    className="text-teal-300/70 hover:text-white"
                  >
                    &times;
                  </button>
                </span>
              ))}
              {customTags.length === 0 && (
                <span className="text-[11px] text-slate-500">
                  Add tags like <code>tier:production</code> or <code>exposure:internet-facing</code>
                </span>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <input
                value={newTag}
                onChange={(e) => setNewTag(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    addCustomTag(newTag);
                  }
                }}
                placeholder="e.g. tier:production"
                className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
              />
              <button
                type="button"
                onClick={() => addCustomTag(newTag)}
                className="flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs text-slate-200 hover:bg-slate-700"
              >
                <Plus className="h-3.5 w-3.5" /> Add
              </button>
              <button
                type="button"
                disabled={saving}
                onClick={() => void handleSaveTags()}
                className="rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-sky-500 disabled:opacity-50"
              >
                {saving ? "Saving..." : "Save Tags"}
              </button>
            </div>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {CUSTOM_PRESETS.filter((p) => !customTags.includes(p)).map((preset) => (
                <button
                  key={preset}
                  type="button"
                  onClick={() => addCustomTag(preset)}
                  className="rounded border border-slate-800 bg-slate-950 px-2 py-0.5 font-mono text-[10px] text-slate-400 hover:border-teal-500/40 hover:text-teal-200"
                >
                  + {preset}
                </button>
              ))}
            </div>
          </div>

          {/* SBOM Components & PURLs */}
          <div>
            <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                Detected Software Components &amp; PURLs ({filteredComponents.length})
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <div className="relative">
                  <Search className="pointer-events-none absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
                  <input
                    value={q}
                    onChange={(e) => setQ(e.target.value)}
                    placeholder="Filter package or PURL..."
                    className="w-48 rounded-lg border border-slate-800 bg-slate-900 py-1 pl-7 pr-2 text-[11px] text-slate-200 placeholder-slate-500 focus:border-sky-500 focus:outline-none"
                  />
                </div>
                <label className="flex items-center gap-1.5 text-[11px] text-slate-300">
                  <input
                    type="checkbox"
                    checked={directOnly}
                    onChange={(e) => setDirectOnly(e.target.checked)}
                    className="rounded border-slate-700 bg-slate-900"
                  />
                  Direct only
                </label>
              </div>
            </div>

            {Object.keys(ecosystems).length > 1 && (
              <div className="mb-2.5 flex flex-wrap gap-1.5">
                <button
                  type="button"
                  onClick={() => setEcoFilter("all")}
                  className={`rounded-md px-2 py-0.5 text-[11px] font-medium ${
                    ecoFilter === "all"
                      ? "bg-sky-500/20 text-sky-200"
                      : "bg-slate-900 text-slate-400 hover:text-slate-200"
                  }`}
                >
                  All ({components.length})
                </button>
                {Object.entries(ecosystems).map(([eco, cnt]) => (
                  <button
                    key={eco}
                    type="button"
                    onClick={() => setEcoFilter(eco)}
                    className={`rounded-md px-2 py-0.5 font-mono text-[11px] ${
                      ecoFilter === eco
                        ? "bg-sky-500/20 text-sky-200"
                        : "bg-slate-900 text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    {eco} ({cnt})
                  </button>
                ))}
              </div>
            )}

            {loading ? (
              <div className="rounded-xl border border-slate-800 p-6 text-center text-xs text-slate-400">
                Loading SBOM components...
              </div>
            ) : filteredComponents.length === 0 ? (
              <div className="rounded-xl border border-slate-800 p-6 text-center text-xs text-slate-500">
                No matching software components detected.
              </div>
            ) : (
              <div className="max-h-72 overflow-y-auto rounded-xl border border-slate-800">
                <table className="w-full text-left text-[11px]">
                  <thead className="sticky top-0 bg-slate-900 text-slate-400">
                    <tr>
                      <th className="px-3 py-2">Ecosystem</th>
                      <th className="px-3 py-2">Package &amp; PURL</th>
                      <th className="px-3 py-2">Version</th>
                      <th className="px-3 py-2">Source</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70">
                    {filteredComponents.slice(0, 200).map((c) => (
                      <tr key={c.id} className="hover:bg-slate-900/50">
                        <td className="px-3 py-2 font-mono text-sky-300">{c.ecosystem}</td>
                        <td className="px-3 py-2">
                          <div className="flex items-center gap-1.5">
                            <span className="font-medium text-slate-100">{c.name}</span>
                            {c.is_direct && (
                              <span className="rounded bg-emerald-500/15 px-1.5 py-0.2 text-[9px] font-semibold text-emerald-300">
                                direct
                              </span>
                            )}
                            {c.is_private && (
                              <span className="rounded bg-amber-500/15 px-1.5 py-0.2 text-[9px] font-semibold text-amber-300">
                                private (excluded)
                              </span>
                            )}
                          </div>
                          <div className="font-mono text-[10px] text-slate-500">{c.purl}</div>
                        </td>
                        <td className="px-3 py-2 font-mono text-slate-300">{c.version || "—"}</td>
                        <td className="px-3 py-2 font-mono text-slate-400">{c.source_file}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
