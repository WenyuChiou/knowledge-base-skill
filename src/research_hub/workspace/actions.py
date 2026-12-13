"""Hash-bound local delivery actions with durable receipts and reconciliation.

This first workspace action is a new delivery ZIP, not a publication, a cloud
upload, or an edit to canonical Word/LaTeX files. Other integrations must enter
this lifecycle before claiming its protection.
"""

from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import threading
import uuid
import zipfile

from research_hub.locks import file_lock

from .core import WorkspaceError, digest, encoded, file_hash, now, safe_path
from .tasks import TaskService, _LOCAL_HUMAN


_REDACTED_EXTERNAL = "[redacted from external delivery]"
_REDACTED_EXTERNAL_RECEIPT = "[redacted from external delivery; verified locally via restricted_local_receipts]"
_REDACTED_LOCAL_DELIVERY = "[redacted until approved local ZIP delivery; verified locally via restricted_local_receipts]"


def _is_already_redacted(value: object) -> bool:
    return isinstance(value, str) and (
        value.startswith("[redacted from external delivery")
        or value.startswith("[redacted until approved local ZIP delivery")
    )


_RESTRICTED_ABSTRACT_FILES = frozenset({
    "selected-source.txt",
    "raw-draft-response.json",
    "draft-response.json",
    "draft.md",
})
_MAX_ZIP_PREVIEW_ENTRIES = 200


def _has_restricted_abstract_filename(rel_path: str) -> bool:
    return "/" in rel_path and rel_path.rsplit("/", 1)[-1] in _RESTRICTED_ABSTRACT_FILES


def _is_restricted_art_path(op: str | None, rel_path: str) -> bool:
    return op == "paper-abstract-draft" and _has_restricted_abstract_filename(rel_path)


def _is_origin_restricted(
    path: str,
    op: str | None,
    restricted_paths: set[str],
    abs_prefixes: tuple[str, ...],
) -> bool:
    return (
        _is_restricted_art_path(op, path)
        or path in restricted_paths
        or (any(path.startswith(px) for px in abs_prefixes) and _has_restricted_abstract_filename(path))
    )


class ActionService:
    def __init__(self, workspace):
        self.workspace = workspace
        self._locks_guard = threading.Lock()
        self._thread_locks: dict[tuple[str, str], threading.RLock] = {}
        self._lock_depths: dict[tuple[tuple[str, str], int], int] = {}

    @contextmanager
    def _action_lock(self, action_id: str):
        # file_lock is non-reentrant, while execute() and recover() invoke self.reconcile().
        # Combine a per-(root, action_id) RLock with a thread-depth counter so outer callers
        # hold the file lock across the entire transition + reconcile without self-deadlock.
        lock_name = hashlib.sha256(str(action_id).encode("utf-8")).hexdigest()[:24]
        lock_target = safe_path(self.workspace.root, f".research/.locks/action-{lock_name}")
        lock_target.parent.mkdir(parents=True, exist_ok=True)
        key = (str(self.workspace.root.resolve()), str(action_id))
        with self._locks_guard:
            thread_lock = self._thread_locks.get(key)
            if thread_lock is None:
                thread_lock = threading.RLock()
                self._thread_locks[key] = thread_lock
        depth_key = (key, threading.get_ident())
        with thread_lock:
            depth = self._lock_depths.get(depth_key, 0)
            self._lock_depths[depth_key] = depth + 1
            try:
                if depth == 0:
                    with file_lock(lock_target):
                        yield
                else:
                    yield
            finally:
                if depth == 0:
                    self._lock_depths.pop(depth_key, None)
                else:
                    self._lock_depths[depth_key] = depth

    def _workspace_restricted_abstract_paths(self) -> tuple[set[str], tuple[str, ...]]:
        """Collect all artifact paths and proposal prefixes owned by paper-abstract-draft tasks."""
        restricted_paths: set[str] = set()
        abs_prefixes: list[str] = []
        with self.workspace.db() as connection:
            for row_id, row_body in connection.execute("SELECT id, body FROM tasks"):
                doc = json.loads(row_body)
                if doc.get("operation") != "paper-abstract-draft":
                    continue
                abs_prefixes.append(f"proposals/{row_id}-")
                for req_group in (
                    (doc.get("request") or {}).get("artifacts") or [],
                    ((doc.get("request") or {}).get("revision_context") or {}).get("artifacts") or [],
                ):
                    for art in req_group:
                        if isinstance(art, dict):
                            art_path = str(art.get("path") or "").strip()
                            if art_path:
                                restricted_paths.add(art_path)
                for art in (doc.get("result") or {}).get("artifacts") or []:
                    if isinstance(art, dict):
                        art_path = str(art.get("path") or "").strip()
                        if art_path and _is_restricted_art_path("paper-abstract-draft", art_path):
                            restricted_paths.add(art_path)
                for att in doc.get("attempts") or []:
                    if isinstance(att, dict) and isinstance(att.get("result"), dict):
                        for art in att["result"].get("artifacts") or []:
                            if isinstance(art, dict):
                                art_path = str(art.get("path") or "").strip()
                                if art_path and _is_restricted_art_path("paper-abstract-draft", art_path):
                                    restricted_paths.add(art_path)
        return restricted_paths, tuple(abs_prefixes)

    @staticmethod
    def redact_action_for_read(action: dict) -> dict:
        """Return a copy of action with unredacted restricted text stripped for read paths."""
        copy = deepcopy(action)
        pkt = copy.get("packet")
        if not isinstance(pkt, dict):
            return copy
        tasks_list = pkt.get("tasks")
        if not isinstance(tasks_list, list):
            return copy
        include_restricted = bool(pkt.get("include_restricted_sources", False))
        placeholder = _REDACTED_LOCAL_DELIVERY if include_restricted else _REDACTED_EXTERNAL_RECEIPT
        for t_entry in tasks_list:
            if not isinstance(t_entry, dict):
                continue
            op = t_entry.get("operation")
            req = t_entry.get("request")
            if isinstance(req, dict):
                if op == "paper-abstract-draft" and isinstance(req.get("revision_instruction"), str):
                    if not _is_already_redacted(req["revision_instruction"]):
                        req["revision_instruction"] = placeholder
                rd = req.get("research_draft")
                if isinstance(rd, dict) and isinstance(rd.get("source_pack"), dict) and "text" in rd["source_pack"]:
                    if not _is_already_redacted(rd["source_pack"]["text"]):
                        rd["source_pack"]["text"] = placeholder
                rc = req.get("revision_context")
                if isinstance(rc, dict) and "prose" in rc and rc["prose"] is not None:
                    if not _is_already_redacted(rc["prose"]):
                        rc["prose"] = placeholder
            res = t_entry.get("result")
            if isinstance(res, dict) and op == "paper-abstract-draft" and res.get("prose") is not None:
                if not _is_already_redacted(res["prose"]):
                    res["prose"] = placeholder
            attempts = t_entry.get("attempts")
            if isinstance(attempts, list):
                for att in attempts:
                    if not isinstance(att, dict):
                        continue
                    att_dec = att.get("decision")
                    if op == "paper-abstract-draft" and isinstance(att_dec, dict) and att_dec.get("rationale") is not None:
                        if not _is_already_redacted(att_dec["rationale"]):
                            att_dec["rationale"] = placeholder
                    att_res = att.get("result")
                    if op == "paper-abstract-draft" and isinstance(att_res, dict) and att_res.get("prose") is not None:
                        if not _is_already_redacted(att_res["prose"]):
                            att_res["prose"] = placeholder
        return copy

    @staticmethod
    def _verify_approved_decision_binding(action: dict) -> None:
        """Verify at least one recorded human accept decision matches the current action_hash."""
        decisions = action.get("decisions")
        expected_hash = action.get("action_hash")
        if not isinstance(decisions, list) or not any(
            isinstance(dec, dict)
            and dec.get("gate") == "local_delivery"
            and dec.get("decision") == "accept"
            and dec.get("affected_action_hash") == expected_hash
            for dec in decisions
        ):
            raise WorkspaceError("Action approval decision does not match current packet hash", "stale_decision")

    def get(self, action_id: str, db=None) -> dict:
        if db is None:
            with self.workspace.db() as connection:
                return self.get(action_id, connection)
        row = db.execute("SELECT body FROM actions WHERE id=?", (action_id,)).fetchone()
        if row is None:
            raise WorkspaceError("Unknown action", "not_found")
        return json.loads(row[0])

    def _save(self, db, action):
        action["updated_at"] = now()
        db.execute("UPDATE actions SET body=? WHERE id=?", (encoded(action), action["id"]))

    def prepare_delivery(
        self,
        project_id: str,
        *,
        task_ids: list[str],
        include_restricted_sources: bool = False,
    ) -> dict:
        if not isinstance(include_restricted_sources, bool):
            raise WorkspaceError("include_restricted_sources must be a boolean", "invalid_request")
        if not isinstance(task_ids, list) or not task_ids or len(set(task_ids)) != len(task_ids):
            raise WorkspaceError("Delivery requires distinct accepted task IDs")
        project = self.workspace.project(project_id)
        tasks = TaskService(self.workspace)
        selected = [tasks.get(task_id) for task_id in task_ids]
        for task in selected:
            if task["project_id"] != project_id or task["status"] != "completed" or task["result"]["semantic_acceptance"] != "accept":
                raise WorkspaceError("Only human-accepted tasks from this project can be delivered", "acceptance_required")
            tasks.check_inputs(task)
            try:
                tasks._check_output_artifacts(task)
            except WorkspaceError as exc:
                msg = str(exc)
                if msg.startswith("Candidate changed"):
                    raise WorkspaceError("Accepted candidate changed", "stale_candidate") from exc
                raise
            binding_reasons = [
                r
                for r in task.get("freshness", {}).get("reasons", [])
                if r.get("code") == "proposal-binding-changed"
            ]
            if binding_reasons:
                raise WorkspaceError(binding_reasons[0]["message"], "stale_candidate")
        files = {}
        restricted_local_receipts = {}
        origin_restricted, abs_prefixes = self._workspace_restricted_abstract_paths()
        for task in selected:
            op = task.get("operation")
            for item in task["result"]["artifacts"]:
                path, checksum = item["path"], item["sha256"]
                resolved_path = safe_path(self.workspace.root, path, exists=True)
                if file_hash(resolved_path) != checksum:
                    raise WorkspaceError("Accepted candidate changed", "stale_candidate")
                is_restricted = _is_origin_restricted(path, op, origin_restricted, abs_prefixes)
                if is_restricted:
                    restricted_local_receipts[path] = checksum
                    if not include_restricted_sources:
                        continue
                if path in files and files[path] != checksum:
                    raise WorkspaceError("Accepted tasks refer to conflicting candidate revisions", "stale_candidate")
                files[path] = checksum
        if not files:
            raise WorkspaceError("Register exact candidate files in the accepted task result before delivery", "candidate_required")
        # Delivery is an accepted proposal handoff, not a claim that the public
        # skill's manuscript release checks have all passed.
        long_redaction = _REDACTED_LOCAL_DELIVERY if include_restricted_sources else _REDACTED_EXTERNAL_RECEIPT
        short_redaction = _REDACTED_LOCAL_DELIVERY if include_restricted_sources else _REDACTED_EXTERNAL
        sanitized_tasks: list[dict] = []
        for item in selected:
            op = item.get("operation")
            req = item.get("request") or {}
            sanitized_req: dict = {
                key: deepcopy(req[key])
                for key in ("skill", "topic", "revision")
                if key in req
            }
            if "revision_instruction" in req:
                sanitized_req["revision_instruction"] = (
                    short_redaction
                    if op == "paper-abstract-draft"
                    else deepcopy(req["revision_instruction"])
                )
            if isinstance(req.get("artifacts"), list):
                kept_req_arts: list[dict] = []
                for art in req["artifacts"]:
                    if not isinstance(art, dict):
                        continue
                    art_path = str(art.get("path") or "").strip()
                    art_sha = str(art.get("sha256") or "").strip()
                    is_res_art = bool(art_path) and _is_origin_restricted(art_path, op, origin_restricted, abs_prefixes)
                    if is_res_art and art_sha and include_restricted_sources:
                        restricted_local_receipts.setdefault(art_path, art_sha)
                    if include_restricted_sources or not is_res_art:
                        kept_req_arts.append(deepcopy(art))
                sanitized_req["artifacts"] = kept_req_arts
            if isinstance(req.get("research_draft"), dict):
                rd_copy = {
                    k: deepcopy(v)
                    for k, v in req["research_draft"].items()
                    if k != "source_pack"
                }
                if isinstance(req["research_draft"].get("source_pack"), dict):
                    sp_copy = deepcopy(req["research_draft"]["source_pack"])
                    if "text" in sp_copy:
                        sp_copy["text"] = long_redaction
                    rd_copy["source_pack"] = sp_copy
                sanitized_req["research_draft"] = rd_copy
            if isinstance(req.get("revision_context"), dict):
                rc = req["revision_context"]
                rc_copy: dict = {}
                if "reviewed_action_hash" in rc:
                    rc_copy["reviewed_action_hash"] = rc["reviewed_action_hash"]
                if "prose" in rc:
                    rc_copy["prose"] = long_redaction
                if isinstance(rc.get("artifacts"), list):
                    kept_rc_arts: list[dict] = []
                    for art in rc["artifacts"]:
                        if not isinstance(art, dict):
                            continue
                        art_path = str(art.get("path") or "").strip()
                        art_sha = str(art.get("sha256") or "").strip()
                        is_res_art = bool(art_path) and _is_origin_restricted(art_path, op, origin_restricted, abs_prefixes)
                        if is_res_art and art_sha and include_restricted_sources:
                            restricted_local_receipts.setdefault(art_path, art_sha)
                        if include_restricted_sources or not is_res_art:
                            kept_rc_arts.append(deepcopy(art))
                    rc_copy["artifacts"] = kept_rc_arts
                sanitized_req["revision_context"] = rc_copy
            res = item.get("result") or {}
            kept_res_arts: list[dict] = []
            for art in (res.get("artifacts") or []):
                if not isinstance(art, dict):
                    continue
                art_path = str(art.get("path") or "").strip()
                is_res_art = bool(art_path) and _is_origin_restricted(art_path, op, origin_restricted, abs_prefixes)
                if include_restricted_sources or not is_res_art:
                    kept_res_arts.append(deepcopy(art))
            sanitized_res = {
                "semantic_acceptance": res.get("semantic_acceptance"),
                "prose": (
                    long_redaction
                    if op == "paper-abstract-draft"
                    else res.get("prose")
                ),
                "artifacts": kept_res_arts,
            }
            sanitized_attempts = []
            for att in item.get("attempts") or []:
                if not isinstance(att, dict):
                    continue
                att_res = att.get("result") or {}
                att_dec = deepcopy(att.get("decision"))
                if op == "paper-abstract-draft" and isinstance(att_dec, dict) and "rationale" in att_dec:
                    att_dec["rationale"] = short_redaction
                sanitized_attempts.append(
                    {
                        "decision": att_dec,
                        "execution_provenance": deepcopy(att.get("execution_provenance")),
                        "result": {
                            "semantic_acceptance": att_res.get("semantic_acceptance"),
                            "prose": (
                                short_redaction
                                if op == "paper-abstract-draft"
                                else att_res.get("prose")
                            ),
                        },
                    }
                )
            sanitized_tasks.append(
                {
                    "id": item.get("id"),
                    "project_id": item.get("project_id"),
                    "operation": op,
                    "mode": item.get("mode"),
                    "status": item.get("status"),
                    "action_hash": item.get("action_hash"),
                    "request": sanitized_req,
                    "result": sanitized_res,
                    "attempts": sanitized_attempts,
                }
            )
        packet = {
            "schema_version": 1,
            "kind": "accepted-proposal-delivery",
            "project": project,
            "tasks": sanitized_tasks,
            "files": files,
            "restricted_local_receipts": restricted_local_receipts,
            "include_restricted_sources": bool(include_restricted_sources),
            "release_authorization": "not_publication_authorization",
        }
        for path, sha256 in files.items():
            if file_hash(safe_path(self.workspace.root, path, exists=True)) != sha256:
                raise WorkspaceError("Accepted candidate changed", "stale_candidate")
        action_hash = digest(packet)
        with self.workspace.db(write=True) as db:
            prior_rejected_actions: list[dict] = []
            for row in db.execute("SELECT body FROM actions WHERE project=? ORDER BY rowid", (project_id,)):
                existing = json.loads(row[0])
                if existing["action_hash"] != action_hash:
                    continue
                if existing.get("status") in {"awaiting_human", "approved", "pending_external_action", "completed"}:
                    return existing
                if existing.get("status") in {"cancelled", "declined"}:
                    last_dec = (existing.get("decisions") or [None])[-1]
                    entry = {
                        "action_id": existing["id"],
                        "status": existing["status"],
                        "updated_at": existing.get("updated_at"),
                        "decision": last_dec.get("decision") if isinstance(last_dec, dict) else None,
                        "rationale": last_dec.get("rationale") if isinstance(last_dec, dict) else None,
                    }
                    if existing.get("recovery_state"):
                        entry["recovery_state"] = existing["recovery_state"]
                    prior_rejected_actions.append(entry)
            action = {
                "id": uuid.uuid4().hex,
                "project_id": project_id,
                "kind": "delivery_bundle",
                "status": "awaiting_human",
                "action_hash": action_hash,
                "packet": packet,
                "decisions": [],
                "receipt": None,
                "updated_at": now(),
            }
            if prior_rejected_actions:
                action["prior_rejected_actions"] = prior_rejected_actions
            db.execute("INSERT INTO actions VALUES (?,?,?)", (action["id"], project_id, encoded(action)))
        return action

    def _verify_current_delivery_policy(self, packet: Any, tasks: TaskService) -> None:
        """Enforce v1.5.0 restriction metadata, origin provenance, and live task parity before approval or ZIP assembly."""
        legacy_msg = "Delivery bundle predates current source-restriction policy; prepare and approve a fresh delivery"
        if not isinstance(packet, dict):
            raise WorkspaceError(legacy_msg, "stale_decision")
        packet_tasks = packet.get("tasks")
        packet_files = packet.get("files")
        if not isinstance(packet_tasks, list) or not isinstance(packet_files, dict):
            raise WorkspaceError(legacy_msg, "stale_decision")
        include_restricted = packet.get("include_restricted_sources")
        restricted_receipts = packet.get("restricted_local_receipts")
        abstract_entries: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for t_entry in packet_tasks:
            if not isinstance(t_entry, dict) or not isinstance(t_entry.get("id"), str) or not t_entry["id"]:
                raise WorkspaceError(legacy_msg, "stale_decision")
            live_task = tasks.get(t_entry["id"])
            live_op = live_task.get("operation")
            if not isinstance(live_op, str) or not live_op or t_entry.get("operation") != live_op:
                raise WorkspaceError(legacy_msg, "stale_decision")
            if live_op == "paper-abstract-draft":
                abstract_entries.append((t_entry, live_task))
        origin_restricted, abs_prefixes = self._workspace_restricted_abstract_paths()
        if not abstract_entries:
            if "include_restricted_sources" in packet and not isinstance(include_restricted, bool):
                raise WorkspaceError(legacy_msg, "stale_decision")
            if "restricted_local_receipts" in packet and not isinstance(restricted_receipts, dict):
                raise WorkspaceError(legacy_msg, "stale_decision")
            if include_restricted is not True:
                for p_file in packet_files.keys():
                    if not isinstance(p_file, str) or _is_origin_restricted(p_file, None, origin_restricted, abs_prefixes):
                        raise WorkspaceError(legacy_msg, "stale_decision")
                for t_entry in packet_tasks:
                    res = t_entry.get("result")
                    if isinstance(res, dict):
                        for art in res.get("artifacts") or []:
                            if isinstance(art, dict) and _is_origin_restricted(str(art.get("path") or ""), None, origin_restricted, abs_prefixes):
                                raise WorkspaceError(legacy_msg, "stale_decision")
                    req = t_entry.get("request")
                    if isinstance(req, dict):
                        for art in req.get("artifacts") or []:
                            if isinstance(art, dict) and _is_origin_restricted(str(art.get("path") or ""), None, origin_restricted, abs_prefixes):
                                raise WorkspaceError(legacy_msg, "stale_decision")
                        rc = req.get("revision_context")
                        if isinstance(rc, dict):
                            for art in rc.get("artifacts") or []:
                                if isinstance(art, dict) and _is_origin_restricted(str(art.get("path") or ""), None, origin_restricted, abs_prefixes):
                                    raise WorkspaceError(legacy_msg, "stale_decision")
            return
        if not isinstance(include_restricted, bool) or not isinstance(restricted_receipts, dict):
            raise WorkspaceError(legacy_msg, "stale_decision")
        if include_restricted:
            return
        for p_file in packet_files.keys():
            if not isinstance(p_file, str) or _is_origin_restricted(p_file, None, origin_restricted, abs_prefixes):
                raise WorkspaceError(legacy_msg, "stale_decision")
        restricted_paths_for_bundle: set[str] = set()
        for t_entry, live_task in abstract_entries:
            for art in (live_task.get("result") or {}).get("artifacts") or []:
                if isinstance(art, dict):
                    art_path = str(art.get("path") or "")
                    if _is_origin_restricted(art_path, "paper-abstract-draft", origin_restricted, abs_prefixes):
                        restricted_paths_for_bundle.add(art_path)
                        if art_path not in restricted_receipts:
                            raise WorkspaceError(legacy_msg, "stale_decision")
            for art in ((live_task.get("request") or {}).get("artifacts") or []):
                if isinstance(art, dict):
                    art_path = str(art.get("path") or "")
                    if _is_origin_restricted(art_path, "paper-abstract-draft", origin_restricted, abs_prefixes):
                        restricted_paths_for_bundle.add(art_path)
            for att in live_task.get("attempts") or []:
                if isinstance(att, dict):
                    att_res = att.get("result")
                    if isinstance(att_res, dict):
                        for art in att_res.get("artifacts") or []:
                            if isinstance(art, dict):
                                art_path = str(art.get("path") or "")
                                if _is_origin_restricted(art_path, "paper-abstract-draft", origin_restricted, abs_prefixes):
                                    restricted_paths_for_bundle.add(art_path)
            t_prefix = f"proposals/{t_entry['id']}-"
            for p_file in packet_files.keys():
                if isinstance(p_file, str) and p_file.startswith(t_prefix) and _is_origin_restricted(p_file, "paper-abstract-draft", origin_restricted, abs_prefixes):
                    restricted_paths_for_bundle.add(p_file)
            res = t_entry.get("result")
            if not isinstance(res, dict):
                raise WorkspaceError(legacy_msg, "stale_decision")
            prose = res.get("prose")
            if prose is not None and (not isinstance(prose, str) or not prose.startswith("[redacted from external delivery")):
                raise WorkspaceError(legacy_msg, "stale_decision")
            for art in res.get("artifacts") or []:
                if isinstance(art, dict) and _is_origin_restricted(str(art.get("path") or ""), "paper-abstract-draft", origin_restricted, abs_prefixes):
                    raise WorkspaceError(legacy_msg, "stale_decision")
            req = t_entry.get("request")
            if isinstance(req, dict):
                for art in req.get("artifacts") or []:
                    if isinstance(art, dict) and _is_origin_restricted(str(art.get("path") or ""), "paper-abstract-draft", origin_restricted, abs_prefixes):
                        raise WorkspaceError(legacy_msg, "stale_decision")
                rd = req.get("research_draft")
                if isinstance(rd, dict) and isinstance(rd.get("source_pack"), dict) and "text" in rd["source_pack"]:
                    sp_txt = rd["source_pack"]["text"]
                    if not isinstance(sp_txt, str) or not sp_txt.startswith("[redacted from external delivery"):
                        raise WorkspaceError(legacy_msg, "stale_decision")
                rc = req.get("revision_context")
                if isinstance(rc, dict):
                    if "prose" in rc and (
                        not isinstance(rc["prose"], str) or not rc["prose"].startswith("[redacted from external delivery")
                    ):
                        raise WorkspaceError(legacy_msg, "stale_decision")
                    for art in rc.get("artifacts") or []:
                        if isinstance(art, dict) and _is_origin_restricted(str(art.get("path") or ""), "paper-abstract-draft", origin_restricted, abs_prefixes):
                            raise WorkspaceError(legacy_msg, "stale_decision")
            for att in t_entry.get("attempts") or []:
                if not isinstance(att, dict):
                    continue
                att_res = att.get("result")
                if isinstance(att_res, dict) and att_res.get("prose") is not None:
                    if not isinstance(att_res["prose"], str) or not att_res["prose"].startswith("[redacted from external delivery"):
                        raise WorkspaceError(legacy_msg, "stale_decision")
        for path in packet_files.keys():
            if path in restricted_paths_for_bundle:
                raise WorkspaceError(legacy_msg, "stale_decision")

    def decide(self, action_id, *, outcome, actor, rationale, action_hash, proof=None):
        if proof is not _LOCAL_HUMAN:
            raise WorkspaceError("Delivery requires a local human decision", "human_required")
        if outcome not in {"accept", "decline", "cancel"} or not isinstance(actor, str) or not actor.strip() or not isinstance(rationale, str) or not rationale.strip():
            raise WorkspaceError("Invalid action decision")
        with self.workspace.db(write=True) as db:
            action = self.get(action_id, db)
            pkt = action.get("packet")
            if (
                action["status"] != "awaiting_human"
                or action["action_hash"] != action_hash
                or not isinstance(pkt, dict)
                or digest(pkt) != action.get("action_hash")
            ):
                raise WorkspaceError("Action decision is stale", "stale_decision")
            if outcome == "accept":
                self._verify_current_delivery_policy(pkt, TaskService(self.workspace))
            action["decisions"].append({"gate": "local_delivery", "actor": actor, "decision": outcome, "timestamp": now(), "rationale": rationale, "affected_action_hash": action_hash})
            action["status"] = {"accept": "approved", "decline": "declined", "cancel": "cancelled"}[outcome]
            self._save(db, action)
        return action

    def _payload(self, action):
        pkt = action.get("packet")
        if not isinstance(pkt, dict) or digest(pkt) != action.get("action_hash"):
            raise WorkspaceError("Action packet digest mismatch", "stale_decision")
        tasks = TaskService(self.workspace)
        self._verify_current_delivery_policy(pkt, tasks)
        self._verify_approved_decision_binding(action)
        for task in pkt["tasks"]:
            current = tasks.get(task["id"])
            if current["action_hash"] != task["action_hash"] or current["status"] != "completed":
                raise WorkspaceError("Accepted task revision is stale", "stale_decision")
            tasks.check_inputs(current)
            try:
                tasks._check_output_artifacts(current)
            except WorkspaceError as exc:
                msg = str(exc)
                if msg.startswith("Candidate changed"):
                    raise WorkspaceError("Accepted candidate changed", "stale_candidate") from exc
                raise
        for path, sha256 in (pkt.get("restricted_local_receipts") or {}).items():
            resolved = safe_path(self.workspace.root, path, exists=True)
            if file_hash(resolved) != sha256:
                raise WorkspaceError("Restricted local source changed", "stale_candidate")
        origin_restricted, abs_prefixes = self._workspace_restricted_abstract_paths()
        include_restricted = bool(pkt.get("include_restricted_sources", False))
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_STORED) as archive:
            materials = {"delivery.json": (encoded(pkt) + "\n").encode("utf-8")}
            total = 0
            for path, sha256 in pkt["files"].items():
                if not include_restricted and _is_origin_restricted(path, None, origin_restricted, abs_prefixes):
                    raise WorkspaceError("Delivery bundle predates current source-restriction policy; prepare and approve a fresh delivery", "stale_decision")
                source = safe_path(self.workspace.root, path, exists=True)
                with source.open("rb") as source_stream:
                    raw = source_stream.read(100_000_000 - total + 1)
                total += len(raw)
                if total > 100_000_000:
                    raise WorkspaceError("Delivery exceeds 100 MB; use a narrower bundle")
                if hashlib.sha256(raw).hexdigest() != sha256:
                    raise WorkspaceError("Accepted candidate changed", "stale_candidate")
                materials["candidates/" + path] = raw
            for name, raw in sorted(materials.items()):
                archive.writestr(zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0)), raw)
        return stream.getvalue()

    def _write_delivery_atomically(self, action_id: str, target: Path, payload: bytes, expected: str) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            if target.is_file() and not target.is_symlink() and file_hash(target) == expected:
                return
            raise WorkspaceError("Delivery target already exists with unexpected contents; investigate without overwriting", "conflict")
        staging = safe_path(self.workspace.root, target.parent / f".{action_id}.{uuid.uuid4().hex}.part")
        try:
            with staging.open("xb") as output:
                output.write(payload)
                output.flush()
                os.fsync(output.fileno())
            if file_hash(staging) != expected:
                raise WorkspaceError("Staged delivery failed checksum verification", "conflict")
            if os.name == "nt":
                import ctypes

                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel32.MoveFileExW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32]
                kernel32.MoveFileExW.restype = ctypes.c_int
                if not kernel32.MoveFileExW(str(staging), str(target), 0):
                    err = ctypes.get_last_error()
                    if err in (80, 183):
                        if target.is_file() and not target.is_symlink() and file_hash(target) == expected:
                            return
                        raise WorkspaceError("Delivery target already exists with unexpected contents; investigate without overwriting", "conflict")
                    raise ctypes.WinError(err)
            else:
                try:
                    os.link(staging, target)
                except FileExistsError as exc:
                    if target.is_file() and not target.is_symlink() and file_hash(target) == expected:
                        return
                    raise WorkspaceError("Delivery target already exists with unexpected contents; investigate without overwriting", "conflict") from exc
                os.unlink(staging)
        finally:
            staging.unlink(missing_ok=True)

    def execute(self, action_id):
        with self._action_lock(action_id):
            action = self.get(action_id)
            if action["status"] == "completed":
                return self.reconcile(action_id)
            if action["status"] != "approved":
                raise WorkspaceError("Action is not approved or needs reconciliation; no replay", "invalid_transition")
            payload = self._payload(action)
            target = safe_path(self.workspace.root, f".research/deliveries/{action_id}.zip")
            expected = hashlib.sha256(payload).hexdigest()
            if target.exists() and (not target.is_file() or file_hash(target) != expected):
                raise WorkspaceError("Delivery target already exists with unexpected contents; investigate without overwriting", "conflict")
            with self.workspace.db(write=True) as db:
                current = self.get(action_id, db)
                if current["status"] != "approved":
                    raise WorkspaceError("Another executor claimed this action", "conflict")
                current_pkt = current.get("packet")
                if not isinstance(current_pkt, dict) or digest(current_pkt) != current.get("action_hash"):
                    raise WorkspaceError("Action packet digest mismatch", "stale_decision")
                self._verify_approved_decision_binding(current)
                current.update(status="pending_external_action", expected_sha256=expected, output_path=target.relative_to(self.workspace.root).as_posix())
                self._save(db, current)
            self._write_delivery_atomically(action_id, target, payload, expected)
            return self.reconcile(action_id)

    @staticmethod
    def _inspect_delivery_zip_entries(
        zip_path: Path, *, max_entries: int = _MAX_ZIP_PREVIEW_ENTRIES
    ) -> tuple[list[dict[str, object]], int]:
        entries: list[dict[str, object]] = []
        total_entries = 0
        try:
            with zipfile.ZipFile(zip_path, "r") as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    raw_name = str(info.filename or "")
                    if not raw_name or "\\" in raw_name or raw_name.startswith("/") or ":" in raw_name:
                        raise WorkspaceError("Delivery ZIP contains unsafe entry path", "unsafe_path")
                    rel_parts = PurePosixPath(raw_name).parts
                    if any(part in ("", ".", "..") for part in rel_parts):
                        raise WorkspaceError("Delivery ZIP contains unsafe entry path", "unsafe_path")
                    rel_name = "/".join(rel_parts)
                    total_entries += 1
                    if len(entries) < max_entries:
                        entries.append({"name": rel_name, "size": int(info.file_size)})
        except (zipfile.BadZipFile, OSError) as exc:
            raise WorkspaceError("Delivery archive is invalid or unreadable", "invalid_archive") from exc
        return entries, total_entries

    def preview_delivery(self, project_id: str, action_id: str) -> dict:
        """Return bounded, relative-only ZIP entry metadata for a verified delivery action."""
        self.workspace.project(project_id)
        action = self.get(action_id)
        if action.get("project_id") != project_id:
            raise WorkspaceError("Unknown action for this project", "not_found")
        output_rel = action.get("output_path")
        expected = action.get("expected_sha256")
        if (
            action.get("status") != "completed"
            or not isinstance(action.get("receipt"), dict)
            or not isinstance(output_rel, str)
            or not output_rel.endswith(".zip")
            or not isinstance(expected, str)
        ):
            raise WorkspaceError(
                "ZIP preview is available only for completed verified delivery actions",
                "invalid_transition",
            )
        target = safe_path(self.workspace.root, output_rel)
        if not target.is_file() or file_hash(target) != expected:
            raise WorkspaceError(
                "Delivery ZIP is missing or failed checksum verification",
                "reconcile_required",
            )
        entries, total_entries = self._inspect_delivery_zip_entries(target)
        return {
            "ok": True,
            "action_id": action_id,
            "entries": entries,
            "total_entries": total_entries,
        }

    def reconcile(self, action_id):
        with self._action_lock(action_id):
            with self.workspace.db(write=True) as db:
                action = self.get(action_id, db)
                if action["status"] not in {"pending_external_action", "completed"}:
                    raise WorkspaceError("No dispatched action to reconcile", "invalid_transition")
                target = safe_path(self.workspace.root, action["output_path"])
                if not target.is_file() or file_hash(target) != action["expected_sha256"]:
                    raise WorkspaceError("Delivery outcome is incomplete or changed; preserve files and investigate. No replay.", "reconcile_required")
                action["status"] = "completed"
                if action["receipt"] is None:
                    entries, total_entries = self._inspect_delivery_zip_entries(target)
                    action["receipt"] = {
                        "path": action["output_path"],
                        "sha256": action["expected_sha256"],
                        "verified_at": now(),
                        "entries": entries,
                        "total_entries": total_entries,
                    }
                self._save(db, action)
            return action

    def recover(self, action_id: str, *, resolution: str = "inspect") -> dict:
        if resolution not in {"inspect", "retry", "abandon"}:
            raise WorkspaceError("Recovery resolution must be inspect, retry, or abandon", "invalid_request")
        with self._action_lock(action_id):
            action = self.get(action_id)
            if action["status"] != "pending_external_action":
                raise WorkspaceError("Only pending_external_action deliveries require recovery", "invalid_transition")
            output_rel = action.get("output_path") or f".research/deliveries/{action_id}.zip"
            deliveries_dir = safe_path(self.workspace.root, Path(output_rel).parent)
            cleaned_parts: list[str] = []
            if deliveries_dir.is_dir():
                prefix = f".{action_id}."
                for child in sorted(deliveries_dir.iterdir(), key=lambda p: p.name):
                    if child.name.startswith(prefix) and child.name.endswith(".part") and not child.is_symlink() and child.is_file():
                        child.unlink(missing_ok=True)
                        cleaned_parts.append(child.name)
            expected = action.get("expected_sha256")
            target: Path | None = None
            try:
                target = safe_path(self.workspace.root, output_rel)
                if not target.exists():
                    state_kind = "missing_output"
                elif target.is_file() and file_hash(target) == expected:
                    state_kind = "complete_matching"
                else:
                    state_kind = "corrupt_or_conflicting_output"
            except WorkspaceError:
                state_kind = "corrupt_or_conflicting_output"

            event = {
                "resolution": resolution,
                "state_kind": state_kind,
                "cleaned_part_files": cleaned_parts,
                "timestamp": now(),
            }

            if state_kind == "complete_matching":
                if resolution == "abandon":
                    raise WorkspaceError("Delivery output is already complete and matches expected checksum; inspect instead", "conflict")
                self.reconcile(action_id)
                with self.workspace.db(write=True) as db:
                    current = self.get(action_id, db)
                    current["recovery_state"] = "complete_matching"
                    current.setdefault("recovery_history", []).append(event)
                    self._save(db, current)
                    return current

            if state_kind == "missing_output" and resolution == "retry":
                payload = self._payload(action)
                recomputed = hashlib.sha256(payload).hexdigest()
                if recomputed != expected:
                    raise WorkspaceError("Delivery payload digest changed since dispatch; abandon and prepare a fresh delivery", "stale_decision")
                assert target is not None
                with self.workspace.db(write=True) as db:
                    current = self.get(action_id, db)
                    if current["status"] != "pending_external_action":
                        raise WorkspaceError("Action state changed concurrently", "conflict")
                    current["recovery_state"] = "retrying_missing_output"
                    current.setdefault("recovery_history", []).append(event)
                    self._save(db, current)
                self._write_delivery_atomically(action_id, target, payload, recomputed)
                self.reconcile(action_id)
                with self.workspace.db(write=True) as db:
                    current = self.get(action_id, db)
                    current["recovery_state"] = "complete_matching"
                    self._save(db, current)
                    return current

            if state_kind == "corrupt_or_conflicting_output" and resolution == "retry":
                raise WorkspaceError("Cannot retry while a corrupt or conflicting delivery output exists; inspect or abandon instead", "conflict")

            with self.workspace.db(write=True) as db:
                current = self.get(action_id, db)
                if current["status"] != "pending_external_action":
                    raise WorkspaceError("Action state changed concurrently", "conflict")
                current.setdefault("recovery_history", []).append(event)
                if resolution == "abandon":
                    current["recovery_state"] = f"abandoned_{state_kind}"
                    current["status"] = "cancelled"
                else:
                    current["recovery_state"] = state_kind
                self._save(db, current)
                return current
