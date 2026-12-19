"""Tier B opt-in submission readiness assessment and explicit human waivers.

Strictly read-only during assessment; never alters ``prepare_delivery()`` or
authorizes publication.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from research_hub.locks import file_lock

from ._source_storage import current_hash, reference as storage_reference
from .core import (
    WorkspaceError,
    atomic_json,
    digest,
    file_hash,
    now,
    resolve_project_paper_authority,
    resolve_reading_scope,
    safe_path,
)
from .tasks import TaskService, _LOCAL_HUMAN
from .writing import check_alignment


_WAIVERS_FILENAME = "submission_waivers.json"


def _discover_bib_files(workspace, project_id: str, artifacts: list[dict]) -> tuple[list[dict], list[str], list[str]]:
    """Return (registered_bib_artifacts, discovered_bib_relpaths, stale_bib_relpaths)."""
    registered_bibs = [a for a in artifacts if str(a.get("path", "")).lower().endswith(".bib")]
    stale_bibs = [storage_reference(a) for a in registered_bibs if not a.get("current")]
    seen: set[str] = {str(a.get("path")) for a in registered_bibs if a.get("path")}
    discovered: list[str] = sorted(seen)

    proj_dir = workspace.project_dir(project_id)
    for base_dir in (workspace.root, proj_dir):
        if not base_dir.is_dir():
            continue
        try:
            candidates = sorted(base_dir.glob("*.bib"), key=lambda p: p.name)
        except OSError:
            continue
        for cand in candidates:
            try:
                resolved = safe_path(workspace.root, cand, exists=True)
            except WorkspaceError:
                continue
            rel = resolved.relative_to(workspace.root).as_posix()
            if rel not in seen:
                seen.add(rel)
                discovered.append(rel)
    return registered_bibs, sorted(discovered), stale_bibs


def _bib_hashes(workspace, bib_relpaths: list[str]) -> dict[str, str | None]:
    hashes: dict[str, str | None] = {}
    for rel in bib_relpaths:
        try:
            resolved = safe_path(workspace.root, rel, exists=True)
            hashes[rel] = file_hash(resolved)
        except (WorkspaceError, OSError):
            hashes[rel] = None
    return hashes


def _collect_sqlite_claim_missing_run_ids(records: list[dict], present_run_ids: set[str]) -> list[str]:
    missing: list[str] = []
    for rec in records:
        if rec.get("kind") != "claim":
            continue
        data = rec.get("data")
        if not isinstance(data, dict):
            continue
        raw_rids = data.get("run_ids")
        if not isinstance(raw_rids, list):
            continue
        for rid in raw_rids:
            if isinstance(rid, str) and rid.strip() and rid.strip() not in present_run_ids:
                missing.append(rid.strip())
    return sorted(set(missing))


def _load_waivers_raw(waivers_path: Path) -> tuple[list[dict[str, Any]], str | None]:
    """Read stored submission waivers without creating or mutating files."""
    if not waivers_path.exists():
        return [], None
    try:
        raw = json.loads(waivers_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return [], f"submission_waivers.json is unreadable or invalid JSON ({type(exc).__name__})"
    if not isinstance(raw, dict) or not isinstance(raw.get("waivers"), list):
        return [], "submission_waivers.json has malformed structure"
    valid_entries: list[dict[str, Any]] = []
    for item in raw["waivers"]:
        if not isinstance(item, dict) or not isinstance(item.get("check_id"), str) or not item["check_id"].strip():
            return [], "submission_waivers.json contains an invalid waiver entry"
        valid_entries.append(dict(item))
    return valid_entries, None


def assess_submission_readiness(workspace, project_id: str) -> dict[str, Any]:
    """Assess Tier B opt-in submission readiness across 5 pillars (strictly read-only)."""
    from research_hub.paper_memory import (
        EMBEDDED_SENTINELS,
        _extract_display_items,
        _load_yaml_doc,
        validate_claims_file,
        validate_figures_file,
    )
    from research_hub.run_provenance import _load_run_receipts_with_digests, verify_run_receipts

    project = workspace.project(project_id)
    proj_dir = workspace.project_dir(project_id)
    artifacts = workspace.artifacts(project_id)
    records = workspace.records(project_id)
    tasks = TaskService(workspace).list(project_id)

    checks: list[dict[str, Any]] = []

    # ------------------------------------------------------------------
    # Pillar 1: manuscript_binding
    # ------------------------------------------------------------------
    state_path = safe_path(workspace.root, proj_dir / "manuscript_state.json")
    state_sha256: str | None = None
    if not state_path.exists():
        checks.append({
            "id": "manuscript.binding",
            "category": "manuscript_binding",
            "title": "Manuscript state binding",
            "status": "block",
            "detail": "manuscript_state.json is not bound for this project; run manuscript bind.",
            "waivable": True,
        })
    else:
        try:
            state_sha256 = file_hash(state_path)
            state_doc = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            checks.append({
                "id": "manuscript.binding",
                "category": "manuscript_binding",
                "title": "Manuscript state binding",
                "status": "block",
                "detail": f"manuscript_state.json is malformed or unreadable ({type(exc).__name__}).",
                "waivable": True,
            })
        else:
            try:
                check_alignment(workspace, project_id, state_doc)
            except (WorkspaceError, TypeError, KeyError, AttributeError) as exc:
                checks.append({
                    "id": "manuscript.binding",
                    "category": "manuscript_binding",
                    "title": "Manuscript state binding",
                    "status": "block",
                    "detail": f"Manuscript alignment is stale or invalid: {exc}",
                    "waivable": True,
                })
            else:
                has_main = any(a.get("role") == "main_manuscript" for a in artifacts)
                if has_main:
                    checks.append({
                        "id": "manuscript.binding",
                        "category": "manuscript_binding",
                        "title": "Manuscript state binding",
                        "status": "pass",
                        "detail": "manuscript_state.json is bound and aligned with active artifacts and questions.",
                        "waivable": True,
                    })
                else:
                    checks.append({
                        "id": "manuscript.binding",
                        "category": "manuscript_binding",
                        "title": "Manuscript state binding",
                        "status": "warn",
                        "detail": "manuscript_state.json is bound, but no main_manuscript artifact is registered.",
                        "waivable": True,
                    })

    stale_artifacts = [storage_reference(a) for a in artifacts if not a.get("current")]
    if not artifacts:
        checks.append({
            "id": "manuscript.inputs_current",
            "category": "manuscript_binding",
            "title": "Registered input artifacts current",
            "status": "warn",
            "detail": "No research or manuscript artifacts are registered yet.",
            "waivable": True,
        })
    elif stale_artifacts:
        checks.append({
            "id": "manuscript.inputs_current",
            "category": "manuscript_binding",
            "title": "Registered input artifacts current",
            "status": "block",
            "detail": f"{len(stale_artifacts)} registered artifact(s) changed or missing: {', '.join(stale_artifacts[:5])}",
            "items": stale_artifacts,
            "waivable": True,
        })
    else:
        checks.append({
            "id": "manuscript.inputs_current",
            "category": "manuscript_binding",
            "title": "Registered input artifacts current",
            "status": "pass",
            "detail": f"All {len(artifacts)} registered artifact(s) match their recorded hashes.",
            "waivable": True,
        })

    # ------------------------------------------------------------------
    # Pillar 2: delivery_candidates
    # ------------------------------------------------------------------
    eligible_current: list[str] = []
    accepted_stale: list[str] = []
    accepted_no_artifacts: list[str] = []
    pending_unaccepted: list[str] = []
    for t in tasks:
        tid = str(t.get("id") or "")
        status = t.get("status")
        res = t.get("result") if isinstance(t.get("result"), dict) else {}
        accepted = status == "completed" and res.get("semantic_acceptance") == "accept"
        freshness = t.get("freshness") if isinstance(t.get("freshness"), dict) else {}
        is_current = freshness.get("status") == "current"
        has_artifacts = bool(res.get("artifacts"))
        if accepted:
            if not is_current:
                accepted_stale.append(tid)
            elif not has_artifacts:
                accepted_no_artifacts.append(tid)
            else:
                eligible_current.append(tid)
        elif status in {"awaiting_human", "pending", "running"}:
            pending_unaccepted.append(tid)

    delivery_metrics = {
        "eligible_current": len(eligible_current),
        "accepted_stale": len(accepted_stale),
        "accepted_no_artifacts": len(accepted_no_artifacts),
        "pending_unaccepted": len(pending_unaccepted),
        "total": len(tasks),
    }
    if not eligible_current:
        if accepted_stale:
            detail = (
                f"0 current delivery-eligible tasks; {len(accepted_stale)} accepted task(s) are stale "
                "and cannot be delivered until re-prepared."
            )
        elif accepted_no_artifacts:
            detail = (
                f"0 delivery-eligible tasks; {len(accepted_no_artifacts)} accepted task(s) lack registered "
                "candidate artifacts."
            )
        else:
            detail = "No human-accepted delivery-eligible task with registered candidate artifacts."
        checks.append({
            "id": "delivery.candidates",
            "category": "delivery_candidates",
            "title": "Accepted delivery candidates",
            "status": "block",
            "detail": detail,
            "metrics": delivery_metrics,
            "waivable": True,
        })
    elif accepted_stale or accepted_no_artifacts or pending_unaccepted:
        parts = [f"{len(eligible_current)} current delivery-eligible task(s)"]
        if accepted_stale:
            parts.append(f"{len(accepted_stale)} stale accepted")
        if accepted_no_artifacts:
            parts.append(f"{len(accepted_no_artifacts)} accepted without artifacts")
        if pending_unaccepted:
            parts.append(f"{len(pending_unaccepted)} pending/awaiting_human")
        checks.append({
            "id": "delivery.candidates",
            "category": "delivery_candidates",
            "title": "Accepted delivery candidates",
            "status": "warn",
            "detail": "; ".join(parts) + ".",
            "metrics": delivery_metrics,
            "waivable": True,
        })
    else:
        checks.append({
            "id": "delivery.candidates",
            "category": "delivery_candidates",
            "title": "Accepted delivery candidates",
            "status": "pass",
            "detail": f"{len(eligible_current)} current human-accepted task(s) ready for delivery.",
            "metrics": delivery_metrics,
            "waivable": True,
        })

    # ------------------------------------------------------------------
    # Pillar 3 & 5 shared run receipt loading
    # ------------------------------------------------------------------
    ws_root = getattr(workspace, "raw_root", workspace.root)
    try:
        run_receipts, receipt_digests = _load_run_receipts_with_digests(ws_root, project_id)
        run_verification = verify_run_receipts(ws_root, project_id=project_id, strict=True)
    except ValueError as exc:
        raise WorkspaceError(str(exc), "unsafe_path") from exc

    present_run_ids = {
        str(r.get("run_id"))
        for r in run_verification.get("receipts", [])
        if isinstance(r, dict) and r.get("run_id") and not r.get("_corrupt")
    }
    sqlite_missing_run_ids = _collect_sqlite_claim_missing_run_ids(records, present_run_ids)

    # ------------------------------------------------------------------
    # Pillar 3: paper_memory
    # ------------------------------------------------------------------
    authority = resolve_project_paper_authority(
        workspace.root,
        project_id,
        project_meta=project,
        multi_project=len(workspace.list_projects()) > 1,
    )
    if authority["status"] == "ambiguous":
        checks.append({
            "id": "paper_memory.validation",
            "category": "paper_memory",
            "title": "Paper memory schema & reciprocity",
            "status": "block",
            "detail": authority["warning"],
            "waivable": True,
        })
    elif authority["status"] == "absent":
        checks.append({
            "id": "paper_memory.validation",
            "category": "paper_memory",
            "title": "Paper memory schema & reciprocity",
            "status": "warn",
            "detail": authority.get("warning") or "No active .paper/ directory (claims.yml / figures.yml) configured.",
            "waivable": True,
        })
    else:
        rel_paper = authority["relative_path"]
        claims_path = safe_path(workspace.root, f"{rel_paper}/claims.yml")
        figures_path = safe_path(workspace.root, f"{rel_paper}/figures.yml")
        pm_errors: list[str] = []
        if claims_path.is_file():
            pm_errors.extend(
                validate_claims_file(
                    claims_path,
                    evidence_root=workspace.root,
                    figures_file=figures_path if figures_path.is_file() else None,
                    strict=True,
                    run_receipts=run_receipts,
                    receipt_digests=receipt_digests,
                )
            )
            claims_doc, read_errors = _load_yaml_doc(claims_path)
            pm_errors.extend(error for error in read_errors if error not in pm_errors)
            try:
                observed = file_hash(safe_path(workspace.root, claims_path, exists=True))
            except (WorkspaceError, OSError):
                observed = None
            if not observed or observed != authority["files"].get("claims.yml"):
                pm_errors.append("claims.yml changed during validation. Refresh and check again.")
                claims_doc = None
            claims_list = claims_doc.get("claims") if isinstance(claims_doc, dict) and isinstance(claims_doc.get("claims"), list) else []
            # Catch rejected claims retaining figure_or_table links or missing run_ids in SQLite claims.
            rejected_with_links = [
                str(c.get("id") or f"claims[{idx}]")
                for idx, c in enumerate(claims_list)
                if isinstance(c, dict) and c.get("status") == "rejected" and c.get("figure_or_table")
            ]
            for cid in rejected_with_links:
                pm_errors.append(
                    f"{claims_path}: rejected claim {cid!r} retains figure_or_table references"
                )
            gap_ids = [
                str(c.get("id") or f"claims[{idx}]")
                for idx, c in enumerate(claims_list)
                if isinstance(c, dict) and c.get("status") == "gap"
            ]
            draft_ids = [
                str(c.get("id") or f"claims[{idx}]")
                for idx, c in enumerate(claims_list)
                if isinstance(c, dict) and c.get("status") == "draft"
            ]
            if gap_ids:
                checks.append({
                    "id": "paper_memory.unresolved_gaps",
                    "category": "paper_memory",
                    "title": "Unresolved claim gaps (status: gap)",
                    "status": "block",
                    "detail": f"{len(gap_ids)} unresolved gap claim(s) (status: gap): {', '.join(gap_ids[:10])}",
                    "items": gap_ids,
                    "waivable": True,
                })
            elif draft_ids:
                checks.append({
                    "id": "paper_memory.unresolved_gaps",
                    "category": "paper_memory",
                    "title": "Unresolved claim gaps (status: gap)",
                    "status": "warn",
                    "detail": f"{len(draft_ids)} draft claim(s) not yet marked supported: {', '.join(draft_ids[:10])}",
                    "items": draft_ids,
                    "waivable": True,
                })
            elif pm_errors:
                checks.append({
                    "id": "paper_memory.unresolved_gaps",
                    "category": "paper_memory",
                    "title": "Unresolved claim gaps (status: gap)",
                    "status": "warn",
                    "detail": "Cannot confirm the absence of gaps until claims.yml passes validation.",
                    "waivable": True,
                })
            else:
                checks.append({
                    "id": "paper_memory.unresolved_gaps",
                    "category": "paper_memory",
                    "title": "Unresolved claim gaps (status: gap)",
                    "status": "pass",
                    "detail": "No unresolved gap or draft claims in .paper/claims.yml.",
                    "waivable": True,
                })
        elif "claims.yml" in authority["files"]:
            pm_errors.append("claims.yml disappeared during validation. Refresh and check again.")
        if figures_path.is_file():
            pm_errors.extend(
                validate_figures_file(
                    figures_path,
                    evidence_root=workspace.root,
                    strict=True,
                )
            )
        if sqlite_missing_run_ids:
            pm_errors.append(
                f"Workspace claim record(s) reference missing run_ids: {', '.join(sqlite_missing_run_ids)}"
            )

        if pm_errors:
            checks.insert(
                len(checks) - (1 if claims_path.is_file() else 0),
                {
                    "id": "paper_memory.validation",
                    "category": "paper_memory",
                    "title": "Paper memory schema & reciprocity",
                    "status": "block",
                    "detail": f"{len(pm_errors)} paper memory validation error(s): {'; '.join(pm_errors[:3])}",
                    "errors": pm_errors,
                    "waivable": True,
                },
            )
        else:
            checks.insert(
                len(checks) - (1 if claims_path.is_file() else 0),
                {
                    "id": "paper_memory.validation",
                    "category": "paper_memory",
                    "title": "Paper memory schema & reciprocity",
                    "status": "pass",
                    "detail": f"Validated {rel_paper} ({', '.join(sorted(authority.get('files') or {}))}) with 0 errors.",
                    "waivable": True,
                },
            )

    if authority["status"] != "active" and sqlite_missing_run_ids:
        checks.append({
            "id": "paper_memory.claim_run_ids",
            "category": "paper_memory",
            "title": "Claim run receipt references",
            "status": "block",
            "detail": f"Workspace claim record(s) reference missing run_ids: {', '.join(sqlite_missing_run_ids)}",
            "items": sqlite_missing_run_ids,
            "waivable": True,
        })

    # ------------------------------------------------------------------
    # Pillar 4: bibliography
    # ------------------------------------------------------------------
    registered_bibs, bib_relpaths, stale_bibs = _discover_bib_files(workspace, project_id, artifacts)
    bib_hashes = _bib_hashes(workspace, bib_relpaths)
    if stale_bibs:
        checks.append({
            "id": "bibliography.bibtex",
            "category": "bibliography",
            "title": "Bibliography (.bib) files",
            "status": "block",
            "detail": f"{len(stale_bibs)} registered .bib artifact(s) changed or missing: {', '.join(stale_bibs[:5])}",
            "items": bib_relpaths,
            "waivable": True,
        })
    elif not bib_relpaths:
        checks.append({
            "id": "bibliography.bibtex",
            "category": "bibliography",
            "title": "Bibliography (.bib) files",
            "status": "warn",
            "detail": "No .bib bibliography artifact or file found in workspace/project directory.",
            "items": [],
            "waivable": True,
        })
    else:
        checks.append({
            "id": "bibliography.bibtex",
            "category": "bibliography",
            "title": "Bibliography (.bib) files",
            "status": "pass",
            "detail": f"Found {len(bib_relpaths)} .bib file(s) ({len(registered_bibs)} registered): {', '.join(bib_relpaths[:5])}",
            "items": bib_relpaths,
            "waivable": True,
        })

    latest_screenings: dict[str, str] = {}
    for r in records:
        if r.get("kind") == "screening" and isinstance(r.get("data"), dict):
            sid = r["data"].get("source_id")
            dec = str(r["data"].get("decision") or "").strip()
            if isinstance(sid, str) and sid and dec in {"include", "exclude"}:
                latest_screenings[sid] = dec
            elif isinstance(sid, str) and sid and dec == "unscreened":
                latest_screenings.pop(sid, None)
    excluded_source_ids = {sid for sid, dec in latest_screenings.items() if dec == "exclude"}
    active_sources = [
        r for r in records
        if r.get("kind") == "source" and r.get("id") not in excluded_source_ids
    ]
    unverified_doi_ids: list[str] = []
    abstract_only_ids: list[str] = []
    for src in active_sources:
        sdata = src.get("data") if isinstance(src.get("data"), dict) else {}
        sid = str(src.get("id") or "")
        if sdata.get("identity_status") != "verified":
            unverified_doi_ids.append(sid)
        if resolve_reading_scope(sdata) != "full-text":
            abstract_only_ids.append(sid)

    bib_metrics = {
        "active_sources": len(active_sources),
        "unverified_identity_count": len(unverified_doi_ids),
        "abstract_only_or_partial_count": len(abstract_only_ids),
    }
    if unverified_doi_ids or abstract_only_ids:
        checks.append({
            "id": "bibliography.evidence_fragility",
            "category": "bibliography",
            "title": "Source identity & reading-scope fragility",
            "status": "warn",
            "detail": (
                f"{len(unverified_doi_ids)} active source(s) have unverified DOI/identity and "
                f"{len(abstract_only_ids)} lack full-text reading scope."
            ),
            "metrics": bib_metrics,
            "waivable": True,
        })
    else:
        checks.append({
            "id": "bibliography.evidence_fragility",
            "category": "bibliography",
            "title": "Source identity & reading-scope fragility",
            "status": "pass",
            "detail": (
                f"All {len(active_sources)} active source(s) have verified identity and full-text scope."
                if active_sources
                else "No active source records requiring bibliography fragility checks."
            ),
            "metrics": bib_metrics,
            "waivable": True,
        })

    # ------------------------------------------------------------------
    # Pillar 5: run_receipts
    # ------------------------------------------------------------------
    trial_ledger = dict(run_verification["trial_ledger"])
    sqlite_run_receipts = [r for r in records if r.get("kind") == "run_receipt"]
    run_errors = list(run_verification.get("errors") or [])
    run_warnings = list(run_verification.get("warnings") or [])
    if sqlite_missing_run_ids:
        run_errors.append(f"Missing run receipt(s) referenced by claims: {', '.join(sqlite_missing_run_ids)}")

    run_metrics = {
        **trial_ledger,
        "sqlite_run_receipt_records": len(sqlite_run_receipts),
    }
    if run_errors or trial_ledger.get("corrupt_receipts", 0) > 0:
        checks.append({
            "id": "run_receipts.provenance",
            "category": "run_receipts",
            "title": "Run receipt provenance & confirmatory balance",
            "status": "block",
            "detail": f"{len(run_errors)} run receipt error(s): {'; '.join(run_errors[:3])}" if run_errors else "Corrupt run receipt(s) detected.",
            "metrics": run_metrics,
            "waivable": True,
        })
    elif trial_ledger.get("total_attempts", 0) == 0 and not sqlite_run_receipts:
        is_empirical = project.get("archetype") in {"empirical", "simulation", "mixed"}
        checks.append({
            "id": "run_receipts.provenance",
            "category": "run_receipts",
            "title": "Run receipt provenance & confirmatory balance",
            "status": "warn" if is_empirical else "pass",
            "detail": (
                "No run receipts recorded in .research/runs/ (0 confirmatory, 0 exploratory)."
                if is_empirical
                else f"No run receipts recorded (archetype={project.get('archetype')})."
            ),
            "metrics": run_metrics,
            "waivable": True,
        })
    elif trial_ledger.get("confirmatory_attempts", 0) == 0 and trial_ledger.get("exploratory_attempts", 0) > 0:
        checks.append({
            "id": "run_receipts.provenance",
            "category": "run_receipts",
            "title": "Run receipt provenance & confirmatory balance",
            "status": "warn",
            "detail": (
                f"0 confirmatory runs; {trial_ledger['exploratory_attempts']} exploratory run(s) recorded."
            ),
            "metrics": run_metrics,
            "waivable": True,
        })
    elif run_warnings:
        checks.append({
            "id": "run_receipts.provenance",
            "category": "run_receipts",
            "title": "Run receipt provenance & confirmatory balance",
            "status": "warn",
            "detail": f"{len(run_warnings)} run receipt warning(s): {'; '.join(run_warnings[:3])}",
            "metrics": run_metrics,
            "waivable": True,
        })
    else:
        checks.append({
            "id": "run_receipts.provenance",
            "category": "run_receipts",
            "title": "Run receipt provenance & confirmatory balance",
            "status": "pass",
            "detail": (
                f"{trial_ledger.get('confirmatory_attempts', 0)} confirmatory, "
                f"{trial_ledger.get('exploratory_attempts', 0)} exploratory run(s) "
                f"({trial_ledger.get('completed_attempts', 0)} completed)."
            ),
            "metrics": run_metrics,
            "waivable": True,
        })

    # ------------------------------------------------------------------
    # Optional / Violation-Triggered Stage Gates & Artifact Lineage (v1.8.0)
    # Emitted when Stage 1–3 contracts or dependency edges apply, preserving
    # exact 5-pillar category sets for clean minimal legacy workspaces.
    # ------------------------------------------------------------------
    from .stage_gates import assess_project_gates
    stage_gates = assess_project_gates(workspace, project_id)
    stale_impact = workspace.compute_stale_impact(
        project_id,
        artifacts=artifacts,
        records=records,
        run_verification=run_verification,
    )

    cg = stage_gates["claim_grounding"]
    if cg["status"] == "block":
        checks.append({
            "id": "stage_gates.claim_grounding",
            "category": "stage_gates",
            "title": "Claim-to-source receipt grounding",
            "status": "block",
            "detail": "; ".join(v["message"] for v in cg["violations"][:3]),
            "metrics": {"violation_count": len(cg["violations"])},
            "waivable": True,
        })

    s1 = stage_gates["stage1_coverage"]
    s1_hard = [b for b in s1["blockers"] if b in {"body-completeness-incomplete", "discovery-profile-unreadable", "discovery-needs-residual"}]
    if s1_hard:
        checks.append({
            "id": "stage_gates.stage1_coverage",
            "category": "stage_gates",
            "title": "Stage 1 discovery & body completeness",
            "status": "block" if any(b in {"body-completeness-incomplete", "discovery-profile-unreadable"} for b in s1_hard) else "warn",
            "detail": f"Stage 1 gate issue(s): {', '.join(s1_hard)}.",
            "metrics": {"blockers": s1_hard, "body_completeness": s1["body_completeness_counts"]},
            "waivable": True,
        })

    dr = stage_gates["direction_review"]
    rp = stage_gates["research_plan"]
    if dr.get("exists") or rp.get("exists"):
        plan_issues: list[str] = []
        if dr.get("exists") and not dr.get("valid"):
            plan_issues.append(f"direction_review invalid ({dr.get('error', 'invalid')})")
        elif dr.get("exists") and not dr.get("eligible_for_design"):
            plan_issues.append(f"direction_review disposition={dr.get('disposition')}")
        if rp.get("exists") and not rp.get("ready_for_execution_gate"):
            rp_issues: list[str] = list(rp.get("blocking_reasons") or [])
            if rp.get("blocking_unknowns"):
                rp_issues.append(f"{len(rp['blocking_unknowns'])} unresolved blocking unknown(s)")
            if rp.get("blocked_conditions"):
                rp_issues.append(f"{len(rp['blocked_conditions'])} blocked condition(s)")
            if rp.get("question_blockers"):
                rp_issues.append(f"{len(rp['question_blockers'])} question blocker(s)")
            if not rp_issues:
                rp_issues.append("Research plan execution gate is blocked.")
            plan_issues.extend(rp_issues)
        checks.append({
            "id": "stage_gates.design_and_plan",
            "category": "stage_gates",
            "title": "Direction review & structured research plan",
            "status": "block" if plan_issues else "pass",
            "detail": "; ".join(plan_issues[:3]) if plan_issues else "Stage 2/3 direction review and research plan gates passed.",
            "waivable": True,
        })

    if stale_impact["dependency_count"] > 0 or stale_impact["stale_claim_ids"]:
        checks.append({
            "id": "lineage.stale_dependencies",
            "category": "lineage",
            "title": "Artifact dependency freshness & downstream review",
            "status": "warn" if stale_impact["has_stale"] else "pass",
            "detail": (
                f"{stale_impact['stale_count']} downstream item(s) marked stale / needs review across "
                f"{stale_impact['dependency_count']} tracked dependency edge(s)."
                if stale_impact["has_stale"]
                else f"All {stale_impact['dependency_count']} tracked dependency edge(s) are current."
            ),
            "metrics": {
                "dependency_count": stale_impact["dependency_count"],
                "stale_count": stale_impact["stale_count"],
            },
            "waivable": True,
        })

    # ------------------------------------------------------------------
    # Snapshot fingerprint & waiver merging
    # ------------------------------------------------------------------
    def _observed_artifact_hash(artifact: dict) -> str:
        try:
            return str(current_hash(workspace, artifact))
        except (WorkspaceError, OSError):
            return "missing_or_unreadable"

    def _observed_file_hash(rel: str) -> str:
        try:
            resolved = safe_path(workspace.root, rel, exists=True)
            if not resolved.is_file():
                return "missing_or_unreadable"
            return file_hash(resolved)
        except (WorkspaceError, OSError):
            return "missing_or_unreadable"

    def _observed_task_candidate_hashes(task: dict) -> list[tuple[str, str]]:
        paths: set[str] = set()
        result = task.get("result")
        if isinstance(result, dict):
            raw_artifacts = result.get("artifacts")
            if isinstance(raw_artifacts, list):
                for item in raw_artifacts:
                    if isinstance(item, dict) and isinstance(item.get("path"), str) and item["path"].strip():
                        paths.add(item["path"].strip())
        freshness = task.get("freshness")
        if isinstance(freshness, dict):
            raw_refs = freshness.get("output_references")
            if isinstance(raw_refs, list):
                for ref in raw_refs:
                    if (
                        isinstance(ref, dict)
                        and ref.get("kind") == "candidate-artifact"
                        and isinstance(ref.get("ref"), str)
                        and ref["ref"].strip()
                    ):
                        paths.add(ref["ref"].strip())
        return [(rel, _observed_file_hash(rel)) for rel in sorted(paths)]

    def _observed_paper_memory_ref_hashes() -> list[tuple[str, str]]:
        rel_paper_dir = authority.get("relative_path")
        if authority.get("status") != "active" or not isinstance(rel_paper_dir, str) or not rel_paper_dir:
            return []
        ref_paths: set[str] = set()
        try:
            fig_file = safe_path(workspace.root, f"{rel_paper_dir}/figures.yml")
            if fig_file.is_file():
                fig_doc, _ = _load_yaml_doc(fig_file)
                if isinstance(fig_doc, dict):
                    for _sec, _idx, entry in _extract_display_items(fig_doc):
                        if not isinstance(entry, dict):
                            continue
                        raw_file = entry.get("file")
                        if isinstance(raw_file, str) and raw_file.strip() and raw_file not in EMBEDDED_SENTINELS:
                            ref_paths.add(raw_file.strip())
                        doc_path = entry.get("document_path")
                        if isinstance(doc_path, str) and doc_path.strip():
                            ref_paths.add(doc_path.strip())
                        src_data = entry.get("source_data")
                        if isinstance(src_data, list):
                            for item in src_data:
                                p = item if isinstance(item, str) else (item.get("path") if isinstance(item, dict) else None)
                                if isinstance(p, str) and p.strip():
                                    ref_paths.add(p.strip())
                        gen_script = entry.get("generating_script")
                        if gen_script is not None:
                            g_path = (
                                gen_script
                                if isinstance(gen_script, str)
                                else (gen_script.get("path") if isinstance(gen_script, dict) else None)
                            )
                            if isinstance(g_path, str) and g_path.strip():
                                ref_paths.add(g_path.strip())
        except (WorkspaceError, OSError):
            pass
        try:
            clm_file = safe_path(workspace.root, f"{rel_paper_dir}/claims.yml")
            if clm_file.is_file():
                clm_doc, _ = _load_yaml_doc(clm_file)
                if isinstance(clm_doc, dict):
                    raw_claims = clm_doc.get("claims")
                    if isinstance(raw_claims, list):
                        for claim in raw_claims:
                            if not isinstance(claim, dict):
                                continue
                            raw_evs = claim.get("evidence_artifacts")
                            if isinstance(raw_evs, list):
                                for ev in raw_evs:
                                    if isinstance(ev, str) and ev.strip():
                                        ref_paths.add(ev.strip())
        except (WorkspaceError, OSError):
            pass
        return [(rel, _observed_file_hash(rel)) for rel in sorted(ref_paths)]

    fingerprint_payload = {
        "project": {
            "id": project.get("id"),
            "title": project.get("title"),
            "archetype": project.get("archetype"),
            "contribution_type": project.get("contribution_type"),
            "paper_dir_scope": project.get("paper_dir_scope"),
        },
        "artifacts": sorted(
            (
                a.get("id"),
                storage_reference(a),
                a.get("role"),
                a.get("sha256"),
                bool(a.get("current")),
                _observed_artifact_hash(a),
            )
            for a in artifacts
        ),
        "records_digest": digest(records),
        "tasks": sorted(
            (
                t.get("id"),
                t.get("status"),
                (t.get("result") or {}).get("semantic_acceptance") if isinstance(t.get("result"), dict) else None,
                (t.get("freshness") or {}).get("status") if isinstance(t.get("freshness"), dict) else None,
                digest((t.get("result") or {}).get("artifacts") or []) if isinstance(t.get("result"), dict) else None,
                digest((t.get("freshness") or {}).get("output_references") or []) if isinstance(t.get("freshness"), dict) else None,
                _observed_task_candidate_hashes(t),
            )
            for t in tasks
        ),
        "manuscript_state_sha256": state_sha256,
        "paper_authority": {
            "status": authority.get("status"),
            "scope": authority.get("scope"),
            "files": authority.get("files") or {},
            "referenced_files": _observed_paper_memory_ref_hashes(),
        },
        "bib_files": bib_hashes,
        "run_receipts": {
            "digests": receipt_digests,
            "trial_ledger": trial_ledger,
            "errors": run_errors,
            "warnings": run_warnings,
        },
        "stage_gates": {
            "dependencies_digest": stale_impact["dependencies_digest"],
            "stale_count": stale_impact["stale_count"],
            "research_plan_sha256": rp.get("sha256"),
            "direction_review_sha256": dr.get("review_sha256"),
        },
    }
    snapshot_fingerprint = digest(fingerprint_payload)

    waivers_path = safe_path(workspace.root, proj_dir / _WAIVERS_FILENAME)
    stored_waivers, waiver_load_err = _load_waivers_raw(waivers_path)
    evaluated_waivers: list[dict[str, Any]] = []
    if waiver_load_err is not None:
        checks.append({
            "id": "waivers.integrity",
            "category": "manuscript_binding",
            "title": "Submission waivers store integrity",
            "status": "block",
            "detail": waiver_load_err,
            "waivable": False,
        })
    else:
        checks_by_id = {c["id"]: c for c in checks}
        stale_waiver_warnings: list[dict[str, Any]] = []
        for entry in stored_waivers:
            cid = entry["check_id"]
            fp_match = entry.get("snapshot_fingerprint") == snapshot_fingerprint
            target = checks_by_id.get(cid)
            if fp_match and target is not None and target["status"] in {"block", "warn"}:
                original_status = target["status"]
                target["original_status"] = original_status
                target["status"] = "waived"
                target["waiver"] = {
                    "actor": entry.get("actor"),
                    "rationale": entry.get("rationale"),
                    "recorded_at": entry.get("recorded_at"),
                    "snapshot_fingerprint": entry.get("snapshot_fingerprint"),
                }
                evaluated_waivers.append({**entry, "status": "active"})
            elif not fp_match:
                evaluated_waivers.append({
                    **entry,
                    "status": "stale",
                    "reason": "snapshot_fingerprint does not match current project readiness inputs",
                })
                stale_waiver_warnings.append({
                    "id": f"waiver.stale.{cid}",
                    "category": target["category"] if target is not None else "manuscript_binding",
                    "title": f"Stale waiver for {cid}",
                    "status": "warn",
                    "detail": (
                        f"Stored waiver for '{cid}' was recorded against an older snapshot and does not "
                        "override current checks; re-assess and re-record or remove it."
                    ),
                    "waivable": False,
                })
            else:
                evaluated_waivers.append({**entry, "status": "inactive"})
        checks.extend(stale_waiver_warnings)

    blocking_count = sum(1 for c in checks if c["status"] == "block")
    warning_count = sum(1 for c in checks if c["status"] == "warn")
    waived_count = sum(1 for c in checks if c["status"] == "waived")
    if blocking_count > 0:
        verdict = "not_ready"
    elif waived_count > 0:
        verdict = "ready_with_waivers"
    else:
        verdict = "ready"

    return {
        "ok": True,
        "project_id": project_id,
        "verdict": verdict,
        "blocking_count": blocking_count,
        "warning_count": warning_count,
        "waived_count": waived_count,
        "checks": checks,
        "waivers": evaluated_waivers,
        "snapshot_fingerprint": snapshot_fingerprint,
        "stage_gates": stage_gates,
        "stale_impact": stale_impact,
        "publication_authorized": False,
        "semantic_acceptance": "not_performed",
    }


def record_submission_waiver(
    workspace,
    project_id: str,
    *,
    check_id: str,
    actor: str,
    rationale: str,
    snapshot_fingerprint: str | None = None,
    proof=None,
) -> dict[str, Any]:
    """Record an explicit human waiver bound to the current readiness snapshot_fingerprint."""
    if proof is not _LOCAL_HUMAN:
        raise WorkspaceError("Submission waiver requires a local human decision", "human_required")
    if not isinstance(check_id, str) or not check_id.strip():
        raise WorkspaceError("check_id must be a non-empty string")
    if not isinstance(actor, str) or not actor.strip() or len(actor.strip()) > 200:
        raise WorkspaceError("actor must be a non-empty string of at most 200 characters")
    if not isinstance(rationale, str) or not rationale.strip() or len(rationale.strip()) > 2000:
        raise WorkspaceError("rationale must be a non-empty string of at most 2000 characters")
    if snapshot_fingerprint is not None and (not isinstance(snapshot_fingerprint, str) or not snapshot_fingerprint.strip()):
        raise WorkspaceError("snapshot_fingerprint must be a non-empty string")

    norm_cid = check_id.strip()
    proj_dir = workspace.project_dir(project_id)
    waivers_path = safe_path(workspace.root, proj_dir / _WAIVERS_FILENAME)

    with file_lock(waivers_path):
        current = assess_submission_readiness(workspace, project_id)
        current_fp = current["snapshot_fingerprint"]
        if snapshot_fingerprint is not None and snapshot_fingerprint.strip() != current_fp:
            raise WorkspaceError(
                "Submission readiness snapshot changed; reload readiness before recording waiver",
                "stale_input",
            )
        matching = next((c for c in current["checks"] if c["id"] == norm_cid), None)
        if matching is None or not matching.get("waivable", True):
            raise WorkspaceError(f"Unknown or non-waivable check_id: {norm_cid}")
        if matching["status"] == "pass":
            raise WorkspaceError(f"Check '{norm_cid}' already passes and does not need a waiver")

        existing, load_err = _load_waivers_raw(waivers_path)
        if load_err is not None:
            raise WorkspaceError(load_err, "invalid_request")
        new_entry = {
            "check_id": norm_cid,
            "actor": actor.strip(),
            "rationale": rationale.strip(),
            "snapshot_fingerprint": current_fp,
            "recorded_at": now(),
        }
        updated = [w for w in existing if w.get("check_id") != norm_cid]
        updated.append(new_entry)
        atomic_json(
            waivers_path,
            {"schema_version": 1, "project_id": project_id, "waivers": updated},
            replace=True,
        )

    return {
        "ok": True,
        "action": "recorded",
        "waiver": new_entry,
        "readiness": assess_submission_readiness(workspace, project_id),
    }


def remove_submission_waiver(
    workspace,
    project_id: str,
    *,
    check_id: str,
    actor: str | None = None,
    rationale: str | None = None,
    proof=None,
) -> dict[str, Any]:
    """Remove a stored human submission waiver."""
    if proof is not _LOCAL_HUMAN:
        raise WorkspaceError("Removing a submission waiver requires a local human decision", "human_required")
    if not isinstance(check_id, str) or not check_id.strip():
        raise WorkspaceError("check_id must be a non-empty string")
    norm_cid = check_id.strip()
    proj_dir = workspace.project_dir(project_id)
    waivers_path = safe_path(workspace.root, proj_dir / _WAIVERS_FILENAME)

    with file_lock(waivers_path):
        existing, load_err = _load_waivers_raw(waivers_path)
        if load_err is not None:
            raise WorkspaceError(load_err, "invalid_request")
        kept = [w for w in existing if w.get("check_id") != norm_cid]
        if len(kept) == len(existing):
            raise WorkspaceError(f"Unknown submission waiver: {norm_cid}", "not_found")
        atomic_json(
            waivers_path,
            {"schema_version": 1, "project_id": project_id, "waivers": kept},
            replace=True,
        )

    return {
        "ok": True,
        "action": "removed",
        "check_id": norm_cid,
        "readiness": assess_submission_readiness(workspace, project_id),
    }
