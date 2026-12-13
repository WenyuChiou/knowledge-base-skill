import { useEffect, useId, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { safeSourceUrl } from "./api";
import {
  BibtexIcon,
  BrandMark,
  CslJsonIcon,
  DestinationBrandChip,
  RisEndnoteIcon,
} from "./BrandIcons";
import { acquireModalBackgroundLock } from "./CommandPalette";
import { SyncHooksPanel } from "./SyncHooksBar";
import {
  buildApaBibliography,
  buildCiteKeyMap,
  buildCslJsonExport,
  buildObsidianBaseYaml,
  buildObsidianUri,
  buildRisExport,
  cleanBareDoi,
  makeCiteKey,
  resolveObsidianVaultName,
  resolveReadingScope,
} from "./citations";
import { ErrorMessage } from "./components";
import { AgentConnectCard } from "./AgentConnectCard";
import { pickLocale, type Translate } from "./i18n";
import type { IntegrationLiveState, Locale, ResearchRecord, Workspace } from "./types";
import { workingSummary } from "./WorkingSummaryEditor";

export type HandoffPresetId =
  | "zotero-obsidian"
  | "notebooklm-brief"
  | "seven-section-summary"
  | "triage-gap";

export type HandoffScope = "selected" | "filtered";
export type HandoffTab = "agent" | "sync" | "export";
export type DestinationState = "ok" | "configured" | "error" | "idle";

export interface HandoffTaskResult {
  id: string;
}

export const MAX_HANDOFF_TASK_CHARS = 20000;
export const MAX_HANDOFF_TASK_SOURCES = 500;

export function computeDestinationStatuses(
  workspace?: Workspace | null,
  liveIntegrations?: IntegrationLiveState,
): { obsidian: DestinationState; zotero: DestinationState; notebooklm: DestinationState } {
  const localCap = liveIntegrations?.credentials ?? workspace?.capabilities?.local_integrations;

  const obsidian: DestinationState = liveIntegrations?.obsidian
    ? liveIntegrations.obsidian.status === "valid"
      ? "ok"
      : "error"
    : workspace?.capabilities?.obsidian_validation?.status === "available"
      ? "configured"
      : "idle";

  const zotero: DestinationState = liveIntegrations?.zotero
    ? ["connected_local_and_web", "connected_web", "connected_local"].includes(
        liveIntegrations.zotero.status,
      )
      ? "ok"
      : "error"
    : localCap?.zotero_configured
      ? "configured"
      : "idle";

  const notebooklm: DestinationState = liveIntegrations?.notebooklm
    ? liveIntegrations.notebooklm.status === "authenticated"
      ? "ok"
      : "error"
    : localCap?.nlm_state_present
      ? "configured"
      : "idle";

  return { obsidian, zotero, notebooklm };
}

const text = (value: unknown) =>
  typeof value === "string" || typeof value === "number" ? String(value) : "";

function strings(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === "string")
    : [];
}

function collectAuthors(value: unknown): string[] {
  if (typeof value === "string") {
    return value.trim() ? [value.trim()] : [];
  }
  if (!Array.isArray(value)) return [];
  return value
    .map((item) => {
      if (typeof item === "string") return item.trim();
      if (item && typeof item === "object") {
        const obj = item as Record<string, unknown>;
        const direct = text(obj.name).trim();
        if (direct) return direct;
        return [text(obj.family).trim(), text(obj.given).trim()]
          .filter(Boolean)
          .join(", ");
      }
      return "";
    })
    .filter(Boolean);
}

function dedupeCaseInsensitive(values: string[]): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const raw of values) {
    const cleaned = raw.trim().replace(/^#+/, "").trim();
    if (!cleaned) continue;
    const key = cleaned.toLocaleLowerCase();
    if (!seen.has(key)) {
      seen.add(key);
      out.push(cleaned);
    }
  }
  return out;
}

function collectTags(record: ResearchRecord): string[] {
  return dedupeCaseInsensitive([...strings(record.data.tags), ...strings(record.data.labels)]);
}

function rawScope(record: ResearchRecord): string {
  return resolveReadingScope(record.data);
}

function originalAbstract(record: ResearchRecord): string {
  return typeof record.data.abstract === "string" ? record.data.abstract.trim() : "";
}

function researcherNotes(record: ResearchRecord): string {
  return typeof record.data.summary === "string" ? record.data.summary.trim() : "";
}

function hasNativeSummary(record: ResearchRecord): boolean {
  return (
    record.kind === "source" &&
    "native_summary_available" in record &&
    (record as { native_summary_available?: unknown }).native_summary_available === true
  );
}

function savedSummary(record: ResearchRecord): string {
  return researcherNotes(record) || originalAbstract(record);
}

function categorySlug(record: ResearchRecord): string {
  return text(record.data.category).trim() || text(record.data.sub_category).trim();
}

function yamlQuote(value: string): string {
  const cleaned = value.replace(/[\r\n\u0085\u2028\u2029]+/g, " ").trim();
  return JSON.stringify(cleaned);
}

function inlineMarkdown(value: string): string {
  return value
    .replace(/[\r\n\u0085\u2028\u2029]+/g, " ")
    .replace(/`/g, "'")
    .trim();
}

export function shellQuote(value: string): string {
  const cleaned = value.replace(/[\r\n\u0085\u2028\u2029]+/g, " ").trim();
  return `'${cleaned.replace(/'/g, "'\\''")}'`;
}

const BIBTEX_SPECIAL: Record<string, string> = {
  "\\": "\\textbackslash{}",
  "{": "\\{",
  "}": "\\}",
  "%": "\\%",
  "&": "\\&",
  "#": "\\#",
  $: "\\$",
  _: "\\_",
  "~": "\\textasciitilde{}",
  "^": "\\textasciicircum{}",
};

export function bibtexEscape(value: string): string {
  return value
    .replace(/[\r\n\u0085\u2028\u2029]+/g, " ")
    .trim()
    .replace(/[\\{}%&#$_~^]/g, (ch) => BIBTEX_SPECIAL[ch] ?? ch);
}

function bibtexVerbatim(value: string): string {
  return value
    .replace(/[\r\n\u0085\u2028\u2029]+/g, " ")
    .replace(/[{}\\]/g, "")
    .trim();
}

export function buildObsidianMarkdown(
  records: ResearchRecord[],
  screenings: Map<string, "include" | "exclude" | null>,
  projectTitle?: string,
  clusterSlug?: string,
): string {
  const safeCluster =
    (clusterSlug || "research-hub")
      .replace(/[^a-z0-9-_]/gi, "-")
      .toLowerCase() || "research-hub";
  if (records.length === 1) {
    const record = records[0];
    const authors = collectAuthors(record.data.authors);
    const tags = collectTags(record);
    const cat = categorySlug(record);
    const doi = cleanBareDoi(record.data.doi);
    const url =
      record.data.locator_kind !== "local-copy"
        ? safeSourceUrl(record.data.locator) || ""
        : "";
    const venue = text(record.data.venue).trim() || text(record.data.journal).trim();
    const year = text(record.data.year).trim();
    const scope = rawScope(record);
    const decision = screenings.get(record.id) ?? "unscreened";
    const identity = text(record.data.identity_status).trim() || "unverified";
    const absText = originalAbstract(record);
    const notesText = researcherNotes(record);
    const working = workingSummary(record)?.text ?? "";
    const nativeBound = hasNativeSummary(record);
    const relevance = text(record.data.relevance).trim();

    const frontmatter = [
      "---",
      `title: ${yamlQuote(text(record.data.title))}`,
      `topic_cluster: ${yamlQuote(safeCluster)}`,
      `authors: [${authors.map(yamlQuote).join(", ")}]`,
      `year: ${year ? yamlQuote(year) : '""'}`,
      `venue: ${yamlQuote(venue)}`,
      `doi: ${yamlQuote(doi)}`,
      `url: ${yamlQuote(url)}`,
      `category: ${yamlQuote(cat)}`,
      `tags: [${tags.map(yamlQuote).join(", ")}]`,
      `reading_scope: ${yamlQuote(scope)}`,
      `screening: ${yamlQuote(decision)}`,
      `identity_status: ${yamlQuote(identity)}`,
      `native_summary_bound: ${nativeBound ? "true" : "false"}`,
      "---",
    ].join("\n");

    const summaryBlocks: string[] = [];
    if (absText && notesText && absText !== notesText) {
      summaryBlocks.push("## Original Abstract", absText, "", "## My Notes", notesText);
    } else if (notesText) {
      summaryBlocks.push("## My Notes", notesText);
    } else if (absText) {
      summaryBlocks.push("## Original Abstract", absText);
    } else {
      summaryBlocks.push("## Summary", "_No abstract or notes recorded yet._");
    }
    if (nativeBound) {
      summaryBlocks.push("", "## Evidence-Bound Structured Summary", "_Registered in Workspace (`native-summary-read` / `native-summary-export`)._");
    }
    if (working) {
      summaryBlocks.push("", "## Working Summary (Unverified Draft)", working);
    }

    const sections = [
      `# ${inlineMarkdown(text(record.data.title))}`,
      "",
      `> Reading scope: \`${inlineMarkdown(scope)}\` · Screening: \`${inlineMarkdown(decision)}\` · Identity: \`${inlineMarkdown(identity)}\``,
      "",
      ...summaryBlocks,
      "",
      "## Relevance",
      relevance || "_No relevance note recorded yet._",
    ];
    return `${frontmatter}\n\n${sections.join("\n")}\n`;
  }

  const allTags = dedupeCaseInsensitive(records.flatMap(collectTags));
  const decisions = new Set(records.map((r) => screenings.get(r.id) ?? "unscreened"));
  const bundleScreening = decisions.size === 1 ? [...decisions][0] : "mixed";
  const frontmatter = [
    "---",
    `title: ${yamlQuote(`${projectTitle || "Research Hub"} — Literature Export (${records.length})`)}`,
    `topic_cluster: ${yamlQuote(safeCluster)}`,
    `category: "bundle"`,
    `reading_scope: "bundle"`,
    `screening: ${yamlQuote(bundleScreening)}`,
    `paper_count: ${records.length}`,
    `tags: [${allTags.map(yamlQuote).join(", ")}]`,
    "---",
  ].join("\n");

  const blocks = records.map((record, index) => {
    const authors = collectAuthors(record.data.authors).join(", ");
    const tags = collectTags(record);
    const cat = categorySlug(record) || "unclassified";
    const doi = text(record.data.doi).trim();
    const url =
      record.data.locator_kind !== "local-copy"
        ? safeSourceUrl(record.data.locator) || ""
        : "";
    const year = text(record.data.year).trim() || "n.d.";
    const scope = rawScope(record);
    const decision = screenings.get(record.id) ?? "unscreened";
    const absText = originalAbstract(record);
    const notesText = researcherNotes(record);
    const working = workingSummary(record)?.text ?? "";
    const nativeBound = hasNativeSummary(record);
    const relevance = text(record.data.relevance).trim();
    const proseParts: string[] = [];
    if (absText && notesText && absText !== notesText) {
      proseParts.push(`\n**Original Abstract:** ${absText}`, `\n**My Notes:** ${notesText}`);
    } else if (notesText) {
      proseParts.push(`\n**My Notes:** ${notesText}`);
    } else if (absText) {
      proseParts.push(`\n**Original Abstract:** ${absText}`);
    }
    if (nativeBound) {
      proseParts.push("\n**Evidence-Bound Summary:** Registered in Workspace.");
    }
    return [
      `## ${index + 1}. ${inlineMarkdown(text(record.data.title))} (${inlineMarkdown(year)})`,
      `- **Authors**: ${inlineMarkdown(authors) || "—"}`,
      `- **Category**: \`${inlineMarkdown(cat)}\` · **Reading scope**: \`${inlineMarkdown(scope)}\` · **Screening**: \`${inlineMarkdown(decision)}\``,
      tags.length ? `- **Tags**: ${tags.map((tag) => `#${inlineMarkdown(tag).replace(/\s+/g, "-")}`).join(" ")}` : null,
      doi ? `- **DOI**: \`${inlineMarkdown(doi)}\`` : null,
      url ? `- **Source**: ${url}` : null,
      ...proseParts,
      working ? `\n### Working Summary (Unverified Draft)\n${working}` : null,
      relevance ? `\n**Relevance**: ${relevance}` : null,
    ]
      .filter(Boolean)
      .join("\n");
  });

  return `${frontmatter}\n\n# ${inlineMarkdown(projectTitle || "Research Hub")} — Literature Bundle (${records.length})\n\n${blocks.join("\n\n---\n\n")}\n`;
}

export function buildNotebookLmSourcePack(
  records: ResearchRecord[],
  projectTitle?: string,
  projectId?: string,
): string {
  const fullText = records.filter((r) => rawScope(r) === "full-text");
  const abstractOrPartial = records.filter((r) => rawScope(r) !== "full-text");
  const slug = (projectId || "research-cluster").replace(/[^a-z0-9-]/gi, "-").toLowerCase();

  const renderEntry = (record: ResearchRecord, index: number) => {
    const authors = collectAuthors(record.data.authors).join(", ");
    const year = text(record.data.year).trim() || "n.d.";
    const doi = text(record.data.doi).trim();
    const scope = rawScope(record);
    const tags = collectTags(record);
    const absText = originalAbstract(record);
    const notesText = researcherNotes(record);
    const working = workingSummary(record)?.text ?? "";
    const nativeBound = hasNativeSummary(record);
    const relevance = text(record.data.relevance).trim();
    const summaryBlocks: string[] = [];
    if (absText && notesText && absText !== notesText) {
      summaryBlocks.push(`\n**Original Abstract:**\n${absText}`, `\n**My Notes:**\n${notesText}`);
    } else if (notesText) {
      summaryBlocks.push(`\n**My Notes:**\n${notesText}`);
    } else if (absText) {
      summaryBlocks.push(`\n**Original Abstract:**\n${absText}`);
    } else {
      summaryBlocks.push("\n[No abstract or notes saved locally.]");
    }
    return [
      `### ${index + 1}. ${inlineMarkdown(text(record.data.title))} (${inlineMarkdown(year)})`,
      `- Authors: ${inlineMarkdown(authors) || "Unknown"}`,
      `- Reading Scope: ${inlineMarkdown(scope)}`,
      `- Category: ${inlineMarkdown(categorySlug(record) || "unclassified")}`,
      ...(nativeBound ? ["- Evidence-Bound Summary: Registered in Workspace"] : []),
      tags.length ? `- Keywords/Labels: ${tags.map(inlineMarkdown).join(", ")}` : null,
      doi ? `- DOI: ${inlineMarkdown(doi)}` : null,
      ...summaryBlocks,
      working ? `\n#### Working Summary (Unverified Draft)\n${working}` : null,
      relevance ? `\nRelevance note: ${relevance}` : null,
    ]
      .filter(Boolean)
      .join("\n");
  };

  return [
    `# NotebookLM Source Pack: ${inlineMarkdown(projectTitle || "Research Hub Literature")}`,
    "",
    "> **Evidence-Boundary Notice for NotebookLM**:",
    `> - Full-text declared sources: ${fullText.length}`,
    `> - Abstract / metadata-only / unknown-scope sources: ${abstractOrPartial.length}`,
    "> - Do NOT attribute detailed experimental methods, sample sizes, or p-values to abstract-only or metadata-only items unless verified in full text.",
    "",
    "## CLI Cluster & NotebookLM Commands",
    "> Upload this `.md` file directly to NotebookLM, or prepare a dedicated pipeline cluster for ONLY these papers before bundling:",
    "```bash",
    `# 1. Create (or reuse) a dedicated pipeline cluster for this selection:`,
    `research-hub clusters new --query ${shellQuote(projectTitle || slug)} --slug ${slug}`,
    `# 2. Preview ingesting ONLY the selected papers JSON, then re-run without --dry-run on approval:`,
    `research-hub ingest --input <papers.json> --cluster ${slug} --dry-run`,
    `# 3. Bundle the ingested cluster and preview NotebookLM upload:`,
    `research-hub notebooklm bundle --cluster ${slug}`,
    `research-hub notebooklm upload --cluster ${slug} --dry-run`,
    `# After inspecting dry-run output:`,
    `research-hub notebooklm upload --cluster ${slug} --create-if-missing`,
    "```",
    "",
    `## Full-Text Declared Sources (${fullText.length})`,
    fullText.length
      ? fullText.map(renderEntry).join("\n\n")
      : "_None in the current selection. Attach or ingest full-text PDFs before generating full-text NotebookLM claims._",
    "",
    `## Abstract-Only & Metadata Sources (${abstractOrPartial.length})`,
    abstractOrPartial.length
      ? abstractOrPartial.map(renderEntry).join("\n\n")
      : "_None._",
    "",
  ].join("\n");
}

export function buildBibtexExport(
  records: ResearchRecord[],
  citeKeyMap?: ReadonlyMap<string, string>,
): string {
  const resolvedKeys = citeKeyMap ?? buildCiteKeyMap(records);
  const usedKeys = new Set<string>();
  return (
    records
      .map((record, index) => {
        let key = resolvedKeys.get(record.id) || makeCiteKey(record, index);
        if (usedKeys.has(key)) {
          let suffix = 2;
          while (usedKeys.has(`${key}_${suffix}`)) suffix++;
          key = `${key}_${suffix}`;
        }
        usedKeys.add(key);
        const authors = collectAuthors(record.data.authors).join(" and ");
        const venue = text(record.data.venue).trim() || text(record.data.journal).trim();
        const year = text(record.data.year).trim();
        const doi = cleanBareDoi(record.data.doi);
        const url =
          record.data.locator_kind !== "local-copy"
            ? safeSourceUrl(record.data.locator) || ""
            : "";
        const tags = dedupeCaseInsensitive([categorySlug(record), ...collectTags(record)].filter(Boolean));
        const summary = savedSummary(record);
        const scope = rawScope(record);
        const identity = text(record.data.identity_status).trim() || "unverified";
        const fields: [string, string][] = [
          ["title", bibtexEscape(text(record.data.title))],
          authors ? ["author", bibtexEscape(authors)] : ["", ""],
          year ? ["year", bibtexVerbatim(year)] : ["", ""],
          venue ? ["journal", bibtexEscape(venue)] : ["", ""],
          doi ? ["doi", bibtexVerbatim(doi)] : ["", ""],
          url ? ["url", bibtexVerbatim(url)] : ["", ""],
          tags.length ? ["keywords", bibtexEscape(tags.join(", "))] : ["", ""],
          summary ? ["abstract", bibtexEscape(summary)] : ["", ""],
          ["note", bibtexEscape(`Reading scope: ${scope}; Identity: ${identity}`)],
        ].filter(([k, v]) => Boolean(k && v)) as [string, string][];

        return `@article{${key},\n${fields.map(([k, v]) => `  ${k} = {${v}}`).join(",\n")}\n}`;
      })
      .join("\n\n") + "\n"
  );
}

export function buildAgentHandoffPrompt({
  preset,
  records,
  screenings,
  projectId,
  projectTitle,
  taskId,
  locale,
  maxChars,
}: {
  preset: HandoffPresetId;
  records: ResearchRecord[];
  screenings: Map<string, "include" | "exclude" | null>;
  projectId?: string;
  projectTitle?: string;
  taskId?: string;
  locale: Locale;
  maxChars?: number;
}): {
  operation: "synthesize" | "frame";
  skill?: string;
  prompt: string;
  truncatedCount: number;
} {
  const pid = projectId || "<project-id>";
  const resolvedTaskId = taskId?.trim() || "<task-id>";
  const matrixProposalPath = `proposals/${resolvedTaskId}-literature-matrix.md`;
  const summaryProposalPath = `proposals/${resolvedTaskId}-summary.md`;
  const clusterSlug = (projectId || "selected-cluster").replace(/[^a-z0-9-]/gi, "-").toLowerCase();
  const fullTextCount = records.filter((r) => rawScope(r) === "full-text").length;
  const abstractCount = records.length - fullTextCount;
  const workspaceCount = records.filter((r) => r.kind === "source").length;
  const obsidianCount = records.filter((r) => r.kind === "library-note").length;
  const paperLines = records.map((record, index) => {
    const year = text(record.data.year).trim() || "n.d.";
    const cat = categorySlug(record) || "unclassified";
    const scope = rawScope(record);
    const doi = text(record.data.doi).trim();
    const url =
      record.data.locator_kind !== "local-copy"
        ? safeSourceUrl(record.data.locator) || ""
        : "";
    const tags = collectTags(record);
    const decision = screenings.get(record.id) ?? "unscreened";
    const absText = originalAbstract(record).replace(/\s+/g, " ").trim();
    const notesText = researcherNotes(record).replace(/\s+/g, " ").trim();
    const absSnippet = absText
      ? absText.length > 240
        ? `${absText.slice(0, 237)}...`
        : absText
      : "";
    const notesSnippet =
      notesText && notesText !== absText
        ? notesText.length > 200
          ? `${notesText.slice(0, 197)}...`
          : notesText
        : "";
    const parts = [
      `${index + 1}. "${inlineMarkdown(text(record.data.title))}" (${inlineMarkdown(year)})`,
      `${record.kind === "source" ? "source_record_id" : "note_id"}=${record.id}`,
      `origin=${record.kind === "source" ? "workspace" : "obsidian-readonly"}`,
      `category=${inlineMarkdown(cat)}`,
      `reading_scope=${inlineMarkdown(scope)}`,
      `screening=${decision}`,
      hasNativeSummary(record) ? "evidence_bound_summary=registered" : null,
      tags.length ? `labels=[${tags.map(inlineMarkdown).join(", ")}]` : null,
      doi ? `doi=${inlineMarkdown(doi)}` : null,
      url ? `url=${url}` : null,
      absSnippet ? `original_abstract="${inlineMarkdown(absSnippet)}"` : null,
      notesSnippet ? `my_notes="${inlineMarkdown(notesSnippet)}"` : null,
    ].filter(Boolean);
    return parts.join(" | ");
  });

  const promptCopy = pickLocale(locale, {
    en: {
      header: [
        `# Research Hub AI Agent Handoff`,
        `- Project: ${inlineMarkdown(projectTitle || pid)} (\`${pid}\`)`,
        `- Target sources: ${records.length} (Workspace: ${workspaceCount}, Obsidian read-only: ${obsidianCount} | full-text declared: ${fullTextCount}, abstract/metadata/unknown: ${abstractCount})`,
        "",
      ],
      zoteroObsidian: [
        "## Task: Convert & Sync to Zotero + Obsidian",
        "1. Verify DOI / bibliographic identity for the sources below while preserving `category`, `labels`, and `reading_scope` (NEVER promote `abstract` or `metadata` items to `full-text`).",
        "2. Create or confirm the target cluster (`research-hub clusters new --query \"<topic>\" --slug <cluster-slug>`), prepare the ingest JSON, and run a **dry-run preview first**:",
        `   \`research-hub ingest --input <papers.json> --cluster ${clusterSlug} --dry-run\``,
        "3. Report the dry-run diff (adds / skips / categories / labels) and **wait for my explicit approval** before re-running without `--dry-run` to write to Zotero or Obsidian (if Obsidian v1.12+ official CLI or `obsidianmd/obsidian-skills` is enabled, use it after approval so Wikilinks and Obsidian Bases stay indexed).",
        "4. After approval and ingest, inspect the updated workspace via `research-hub project show --root <workspace-root> --project " + pid + "` or MCP workspace tools.",
      ],
      notebooklmBrief: [
        "## Task: Prepare NotebookLM Bundle & Verify Brief",
        "1. Separate full-text PDF sources from abstract-only / metadata-only sources below and explicitly mark evidence boundaries.",
        "2. Workspace projects are separate from pipeline clusters: create or pick a dedicated cluster for ONLY these selected papers (or upload the exported NotebookLM Source Pack `.md` directly):",
        `   \`research-hub clusters new --query "<topic>" --slug ${clusterSlug}\``,
        `   \`research-hub ingest --input <papers.json> --cluster ${clusterSlug} --dry-run\``,
        "3. After confirming the cluster holds only the intended papers, bundle and preview upload first (never upload without showing dry-run output):",
        `   \`research-hub notebooklm bundle --cluster ${clusterSlug}\``,
        `   \`research-hub notebooklm upload --cluster ${clusterSlug} --dry-run\``,
        "4. Check NotebookLM session health via `research-hub doctor`; after my approval, upload with `--create-if-missing`, generate the brief, and audit every citation with `notebooklm-brief-verifier`.",
      ],
      sevenSectionSummary: [
        "## Task: Generate Structured Summaries (`paper-summarize`)",
        "1. Using each paper's true `reading_scope`, run `paper-summarize` with verbatim evidence quotes and `supported` / `analyst_inference` / `unknown` status labels (empirical papers use all 7 sections: `why`, `objective`, `methods`, `findings`, `conclusions`, `key_points`, `limitations`; theoretical/conceptual papers may use a 5-section prose structure or map across the 7 `sections` keys marking unstated empirical slots `unknown`).",
        "2. For `abstract` or `metadata` items, mark unstated methods/limitations honestly as `unknown`—never invent full-text claims.",
        `3. **Evidence-artifact check**: Before importing, inspect \`research-hub project native-summary-context --root <workspace-root> --project ${pid} --source-record-id <source_record_id>\`. ONLY if the target \`source_record_id\` owns a current UTF-8 \`.txt\` or \`.md\` \`role="evidence"\` artifact, write the \`native-source-summary-v1\` JSON envelope (binding \`source_record_id\`, all 7 \`sections\` keys, and \`selections\` offsets) and import via:`,
        `   \`research-hub project native-summary-import --root <workspace-root> --project ${pid} --path <relative-envelope.json>\``,
        `4. **Reviewable proposal fallback**: If a paper only has \`abstract\` / \`metadata\` or an unextracted \`.pdf\` (no UTF-8 \`.txt\`/\`.md\` evidence artifact), do NOT fabricate an invalid \`native-summary-import\` envelope—write a reviewable Markdown draft to \`${summaryProposalPath}\` instead.`,
      ],
      triageGap: [
        "## Task: Build Literature Triage Matrix & Research Gaps",
        "1. Run `literature-triage-matrix` over the filtered cohort below (question, method, dataset, limitations, reading scope, labels).",
        "2. Run `gap-to-topic` to assess evidence-grounded research gaps citing exact `source_record_id` entries (0 justified gaps is a valid outcome—do not force a quota or present `abstract-only` inferences as established conclusions).",
        `3. Write the proposal output to \`${matrixProposalPath}\` (substituting the real task ID from \`packet.json\` if \`<task-id>\` is shown; NEVER write to protected \`.research/literature_matrix.md\`) and return the draft for human review before recording claims into the Research Hub evidence ledger.`,
      ],
      listHeading: "## Selected Sources",
      suffix: (omitted: number) =>
        `\n… (${omitted} additional source line(s) omitted to stay within the 20,000-char limit; all selected workspace source records remain bound in packet.json records & selected_source_ids.)`,
    },
    "zh-TW": {
      header: [
        `# Research Hub AI 助理交接指令`,
        `- 專案：${inlineMarkdown(projectTitle || pid)} (\`${pid}\`)`,
        `- 目標文獻：共 ${records.length} 篇（Workspace 證據：${workspaceCount}，Obsidian 唯讀：${obsidianCount}｜全文宣告：${fullTextCount}，僅摘要／書目／未知：${abstractCount}）`,
        "",
      ],
      zoteroObsidian: [
        "## 任務目標：轉換並同步至 Zotero 與 Obsidian",
        "1. 先為下列文獻驗證 DOI / 書目身分，保留 `category`、`labels`（關鍵字標籤）與 `reading_scope`（切勿將 `abstract` 或 `metadata` 誤標為 `full-text`）。",
        "2. 確認或建立目標群組（`research-hub clusters new --query \"<topic>\" --slug <cluster-slug>`），產出標準 ingest JSON 後**先執行 dry-run 預覽**：",
        `   \`research-hub ingest --input <papers.json> --cluster ${clusterSlug} --dry-run\``,
        "3. 將 dry-run 差異（新增／略過／標籤／分類）回報給我確認；**獲得明確核准後**才移除 `--dry-run` 寫入 Zotero 與 Obsidian Vault（若本機已啟用 Obsidian v1.12+ 官方 CLI 或 `obsidianmd/obsidian-skills`，亦可在核准後透過官方 CLI 更新索引與 Bases 檢視）。",
        `4. 核准並同步完成後，可透過 \`research-hub project show --root <workspace-root> --project ${pid}\` 或 MCP 工作區工具檢視最新專案狀態。`,
      ],
      notebooklmBrief: [
        "## 任務目標：打包送進 NotebookLM 並驗證簡報",
        "1. 先區分下列文獻哪些已有全文 PDF、哪些僅有摘要（Abstract only）；對僅摘要文獻明確標示證據邊界，不可將摘要推論當作全文方法。",
        "2. 注意工作區專案不等於管線 Cluster：請先建立或指定專用 Cluster，並將**僅限此次選定的文獻**透過 dry-run 審核後匯入該 Cluster（或直接上傳匯出的 NotebookLM 來源包 `.md`）：",
        `   \`research-hub clusters new --query "<topic>" --slug ${clusterSlug}\``,
        `   \`research-hub ingest --input <papers.json> --cluster ${clusterSlug} --dry-run\``,
        "3. 確認該 Cluster 僅含選定文獻後，執行打包與乾跑預覽：",
        `   \`research-hub notebooklm bundle --cluster ${clusterSlug}\``,
        `   \`research-hub notebooklm upload --cluster ${clusterSlug} --dry-run\``,
        "4. 檢查 NotebookLM 登入狀態（`research-hub doctor`）；經我確認後才加上 `--create-if-missing` 上傳並產生簡報，最後用 `notebooklm-brief-verifier` 核對每條引用。",
      ],
      sevenSectionSummary: [
        "## 任務目標：精讀並產出結構化摘要（paper-summarize）",
        "1. 依據每篇文獻的實際可讀範圍（`reading_scope`）使用 `paper-summarize` 產出結構化摘要，附上原文引句與 `supported` / `analyst_inference` / `unknown` 標記（實證論文填齊 7 個 `sections` 鍵：`why`, `objective`, `methods`, `findings`, `conclusions`, `key_points`, `limitations`；理論／概念論文在提案草稿可採 5 段式，若寫入 JSON 封包則須具備全部 7 鍵並將未提及項目標為 `unknown`）。",
        "2. 若文獻僅為 `abstract` 或 `metadata`，未提及的方法／限制必須誠實標記為 `unknown`，不可腦補。",
        `3. **證據檔案前置檢查**：匯入前請先執行 \`research-hub project native-summary-context --root <workspace-root> --project ${pid} --source-record-id <source_record_id>\`。唯有該 \`source_record_id\` 已綁定有效的 UTF-8 \`.txt\` 或 \`.md\` \`role="evidence"\` 證據檔時，才產出 \`native-source-summary-v1\` 封包（綁定 \`source_record_id\`、全部 7 個 \`sections\` 鍵與 \`selections\` 區間）並匯入：`,
        `   \`research-hub project native-summary-import --root <workspace-root> --project ${pid} --path <relative-envelope.json>\``,
        `4. **可審閱提案退路**：若文獻僅有 \`abstract\`／\`metadata\` 或尚未轉檔的 \`.pdf\`（無 UTF-8 \`.txt\`／\`.md\` 證據檔），切勿強行產生無效的 \`native-summary-import\` 封包，請改輸出可審閱的 Markdown 草稿至 \`${summaryProposalPath}\`。`,
      ],
      triageGap: [
        "## 任務目標：建立文獻比較矩陣並找出研究缺口",
        "1. 針對下列已篩選的文獻群組，使用 `literature-triage-matrix` 建立比較表（研究問題、方法、資料集、關鍵限制、閱讀範圍、標籤）。",
        "2. 使用 `gap-to-topic` 檢驗並歸納有證據支撐的研究缺口（標明支撐文獻 `source_record_id` 與證據限制；若現有證據顯示無缺口，0 個亦屬有效結論，切勿硬湊數量或將 `abstract-only` 推論寫成已驗證定論）。",
        `3. 請將矩陣草稿輸出至 \`${matrixProposalPath}\`（若顯示 \`<task-id>\` 請代換為 \`packet.json\` 的實際任務 ID；切勿寫入受保護的 \`.research/literature_matrix.md\`），再交由我在 Research Hub 審查與納入研究問題／證據台帳。`,
      ],
      listHeading: "## 文獻清單",
      suffix: (omitted: number) =>
        `\n…（為符合 20,000 字元上限，略去其餘 ${omitted} 篇摘要列；所有選定的工作區文獻紀錄仍完整綁定於 packet.json 的 records 與 selected_source_ids。）`,
    },
    "zh-CN": {
      header: [
        `# Research Hub AI 助手交接指令`,
        `- 项目：${inlineMarkdown(projectTitle || pid)} (\`${pid}\`)`,
        `- 目标文献：共 ${records.length} 篇（Workspace 证据：${workspaceCount}，Obsidian 只读：${obsidianCount}｜全文声明：${fullTextCount}，仅摘要／书目／未知：${abstractCount}）`,
        "",
      ],
      zoteroObsidian: [
        "## 任务目标：转换并同步至 Zotero 与 Obsidian",
        "1. 先为下列文献验证 DOI / 书目信息，保留 `category`、`labels`（关键词标签）与 `reading_scope`（切勿将 `abstract` 或 `metadata` 误标为 `full-text`）。",
        "2. 确认或创建目标分组（`research-hub clusters new --query \"<topic>\" --slug <cluster-slug>`），生成标准 ingest JSON 后**先执行 dry-run 预览**：",
        `   \`research-hub ingest --input <papers.json> --cluster ${clusterSlug} --dry-run\``,
        "3. 将 dry-run 差异（新增／跳过／标签／分类）向我汇报确认；**获得明确批准后**再移除 `--dry-run` 写入 Zotero 与 Obsidian Vault（若本地已启用 Obsidian v1.12+ 官方 CLI 或 `obsidianmd/obsidian-skills`，也可在批准后通过官方 CLI 更新索引与 Bases 视图）。",
        `4. 批准并同步完成后，可通过 \`research-hub project show --root <workspace-root> --project ${pid}\` 或 MCP 工作区工具查看最新项目状态。`,
      ],
      notebooklmBrief: [
        "## 任务目标：打包送入 NotebookLM 并核验简报",
        "1. 先区分下列文献哪些已有全文 PDF、哪些仅有摘要（Abstract only）；对仅摘要文献明确标示证据边界，不可将摘要推论当作全文方法。",
        "2. 注意工作区项目不等同于管线 Cluster：请先创建或指定专用 Cluster，并将**仅限此次选定的文献**经 dry-run 审阅后导入该 Cluster（或直接上传导出的 NotebookLM 来源包 `.md`）：",
        `   \`research-hub clusters new --query "<topic>" --slug ${clusterSlug}\``,
        `   \`research-hub ingest --input <papers.json> --cluster ${clusterSlug} --dry-run\``,
        "3. 确认该 Cluster 仅包含选定文献后，执行打包与试运行预览：",
        `   \`research-hub notebooklm bundle --cluster ${clusterSlug}\``,
        `   \`research-hub notebooklm upload --cluster ${clusterSlug} --dry-run\``,
        "4. 检查 NotebookLM 登录状态（`research-hub doctor`）；经我确认后再添加 `--create-if-missing` 上传并生成简报，最后用 `notebooklm-brief-verifier` 核对每条引文。",
      ],
      sevenSectionSummary: [
        "## 任务目标：精读并生成结构化摘要（paper-summarize）",
        "1. 依据每篇文献的实际可读范围（`reading_scope`）使用 `paper-summarize` 生成结构化摘要，附上原文引句与 `supported` / `analyst_inference` / `unknown` 标记（实证论文需填齐 7 个 `sections` 键：`why`, `objective`, `methods`, `findings`, `conclusions`, `key_points`, `limitations`；理论／概念论文在提案草稿可采用 5 段式，若写入 JSON 封包则须包含全部 7 键并将未提及项目标为 `unknown`）。",
        "2. 若文献仅为 `abstract` 或 `metadata`，未提及的方法／局限必须如实标记为 `unknown`，切勿臆测补全。",
        `3. **证据文件前置检查**：导入前请先运行 \`research-hub project native-summary-context --root <workspace-root> --project ${pid} --source-record-id <source_record_id>\`。仅当该 \`source_record_id\` 已绑定有效的 UTF-8 \`.txt\` 或 \`.md\` \`role="evidence"\` 证据文件时，才生成 \`native-source-summary-v1\` 封包（绑定 \`source_record_id\`、全部 7 个 \`sections\` 键与 \`selections\` 区间）并导入：`,
        `   \`research-hub project native-summary-import --root <workspace-root> --project ${pid} --path <relative-envelope.json>\``,
        `4. **可审阅提案回退**：若文献仅有 \`abstract\`／\`metadata\` 或未提取文本的 \`.pdf\`（无 UTF-8 \`.txt\`／\`.md\` 证据文件），切勿强行生成无效的 \`native-summary-import\` 封包，请改将可审阅的 Markdown 草稿输出至 \`${summaryProposalPath}\`。`,
      ],
      triageGap: [
        "## 任务目标：构建文献筛选矩阵并识别研究缺口",
        "1. 针对下列已筛选的文献队列，使用 `literature-triage-matrix` 构建对比表（研究问题、方法、数据集、关键局限、阅读范围、标签）。",
        "2. 使用 `gap-to-topic` 检验并归纳有证据支撑的研究缺口（标明支撑文献 `source_record_id` 与证据局限；若现有证据显示无缺口，0 个亦属有效结论，切勿硬凑数量或将 `abstract-only` 推论写成已验证定论）。",
        `3. 请将矩阵草稿输出至 \`${matrixProposalPath}\`（若显示 \`<task-id>\` 请替换为 \`packet.json\` 中的实际任务 ID；切勿写入受保护的 \`.research/literature_matrix.md\`），再交由我在 Research Hub 审阅并纳入研究问题／证据台账。`,
      ],
      listHeading: "## 文献清单",
      suffix: (omitted: number) =>
        `\n…（为符合 20,000 字符上限，略去其余 ${omitted} 条摘要行；所有选定的工作区文献记录仍完整绑定于 packet.json 的 records 与 selected_source_ids。）`,
    },
  });

  const header = promptCopy.header;
  let instructions: string[];
  let operation: "synthesize" | "frame" = "synthesize";
  let skill: string | undefined;

  if (preset === "zotero-obsidian") {
    instructions = promptCopy.zoteroObsidian;
  } else if (preset === "notebooklm-brief") {
    instructions = promptCopy.notebooklmBrief;
  } else if (preset === "seven-section-summary") {
    instructions = promptCopy.sevenSectionSummary;
    skill = "paper-summarize";
  } else {
    operation = "synthesize";
    skill = "literature-triage-matrix";
    instructions = promptCopy.triageGap;
  }

  const listHeading = promptCopy.listHeading;
  const prefix = [...header, ...instructions, "", listHeading].join("\n");

  if (maxChars === undefined) {
    return {
      operation,
      ...(skill ? { skill } : {}),
      prompt: [prefix, ...paperLines].join("\n"),
      truncatedCount: 0,
    };
  }

  const fullText = [prefix, ...paperLines].join("\n");
  if (fullText.length <= maxChars) {
    return {
      operation,
      ...(skill ? { skill } : {}),
      prompt: fullText,
      truncatedCount: 0,
    };
  }

  const reserve = 220;
  const budget = Math.max(prefix.length + 1, maxChars - reserve);
  const kept: string[] = [];
  let currentLen = prefix.length;
  for (const line of paperLines) {
    if (currentLen + 1 + line.length > budget) break;
    kept.push(line);
    currentLen += 1 + line.length;
  }
  const omitted = paperLines.length - kept.length;
  const suffix = promptCopy.suffix(omitted);
  const bounded = ([prefix, ...kept].join("\n") + suffix).slice(0, maxChars);
  return {
    operation,
    ...(skill ? { skill } : {}),
    prompt: bounded,
    truncatedCount: omitted,
  };
}

function downloadTextFile(filename: string, content: string, mime: string) {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

const FOCUSABLE_SELECTOR =
  'a[href], button:not(:disabled), textarea:not(:disabled), input:not(:disabled), select:not(:disabled), [tabindex]:not([tabindex="-1"])';

export function AgentHandoffModal({
  open,
  initialScope,
  selectedRecord,
  filteredRecords,
  screenings,
  screeningRecords,
  projectId,
  projectTitle,
  projectRevision,
  workspace,
  liveIntegrations,
  citeKeyMap,
  locale: explicitLocale,
  t,
  onClose,
  onCreateHandoffTask,
  onNavigateReview,
  onOpenSetup,
  onCopyMasterMarkdown,
  onExportMasterCsv,
}: {
  open: boolean;
  initialScope: HandoffScope;
  selectedRecord?: ResearchRecord;
  filteredRecords: ResearchRecord[];
  screenings: Map<string, "include" | "exclude" | null>;
  screeningRecords?: ResearchRecord[];
  projectId?: string;
  projectTitle?: string;
  projectRevision?: string;
  workspace?: Workspace | null;
  liveIntegrations?: IntegrationLiveState;
  citeKeyMap?: ReadonlyMap<string, string>;
  locale?: Locale;
  t: Translate;
  onClose: () => void;
  onCreateHandoffTask?: (payload: {
    operation: "synthesize" | "frame";
    instructions: string;
    selected_source_ids?: string[];
    skill?: string;
  }) => Promise<HandoffTaskResult>;
  onNavigateReview?: (taskId?: string) => void;
  onOpenSetup?: () => void;
  onCopyMasterMarkdown?: (records?: ResearchRecord[]) => Promise<boolean>;
  onExportMasterCsv?: (records?: ResearchRecord[]) => void;
}) {
  const dialogId = useId();
  const backdropRef = useRef<HTMLDivElement>(null);
  const modalRef = useRef<HTMLElement>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);
  const wasOpenRef = useRef(false);

  const [tab, setTab] = useState<HandoffTab>("agent");
  const [scope, setScope] = useState<HandoffScope>(
    initialScope === "selected" && selectedRecord ? "selected" : "filtered",
  );
  const [preset, setPreset] = useState<HandoffPresetId>("zotero-obsidian");
  const [customPrompt, setCustomPrompt] = useState<string | null>(null);
  const [statusNote, setStatusNote] = useState<{ tone: "good" | "bad"; text: string } | null>(null);
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<unknown>(null);
  const [createdTaskId, setCreatedTaskId] = useState<string | null>(null);

  const locale: Locale =
    explicitLocale ??
    (t("language") === "界面语言"
      ? "zh-CN"
      : t("language") === "介面語言"
        ? "zh-TW"
        : "en");

  // Initialize state and capture trigger focus ONLY on closed -> open transition (never on background refreshes).
  useEffect(() => {
    const justOpened = open && !wasOpenRef.current;
    wasOpenRef.current = open;
    if (!justOpened) return;
    previousFocusRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
    setScope(initialScope === "selected" && selectedRecord ? "selected" : "filtered");
    setCustomPrompt(null);
    setStatusNote(null);
    setCreateError(null);
    setCreatedTaskId(null);
    const frame = requestAnimationFrame(() => headingRef.current?.focus());
    return () => cancelAnimationFrame(frame);
  }, [open, initialScope, selectedRecord?.id]);

  // If the currently selected paper disappears while open, fall back cleanly to filtered set.
  useEffect(() => {
    if (open && scope === "selected" && !selectedRecord) {
      setScope("filtered");
    }
  }, [open, scope, selectedRecord]);

  // Background inertness + focus restoration on close/unmount (reference-counted with CommandPalette).
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  const suppressFocusRestoreRef = useRef(false);
  useEffect(() => {
    if (!open) return;
    suppressFocusRestoreRef.current = false;
    const handleDismissOverlays = () => {
      suppressFocusRestoreRef.current = true;
      onCloseRef.current();
    };
    window.addEventListener("research-hub:dismiss-overlays", handleDismissOverlays);
    const releaseBackground = acquireModalBackgroundLock(backdropRef.current);
    return () => {
      window.removeEventListener("research-hub:dismiss-overlays", handleDismissOverlays);
      releaseBackground();
      const prev = previousFocusRef.current;
      if (!suppressFocusRestoreRef.current && prev && prev.isConnected && !prev.closest("[inert]")) {
        prev.focus();
      }
    };
  }, [open]);

  // Escape dismissal & Tab/Shift+Tab focus containment inside modal.
  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (backdropRef.current?.hasAttribute("inert")) return;
      if (event.key === "Escape") {
        event.stopPropagation();
        onClose();
        return;
      }
      if (event.key === "Tab" && modalRef.current) {
        const focusables = Array.from(
          modalRef.current.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR),
        ).filter((el) => el.offsetParent !== null || el === document.activeElement);
        if (!focusables.length) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        const active = document.activeElement as HTMLElement | null;
        if (event.shiftKey) {
          if (!active || active === first || active === headingRef.current || !modalRef.current.contains(active)) {
            event.preventDefault();
            last.focus();
          }
        } else if (!active || active === last || !modalRef.current.contains(active)) {
          event.preventDefault();
          first.focus();
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  const targetRecords = useMemo(() => {
    if (scope === "selected" && selectedRecord) return [selectedRecord];
    return filteredRecords;
  }, [scope, selectedRecord, filteredRecords]);

  const workspaceSourceIds = useMemo(
    () => targetRecords.filter((r) => r.kind === "source").map((r) => r.id),
    [targetRecords],
  );
  const obsidianNoteCount = useMemo(
    () => targetRecords.filter((r) => r.kind === "library-note").length,
    [targetRecords],
  );
  const exceedsSourceCap = workspaceSourceIds.length > MAX_HANDOFF_TASK_SOURCES;

  const generated = useMemo(
    () =>
      buildAgentHandoffPrompt({
        preset,
        records: targetRecords,
        screenings,
        projectId,
        projectTitle,
        taskId: createdTaskId ?? undefined,
        locale,
      }),
    [preset, targetRecords, screenings, projectId, projectTitle, createdTaskId, locale],
  );

  const boundedTaskPrompt = useMemo(
    () =>
      buildAgentHandoffPrompt({
        preset,
        records: targetRecords,
        screenings,
        projectId,
        projectTitle,
        taskId: createdTaskId ?? undefined,
        locale,
        maxChars: MAX_HANDOFF_TASK_CHARS,
      }),
    [preset, targetRecords, screenings, projectId, projectTitle, createdTaskId, locale],
  );

  const effectivePrompt = customPrompt ?? generated.prompt;
  const userEditedTooLong =
    customPrompt !== null && customPrompt.length > MAX_HANDOFF_TASK_CHARS;
  const autoWillTruncate =
    customPrompt === null && generated.prompt.length > MAX_HANDOFF_TASK_CHARS;
  const fullTextCount = targetRecords.filter((r) => rawScope(r) === "full-text").length;
  const abstractOnlyCount = targetRecords.length - fullTextCount;

  if (!open) return null;

  const dest = computeDestinationStatuses(workspace, liveIntegrations);

  async function copyText(content: string, successMessage: string) {
    if (!navigator.clipboard?.writeText) {
      setStatusNote({ tone: "bad", text: t("handoffCopyFailed") });
      return;
    }
    try {
      await navigator.clipboard.writeText(content);
      setStatusNote({ tone: "good", text: successMessage });
    } catch {
      setStatusNote({ tone: "bad", text: t("handoffCopyFailed") });
    }
  }

  async function handleCreateTask() {
    if (
      !onCreateHandoffTask ||
      creating ||
      !workspaceSourceIds.length ||
      userEditedTooLong ||
      exceedsSourceCap
    ) {
      return;
    }
    setCreating(true);
    setCreateError(null);
    setStatusNote(null);
    try {
      const instructions =
        customPrompt !== null ? customPrompt : boundedTaskPrompt.prompt;
      const created = await onCreateHandoffTask({
        operation: generated.operation,
        instructions,
        selected_source_ids: workspaceSourceIds,
        ...(generated.skill ? { skill: generated.skill } : {}),
      });
      setCreatedTaskId(created.id);
      setStatusNote({ tone: "good", text: t("handoffTaskCreated") });
    } catch (failure) {
      setCreateError(failure);
    } finally {
      setCreating(false);
    }
  }

  const slugBase = (projectId || "research-hub").replace(/[^a-z0-9-_]/gi, "-");
  const obsidianVaultName = resolveObsidianVaultName(workspace, liveIntegrations);
  const obsidianAppUri = buildObsidianUri(obsidianVaultName);
  const exportKeyMap = useMemo(
    () => citeKeyMap ?? buildCiteKeyMap(filteredRecords.length ? filteredRecords : targetRecords),
    [citeKeyMap, filteredRecords, targetRecords],
  );

  const presets: { id: HandoffPresetId; title: string; desc: string }[] = [
    {
      id: "zotero-obsidian",
      title: t("handoffPresetSyncTitle"),
      desc: t("handoffPresetSyncDesc"),
    },
    {
      id: "notebooklm-brief",
      title: t("handoffPresetNlmTitle"),
      desc: t("handoffPresetNlmDesc"),
    },
    {
      id: "seven-section-summary",
      title: t("handoffPresetSummaryTitle"),
      desc: t("handoffPresetSummaryDesc"),
    },
    {
      id: "triage-gap",
      title: t("handoffPresetMatrixTitle"),
      desc: t("handoffPresetMatrixDesc"),
    },
  ];

  const statusText = (state: DestinationState) =>
    state === "ok"
      ? t("pipelineStatusOk")
      : state === "configured"
        ? t("pipelineStatusConfigured")
        : state === "error"
          ? t("pipelineStatusError")
          : onOpenSetup
            ? t("pipelineStatusIdle")
            : t("pipelineStatusIdleReadOnly");

  return createPortal(
    <div
      ref={backdropRef}
      className="handoff-backdrop"
      role="presentation"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <section
        ref={modalRef}
        id={dialogId}
        role="dialog"
        aria-modal="true"
        aria-labelledby={`${dialogId}-title`}
        className="handoff-modal"
      >
        <header className="handoff-modal-header">
          <div>
            <h2 ref={headingRef} id={`${dialogId}-title`} tabIndex={-1}>
              {t("handoffModalTitle")}
            </h2>
            <p className="small muted">{t("handoffModalSubtitle")}</p>
          </div>
          <button
            type="button"
            className="button secondary small icon-btn"
            onClick={onClose}
            aria-label={t("integrationClose")}
            data-tooltip={t("integrationClose")}
            data-tooltip-pos="bottom-end"
          >
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true" focusable="false">
              <path d="M18 6 6 18" />
              <path d="m6 6 12 12" />
            </svg>
          </button>
        </header>

        <div className="handoff-context-strip">
          <div className="handoff-scope-switch" role="group" aria-label={t("handoffScopeLabel")}>
            {selectedRecord && (
              <button
                type="button"
                aria-pressed={scope === "selected"}
                onClick={() => {
                  setScope("selected");
                  setCustomPrompt(null);
                  setCreatedTaskId(null);
                }}
              >
                {t("handoffScopeSelected")} (1)
              </button>
            )}
            <button
              type="button"
              aria-pressed={scope === "filtered"}
              onClick={() => {
                setScope("filtered");
                setCustomPrompt(null);
                setCreatedTaskId(null);
              }}
            >
              {t("handoffScopeFiltered")} ({filteredRecords.length})
            </button>
          </div>
          <div className="handoff-boundary-chips">
            {(scope === "filtered" || obsidianNoteCount > 0) && (
              <div className="handoff-scope-breakdown" aria-label={t("handoffScopeLabel")}>
                <span>{t("handoffBreakdownFiltered")}: {targetRecords.length}</span>
                <span>{t("handoffBreakdownWorkspace")}: {workspaceSourceIds.length}</span>
                <span>{t("handoffBreakdownObsidian")}: {obsidianNoteCount}</span>
              </div>
            )}
            <span className="scope-pill scope-full">
              {t("catalogFullTextDeclared")}: {fullTextCount}
            </span>
            <span className="scope-pill scope-abstract">
              {t("handoffAbstractOrMetaCount")}: {abstractOnlyCount}
            </span>
          </div>
        </div>

        <div className="handoff-tabs" role="tablist" aria-label={t("handoffModalTitle")}>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "agent"}
            onClick={() => setTab("agent")}
          >
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
              <path d="M12 3v4" />
              <path d="M12 17v4" />
              <path d="m4.93 4.93 2.83 2.83" />
              <path d="m16.24 16.24 2.83 2.83" />
              <path d="M3 12h4" />
              <path d="M17 12h4" />
              <circle cx="12" cy="12" r="3" />
            </svg>
            <span>{t("handoffTabAgent")}</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "sync"}
            onClick={() => setTab("sync")}
          >
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
              <path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71" />
              <path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71" />
            </svg>
            <span>{t("handoffTabSync")}</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "export"}
            onClick={() => setTab("export")}
          >
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
              <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
              <polyline points="7 10 12 15 17 10" />
              <line x1="12" y1="15" x2="12" y2="3" />
            </svg>
            <span>{t("handoffTabExport")}</span>
          </button>
        </div>

        <div className="handoff-modal-body">
          <div className="handoff-dest-bar" role="group" aria-label={t("handoffPipelineReadiness")}>
            <DestinationBrandChip
              brand="obsidian"
              state={dest.obsidian}
              statusText={statusText(dest.obsidian)}
              tooltipPos="bottom-start"
              onClick={
                onOpenSetup
                  ? () => {
                      onClose();
                      onOpenSetup();
                    }
                  : undefined
              }
            />
            <DestinationBrandChip
              brand="zotero"
              state={dest.zotero}
              statusText={statusText(dest.zotero)}
              tooltipPos="bottom-start"
              onClick={
                onOpenSetup
                  ? () => {
                      onClose();
                      onOpenSetup();
                    }
                  : undefined
              }
            />
            <DestinationBrandChip
              brand="notebooklm"
              state={dest.notebooklm}
              statusText={statusText(dest.notebooklm)}
              tooltipPos="bottom-start"
              onClick={
                onOpenSetup
                  ? () => {
                      onClose();
                      onOpenSetup();
                    }
                  : undefined
              }
            />
            {onOpenSetup && (
              <button
                type="button"
                className="button text-button small"
                onClick={() => {
                  onClose();
                  onOpenSetup();
                }}
              >
                {t("handoffConfigureConnections")}
              </button>
            )}
          </div>

          {tab === "agent" ? (
            <div className="handoff-agent-pane">
              <div className="handoff-preset-grid" role="group" aria-label={t("handoffPresetsLabel")}>
                {presets.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    className="handoff-preset-card"
                    aria-pressed={preset === item.id}
                    onClick={() => {
                      setPreset(item.id);
                      setCustomPrompt(null);
                      setCreatedTaskId(null);
                      setStatusNote(null);
                    }}
                  >
                    <strong>{item.title}</strong>
                    <span>{item.desc}</span>
                  </button>
                ))}
              </div>
              <div className="handoff-prompt-box">
                <div className="handoff-prompt-label">
                  <label htmlFor={`${dialogId}-prompt`}>{t("handoffPromptLabel")}</label>
                  <span className="small muted">{t("handoffSafetyNote")}</span>
                </div>
                <textarea
                  id={`${dialogId}-prompt`}
                  rows={9}
                  value={effectivePrompt}
                  onChange={(e) => setCustomPrompt(e.target.value)}
                />
                {userEditedTooLong && (
                  <p role="alert" className="small bad-text">
                    {t("handoffTaskTooLong")} ({effectivePrompt.length.toLocaleString()} / {MAX_HANDOFF_TASK_CHARS.toLocaleString()})
                  </p>
                )}
                {autoWillTruncate && (
                  <p className="small muted">{t("handoffTaskTruncatedNote")}</p>
                )}
                {onCreateHandoffTask && targetRecords.length > 0 && workspaceSourceIds.length === 0 && (
                  <p className="small muted">{t("handoffReadOnlyNoTask")}</p>
                )}
                {onCreateHandoffTask && exceedsSourceCap && (
                  <p role="alert" className="small bad-text">
                    {t("handoffSourceCapExceeded")} ({workspaceSourceIds.length} / {MAX_HANDOFF_TASK_SOURCES})
                  </p>
                )}
              </div>
              <div className="handoff-actions">
                <button
                  type="button"
                  className="button primary"
                  disabled={!targetRecords.length}
                  onClick={() => void copyText(effectivePrompt, t("handoffPromptCopied"))}
                >
                  {t("handoffCopyPrompt")}
                </button>
                {onCreateHandoffTask && (
                  <button
                    type="button"
                    className="button secondary"
                    disabled={creating || !workspaceSourceIds.length || userEditedTooLong || exceedsSourceCap}
                    onClick={() => void handleCreateTask()}
                  >
                    {creating ? t("saving") : t("handoffCreateTask")}
                  </button>
                )}
                {createdTaskId && onNavigateReview && (
                  <button
                    type="button"
                    className="button secondary"
                    onClick={() => {
                      onClose();
                      onNavigateReview(createdTaskId);
                    }}
                  >
                    {t("handoffOpenInReview")} →
                  </button>
                )}
              </div>
              {createError !== null && createError !== undefined && (
                <ErrorMessage error={createError} t={t} />
              )}
              <AgentConnectCard locale={locale} t={t} compact />
            </div>
          ) : tab === "sync" ? (
            <SyncHooksPanel
              projectId={projectId}
              projectTitle={projectTitle}
              projectRevision={projectRevision}
              sources={targetRecords}
              screeningRecords={screeningRecords}
              selectedIds={workspaceSourceIds}
              citeKeyMap={exportKeyMap}
              workspace={workspace}
              liveIntegrations={liveIntegrations}
              locale={locale}
              onOpenSetup={
                onOpenSetup
                  ? () => {
                      onClose();
                      onOpenSetup();
                    }
                  : undefined
              }
            />
          ) : (
            <div className="handoff-export-grid">
              <article className="handoff-export-card">
                <div>
                  <h3 className="handoff-export-heading">
                    <span className="handoff-export-icon brand-obsidian" aria-hidden="true">
                      <BrandMark brand="obsidian" size={17} />
                    </span>
                    <span>{t("handoffExportObsidianTitle")}</span>
                  </h3>
                  <p className="small muted">{t("handoffExportObsidianDesc")}</p>
                </div>
                <div className="handoff-export-actions">
                  <button
                    type="button"
                    className="button primary small"
                    disabled={!targetRecords.length}
                    onClick={() => {
                      const md = buildObsidianMarkdown(targetRecords, screenings, projectTitle, slugBase);
                      downloadTextFile(
                        `${slugBase}-obsidian-${targetRecords.length === 1 ? "note" : "bundle"}.md`,
                        md,
                        "text/markdown;charset=utf-8",
                      );
                      setStatusNote({ tone: "good", text: t("handoffFileDownloaded") });
                    }}
                  >
                    {t("handoffDownloadMd")}
                  </button>
                  <button
                    type="button"
                    className="button secondary small"
                    disabled={!targetRecords.length}
                    onClick={() => {
                      const baseYaml = buildObsidianBaseYaml(slugBase, projectTitle, targetRecords);
                      downloadTextFile(
                        `${slugBase}.base`,
                        baseYaml,
                        "text/yaml;charset=utf-8",
                      );
                      setStatusNote({ tone: "good", text: t("handoffFileDownloaded") });
                    }}
                  >
                    {t("handoffDownloadBase")}
                  </button>
                  <button
                    type="button"
                    className="button secondary small"
                    disabled={!targetRecords.length}
                    onClick={() =>
                      void copyText(
                        buildObsidianMarkdown(targetRecords, screenings, projectTitle, slugBase),
                        t("handoffCopiedFile"),
                      )
                    }
                  >
                    {t("nativeCopyMarkdown")}
                  </button>
                  {obsidianAppUri && (
                    <a
                      className="button secondary small"
                      href={obsidianAppUri}
                      rel="noopener noreferrer"
                    >
                      {t("obsidianOpenApp")} <span aria-hidden="true">↗</span>
                    </a>
                  )}
                </div>
              </article>

              <article className="handoff-export-card">
                <div>
                  <h3 className="handoff-export-heading">
                    <span className="handoff-export-icon brand-notebooklm" aria-hidden="true">
                      <BrandMark brand="notebooklm" size={17} />
                    </span>
                    <span>{t("handoffExportNlmTitle")}</span>
                  </h3>
                  <p className="small muted">{t("handoffExportNlmDesc")}</p>
                </div>
                <div className="handoff-export-actions">
                  <button
                    type="button"
                    className="button primary small"
                    disabled={!targetRecords.length}
                    onClick={() => {
                      const pack = buildNotebookLmSourcePack(targetRecords, projectTitle, projectId);
                      downloadTextFile(
                        `${slugBase}-notebooklm-sources.md`,
                        pack,
                        "text/markdown;charset=utf-8",
                      );
                      setStatusNote({ tone: "good", text: t("handoffFileDownloaded") });
                    }}
                  >
                    {t("handoffDownloadNlmPack")}
                  </button>
                  <button
                    type="button"
                    className="button secondary small"
                    disabled={!targetRecords.length}
                    onClick={() =>
                      void copyText(
                        buildNotebookLmSourcePack(targetRecords, projectTitle, projectId),
                        t("handoffCopiedFile"),
                      )
                    }
                  >
                    {t("nativeCopyMarkdown")}
                  </button>
                </div>
              </article>

              <article className="handoff-export-card">
                <div>
                  <h3 className="handoff-export-heading">
                    <span className="handoff-export-icon brand-zotero" aria-hidden="true">
                      <BrandMark brand="zotero" size={17} />
                    </span>
                    <span>{t("handoffExportCitationsTitle")}</span>
                  </h3>
                  <p className="small muted">{t("handoffExportCitationsDesc")}</p>
                </div>
                <div className="handoff-export-actions">
                  <button
                    type="button"
                    className="button primary small"
                    disabled={!targetRecords.length}
                    onClick={() => {
                      const bib = buildBibtexExport(targetRecords, exportKeyMap);
                      downloadTextFile(
                        `${slugBase}-citations.bib`,
                        bib,
                        "application/x-bibtex;charset=utf-8",
                      );
                      setStatusNote({ tone: "good", text: t("handoffFileDownloaded") });
                    }}
                  >
                    <BibtexIcon size={14} />
                    <span>{t("handoffDownloadBib")}</span>
                  </button>
                  <button
                    type="button"
                    className="button secondary small"
                    disabled={!targetRecords.length}
                    onClick={() => {
                      const ris = buildRisExport(targetRecords);
                      downloadTextFile(
                        `${slugBase}-citations.ris`,
                        ris,
                        "application/x-research-info-systems;charset=utf-8",
                      );
                      setStatusNote({ tone: "good", text: t("handoffFileDownloaded") });
                    }}
                  >
                    <RisEndnoteIcon size={14} />
                    <span>{t("handoffDownloadRis")}</span>
                  </button>
                  <button
                    type="button"
                    className="button secondary small"
                    disabled={!targetRecords.length}
                    onClick={() => {
                      const csl = buildCslJsonExport(targetRecords, exportKeyMap);
                      downloadTextFile(
                        `${slugBase}-csl.json`,
                        csl,
                        "application/json;charset=utf-8",
                      );
                      setStatusNote({ tone: "good", text: t("handoffFileDownloaded") });
                    }}
                  >
                    <CslJsonIcon size={14} />
                    <span>{t("handoffDownloadCsl")}</span>
                  </button>
                  <button
                    type="button"
                    className="button secondary small"
                    disabled={!targetRecords.length}
                    onClick={() =>
                      void copyText(buildBibtexExport(targetRecords, exportKeyMap), t("handoffCopiedFile"))
                    }
                  >
                    {t("handoffCopyBib")}
                  </button>
                  <button
                    type="button"
                    className="button secondary small"
                    disabled={!targetRecords.length}
                    onClick={() =>
                      void copyText(buildApaBibliography(targetRecords), t("handoffCopiedFile"))
                    }
                  >
                    {t("handoffCopyApa")}
                  </button>
                </div>
              </article>

              {(onCopyMasterMarkdown || onExportMasterCsv) && (
                <article className="handoff-export-card">
                  <div>
                    <h3>{t("handoffExportTableTitle")}</h3>
                    <p className="small muted">{t("handoffExportTableDesc")}</p>
                  </div>
                  <div className="handoff-export-actions">
                    {onCopyMasterMarkdown && (
                      <button
                        type="button"
                        className="button secondary small"
                        disabled={!targetRecords.length}
                        onClick={() => {
                          void onCopyMasterMarkdown(targetRecords).then((ok) => {
                            setStatusNote({
                              tone: ok ? "good" : "bad",
                              text: ok ? t("catalogTableCopied") : t("handoffCopyFailed"),
                            });
                          });
                        }}
                      >
                        {t("catalogTableCopyMd")}
                      </button>
                    )}
                    {onExportMasterCsv && (
                      <button
                        type="button"
                        className="button secondary small"
                        disabled={!targetRecords.length}
                        onClick={() => {
                          onExportMasterCsv(targetRecords);
                          setStatusNote({ tone: "good", text: t("handoffFileDownloaded") });
                        }}
                      >
                        {t("catalogTableExportCsv")}
                      </button>
                    )}
                  </div>
                </article>
              )}
            </div>
          )}

          {statusNote && (
            <p
              role="status"
              className={`handoff-status-note ${statusNote.tone === "good" ? "good-text" : "bad-text"}`}
            >
              {statusNote.tone === "good" ? "✓ " : ""}
              {statusNote.text}
            </p>
          )}
        </div>
      </section>
    </div>,
    document.body,
  );
}
