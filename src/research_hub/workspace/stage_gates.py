"""Deterministic Stage 1–2 coverage, body completeness, and claim grounding gates."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .body_completeness import assess_body_completeness

if TYPE_CHECKING:
    from .core import Workspace

EVIDENCE_RANK: dict[str, int] = {
    "unavailable": 0,
    "unknown": 0,
    "not-read": 0,
    "unread": 0,
    "metadata": 1,
    "metadata-only": 1,
    "note-metadata": 1,
    "title-only": 1,
    "abstract": 2,
    "abstract-snippet": 2,
    "snippet": 2,
    "abstract-only": 2,
    "excerpt": 3,
    "selected-sections": 3,
    "partial-body": 3,
    "full-text": 4,
    "fulltext": 4,
}

RANK_LABEL: dict[int, str] = {
    0: "unavailable",
    1: "metadata",
    2: "abstract",
    3: "excerpt",
    4: "full-text",
}

SUBSTANTIVE_EXEMPT_RELATIONS = frozenset({"pending", "unclear", "unverifiable"})


def normalize_evidence_rank(level: object) -> int | None:
    """Map an evidence or reading-scope string to an ordinal rank 0..4, or None if unknown."""
    if not isinstance(level, str):
        return None
    cleaned = level.strip().casefold()
    if not cleaned:
        return None
    return EVIDENCE_RANK.get(cleaned)


def _source_receipt_profile(source_record: dict) -> dict[str, Any]:
    """Resolve effective source receipt ceiling and optional body completeness status."""
    from .core import resolve_reading_scope

    data = source_record.get("data") if isinstance(source_record.get("data"), dict) else {}
    scope = resolve_reading_scope(data)
    rank = normalize_evidence_rank(scope)
    if rank is None:
        rank = 1 if scope not in {"", "unknown"} else 0

    body_receipt = data.get("body_receipt") or data.get("reading")
    body_assessment: dict | None = None
    if isinstance(body_receipt, dict):
        if isinstance(data.get("reading"), dict):
            row = (
                data
                if data.get("raw_path") is not None
                else {**data, "raw_path": data.get("locator") or ""}
            )
        else:
            row = {
                "reading": body_receipt,
                "raw_path": data.get("raw_path") or data.get("locator") or "",
                "raw_sha256": data.get("raw_sha256") or body_receipt.get("raw_sha256"),
            }
        body_assessment = assess_body_completeness(row)

    raw_tags = data.get("tags")
    tag_set = {str(t).casefold() for t in raw_tags} if isinstance(raw_tags, list) else set()
    return {
        "source_id": source_record.get("id"),
        "scope": scope,
        "rank": rank,
        "level": RANK_LABEL.get(rank, "metadata"),
        "body_completeness": body_assessment,
        "identity_status": str(data.get("identity_status") or "unverified"),
        "closest": bool(data.get("closest")) or "closest" in tag_set,
    }


def assess_claim_grounding(
    workspace: Workspace,
    project_id: str,
    *,
    records: list[dict] | None = None,
    curated_sources: list[dict] | None = None,
) -> dict[str, Any]:
    """Enforce deterministic claim-level <= source-receipt grounding across project claims."""
    recs = records if records is not None else workspace.records(project_id)
    source_rows = (
        curated_sources
        if curated_sources is not None
        else [rec for rec in recs if rec.get("kind") == "source" and rec.get("id")]
    )
    sources_by_id = {
        str(rec["id"]): _source_receipt_profile(rec)
        for rec in source_rows
        if rec.get("id")
    }
    claims = [rec for rec in recs if rec.get("kind") == "claim"]

    violations: list[dict[str, Any]] = []
    advisory: list[dict[str, Any]] = []

    for claim in claims:
        claim_id = str(claim.get("id") or "")
        data = claim.get("data") if isinstance(claim.get("data"), dict) else {}
        raw_source_ids = data.get("source_ids")
        source_ids = (
            [str(sid) for sid in raw_source_ids if isinstance(sid, str) and sid.strip()]
            if isinstance(raw_source_ids, list)
            else []
        )
        linked = [sources_by_id[sid] for sid in source_ids if sid in sources_by_id]
        max_rank = max((item["rank"] for item in linked), default=0)
        max_level = RANK_LABEL.get(max_rank, "unavailable")

        raw_claim_level = data.get("claim_level") or data.get("evidence_level")
        claim_rank = normalize_evidence_rank(raw_claim_level)
        if raw_claim_level is not None and claim_rank is None:
            violations.append(
                {
                    "code": "claim_level_invalid",
                    "claim_id": claim_id,
                    "claim_level": str(raw_claim_level),
                    "max_source_level": max_level,
                    "source_ids": source_ids,
                    "message": f"Claim {claim_id} declares unsupported evidence level {raw_claim_level!r}.",
                }
            )
            continue

        if claim_rank is not None and claim_rank > max_rank:
            violations.append(
                {
                    "code": "claim_exceeds_source_receipt",
                    "claim_id": claim_id,
                    "claim_level": str(raw_claim_level),
                    "max_source_level": max_level,
                    "source_ids": source_ids,
                    "message": (
                        f"Claim {claim_id} claims {raw_claim_level!r} support, exceeding max linked "
                        f"source receipt ({max_level})."
                    ),
                }
            )

        relation = str(data.get("relation") or "").strip().casefold()
        raw_locator = data.get("locator")
        has_locator = (isinstance(raw_locator, str) and bool(raw_locator.strip())) or (
            isinstance(raw_locator, dict) and bool(raw_locator)
        )
        if relation and relation not in SUBSTANTIVE_EXEMPT_RELATIONS and (max_rank <= 1 and not has_locator):
            violations.append(
                {
                    "code": "claim_needs_text_evidence",
                    "claim_id": claim_id,
                    "relation": relation,
                    "max_source_level": max_level,
                    "source_ids": source_ids,
                    "message": (
                        f"Substantive claim {claim_id} ({relation}) requires abstract/excerpt/full-text "
                        f"source receipt or an explicit quote locator."
                    ),
                }
            )

        if claim_rank == 4 and linked:
            fulltext_sources = [item for item in linked if item["rank"] == 4]
            confirmed_sources = [
                item
                for item in fulltext_sources
                if isinstance(item["body_completeness"], dict)
                and item["body_completeness"].get("status") == "confirmed"
            ]
            incomplete_sources = [
                item
                for item in fulltext_sources
                if isinstance(item["body_completeness"], dict)
                and item["body_completeness"].get("status") == "incomplete"
            ]
            if fulltext_sources and not confirmed_sources:
                if incomplete_sources:
                    reasons = [
                        r
                        for item in incomplete_sources
                        for r in (item["body_completeness"].get("reasons") or [])
                    ]
                    violations.append(
                        {
                            "code": "claim_body_incomplete",
                            "claim_id": claim_id,
                            "source_ids": [item["source_id"] for item in incomplete_sources],
                            "reasons": list(dict.fromkeys(reasons)),
                            "message": (
                                f"Full-text claim {claim_id} depends on source(s) with incomplete body receipts: "
                                f"{', '.join(dict.fromkeys(reasons))}."
                            ),
                        }
                    )
                else:
                    advisory.append(
                        {
                            "code": "claim_body_unconfirmed",
                            "claim_id": claim_id,
                            "source_ids": [item["source_id"] for item in fulltext_sources],
                            "message": (
                                f"Full-text claim {claim_id} has no source with a confirmed body-completeness receipt."
                            ),
                        }
                    )

        if claim_rank is None and linked and max_rank <= 1:
            advisory.append(
                {
                    "code": "claim_backed_by_metadata_only",
                    "claim_id": claim_id,
                    "max_source_level": max_level,
                    "source_ids": source_ids,
                    "message": f"Claim {claim_id} currently links only {max_level} source receipt(s).",
                }
            )

    status = "block" if violations else ("warn" if advisory else "pass")
    return {
        "status": status,
        "total_claims": len(claims),
        "checked_claims": len(claims),
        "violations": violations,
        "advisory": advisory,
        "scope": "deterministic-receipt-grounding",
        "scientific_truth": "not-evaluated",
    }


def _latest_screening_decisions(records: list[dict]) -> dict[str, str]:
    decisions: dict[str, str] = {}
    for rec in records:
        if rec.get("kind") != "screening":
            continue
        data = rec.get("data") if isinstance(rec.get("data"), dict) else {}
        sid = data.get("source_id")
        decision = data.get("decision")
        if isinstance(sid, str) and sid and decision in {"include", "exclude"}:
            decisions[sid] = decision
        elif isinstance(sid, str) and sid and decision == "unscreened":
            decisions.pop(sid, None)
    return decisions


def _apply_source_curations(records: list[dict]) -> list[dict]:
    """Overlay the latest source_curation fields onto each source record without mutating DB rows."""
    overlays: dict[str, dict[str, Any]] = {}
    for rec in records:
        if rec.get("kind") != "source_curation":
            continue
        data = rec.get("data") if isinstance(rec.get("data"), dict) else {}
        sid = data.get("source_id")
        if not isinstance(sid, str) or not sid:
            continue
        merged = overlays.setdefault(sid, {})
        for key, value in data.items():
            if key != "source_id":
                merged[key] = value

    curated: list[dict] = []
    for rec in records:
        if rec.get("kind") != "source":
            continue
        sid = str(rec.get("id") or "")
        overlay = overlays.get(sid)
        if not overlay:
            curated.append(rec)
            continue
        raw_data = rec.get("data") if isinstance(rec.get("data"), dict) else {}
        curated.append({**rec, "data": {**raw_data, **overlay}})
    return curated


def _latest_discovery_profile(
    workspace: Workspace,
    project_id: str,
    *,
    artifacts: list[dict] | None = None,
) -> dict | None:
    from . import discovery as discovery_mod
    from .core import WorkspaceError, file_hash, safe_path

    arts = artifacts if artifacts is not None else workspace.artifacts(project_id)
    candidates = [
        art
        for art in arts
        if isinstance(art.get("path"), str)
        and art["path"].startswith("hub-discovery/")
        and art["path"].endswith(".json")
    ]
    if not candidates:
        return None
    latest = max(candidates, key=lambda item: str(item.get("registered_at") or ""))
    if not latest.get("current"):
        return {"_corrupt": True, "path": latest.get("path"), "reason": "stale-bytes"}

    if latest.get("id"):
        try:
            replayed = discovery_mod.replay_profile(workspace, project_id, str(latest["id"]))
            if not replayed.get("ok"):
                return {"_corrupt": True, "path": latest.get("path"), "reason": "material-binding-stale"}
            report = replayed.get("report")
            return report if isinstance(report, dict) else {"_corrupt": True, "path": latest.get("path")}
        except WorkspaceError as exc:
            if getattr(exc, "code", None) != "unsupported_capability":
                return {"_corrupt": True, "path": latest.get("path"), "reason": str(exc)}

    try:
        target = safe_path(workspace.root, latest["path"], exists=True)
        raw = target.read_text(encoding="utf-8")
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            return {"_corrupt": True, "path": latest.get("path")}
        if next(discovery_mod._validator().iter_errors(payload), None) is not None:
            return {"_corrupt": True, "path": latest.get("path"), "reason": "invalid-discovery-profile"}
        if payload.get("project_id") != project_id:
            return {"_corrupt": True, "path": latest.get("path"), "reason": "project-mismatch"}
        materials: list[dict] = []
        for att in payload.get("attempts") or ():
            receipt = att.get("receipt") if isinstance(att, dict) else None
            if isinstance(receipt, dict) and isinstance(receipt.get("material"), dict):
                materials.append(receipt["material"])
        for src in payload.get("sources") or ():
            if isinstance(src, dict) and isinstance(src.get("material"), dict):
                materials.append(src["material"])
        for mat in materials:
            mat_path = mat.get("path")
            mat_sha = mat.get("sha256")
            if not isinstance(mat_path, str) or not isinstance(mat_sha, str):
                return {"_corrupt": True, "path": latest.get("path"), "reason": "invalid-material"}
            mat_file = safe_path(workspace.root, mat_path, exists=True)
            if not mat_file.is_file() or file_hash(mat_file) != mat_sha:
                return {"_corrupt": True, "path": latest.get("path"), "reason": "material-binding-stale"}
        return payload
    except (WorkspaceError, OSError, UnicodeError, ValueError):
        return {"_corrupt": True, "path": latest.get("path")}


def assess_stage1_coverage(
    workspace: Workspace,
    project_id: str,
    *,
    policy: dict[str, Any] | None = None,
    records: list[dict] | None = None,
    artifacts: list[dict] | None = None,
    curated_sources: list[dict] | None = None,
) -> dict[str, Any]:
    """Evaluate operational Stage 1 coverage & stopping readiness for a project."""
    recs = records if records is not None else workspace.records(project_id)
    sources = curated_sources if curated_sources is not None else _apply_source_curations(recs)
    screenings = _latest_screening_decisions(recs)

    included_ids = [
        str(rec["id"])
        for rec in sources
        if screenings.get(str(rec.get("id"))) == "include"
    ]
    excluded_ids = [
        str(rec["id"])
        for rec in sources
        if screenings.get(str(rec.get("id"))) == "exclude"
    ]
    excluded_set = set(excluded_ids)
    unreviewed_ids = sorted(
        str(rec["id"])
        for rec in sources
        if screenings.get(str(rec.get("id"))) not in {"include", "exclude"}
    )

    non_excluded_profiles = [
        _source_receipt_profile(rec)
        for rec in sources
        if str(rec.get("id")) not in excluded_set
    ]
    body_counts = {"confirmed": 0, "pending": 0, "incomplete": 0, "unassessed": 0}
    incomplete_body_sources: list[str] = []
    for prof in non_excluded_profiles:
        bc = prof["body_completeness"]
        if bc is None:
            body_counts["unassessed"] += 1
        else:
            st = bc.get("status")
            if st in body_counts:
                body_counts[st] += 1
            if st == "incomplete" and prof["source_id"]:
                incomplete_body_sources.append(str(prof["source_id"]))

    blockers: list[str] = []
    advisory: list[str] = []

    if unreviewed_ids:
        blockers.append("screening-or-evidence-review-incomplete")

    discovery = _latest_discovery_profile(workspace, project_id, artifacts=artifacts)
    if discovery is not None:
        if discovery.get("_corrupt"):
            blockers.append("discovery-profile-unreadable")
        else:
            completion = discovery.get("completion") if isinstance(discovery.get("completion"), dict) else {}
            if completion.get("status") != "bounded-complete" or completion.get("residual_need_ids"):
                blockers.append("discovery-needs-residual")

    closest_profiles = [p for p in non_excluded_profiles if p["closest"]]
    verified_closest = [str(p["source_id"]) for p in closest_profiles if p["identity_status"] == "verified"]
    if len(verified_closest) != len(closest_profiles):
        blockers.append("closest-work-unverified")

    if incomplete_body_sources:
        blockers.append("body-completeness-incomplete")

    if isinstance(policy, dict):
        min_closest = policy.get("closest_min_verified")
        if type(min_closest) is int and len(verified_closest) < min_closest:
            if "closest-work-unverified" not in blockers:
                blockers.append("closest-work-unverified")

        raw_clusters = policy.get("clusters")
        for cluster in (raw_clusters if isinstance(raw_clusters, list) else ()):
            if not isinstance(cluster, dict):
                continue
            cid = str(cluster.get("cluster_id") or "")
            raw_req = cluster.get("min_included_works")
            try:
                required = int(raw_req or 0) if type(raw_req) is not bool else 0
            except (TypeError, ValueError):
                required = 0
            if not cid or required <= 0:
                continue
            matched = 0
            for rec in sources:
                sid = str(rec.get("id") or "")
                if screenings.get(sid) != "include":
                    continue
                data = rec.get("data") if isinstance(rec.get("data"), dict) else {}
                raw_tags = data.get("tags")
                tags = {str(t) for t in raw_tags} if isinstance(raw_tags, list) else set()
                if data.get("cluster_id") == cid or data.get("category") == cid or cid in tags:
                    matched += 1
            if matched < required:
                blockers.append(f"cluster-incomplete:{cid}")

        zero_yield_target = policy.get("consecutive_zero_yield_rounds")
        rounds = policy.get("rounds")
        if type(zero_yield_target) is int and zero_yield_target > 0:
            streak = 0
            if isinstance(rounds, list):
                for row in reversed(rounds):
                    if not isinstance(row, dict) or not row.get("complete") or row.get("new_qualified_work_ids"):
                        break
                    streak += 1
            if streak < zero_yield_target:
                blockers.append("marginal-yield-not-saturated")

    if not sources and not discovery:
        status = "not-started"
    elif blockers:
        status = "incomplete"
    else:
        status = "ready"

    return {
        "status": status,
        "blockers": blockers,
        "advisory": advisory,
        "counts": {
            "sources": len(sources),
            "included": len(included_ids),
            "excluded": len(excluded_ids),
            "unreviewed": len(unreviewed_ids),
        },
        "unreviewed_work_ids": unreviewed_ids,
        "closest_verified_work_ids": sorted(verified_closest),
        "body_completeness_counts": body_counts,
        "incomplete_body_source_ids": sorted(incomplete_body_sources),
        "has_discovery_profile": discovery is not None,
        "scope": "operational-stop-based-on-recorded-reviews",
        "scientific_truth": "not-evaluated",
    }


def assess_project_gates(
    workspace: Workspace,
    project_id: str,
    *,
    policy: dict[str, Any] | None = None,
    records: list[dict] | None = None,
    artifacts: list[dict] | None = None,
    curated_sources: list[dict] | None = None,
    run_verification: dict | None = None,
) -> dict[str, Any]:
    """Run all deterministic Stage 1–3 gates for a project without side effects."""
    from research_hub.design_brief import (
        MAX_RESEARCH_PLAN_BYTES,
        check_design_brief_readiness,
        check_structured_research_plan,
    )
    from research_hub.direction_review import DirectionReviewError, check_five_axis_review
    from .core import safe_path

    del run_verification  # Unused by Stage 1-3 gates; accepted for uniform snapshot wiring.
    recs = records if records is not None else workspace.records(project_id)
    arts = artifacts if artifacts is not None else workspace.artifacts(project_id)
    sources = curated_sources if curated_sources is not None else _apply_source_curations(recs)
    stage1_coverage = assess_stage1_coverage(
        workspace,
        project_id,
        policy=policy,
        records=recs,
        artifacts=arts,
        curated_sources=sources,
    )
    claim_grounding = assess_claim_grounding(
        workspace,
        project_id,
        records=recs,
        curated_sources=sources,
    )

    proj_dir = (
        safe_path(workspace.root, f".research/projects/{project_id}")
        if records is not None
        else workspace.project_dir(project_id)
    )
    brief_path = safe_path(workspace.root, proj_dir / "design_brief.md")
    try:
        design_brief = check_design_brief_readiness(brief_path, target_stage="confirmatory")
    except (OSError, UnicodeError) as exc:
        design_brief = {
            "exists": True,
            "path": str(brief_path),
            "sha256": None,
            "status": "unavailable",
            "approved": False,
            "ready_for_downstream": False,
            "ready_for_confirmatory": False,
            "blocking_reasons": [f"design_brief.md is unreadable ({type(exc).__name__})"],
            "confirmatory_blocking_reasons": [f"design_brief.md is unreadable ({type(exc).__name__})"],
            "advisory_warnings": [],
        }

    dir_review_path = safe_path(workspace.root, proj_dir / "direction_review.json")
    if dir_review_path.exists():
        try:
            direction_review = {"exists": True, **check_five_axis_review(dir_review_path)}
        except DirectionReviewError as exc:
            invalid_sha: str | None = None
            try:
                if dir_review_path.is_file():
                    with dir_review_path.open("rb") as handle:
                        invalid_sha = hashlib.sha256(handle.read(MAX_RESEARCH_PLAN_BYTES)).hexdigest()
            except OSError:
                invalid_sha = None
            direction_review = {
                "exists": True,
                "valid": False,
                "eligible_for_design": False,
                "error": exc.code,
                "review_sha256": invalid_sha,
            }
    else:
        direction_review = {
            "exists": False,
            "valid": None,
            "eligible_for_design": None,
            "review_sha256": None,
        }

    plan_path = safe_path(workspace.root, proj_dir / "research_plan.json")
    research_plan = check_structured_research_plan(plan_path)

    blockers: list[str] = []
    if claim_grounding["status"] == "block":
        blockers.extend(v["code"] for v in claim_grounding["violations"])
    if direction_review.get("exists") and not direction_review.get("valid"):
        blockers.append(f"direction_review:{direction_review.get('error', 'invalid')}")
    elif direction_review.get("exists") and not direction_review.get("eligible_for_design"):
        blockers.append(f"direction_review:disposition={direction_review.get('disposition')}")
    if research_plan.get("exists") and not research_plan.get("valid"):
        blockers.extend(research_plan.get("blocking_reasons") or ["research_plan:invalid"])
    elif research_plan.get("exists") and not research_plan.get("ready_for_execution_gate"):
        if research_plan.get("blocking_unknowns"):
            blockers.append("research_plan:blocking_unknowns")
        if research_plan.get("blocked_conditions"):
            blockers.append("research_plan:blocked_conditions")
        if research_plan.get("question_blockers"):
            blockers.append("research_plan:question_blockers")

    return {
        "project_id": project_id,
        "stage1_coverage": stage1_coverage,
        "claim_grounding": claim_grounding,
        "direction_review": direction_review,
        "design_brief": design_brief,
        "research_plan": research_plan,
        "blocking_reasons": list(dict.fromkeys(blockers)),
    }
