import { safeSourceUrl } from "./api";
import type { IntegrationLiveState, ResearchRecord, Workspace } from "./types";

const text = (value: unknown) =>
  typeof value === "string" || typeof value === "number" ? String(value) : "";

function strings(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === "string")
    : [];
}

function cleanLine(value: string): string {
  return value.replace(/[\r\n\u0085\u2028\u2029]+/g, " ").trim();
}

export function cleanBareDoi(value: unknown): string {
  return cleanLine(text(value))
    .replace(/^https?:\/\/(?:dx\.)?doi\.org\//i, "")
    .replace(/^doi:\s*/i, "")
    .trim();
}

export interface StructuredAuthor {
  family: string;
  given: string;
  literal?: string;
}

function parseNameString(cleaned: string): StructuredAuthor | null {
  if (!cleaned) return null;
  if (cleaned.includes(",")) {
    const [rawFamily, ...rest] = cleaned.split(",");
    const family = rawFamily.trim();
    const given = rest.join(",").trim();
    if (!family && !given) return null;
    return family ? { family, given } : { family: given, given: "" };
  }
  const parts = cleaned.split(/\s+/).filter(Boolean);
  if (!parts.length) return null;
  if (parts.length === 1) return { family: parts[0], given: "" };
  return {
    family: parts[parts.length - 1],
    given: parts.slice(0, -1).join(" "),
  };
}

export function parseStructuredAuthors(value: unknown): StructuredAuthor[] {
  const rawList =
    typeof value === "string"
      ? value.trim()
        ? [value.trim()]
        : []
      : Array.isArray(value)
        ? value
        : [];
  const out: StructuredAuthor[] = [];
  for (const item of rawList) {
    if (typeof item === "string") {
      const parsed = parseNameString(cleanLine(item));
      if (parsed) out.push(parsed);
    } else if (item && typeof item === "object") {
      const obj = item as Record<string, unknown>;
      const family = cleanLine(text(obj.family));
      const given = cleanLine(text(obj.given));
      const literal = cleanLine(text(obj.literal));
      const direct = cleanLine(text(obj.name));
      if (family) {
        out.push({ family, given });
      } else if (literal) {
        out.push({ family: literal, given: "", literal });
      } else if (direct) {
        const parsed = parseNameString(direct);
        if (parsed) out.push(parsed);
      }
    }
  }
  return out;
}

function dedupeKeywords(record: ResearchRecord): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  const cat = cleanLine(text(record.data.category) || text(record.data.sub_category));
  for (const raw of [cat, ...strings(record.data.tags), ...strings(record.data.labels)]) {
    const cleaned = cleanLine(raw).replace(/^#+/, "").trim();
    if (!cleaned) continue;
    const key = cleaned.toLocaleLowerCase();
    if (!seen.has(key)) {
      seen.add(key);
      out.push(cleaned);
    }
  }
  return out;
}

function recordSummary(record: ResearchRecord): string {
  return (
    [record.data.summary, record.data.abstract].find(
      (v): v is string => typeof v === "string" && Boolean(v.trim()),
    ) || ""
  );
}

const SCOPE_RANK: Record<string, number> = {
  unknown: 0,
  "not-read": 0,
  unread: 0,
  "note-metadata": 1,
  "metadata-only": 1,
  metadata_only: 1,
  "metadata only": 1,
  metadata: 1,
  "title-only": 1,
  "abstract-snippet": 2,
  snippet: 2,
  "abstract-only": 3,
  abstract_only: 3,
  "abstract only": 3,
  abstract: 3,
  "selected-sections": 4,
  "partial-body": 4,
  excerpt: 4,
  "full-text": 5,
  fulltext: 5,
  "full text": 5,
};

const RANK_CANONICAL: Record<number, string> = {
  0: "unknown",
  1: "metadata-only",
  2: "abstract-snippet",
  3: "abstract-only",
  4: "selected-sections",
  5: "full-text",
};

const SCOPE_ALIASES: Record<string, string> = {
  fulltext: "full-text",
  "full-text": "full-text",
  "full text": "full-text",
  abstract_only: "abstract-only",
  "abstract-only": "abstract-only",
  "abstract only": "abstract-only",
  metadata_only: "metadata-only",
  "metadata-only": "metadata-only",
  "metadata only": "metadata-only",
};

function canonicalScopeAlias(value: string): string {
  return SCOPE_ALIASES[value.trim().toLowerCase()] ?? value;
}

/** Resolve canonical reading_scope, failing closed to the narrower level on disagreement (mirrors core.py). */
export function resolveReadingScope(data: unknown): string {
  if (!data || typeof data !== "object" || Array.isArray(data)) {
    return "unknown";
  }
  const obj = data as Record<string, unknown>;
  const scope = typeof obj.reading_scope === "string" ? cleanLine(obj.reading_scope) : "";
  const level = typeof obj.reading_level === "string" ? cleanLine(obj.reading_level) : "";
  if (!scope && !level) return "unknown";
  if (scope && !level) {
    return canonicalScopeAlias(scope);
  }
  if (level && !scope) {
    return canonicalScopeAlias(level);
  }
  if (scope === level) {
    return canonicalScopeAlias(scope);
  }
  const scopeKey = scope.toLowerCase();
  const levelKey = level.toLowerCase();
  const scopeRank = Object.hasOwn(SCOPE_RANK, scopeKey) ? SCOPE_RANK[scopeKey] : 1;
  const levelRank = Object.hasOwn(SCOPE_RANK, levelKey) ? SCOPE_RANK[levelKey] : 1;
  if (levelRank < scopeRank) {
    return canonicalScopeAlias(level);
  }
  if (scopeRank < levelRank) {
    return canonicalScopeAlias(scope);
  }
  if (Object.hasOwn(SCOPE_RANK, scopeKey) && Object.hasOwn(SCOPE_RANK, levelKey)) {
    return RANK_CANONICAL[scopeRank] ?? "unknown";
  }
  return scope.toLowerCase() <= level.toLowerCase() ? scope : level;
}

function recordScope(record: ResearchRecord): string {
  return resolveReadingScope(record.data);
}

const VALID_EXPLICIT_CITEKEY = /^[\p{L}\p{N}_][\p{L}\p{N}_:.-]*$/u;
const TITLE_STOPWORDS = new Set(["with", "from", "that", "this", "into", "over"]);

export function makeCiteKey(record: ResearchRecord, _index = 0): string {
  for (const field of [record.data.citekey, record.data.citation_key, record.data.bibtex_key]) {
    if (typeof field === "string") {
      const cleaned = cleanLine(field);
      if (cleaned && VALID_EXPLICIT_CITEKEY.test(cleaned)) {
        return cleaned;
      }
    }
  }
  const authors = parseStructuredAuthors(record.data.authors);
  const surname =
    (authors[0]?.family || "source")
      .normalize("NFKC")
      .toLowerCase()
      .replace(/[^\p{L}\p{N}]/gu, "") || "source";
  const year = text(record.data.year).replace(/[^0-9]/g, "").slice(0, 4) || "nd";
  const idSlug =
    text(record.id)
      .normalize("NFKC")
      .toLowerCase()
      .replace(/[^\p{L}\p{N}]/gu, "")
      .slice(0, 8) || "item";
  const titleTokens = text(record.data.title)
    .normalize("NFKC")
    .toLowerCase()
    .split(/[^\p{L}\p{N}]+/u)
    .filter(Boolean);
  const titleWord =
    titleTokens.find((w) =>
      /[^\x00-\x7f]/.test(w)
        ? w.length >= 1
        : w.length >= 4 && !TITLE_STOPWORDS.has(w),
    ) || `ref${idSlug}`;
  return `${surname}${year}${titleWord}`;
}

/** Deterministic, collision-free citekey map keyed by `record.id`. */
export function buildCiteKeyMap(records: ResearchRecord[]): Map<string, string> {
  const used = new Set<string>();
  const map = new Map<string, string>();
  records.forEach((record, index) => {
    const base = makeCiteKey(record, index);
    let candidate = base;
    let suffix = 2;
    while (used.has(candidate)) {
      candidate = `${base}_${suffix}`;
      suffix++;
    }
    used.add(candidate);
    map.set(record.id, candidate);
  });
  return map;
}

function shortAuthorStem(record: ResearchRecord): string {
  const authors = parseStructuredAuthors(record.data.authors);
  const rawFamily = (authors[0]?.family || "").normalize("NFKC").trim();
  const ascii = rawFamily
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/[^A-Za-z0-9]/g, "");
  if (ascii.length >= 2) {
    const stem = ascii.slice(0, 3);
    return stem.charAt(0).toUpperCase() + stem.slice(1).toLowerCase();
  }
  const unicodeChars = Array.from(rawFamily.replace(/[^\p{L}\p{M}\p{N}]/gu, ""));
  if (unicodeChars.length >= 1) {
    return unicodeChars.slice(0, 2).join("");
  }
  const rawTitle = cleanLine(text(record.data.title)).normalize("NFKC");
  const titleToken = rawTitle
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/[^A-Za-z0-9]/g, "");
  if (titleToken.length >= 2) {
    const stem = titleToken.slice(0, 3);
    return stem.charAt(0).toUpperCase() + stem.slice(1).toLowerCase();
  }
  const unicodeTitle = Array.from(rawTitle.replace(/[^\p{L}\p{M}\p{N}]/gu, ""));
  if (unicodeTitle.length >= 1) {
    return unicodeTitle.slice(0, 2).join("");
  }
  return "Ref";
}

function shortYearSuffix(record: ResearchRecord): string {
  const digits = text(record.data.year).replace(/[^0-9]/g, "");
  if (digits.length >= 4) return digits.slice(2, 4);
  if (digits.length === 2) return digits;
  return "nd";
}

/**
 * Compact Undermind-style citation key (`Lin25`, `Pat24`) keyed deterministically by `record.id`.
 */
export function buildShortCiteKeyMap(records: ResearchRecord[]): Map<string, string> {
  const used = new Set<string>();
  const map = new Map<string, string>();
  for (const record of records) {
    const base = `${shortAuthorStem(record)}${shortYearSuffix(record)}`;
    let candidate = base;
    let idx = 1;
    while (used.has(candidate)) {
      const letter = idx < 26 ? String.fromCharCode(97 + idx) : `_${idx + 1}`;
      candidate = `${base}${letter}`;
      idx++;
    }
    used.add(candidate);
    map.set(record.id, candidate);
  }
  return map;
}

export function formatShortCiteKey(record: ResearchRecord, shortMap?: Map<string, string>): string {
  return shortMap?.get(record.id) ?? `${shortAuthorStem(record)}${shortYearSuffix(record)}`;
}

export function formatInTextCitation(record: ResearchRecord): string {
  const authors = parseStructuredAuthors(record.data.authors);
  const year = cleanLine(text(record.data.year)) || "n.d.";
  if (!authors.length) {
    const shortTitle = cleanLine(text(record.data.title)).slice(0, 32) || "Source";
    return `(${shortTitle}, ${year})`;
  }
  if (authors.length === 1) return `(${authors[0].family}, ${year})`;
  if (authors.length === 2) return `(${authors[0].family} & ${authors[1].family}, ${year})`;
  return `(${authors[0].family} et al., ${year})`;
}

export function formatPandocCite(
  record: ResearchRecord,
  index = 0,
  keyOverride?: string,
): string {
  return `[@${keyOverride || makeCiteKey(record, index)}]`;
}

export function formatLatexCite(
  record: ResearchRecord,
  index = 0,
  keyOverride?: string,
): string {
  return `\\cite{${keyOverride || makeCiteKey(record, index)}}`;
}

function formatApaAuthor(author: StructuredAuthor): string {
  if (author.literal || !author.given) return author.family;
  const initials = author.given
    .split(/[\s.-]+/)
    .filter(Boolean)
    .map((part) => `${part[0].toUpperCase()}.`)
    .join(" ");
  return `${author.family}, ${initials}`;
}

/** Formats a single reference in clean APA 7th style for Word / Docs / Markdown. */
export function formatApaReference(record: ResearchRecord): string {
  const authors = parseStructuredAuthors(record.data.authors);
  let authorPart = "";
  if (authors.length === 1) {
    authorPart = formatApaAuthor(authors[0]);
  } else if (authors.length === 2) {
    authorPart = `${formatApaAuthor(authors[0])}, & ${formatApaAuthor(authors[1])}`;
  } else if (authors.length > 2) {
    const leading = authors.slice(0, authors.length <= 20 ? -1 : 19).map(formatApaAuthor);
    authorPart =
      authors.length <= 20
        ? `${leading.join(", ")}, & ${formatApaAuthor(authors[authors.length - 1])}`
        : `${leading.join(", ")}, ... ${formatApaAuthor(authors[authors.length - 1])}`;
  }
  const year = cleanLine(text(record.data.year)) || "n.d.";
  const title = (cleanLine(text(record.data.title)) || "Untitled source").replace(/\.+$/, "");
  const venue = cleanLine(text(record.data.venue) || text(record.data.journal));
  const doi = cleanBareDoi(record.data.doi);
  const safeUrl =
    record.data.locator_kind !== "local-copy"
      ? safeSourceUrl(record.data.locator) || ""
      : "";
  const linkPart = doi ? `https://doi.org/${doi}` : safeUrl;

  return [
    authorPart ? `${authorPart} (${year}).` : `${title}. (${year}).`,
    authorPart ? `${title}.` : "",
    venue ? `${venue.replace(/\.+$/, "")}.` : "",
    linkPart,
  ]
    .filter(Boolean)
    .join(" ");
}

export function buildApaBibliography(records: ResearchRecord[]): string {
  return (
    [...records]
      .map(formatApaReference)
      .sort((a, b) => a.localeCompare(b))
      .join("\n\n") + "\n"
  );
}

/** Builds universal RIS (.ris) export for EndNote, Zotero, Mendeley, RefWorks, and Covidence. */
export function buildRisExport(records: ResearchRecord[]): string {
  return (
    records
      .map((record) => {
        const authors = parseStructuredAuthors(record.data.authors);
        const title = cleanLine(text(record.data.title));
        const year = cleanLine(text(record.data.year)).replace(/[^0-9]/g, "").slice(0, 4);
        const venue = cleanLine(text(record.data.venue) || text(record.data.journal));
        const doi = cleanBareDoi(record.data.doi);
        const url =
          record.data.locator_kind !== "local-copy"
            ? safeSourceUrl(record.data.locator) || ""
            : "";
        const keywords = dedupeKeywords(record);
        const summary = cleanLine(recordSummary(record));
        const scope = recordScope(record);
        const identity = cleanLine(text(record.data.identity_status)) || "unverified";

        const lines: string[] = ["TY  - JOUR"];
        if (title) lines.push(`TI  - ${title}`);
        for (const a of authors) {
          lines.push(`AU  - ${a.given ? `${a.family}, ${a.given}` : a.family}`);
        }
        if (year) lines.push(`PY  - ${year}`);
        if (venue) lines.push(`JO  - ${venue}`);
        if (doi) lines.push(`DO  - ${doi}`);
        if (url) lines.push(`UR  - ${url}`);
        for (const kw of keywords) {
          lines.push(`KW  - ${kw}`);
        }
        if (summary) lines.push(`AB  - ${summary}`);
        lines.push(`N1  - Reading scope: ${scope}; Identity: ${identity}`);
        lines.push("ER  - ");
        return lines.join("\r\n");
      })
      .join("\r\n\r\n") + "\r\n"
  );
}

/** Builds CSL-JSON (.json) for Pandoc, Quarto, Typst, Zotero, and Obsidian Citations plugin. */
export function buildCslJsonExport(
  records: ResearchRecord[],
  citeKeyMap?: ReadonlyMap<string, string>,
): string {
  const resolvedKeys = citeKeyMap ?? buildCiteKeyMap(records);
  const usedIds = new Set<string>();
  const items = records.map((record, index) => {
    let id = resolvedKeys.get(record.id) || makeCiteKey(record, index);
    if (usedIds.has(id)) {
      let suffix = 2;
      while (usedIds.has(`${id}_${suffix}`)) suffix++;
      id = `${id}_${suffix}`;
    }
    usedIds.add(id);

    const authors = parseStructuredAuthors(record.data.authors);
    const yearNum = Number.parseInt(cleanLine(text(record.data.year)), 10);
    const venue = cleanLine(text(record.data.venue) || text(record.data.journal));
    const doi = cleanBareDoi(record.data.doi);
    const url =
      record.data.locator_kind !== "local-copy"
        ? safeSourceUrl(record.data.locator) || ""
        : "";
    const keywords = dedupeKeywords(record);
    const summary = cleanLine(recordSummary(record));
    const scope = recordScope(record);
    const identity = cleanLine(text(record.data.identity_status)) || "unverified";

    const entry: Record<string, unknown> = {
      id,
      type: "article-journal",
      title: cleanLine(text(record.data.title)),
    };
    if (authors.length) {
      entry.author = authors.map((a) =>
        a.literal
          ? { literal: a.literal }
          : a.given
            ? { family: a.family, given: a.given }
            : { family: a.family },
      );
    }
    if (Number.isFinite(yearNum) && yearNum >= 1000 && yearNum <= 2100) {
      entry.issued = { "date-parts": [[yearNum]] };
    }
    if (venue) entry["container-title"] = venue;
    if (doi) entry.DOI = doi;
    if (url) entry.URL = url;
    if (keywords.length) entry.keyword = keywords.join(", ");
    if (summary) entry.abstract = summary;
    entry.note = `Reading scope: ${scope}; Identity: ${identity}`;
    return entry;
  });
  return JSON.stringify(items, null, 2) + "\n";
}

function yamlSingleQuotedFilter(expr: string): string {
  return `'${expr.replace(/'/g, "''")}'`;
}

function escapeFilterString(value: string): string {
  return cleanLine(value).replace(/\\/g, "\\\\").replace(/"/g, '\\"');
}

/**
 * Generates a project- and selection-scoped Obsidian Bases (.base) YAML database file
 * compatible with Obsidian v1.9+ / v1.12+, `research-hub ingest` cluster notes, and
 * `buildObsidianMarkdown` single-note or bundle exports.
 */
export function buildObsidianBaseYaml(
  clusterSlug?: string,
  projectTitle?: string,
  records?: ResearchRecord[],
): string {
  const safeSlug =
    (clusterSlug || "research-hub")
      .replace(/[^a-z0-9-_]/gi, "-")
      .toLowerCase() || "research-hub";
  const safeTitle = cleanLine(projectTitle || safeSlug).replace(/"/g, '\\"');

  const selectionExprs: string[] = [];
  if (records && records.length > 0) {
    const seenExpr = new Set<string>();
    const pushExpr = (expr: string) => {
      if (!seenExpr.has(expr)) {
        seenExpr.add(expr);
        selectionExprs.push(expr);
      }
    };
    for (const rec of records) {
      const doi = cleanBareDoi(rec.data.doi);
      const title = cleanLine(text(rec.data.title));
      if (doi) pushExpr(`doi == "${escapeFilterString(doi)}"`);
      if (title) pushExpr(`title == "${escapeFilterString(title)}"`);
    }
    if (records.length > 1) {
      const bundleTitle = `${cleanLine(projectTitle || "Research Hub")} — Literature Export (${records.length})`;
      pushExpr(`title == "${escapeFilterString(bundleTitle)}"`);
    }
  }

  const filterLines = [
    "filters:",
    "  and:",
    '    - \'file.ext == "md"\'',
    `    - ${yamlSingleQuotedFilter(`topic_cluster == "${escapeFilterString(safeSlug)}"`)}`,
  ];
  if (selectionExprs.length === 1) {
    filterLines.push(`    - ${yamlSingleQuotedFilter(selectionExprs[0])}`);
  } else if (selectionExprs.length > 1) {
    filterLines.push("    - or:");
    for (const expr of selectionExprs) {
      filterLines.push(`        - ${yamlSingleQuotedFilter(expr)}`);
    }
  }

  return [
    `# Obsidian Base for ${safeTitle} (scoped to ${safeSlug})`,
    ...filterLines,
    "views:",
    "  - type: table",
    '    name: "All Literature"',
    "    order:",
    "      - file.name",
    "      - title",
    "      - year",
    "      - category",
    "      - reading_scope",
    "      - screening",
    "      - tags",
    "      - doi",
    "    groupBy:",
    "      property: category",
    "      direction: ASC",
    "  - type: table",
    '    name: "Included Cohort"',
    "    filters:",
    "      or:",
    '        - \'screening == "include"\'',
    '        - \'status == "included"\'',
    "    order:",
    "      - year",
    "      - title",
    "      - category",
    "      - reading_scope",
    "      - doi",
    "    groupBy:",
    "      property: year",
    "      direction: DESC",
    "  - type: cards",
    '    name: "Needs Full-Text or Triage"',
    "    filters:",
    "      or:",
    '        - \'screening == "unscreened"\'',
    '        - \'status == "unread"\'',
    '        - \'reading_scope != "full-text"\'',
    "    order:",
    "      - title",
    "      - reading_scope",
    "      - screening",
    "      - category",
    "",
  ].join("\n");
}

export function extractVaultName(vaultPath?: string | null): string {
  if (!vaultPath || typeof vaultPath !== "string") return "";
  const trimmed = vaultPath.trim().replace(/[\\/]+$/, "");
  if (!trimmed) return "";
  const parts = trimmed.split(/[\\/]/).filter(Boolean);
  const last = parts[parts.length - 1] || "";
  if (!last || last === "." || last === ".." || last.includes(":")) return "";
  return last;
}

export function resolveObsidianVaultName(
  workspace?: Workspace | null,
  liveIntegrations?: IntegrationLiveState | null,
  snapshotVaultLabel?: string | null,
): string {
  if (snapshotVaultLabel !== undefined) {
    const cleanSnap = cleanLine(snapshotVaultLabel || "");
    if (!cleanSnap || /[\\/:]/.test(cleanSnap) || cleanSnap === "." || cleanSnap === "..") {
      return "";
    }
    return cleanSnap;
  }
  const localCap =
    liveIntegrations?.credentials ?? workspace?.capabilities?.local_integrations;
  const authName = extractVaultName(
    workspace?.capabilities?.obsidian_validation?.authorized_vault,
  );
  const cfgName = cleanLine(localCap?.obsidian_vault_name || "");
  const validCfg =
    cfgName && !/[\\/:]/.test(cfgName) && cfgName !== "." && cfgName !== ".."
      ? cfgName
      : "";
  if (authName) {
    if (validCfg && validCfg.toLocaleLowerCase() === authName.toLocaleLowerCase()) {
      return validCfg;
    }
    return authName;
  }
  return validCfg;
}

function safeRelativeVaultFile(raw?: string | null): string {
  const cleaned = cleanLine(raw || "").replace(/^\/+/, "");
  if (!cleaned || cleaned.includes("\\") || cleaned.includes(":")) return "";
  let decoded = cleaned;
  try {
    decoded = decodeURIComponent(cleaned);
  } catch {
    return "";
  }
  if (decoded.includes("\\") || decoded.includes(":") || decoded.startsWith("/")) {
    return "";
  }
  const validSegments = (value: string) => {
    const segs = value.split("/");
    return segs.length > 0 && segs.every((seg) => Boolean(seg) && seg !== "." && seg !== "..");
  };
  return validSegments(cleaned) && validSegments(decoded) ? cleaned : "";
}

export function buildObsidianUri(
  vaultName?: string | null,
  filePath?: string | null,
): string | null {
  const cleanVault = cleanLine(vaultName || "");
  if (
    !cleanVault ||
    /[\\/:]/.test(cleanVault) ||
    cleanVault === "." ||
    cleanVault === ".."
  ) {
    return null;
  }
  const params = [`vault=${encodeURIComponent(cleanVault)}`];
  const safeFile = safeRelativeVaultFile(filePath);
  if (safeFile) {
    params.push(`file=${encodeURIComponent(safeFile)}`);
  }
  return `obsidian://open?${params.join("&")}`;
}
