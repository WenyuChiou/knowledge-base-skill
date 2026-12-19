import { ResearchHubLogo } from "./BrandIcons";
import { buildCiteKeyMap, formatPandocCite, makeCiteKey } from "./citations";
import { CommandPalette, useCommandPaletteShortcut } from "./CommandPalette";
import { discoveryRoute } from "./Discovery";
import { ComposerSessions } from "./composerSession";
import { IntegrationsSetup } from "./IntegrationsSetup";
import { useCompactReadingLayout } from "./readingLayout";
import { DeferredSyncHooksPanel as SyncHooksPanel } from "./deferPanel";
import { ThemeQuickButton } from "./ThemeToggle";
import { KeyboardShortcutsModal, WorkstationInspectorRail } from "./WorkstationInspectorRail";
import {
  applyThemeToDocument,
  persistAndApplyTheme,
  readStoredTheme,
  resolveThemeMode,
  subscribeSystemTheme,
  type ResolvedTheme,
  type ThemeMode,
} from "./theme";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { api, ApiError, refreshSessionTokens, segment } from "./api";
import { ErrorMessage, MutationForm } from "./components";
import { applySourceCurations, latestScreeningMap, type ScopeTone } from "./LiteratureLibrary";
import { useWebMcpBridge, type WebMcpFilterRequest } from "./webmcp";
import { ProjectPages, type RecoveredWork } from "./Pages";
import { artifactReference } from "./sourceStorage";
import { en, projectWarningLabel, translator, type MessageKey } from "./i18n";
import type {
  IntegrationLiveState,
  Locale,
  Page,
  Project,
  ProjectDetail,
  ResearchRecord,
  Task,
  Workspace,
} from "./types";
import "./settings.css";
import "./syncHooks.css";
import "./visuals.css";

const pages: Page[] = [
  "overview",
  "literature",
  "evidence",
  "design",
  "manuscript",
  "review",
];

function NavIcon({ page }: { page: Page }) {
  const shared = {
    width: 14,
    height: 14,
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: 1.8,
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
    "aria-hidden": true,
    focusable: false,
  };
  switch (page) {
    case "overview":
      return (
        <svg {...shared}>
          <rect x="3" y="3" width="7" height="7" rx="1.5" />
          <rect x="14" y="3" width="7" height="7" rx="1.5" />
          <rect x="3" y="14" width="7" height="7" rx="1.5" />
          <rect x="14" y="14" width="7" height="7" rx="1.5" />
        </svg>
      );
    case "literature":
      return (
        <svg {...shared}>
          <path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20" />
          <path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z" />
        </svg>
      );
    case "evidence":
      return (
        <svg {...shared}>
          <path d="M9 5H7a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-2" />
          <rect x="9" y="3" width="6" height="4" rx="1" />
          <path d="M9 12h6" />
          <path d="M9 16h4" />
        </svg>
      );
    case "design":
      return (
        <svg {...shared}>
          <path d="M3 3v18h18" />
          <path d="m7 14 4-4 3 3 5-6" />
        </svg>
      );
    case "manuscript":
      return (
        <svg {...shared}>
          <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
          <path d="M14 2v6h6" />
          <path d="M8 13h8" />
          <path d="M8 17h5" />
        </svg>
      );
    case "review":
      return (
        <svg {...shared}>
          <path d="M22 11.08V12a10 10 0 1 1-5.93-9.14" />
          <path d="m9 11 3 3L22 4" />
        </svg>
      );
  }
}
function currentPage(): Page {
  const page = window.location.hash.slice(1).split("?", 1)[0];
  return pages.includes(page as Page) ? (page as Page) : "literature";
}
const aborted = (error: unknown) =>
  error instanceof Error && error.name === "AbortError";

const LOCALE_STORAGE_KEY = "research-hub:locale";
const PINS_STORAGE_KEY = "research-hub-pins-v1";

function readSavedPins(): Record<string, string[]> {
  const empty = Object.create(null) as Record<string, string[]>;
  try {
    const raw = window.localStorage?.getItem(PINS_STORAGE_KEY);
    if (!raw) return empty;
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return empty;
    const out = Object.create(null) as Record<string, string[]>;
    for (const [key, value] of Object.entries(parsed as Record<string, unknown>)) {
      if (key === "__proto__" || key === "constructor" || key === "prototype") continue;
      if (Array.isArray(value)) {
        out[key] = value.filter((id): id is string => typeof id === "string" && id.length > 0);
      }
    }
    return out;
  } catch {
    return empty;
  }
}

function persistPins(next: Record<string, string[]>) {
  try {
    const plain: Record<string, string[]> = {};
    for (const [key, value] of Object.entries(next)) {
      if (value.length > 0) plain[key] = value;
    }
    window.localStorage?.setItem(PINS_STORAGE_KEY, JSON.stringify(plain));
  } catch {
    // Ignore storage failures when private mode or tests block localStorage.
  }
}

function readSavedLocale(): Locale {
  try {
    const saved = window.localStorage?.getItem(LOCALE_STORAGE_KEY);
    if (saved === "zh-TW" || saved === "zh-CN" || saved === "en") {
      return saved;
    }
    return "en";
  } catch {
    return "en";
  }
}

function deriveProjectId(title: string, existingIds: string[]): string {
  const ascii = title
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 56);
  const base = ascii || `project-${Date.now().toString(36).slice(-6)}`;
  if (!existingIds.includes(base)) return base;
  for (let i = 2; i < 1000; i++) {
    const candidate = `${base.slice(0, 58)}-${i}`;
    if (!existingIds.includes(candidate)) return candidate;
  }
  return `project-${Date.now().toString(36)}`;
}

/** Mounted by main.tsx. All data comes from the local Research Hub API. */
export default function App() {
  const navigationEpoch = useRef(0);
  const [composerSessions] = useState(() => new ComposerSessions());
  const [locale, setLocaleState] = useState<Locale>(readSavedLocale);
  const setLocale = useCallback((next: Locale) => {
    setLocaleState(next);
    try {
      window.localStorage?.setItem(LOCALE_STORAGE_KEY, next);
    } catch {
      // Ignore storage failures when private mode or tests block localStorage.
    }
  }, []);
  const [themeMode, setThemeMode] = useState<ThemeMode>(readStoredTheme);
  const [resolvedTheme, setResolvedTheme] = useState<ResolvedTheme>(() =>
    resolveThemeMode(readStoredTheme()),
  );
  useEffect(() => {
    setResolvedTheme(applyThemeToDocument(themeMode));
    if (themeMode !== "system") return;
    return subscribeSystemTheme(() => {
      setResolvedTheme(applyThemeToDocument("system"));
    });
  }, [themeMode]);
  const handleThemeModeChange = useCallback((next: ThemeMode) => {
    const resolved = persistAndApplyTheme(next);
    setThemeMode(next);
    setResolvedTheme(resolved);
  }, []);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [inspectorOpen, setInspectorOpen] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [focusedSourceId, setFocusedSourceId] = useState<string | null>(null);
  const [readerSelectedSourceId, setReaderSelectedSourceId] = useState<string | null>(null);
  const [literatureSelectionNone, setLiteratureSelectionNone] = useState(false);
  const [visibleLiteratureIds, setVisibleLiteratureIds] = useState<string[] | null>(null);
  const [literatureViewMode, setLiteratureViewMode] = useState<"split" | "table" | "matrix" | "timeline">("split");
  const literatureViewNonceRef = useRef(0);
  const [requestedLiteratureView, setRequestedLiteratureView] = useState<{
    view: "split" | "table" | "matrix" | "timeline";
    nonce: number;
  } | null>(null);
  const quickScreenQueueRef = useRef<Promise<void>>(Promise.resolve());
  const [pinnedByProject, setPinnedByProject] = useState<Record<string, string[]>>(readSavedPins);
  const [undoExcludeToast, setUndoExcludeToast] = useState<{
    projectId: string;
    sourceId: string;
    title: string;
    prevDecision: "include" | "exclude" | "unscreened";
    prevRationale: string;
  } | null>(null);
  const undoTimerRef = useRef<number | null>(null);
  useEffect(() => () => {
    if (undoTimerRef.current !== null) window.clearTimeout(undoTimerRef.current);
  }, []);
  const closeInspector = useCallback(() => setInspectorOpen(false), []);
  const closeShortcuts = useCallback(() => setShortcutsOpen(false), []);
  const [isWideDesktop, setIsWideDesktop] = useState<boolean>(() =>
    typeof window !== "undefined" && typeof window.matchMedia === "function"
      ? window.matchMedia("(min-width: 1320px)").matches
      : false,
  );
  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    const mql = window.matchMedia("(min-width: 1320px)");
    const update = () => setIsWideDesktop(mql.matches);
    update();
    if (typeof mql.addEventListener === "function") {
      mql.addEventListener("change", update);
      return () => mql.removeEventListener("change", update);
    }
    return undefined;
  }, []);
  useCommandPaletteShortcut(() => setPaletteOpen((open) => !open));
  const externalPaperNonceRef = useRef(0);
  const [externalPaperRequest, setExternalPaperRequest] = useState<{
    projectId: string;
    sourceId?: string;
    archived?: boolean;
    mode?: "split" | "table" | "matrix" | "timeline";
    category?: string;
    year?: string;
    scope?: ScopeTone;
    organization?: "all" | "included" | "excluded" | "unscreened";
    nonce: number;
  } | null>(null);
  const [demoBusy, setDemoBusy] = useState(false);
  const [demoError, setDemoError] = useState<unknown>(null);
  const [page, setPage] = useState<Page>(currentPage);
  const [workspace, setWorkspace] = useState<Workspace | null>(null);
  const [projectId, setProjectId] = useState(
    () => discoveryRoute().project ?? "",
  );
  const [discovery, setDiscovery] = useState(discoveryRoute);
  const [detail, setDetail] = useState<ProjectDetail | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [detailError, setDetailError] = useState<unknown>(null);
  const [liveIntegrations, setLiveIntegrations] = useState<IntegrationLiveState>({});
  const [browserOffline, setBrowserOffline] = useState(
    () => typeof navigator !== "undefined" && navigator.onLine === false,
  );
  const [reconnectAttempts, setReconnectAttempts] = useState(0);
  const hadConnectionLossRef = useRef(false);
  const inFlightWorkspaceRef = useRef(false);
  const inFlightDetailRef = useRef(false);
  const latestStateRef = useRef({
    browserOffline: false,
    error: null as unknown,
    detailError: null as unknown,
    locale,
  });
  latestStateRef.current = { browserOffline, error, detailError, locale };
  const [pollStatus, setPollStatus] = useState<{
    projectId: string;
    lastSuccess: number;
    stale: boolean;
    retrying?: boolean;
    reason?: string;
  } | null>(null);
  const [notice, setNotice] = useState<{
    message: string;
    error?: boolean;
    autoDismiss?: boolean;
  } | null>(null);
  useEffect(() => {
    if (!notice || notice.error || !notice.autoDismiss) return;
    const timer = window.setTimeout(() => setNotice(null), 4500);
    return () => window.clearTimeout(timer);
  }, [notice]);
  const [newProject, setNewProject] = useState(false);
  const [setupOpenRequest, setSetupOpenRequest] = useState(0);
  const [categoryHost, setCategoryHost] = useState<HTMLDivElement | null>(null);
  const [navigationOpen, setNavigationOpen] = useState(false);
  const [secondaryNavOpen, setSecondaryNavOpen] = useState(true);
  const navigationToggle = useRef<HTMLButtonElement>(null);
  const lastReadingFocus = useRef<Element | null>(null);
  const sidebar = useRef<HTMLElement>(null);
  const compact = useCompactReadingLayout(next => {
    // Native CSS can hide a control before the matchMedia event is dispatched.
    const focused = document.activeElement === document.body ? lastReadingFocus.current : document.activeElement;
    if (!next && focused && navigationToggle.current === focused) {
      sidebar.current?.querySelector<HTMLAnchorElement>(".brand")?.focus();
    }
    setNavigationOpen(next && !!focused?.closest("#workspace-navigation, #workspace-tools"));
  }, page === "literature" ? 1080 : 760);
  const [refreshCount, setRefreshCount] = useState(0);
  const [refreshSpinning, setRefreshSpinning] = useState(false);
  const refreshSpinTimer = useRef<number | null>(null);
  useEffect(() => () => {
    if (refreshSpinTimer.current !== null) window.clearTimeout(refreshSpinTimer.current);
  }, []);
  const selectedRef = useRef(projectId);
  selectedRef.current = projectId;
  const detailRef = useRef(detail);
  detailRef.current = detail;
  const namespaceRef = useRef(
    workspace?.capabilities.prepare_reconciliation?.workspace_instance_id,
  );
  namespaceRef.current =
    workspace?.capabilities.prepare_reconciliation?.workspace_instance_id;
  const intakeNamespaceRef = useRef(
    workspace?.capabilities.text_intake?.workspace_instance_id,
  );
  intakeNamespaceRef.current =
    workspace?.capabilities.text_intake?.workspace_instance_id;
  const headingRef = useRef<HTMLHeadingElement>(null);
  const mainRef = useRef<HTMLElement>(null);
  const headingFocusFrame = useRef<number | null>(null);
  const navigationTarget = useRef<{
    projectId: string;
    page: Page;
    id: string;
  } | null>(null);
  const cancelHeadingFocus = useCallback(() => {
    if (headingFocusFrame.current !== null) {
      cancelAnimationFrame(headingFocusFrame.current);
      headingFocusFrame.current = null;
    }
  }, []);
  const focusMain = useCallback(() => {
    cancelHeadingFocus();
    mainRef.current?.focus();
  }, [cancelHeadingFocus]);
  const t = translator(locale);

  useEffect(() => {
    document.documentElement.lang = locale;
    setNotice(null);
  }, [locale]);
  const queuePageFocus = useCallback(() => {
    cancelHeadingFocus();
    const target = navigationTarget.current;
    navigationTarget.current = null;
    headingFocusFrame.current = requestAnimationFrame(() => {
      headingFocusFrame.current = null;
      if (
        target &&
        target.projectId === selectedRef.current &&
        target.page === currentPage()
      ) {
        const element = document.getElementById(target.id);
        if (element && !element.closest("[hidden]")) {
          element.focus();
          return;
        }
        setNotice({
          message: translator(locale)(
            target.id.startsWith("review-task-")
              ? "returnTargetMissing"
              : "abstractTargetMissing",
          ),
          error: true,
        });
      }
      headingRef.current?.focus();
    });
  }, [cancelHeadingFocus, locale]);

  useEffect(() => {
    const onHashChange = () => {
      setNavigationOpen(false);
      navigationEpoch.current++;
      cancelHeadingFocus();
      if (window.location.hash === "#main-content") {
        focusMain();
        return;
      }
      const route = discoveryRoute();
      setDiscovery(route);
      if (route.project && route.project !== selectedRef.current) {
        setExternalPaperRequest(null);
      }
      if (route.project) setProjectId(route.project);
      setPage(currentPage());
      if (navigationTarget.current?.page !== currentPage())
        navigationTarget.current = null;
      queuePageFocus();
    };
    window.addEventListener("hashchange", onHashChange);
    return () => {
      window.removeEventListener("hashchange", onHashChange);
      cancelHeadingFocus();
    };
  }, [cancelHeadingFocus, focusMain, queuePageFocus]);
  const [evidenceTarget, setEvidenceTarget] = useState<{ project: string; id: string }>();
  const navigate = (next: Page, focusId?: string) => {
    setNavigationOpen(false);
    if (next === "evidence" && focusId?.startsWith("record-")) {
      setEvidenceTarget({ project: selectedRef.current, id: focusId.slice(7) });
    }
    navigationEpoch.current++;
    navigationTarget.current = focusId
      ? { projectId: selectedRef.current, page: next, id: focusId }
      : null;
    const unchanged = window.location.hash === `#${next}`;
    setDiscovery({
      requested: false,
      valid: false,
      project: null,
      artifact: null,
    });
    window.location.hash = next;
    setPage(next);
    if (unchanged) queuePageFocus();
  };

  useEffect(() => {
    const controller = new AbortController();
    inFlightWorkspaceRef.current = true;
    setError(null);
    api<Workspace>("/workspace", undefined, controller.signal)
      .then((value) => {
        if (controller.signal.aborted) return;
        inFlightWorkspaceRef.current = false;
        setWorkspace(value);
        setProjectId((selected) => selected || value.projects[0]?.id || "");
        if (
          hadConnectionLossRef.current &&
          !latestStateRef.current.browserOffline &&
          !inFlightDetailRef.current &&
          !latestStateRef.current.detailError
        ) {
          hadConnectionLossRef.current = false;
          setReconnectAttempts(0);
          setNotice({ message: translator(latestStateRef.current.locale)("pollReconnected") });
        }
      })
      .catch((failure) => {
        inFlightWorkspaceRef.current = false;
        if (!aborted(failure)) setError(failure);
      });
    return () => {
      inFlightWorkspaceRef.current = false;
      controller.abort();
    };
  }, [refreshCount]);

  useEffect(() => {
    if (!projectId) {
      inFlightDetailRef.current = false;
      return;
    }
    const controller = new AbortController();
    inFlightDetailRef.current = true;
    setDetailError(null);
    api<ProjectDetail>(
      `/projects/${segment(projectId)}`,
      undefined,
      controller.signal,
    )
      .then((value) => {
        if (controller.signal.aborted) return;
        inFlightDetailRef.current = false;
        setDetail(value);
        setPollStatus({ projectId, lastSuccess: Date.now(), stale: false });
        if (
          hadConnectionLossRef.current &&
          !latestStateRef.current.browserOffline &&
          !inFlightWorkspaceRef.current &&
          !latestStateRef.current.error
        ) {
          hadConnectionLossRef.current = false;
          setReconnectAttempts(0);
          setNotice({ message: translator(latestStateRef.current.locale)("pollReconnected") });
        }
      })
      .catch((failure) => {
        inFlightDetailRef.current = false;
        if (!controller.signal.aborted && !aborted(failure))
          setDetailError(failure);
      });
    return () => {
      inFlightDetailRef.current = false;
      controller.abort();
    };
  }, [projectId, refreshCount]);

  const onSaved = useCallback(
    async (
      message: string,
      recovered?: RecoveredWork,
      options?: { refreshWorkspace?: boolean },
    ) => {
      const savedProject = selectedRef.current;
      const startedDetail = detailRef.current;
      const shouldRefreshWorkspace = Boolean(recovered || options?.refreshWorkspace);
      const isText = recovered && "savedText" in recovered;
      const responseNamespace = (value: Workspace) =>
        isText
          ? value.capabilities.text_intake?.workspace_instance_id
          : value.capabilities.prepare_reconciliation?.workspace_instance_id;
      const matchingRecovery = () =>
        Boolean(
          recovered &&
          ("savedText" in recovered
            ? recovered.savedText.artifact.project_id === savedProject &&
              recovered.savedText.artifact.source_record_id ===
                recovered.savedText.record.id
            : recovered.task.project_id === savedProject &&
              recovered.task.operation === "paper-abstract-draft") &&
          selectedRef.current === savedProject &&
          (isText ? intakeNamespaceRef.current : namespaceRef.current) ===
            recovered.workspaceInstance,
        );
      if (recovered && !matchingRecovery()) return;
      const insertKnownTask = (value: ProjectDetail): ProjectDetail => {
        if (!recovered) return value;
        if ("savedText" in recovered) {
          const { record, artifact } = recovered.savedText;
          return {
            ...value,
            records: value.records.some((item) => item.id === record.id)
              ? value.records
              : [...value.records, record],
            artifacts: value.artifacts.some((item) => item.id === artifact.id)
              ? value.artifacts
              : [...value.artifacts, artifact],
          };
        }
        return value.tasks.some((task) => task.id === recovered.task.id)
          ? value
          : { ...value, tasks: [...value.tasks, recovered.task] };
      };
      const insertedDetail =
        recovered && startedDetail?.project.id === savedProject
          ? insertKnownTask(startedDetail)
          : startedDetail;
      if (recovered) {
        setDetail((previous) => {
          if (!matchingRecovery() || previous?.project.id !== savedProject)
            return previous;
          return previous === startedDetail
            ? insertedDetail
            : insertKnownTask(previous);
        });
      }
      setNotice({ message, autoDismiss: true });
      const results = await Promise.allSettled([
        shouldRefreshWorkspace ? api<Workspace>("/workspace") : Promise.resolve(null),
        savedProject
          ? api<ProjectDetail>(`/projects/${segment(savedProject)}`)
          : Promise.resolve(null),
      ]);
      if (shouldRefreshWorkspace && results[0].status === "fulfilled" && results[0].value) {
        setWorkspace(results[0].value);
      }
      if (
        results[1].status === "fulfilled" &&
        results[1].value &&
        selectedRef.current === savedProject
      ) {
        const fresh = results[1].value;
        if (!recovered) setDetail(fresh);
        setPollStatus({
          projectId: savedProject,
          lastSuccess: Date.now(),
          stale: false,
        });
      }
      if (
        recovered &&
        selectedRef.current === savedProject &&
        results[0].status === "fulfilled" &&
        results[0].value &&
        responseNamespace(results[0].value) !== recovered.workspaceInstance
      ) {
        // A replacement workspace is a different authority even at the same origin/project ID.
        setDetail((previous) =>
          previous === startedDetail || previous === insertedDetail
            ? null
            : previous,
        );
        setDetailError(
          new ApiError(
            "The workspace identity changed. Refresh before reviewing its tasks.",
            "workspace_mismatch",
            409,
          ),
        );
      }
      if (
        recovered &&
        matchingRecovery() &&
        (results[0].status !== "fulfilled" ||
          !results[0].value ||
          responseNamespace(results[0].value) === recovered.workspaceInstance)
      ) {
        const projectResult = results[1];
        setDetail((previous) => {
          if (!matchingRecovery() || previous?.project.id !== savedProject)
            return previous;
          // The exact returned task is authoritative. Never overwrite an existing
          // task or a newer detail response with this recovery response.
          const candidate =
            previous !== startedDetail && previous !== insertedDetail
              ? previous
              : projectResult.status === "fulfilled" &&
                  projectResult.value?.project.id === savedProject
                ? projectResult.value
                : previous;
          return insertKnownTask(candidate);
        });
        if (projectResult.status === "rejected")
          setDetailError(projectResult.reason);
        else if (projectResult.value?.project.id === savedProject)
          setDetailError(null);
      }
      if (results.some((result) => result.status === "rejected"))
        setNotice({ message: translator(locale)("refreshError"), error: true });
    },
    [locale],
  );

  const pollingKey =
    detail?.project.id === projectId
      ? detail.tasks
          .filter((task) => task.status === "running")
          .map((task) => task.id)
          .join("|")
      : "";
  useEffect(() => {
    if (!pollingKey) return;
    let activeController: AbortController | undefined;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout>;
    let failures = 0;
    const poll = async () => {
      const controller = new AbortController();
      activeController = controller;
      let retry = true;
      try {
        const tasks = await Promise.all(
          pollingKey
            .split("|")
            .map((id) =>
              api<{ ok: true; task: Task }>(
                `/tasks/${segment(id)}`,
                undefined,
                controller.signal,
              ),
            ),
        );
        if (cancelled) return;
        if (tasks.some((value) => value.task.status !== "running")) {
          const fresh = await api<ProjectDetail>(
            `/projects/${segment(projectId)}`,
            undefined,
            controller.signal,
          );
          if (cancelled) return;
          setDetail(fresh);
        } else {
          setDetail((previous) =>
            previous?.project.id === projectId
              ? {
                  ...previous,
                  tasks: previous.tasks.map(
                    (task) =>
                      tasks.find((value) => value.task.id === task.id)?.task ??
                      task,
                  ),
                }
              : previous,
          );
        }
        failures = 0;
        setPollStatus({ projectId, lastSuccess: Date.now(), stale: false });
      } catch (failure) {
        if (cancelled) return;
        retry =
          !(failure instanceof ApiError) ||
          failure.status >= 500 ||
          failure.status === 408 ||
          failure.status === 429;
        // Promise.all may fail before sibling task reads finish.
        controller.abort();
        failures += 1;
        setPollStatus((previous) =>
          previous?.projectId === projectId
            ? {
                ...previous,
                stale: true,
                retrying: retry,
                reason:
                  failure instanceof Error ? failure.message : String(failure),
              }
            : previous,
        );
      } finally {
        // Only reads are retried. Cleanup cancels both delayed and in-flight reads.
        if (!cancelled && retry)
          timer = setTimeout(
            () => void poll(),
            Math.min(3000 * 2 ** Math.min(Math.max(failures - 1, 0), 4), 30000),
          );
      }
    };
    timer = setTimeout(() => void poll(), 3000);
    return () => {
      cancelled = true;
      clearTimeout(timer);
      activeController?.abort();
    };
  }, [pollingKey, projectId, refreshCount]);

  function refresh() {
    setDetailError(null);
    setError(null);
    setRefreshCount((count) => count + 1);
    setRefreshSpinning(true);
    if (refreshSpinTimer.current !== null) window.clearTimeout(refreshSpinTimer.current);
    refreshSpinTimer.current = window.setTimeout(() => {
      setRefreshSpinning(false);
      refreshSpinTimer.current = null;
    }, 450);
  }

  const isRetryableConnectionError = (failure: unknown) =>
    failure !== null &&
    (!(failure instanceof ApiError) ||
      failure.status >= 500 ||
      failure.status === 408 ||
      failure.status === 429);
  const connectionLost =
    browserOffline ||
    isRetryableConnectionError(error) ||
    isRetryableConnectionError(detailError);

  useEffect(() => {
    const onOffline = () => setBrowserOffline(true);
    const onOnline = () => {
      setBrowserOffline(false);
      void refreshSessionTokens().then(() => {
        setReconnectAttempts(0);
        refresh();
      });
    };
    window.addEventListener("offline", onOffline);
    window.addEventListener("online", onOnline);
    return () => {
      window.removeEventListener("offline", onOffline);
      window.removeEventListener("online", onOnline);
    };
  }, []);

  useEffect(() => {
    if (!connectionLost) return;
    hadConnectionLossRef.current = true;
    if (browserOffline) return;
    const controller = new AbortController();
    const delay = Math.min(3000 * 2 ** Math.min(reconnectAttempts, 4), 30000);
    const timer = window.setTimeout(() => {
      void refreshSessionTokens(controller.signal).then(() => {
        if (controller.signal.aborted) return;
        setReconnectAttempts((n) => n + 1);
        setRefreshCount((count) => count + 1);
      });
    }, delay);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [connectionLost, browserOffline, reconnectAttempts]);
  const activeDetail = detail?.project.id === projectId ? detail : null;
  const allCuratedSources = useMemo<ResearchRecord[]>(
    () =>
      activeDetail
        ? applySourceCurations(
            activeDetail.records.filter((r) => r.kind === "source"),
            activeDetail.records.filter((r) => r.kind === "source_curation"),
          )
        : [],
    [activeDetail],
  );
  const activeCuratedSources = useMemo<ResearchRecord[]>(
    () => allCuratedSources.filter((r) => r.data.archived !== true),
    [allCuratedSources],
  );
  const activeScreeningRecords = useMemo<ResearchRecord[]>(
    () => (activeDetail ? activeDetail.records.filter((r) => r.kind === "screening") : []),
    [activeDetail],
  );
  const syncEligibleSources = useMemo<ResearchRecord[]>(() => {
    if (!activeDetail) return activeCuratedSources;
    const latest = latestScreeningMap(activeScreeningRecords);
    return activeCuratedSources.filter((record) => {
      const latestRec = latest.get(record.id);
      if (latestRec) return latestRec.data.decision !== "exclude";
      return record.data.screening !== "exclude";
    });
  }, [activeDetail, activeCuratedSources, activeScreeningRecords]);
  const inspectorDocked = inspectorOpen && Boolean(projectId) && !compact && isWideDesktop;
  const workspacePinScope =
    workspace?.workspace_root?.trim() ||
    workspace?.capabilities?.prepare_reconciliation?.workspace_instance_id ||
    workspace?.capabilities?.text_intake?.workspace_instance_id ||
    "";
  const pinStorageKey = projectId
    ? workspacePinScope
      ? `${workspacePinScope}::${projectId}`
      : projectId
    : "";
  const pinnedSourceIds =
    pinStorageKey && Object.hasOwn(pinnedByProject, pinStorageKey)
      ? pinnedByProject[pinStorageKey]
      : [];
  const visibleLiteratureIdSet = useMemo(
    () => (visibleLiteratureIds === null ? null : new Set(visibleLiteratureIds)),
    [visibleLiteratureIds],
  );
  const effectiveFocusedSourceId = useMemo(() => {
    if (focusedSourceId !== null) {
      return activeCuratedSources.some((r) => r.id === focusedSourceId) ? focusedSourceId : null;
    }
    if (page === "literature" && literatureSelectionNone) {
      return null;
    }
    return activeCuratedSources[0]?.id ?? null;
  }, [page, literatureSelectionNone, focusedSourceId, activeCuratedSources]);
  const isFocusedHiddenInReader =
    page === "literature" &&
    visibleLiteratureIdSet !== null &&
    effectiveFocusedSourceId !== null &&
    !visibleLiteratureIdSet.has(effectiveFocusedSourceId);
  useEffect(() => {
    setVisibleLiteratureIds(null);
  }, [projectId]);
  const handleSelectedSourceChange = useCallback((sourceId: string | null) => {
    setFocusedSourceId(sourceId);
    setReaderSelectedSourceId(sourceId);
    setLiteratureSelectionNone(sourceId === null);
  }, []);
  const handleVisibleSourcesChange = useCallback((nextIds: string[]) => {
    setVisibleLiteratureIds((prev) =>
      prev &&
      prev.length === nextIds.length &&
      prev.every((id, idx) => id === nextIds[idx])
        ? prev
        : nextIds,
    );
  }, []);
  const handleSelectInspectorSource = useCallback((sourceId: string) => {
    setFocusedSourceId(sourceId);
    setLiteratureSelectionNone(false);
    window.dispatchEvent(new CustomEvent("research-hub:step-literature", { detail: { sourceId } }));
  }, []);
  const handleRevealInspectorSource = useCallback(
    (sourceId: string) => {
      setFocusedSourceId(sourceId);
      setLiteratureSelectionNone(false);
      window.dispatchEvent(
        new CustomEvent("research-hub:reveal-literature-source", {
          detail: { sourceId },
        }),
      );
      if (page !== "literature") navigate("literature");
    },
    [page],
  );
  const prevProjectIdRef = useRef(projectId);
  useEffect(() => {
    if (prevProjectIdRef.current === projectId) return;
    prevProjectIdRef.current = projectId;
    setFocusedSourceId(null);
    setReaderSelectedSourceId(null);
    setLiteratureSelectionNone(false);
    setLiteratureViewMode("split");
    setRequestedLiteratureView(null);
    setUndoExcludeToast(null);
    if (undoTimerRef.current !== null) {
      window.clearTimeout(undoTimerRef.current);
      undoTimerRef.current = null;
    }
  }, [projectId]);
  useEffect(() => {
    if (page !== "literature") {
      setRequestedLiteratureView(null);
    }
    if (pages.slice(3).includes(page)) {
      setSecondaryNavOpen(true);
    }
  }, [page]);
  const handleTogglePin = useCallback(
    (sourceId: string) => {
      if (!pinStorageKey || !sourceId) return;
      setPinnedByProject((prev) => {
        const next = Object.assign(Object.create(null), prev) as Record<string, string[]>;
        const cur = Object.hasOwn(prev, pinStorageKey) ? prev[pinStorageKey] : [];
        next[pinStorageKey] = cur.includes(sourceId)
          ? cur.filter((id) => id !== sourceId)
          : [...cur, sourceId];
        persistPins(next);
        return next;
      });
    },
    [pinStorageKey],
  );
  const handleClearPins = useCallback(() => {
    if (!pinStorageKey) return;
    setPinnedByProject((prev) => {
      const next = Object.assign(Object.create(null), prev) as Record<string, string[]>;
      next[pinStorageKey] = [];
      persistPins(next);
      return next;
    });
  }, [pinStorageKey]);
  const handleQuickScreen = useCallback(
    (
      sourceId: string,
      decision: "include" | "exclude" | "unscreened",
      rationale: string,
      opts?: { skipUndo?: boolean; projectId?: string },
    ): Promise<void> => {
      const targetProjectId = opts?.projectId ?? projectId;
      if (!targetProjectId || !sourceId || targetProjectId !== selectedRef.current) {
        return Promise.resolve();
      }
      const next = quickScreenQueueRef.current
        .catch(() => undefined)
        .then(async () => {
          if (selectedRef.current !== targetProjectId) return;
          const curDetail =
            detailRef.current?.project.id === targetProjectId ? detailRef.current : null;
          const prevRec = latestScreeningMap(curDetail?.records ?? []).get(sourceId);
          const prevDecision: "include" | "exclude" | "unscreened" =
            prevRec?.data.decision === "include" || prevRec?.data.decision === "exclude"
              ? prevRec.data.decision
              : "unscreened";
          const prevRationale =
            typeof prevRec?.data.rationale === "string" && prevRec.data.rationale.trim()
              ? prevRec.data.rationale
              : "Undo quick exclude";
          const targetTitle = String(
            activeCuratedSources.find((r) => r.id === sourceId)?.data.title ?? sourceId,
          );
          try {
            await api(`/projects/${segment(targetProjectId)}/records`, {
              kind: "screening",
              data: { source_id: sourceId, decision, rationale },
            });
            const msg =
              decision === "include"
                ? t("triageIncludedToast")
                : decision === "exclude"
                  ? t("triageExcludedToast")
                  : t("triageResetToast");
            await onSaved(msg);
            if (decision === "exclude" && !opts?.skipUndo && selectedRef.current === targetProjectId) {
              if (undoTimerRef.current !== null) window.clearTimeout(undoTimerRef.current);
              setUndoExcludeToast({
                projectId: targetProjectId,
                sourceId,
                title: targetTitle,
                prevDecision,
                prevRationale,
              });
              undoTimerRef.current = window.setTimeout(() => setUndoExcludeToast(null), 5000);
            }
          } catch (failure) {
            const message =
              failure instanceof Error && failure.message
                ? failure.message
                : t("refreshError");
            setNotice({ message, error: true });
          }
        });
      quickScreenQueueRef.current = next;
      return next;
    },
    [projectId, activeCuratedSources, onSaved, t],
  );
  const handleFilterLiteratureUi = (req: WebMcpFilterRequest) => {
    const targetProject = selectedRef.current;
    if (!targetProject) return;
    const nonce = ++externalPaperNonceRef.current;
    setExternalPaperRequest({
      projectId: targetProject,
      mode: req.mode ?? "split",
      category: req.category,
      year: req.year,
      scope: req.scope,
      organization: req.organization,
      nonce,
    });
    navigate("literature");
  };
  const handleWebMcpSelectPaper = (sourceId: string, archived: boolean) => {
    const targetProject = selectedRef.current;
    if (!targetProject || !sourceId) return;
    setFocusedSourceId(sourceId);
    setLiteratureSelectionNone(false);
    const nonce = ++externalPaperNonceRef.current;
    setExternalPaperRequest({
      projectId: targetProject,
      sourceId,
      archived,
      mode: "split",
      nonce,
    });
    navigate("literature");
  };
  useWebMcpBridge({
    detail: activeDetail,
    page,
    selectedSourceId: effectiveFocusedSourceId,
    navigate,
    onFilterLiteratureUi: handleFilterLiteratureUi,
    onSelectPaper: handleWebMcpSelectPaper,
    onMutated: (message) => onSaved(message),
  });
  const keyboardTriageRef = useRef({
    page,
    inspectorOpen,
    shortcutsOpen,
    allCuratedSources,
    activeCuratedSources,
    effectiveFocusedSourceId,
    isFocusedHiddenInReader,
    handleTogglePin,
    handleQuickScreen,
  });
  keyboardTriageRef.current = {
    page,
    inspectorOpen,
    shortcutsOpen,
    allCuratedSources,
    activeCuratedSources,
    effectiveFocusedSourceId,
    isFocusedHiddenInReader,
    handleTogglePin,
    handleQuickScreen,
  };
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.repeat || event.defaultPrevented || event.isComposing || event.ctrlKey || event.metaKey || event.altKey) {
        return;
      }
      const target = event.target instanceof Element ? event.target : null;
      if (target?.closest('input, textarea, select, [contenteditable="true"], [contenteditable=""]')) {
        return;
      }
      const ctx = keyboardTriageRef.current;
      const activeDialogs = document.querySelectorAll('[role="dialog"]');
      if (event.key === "?") {
        if (activeDialogs.length === 0 || ctx.shortcutsOpen) {
          event.preventDefault();
          setShortcutsOpen((v) => !v);
        }
        return;
      }
      if (event.key === "]" && !event.shiftKey) {
        const onlyInspectorSheet =
          activeDialogs.length === 1 &&
          activeDialogs[0].classList.contains("inspector-rail");
        if (selectedRef.current && (activeDialogs.length === 0 || onlyInspectorSheet)) {
          event.preventDefault();
          setInspectorOpen((v) => !v);
        }
        return;
      }
      if (activeDialogs.length > 0) return;
      if (!(ctx.page === "literature" || ctx.inspectorOpen) || event.shiftKey || !selectedRef.current) {
        return;
      }
      const lower = event.key.toLowerCase();
      if (lower === "j" || lower === "k") {
        event.preventDefault();
        const delta = lower === "j" ? 1 : -1;
        if (ctx.page === "literature") {
          window.dispatchEvent(new CustomEvent("research-hub:step-literature", { detail: { delta } }));
        } else if (ctx.activeCuratedSources.length > 0) {
          const curIdx = ctx.activeCuratedSources.findIndex(
            (r) => r.id === ctx.effectiveFocusedSourceId,
          );
          const nextIdx =
            curIdx < 0
              ? delta > 0
                ? 0
                : ctx.activeCuratedSources.length - 1
              : Math.max(0, Math.min(ctx.activeCuratedSources.length - 1, curIdx + delta));
          const next = ctx.activeCuratedSources[nextIdx];
          if (next) setFocusedSourceId(next.id);
        }
        return;
      }
      const activeId = ctx.effectiveFocusedSourceId;
      if (!activeId) return;
      if (lower === "p") {
        event.preventDefault();
        ctx.handleTogglePin(activeId);
        return;
      }
      const source = ctx.activeCuratedSources.find((r) => r.id === activeId);
      if (!source || source.kind !== "source") return;
      if (lower === "c") {
        event.preventDefault();
        const keyMap = buildCiteKeyMap(ctx.allCuratedSources);
        const key = keyMap.get(source.id) ?? makeCiteKey(source);
        const cite = formatPandocCite(source, 0, key);
        void navigator.clipboard?.writeText?.(cite)?.then(() => {
          setNotice({ message: cite });
        }).catch(() => {});
        return;
      }
      if (lower === "i") {
        event.preventDefault();
        if (ctx.isFocusedHiddenInReader) return;
        void ctx.handleQuickScreen(activeId, "include", "Included via keyboard triage");
        return;
      }
      if (lower === "x") {
        event.preventDefault();
        if (ctx.isFocusedHiddenInReader) return;
        void ctx.handleQuickScreen(activeId, "exclude", "Excluded via keyboard triage");
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);
  const pageCount = (item: Page): number => {
    if (!activeDetail) return 0;
    if (item === "literature") {
      const raw = activeDetail.records.filter((r) => r.kind === "source");
      const cur = activeDetail.records.filter((r) => r.kind === "source_curation");
      return applySourceCurations(raw, cur).filter((r) => r.data.archived !== true).length;
    }
    if (item === "evidence") return activeDetail.records.filter((r) => r.kind === "claim").length;
    if (item === "design") return activeDetail.records.filter((r) => r.kind === "analysis").length;
    if (item === "manuscript") {
      return (
        activeDetail.records.filter((r) => r.kind === "outline").length +
        (activeDetail.artifacts.some((a) => a.role === "main_manuscript") ? 1 : 0)
      );
    }
    if (item === "review") return activeDetail.tasks.length;
    return 0;
  };
  // Selecting the active page does not fire a hashchange.
  const closeCurrentPage = (item: Page) => {
    if (compact && navigationOpen && window.location.hash === `#${item}`) {
      setNavigationOpen(false);
      queuePageFocus();
    }
  };
  const navigationLinks = (items: Page[]) => (
    <>
      {items.map((item) => {
        const count = pageCount(item);
        const countId = `nav-count-${item}`;
        return (
          <a
            key={item}
            href={"#" + item}
            aria-label={t(item)}
            aria-describedby={count > 0 ? countId : undefined}
            onClick={() => {
              closeCurrentPage(item);
              navigationEpoch.current++;
            }}
            aria-current={page === item ? "page" : undefined}
          >
            <span className="nav-symbol" aria-hidden="true">
              <NavIcon page={item} />
            </span>
            <span className="nav-label-text">{t(item)}</span>
            {count > 0 && (
              <span id={countId} className="nav-number">
                {count}
              </span>
            )}
          </a>
        );
      })}
    </>
  );
  const selectedProjectTitle = workspace?.projects.find(
    (project) => project.id === projectId,
  )?.title;
  const showCreate = newProject || workspace?.projects.length === 0;
  const navigationHidden = compact && !navigationOpen;
  return (
    <div className={`app-shell${compact || page === "literature" ? " reading-desk-shell" : ""}${navigationOpen ? " navigation-open" : ""}${inspectorDocked ? " has-inspector-rail" : ""}`}
      onFocusCapture={event => { lastReadingFocus.current = event.target as Element; }}>
      <a className="skip-link" href="#main-content" onClick={focusMain}>
        {t("skip")}
      </a>
      <aside className="sidebar" aria-label={t("navigation")} ref={sidebar} onKeyDown={event => {
        if (compact && navigationOpen && event.key === "Escape" && !(event.target as Element).closest('[role="dialog"]')) {
          setNavigationOpen(false); navigationToggle.current?.focus();
        }
      }}>
        <a className="brand" href="#overview" onClick={() => closeCurrentPage("overview")}>
          <span className="brand-symbol" aria-hidden="true">
            <ResearchHubLogo size={22} />
          </span>
          <span>
            {t("app")}
            <small>{t("workspace")}</small>
          </span>
        </a>
        {compact && <button type="button" ref={navigationToggle} className="button secondary reading-navigation-toggle"
          aria-expanded={navigationOpen} aria-controls="workspace-navigation workspace-tools"
          onClick={() => setNavigationOpen(open => !open)}>{t("readingNavigation")}</button>}
        <div className="project-control">
          <div className="project-control-header">
            <label htmlFor="project-switcher">{t("projects")}</label>
            <button
              type="button"
              className="new-project icon-btn"
              onClick={() => { setNavigationOpen(false); setNewProject(true); }}
              aria-label={t("newProject")}
              data-tooltip={t("newProject")}
              data-tooltip-pos="top-end"
            >
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true" focusable="false">
                <path d="M12 5v14" />
                <path d="M5 12h14" />
              </svg>
            </button>
          </div>
          <select
            id="project-switcher"
            value={projectId}
            onChange={(event) => {
              navigationEpoch.current++;
              navigationTarget.current = null;
              cancelHeadingFocus();
              setDiscovery({
                requested: false,
                valid: false,
                project: null,
                artifact: null,
              });
              window.history.replaceState({}, "", "#" + page);
              setExternalPaperRequest(null);
              setNavigationOpen(false);
              setProjectId(event.target.value);
              setNewProject(false);
              setNotice(null);
            }}
            aria-label={t("chooseProject")}
          >
            {!workspace?.projects.length && (
              <option value="">{t("noProject")}</option>
            )}
            {workspace?.projects.map((project) => (
              <option key={project.id} value={project.id}>
                {project.title}
              </option>
            ))}
          </select>
          {selectedProjectTitle && selectedProjectTitle.length > 28 && (
            <p className="selected-project-title">{selectedProjectTitle}</p>
          )}
        </div>
        <nav id="workspace-navigation" aria-label={t("navigation")} hidden={navigationHidden}>
          <p className="nav-group-label">{t("catalogResearchNav")}</p>
          {navigationLinks(pages.slice(0, 3))}
          <div className={`secondary-navigation${secondaryNavOpen ? " is-open" : ""}`}>
            <button
              type="button"
              className="secondary-navigation-toggle"
              aria-expanded={secondaryNavOpen}
              onClick={() => setSecondaryNavOpen((open) => !open)}
            >
              {t("catalogWritingNav")}
            </button>
            {secondaryNavOpen && navigationLinks(pages.slice(3))}
          </div>
          <div ref={setCategoryHost} hidden={page !== "literature"} />
        </nav>
        <div id="workspace-tools" className="sidebar-footer" hidden={navigationHidden}>
          <div className="sidebar-footer-tools">
            <IntegrationsSetup
              workspace={workspace}
              projectId={projectId}
              workspaceRoot={workspace?.workspace_root}
              liveState={liveIntegrations}
              onLiveStateChange={setLiveIntegrations}
              openRequest={setupOpenRequest}
              themeMode={themeMode}
              onThemeModeChange={handleThemeModeChange}
              locale={locale}
              onLocaleChange={setLocale}
              onWorkspaceRefresh={refresh}
              syncSlot={
                activeDetail ? (
                  <SyncHooksPanel
                    projectId={activeDetail.project.id}
                    projectTitle={activeDetail.project.title}
                    projectRevision={activeDetail.revision}
                    sources={syncEligibleSources}
                    screeningRecords={activeScreeningRecords}
                    workspace={workspace}
                    liveIntegrations={liveIntegrations}
                    locale={locale}
                    compact
                  />
                ) : undefined
              }
              t={t}
            />
            <ThemeQuickButton
              mode={themeMode}
              onChange={handleThemeModeChange}
              locale={locale}
              tooltipPos="top"
            />
            <button
              type="button"
              className="button secondary icon-btn cmd-palette-btn"
              aria-label={t("commandPaletteOpen")}
              data-tooltip={t("commandPaletteOpen")}
              data-tooltip-pos="top"
              onClick={() => setPaletteOpen(true)}
            >
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
                <circle cx="11" cy="11" r="7" />
                <path d="m20 20-3.5-3.5" />
              </svg>
              <span className="cmd-palette-kbd" aria-hidden="true">⌘K</span>
            </button>
          </div>
          <div
            className="language-switch"
            role="group"
            aria-label={t("language")}
          >
            <button
              aria-pressed={locale === "zh-TW"}
              onClick={() => setLocale("zh-TW")}
              lang="zh-TW"
              title="繁體中文"
            >
              繁
            </button>
            <button
              aria-pressed={locale === "zh-CN"}
              onClick={() => setLocale("zh-CN")}
              lang="zh-CN"
              title="简体中文"
            >
              简
            </button>
            <button
              aria-pressed={locale === "en"}
              onClick={() => setLocale("en")}
              lang="en"
              title="English"
            >
              EN
            </button>
          </div>
        </div>
      </aside>
      <main
        ref={mainRef}
        id="main-content"
        className="main-shell"
        tabIndex={-1}
      >
        <header className="topbar">
          <div className="breadcrumb">
            <span>{t("workspace")}</span>
            <span aria-hidden="true">/</span>
            <strong>{activeDetail?.project.title || t("projects")}</strong>
          </div>
          <div style={{ display: "inline-flex", alignItems: "center", gap: "0.45rem" }}>
            {activeDetail && (
              <button
                type="button"
                className="button secondary small inspector-btn-launch"
                aria-pressed={inspectorOpen}
                onClick={() => setInspectorOpen((openState) => !openState)}
                aria-label={t("inspectorOpenBtn")}
              >
                <span>{t("inspectorOpenBtn")}</span>
                <span className="inspector-kbd" aria-hidden="true">]</span>
              </button>
            )}
            <button
              type="button"
              className="button text-button icon-btn"
              onClick={() => setShortcutsOpen(true)}
              aria-label={t("shortcutsOpen")}
              data-tooltip={t("shortcutsOpen")}
              data-tooltip-pos="bottom-end"
            >
              <span aria-hidden="true" style={{ fontWeight: 600, fontSize: "0.8125rem" }}>?</span>
            </button>
            <button
              type="button"
              className={`button text-button icon-btn${refreshSpinning ? " is-spinning" : ""}`}
              onClick={refresh}
              aria-label={t("refresh")}
              data-tooltip={t("refresh")}
              data-tooltip-pos="bottom-end"
            >
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
                <path d="M21 12a9 9 0 1 1-2.64-6.36" />
                <path d="M21 3v6h-6" />
              </svg>
            </button>
          </div>
        </header>
        <div className={`content-wrap workspace-${page}`}>
          <div className="page-heading">
            <div>
              <div className="eyebrow">
                {activeDetail
                  ? (
                      {
                        empirical: t("empirical"),
                        review: t("reviewStudy"),
                        formal: t("formalStudy"),
                        qualitative: t("qualitativeStudy"),
                        simulation: t("simulationStudy"),
                        "design-science": t("designScienceStudy"),
                        mixed: t("mixedStudy"),
                      }[activeDetail.project.archetype] ?? t("empirical")
                    )
                  : t("local")}
              </div>
              <h1 ref={headingRef} tabIndex={-1}>
                {t(page)}
              </h1>
              <p>{t(`${page}Subtitle` as MessageKey)}</p>
            </div>
          </div>
          {connectionLost && (
            <div role="status" className="notice notice-warn">
              <span>{t("pollReconnecting")}</span>{" "}
              <button
                type="button"
                className="button secondary small"
                onClick={() => void refreshSessionTokens().then(() => refresh())}
              >
                {t("pollReconnectNow")}
              </button>
            </div>
          )}
          {pollStatus?.projectId === projectId && pollStatus.stale && (
            <div role="alert" className="notice notice-error">
              <span>
                {t(pollStatus.retrying ? "pollDelayed" : "pollStopped")}{" "}
                {pollStatus.reason} {t("pollLastSuccess")}{" "}
                <time dateTime={new Date(pollStatus.lastSuccess).toISOString()}>
                  {new Date(pollStatus.lastSuccess).toLocaleTimeString(locale)}
                </time>
              </span>
            </div>
          )}
          {notice && (
            <div
              role={notice.error ? "alert" : "status"}
              className={`notice ${notice.error ? "notice-error" : "notice-success"}`}
            >
              <span>{notice.message}</span>
              <button onClick={() => setNotice(null)} aria-label={t("dismiss")}>
                ×
              </button>
            </div>
          )}
          {workspace &&
            activeDetail &&
            (error !== null || detailError !== null) && (
              <div className="notice notice-error">
                <p>{t("refreshRetained")}</p>
                {error !== null && <ErrorMessage error={error} t={t} />}
                {detailError !== null && (
                  <ErrorMessage error={detailError} t={t} />
                )}
                <button
                  className="button secondary"
                  onClick={() => void refresh()}
                >
                  {t("retry")}
                </button>
              </div>
            )}
          {error !== null && !workspace ? (
            <>
              <ErrorMessage error={error} t={t} />
              <button
                className="button secondary"
                onClick={() => void refresh()}
              >
                {t("retry")}
              </button>
            </>
          ) : !workspace ? (
            <div className="loading-state" role="status">
              <span className="loading-dot" />
              {t("loading")}
            </div>
          ) : (
            <>
              {showCreate && (
                <section className={workspace.projects.length ? "project-onboarding compact-create" : "project-onboarding"}>
                  {workspace.projects.length === 0 && <div className="onboarding-intro">
                    <SmallEyebrow text={t("startEyebrow")} />
                    <h2>{t("startTitle")}</h2>
                    <p>{t("startBody")}</p>
                    <p>{t("integrationFirstUse")}</p>
                    <div className="onboarding-demo">
                      <button
                        type="button"
                        className="button secondary"
                        disabled={demoBusy}
                        onClick={() => {
                          setDemoBusy(true);
                          setDemoError(null);
                          void api<{ ok: true; projects: Project[] }>("/workspace/demo", {})
                            .then(async (res) => {
                              const preferred =
                                res.projects?.find((p) => p.id === "review-demo")?.id ||
                                res.projects?.[0]?.id ||
                                "";
                              await onSaved(t("saved"), undefined, { refreshWorkspace: true });
                              setExternalPaperRequest(null);
                              if (preferred) setProjectId(preferred);
                              setNewProject(false);
                            })
                            .catch((failure) => setDemoError(failure))
                            .finally(() => setDemoBusy(false));
                        }}
                      >
                        {demoBusy ? t("loadingDemo") : t("loadDemo")}
                      </button>
                      <p className="small muted">{t("loadDemoHelp")}</p>
                      {demoError !== null && <ErrorMessage error={demoError} t={t} />}
                    </div>
                  </div>}
                  <div className="onboarding-form">
                    <div className="panel-heading">
                      <h2>{t("newProject")}</h2>
                      {workspace.projects.length > 0 && (
                        <button
                          className="button text-button"
                          onClick={() => setNewProject(false)}
                        >
                          {t("cancel")}
                        </button>
                      )}
                    </div>
                    <MutationForm
                      t={t}
                      submit={t("createProject")}
                      fields={[
                        { name: "title", label: t("title") },
                        {
                          name: "id",
                          label: t("projectId"),
                          hint: t("projectIdHint"),
                          required: false,
                          pattern: "[a-z0-9][a-z0-9\\-]{0,62}",
                        },
                        {
                          name: "archetype",
                          label: t("archetype"),
                          options: [
                            { value: "empirical", label: t("empirical") },
                            { value: "review", label: t("reviewStudy") },
                            { value: "formal", label: t("formalStudy") },
                            { value: "qualitative", label: t("qualitativeStudy") },
                            { value: "simulation", label: t("simulationStudy") },
                            { value: "design-science", label: t("designScienceStudy") },
                            { value: "mixed", label: t("mixedStudy") },
                          ],
                        },
                        { name: "goal", label: t("goal"), textarea: true },
                        {
                          name: "bootstrap_query",
                          label: t("bootstrapTopicLabel"),
                          hint: t("bootstrapTopicHint"),
                          required: false,
                        },
                      ]}
                      onSubmit={async (data) => {
                        const payload = Object.fromEntries(data) as Record<string, string>;
                        const bootstrapQuery = (payload.bootstrap_query ?? "").trim();
                        delete payload.bootstrap_query;
                        const suppliedId = (payload.id ?? "").trim();
                        payload.id =
                          suppliedId ||
                          deriveProjectId(
                            payload.title ?? "",
                            workspace.projects.map((p) => p.id),
                          );
                        const created = await api<{
                          ok: true;
                          project?: Project;
                        }>("/projects", payload);
                        const id = created.project?.id || payload.id;
                        let toast = t("saved");
                        if (bootstrapQuery) {
                          try {
                            const booted = await api<{
                              ok: boolean;
                              added_count?: number;
                            }>(`/projects/${encodeURIComponent(id)}/bootstrap`, {
                              query: bootstrapQuery,
                              limit: 8,
                            });
                            if (booted.ok && (booted.added_count ?? 0) > 0) {
                              toast = t("bootstrapAddedSummary").replace(
                                "{count}",
                                String(booted.added_count ?? 0),
                              );
                            } else if (!booted.ok) {
                              toast = t("bootstrapFailedNotice");
                            }
                          } catch {
                            toast = t("bootstrapFailedNotice");
                          }
                        }
                        await onSaved(toast, undefined, { refreshWorkspace: true });
                        setExternalPaperRequest(null);
                        setProjectId(id);
                        setNewProject(false);
                        navigate("overview");
                      }}
                    />
                  </div>
                </section>
              )}
              {!showCreate &&
                (detailError !== null && !activeDetail ? (
                  <>
                    <ErrorMessage error={detailError} t={t} />
                    <button
                      className="button secondary"
                      onClick={() => void refresh()}
                    >
                      {t("retry")}
                    </button>
                  </>
                ) : activeDetail ? (
                  <>
                    {(() => {
                      const isCalmWorkspace =
                        page === "overview" ||
                        page === "literature" ||
                        page === "evidence" ||
                        page === "design";
                      const bannerWarnings = (activeDetail.warnings ?? []).filter(
                        (warning) =>
                          !isCalmWorkspace || warning !== en.writingAuthorityUnbound,
                      );
                      const savedTitles = new Map<string, string>();
                      if (bannerWarnings.some((w) => w.startsWith("Source changed or unavailable: "))) {
                        const titles = new Map(activeDetail.records.filter((r) => r.kind === "source")
                          .map((r) => [r.id, r.data.title]));
                        for (const file of activeDetail.artifacts) {
                          const title = file.source_record_id && titles.get(file.source_record_id);
                          if (file.origin === "hub-text-intake" && file.project_id === activeDetail.project.id &&
                            !file.current && typeof title === "string" && title.trim()) {
                            savedTitles.set("Source changed or unavailable: " + artifactReference(file), title);
                          }
                        }
                      }
                      const showWritingDisclosure =
                        (page === "literature" || page === "overview") &&
                        Boolean(
                          activeDetail.warnings?.includes(en.writingAuthorityUnbound),
                        );
                      return (
                        <>
                          {bannerWarnings.length > 0 && (
                            <section className="notice warnings">
                              <strong>{t("warnings")}</strong>
                              <ul>
                                {bannerWarnings.map((warning, index) => (
                                  <li key={index}>
                                    {savedTitles.has(warning) ? (
                                      <details>
                                        <summary>{t("warningSourceChangedPrefix")}{savedTitles.get(warning)}</summary>
                                        <span className="break-word">{projectWarningLabel(warning, t)}</span>
                                      </details>
                                    ) : projectWarningLabel(warning, t)}
                                  </li>
                                ))}
                              </ul>
                            </section>
                          )}
                          {showWritingDisclosure && (
                            <details className="writing-warning-disclosure">
                              <summary>{t("writingWarningSummary")}</summary>
                              <p>{t("writingAuthorityUnbound")}</p>
                            </details>
                          )}
                        </>
                      );
                    })()}
                    <ProjectPages
                      key={projectId}
                      evidenceTarget={evidenceTarget?.project === projectId ? evidenceTarget.id : undefined}
                      discoveryArtifact={
                        discovery.project === projectId
                          ? discovery.artifact
                          : null
                      }
                      invalidDiscoveryLink={
                        discovery.requested && !discovery.valid
                      }
                      navigationEpoch={navigationEpoch}
                      composerSessions={composerSessions}
                      detail={activeDetail}
                      workspace={workspace}
                      liveIntegrations={liveIntegrations}
                      page={page}
                      observationRevision={refreshCount}
                      categoryHost={categoryHost}
                      locale={locale}
                      externalPaperRequest={externalPaperRequest}
                      t={t}
                      onSaved={onSaved}
                      onOpenSetup={() => setSetupOpenRequest((value) => value + 1)}
                      navigate={navigate}
                      inspectorDockedOpen={inspectorDocked}
                      onSelectedSourceChange={handleSelectedSourceChange}
                      onVisibleSourcesChange={handleVisibleSourcesChange}
                      onLiteratureViewModeChange={setLiteratureViewMode}
                      requestedLiteratureView={requestedLiteratureView}
                    />
                  </>
                ) : projectId ? (
                  <div className="loading-state" role="status">
                    <span className="loading-dot" />
                    {t("loading")}
                  </div>
                ) : null)}
            </>
          )}
        </div>
      </main>
      {inspectorDocked && (
        <WorkstationInspectorRail
          open
          docked
          readerPaneActive={page === "literature" && literatureViewMode === "split" && Boolean(effectiveFocusedSourceId) && readerSelectedSourceId === effectiveFocusedSourceId}
          onSwitchToTable={() => {
            const nonce = ++literatureViewNonceRef.current;
            setRequestedLiteratureView({ view: "table", nonce });
            setLiteratureViewMode("table");
            if (page !== "literature") navigate("literature");
          }}
          projectId={projectId}
          detail={activeDetail}
          focusedSourceId={effectiveFocusedSourceId}
          onSelectSource={handleSelectInspectorSource}
          pinnedSourceIds={pinnedSourceIds}
          onTogglePin={handleTogglePin}
          onClearPins={handleClearPins}
          onQuickScreen={(sourceId, decision, rationale) =>
            handleQuickScreen(sourceId, decision, rationale)
          }
          onOpenInReader={(record) => {
            if (!projectId) return;
            const nonce = ++externalPaperNonceRef.current;
            setExternalPaperRequest({
              projectId,
              sourceId: record.id,
              archived: record.data.archived === true,
              nonce,
            });
            navigate("literature");
          }}
          onNavigate={navigate}
          onOpenShortcuts={() => setShortcutsOpen(true)}
          onClose={closeInspector}
          hiddenByFilter={isFocusedHiddenInReader}
          onRevealSource={handleRevealInspectorSource}
          locale={locale}
          t={t}
        />
      )}
      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        projects={workspace?.projects ?? []}
        currentProjectId={projectId}
        onSelectProject={(nextProjectId) => {
          window.dispatchEvent(new CustomEvent("research-hub:dismiss-overlays"));
          if (nextProjectId === projectId) {
            setNewProject(false);
            setNotice(null);
            return;
          }
          navigationEpoch.current++;
          navigationTarget.current = null;
          cancelHeadingFocus();
          setDiscovery({
            requested: false,
            valid: false,
            project: null,
            artifact: null,
          });
          window.history.replaceState({}, "", "#" + page);
          setExternalPaperRequest(null);
          setProjectId(nextProjectId);
          setNewProject(false);
          setNotice(null);
        }}
        sources={activeCuratedSources}
        onOpenPaper={(paper) => {
          if (!projectId) return;
          window.dispatchEvent(new CustomEvent("research-hub:dismiss-overlays"));
          const nonce = ++externalPaperNonceRef.current;
          setExternalPaperRequest({
            projectId,
            sourceId: paper.id,
            archived: paper.data.archived === true,
            nonce,
          });
          navigate("literature");
        }}
        onNavigate={(targetPage) => {
          window.dispatchEvent(new CustomEvent("research-hub:dismiss-overlays"));
          navigate(targetPage);
        }}
        onOpenSettings={() => {
          window.dispatchEvent(new CustomEvent("research-hub:dismiss-overlays"));
          setSetupOpenRequest((value) => value + 1);
        }}
        onToggleInspector={() => {
          if (!projectId) return;
          window.dispatchEvent(new CustomEvent("research-hub:dismiss-overlays"));
          setInspectorOpen((v) => !v);
        }}
        onOpenShortcuts={() => {
          window.dispatchEvent(new CustomEvent("research-hub:dismiss-overlays"));
          setShortcutsOpen(true);
        }}
        onToggleTheme={() =>
          handleThemeModeChange(resolvedTheme === "dark" ? "light" : "dark")
        }
        resolvedTheme={resolvedTheme}
        locale={locale}
      />
      {!inspectorDocked && (
        <WorkstationInspectorRail
          open={inspectorOpen && Boolean(projectId)}
          projectId={projectId}
          detail={activeDetail}
          focusedSourceId={effectiveFocusedSourceId}
          onSelectSource={handleSelectInspectorSource}
          pinnedSourceIds={pinnedSourceIds}
          onTogglePin={handleTogglePin}
          onClearPins={handleClearPins}
          onQuickScreen={(sourceId, decision, rationale) =>
            handleQuickScreen(sourceId, decision, rationale)
          }
          onOpenInReader={(record) => {
            if (!projectId) return;
            const nonce = ++externalPaperNonceRef.current;
            setExternalPaperRequest({
              projectId,
              sourceId: record.id,
              archived: record.data.archived === true,
              nonce,
            });
            navigate("literature");
          }}
          onNavigate={navigate}
          onOpenShortcuts={() => setShortcutsOpen(true)}
          onClose={closeInspector}
          hiddenByFilter={isFocusedHiddenInReader}
          onRevealSource={handleRevealInspectorSource}
          locale={locale}
          t={t}
        />
      )}
      <KeyboardShortcutsModal
        open={shortcutsOpen}
        onClose={closeShortcuts}
        t={t}
      />
      {undoExcludeToast &&
        undoExcludeToast.projectId === projectId &&
        createPortal(
          <div className="triage-undo-toast" role="status" aria-live="polite">
            <span>{t("triageExcludedToast")}: {undoExcludeToast.title}</span>
            <button
              type="button"
              className="button secondary small"
              onClick={() => {
                const snap = undoExcludeToast;
                if (snap.projectId !== projectId) return;
                if (undoTimerRef.current !== null) window.clearTimeout(undoTimerRef.current);
                setUndoExcludeToast(null);
                void handleQuickScreen(snap.sourceId, snap.prevDecision, snap.prevRationale, {
                  skipUndo: true,
                  projectId: snap.projectId,
                });
              }}
            >
              {t("triageUndo")}
            </button>
          </div>,
          document.body,
        )}
    </div>
  );
}
function SmallEyebrow({ text }: { text: string }) {
  return <span className="eyebrow">{text}</span>;
}
