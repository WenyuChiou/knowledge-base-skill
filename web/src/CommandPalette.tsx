import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { pickLocale, translator } from "./i18n";
import { sourceTags } from "./LiteratureLibrary";
import type { Locale, Page, Project, ResearchRecord } from "./types";
import { WorkspaceIcon } from "./WorkspaceIcon";

const asText = (value: unknown): string =>
  typeof value === "string" || typeof value === "number" ? String(value) : "";

function extractAuthorString(authors: unknown): string {
  if (typeof authors === "string") return authors.trim();
  if (!Array.isArray(authors)) return "";
  return authors
    .map((item) => {
      if (typeof item === "string") return item.trim();
      if (item && typeof item === "object") {
        const obj = item as Record<string, unknown>;
        return [asText(obj.family), asText(obj.given), asText(obj.name)]
          .filter(Boolean)
          .join(" ")
          .trim();
      }
      return "";
    })
    .filter(Boolean)
    .join(", ");
}

/**
 * Reference-counted background isolation for stacked/nested portal dialogs
 * (e.g. Ctrl+K CommandPalette opened on top of AgentHandoffModal) so closing
 * multiple modals in any order deterministically restores document.body children.
 */
export function acquireModalBackgroundLock(excludeEl: HTMLElement | null): () => void {
  const lockedElements: HTMLElement[] = [];
  for (const child of Array.from(document.body.children)) {
    if (child === excludeEl || !(child instanceof HTMLElement)) continue;
    // Never mark another active modal portal backdrop inert when opening a top-most overlay,
    // wait — hiding underlying modal + app shell while the top-most modal is open is desired,
    // and reference counting guarantees exact restoration when each modal closes!
    const count = Number.parseInt(child.dataset.hubModalLocks || "0", 10) || 0;
    if (count === 0) {
      const prevAria = child.getAttribute("aria-hidden");
      child.dataset.hubPrevAriaHidden = prevAria === null ? "__none__" : prevAria;
      const prevInert =
        child.hasAttribute("inert") ||
        Boolean((child as HTMLElement & { inert?: boolean }).inert);
      child.dataset.hubPrevInert = prevInert ? "1" : "0";
      child.setAttribute("aria-hidden", "true");
      child.setAttribute("inert", "");
      (child as HTMLElement & { inert?: boolean }).inert = true;
    }
    child.dataset.hubModalLocks = String(count + 1);
    lockedElements.push(child);
  }

  let released = false;
  return () => {
    if (released) return;
    released = true;
    for (const el of lockedElements) {
      const current = Number.parseInt(el.dataset.hubModalLocks || "1", 10) || 1;
      const next = Math.max(0, current - 1);
      if (next > 0) {
        el.dataset.hubModalLocks = String(next);
        el.setAttribute("aria-hidden", "true");
        el.setAttribute("inert", "");
        (el as HTMLElement & { inert?: boolean }).inert = true;
      } else {
        delete el.dataset.hubModalLocks;
        const savedAria = el.dataset.hubPrevAriaHidden;
        delete el.dataset.hubPrevAriaHidden;
        if (!savedAria || savedAria === "__none__") {
          el.removeAttribute("aria-hidden");
        } else {
          el.setAttribute("aria-hidden", savedAria);
        }
        const savedInert = el.dataset.hubPrevInert === "1";
        delete el.dataset.hubPrevInert;
        if (!savedInert) {
          el.removeAttribute("inert");
          (el as HTMLElement & { inert?: boolean }).inert = false;
        } else {
          el.setAttribute("inert", "");
          (el as HTMLElement & { inert?: boolean }).inert = true;
        }
      }
    }
  };
}

/**
 * Global keyboard shortcut listener (`Ctrl+K` / `⌘K`).
 */
export function useCommandPaletteShortcut(onToggle: () => void): void {
  const callbackRef = useRef(onToggle);
  callbackRef.current = onToggle;

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (
        !event.defaultPrevented &&
        !event.isComposing &&
        event.keyCode !== 229 &&
        (event.ctrlKey || event.metaKey) &&
        !event.altKey &&
        !event.shiftKey &&
        event.key.toLowerCase() === "k"
      ) {
        event.preventDefault();
        if (!event.repeat) callbackRef.current();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);
}

const PALETTE_COPY: Record<
  Locale,
  {
    dialogTitle: string;
    placeholder: string;
    scope: string;
    count: (shown: number, total: number) => string;
    close: string;
    groupQuick: string;
    groupProjects: string;
    groupPapers: string;
    toggleDark: string;
    toggleLight: string;
    openSettings: string;
    toggleInspector: string;
    keyboardShortcuts: string;
    activeBadge: string;
    noMatches: string;
    footerNav: string;
    footerRun: string;
    footerClose: string;
    untitledPaper: string;
  }
> = {
  "zh-TW": {
    dialogTitle: "全域指令面板",
    placeholder: "搜尋文獻、專案或指令",
    scope: "本機文獻限目前專案 · 標題、作者、年份、DOI、#標籤",
    count: (shown, total) => shown < total ? `${shown} / ${total} 篇 · 請縮小範圍` : `${total} 篇文獻`,
    close: "關閉",
    groupQuick: "快速動作",
    groupProjects: "切換專案",
    groupPapers: "專案文獻",
    toggleDark: "切換為深色模式",
    toggleLight: "切換為淺色模式",
    openSettings: "開啟設定與軟體連線",
    toggleInspector: "切換右側上下文檢視欄 (])",
    keyboardShortcuts: "鍵盤快捷鍵一覽 (?)",
    activeBadge: "目前專案",
    noMatches: "找不到相符的文獻、專案或指令",
    footerNav: "↑↓ 選擇",
    footerRun: "↵ 執行",
    footerClose: "Esc 關閉",
    untitledPaper: "未命名文獻",
  },
  "zh-CN": {
    dialogTitle: "全局命令面板",
    placeholder: "搜索文献、项目或命令",
    scope: "本地文献仅限当前项目 · 标题、作者、年份、DOI、#标签",
    count: (shown, total) => shown < total ? `${shown} / ${total} 篇 · 请缩小范围` : `${total} 篇文献`,
    close: "关闭",
    groupQuick: "快捷操作",
    groupProjects: "切换项目",
    groupPapers: "项目文献",
    toggleDark: "切换为深色模式",
    toggleLight: "切换为浅色模式",
    openSettings: "打开设置与软件连接",
    toggleInspector: "切换右侧上下文检查栏 (])",
    keyboardShortcuts: "键盘快捷键一览 (?)",
    activeBadge: "当前项目",
    noMatches: "找不到匹配的文献、项目或命令",
    footerNav: "↑↓ 选择",
    footerRun: "↵ 执行",
    footerClose: "Esc 关闭",
    untitledPaper: "未命名文献",
  },
  en: {
    dialogTitle: "Command Palette",
    placeholder: "Papers, projects or commands",
    scope: "Local papers in the current project · Title, author, year, DOI, #tag",
    count: (shown, total) => shown < total
      ? `${shown} / ${total} papers · Refine your search`
      : `${total} ${total === 1 ? "paper" : "papers"}`,
    close: "Close",
    groupQuick: "Quick Actions",
    groupProjects: "Switch Project",
    groupPapers: "Project Papers",
    toggleDark: "Switch to Dark Mode",
    toggleLight: "Switch to Light Mode",
    openSettings: "Open Settings & Connections",
    toggleInspector: "Toggle Context Inspector (])",
    keyboardShortcuts: "Keyboard Shortcuts (?)",
    activeBadge: "Active",
    noMatches: "No matching commands, projects, or papers",
    footerNav: "↑↓ Navigate",
    footerRun: "↵ Select",
    footerClose: "Esc Close",
    untitledPaper: "Untitled source",
  },
};

type CommandGroupKey = "quick" | "projects" | "papers";

interface CommandEntry {
  id: string;
  group: CommandGroupKey;
  page?: Page;
  label: string;
  sublabel?: string;
  badge?: string;
  searchText: string;
  doiKey?: string;
  tagsLower?: string[];
  onSelect: () => void;
}

function searchTokens(query: string) {
  return query.trim().toLowerCase()
    .replace(/\bdoi:\s*(?=10\.)/g, "")
    .split(/\s+/)
    .filter(Boolean)
    .map((token) => token.replace(/^https?:\/\/(?:dx\.)?doi\.org\/(10\.[^?#]*)(?:[?#].*)?$/, "$1"));
}

function matchesQuery(entry: CommandEntry, tokens: string[]): boolean {
  return tokens.every((tok) => {
    if (tok.startsWith("#")) {
      const clean = tok.replace(/^#+/, "");
      return Boolean(entry.tagsLower?.some((t) => t.includes(clean)));
    }
    return entry.searchText.includes(tok);
  });
}

export interface CommandPaletteProps {
  open: boolean;
  onClose: () => void;
  projects: Project[];
  currentProjectId?: string;
  onSelectProject: (projectId: string) => void;
  sources?: ResearchRecord[];
  onOpenPaper?: (paper: ResearchRecord) => void;
  onNavigate: (page: Page) => void;
  onOpenSettings?: () => void;
  onToggleInspector?: () => void;
  onOpenShortcuts?: () => void;
  onToggleTheme?: () => void;
  resolvedTheme?: "light" | "dark";
  locale?: Locale;
}

export function CommandPalette({
  open,
  onClose,
  projects,
  currentProjectId,
  onSelectProject,
  sources = [],
  onOpenPaper,
  onNavigate,
  onOpenSettings,
  onToggleInspector,
  onOpenShortcuts,
  onToggleTheme,
  resolvedTheme = "light",
  locale = "en",
}: CommandPaletteProps) {
  const c = pickLocale(locale, PALETTE_COPY);
  const titleId = useId();
  const listboxId = useId();
  const scopeId = useId();
  const backdropRef = useRef<HTMLDivElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);

  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(-1);

  useLayoutEffect(() => {
    if (!open) return;
    if (!dialogRef.current?.contains(document.activeElement)) {
      previousFocusRef.current =
        document.activeElement instanceof HTMLElement ? document.activeElement : null;
    }
    setQuery("");
    setActiveIndex(-1);
    inputRef.current?.focus();
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const releaseBackground = acquireModalBackgroundLock(backdropRef.current);
    const onFocusIn = (event: FocusEvent) => {
      const dialogEl = dialogRef.current;
      if (dialogEl && event.target instanceof Node && !dialogEl.contains(event.target)) {
        inputRef.current?.focus();
      }
    };
    document.addEventListener("focusin", onFocusIn);
    return () => {
      document.removeEventListener("focusin", onFocusIn);
      releaseBackground();
      // Closing via the global shortcut also comes through this cleanup.
      // A selected destination may already have moved focus to its own heading.
      const prev = previousFocusRef.current;
      queueMicrotask(() => {
        const active = document.activeElement;
        if (prev?.isConnected && (!active || active === document.body || active === document.documentElement)) {
          prev.focus();
        }
      });
    };
  }, [open]);

  const runSelectionAndClose = (action: () => void) => {
    action();
    onClose();
  };

  const allEntries = useMemo<CommandEntry[]>(() => {
    if (!open) return [];
    const items: CommandEntry[] = [];

    if (onToggleTheme) {
      const toDark = resolvedTheme !== "dark";
      items.push({
        id: "quick-theme",
        group: "quick",
        label: toDark ? c.toggleDark : c.toggleLight,
        searchText: `${c.toggleDark} ${c.toggleLight} theme dark light mode 深色 淺色 浅色 主題 主题 外觀 外观`.toLowerCase(),
        onSelect: () => {
          runSelectionAndClose(() => onToggleTheme());
        },
      });
    }

    if (onOpenSettings) {
      items.push({
        id: "quick-settings",
        group: "quick",
        label: c.openSettings,
        searchText: `${c.openSettings} settings integrations obsidian zotero notebooklm sync 設定 设置 連線 连接 同步`.toLowerCase(),
        onSelect: () => {
          runSelectionAndClose(() => onOpenSettings());
        },
      });
    }

    if (onToggleInspector) {
      const inspLabel = c.toggleInspector;
      items.push({
        id: "quick-inspector",
        group: "quick",
        label: inspLabel,
        searchText: `${inspLabel} inspector rail pinboard pulse focus 檢視欄 检查栏 检视栏 釘選 固定 盲點 盲点`.toLowerCase(),
        onSelect: () => {
          runSelectionAndClose(() => onToggleInspector());
        },
      });
    }

    if (onOpenShortcuts) {
      const scLabel = c.keyboardShortcuts;
      items.push({
        id: "quick-shortcuts",
        group: "quick",
        label: scLabel,
        searchText: `${scLabel} keyboard hotkeys triage 快捷鍵 快捷键`.toLowerCase(),
        onSelect: () => {
          runSelectionAndClose(() => onOpenShortcuts());
        },
      });
    }

    const t = translator(locale);
    const navTargets: [Page, string][] = [
      ["overview", "overview dashboard stage radar 總覽 总览 進度 进度 雷達 雷达"],
      ["literature", "literature papers library matrix 文獻 文献 閱讀 阅读 總表 总表 矩陣 矩阵"],
      ["evidence", "evidence claims citations 證據 证据 主張 主张 引用"],
      ["design", "design results methods analysis 設計 设计 結果 结果 方法 分析"],
      ["manuscript", "manuscript outline draft 論文 论文 文稿 大綱 大纲 草稿"],
      ["review", "review tasks approval delivery 審核 審閱 审阅 任務 任务 交付"],
    ];

    for (const [page, extraKeywords] of navTargets) {
      const label = t(page);
      items.push({
        id: `nav-${page}`,
        page,
        group: "quick",
        label,
        searchText: `${label} ${extraKeywords}`.toLowerCase(),
        onSelect: () => {
          runSelectionAndClose(() => onNavigate(page));
        },
      });
    }

    for (const proj of projects) {
      const isCurrent = proj.id === currentProjectId;
      items.push({
        id: `project-${proj.id}`,
        group: "projects",
        label: proj.title || proj.id,
        sublabel: proj.goal || proj.id,
        badge: isCurrent ? c.activeBadge : undefined,
        searchText: `${proj.title} ${proj.id} ${proj.goal} project 主題 主题 專案 项目`.toLowerCase(),
        onSelect: () => {
          runSelectionAndClose(() => onSelectProject(proj.id));
        },
      });
    }

    if (onOpenPaper) {
      const activePapers = sources.filter((s) => s.kind === "source" && s.data.archived !== true);
      for (const paper of activePapers) {
        const title = asText(paper.data.title).trim() || c.untitledPaper;
        const year = asText(paper.data.year).trim();
        const doi = asText(paper.data.doi).trim();
        const authors = extractAuthorString(paper.data.authors);
        const tags = sourceTags(paper);
        const tagsLower = tags.map((t) => t.toLowerCase());
        const metaParts = [authors, doi, ...tags.slice(0, 3).map((t) => `#${t}`)].filter(
          Boolean,
        );
        items.push({
          id: `paper-${paper.id}`,
          group: "papers",
          label: title,
          doiKey: doi ? searchTokens(doi)[0] : undefined,
          sublabel: metaParts.join(" · "),
          badge: year || undefined,
          tagsLower,
          searchText: [title, authors, year, doi, ...tags.map((t) => `#${t}`), ...tags]
            .join(" ")
            .toLowerCase(),
          onSelect: () => {
            runSelectionAndClose(() => onOpenPaper(paper));
          },
        });
      }
    }

    return items;
  }, [
    c,
    currentProjectId,
    locale,
    onClose,
    onNavigate,
    onOpenPaper,
    onOpenSettings,
    onOpenShortcuts,
    onSelectProject,
    onToggleInspector,
    onToggleTheme,
    open,
    projects,
    resolvedTheme,
    sources,
  ]);

  // Use one order for the list, arrow keys, and Enter. A paper called
  // “Review” should open in the reader before the Review page command.
  const { groups, filteredEntries, paperTotal, paperCount } = useMemo(() => {
    const tokens = searchTokens(query);
    const matches: Record<CommandGroupKey, CommandEntry[]> = { papers: [], quick: [], projects: [] };
    const exactDoi: CommandEntry[] = [];
    for (const item of allEntries) {
      if (!matchesQuery(item, tokens)) continue;
      if (item.doiKey && tokens.includes(item.doiKey)) exactDoi.push(item);
      else matches[item.group].push(item);
    }
    const paperTotal = exactDoi.length + matches.papers.length;
    const papers = exactDoi.concat(matches.papers).slice(0, tokens.length ? 20 : 8);
    const groups = [
      { key: "papers", label: c.groupPapers, items: papers, start: 0 },
      { key: "quick", label: c.groupQuick, items: matches.quick, start: papers.length },
      { key: "projects", label: c.groupProjects, items: matches.projects, start: papers.length + matches.quick.length },
    ];
    return { groups, filteredEntries: groups.flatMap((g) => g.items), paperTotal, paperCount: papers.length };
  }, [allEntries, c, query]);

  const safeIndex =
    filteredEntries.length === 0 ? -1 : Math.min(activeIndex, filteredEntries.length - 1);

  const activeItemId =
    safeIndex >= 0 && filteredEntries[safeIndex]
      ? `${listboxId}-opt-${filteredEntries[safeIndex].id}`
      : undefined;

  useEffect(() => {
    if (!open || !activeItemId) return;
    const activeEl = document.getElementById(activeItemId);
    if (activeEl && typeof activeEl.scrollIntoView === "function") {
      activeEl.scrollIntoView({ block: "nearest" });
    }
  }, [open, activeItemId]);

  const handleKeyDown = (event: React.KeyboardEvent) => {
    if (event.nativeEvent.isComposing || event.keyCode === 229) {
      return;
    }
    if (event.key === "Tab") {
      const container = dialogRef.current;
      if (!container) return;
      const focusables = Array.from(
        container.querySelectorAll<HTMLElement>(
          'input:not([disabled]), button:not([disabled]), [href], select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
        ),
      );
      if (focusables.length <= 1) {
        event.preventDefault();
        (focusables[0] ?? inputRef.current)?.focus();
        return;
      }
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
      return;
    }
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      onClose();
      return;
    }
    if (event.target !== inputRef.current) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const size = filteredEntries.length;
      if (!size) return;
      if (event.key === "ArrowDown") {
        setActiveIndex((safeIndex + 1) % size);
      } else {
        setActiveIndex(safeIndex <= 0 ? size - 1 : safeIndex - 1);
      }
      return;
    }
    if (event.key === "Enter") {
      event.preventDefault();
      if (!event.repeat && safeIndex >= 0) filteredEntries[safeIndex]?.onSelect();
    }
  };

  if (!open) return null;

  return createPortal(
    <div
      ref={backdropRef}
      className="vr-cmd-backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) {
          onClose();
        }
      }}
    >
      <div
        ref={dialogRef}
        tabIndex={-1}
        className="vr-cmd-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onKeyDown={handleKeyDown}
      >
        <h2 id={titleId} className="sr-only">
          {c.dialogTitle}
        </h2>

        <div className="vr-cmd-search-bar">
          <svg
            className="vr-cmd-search-icon"
            width="16"
            height="16"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <circle cx="11" cy="11" r="7" />
            <path d="m20 20-3.5-3.5" />
          </svg>
          <input
            ref={inputRef}
            type="text"
            className="vr-cmd-input"
            value={query}
            aria-label={c.dialogTitle}
            aria-describedby={scopeId}
            aria-controls={listboxId}
            aria-activedescendant={activeItemId}
            placeholder={c.placeholder}
            onChange={(event) => {
              setQuery(event.target.value);
              setActiveIndex(event.target.value.trim() ? 0 : -1);
            }}
          />
          <button type="button" className="vr-cmd-close" onClick={onClose}>
            {c.close}
          </button>
        </div>
        <p className="vr-cmd-scope">
          <span id={scopeId}>{c.scope}</span>
          <span className="vr-cmd-count" role="status">{c.count(paperCount, paperTotal)}</span>
        </p>

        <div id={listboxId} role="listbox" aria-label={c.dialogTitle} className="vr-cmd-list">
          {filteredEntries.length === 0 ? (
            <p className="vr-cmd-empty">{c.noMatches}</p>
          ) : (
            groups.map((group) => {
              if (!group.items.length) return null;
              return (
                <div key={group.key} className="vr-cmd-group" role="group" aria-label={group.label}>
                  <div className="vr-cmd-group-heading">{group.label}</div>
                  {group.items.map((item, index) => {
                    const flatIdx = group.start + index;
                    const isActive = flatIdx === safeIndex;
                    return (
                      <div
                        key={item.id}
                        id={`${listboxId}-opt-${item.id}`}
                        role="option"
                        aria-selected={isActive}
                        className={`vr-cmd-item${isActive ? " is-active" : ""}`}
                        data-kind={item.group}
                        onClick={() => item.onSelect()}
                      >
                        <WorkspaceIcon
                          size={18}
                          name={item.page ?? (item.group === "papers" ? "literature" : item.group === "projects" ? "folder" : "action")}
                        />
                        <div className="vr-cmd-item-main">
                          <span className="vr-cmd-item-label">{item.label}</span>
                          {item.sublabel && (
                            <span className="vr-cmd-item-sub">{item.sublabel}</span>
                          )}
                        </div>
                        {item.badge && <span className="vr-cmd-item-badge">{item.badge}</span>}
                      </div>
                    );
                  })}
                </div>
              );
            })
          )}
        </div>

        <footer className="vr-cmd-footer" aria-hidden="true">
          <span>{c.footerNav}</span>
          <span>{c.footerRun}</span>
          <span>{c.footerClose}</span>
        </footer>
      </div>
    </div>,
    document.body,
  );
}
