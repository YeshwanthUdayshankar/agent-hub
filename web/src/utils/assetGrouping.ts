import type { AssetInfo, AssetLinkInfo, AssetScope } from "../types";

export interface AssetGroup {
  canonical: AssetInfo;
  installations: AssetInfo[];
  scopes: AssetScope[];
}

function canonicalPriority(a: AssetInfo): number {
  const isDerived = Boolean(a.symlink_target || a.link_source_path);
  if (!isDerived && a.scope === "repo") return 0;
  if (!isDerived && a.scope === "workspace") return 1;
  if (!isDerived && a.scope === "global" && a.path.includes("/.agents/")) return 2;
  if (!isDerived && a.scope === "global") return 3;
  if (a.scope === "repo") return 4;
  if (a.scope === "workspace") return 5;
  return 6;
}

/**
 * Group skills and subagents into canonical logical entries + their secondary installations
 * (symlinks, tracked copies, and identical global/workspace mirrors).
 */
export function groupCatalogAssets(
  assets: AssetInfo[],
  links: AssetLinkInfo[]
): AssetGroup[] {
  const byPath = new Map<string, AssetInfo>();
  const byId = new Map<string, AssetInfo>();
  for (const a of assets) {
    byPath.set(a.path, a);
    byId.set(a.id, a);
  }

  const linkByTarget = new Map<string, AssetLinkInfo>();
  for (const l of links) {
    linkByTarget.set(l.target_path, l);
  }

  // Build union-find over groupable assets (skill & subagent)
  const parent = new Map<string, string>();
  const find = (id: string): string => {
    let cur = id;
    while (parent.get(cur) !== cur) {
      cur = parent.get(cur)!;
    }
    let walk = id;
    while (parent.get(walk) !== cur) {
      const next = parent.get(walk)!;
      parent.set(walk, cur);
      walk = next;
    }
    return cur;
  };
  const union = (a: string, b: string) => {
    const ra = find(a);
    const rb = find(b);
    if (ra !== rb) parent.set(rb, ra);
  };

  const groupable = assets.filter((a) => a.kind === "skill" || a.kind === "subagent");
  for (const a of groupable) parent.set(a.id, a.id);

  // 1. Link symlinks and tracked AssetLinks to their canonical source
  for (const a of groupable) {
    if (a.symlink_target) {
      const src = byPath.get(a.symlink_target);
      if (src && parent.has(src.id)) union(src.id, a.id);
    }
    if (a.link_source_path) {
      const src = byPath.get(a.link_source_path);
      if (src && parent.has(src.id)) union(src.id, a.id);
    }
    const lnk = linkByTarget.get(a.path);
    if (lnk) {
      const src = byId.get(lnk.source_asset_id) || byPath.get(lnk.source_path);
      if (src && parent.has(src.id)) union(src.id, a.id);
    }
  }

  // 2. Group identical content-hash or cross-tool global mirrors with same (kind, name)
  const byKindName = new Map<string, AssetInfo[]>();
  for (const a of groupable) {
    const k = `${a.kind}::${a.name.toLowerCase()}`;
    const list = byKindName.get(k) || [];
    list.push(a);
    byKindName.set(k, list);
  }
  for (const list of byKindName.values()) {
    if (list.length < 2) continue;
    for (let i = 0; i < list.length; i++) {
      for (let j = i + 1; j < list.length; j++) {
        const x = list[i];
        const y = list[j];
        const sameHash = Boolean(x.content_sha256 && y.content_sha256 && x.content_sha256 === y.content_sha256);
        const bothGlobal = x.scope === "global" && y.scope === "global";
        if (sameHash || bothGlobal) {
          union(x.id, y.id);
        }
      }
    }
  }

  // Collect clusters
  const clusters = new Map<string, AssetInfo[]>();
  for (const a of groupable) {
    const root = find(a.id);
    const list = clusters.get(root) || [];
    list.push(a);
    clusters.set(root, list);
  }

  const result: AssetGroup[] = [];
  for (const members of clusters.values()) {
    const sorted = [...members].sort(
      (a, b) => canonicalPriority(a) - canonicalPriority(b) || a.path.localeCompare(b.path)
    );
    const canonical = sorted[0];
    const installations = sorted.slice(1);
    const scopes = Array.from(new Set(sorted.map((m) => m.scope)));
    result.push({ canonical, installations, scopes });
  }

  // Non-groupable assets (cli-engine, instruction) stay 1:1
  for (const a of assets) {
    if (a.kind !== "skill" && a.kind !== "subagent") {
      result.push({ canonical: a, installations: [], scopes: [a.scope] });
    }
  }

  result.sort(
    (a, b) =>
      a.canonical.kind.localeCompare(b.canonical.kind) ||
      a.canonical.name.localeCompare(b.canonical.name)
  );
  return result;
}
