"""One transport-neutral API for the researcher workspace."""

from __future__ import annotations

import json
import secrets
from pathlib import Path
import uuid
import sqlite3

from .core import Workspace, WorkspaceError, digest, encoded, now
from .analytics import (
    compute_project_blind_spots,
    compute_project_flow_summary,
    export_project_citations,
)
from .tasks import TaskService


PROTECTION_SCOPE = (
    "Workspace tasks are proposal-only and retain inputs, results and human decisions. "
    "Codex produces no-tool prose; original documents remain in your editor. "
    "Legacy dashboard/MCP direct-write tools are outside this workspace approval boundary. "
    "Local approval is an operator-session assertion, not identity authentication on a shared computer."
)


class WorkspaceService:
    def __init__(self, root):
        self.workspace = Workspace(root)
        self.tasks = TaskService(self.workspace)
        self._paper_preview_key = secrets.token_bytes(32)
        # WorkspaceServer reuses this service for its lifetime, including across request threads.
        self._paper_preview: dict[str, tuple] = {}

    def _text_intake(self):
        from .text_intake import TextIntake
        return TextIntake(self.workspace)

    def _text_intake_capability(self):
        from .text_intake import capability
        return capability(self.workspace)

    def capabilities(self, *, human: bool = False) -> dict:
        from .executor import codex_capability
        from .writing import writing_capability
        from research_hub.setup_snapshot import read_setup_snapshot
        namespace = self.workspace.preparation_namespace()
        return {"ok": True, "workspace_root": str(self.workspace.root), "projects": self.workspace.list_projects(),
                "capabilities": {"codex": codex_capability(), "writing": writing_capability(),
                    "text_intake": self._text_intake_capability(),
                    **({"prepare_reconciliation": {"version": 1, "workspace_instance_id": namespace}} if namespace else {}),
                    "approval": {"status": "available" if human else "unavailable", "message": "Local operator review session enabled" if human else "Use an interactive terminal: research-hub task decide <task-id> --root <workspace> --outcome accept --actor <name> --rationale <reason>"}},
                "setup_snapshot": read_setup_snapshot(self.workspace.root),
                "protection_scope": PROTECTION_SCOPE}

    def preview_text(self, project_id: str, *, artifact_id: str) -> dict:
        from .research_draft import read_selected_text
        try:
            preview = read_selected_text(self.workspace, project_id, artifact_id)
        except WorkspaceError:
            raise
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise WorkspaceError("Selected source preview is unavailable", "source_unavailable") from exc
        return {"ok": True, "preview": preview}

    @staticmethod
    def _serialize_task(task: dict) -> dict:
        req = task.get("request")
        if isinstance(req, dict) and "input_hash" not in task:
            return {**task, "input_hash": digest(req)}
        return task

    def search(self, project_id, *, query: str, limit: int = 10) -> dict:
        self.workspace.project(project_id)
        if not isinstance(query, str) or not query.strip() or len(query) > 2000 or type(limit) is not int or not 1 <= limit <= 25:
            raise WorkspaceError("Search requires a query and limit between 1 and 25")
        from research_hub.search.crossref import CrossrefBackend
        import requests
        warnings = []
        class ObservedCrossref(CrossrefBackend):
            def _request(self, *args, **kwargs):
                response = super()._request(*args, **kwargs)
                if response is None:
                    warnings.append("Crossref unavailable; no successful search is claimed.")
                elif response.status_code != 200:
                    warnings.append(f"Crossref returned HTTP {response.status_code}; results may be unavailable.")
                else:
                    try:
                        response.json()
                    except ValueError:
                        warnings.append("Crossref returned invalid metadata JSON.")
                return response
        try:
            papers = ObservedCrossref(timeout=15).search(query, limit=limit)
            results = []
            for index, p in enumerate(papers):
                if not p:
                    continue
                raw_abstract = getattr(p, "abstract", "") or ""
                abstract = raw_abstract.strip() if isinstance(raw_abstract, str) else ""
                raw_venue = getattr(p, "venue", None)
                if not isinstance(raw_venue, str) or not raw_venue.strip():
                    raw_venue = getattr(p, "journal", "") or ""
                venue = raw_venue.strip() if isinstance(raw_venue, str) else ""
                raw_authors = getattr(p, "authors", None) or []
                authors = [a.strip() for a in raw_authors if isinstance(a, str) and a.strip()] if isinstance(raw_authors, (list, tuple)) else []
                raw_year = getattr(p, "year", None)
                year = raw_year if type(raw_year) is int else None
                results.append(
                    {
                        "source_id": p.doi or str(index),
                        "title": p.title,
                        "locator": "https://doi.org/" + p.doi if p.doi else p.url,
                        "doi": p.doi,
                        "authors": authors,
                        "year": year,
                        "venue": venue,
                        "journal": venue,
                        "abstract": abstract,
                        "reading_scope": "abstract-only" if abstract else "metadata-only",
                        "identity_status": "unverified",
                    }
                )
        except (requests.RequestException, ValueError, TypeError, AttributeError) as exc:
            warnings.append(f"Search failed: {type(exc).__name__}")
            results = []
        record = {"query": query, "provider": "crossref", "limit": limit, "retrieved_at": now(),
                  "status": "degraded" if warnings else "completed", "results": results, "warnings": warnings}
        with self.workspace.db(write=True) as db:
            db.execute("INSERT INTO records VALUES (?,?,?,?)", (uuid.uuid4().hex, project_id, "search", encoded(record)))
        return {"ok": not warnings, "results": results, "warnings": warnings,
                **({"error": "Search provider is degraded", "code": "provider_unavailable"} if warnings else {})}

    def lookup_doi(self, project_id: str, *, doi: str) -> dict:
        """Read-only DOI metadata lookup via Crossref with OpenAlex fallback; writes zero DB records."""
        self.workspace.project(project_id)
        if not isinstance(doi, str) or not doi.strip() or len(doi) > 500:
            raise WorkspaceError("Valid DOI string is required", "invalid_request")
        from research_hub.utils.doi import normalize_doi

        norm_doi = normalize_doi(doi)
        if not norm_doi.startswith("10.") or "/" not in norm_doi:
            raise WorkspaceError("DOI must start with '10.' and contain '/'", "invalid_request")

        from research_hub.search.crossref import CrossrefBackend
        from research_hub.search.openalex import OpenAlexBackend
        import requests

        warnings: list[str] = []
        provider_failed = False
        paper = None
        provider_used = ""

        class ObservedCrossref(CrossrefBackend):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.last_response = None
                self.parse_failed = False

            def _request(self, *args, **kwargs):
                response = super()._request(*args, **kwargs)
                self.last_response = response
                if response is None:
                    warnings.append("Crossref DOI lookup unavailable.")
                elif response.status_code not in (200, 404):
                    warnings.append(f"Crossref returned HTTP {response.status_code}.")
                return response

            def _parse_work(self, work):
                try:
                    return super()._parse_work(work)
                except Exception as exc:
                    self.parse_failed = True
                    warnings.append(f"Crossref returned malformed metadata: {type(exc).__name__}")
                    raise

        class ObservedOpenAlex(OpenAlexBackend):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.last_response = None
                self.parse_failed = False

            def _request(self, *args, **kwargs):
                response = super()._request(*args, **kwargs)
                self.last_response = response
                if response is None:
                    warnings.append("OpenAlex DOI lookup unavailable.")
                elif response.status_code not in (200, 404):
                    warnings.append(f"OpenAlex returned HTTP {response.status_code}.")
                return response

            def _parse_work(self, work):
                try:
                    return super()._parse_work(work)
                except Exception as exc:
                    self.parse_failed = True
                    warnings.append(f"OpenAlex returned malformed metadata: {type(exc).__name__}")
                    raise

        def _check_http_200_degraded(backend, label: str, *, require_message: bool) -> bool:
            if backend.parse_failed:
                return True
            resp = backend.last_response
            if resp is None or resp.status_code != 200:
                return False
            try:
                payload = resp.json()
            except (ValueError, TypeError, AttributeError) as exc:
                warnings.append(f"{label} returned invalid JSON: {type(exc).__name__}")
                return True
            if not isinstance(payload, dict) or (require_message and not isinstance(payload.get("message"), dict)):
                warnings.append(f"{label} returned unexpected JSON payload shape.")
                return True
            return False

        cr_failed = False
        cr_backend = ObservedCrossref(delay_seconds=0.0, timeout=15)
        try:
            cr_warnings_before = len(warnings)
            paper = cr_backend.get_paper(norm_doi)
            if paper is not None:
                provider_used = "crossref"
            elif len(warnings) > cr_warnings_before or _check_http_200_degraded(
                cr_backend, "Crossref", require_message=True
            ):
                cr_failed = True
        except (requests.RequestException, ValueError, TypeError, AttributeError) as exc:
            cr_failed = True
            warnings.append(f"Crossref lookup failed: {type(exc).__name__}")

        oa_failed = False
        if paper is None:
            oa_backend = ObservedOpenAlex(delay_seconds=0.0, timeout=15)
            try:
                oa_warnings_before = len(warnings)
                paper = oa_backend.get_paper(norm_doi)
                if paper is not None:
                    provider_used = "openalex"
                elif len(warnings) > oa_warnings_before or _check_http_200_degraded(
                    oa_backend, "OpenAlex", require_message=False
                ):
                    oa_failed = True
            except (requests.RequestException, ValueError, TypeError, AttributeError) as exc:
                oa_failed = True
                warnings.append(f"OpenAlex lookup failed: {type(exc).__name__}")

        provider_failed = (paper is None) and (cr_failed or oa_failed)
        if paper is None:
            if provider_failed:
                return {
                    "ok": False,
                    "found": False,
                    "doi": norm_doi,
                    "provider": None,
                    "result": None,
                    "results": [],
                    "warnings": warnings,
                    "error": "DOI lookup provider is degraded",
                    "code": "provider_unavailable",
                }
            return {
                "ok": True,
                "found": False,
                "doi": norm_doi,
                "provider": None,
                "result": None,
                "results": [],
                "warnings": warnings,
            }

        raw_abstract = getattr(paper, "abstract", "") or ""
        abstract = raw_abstract.strip() if isinstance(raw_abstract, str) else ""
        raw_venue = getattr(paper, "venue", None)
        if not isinstance(raw_venue, str) or not raw_venue.strip():
            raw_venue = getattr(paper, "journal", "") or ""
        venue = raw_venue.strip() if isinstance(raw_venue, str) else ""
        raw_authors = getattr(paper, "authors", None) or []
        authors = (
            [a.strip() for a in raw_authors if isinstance(a, str) and a.strip()]
            if isinstance(raw_authors, (list, tuple))
            else []
        )
        raw_year = getattr(paper, "year", None)
        year = raw_year if type(raw_year) is int else None
        # Preserve the legacy prefill, but never let an echoed request count
        # as independent DOI evidence in a saved-record comparison.
        provider_doi = normalize_doi(getattr(paper, "doi", "") or "") or None
        out_doi = provider_doi or norm_doi
        formatted = {
            "source_id": out_doi,
            "title": getattr(paper, "title", "") or "",
            "locator": f"https://doi.org/{out_doi}",
            "doi": out_doi,
            "provider_doi": provider_doi,
            "authors": authors,
            "year": year,
            "venue": venue,
            "journal": venue,
            "abstract": abstract,
            "reading_scope": "abstract-only" if abstract else "metadata-only",
            "identity_status": "unverified",
            "provider": provider_used,
        }
        return {
            "ok": True,
            "found": True,
            "doi": out_doi,
            "provider": provider_used,
            "result": formatted,
            "results": [formatted],
            "warnings": warnings,
        }

    def dispatch(self, resource: str, operation: str, data: dict | None = None, *, proof=None, background=False) -> dict:
        """Explicit operations only. No dynamic command/function names from clients."""
        values = dict(data or {})
        if resource == "project":
            if operation == "demo":
                if values:
                    raise WorkspaceError("Demo takes only an explicit empty workspace root")
                from .demo import create_demo
                return create_demo(self.workspace.root)
            if operation == "list":
                return {"ok": True, "projects": self.workspace.list_projects()}
            if operation == "create":
                return {"ok": True, "project": self.workspace.create_project(**values)}
            project_id = values.pop("project_id")
            if operation in {"discovery-check", "discovery-save", "discovery-replay", "discovery-view"}:
                from .discovery import check_profile, save_profile, replay_profile, view_profile
                if operation == "discovery-check":
                    report = check_profile(self.workspace, project_id, **values)
                    return {"ok": report["binding"] == "current", "report": report}
                if operation == "discovery-save":
                    return save_profile(self.workspace, project_id, **values)
                if operation == "discovery-view":
                    return view_profile(self.workspace, project_id, **values)
                return replay_profile(self.workspace, project_id, **values)
            if operation == "web-paper-memory":
                from .paper_view import paper_memory_view
                return paper_memory_view(self.workspace, project_id, cache=self._paper_preview)
            if operation == "web-paper-import-check":
                from .paper_import import check_paper_import
                if values:
                    raise WorkspaceError("Import checks only accept the selected project.")
                return check_paper_import(self.workspace, project_id)
            if operation in {"paper-import-preview", "paper-import-apply"}:
                from .paper_import import import_paper
                return import_paper(self.workspace, project_id, values,
                                    apply=operation == "paper-import-apply", key=self._paper_preview_key)
            if operation == "web-show":
                return self.workspace.snapshot(project_id, include_claim_reviews=True)
            if operation == "claim-review":
                from .claim_reviews import save_review
                return save_review(self.workspace, project_id, values, proof=proof)
            if operation == "show":
                return self.workspace.snapshot(project_id)
            if operation == "blind-spots":
                return compute_project_blind_spots(self.workspace, project_id)
            if operation == "flow-summary":
                return compute_project_flow_summary(self.workspace, project_id)
            if operation == "citations-export":
                allowed = {"format", "source_ids", "only_included"}
                unknown = set(values) - allowed
                if unknown:
                    raise WorkspaceError(
                        f"Unsupported citations-export option(s): {', '.join(sorted(unknown))}",
                        "invalid_request",
                    )
                raw_only_included = values.get("only_included", False)
                if not isinstance(raw_only_included, bool):
                    raise WorkspaceError("only_included must be a boolean", "invalid_request")
                return export_project_citations(
                    self.workspace,
                    project_id,
                    fmt=values.get("format", "bibtex"),
                    source_ids=values.get("source_ids"),
                    only_included=raw_only_included,
                )
            if operation == "curate-source":
                expected_rev = values.pop("expected_revision", None)
                res = self.workspace.add_records_batch(
                    project_id,
                    kind="source_curation",
                    items=[values],
                    expected_revision=expected_rev,
                )
                return {"ok": True, "record": res["records"][0], "revision": res["revision"]}
            if operation in {"curate-batch", "screen-batch"}:
                allowed = {"items", "expected_revision"}
                unknown = set(values) - allowed
                if unknown:
                    raise WorkspaceError(
                        f"Unsupported batch option(s): {', '.join(sorted(unknown))}",
                        "invalid_request",
                    )
                kind = "source_curation" if operation == "curate-batch" else "screening"
                return self.workspace.add_records_batch(
                    project_id,
                    kind=kind,
                    items=values.get("items"),
                    expected_revision=values.get("expected_revision"),
                )
            if operation == "paper-authority":
                from .core import resolve_project_paper_authority
                if "scope" in values and "paper_dir_scope" not in values:
                    values["paper_dir_scope"] = values.pop("scope")
                project = self.workspace.configure_project(project_id, **values)
                authority = resolve_project_paper_authority(
                    self.workspace.root,
                    project_id,
                    project_meta=project,
                    multi_project=len(self.workspace.list_projects()) > 1,
                )
                return {"ok": True, "project": project, "paper_authority": authority}
            if operation == "decision-preview":
                from .core import build_decision_preview
                return {"ok": True, "preview": build_decision_preview(self.workspace, project_id)}
            if operation == "gates":
                from .stage_gates import assess_project_gates
                policy = values.get("policy")
                gates = assess_project_gates(self.workspace, project_id, policy=policy)
                return {"ok": True, **gates}
            if operation == "dependencies-list":
                return {
                    "ok": True,
                    "project_id": project_id,
                    "dependencies": self.workspace.list_dependencies(project_id),
                    "stale_impact": self.workspace.compute_stale_impact(project_id),
                }
            if operation == "dependencies-add":
                allowed = {"upstream_kind", "upstream_id", "downstream_kind", "downstream_id", "relation", "note"}
                unknown = set(values) - allowed
                if unknown:
                    raise WorkspaceError(f"Unsupported dependency field(s): {', '.join(sorted(unknown))}", "invalid_request")
                required = ("upstream_kind", "upstream_id", "downstream_kind", "downstream_id")
                if any(not isinstance(values.get(k), str) or not values[k].strip() for k in required):
                    raise WorkspaceError(
                        "upstream_kind, upstream_id, downstream_kind, and downstream_id are required strings",
                        "invalid_request",
                    )
                dep = self.workspace.add_dependency(
                    project_id,
                    upstream_kind=values["upstream_kind"],
                    upstream_id=values["upstream_id"],
                    downstream_kind=values["downstream_kind"],
                    downstream_id=values["downstream_id"],
                    relation=values.get("relation", "derived_from"),
                    note=values.get("note", ""),
                )
                return {
                    "ok": True,
                    "dependency": dep,
                    "dependencies": self.workspace.list_dependencies(project_id),
                    "stale_impact": self.workspace.compute_stale_impact(project_id),
                }
            if operation == "dependencies-remove":
                dep_id = values.get("dependency_id")
                if not isinstance(dep_id, str) or not dep_id.strip():
                    raise WorkspaceError("dependency_id is required", "invalid_request")
                res = self.workspace.remove_dependency(project_id, dep_id.strip())
                return {
                    **res,
                    "dependencies": self.workspace.list_dependencies(project_id),
                    "stale_impact": self.workspace.compute_stale_impact(project_id),
                }
            if operation == "dependencies-relink":
                dep_id = values.get("dependency_id")
                if not isinstance(dep_id, str) or not dep_id.strip():
                    raise WorkspaceError("dependency_id is required", "invalid_request")
                res = self.workspace.relink_dependency(project_id, dep_id.strip())
                return {
                    **res,
                    "dependencies": self.workspace.list_dependencies(project_id),
                    "stale_impact": self.workspace.compute_stale_impact(project_id),
                }
            if operation == "stale-impact":
                return {"ok": True, "project_id": project_id, **self.workspace.compute_stale_impact(project_id)}
            if operation == "direction-review-check":
                from research_hub.direction_review import DirectionReviewError, check_five_axis_review, validate_five_axis_review
                from .core import safe_path
                try:
                    if "review" in values:
                        valid_ids = {str(r["id"]) for r in self.workspace.records(project_id) if r.get("kind") == "source"}
                        result = validate_five_axis_review(values["review"], valid_evidence_ids=valid_ids if values.get("bind_project_sources") else None)
                    else:
                        rel = values.get("path")
                        if rel is not None and not isinstance(rel, str):
                            raise WorkspaceError("path must be a relative string", "invalid_request")
                        target = safe_path(self.workspace.root, rel, exists=True) if rel else safe_path(
                            self.workspace.root, self.workspace.project_dir(project_id) / "direction_review.json", exists=True
                        )
                        result = check_five_axis_review(target)
                except DirectionReviewError as exc:
                    raise WorkspaceError(f"Direction review invalid: {exc.code}", "invalid_request") from exc
                return {"ok": True, "project_id": project_id, "review": result}
            if operation == "research-plan-check":
                from research_hub.design_brief import check_structured_research_plan, validate_structured_research_plan
                from .core import safe_path
                if "plan" in values:
                    plan_result = validate_structured_research_plan(values["plan"])
                else:
                    rel = values.get("path")
                    if rel is not None and not isinstance(rel, str):
                        raise WorkspaceError("path must be a relative string", "invalid_request")
                    target = safe_path(self.workspace.root, rel) if rel else safe_path(
                        self.workspace.root, self.workspace.project_dir(project_id) / "research_plan.json"
                    )
                    plan_result = check_structured_research_plan(target)
                return {"ok": bool(plan_result.get("valid")), "project_id": project_id, "research_plan": plan_result}
            if operation == "submission-readiness":
                from .readiness import assess_submission_readiness
                return assess_submission_readiness(self.workspace, project_id, **values)
            if operation == "submission-waiver":
                from .readiness import record_submission_waiver, remove_submission_waiver
                action = values.pop("action", "record")
                if action == "remove":
                    return remove_submission_waiver(self.workspace, project_id, proof=proof, **values)
                if action == "record":
                    return record_submission_waiver(self.workspace, project_id, proof=proof, **values)
                raise WorkspaceError("Unsupported submission-waiver action; choose record or remove")
            if operation == "run-receipt-save":
                from research_hub.run_provenance import record_run_receipt
                project = self.workspace.project(project_id)
                self.workspace.project_dir(project_id)
                ws_root = getattr(self.workspace, "raw_root", self.workspace.root)
                return record_run_receipt(
                    ws_root,
                    project_id=project_id,
                    default_archetype=project.get("archetype", "empirical"),
                    default_contribution_type=project.get("contribution_type"),
                    **values,
                )
            if operation == "run-receipt-list":
                from research_hub.run_provenance import load_run_receipts, summarize_trial_ledger
                self.workspace.project(project_id)
                self.workspace.project_dir(project_id)
                ws_root = getattr(self.workspace, "raw_root", self.workspace.root)
                return {
                    "ok": True,
                    "project_id": project_id,
                    "trial_summary": summarize_trial_ledger(ws_root, project_id=project_id),
                    "receipts": load_run_receipts(ws_root, project_id=project_id),
                }
            if operation == "preview_text":
                return self.preview_text(project_id, **values)
            if operation in {"native-summary-context", "native-summary-import", "native-summary-read", "native-summary-export"}:
                from .native_summary import NativeSummary
                summaries = NativeSummary(self.workspace)
                handler = {"native-summary-context": summaries.context,
                           "native-summary-import": summaries.import_summary,
                           "native-summary-read": summaries.read,
                           "native-summary-export": summaries.export_markdown}[operation]
                return handler(project_id, **values)
            if operation in {"working-summary-context", "working-summary-save"}:
                from .working_summary import WorkingSummary
                summaries = WorkingSummary(self.workspace)
                return (summaries.context if operation == "working-summary-context" else summaries.save)(project_id, **values)
            if operation in {"source_text", "source_text_lookup"}:
                intake = self._text_intake()
                return (intake.save if operation == "source_text" else intake.lookup)(project_id, **values)
            if operation == "register":
                return {"ok": True, "artifact": self.workspace.register_artifact(project_id, **values)}
            if operation == "record":
                return {"ok": True, "record": self.workspace.add_record(project_id, **values)}
            if operation == "record-batch":
                return self.workspace.save_source_batch(project_id, **values)
            if operation == "search":
                return self.search(project_id, **values)
            if operation == "lookup-doi":
                unknown = set(values) - {"doi"}
                if unknown:
                    raise WorkspaceError(
                        f"Unsupported lookup-doi option(s): {', '.join(sorted(unknown))}",
                        "invalid_request",
                    )
                return self.lookup_doi(project_id, doi=values.get("doi", ""))
            if operation == "bootstrap":
                allowed = {"query", "limit"}
                unknown = set(values) - allowed
                if unknown:
                    raise WorkspaceError(
                        f"Unsupported bootstrap option(s): {', '.join(sorted(unknown))}",
                        "invalid_request",
                    )
                from .bootstrap import bootstrap_project_topic

                return bootstrap_project_topic(self.workspace, project_id, **values)
        elif resource == "task":
            if operation == "create":
                project_id = values.pop("project_id")
                if "prepare_request" in values:
                    res = self.tasks.prepare(project_id, **values)
                    if isinstance(res.get("task"), dict):
                        res = {**res, "task": self._serialize_task(res["task"])}
                    return res
                return {"ok": True, "task": self._serialize_task(self.tasks.create(project_id, **values))}
            if operation == "reconcile_preparation":
                project_id = values.pop("project_id")
                res = self.tasks.reconcile_preparation(project_id, **values)
                if isinstance(res.get("task"), dict):
                    res = {**res, "task": self._serialize_task(res["task"])}
                return res
            if operation == "list":
                return {"ok": True, "tasks": [self._serialize_task(t) for t in self.tasks.list(values["project_id"])]}
            task_id = values.pop("task_id")
            if operation == "show":
                return {"ok": True, "task": self._serialize_task(self.tasks.get(task_id))}
            if operation == "preview":
                return self.tasks.preview_candidates(task_id)
            if operation == "handoff":
                res = self.tasks.handoff(task_id)
                if isinstance(res.get("task"), dict):
                    res = {**res, "task": self._serialize_task(res["task"])}
                return res
            if operation == "run":
                return {"ok": True, "task": self._serialize_task((self.tasks.launch if background else self.tasks.start)(task_id))}
            if operation == "import":
                return {"ok": True, "task": self._serialize_task(self.tasks.import_result(task_id, **values))}
            if operation == "decide":
                return {"ok": True, "task": self._serialize_task(self.tasks.decide(task_id, proof=proof, **values))}
            if operation == "cancel":
                return {"ok": True, "task": self._serialize_task(self.tasks.cancel(task_id))}
            if operation == "recover":
                return {"ok": True, "task": self._serialize_task(self.tasks.recover(task_id))}
        elif resource == "manuscript":
            project_id = values.pop("project_id")
            from .writing import WritingAdapter
            if operation == "bind":
                path = WritingAdapter().bind(self.workspace, project_id)
                return {"ok": True, "path": str(path), "state": json.loads(path.read_text(encoding="utf-8"))}
            if operation == "rebind":
                return WritingAdapter().rebind(self.workspace, project_id)
            if operation == "audit":
                return WritingAdapter().audit(self.workspace, project_id, **values)
            if operation == "envelope":
                return WritingAdapter().build_envelope(self.workspace, project_id, **values)
            if operation == "verify-numbers":
                return WritingAdapter().verify_numbers(self.workspace, project_id, **values)
            if operation == "ledger":
                return WritingAdapter().init_ledger(self.workspace, project_id, **values)
            if operation == "triad":
                return WritingAdapter().audit_revision_triad(self.workspace, project_id, **values)
            if operation == "scoped-pass":
                return WritingAdapter().scoped_pass(self.workspace, project_id, **values)
            if operation == "check":
                return WritingAdapter().manuscript_check(self.workspace, project_id, **values)
            if operation == "apply-pass":
                return WritingAdapter().apply_verified_pass(self.workspace, project_id, **values)
            if operation == "figure-style":
                return WritingAdapter().audit_figure_style(self.workspace, project_id, **values)
            if operation == "state":
                return {"ok": True, "state": self.workspace.snapshot(project_id)["manuscript"]}
            if operation == "impact":
                return manuscript_impact(self.workspace, project_id)
        elif resource == "action":
            from .actions import ActionService
            actions = ActionService(self.workspace)
            if operation == "prepare":
                if "include_restricted_sources" in values and not isinstance(
                    values["include_restricted_sources"], bool
                ):
                    raise WorkspaceError("include_restricted_sources must be a boolean", "invalid_request")
                return {"ok": True, "action": actions.redact_action_for_read(actions.prepare_delivery(**values))}
            action_id = values.pop("action_id")
            if operation == "preview":
                project_id = values.pop("project_id", None)
                if not isinstance(project_id, str) or not project_id.strip():
                    raise WorkspaceError("project_id is required", "invalid_request")
                return actions.preview_delivery(project_id, action_id)
            if operation == "show":
                return {"ok": True, "action": actions.redact_action_for_read(actions.get(action_id))}
            if operation == "decide":
                return {"ok": True, "action": actions.redact_action_for_read(actions.decide(action_id, proof=proof, **values))}
            if operation == "execute":
                return {"ok": True, "action": actions.redact_action_for_read(actions.execute(action_id))}
            if operation == "reconcile":
                return {"ok": True, "action": actions.redact_action_for_read(actions.reconcile(action_id))}
            if operation == "recover":
                return {"ok": True, "action": actions.redact_action_for_read(actions.recover(action_id, **values))}
        elif resource == "workspace":
            from .hygiene import apply_workspace_hygiene, inspect_workspace_hygiene

            if operation == "hygiene-inspect":
                unknown = set(values) - {"categories"}
                if unknown:
                    raise WorkspaceError(
                        f"Unsupported hygiene option(s): {', '.join(sorted(unknown))}",
                        "invalid_request",
                    )
                return inspect_workspace_hygiene(self.workspace, categories=values.get("categories"))
            if operation == "hygiene-cleanup":
                unknown = set(values) - {"dry_run", "categories"}
                if unknown:
                    raise WorkspaceError(
                        f"Unsupported hygiene cleanup option(s): {', '.join(sorted(unknown))}",
                        "invalid_request",
                    )
                raw_dry_run = values.get("dry_run", True)
                if type(raw_dry_run) is not bool:
                    raise WorkspaceError("dry_run must be a boolean", "invalid_request")
                return apply_workspace_hygiene(
                    self.workspace,
                    dry_run=raw_dry_run,
                    categories=values.get("categories"),
                )
        raise WorkspaceError("Unknown workspace operation", "not_found")


def call_workspace(root, resource, operation, data=None, *, proof=None, background=False, _service=None) -> dict:
    try:
        if resource == "project" and operation == "demo":
            if data:
                raise WorkspaceError("Demo takes only an explicit empty workspace root")
            from .demo import create_demo
            return create_demo(root)
        service = _service if _service is not None else WorkspaceService(root)
        return service.dispatch(resource, operation, data, proof=proof, background=background)
    except WorkspaceError as exc:
        return {"ok": False, "error": str(exc), "code": exc.code}
    except sqlite3.Error as exc:
        return {"ok": False, "error": f"Workspace ledger unavailable: {exc}", "code": "ledger_unavailable"}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return {"ok": False, "error": str(exc), "code": "invalid_request"}


def manuscript_impact(workspace, project_id):
    """Conservative review impact, not a claim to understand changed science."""
    items = []
    for artifact in workspace.artifacts(project_id):
        if not artifact["current"]:
            sections = ["Methods", "Results", "Discussion", "Abstract", "Figures", "Tables", "Supplement", "Reviewer response"] if artifact["role"] in {"analysis", "evidence", "figure", "table"} else ["Manuscript", "Abstract", "Supplement", "Reviewer response"]
            from ._source_storage import reference as storage_reference
            items.append({"source": storage_reference(artifact), "affected": sections, "reason": "Registered bytes changed or file is unavailable; human review required"})
    stale_tasks = []
    for task in TaskService(workspace).list(project_id):
        try:
            TaskService(workspace).check_inputs(task)
        except (WorkspaceError, OSError) as exc:
            stale_tasks.append({"task_id": task["id"], "status": task["status"], "reason": str(exc), "acceptance_current": False})
    return {
        "ok": True,
        "impacts": items,
        "stale_tasks": stale_tasks,
        "stale_impact": workspace.compute_stale_impact(project_id),
        "automatic_semantic_sync": False,
    }
