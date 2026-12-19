export type Locale = "en" | "zh-TW" | "zh-CN";
export type Page =
  | "overview"
  | "literature"
  | "evidence"
  | "design"
  | "manuscript"
  | "review";
export type Operation =
  | "paper-abstract-draft"
  | "frame"
  | "outline"
  | "draft"
  | "review"
  | "revise"
  | "rebuttal"
  | "synthesize"
  | "audit"
  | "regression";
export type ResearchArchetype =
  | "empirical"
  | "review"
  | "formal"
  | "qualitative"
  | "simulation"
  | "design-science"
  | "mixed";
export interface Project {
  id: string;
  title: string;
  archetype: ResearchArchetype;
  goal: string;
  created_at?: string;
}
export interface Capability {
  status: string;
  message: string;
}
export interface SetupSnapshot {
  schema_version: number;
  source: string;
  current_status: "unknown";
  freshness: "missing" | "invalid" | "clock_skew" | "stale" | "saved";
  observed_at: string | null;
  age_seconds: number | null;
  display_max_age_seconds: number;
  components: Record<string, string>;
}
export interface ZoteroProbeResult {
  status:
    | "connected_local_and_web"
    | "connected_web"
    | "connected_local"
    | "auth_failed"
    | "missing_credentials"
    | "unreachable";
  local_api: boolean;
  web_api: string;
  observed_at: string;
}
export interface NlmProbeResult {
  status: "authenticated" | "expired" | "missing";
  code: string;
  refreshed?: boolean;
  state_present?: boolean;
  observed_at: string;
}
export interface NlmLoginJobState {
  status: "idle" | "running" | "succeeded" | "failed";
  mode: string | null;
  message: string;
  started_at?: string | null;
  finished_at?: string | null;
}
export interface ObsidianValidationResult {
  status: string;
  collection_count?: number;
  observed_at: string;
}
export interface IntegrationLiveState {
  zotero?: ZoteroProbeResult | null;
  notebooklm?: NlmProbeResult | null;
  loginJob?: NlmLoginJobState | null;
  obsidian?: ObsidianValidationResult | null;
  obsidianStatus?: string | null;
  credentials?: LocalIntegrationsCapability | null;
}
export interface LocalIntegrationsCapability {
  version: number;
  status: "available" | "unavailable";
  config_error?: boolean;
  zotero_configured?: boolean;
  zotero_api_key_present?: boolean;
  zotero_api_key_encrypted?: boolean;
  zotero_library_id?: string;
  zotero_library_type?: "user" | "group";
  zotero_credential_source?: "config" | "env" | "legacy_config" | "none";
  zotero_env_overridden?: boolean;
  unpaywall_email_present?: boolean;
  s2_api_key_present?: boolean;
  s2_api_key_encrypted?: boolean;
  nlm_state_present?: boolean;
  obsidian_cli_present?: boolean;
  obsidian_vault_configured?: boolean;
  obsidian_vault_name?: string;
}
export interface Workspace {
  ok: true;
  workspace_root?: string;
  projects: Project[];
  capabilities: {
    obsidian_validation?: {
      version: number;
      status: string;
      read_only: boolean;
      scope: string;
      authorized_vault?: string;
    };
    obsidian_snapshot_available?: boolean;
    local_integrations?: LocalIntegrationsCapability;
    text_intake?: Capability & {
      version: number;
      workspace_instance_id: string;
      max_source_bytes: number;
      formats: string[];
      storage?: { kind: string; version: number };
      experimental?: boolean;
    };
    prepare_reconciliation?: { version: number; workspace_instance_id: string };
    codex: Capability;
    writing: Capability;
    approval: Capability;
  };
  protection_scope: string;
  setup_snapshot?: SetupSnapshot;
}
export interface ResearchRecord {
  id: string;
  kind: string;
  data: Record<string, unknown>;
}
export interface Artifact {
  observed_sha256?: string | null;
  registered_at?: string;
  project_id?: string;
  source_record_id?: string;
  origin?: string;
  id: string;
  path?: string;
  storage?: { kind: string; version: number; blob_id: string };
  format?: string;
  byte_length?: number;
  role: string;
  sha256: string;
  current: boolean;
}
export interface DraftSourcePack {
  artifact_id: string;
  source_record_id: string;
  source_sha256: string;
  start: number;
  end: number;
  text: string;
  text_sha256: string;
  source: {
    title: string;
    locator: string;
    identity_status: string;
    publication_version: string;
  };
  scope: "abstract";
  scope_basis: string;
  truncated: false;
}
export interface Task {
  project_id?: string;
  id: string;
  operation: Operation;
  mode: "handoff" | "connected";
  status: string;
  action_hash: string;
  input_hash?: string;
  skill?: string;
  result?: unknown;
  request?: { research_draft?: { source_pack: DraftSourcePack } };
  error?: string;
  blocker?: string;
  execution_provenance?: Record<string, unknown> | null;
  updated_at?: string;
  acceptance_current?: boolean;
  freshness?: TaskFreshness;
}
export type RevisionStatus = "current" | "stale" | "unknown";
export interface TaskFreshness {
  status: RevisionStatus;
  reasons: { code: string; message: string; ref: string; detail?: string }[];
  input_references: RevisionReference[];
  output_references: RevisionReference[];
}
export interface RevisionReference {
  kind: string;
  ref: string;
  status: RevisionStatus;
  path?: string;
  expected_sha256?: string;
  observed_sha256?: string;
}
export interface PriorRejectedAction {
  action_id: string;
  id?: string;
  status: string;
  decision?: string | null;
  recovery_state?: string | null;
  action_hash?: string;
  updated_at?: string;
  decided_at?: string;
  rationale?: string;
}
export interface DeliveryPreviewEntry {
  name: string;
  size: number;
}
export interface DeliveryPreviewResponse {
  ok: true;
  action_id: string;
  entries: DeliveryPreviewEntry[];
  total_entries: number;
}
export interface DeliveryAction {
  id: string;
  kind: "delivery_bundle";
  status:
    | "awaiting_human"
    | "approved"
    | "pending_external_action"
    | "completed"
    | "declined"
    | "cancelled";
  action_hash: string;
  packet: unknown;
  receipt?: {
    path: string;
    sha256: string;
    verified_at: string;
    entries?: DeliveryPreviewEntry[];
    total_entries?: number;
  };
  updated_at?: string;
  decided_at?: string;
  created_at?: string;
  prior_rejected_actions?: PriorRejectedAction[];
  recovery_state?: string;
  recovery_history?: Record<string, unknown>[];
}
export interface PaperAuthority {
  status?: string;
  scope?: string;
  path?: string;
  relative_path?: string | null;
  paper_dir?: string;
  warning?: string;
  claims_present?: boolean;
  figures_present?: boolean;
  coverage?: string;
  [key: string]: unknown;
}
export interface TaskPreviewCandidate {
  path: string;
  sha256?: string;
  observed_sha256?: string;
  status?: string;
  kind?: string;
  content?: string;
  baseline_path?: string | null;
  baseline_status?: "current" | "stale" | "missing" | "unavailable";
  baseline_expected_sha256?: string | null;
  baseline_observed_sha256?: string | null;
  unified_diff?: string | null;
  coverage_notice?: string;
  has_tracked_changes?: boolean;
  has_comments?: boolean;
  truncated?: boolean;
}
export interface TaskPreviewResponse {
  ok: true;
  task_id: string;
  action_hash?: string;
  prose?: string;
  baseline_status?: "current" | "stale" | "missing" | "unavailable";
  baseline_expected_sha256?: string | null;
  baseline_observed_sha256?: string | null;
  candidates: TaskPreviewCandidate[];
}
export interface StaleImpactNode {
  kind: string;
  id: string;
  status: "stale_needs_review" | string;
  direct: boolean;
  triggers: string[];
}

export interface StaleImpactSummary {
  dependency_count: number;
  has_stale: boolean;
  stale_count: number;
  stale_nodes: StaleImpactNode[];
  stale_artifact_ids: string[];
  stale_claim_ids: string[];
  stale_figure_ids: string[];
  stale_manuscript_ids: string[];
  dependencies_digest: string;
}

export interface ArtifactDependency {
  id: string;
  project_id: string;
  upstream_kind: string;
  upstream_id: string;
  upstream_sha256?: string | null;
  downstream_kind: string;
  downstream_id: string;
  relation: string;
  note?: string;
  created_at: string;
}

export interface StageGatesSummary {
  project_id: string;
  stage1_coverage: {
    status: "ready" | "incomplete" | "not-started" | string;
    blockers: string[];
    advisory: string[];
    counts: {
      sources: number;
      included: number;
      excluded: number;
      unreviewed: number;
    };
    body_completeness_counts: {
      confirmed: number;
      pending: number;
      incomplete: number;
      unassessed: number;
    };
  };
  claim_grounding: {
    status: "pass" | "warn" | "block" | string;
    total_claims: number;
    checked_claims: number;
    violations: Array<{
      code: string;
      claim_id: string;
      message: string;
      [key: string]: unknown;
    }>;
    advisory: Array<{
      code: string;
      claim_id: string;
      message: string;
      [key: string]: unknown;
    }>;
  };
  direction_review: {
    exists: boolean;
    valid: boolean | null;
    eligible_for_design: boolean | null;
    disposition?: string;
    error?: string;
    review_sha256?: string | null;
  };
  design_brief: {
    exists: boolean;
    status: string;
    approved: boolean;
    ready_for_downstream: boolean;
    ready_for_confirmatory: boolean;
    sharpened_rq?: string;
    blocking_reasons: string[];
    confirmatory_blocking_reasons?: string[];
  };
  research_plan: {
    exists: boolean;
    valid: boolean;
    schema_version?: string | null;
    plan_id?: string | null;
    version?: number | null;
    ready_for_execution_gate: boolean;
    blocking_reasons: string[];
    blocking_unknowns: Array<{ unknown_id: string; description: string; resolve_before?: string }>;
    blocked_conditions: Array<{ condition_ref: string; disposition: string; response?: string }>;
  };
  blocking_reasons: string[];
}

export interface DecisionPreview {
  project_id: string;
  archetype?: string;
  contribution_type?: string | null;
  approved_question?: string;
  rq_aligned?: boolean;
  readiness_level: string;
  stale_artifacts?: string[];
  affected_claims?: string[];
  stale_impact?: StaleImpactSummary | null;
  stage_gates?: StageGatesSummary | null;
  run_warnings?: string[];
  run_errors?: string[];
  [key: string]: unknown;
}

export interface ProjectGatesResponse extends StageGatesSummary {
  ok: true;
}

export interface ProjectDependenciesResponse {
  ok: true;
  project_id: string;
  dependencies: ArtifactDependency[];
  stale_impact: StaleImpactSummary;
}

export interface ClaimReviewEntry {
  id: string;
  claim_id: string;
  source_id: string;
  verdict: "supported" | "partial" | "contradicted" | "insufficient";
  locator: string;
  rationale: string;
  recorded_at: string;
  current: boolean;
  start?: number;
  end?: number;
}

export interface ProjectDetail {
  claim_reviews?: ClaimReviewEntry[];
  ok: true;
  project: Project;
  artifacts: Artifact[];
  records: ResearchRecord[];
  tasks: Task[];
  actions: DeliveryAction[];
  manuscript: Record<string, unknown> | null;
  paper_authority?: PaperAuthority | null;
  workflow: Record<string, unknown> | null;
  decision_preview?: DecisionPreview | null;
  stage_gates?: StageGatesSummary | null;
  stale_impact?: StaleImpactSummary | null;
  revision?: string;
  warnings: string[];
}
export interface SearchResult {
  source_id: string;
  title: string;
  locator?: string;
  doi?: string;
  authors?: string[];
  year?: string | number;
  venue?: string;
  journal?: string;
  abstract?: string;
  reading_scope?: string;
}
export interface HandoffTaskPayload {
  operation: "synthesize" | "frame";
  instructions: string;
  selected_source_ids?: string[];
  skill?: string;
}

export type DocxAuditMode =
  | "default"
  | "clean-submission"
  | "clean-labeled"
  | "track-changes";

export interface AuditProjectRequest {
  operation:
    | "state"
    | "consistency"
    | "prose"
    | "candidate"
    | "docx"
    | "regression"
    | string;
  candidate?: string;
  before?: string;
  prose_diff?: boolean;
  docx_mode?: DocxAuditMode;
}

export type LedgerAction = "init" | "sync" | "record-rule";

export interface LedgerRequest {
  manuscript?: string;
  action: LedgerAction;
  record_rule?: string;
  rule_id?: string;
  rule_kind?: string;
  rule_severity?: string;
  scope_roles?: string[];
  extended_outline?: boolean;
  force?: boolean;
}

export interface LedgerResponse {
  ok: boolean;
  action: LedgerAction;
  report: unknown;
  exit_code: number;
  adapter_sha256: string;
  checked_files: Record<string, string>;
  semantic_acceptance: "not_performed";
}

export type TriadStage = "working-draft" | "final";

export interface TriadRequest {
  clean_revision?: string;
  track_change_final?: string;
  response?: string;
  stage: TriadStage;
}

export interface TriadResponse {
  ok: boolean;
  stage: TriadStage;
  report: unknown;
  exit_code: number;
  adapter_sha256: string;
  checked_files: Record<string, string>;
  semantic_acceptance: "not_performed";
}

export type ScopedPassMode =
  | "plan"
  | "draft"
  | "revise"
  | "proofread"
  | "review";

export type ScopedPassVerificationMode =
  | "auto"
  | "strict_preservation"
  | "curated_salience";

export interface ScopedPassRequest {
  manuscript?: string;
  target?: string;
  target_blocks?: string[];
  frozen_blocks?: string[];
  mode?: ScopedPassMode;
  verification_mode?: ScopedPassVerificationMode;
  task?: string;
  verify_reply?: string;
  pass_dir?: string;
  outbound_guard?: boolean;
}

export interface ScopedPassResponse {
  ok: boolean;
  report: unknown;
  exit_code: number;
  pass_dir: string;
  adapter_sha256: string;
  checked_files: Record<string, string>;
  semantic_acceptance: "not_performed";
}

export type ManuscriptCheckStage = "draft" | "revision" | "submission";

export interface ManuscriptCheckRequest {
  manuscript?: string;
  stage?: ManuscriptCheckStage;
  companion?: string[];
  response?: string;
  tracked?: string;
  bib?: string;
  highlights?: string;
  abstract?: string;
}

export interface ManuscriptCheckResponse {
  ok: boolean;
  exit_code: number;
  stage: ManuscriptCheckStage;
  status?: string | null;
  report: unknown;
  adapter_sha256: string;
  checked_files: Record<string, string>;
  semantic_acceptance: "not_performed";
}

export type ApplyPassDocxMode = "track-changes" | "clean-replace";

export interface ApplyVerifiedPassRequest {
  pass_dir: string;
  manuscript?: string;
  output?: string;
  in_place?: boolean;
  force?: boolean;
  docx_mode?: ApplyPassDocxMode;
  author?: string;
  allow_flatten?: boolean;
  dry_run?: boolean;
}

export interface ApplyVerifiedPassResponse {
  ok: boolean;
  exit_code: number;
  dry_run: boolean;
  in_place: boolean;
  pass_dir: string;
  output?: string | null;
  before_sha256: string;
  after_sha256: string;
  report: unknown;
  adapter_sha256: string;
  checked_files: Record<string, string>;
  semantic_acceptance: "not_performed";
}

export interface FigureStyleRequest {
  paths?: string[];
  min_width?: number;
}

export interface FigureStyleResponse {
  ok: boolean;
  exit_code: number;
  min_width: number;
  report: unknown;
  adapter_sha256: string;
  checked_files: Record<string, string>;
  semantic_acceptance: "not_performed";
}

export type ReadinessVerdict = "ready" | "ready_with_waivers" | "not_ready";
export type ReadinessCheckStatus = "pass" | "warn" | "block" | "waived";
export type ReadinessCategory =
  | "manuscript_binding"
  | "delivery_candidates"
  | "paper_memory"
  | "bibliography"
  | "run_receipts"
  | "stage_gates"
  | "lineage";

export interface SubmissionReadinessCheckWaiver {
  actor?: string;
  rationale?: string;
  recorded_at?: string;
  snapshot_fingerprint?: string;
}

export interface SubmissionReadinessCheck {
  id: string;
  category: ReadinessCategory | string;
  title: string;
  status: ReadinessCheckStatus;
  detail: string;
  waivable?: boolean;
  original_status?: "warn" | "block" | string;
  waiver?: SubmissionReadinessCheckWaiver;
  [key: string]: unknown;
}

export interface SubmissionWaiver {
  check_id: string;
  actor?: string;
  rationale?: string;
  snapshot_fingerprint?: string;
  recorded_at?: string;
  status?: "active" | "stale" | "inactive" | string;
  reason?: string;
  [key: string]: unknown;
}

export interface SubmissionReadinessResponse {
  ok: true;
  project_id: string;
  verdict: ReadinessVerdict;
  blocking_count: number;
  warning_count: number;
  waived_count: number;
  snapshot_fingerprint: string;
  checks: SubmissionReadinessCheck[];
  waivers: SubmissionWaiver[];
  publication_authorized: false;
  semantic_acceptance: "not_performed";
}

export interface SubmissionWaiverMutationRequest {
  action: "record" | "remove";
  check_id: string;
  actor?: string;
  rationale?: string;
  snapshot_fingerprint?: string;
}

export interface SubmissionWaiverMutationResponse {
  ok: true;
  readiness?: SubmissionReadinessResponse;
  waivers?: SubmissionWaiver[];
  [key: string]: unknown;
}

export interface WorkspaceHygieneCategory {
  count?: number;
  bytes?: number;
  items?: string[];
  eligible?: boolean;
  sqlite_bytes?: number;
  wal_bytes?: number;
  shm_bytes?: number;
  freelist_bytes?: number;
  reclaimable_bytes?: number;
  preserved_user_edits?: string[];
}

export interface WorkspaceHygieneReport {
  ok: true;
  dry_run: boolean;
  applied: boolean;
  reclaimable_count: number;
  reclaimable_bytes: number;
  preserved_user_edits: string[];
  categories: Record<string, WorkspaceHygieneCategory>;
  protected_summary?: Record<string, unknown>;
}

export interface WorkspaceHygieneCleanupResponse {
  ok: true;
  dry_run: boolean;
  applied: boolean;
  deleted_count: number;
  reclaimed_bytes: number;
  preserved_user_edits?: string[];
  categories?: Record<string, WorkspaceHygieneCategory>;
  [key: string]: unknown;
}
