"""Local reader annotations. Never turn these into task inputs or identity checks."""
from __future__ import annotations

import json
import re
import uuid

from .core import WorkspaceError, _clean_text_field, digest, encoded, now, resolve_reading_scope
from .stage_gates import _apply_source_curations, _latest_screening_decisions
from .tasks import _LOCAL_HUMAN

_FIELDS = {"expected_revision", "previous_id", "source_id", "claim_id", "verdict",
           "locator", "rationale", "start", "end"}
_VERDICTS = ("supported", "partial", "contradicted", "insufficient")


def _existing(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='claim_reviews'").fetchone()


def latest_reviews(db, project_id):
    """Only the most recent entry per link, in the same read snapshot as its inputs."""
    if not _existing(db):
        return []
    return [json.loads(row[0]) for row in db.execute(
        "SELECT body FROM claim_reviews WHERE seq IN (SELECT MAX(seq) FROM claim_reviews "
        "WHERE project=? GROUP BY claim_id,source_id) ORDER BY seq", (project_id,))]


def _source_binding(source, decision):
    data = source["data"]
    fields = {k: data.get(k) for k in (
        "title", "authors", "year", "locator", "doi", "version", "publication_version",
        "arxiv_id", "identity_status", "abstract", "intake", "raw_sha256", "venue",
    )}
    return digest([source["id"], fields, resolve_reading_scope(data), decision == "exclude"])


def _linked(claim, source_id):
    links = claim["data"].get("source_ids") if claim else None
    return isinstance(links, list) and source_id in links


def _matches_artifact(project_id, source, artifact):
    binding = source["data"].get("intake")
    return (isinstance(binding, dict) and binding.get("version") == 1 and artifact
            and artifact.get("project_id") == project_id and artifact.get("role") == "evidence"
            and artifact.get("origin") == "hub-text-intake" and not artifact.get("superseded_by")
            and artifact.get("source_record_id") == source["id"]
            and artifact.get("id") == binding.get("artifact_id")
            and artifact.get("sha256") == binding.get("sha256"))


def public_reviews(project_id, entries, records, sources, artifacts, stale_impact):
    """Web only. Reuse current artifact checks and never re-read texts on refresh."""
    if not entries:
        return []
    claims = {r["id"]: r for r in records if r["kind"] == "claim"}
    by_id = {s["id"]: s for s in sources}
    files = {a["id"]: a for a in artifacts}
    screening = _latest_screening_decisions(records)
    # A stale sibling blocks aggregate support, but must not hide counterevidence
    # from this source when both the selected passage and claim are current.
    stale = {n["id"] for n in stale_impact["stale_nodes"] if n["kind"] == "source"}
    source_hashes, claim_hashes = {}, {}
    result = []
    for entry in entries:
        cid, sid = entry["claim_id"], entry["source_id"]
        source, claim = by_id.get(sid), claims.get(cid)
        if not source or not _linked(claim, sid):
            continue
        if sid not in source_hashes:
            source_hashes[sid] = _source_binding(source, screening.get(sid))
        if cid not in claim_hashes:
            claim_hashes[cid] = digest(claim)
        current = (entry["source_hash"] == source_hashes[sid] and entry["claim_hash"] == claim_hashes[cid]
                   and sid not in stale and not source["data"].get("archived") and screening.get(sid) != "exclude")
        if entry.get("artifact_id"):
            artifact = files.get(entry["artifact_id"])
            current = bool(current and _matches_artifact(project_id, source, artifact) and artifact["current"])
        result.append({k: entry[k] for k in ("id", "claim_id", "source_id", "verdict", "locator",
                      "rationale", "recorded_at", "start", "end") if k in entry} | {"current": current})
    return result


def _selection(workspace, db, project_id, source, start, end):
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= start + 1500:
        raise WorkspaceError("Select up to 1500 characters", "invalid_request")
    data = source["data"]
    if "intake" in data:
        from .native_summary import _selection as read_owned_selection
        intake = data["intake"]
        aid = intake.get("artifact_id") if isinstance(intake, dict) else None
        if not isinstance(aid, str):
            raise WorkspaceError("Saved source is unavailable", "stale_input")
        row = db.execute("SELECT body FROM artifacts WHERE id=? AND project=?", (aid, project_id)).fetchone()
        if not row or not _matches_artifact(project_id, source, json.loads(row[0])):
            raise WorkspaceError("Saved source changed", "stale_input")
        selection = {"artifact_id": aid, "start": start, "end": end}
        # Same transaction and owner/bytes/Unicode checks as authored native summaries.
        checked, _ = read_owned_selection(workspace, db, project_id, source["id"], [selection])
        return checked[0]
    abstract = data.get("abstract")
    if not isinstance(abstract, str) or end > len(abstract) or not abstract[start:end].strip():
        raise WorkspaceError("Select a passage in the saved source", "invalid_request")
    return {"start": start, "end": end, "text_sha256": digest(abstract[start:end])}


def save_review(workspace, project_id, data, *, proof):
    if proof is not _LOCAL_HUMAN:
        raise WorkspaceError("A local review session is required", "human_required")
    if set(data) != _FIELDS or data["verdict"] not in _VERDICTS:
        raise WorkspaceError("Invalid assessment fields", "invalid_request")
    revision = data["expected_revision"]
    if not isinstance(revision, str) or not re.fullmatch("[a-f0-9]{64}", revision):
        raise WorkspaceError("Refresh the project before saving", "invalid_request")
    cid, sid = data["claim_id"], data["source_id"]
    if not all(isinstance(v, str) and v.strip() for v in (cid, sid)):
        raise WorkspaceError("Select a claim and linked source", "invalid_request")
    reason = _clean_text_field(data["rationale"], name="rationale", limit=600)
    locator = _clean_text_field(data["locator"], name="locator", limit=160)
    has_selection = data["start"] is not None or data["end"] is not None
    if not reason or (has_selection and not locator) or (not has_selection and data["verdict"] != "insufficient"):
        raise WorkspaceError("Check the passage, location and reason", "invalid_request")

    workspace.project(project_id)
    with workspace.db(write=True) as db:
        workspace.assert_revision(project_id, revision, _db=db)
        records = workspace._records_from_db(db, project_id)
        claim = next((r for r in records if r["kind"] == "claim" and r["id"] == cid), None)
        source = next((s for s in _apply_source_curations(records) if s["id"] == sid), None)
        if not source or not _linked(claim, sid):
            raise WorkspaceError("Select a source linked to this claim", "invalid_request")
        decision = _latest_screening_decisions(records).get(sid)
        if source["data"].get("archived") or decision == "exclude":
            raise WorkspaceError("Review the source screening first", "stale_input")
        # Separate history keeps reader notes out of records, MCP, FTS, and agent requests.
        db.execute("CREATE TABLE IF NOT EXISTS claim_reviews (seq INTEGER PRIMARY KEY, "
                   "project TEXT NOT NULL REFERENCES projects(id), claim_id TEXT NOT NULL, "
                   "source_id TEXT NOT NULL, body TEXT NOT NULL)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_claim_reviews_link ON claim_reviews(project,claim_id,source_id)")
        previous = db.execute("SELECT body FROM claim_reviews WHERE project=? AND claim_id=? AND source_id=? "
                              "ORDER BY seq DESC LIMIT 1", (project_id, cid, sid)).fetchone()
        if data["previous_id"] != (json.loads(previous[0])["id"] if previous else None):
            raise WorkspaceError("Review changed. Refresh before saving", "revision_conflict")
        entry = {"id": uuid.uuid4().hex, "claim_id": cid, "source_id": sid, "recorded_at": now(),
                 "claim_hash": digest(claim), "source_hash": _source_binding(source, decision),
                 "verdict": data["verdict"], "rationale": reason, "locator": locator}
        if has_selection:
            entry.update(_selection(workspace, db, project_id, source, data["start"], data["end"]))
        db.execute("INSERT INTO claim_reviews(project,claim_id,source_id,body) VALUES (?,?,?,?)",
                   (project_id, cid, sid, encoded(entry)))
    return {"ok": True, "review_id": entry["id"]}
