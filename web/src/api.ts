import type {
  ApplyVerifiedPassRequest,
  ApplyVerifiedPassResponse,
  AuditProjectRequest,
  FigureStyleRequest,
  FigureStyleResponse,
  LedgerRequest,
  LedgerResponse,
  ManuscriptCheckRequest,
  ManuscriptCheckResponse,
  ScopedPassRequest,
  ScopedPassResponse,
  SubmissionReadinessResponse,
  SubmissionWaiverMutationRequest,
  SubmissionWaiverMutationResponse,
  TriadRequest,
  TriadResponse,
} from "./types";

export class ApiError extends Error {
  constructor(
    message: string,
    public code: string,
    public status: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export function metaToken(name: string): string {
  return (
    document.querySelector<HTMLMetaElement>(`meta[name="${name}"]`)?.content ??
    ""
  );
}

function upsertMeta(name: string, content: string): void {
  let node = document.querySelector<HTMLMetaElement>(`meta[name="${name}"]`);
  if (!node && document.head) {
    node = document.createElement("meta");
    node.name = name;
    document.head.appendChild(node);
  }
  if (node) node.content = content;
}

/** Re-sync CSRF/human tokens after an unexpected server restart without reloading UI state. */
export async function refreshSessionTokens(signal?: AbortSignal): Promise<boolean> {
  if (signal?.aborted) return false;
  const controller = new AbortController();
  const onAbort = () => controller.abort();
  signal?.addEventListener("abort", onAbort, { once: true });
  const timer = window.setTimeout(() => controller.abort(), 5000);
  try {
    const response = await fetch("/app/", {
      credentials: "same-origin",
      cache: "no-store",
      signal: controller.signal,
    });
    if (!response.ok) return false;
    const html = await response.text();
    const csrfMatch = html.match(/<meta\s+name="research-hub-csrf-token"\s+content="([^"]+)"/i);
    if (csrfMatch?.[1]) upsertMeta("research-hub-csrf-token", csrfMatch[1]);
    const humanMatch = html.match(/<meta\s+name="research-hub-human-token"\s+content="([^"]+)"/i);
    if (humanMatch?.[1]) upsertMeta("research-hub-human-token", humanMatch[1]);
    return Boolean(csrfMatch?.[1]);
  } catch {
    return false;
  } finally {
    window.clearTimeout(timer);
    signal?.removeEventListener("abort", onAbort);
  }
}

/** Tokens are read from this server-rendered document, never persisted or included in URLs. */
export async function api<T>(
  path: string,
  body?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  // Writes have separate outcome semantics: never timeout/replay a mutation.
  if (body !== undefined) return request<T>(path, body, signal);
  return readWithDeadline<T>(path, signal);
}

// Includes response-body consumption, not just receipt of HTTP headers.
export const READ_TIMEOUT_MS = 15000;
async function readWithDeadline<T>(
  path: string,
  signal?: AbortSignal,
  workspaceInstance?: string,
): Promise<T> {
  if (signal?.aborted) throw signal.reason;
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  let onAbort: (() => void) | undefined;
  const interrupted = new Promise<never>((_, reject) => {
    onAbort = () => {
      reject(signal!.reason);
      controller.abort(signal!.reason);
    };
    signal?.addEventListener("abort", onAbort, { once: true });
    timer = setTimeout(() => {
      const failure = new ApiError(
        "The server read timed out. Try refreshing; no write was repeated.",
        "read_timeout",
        408,
      );
      reject(failure);
      controller.abort(failure);
    }, READ_TIMEOUT_MS);
  });
  try {
    // Race also fences late results from a transport that ignores cancellation.
    return await Promise.race([
      request<T>(path, undefined, controller.signal, false, workspaceInstance),
      interrupted,
    ]);
  } finally {
    clearTimeout(timer);
    if (onAbort) signal?.removeEventListener("abort", onAbort);
  }
}

export interface AuditReport {
  ok: boolean;
  operation: string;
  report: unknown;
  exit_code: number;
  adapter_sha256: string;
  checked_files?: Record<string, string>;
  checked_artifacts?: Record<string, string>;
  semantic_acceptance: "not_performed";
}

/** Only the audit endpoint treats an explicit report with ok:false as findings. */
export async function auditProject(
  projectId: string,
  body: AuditProjectRequest | Record<string, unknown>,
): Promise<AuditReport> {
  return request<AuditReport>(
    `/projects/${segment(projectId)}/audit`,
    body,
    undefined,
    true,
  );
}

export async function runManuscriptLedger(
  projectId: string,
  body: LedgerRequest,
  signal?: AbortSignal,
): Promise<LedgerResponse> {
  return request<LedgerResponse>(
    `/projects/${segment(projectId)}/ledger`,
    body,
    signal,
    true,
  );
}

export async function runRevisionTriad(
  projectId: string,
  body: TriadRequest,
  signal?: AbortSignal,
): Promise<TriadResponse> {
  return request<TriadResponse>(
    `/projects/${segment(projectId)}/triad`,
    body,
    signal,
    true,
  );
}

export async function runScopedPass(
  projectId: string,
  body: ScopedPassRequest,
  signal?: AbortSignal,
): Promise<ScopedPassResponse> {
  return request<ScopedPassResponse>(
    `/projects/${segment(projectId)}/scoped-pass`,
    body,
    signal,
    true,
  );
}

export async function runManuscriptCheck(
  projectId: string,
  body: ManuscriptCheckRequest,
  signal?: AbortSignal,
): Promise<ManuscriptCheckResponse> {
  return request<ManuscriptCheckResponse>(
    `/projects/${segment(projectId)}/check`,
    body,
    signal,
    true,
  );
}

export async function runApplyVerifiedPass(
  projectId: string,
  body: ApplyVerifiedPassRequest,
  signal?: AbortSignal,
): Promise<ApplyVerifiedPassResponse> {
  return request<ApplyVerifiedPassResponse>(
    `/projects/${segment(projectId)}/apply-pass`,
    body,
    signal,
    true,
  );
}

export async function runFigureStyleAudit(
  projectId: string,
  body: FigureStyleRequest,
  signal?: AbortSignal,
): Promise<FigureStyleResponse> {
  return request<FigureStyleResponse>(
    `/projects/${segment(projectId)}/figure-style`,
    body,
    signal,
    true,
  );
}

export function fetchSubmissionReadiness(
  projectId: string,
  signal?: AbortSignal,
): Promise<SubmissionReadinessResponse> {
  return api<SubmissionReadinessResponse>(
    `/projects/${segment(projectId)}/submission-readiness`,
    undefined,
    signal,
  );
}

export function getProjectGates(
  projectId: string,
  signal?: AbortSignal,
): Promise<import("./types").ProjectGatesResponse> {
  return api<import("./types").ProjectGatesResponse>(
    `/projects/${segment(projectId)}/gates`,
    undefined,
    signal,
  );
}

export function getProjectDependencies(
  projectId: string,
  signal?: AbortSignal,
): Promise<import("./types").ProjectDependenciesResponse> {
  return api<import("./types").ProjectDependenciesResponse>(
    `/projects/${segment(projectId)}/dependencies`,
    undefined,
    signal,
  );
}

export function addProjectDependency(
  projectId: string,
  body: {
    upstream_kind: string;
    upstream_id: string;
    downstream_kind: string;
    downstream_id: string;
    relation?: string;
    note?: string;
  },
  signal?: AbortSignal,
): Promise<import("./types").ProjectDependenciesResponse> {
  return api<import("./types").ProjectDependenciesResponse>(
    `/projects/${segment(projectId)}/dependencies`,
    { action: "add", ...body },
    signal,
  );
}

export function removeProjectDependency(
  projectId: string,
  dependencyId: string,
  signal?: AbortSignal,
): Promise<import("./types").ProjectDependenciesResponse> {
  return api<import("./types").ProjectDependenciesResponse>(
    `/projects/${segment(projectId)}/dependencies`,
    { action: "remove", dependency_id: dependencyId },
    signal,
  );
}

export function mutateSubmissionWaiver(
  projectId: string,
  body: SubmissionWaiverMutationRequest,
  signal?: AbortSignal,
): Promise<SubmissionWaiverMutationResponse> {
  return api<SubmissionWaiverMutationResponse>(
    `/projects/${segment(projectId)}/submission-waiver`,
    body,
    signal,
  );
}

/** Integration sync hooks return ok:false with partial_failure or failed receipts on HTTP 200. */
export async function apiAllowingSyncReceipt<T>(
  path: string,
  body: unknown,
  signal?: AbortSignal,
): Promise<T> {
  return request<T>(path, body, signal, false, undefined, true);
}

async function request<T>(
  path: string,
  body?: unknown,
  signal?: AbortSignal,
  allowAuditFindings = false,
  workspaceInstance?: string,
  allowSyncReceipt = false,
): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (workspaceInstance) headers["X-Workspace-Instance"] = workspaceInstance;
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    headers["X-CSRF-Token"] = metaToken("research-hub-csrf-token");
    if (
      /^\/(tasks|actions)\/[^/]+\/decision$/.test(path) ||
      /^\/projects\/[^/]+\/(submission-waiver|claim-review)$/.test(path)
    ) {
      const token = metaToken("research-hub-human-token");
      if (token) headers["X-Human-Token"] = token;
    }
  }
  const response = await fetch(`/api/v1${path}`, {
    method: body === undefined ? "GET" : "POST",
    headers,
    credentials: "same-origin",
    body: body === undefined ? undefined : JSON.stringify(body),
    signal,
  });
  let value: {
    ok?: boolean;
    status?: string;
    error?: string;
    code?: string;
    report?: unknown;
    operation?: string;
    action?: string;
    stage?: string;
    pass_dir?: string;
    checked_files?: unknown;
    exit_code?: number;
    adapter_sha256?: string;
    semantic_acceptance?: string;
  };
  try {
    value = await response.json();
  } catch (failure) {
    // Project changes can cancel the body after fetch has returned its headers.
    if (signal?.aborted) throw failure;
    throw new ApiError(
      `The server returned an unreadable response (HTTP ${response.status}).`,
      "invalid_response",
      response.status,
    );
  }
  if (!value || typeof value !== "object")
    throw new ApiError(
      "The server returned an invalid response.",
      "invalid_response",
      response.status,
    );
  const auditFindings =
    allowAuditFindings &&
    value.ok === false &&
    Object.hasOwn(value, "report") &&
    typeof value.exit_code === "number" &&
    typeof value.adapter_sha256 === "string" &&
    value.semantic_acceptance === "not_performed" &&
    (typeof value.operation === "string" ||
      typeof value.action === "string" ||
      typeof value.stage === "string" ||
      typeof value.pass_dir === "string" ||
      (typeof value.checked_files === "object" &&
        value.checked_files !== null &&
        !Array.isArray(value.checked_files)));
  const syncReceipt =
    allowSyncReceipt &&
    response.status === 200 &&
    value.ok === false &&
    typeof value.status === "string" &&
    ["partial_failure", "failed"].includes(value.status);
  if (
    (!response.ok && !(response.status === 400 && auditFindings)) ||
    (value.ok !== true && !auditFindings && !syncReceipt)
  ) {
    throw new ApiError(
      value.error || `The request failed (HTTP ${response.status}).`,
      value.code || "request_failed",
      response.status,
    );
  }
  return value as T;
}

/** Refresh CSRF/human tokens when a local integration action hits an explicit 403 forbidden after idle restart. */
export async function recoverCsrfIfForbidden(err: unknown): Promise<boolean> {
  if (err instanceof ApiError && err.status === 403 && err.code === "forbidden") {
    return refreshSessionTokens();
  }
  return false;
}

export function fetchWorkspaceHygiene(
  signal?: AbortSignal,
): Promise<import("./types").WorkspaceHygieneReport> {
  return api<import("./types").WorkspaceHygieneReport>(
    "/workspace/hygiene",
    undefined,
    signal,
  );
}

export function cleanupWorkspaceHygiene(
  body: { dry_run?: boolean; categories?: string[] } = {},
  signal?: AbortSignal,
): Promise<import("./types").WorkspaceHygieneCleanupResponse> {
  return request<import("./types").WorkspaceHygieneCleanupResponse>(
    "/workspace/hygiene/cleanup",
    body,
    signal,
  );
}

export const segment = (value: string): string => encodeURIComponent(value);
export function safeSourceUrl(locator: unknown): string | undefined {
  if (typeof locator !== "string") return;
  try {
    const url = new URL(locator);
    if (url.protocol === "https:" || url.protocol === "http:") return url.href;
  } catch {
    /* A plain locator remains visible as text. */
  }
}
export function downloadPacket(packet: unknown, taskId: string): void {
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(packet, null, 2)], { type: "application/json" }),
  );
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `research-task-${taskId.replace(/[^a-zA-Z0-9_-]/g, "_")}.json`;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** Exact-key read only; retains the normal bounded GET deadline and origin policy. */
export function lookupPreparation<T>(
  projectId: string,
  key: string,
  workspaceInstance: string,
  signal?: AbortSignal,
): Promise<T> {
  return readWithDeadline<T>(
    `/projects/${segment(projectId)}/preparations/${segment(key)}`,
    signal,
    workspaceInstance,
  );
}

export function lookupTextIntake<T>(
  projectId: string,
  key: string,
  workspaceInstance: string,
  signal?: AbortSignal,
): Promise<T> {
  return readWithDeadline<T>(
    "/projects/" + segment(projectId) + "/source-text/" + segment(key),
    signal,
    workspaceInstance,
  );
}
