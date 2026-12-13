"""Workspace CLI: explicit project roots and machine-readable results."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .core import SUPPORTED_ARCHETYPES, WorkspaceError
from .service import WorkspaceService, call_workspace
from .tasks import _LOCAL_HUMAN

MAX_BATCH_BYTES = 2_100_000


def add_workspace_parsers(subparsers):
    for resource, operations in {
        "project": (
            "create", "demo", "list", "show", "bootstrap", "paper-authority", "decision-preview",
            "gates", "dependencies", "direction-review", "research-plan",
            "submission-readiness", "submission-waiver",
            "register", "record", "search", "discovery-check", "discovery-save", "discovery-replay",
            "native-summary-context", "native-summary-compose", "native-summary-import",
            "native-summary-read", "native-summary-export",
        ),
        "manuscript": (
            "bind", "rebind", "state", "audit", "impact", "envelope", "verify-numbers",
            "ledger", "triad", "scoped-pass", "check", "apply-pass", "figure-style",
        ),
        "task": ("audit-batch", "create", "list", "show", "preview", "run", "handoff", "import", "decide", "cancel", "recover"),
        "action": ("prepare", "show", "decide", "execute", "reconcile", "recover"),
        "workspace": ("cleanup",),
    }.items():
        parent = subparsers.add_parser(resource, help=f"Research workspace {resource} operations")
        children = parent.add_subparsers(dest="workspace_operation", required=True)
        for operation in operations:
            if resource == "task" and operation == "audit-batch":
                from .batch_audit import add_arguments

                parser = children.add_parser(
                    operation, help="Audit explicit existing abstract tasks offline",
                    description="Read-only binding audit of selected tasks; no generation or human acceptance.",
                )
                add_arguments(parser)
                continue
            parser = children.add_parser(operation)
            parser.add_argument("--root", required=True, help="Explicit local research workspace directory")
            parser.add_argument("--json", action="store_true")
            if (resource == "project" and operation not in {"list", "create", "demo"}) or resource == "manuscript" or (resource == "task" and operation in {"create", "list"}):
                parser.add_argument("--project", required=True)
            if resource == "project" and operation == "create":
                parser.add_argument("id")
                parser.add_argument("--title", required=True)
                parser.add_argument("--archetype", choices=list(SUPPORTED_ARCHETYPES), default="empirical")
                parser.add_argument("--contribution-type", choices=["empirical_delta", "methodological", "reframing", "synthesis"], default=None)
                parser.add_argument("--paper-dir-scope", choices=["project", "root", "none"], default=None)
                parser.add_argument("--goal", default="")
            if resource == "project" and operation == "paper-authority":
                parser.add_argument("--scope", choices=["project", "root", "none"], required=True)
            if resource == "project" and operation == "submission-waiver":
                parser.add_argument("--check-id", required=True)
                parser.add_argument("--action", choices=["record", "remove"], default="record")
                parser.add_argument("--actor")
                parser.add_argument("--rationale")
                parser.add_argument("--snapshot-fingerprint")
            if resource == "project" and operation in {"discovery-check", "discovery-save"}:
                parser.add_argument("--path", required=True, help="Explicit native observations JSON inside root")
            if resource == "project" and operation in {"direction-review", "research-plan"}:
                parser.add_argument("--path", help="Optional JSON path inside root (defaults to project artifact)")
            if resource == "project" and operation == "dependencies":
                parser.add_argument("--action", choices=["list", "add", "remove"], default="list")
                parser.add_argument("--upstream-kind")
                parser.add_argument("--upstream-id")
                parser.add_argument("--downstream-kind")
                parser.add_argument("--downstream-id")
                parser.add_argument("--relation", default="derived_from")
                parser.add_argument("--note", default="")
                parser.add_argument("--dependency-id")
            if resource == "project" and operation == "discovery-replay":
                parser.add_argument("--artifact-id", required=True)
            if resource == "project" and operation in {"native-summary-context", "native-summary-compose", "native-summary-read", "native-summary-export"}:
                parser.add_argument("--source-record-id", required=True)
            if resource == "project" and operation == "native-summary-compose":
                parser.description = "Read-only snapshot preview; not a save, live binding check or semantic assessment."
                parser.add_argument("--context-path", required=True, help="Saved context JSON, relative to root (512 KiB maximum)")
                parser.add_argument("--sections-path", required=True, help="Seven authored sections JSON, relative to root (256 KiB maximum)")
            if resource == "project" and operation == "native-summary-context":
                parser.add_argument("--selections", required=True, help="JSON list of artifact_id/start/end selections")
            if resource == "project" and operation == "native-summary-import":
                parser.add_argument("--path", required=True, help="Authored envelope JSON, relative to workspace root")
            if resource == "project" and operation == "register":
                parser.add_argument("--path", required=True)
                parser.add_argument("--role", required=True)
                parser.add_argument("--source-record-id", help="Explicit existing project source owning this evidence reference")
            if resource == "project" and operation == "record":
                parser.add_argument("--kind", required=True)
                parser.add_argument("--data", required=True, help="Record JSON object")
                mode = parser.add_mutually_exclusive_group()
                mode.add_argument("--dry-run", action="store_true", help="Preview source metadata without opening the declared workspace")
                mode.add_argument("--apply", action="store_true", help="With --batch only: atomically save source metadata in the selected project")
                parser.add_argument("--batch", action="store_true", help="With --dry-run or --apply: an array of source data objects")
                parser.add_argument("--existing-records", help="With --dry-run --batch only: caller-supplied project-bound source snapshot JSON")
            if resource == "project" and operation == "search":
                parser.add_argument("--query", required=True)
                parser.add_argument("--limit", type=int, default=5)
            if resource == "project" and operation == "bootstrap":
                parser.add_argument("--topic", required=True, help="Research topic query for candidate literature retrieval")
                parser.add_argument("--limit", type=int, default=8, help="Maximum candidate papers to retrieve (1..15, default: 8)")
                parser.add_argument("--dry-run", action="store_true", help="Validate query and project without external search or writes")
            if resource == "task" and operation == "create":
                parser.add_argument("--operation", required=True)
                parser.add_argument("--mode", choices=["handoff", "connected"], default="handoff")
                parser.add_argument("--instructions", default="")
                parser.add_argument("--source-selection", help="Exact selected abstract range JSON (research profile only)")
                parser.add_argument("--selected-source-ids", help="JSON array or comma-separated source record IDs for synthesize/frame scoping")
                parser.add_argument("--skill", choices=["paper-summarize", "literature-triage-matrix"], default=None, help="Explicit skill target for synthesize handoff tasks")
            if resource == "task" and operation not in {"create", "list"}:
                parser.add_argument("task_id")
            if resource == "action":
                if operation == "prepare":
                    parser.add_argument("--project", required=True)
                    parser.add_argument("--task-ids", nargs="+", required=True)
                    parser.add_argument("--include-restricted-sources", action="store_true")
                else:
                    parser.add_argument("action_id")
                    if operation == "recover":
                        parser.add_argument("--resolution", choices=["inspect", "retry", "abandon"], default="inspect")
            if resource == "task" and operation == "import":
                parser.add_argument("--file", required=True, help="Host result JSON including input_hash, prose, status and artifacts")
            if resource in {"task", "action"} and operation == "decide":
                parser.add_argument("--outcome", choices=["accept", "decline", "revise", "cancel"], required=True)
                parser.add_argument("--actor", required=True)
                parser.add_argument("--rationale", required=True)
            if resource == "manuscript" and operation == "audit":
                parser.add_argument("--check", choices=["state", "consistency", "prose", "candidate", "docx", "regression"], default="state")
                parser.add_argument("--candidate")
                parser.add_argument("--before")
                parser.add_argument("--prose-diff", action="store_true")
                parser.add_argument("--docx-mode", choices=["default", "clean-submission", "clean-labeled", "track-changes"])
            if resource == "manuscript" and operation == "envelope":
                parser.add_argument("--manuscript")
                parser.add_argument("--target")
                parser.add_argument("--mode", choices=["plan", "draft", "revise", "proofread", "review"], default="revise")
                parser.add_argument("--task")
                parser.add_argument("--companion", nargs="*")
                parser.add_argument("--max-tokens", type=int, default=4500)
            if resource == "manuscript" and operation == "verify-numbers":
                parser.add_argument("--mode", choices=["strict_preservation", "curated_salience"], default="curated_salience")
                parser.add_argument("--before")
                parser.add_argument("--after")
                parser.add_argument("--reply-json")
                parser.add_argument("--source", nargs="*")
                parser.add_argument("--spine")
            if resource == "manuscript" and operation == "ledger":
                parser.add_argument("--manuscript")
                parser.add_argument("--action", choices=["init", "sync", "record-rule"], default="init")
                parser.add_argument("--record-rule")
                parser.add_argument("--rule-id")
                parser.add_argument("--rule-kind")
                parser.add_argument("--rule-severity")
                parser.add_argument("--scope-roles", nargs="*")
                parser.add_argument("--supersedes")
                parser.add_argument("--extended-outline", action="store_true")
                parser.add_argument("--force", action="store_true")
            if resource == "manuscript" and operation == "triad":
                parser.add_argument("--clean-revision")
                parser.add_argument("--track-change-final")
                parser.add_argument("--response")
                parser.add_argument("--stage", choices=["working-draft", "final"], default="working-draft")
            if resource == "manuscript" and operation == "scoped-pass":
                parser.add_argument("--manuscript")
                parser.add_argument("--target")
                parser.add_argument("--target-blocks", nargs="*")
                parser.add_argument("--frozen-blocks", nargs="*")
                parser.add_argument("--mode", choices=["plan", "draft", "revise", "proofread", "review"], default="revise")
                parser.add_argument("--verification-mode", choices=["auto", "strict_preservation", "curated_salience"], default="auto")
                parser.add_argument("--task")
                parser.add_argument("--companion", nargs="*")
                parser.add_argument("--ledger")
                parser.add_argument("--max-tokens", type=int, default=4500)
                parser.add_argument("--outbound-guard", action="store_true")
                parser.add_argument("--verify-reply")
                parser.add_argument("--pass-dir")
            if resource == "manuscript" and operation == "check":
                parser.add_argument("--manuscript")
                parser.add_argument("--stage", choices=["draft", "revision", "submission"], default="draft")
                parser.add_argument("--companion", nargs="*")
                parser.add_argument("--response")
                parser.add_argument("--tracked")
                parser.add_argument("--bib")
                parser.add_argument("--highlights")
                parser.add_argument("--abstract")
            if resource == "manuscript" and operation == "apply-pass":
                parser.add_argument("--pass-dir", required=True)
                parser.add_argument("--manuscript")
                parser.add_argument("--output")
                parser.add_argument("--in-place", action="store_true")
                parser.add_argument("--force", action="store_true")
                parser.add_argument("--docx-mode", choices=["track-changes", "clean-replace"], default="track-changes")
                parser.add_argument("--author")
                parser.add_argument("--allow-flatten", action="store_true")
                parser.add_argument("--dry-run", action="store_true")
            if resource == "manuscript" and operation == "figure-style":
                parser.add_argument("--paths", nargs="*")
                parser.add_argument("--min-width", type=int, default=900)
            if resource == "workspace" and operation == "cleanup":
                mode = parser.add_mutually_exclusive_group()
                mode.add_argument("--dry-run", action="store_true", help="Inspect safe reclaimable accumulation without deleting (default)")
                mode.add_argument("--apply", action="store_true", help="Apply safe workspace hygiene cleanup")
                parser.add_argument("--categories", nargs="*", default=None, help="Optional subset of hygiene categories")

    existing_source = getattr(subparsers, "_name_parser_map", {}).get("source")
    if existing_source is not None:
        source_children = next(
            (action for action in existing_source._actions if isinstance(action, argparse._SubParsersAction)),
            None,
        )
    else:
        source_parent = subparsers.add_parser("source", help="Research workspace source batch operations")
        source_children = source_parent.add_subparsers(dest="workspace_operation", required=True)
    if source_children is not None:
        for operation in ("curate-batch", "screen-batch"):
            parser = source_children.add_parser(operation)
            parser.add_argument("--root", required=True, help="Explicit local research workspace directory")
            parser.add_argument("--project", required=True)
            parser.add_argument("--file", required=True, help="JSON file with 1..50 items (array or {items, expected_revision})")
            parser.add_argument("--expected-revision", default=None, help="Optional project revision digest")
            parser.add_argument("--json", action="store_true")


def dispatch_workspace(args) -> int:
    resource = args.command
    operation = getattr(args, "workspace_operation", None) or getattr(args, "source_command", None)
    if resource == "task" and operation == "audit-batch":
        from .batch_audit import run

        return run(args)
    record_route = resource == "project" and operation == "record"
    source_preview = record_route and getattr(args, "dry_run", False)
    source_apply = record_route and getattr(args, "apply", False)
    batch = getattr(args, "batch", False)
    existing_records = getattr(args, "existing_records", None)
    values = {key: value for key, value in vars(args).items() if key in {
        "artifact_id", "id", "title", "archetype", "goal", "path", "role", "kind", "query", "limit",
        "operation", "mode", "instructions", "task_id", "task_ids", "action_id", "outcome", "actor",
        "rationale", "candidate", "source_record_id", "resolution", "manuscript", "target", "task",
        "companion", "max_tokens", "before", "after", "reply_json", "source", "spine",
    } and value is not None}
    proof = None
    try:
        if resource == "manuscript":
            from .writing import ensure_writing_adapter_env

            ensure_writing_adapter_env()
        if batch and not (source_preview or source_apply):
            raise WorkspaceError("Batch requires an explicit dry-run or apply mode")
        if source_apply and (not batch or getattr(args, "kind", None) != "source"):
            raise WorkspaceError("Apply requires project record --kind source --batch")
        if existing_records is not None and not (source_preview and batch):
            raise WorkspaceError("Existing-records is only for batch dry-run; apply reads live selected storage")
        if (source_preview or source_apply) and (not getattr(args, "project", None) or not getattr(args, "data", None)):
            raise WorkspaceError("Source preview requires a declared project and JSON data")
        if getattr(args, "project", None):
            values["project_id"] = args.project
        if getattr(args, "selections", None):
            from .native_summary import parse
            values["selections"] = parse(args.selections)
        if getattr(args, "source_selection", None):
            values["source_selection"] = json.loads(args.source_selection)
        if getattr(args, "selected_source_ids", None):
            raw_sids = args.selected_source_ids.strip()
            values["selected_source_ids"] = (
                json.loads(raw_sids)
                if raw_sids.startswith("[")
                else [part.strip() for part in raw_sids.split(",") if part.strip()]
            )
        if getattr(args, "contribution_type", None) is not None:
            values["contribution_type"] = args.contribution_type
        if getattr(args, "paper_dir_scope", None) is not None:
            values["paper_dir_scope"] = args.paper_dir_scope
        if resource == "project" and operation == "paper-authority":
            values["paper_dir_scope"] = args.scope
        if getattr(args, "include_restricted_sources", False):
            values["include_restricted_sources"] = True
        if getattr(args, "data", None):
            if source_preview or source_apply:
                from .source_handoff import parse_preview_data, parse_preview_array
                values["data"] = parse_preview_array(args.data) if batch else parse_preview_data(args.data)
            else:
                values["data"] = json.loads(args.data)
        if getattr(args, "skill", None) is not None:
            values["skill"] = args.skill
        if resource == "task" and operation == "import" and getattr(args, "file", None):
            raw = Path(args.file).read_text(encoding="utf-8")
            if len(raw) > 2_100_000:
                raise WorkspaceError("Result file is too large")
            imported = json.loads(raw)
            if not isinstance(imported, dict) or set(imported) - {"prose", "status", "artifacts", "input_hash", "draft_response"}:
                raise WorkspaceError("Result must contain only prose, status, artifacts, input_hash and profile draft_response")
            values.update(imported)
        if resource == "manuscript" and operation == "audit":
            values["operation"] = args.check
            if getattr(args, "before", None) is not None:
                values["before"] = args.before
            if getattr(args, "prose_diff", False):
                values["prose_diff"] = True
            if getattr(args, "docx_mode", None) is not None:
                values["docx_mode"] = args.docx_mode
        if resource == "manuscript" and operation == "ledger":
            values["action"] = args.action
            for key in ("record_rule", "rule_id", "rule_kind", "rule_severity", "scope_roles", "supersedes"):
                val = getattr(args, key, None)
                if val is not None:
                    values[key] = val
            if getattr(args, "extended_outline", False):
                values["extended_outline"] = True
            if getattr(args, "force", False):
                values["force"] = True
        if resource == "manuscript" and operation == "triad":
            values["stage"] = args.stage
            for key in ("clean_revision", "track_change_final", "response"):
                val = getattr(args, key, None)
                if val is not None:
                    values[key] = val
        if resource == "manuscript" and operation == "scoped-pass":
            values["verification_mode"] = args.verification_mode
            for key in ("target_blocks", "frozen_blocks", "ledger", "verify_reply", "pass_dir"):
                val = getattr(args, key, None)
                if val is not None:
                    values[key] = val
            if getattr(args, "outbound_guard", False):
                values["outbound_guard"] = True
        if resource == "manuscript" and operation == "check":
            values["stage"] = args.stage
            for key in ("response", "tracked", "bib", "highlights", "abstract"):
                val = getattr(args, key, None)
                if val is not None:
                    values[key] = val
        if resource == "manuscript" and operation == "apply-pass":
            values["pass_dir"] = args.pass_dir
            values["docx_mode"] = args.docx_mode
            for key in ("output", "author"):
                val = getattr(args, key, None)
                if val is not None:
                    values[key] = val
            for bool_key in ("in_place", "force", "allow_flatten", "dry_run"):
                if getattr(args, bool_key, False):
                    values[bool_key] = True
        if resource == "manuscript" and operation == "figure-style":
            values["min_width"] = args.min_width
            if getattr(args, "paths", None) is not None:
                values["paths"] = args.paths
        if resource == "project" and operation == "submission-waiver":
            if not sys.stdin.isatty() or not sys.stderr.isatty():
                raise WorkspaceError("Submission waivers require an interactive terminal; no --yes or agent proof is accepted", "human_required")
            from .readiness import assess_submission_readiness
            readiness = assess_submission_readiness(WorkspaceService(args.root).workspace, args.project)
            print(
                f"Confirm submission waiver action={args.action} check={args.check_id} snapshot={readiness['snapshot_fingerprint']}",
                file=sys.stderr,
            )
            print("Type the complete check ID to confirm:", file=sys.stderr)
            if input().strip() != args.check_id:
                raise WorkspaceError("Submission waiver not confirmed", "human_required")
            proof = _LOCAL_HUMAN
            values["action"] = args.action
            values["check_id"] = args.check_id
            for key in ("actor", "rationale"):
                val = getattr(args, key, None)
                if val is not None:
                    values[key] = val
            if args.action == "record":
                fp = getattr(args, "snapshot_fingerprint", None)
                values["snapshot_fingerprint"] = fp if fp is not None else readiness["snapshot_fingerprint"]
        if operation == "decide":
            if not sys.stdin.isatty() or not sys.stderr.isatty():
                raise WorkspaceError("Human decisions require an interactive terminal; no --yes or agent proof is accepted", "human_required")
            if resource == "action":
                from .actions import ActionService
                task = ActionService(WorkspaceService(args.root).workspace).get(args.action_id)
            else:
                task = WorkspaceService(args.root).tasks.get(args.task_id)
            action_hash = task["action_hash"]
            print(f"Review {resource} {task['id']}, outcome {args.outcome}, exact candidate {action_hash}", file=sys.stderr)
            print("Type the complete candidate hash to confirm:", file=sys.stderr)
            if input().strip() != action_hash:
                raise WorkspaceError("Decision not confirmed; task remains pending", "human_required")
            values["action_hash"] = action_hash
            proof = _LOCAL_HUMAN
        if resource == "project" and operation == "native-summary-compose":
            from .native_summary_handoff import preview
            result = preview(args.root, args.project, source_record_id=args.source_record_id,
                             context_path=args.context_path, sections_path=args.sections_path)
        elif source_preview:
            from .source_handoff import parse_preview_snapshot, preview_source_batch, preview_source_handoff
            if batch:
                snapshot = parse_preview_snapshot(existing_records) if existing_records is not None else None
                result = preview_source_batch(values.pop("project_id"), existing_records=snapshot, **values)
            else:
                result = preview_source_handoff(values.pop("project_id"), **values)
        elif source_apply:
            result = call_workspace(args.root, "project", "record-batch", values, proof=proof)
        elif resource == "project" and operation == "dependencies":
            dep_action = getattr(args, "action", "list")
            if dep_action == "list":
                result = call_workspace(args.root, "project", "dependencies-list", values, proof=proof)
            elif dep_action == "remove":
                if getattr(args, "dependency_id", None):
                    values["dependency_id"] = args.dependency_id
                result = call_workspace(args.root, "project", "dependencies-remove", values, proof=proof)
            else:
                for key in ("upstream_kind", "upstream_id", "downstream_kind", "downstream_id", "relation", "note"):
                    val = getattr(args, key, None)
                    if val is not None:
                        values[key] = val
                result = call_workspace(args.root, "project", "dependencies-add", values, proof=proof)
        elif resource == "project" and operation == "bootstrap":
            topic = getattr(args, "topic", None)
            limit = getattr(args, "limit", 8)
            if not isinstance(topic, str) or not topic.strip() or len(topic.strip()) > 500:
                raise WorkspaceError("Bootstrap topic query must be 1 to 500 characters", "invalid_request")
            if type(limit) is not int or not (1 <= limit <= 15):
                raise WorkspaceError("Bootstrap limit must be an integer between 1 and 15", "invalid_request")
            if getattr(args, "dry_run", False):
                from .core import Workspace
                Workspace(args.root).project(args.project)
                result = {
                    "ok": True,
                    "dry_run": True,
                    "project_id": args.project,
                    "query": " ".join(topic.strip().split()),
                    "limit": limit,
                    "providers": ["openalex", "crossref"],
                }
            else:
                result = call_workspace(
                    args.root,
                    "project",
                    "bootstrap",
                    {"project_id": args.project, "query": topic, "limit": limit},
                    proof=proof,
                )
        elif resource == "source" and operation in {"curate-batch", "screen-batch"}:
            batch_path = Path(args.file)
            if batch_path.stat().st_size > MAX_BATCH_BYTES:
                raise WorkspaceError("Batch file is too large", "invalid_request")
            raw = batch_path.read_text(encoding="utf-8")
            if len(raw.encode("utf-8")) > MAX_BATCH_BYTES:
                raise WorkspaceError("Batch file is too large", "invalid_request")
            loaded = json.loads(raw)
            expected_rev = getattr(args, "expected_revision", None)
            if isinstance(loaded, list):
                batch_items = loaded
            elif isinstance(loaded, dict):
                extra = set(loaded) - {"items", "expected_revision"}
                if extra:
                    raise WorkspaceError(f"Unsupported batch JSON field(s): {', '.join(sorted(extra))}", "invalid_request")
                batch_items = loaded.get("items")
                if expected_rev is None:
                    expected_rev = loaded.get("expected_revision")
            else:
                raise WorkspaceError("Batch file must be a JSON array or object with 'items'", "invalid_request")
            if not isinstance(batch_items, list) or not (1 <= len(batch_items) <= 50):
                raise WorkspaceError("items must be a list of 1 to 50 records", "invalid_request")
            batch_payload = {"project_id": args.project, "items": batch_items}
            if expected_rev is not None:
                batch_payload["expected_revision"] = expected_rev
            result = call_workspace(args.root, "project", operation, batch_payload, proof=proof)
        elif resource == "workspace" and operation == "cleanup":
            payload: dict[str, object] = {"dry_run": not getattr(args, "apply", False)}
            if getattr(args, "categories", None) is not None:
                payload["categories"] = list(args.categories)
            result = call_workspace(args.root, "workspace", "hygiene-cleanup", payload, proof=proof)
        elif resource == "project" and operation == "direction-review":
            result = call_workspace(args.root, "project", "direction-review-check", values, proof=proof)
        elif resource == "project" and operation == "research-plan":
            result = call_workspace(args.root, "project", "research-plan-check", values, proof=proof)
        else:
            result = call_workspace(args.root, resource, operation, values, proof=proof)
    except (ValueError, OSError, EOFError, KeyError, TypeError) as exc:
        result = {"ok": False, "error": str(exc), "code": getattr(exc, "code", "invalid_request")}
    if operation == "native-summary-compose" and result.get("ok") and not args.json:
        # Compact import-ready JSON: pretty printing could exceed the import
        # byte limit even though the composed envelope passed its exact budget.
        from .core import encoded
        print(encoded(result["envelope"]))
    elif operation == "native-summary-export" and result.get("ok") and not args.json:
        print(result["markdown"], end="")
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1
