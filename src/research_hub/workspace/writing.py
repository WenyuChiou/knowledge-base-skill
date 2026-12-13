"""Explicitly configured public skill bundle; no copied scientific rules."""

from __future__ import annotations

import contextlib
import copy
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import stat
import tempfile
import threading
import uuid

from research_hub.locks import file_lock
from .core import WorkspaceError, atomic_json, file_hash, resolve_project_paper_authority, safe_path
from ._source_storage import reference as storage_reference, current_hash, coverage as storage_coverage


PREFIX = "skills/academic-writing-skills/"
MANUSCRIPT_ROLES = {"main_manuscript", "supplement", "reviewer_response"}
SCRIPTS = {
    "state": "audit_manuscript_state.py", "consistency": "audit_text_consistency.py",
    "prose": "audit_prose_patterns.py", "candidate": "audit_candidate_text.py",
    "docx": "audit_docx_structure.py", "regression": "run_regression_tests.py",
}
DOCX_MODES = frozenset({"default", "clean-submission", "clean-labeled", "track-changes"})
LEDGER_ACTIONS = frozenset({"init", "sync", "record-rule"})
TRIAD_STAGES = frozenset({"working-draft", "final"})
PASS_MODES = frozenset({"plan", "draft", "revise", "proofread", "review"})
VERIFICATION_MODES = frozenset({"auto", "strict_preservation", "curated_salience"})
CHECK_STAGES = frozenset({"draft", "revision", "submission"})
APPLY_DOCX_MODES = frozenset({"track-changes", "clean-replace"})


def check_alignment(workspace, project_id: str, state: dict) -> None:
    """Refuse stale binding without rewriting public manuscript authority."""
    if (not isinstance(state, dict) or not isinstance(state.get("project"), dict)
            or state["project"].get("id") != project_id):
        raise WorkspaceError("Manuscript state belongs to another project", "stale_alignment")
    artifacts = state.get("artifacts")
    contract = state.get("contract")
    if (not isinstance(artifacts, list) or not isinstance(contract, dict)
            or not isinstance(contract.get("questions"), list)
            or any(not isinstance(a, dict) or any(not isinstance(a.get(k), str) for k in ("id", "path", "role", "status")) for a in artifacts)
            or any(not isinstance(q, dict) or any(not isinstance(q.get(k), str) for k in ("id", "text")) for q in contract["questions"])):
        raise WorkspaceError("Malformed manuscript alignment; original state preserved", "stale_alignment")
    expected = {(a["id"], a["path"], a["role"]) for a in workspace.artifacts(project_id) if a["role"] in MANUSCRIPT_ROLES}
    actual = {(a.get("id"), a.get("path"), a.get("role")) for a in state.get("artifacts", []) if a.get("status") == "ACTIVE"}
    sources = state.get("authority_sources", [])
    if not isinstance(sources, list) or any(not isinstance(s, dict) or not isinstance(s.get("id"), str) for s in sources):
        raise WorkspaceError("Malformed manuscript authority sources", "stale_alignment")
    sources_by_id = {s["id"]: s for s in sources}
    for artifact in workspace.artifacts(project_id):
        if artifact["role"] not in MANUSCRIPT_ROLES:
            source = sources_by_id.get(artifact["id"], {})
            if (source.get("path_or_reference") != storage_reference(artifact) or not isinstance(source.get("scope"), list)
                    or artifact["role"] not in source["scope"]):
                raise WorkspaceError("Manuscript research authority alignment is stale; review existing state explicitly", "stale_alignment")
    questions = {(r["id"], r["data"]["text"]) for r in workspace.records(project_id) if r["kind"] == "question"}
    bound_questions = {(q.get("id"), q.get("text")) for q in state.get("contract", {}).get("questions", [])}
    if expected != actual or not questions.issubset(bound_questions):
        raise WorkspaceError("Manuscript alignment is stale. Review manuscript_state.json against project show, explicitly update intended artifact IDs/paths and questions, then bind again. Existing authority was preserved.", "stale_alignment")
    if "paper_authority" in state:
        recorded_pa = state.get("paper_authority")
        if not isinstance(recorded_pa, dict):
            raise WorkspaceError("Malformed manuscript paper authority", "stale_alignment")
        current_pa = resolve_project_paper_authority(
            workspace.root,
            project_id,
            project_meta=workspace.project(project_id),
            multi_project=len(workspace.list_projects()) > 1,
        )
        if (
            recorded_pa.get("scope") != current_pa.get("scope")
            or recorded_pa.get("status") != current_pa.get("status")
            or recorded_pa.get("relative_path") != current_pa.get("relative_path")
            or (recorded_pa.get("files") or {}) != (current_pa.get("files") or {})
        ):
            raise WorkspaceError("Manuscript .paper/ authority changed; review and rebind manuscript state.", "stale_alignment")


_VERIFIED_ADAPTER_CACHE_LOCK = threading.Lock()
_VERIFIED_ADAPTER_CACHE_MAX_SIZE = 16
_VERIFIED_ADAPTER_CACHE: dict[Path, tuple[tuple[object, ...], dict, str, str]] = {}


def _collect_scripts_py_stats(root: Path) -> tuple[tuple[str, int, int], ...]:
    scripts_dir = safe_path(root, PREFIX + "scripts")
    if not scripts_dir.is_dir():
        raise WorkspaceError("Missing writing script directory", "adapter_invalid")
    entries: list[tuple[str, int, int]] = []
    for script in scripts_dir.rglob("*.py"):
        rel = script.relative_to(root).as_posix()
        checked = safe_path(root, rel, exists=True)
        st = checked.lstat()
        if not stat.S_ISREG(st.st_mode):
            raise WorkspaceError("Writing script must be a regular file", "adapter_invalid")
        entries.append((rel, st.st_mtime_ns, st.st_size))
    entries.sort()
    return tuple(entries)


class WritingAdapter:
    def __init__(self, root=None):
        configured = str(root or os.environ.get("RESEARCH_HUB_WRITING_ADAPTER", "")).strip()
        if not configured:
            raise WorkspaceError("Configure a trusted public writing bundle with RESEARCH_HUB_WRITING_ADAPTER", "adapter_unavailable")
        original = Path(configured).expanduser().absolute()
        if original.is_symlink() or (original.exists() and getattr(original.lstat(), "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)):
            raise WorkspaceError("Writing bundle root must not be a symlink", "unsafe_path")
        self.root = original.resolve()
        manifest_path = safe_path(self.root, "adapter.json", exists=True)
        manifest_stat = manifest_path.lstat()
        if not stat.S_ISREG(manifest_stat.st_mode):
            raise WorkspaceError("Writing adapter manifest must be a regular file", "adapter_invalid")

        with _VERIFIED_ADAPTER_CACHE_LOCK:
            cached = _VERIFIED_ADAPTER_CACHE.get(self.root)
        if cached is not None:
            cached_key, cached_manifest, cached_template_path, cached_sha256 = cached
            if (
                cached_key[0] == self.root
                and cached_key[1] == manifest_stat.st_mtime_ns
                and cached_key[2] == manifest_stat.st_size
            ):
                try:
                    cached_files = cached_manifest.get("files", {})
                    file_stats: list[tuple[str, int, int]] = []
                    for relative in sorted(cached_files):
                        fpath = safe_path(self.root, relative, exists=True)
                        st = fpath.lstat()
                        if not stat.S_ISREG(st.st_mode):
                            raise WorkspaceError("Adapter file must be a regular file", "adapter_invalid")
                        file_stats.append((relative, st.st_mtime_ns, st.st_size))
                    scripts_stats = _collect_scripts_py_stats(self.root)
                    current_key = (
                        self.root,
                        manifest_stat.st_mtime_ns,
                        manifest_stat.st_size,
                        tuple(file_stats),
                        scripts_stats,
                    )
                    if current_key == cached_key:
                        self.manifest = copy.deepcopy(cached_manifest)
                        self.template_path = cached_template_path
                        self.sha256 = cached_sha256
                        return
                except (WorkspaceError, OSError, ValueError):
                    pass
            with _VERIFIED_ADAPTER_CACHE_LOCK:
                if _VERIFIED_ADAPTER_CACHE.get(self.root) is cached:
                    _VERIFIED_ADAPTER_CACHE.pop(self.root, None)

        self.manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if (not isinstance(self.manifest, dict) or self.manifest.get("schema_version") != 1
                or self.manifest.get("id") != "academic-writing-skills"
                or not isinstance(self.manifest.get("adapter_version"), str)
                or not isinstance(self.manifest.get("operations"), dict)
                or any(not isinstance(value, dict) for value in self.manifest["operations"].values())
                or not isinstance(self.manifest.get("entrypoints"), dict)):
            raise WorkspaceError("Unsupported writing adapter contract", "adapter_invalid")
        files = self.manifest.get("files")
        if not isinstance(files, dict) or not files:
            raise WorkspaceError("Writing adapter has no verified files", "adapter_invalid")
        if any(not isinstance(relative, str) or Path(relative).is_absolute() or "\\" in relative for relative in files):
            raise WorkspaceError("Adapter paths must be relative portable paths", "adapter_invalid")
        verified_file_stats: list[tuple[str, int, int]] = []
        for relative, expected in sorted(files.items()):
            fpath = safe_path(self.root, relative, exists=True)
            st = fpath.lstat()
            if not stat.S_ISREG(st.st_mode):
                raise WorkspaceError("Adapter file must be a regular file", "adapter_invalid")
            if file_hash(fpath) != expected:
                raise WorkspaceError(f"Writing bundle changed: {relative}", "adapter_changed")
            verified_file_stats.append((relative, st.st_mtime_ns, st.st_size))
        for name, script in SCRIPTS.items():
            expected = PREFIX + "scripts/" + script
            if self.manifest.get("operations", {}).get(name, {}).get("script") != expected or expected not in files:
                raise WorkspaceError("Writing adapter operation does not match the supported public contract", "adapter_invalid")
        self.template_path = PREFIX + "assets/manuscript_state_template.json"
        if self.manifest.get("entrypoints", {}).get("state_template") != self.template_path or self.template_path not in files:
            raise WorkspaceError("Missing public manuscript state template", "adapter_invalid")
        self.sha256 = file_hash(manifest_path)
        scripts_stats = _collect_scripts_py_stats(self.root)
        for relative, _, _ in scripts_stats:
            if relative not in files:
                raise WorkspaceError("Unverified Python file in writing script directory", "adapter_invalid")
        verified_key = (
            self.root,
            manifest_stat.st_mtime_ns,
            manifest_stat.st_size,
            tuple(verified_file_stats),
            scripts_stats,
        )
        with _VERIFIED_ADAPTER_CACHE_LOCK:
            if self.root in _VERIFIED_ADAPTER_CACHE:
                _VERIFIED_ADAPTER_CACHE.pop(self.root, None)
            _VERIFIED_ADAPTER_CACHE[self.root] = (
                verified_key,
                copy.deepcopy(self.manifest),
                self.template_path,
                self.sha256,
            )
            while len(_VERIFIED_ADAPTER_CACHE) > _VERIFIED_ADAPTER_CACHE_MAX_SIZE:
                oldest_key = next(iter(_VERIFIED_ADAPTER_CACHE))
                _VERIFIED_ADAPTER_CACHE.pop(oldest_key, None)

    def instructions(self, skill: str) -> dict[str, str]:
        if skill not in {"academic-writing-skills", "paper-review"}:
            raise WorkspaceError("Unsupported writing skill")
        paths = [f"skills/{skill}/SKILL.md"]
        generic = ("universal-integrity.md", "state-and-authority.md", "lifecycle-and-routing.md",
                   "prose-and-citation-editing.md", "reviewer-red-team-and-release.md", "reviewer-response-workflow.md")
        if skill == "paper-review":
            generic = ("round-calibration.md", "display-notation-provenance.md", "overlay-contract.md")
        paths.extend(f"skills/{skill}/references/{name}" for name in generic)
        result = {}
        for path in paths:
            if path not in self.manifest["files"]:
                raise WorkspaceError("Writing bundle lacks required instructions", "adapter_invalid")
            result[path] = safe_path(self.root, path, exists=True).read_text(encoding="utf-8")
        return result

    def _initial_state(self, workspace, project_id: str) -> dict:
        project = workspace.project(project_id)
        state = json.loads(safe_path(self.root, self.template_path, exists=True).read_text(encoding="utf-8"))
        artifacts = workspace.artifacts(project_id)
        state["project"].update(id=project_id, title=project["title"], archetype=project["archetype"])
        if project.get("contribution_type") is not None:
            state["project"]["contribution_type"] = project["contribution_type"]
        # Manuscript artifacts are documents to edit/audit. Code, data and
        # figures remain authority sources and frozen task inputs, not prose.
        state["artifacts"] = [
            {"id": a["id"], "path": a["path"], "role": a["role"], "status": "ACTIVE",
             "required_for_release": a["role"] in {"main_manuscript", "supplement"}}
            for a in artifacts if a["role"] in MANUSCRIPT_ROLES
        ]
        state["authority_sources"] = [
            {"id": a["id"], "kind": "research_artifact", "path_or_reference": storage_reference(a),
             "scope": [a["role"]], "sha256": a["sha256"], "status": "UNVERIFIED", "last_verified": ""}
            for a in artifacts if a["role"] in {"analysis", "evidence", "figure", "table"}
        ]
        questions = [r for r in workspace.records(project_id) if r["kind"] == "question"]
        state["contract"]["questions"] = [{"id": r["id"], "text": r["data"]["text"], "lock": "SEMANTIC"} for r in questions]
        state["contract"]["task"] = project["goal"]
        state["alignment"] = [
            {"question_id": r["id"], "method": "", "evidence": "", "result": "",
             "interpretation": "", "limitation": "", "contribution": "", "status": "PLANNED"}
            for r in questions
        ]
        state["release"]["candidate_artifact_ids"] = [a["id"] for a in artifacts if a["role"] == "main_manuscript"]
        authority = resolve_project_paper_authority(
            workspace.root,
            project_id,
            project_meta=project,
            multi_project=len(workspace.list_projects()) > 1,
        )
        state["paper_authority"] = {
            "scope": authority["scope"],
            "status": authority["status"],
            "relative_path": authority.get("relative_path"),
            "files": dict(authority.get("files") or {}),
        }
        return state

    def bind(self, workspace, project_id: str) -> Path:
        workspace.project(project_id)
        path = safe_path(workspace.root, workspace.project_dir(project_id) / "manuscript_state.json")
        with file_lock(path):
            if path.exists():
                check_alignment(workspace, project_id, json.loads(path.read_text(encoding="utf-8")))
                return path
            state = self._initial_state(workspace, project_id)
            atomic_json(path, state, replace=False)
        return path

    def rebind(self, workspace, project_id: str) -> dict:
        project = workspace.project(project_id)
        path = safe_path(workspace.root, workspace.project_dir(project_id) / "manuscript_state.json")
        with file_lock(path):
            if not path.exists():
                state = self._initial_state(workspace, project_id)
                check_alignment(workspace, project_id, state)
                atomic_json(path, state, replace=False)
                return {
                    "ok": True,
                    "path": str(path),
                    "state": state,
                    "rebind_summary": {
                        "initialized": True,
                        "added_artifacts": len(state.get("artifacts", [])),
                        "superseded_artifacts": 0,
                        "added_questions": len(state.get("contract", {}).get("questions", [])),
                        "added_authority_sources": len(state.get("authority_sources", [])),
                        "reset_authority_sources": 0,
                        "paper_authority": state.get("paper_authority", {}),
                    },
                }

            state = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(state, dict) or not isinstance(state.get("project"), dict) or state["project"].get("id") != project_id:
                raise WorkspaceError("Manuscript state belongs to another project", "stale_alignment")
            if not isinstance(state.get("contract"), dict) or not isinstance(state.get("artifacts"), list):
                raise WorkspaceError("Malformed manuscript alignment; original state preserved", "stale_alignment")

            # Preserve human/skill-authored contract, alignment, sections, review_rounds, contribution_type.
            state["project"]["title"] = project["title"]
            state["project"]["archetype"] = project["archetype"]
            if project.get("contribution_type") is not None and state["project"].get("contribution_type") is None:
                state["project"]["contribution_type"] = project["contribution_type"]

            active_artifacts = workspace.artifacts(project_id)
            active_ms = {a["id"]: a for a in active_artifacts if a["role"] in MANUSCRIPT_ROLES}
            non_ms = {a["id"]: a for a in active_artifacts if a["role"] not in MANUSCRIPT_ROLES}

            superseded_artifacts = 0
            added_artifacts = 0
            updated_artifacts: list[dict] = []
            seen_ms_ids: set[str] = set()
            for entry in state.get("artifacts", []):
                if not isinstance(entry, dict):
                    raise WorkspaceError("Malformed manuscript artifact entry", "stale_alignment")
                art_id = entry.get("id")
                if art_id in active_ms:
                    art = active_ms[art_id]
                    merged = dict(entry)
                    merged.update(
                        id=art["id"],
                        path=art["path"],
                        role=art["role"],
                        status="ACTIVE",
                        required_for_release=art["role"] in {"main_manuscript", "supplement"},
                    )
                    updated_artifacts.append(merged)
                    seen_ms_ids.add(art_id)
                else:
                    merged = dict(entry)
                    if merged.get("status") == "ACTIVE":
                        merged["status"] = "SUPERSEDED"
                        superseded_artifacts += 1
                    updated_artifacts.append(merged)
            for art_id, art in active_ms.items():
                if art_id not in seen_ms_ids:
                    updated_artifacts.append({
                        "id": art["id"],
                        "path": art["path"],
                        "role": art["role"],
                        "status": "ACTIVE",
                        "required_for_release": art["role"] in {"main_manuscript", "supplement"},
                    })
                    added_artifacts += 1
            state["artifacts"] = updated_artifacts

            existing_sources = state.get("authority_sources", [])
            if not isinstance(existing_sources, list):
                raise WorkspaceError("Malformed manuscript authority sources", "stale_alignment")
            updated_sources: list[dict] = []
            seen_source_ids: set[str] = set()
            added_authority_sources = 0
            reset_authority_sources = 0
            for entry in existing_sources:
                if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
                    raise WorkspaceError("Malformed manuscript authority source entry", "stale_alignment")
                src_id = entry["id"]
                seen_source_ids.add(src_id)
                if src_id in non_ms:
                    art = non_ms[src_id]
                    ref = storage_reference(art)
                    changed = (
                        not art.get("current", False)
                        or entry.get("path_or_reference") != ref
                        or not isinstance(entry.get("scope"), list)
                        or art["role"] not in entry["scope"]
                        or ("sha256" in entry and entry["sha256"] != art["sha256"])
                    )
                    merged = dict(entry)
                    merged["path_or_reference"] = ref
                    merged["scope"] = sorted({*entry.get("scope", []), art["role"]}) if isinstance(entry.get("scope"), list) else [art["role"]]
                    merged["sha256"] = art["sha256"]
                    if changed:
                        merged["status"] = "UNVERIFIED"
                        merged["last_verified"] = ""
                        reset_authority_sources += 1
                    updated_sources.append(merged)
                else:
                    merged = dict(entry)
                    if merged.get("kind") == "research_artifact" and merged.get("status") != "UNVERIFIED":
                        merged["status"] = "UNVERIFIED"
                        merged["last_verified"] = ""
                        reset_authority_sources += 1
                    updated_sources.append(merged)
            for art_id, art in non_ms.items():
                if art_id not in seen_source_ids:
                    updated_sources.append({
                        "id": art["id"],
                        "kind": "research_artifact",
                        "path_or_reference": storage_reference(art),
                        "scope": [art["role"]],
                        "sha256": art["sha256"],
                        "status": "UNVERIFIED",
                        "last_verified": "",
                    })
                    added_authority_sources += 1
            state["authority_sources"] = updated_sources

            contract = state.setdefault("contract", {})
            existing_qs = contract.get("questions")
            if not isinstance(existing_qs, list):
                raise WorkspaceError("Malformed manuscript contract questions", "stale_alignment")
            existing_qs = list(existing_qs)
            existing_q_pairs = {(q.get("id"), q.get("text")) for q in existing_qs if isinstance(q, dict)}
            existing_q_ids = {q.get("id") for q in existing_qs if isinstance(q, dict)}
            alignment = state.get("alignment")
            if not isinstance(alignment, list):
                alignment = []
            else:
                alignment = list(alignment)
            aligned_q_ids = {row.get("question_id") for row in alignment if isinstance(row, dict)}
            added_questions = 0
            for q_rec in [r for r in workspace.records(project_id) if r["kind"] == "question"]:
                pair = (q_rec["id"], q_rec["data"]["text"])
                if pair not in existing_q_pairs:
                    if q_rec["id"] in existing_q_ids:
                        for q_item in existing_qs:
                            if isinstance(q_item, dict) and q_item.get("id") == q_rec["id"]:
                                q_item["text"] = q_rec["data"]["text"]
                    else:
                        existing_qs.append({"id": q_rec["id"], "text": q_rec["data"]["text"], "lock": "SEMANTIC"})
                        existing_q_ids.add(q_rec["id"])
                    if q_rec["id"] not in aligned_q_ids:
                        alignment.append({
                            "question_id": q_rec["id"],
                            "method": "",
                            "evidence": "",
                            "result": "",
                            "interpretation": "",
                            "limitation": "",
                            "contribution": "",
                            "status": "PLANNED",
                        })
                        aligned_q_ids.add(q_rec["id"])
                    added_questions += 1
            contract["questions"] = existing_qs
            state["alignment"] = alignment

            authority = resolve_project_paper_authority(
                workspace.root,
                project_id,
                project_meta=project,
                multi_project=len(workspace.list_projects()) > 1,
            )
            state["paper_authority"] = {
                "scope": authority["scope"],
                "status": authority["status"],
                "relative_path": authority.get("relative_path"),
                "files": dict(authority.get("files") or {}),
            }

            release = state.setdefault("release", {})
            if not isinstance(release, dict):
                release = {}
                state["release"] = release
            release["candidate_artifact_ids"] = [a["id"] for a in active_artifacts if a["role"] == "main_manuscript"]

            check_alignment(workspace, project_id, state)
            atomic_json(path, state, replace=True)
        return {
            "ok": True,
            "path": str(path),
            "state": state,
            "rebind_summary": {
                "initialized": False,
                "added_artifacts": added_artifacts,
                "superseded_artifacts": superseded_artifacts,
                "added_questions": added_questions,
                "added_authority_sources": added_authority_sources,
                "reset_authority_sources": reset_authority_sources,
                "paper_authority": state["paper_authority"],
            },
        }

    def audit(
        self,
        workspace,
        project_id: str,
        operation: str = "state",
        candidate: str | None = None,
        *,
        before: str | None = None,
        prose_diff: bool = False,
        docx_mode: str | None = None,
    ) -> dict:
        if operation not in SCRIPTS:
            raise WorkspaceError("Unsupported writing check")
        if not isinstance(prose_diff, bool):
            raise WorkspaceError("prose_diff must be a boolean")
        if docx_mode is not None and (not isinstance(docx_mode, str) or docx_mode not in DOCX_MODES):
            raise WorkspaceError("Unsupported docx_mode; choose default, clean-submission, clean-labeled, or track-changes")
        if before is not None and (not isinstance(before, str) or not before.strip()):
            raise WorkspaceError("before must be a non-empty relative path")
        # Recheck bytes immediately before execution. Trust comes from explicit
        # operator configuration, not self-asserted hashes in an arbitrary URL.
        verified = WritingAdapter(self.root)
        state = self.bind(workspace, project_id)
        document = json.loads(state.read_text(encoding="utf-8"))
        inputs = workspace.artifacts(project_id)
        checked = {storage_reference(a): a["sha256"] for a in inputs}
        if any(not a["current"] for a in workspace.artifacts(project_id)):
            raise WorkspaceError("Registered input changed before manuscript check", "stale_input")
        state_hash = file_hash(state)
        if candidate:
            checked[candidate] = file_hash(safe_path(workspace.root, candidate, exists=True))
        before_checked: str | None = None
        if operation == "candidate" and before is not None:
            before_path = safe_path(workspace.root, before, exists=True)
            checked[before] = file_hash(before_path)
            before_checked = before
        for artifact in document.get("artifacts", []):
            safe_path(workspace.root, artifact["path"])
        script = safe_path(self.root, PREFIX + "scripts/" + SCRIPTS[operation], exists=True)
        # Isolated mode omits even the script directory. Restore ONLY the
        # verified public helper directory so sibling audit imports work.
        bootstrap = "import runpy,sys; sys.path.insert(0,sys.argv[1]); sys.argv=sys.argv[2:]; runpy.run_path(sys.argv[0],run_name='__main__')"
        args = [sys.executable, "-I", "-c", bootstrap, str(script.parent), str(script)]
        if operation in {"state", "consistency", "prose"}:
            args += [str(state), "--project-root", str(workspace.root), "--json"]
        elif operation == "candidate":
            if not candidate:
                raise WorkspaceError("Candidate check requires an exact file")
            args += [str(state), str(safe_path(workspace.root, candidate, exists=True))]
            if before_checked is not None:
                args += ["--before", str(safe_path(workspace.root, before_checked, exists=True))]
            if prose_diff:
                args.append("--prose-diff")
            args.append("--json")
        elif operation == "docx":
            paths = [str(safe_path(workspace.root, a["path"], exists=True)) for a in workspace.artifacts(project_id) if a.get("path", "").lower().endswith(".docx")]
            if not paths:
                raise WorkspaceError("No registered DOCX artifact")
            args += [*paths]
            if docx_mode is not None:
                args += ["--mode", docx_mode]
            args.append("--json")
        try:
            result = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", timeout=90, cwd=workspace.root, shell=False)
        except subprocess.TimeoutExpired as exc:
            raise WorkspaceError("Writing check timed out; no PASS recorded", "timeout") from exc
        try:
            report = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise WorkspaceError("Writing check returned invalid JSON; no PASS recorded", "invalid_output") from exc
        if not isinstance(report, (dict, list)):
            raise WorkspaceError("Writing check returned an invalid report", "invalid_output")
        if (file_hash(state) != state_hash or any(current_hash(workspace, a) != a["sha256"] for a in inputs)
                or (candidate and file_hash(safe_path(workspace.root, candidate, exists=True)) != checked[candidate])
                or (before_checked and file_hash(safe_path(workspace.root, before_checked, exists=True)) != checked[before_checked])):
            raise WorkspaceError("Input changed during manuscript check; report is stale", "stale_input")
        outcome = {"ok": result.returncode == 0, "operation": operation, "report": report,
                "exit_code": result.returncode, "adapter_sha256": verified.sha256,
                "checked_artifacts": checked, "manuscript_state_sha256": state_hash,
                "semantic_acceptance": "not_performed"}
        coverage = [storage_coverage(a) for a in inputs if "storage" in a]
        if coverage:
            outcome["source_coverage"] = coverage
        return outcome

    def _resolve_manuscript(self, workspace, project_id: str, manuscript: str | None) -> Path:
        if manuscript is not None:
            if not isinstance(manuscript, str) or not manuscript.strip():
                raise WorkspaceError("manuscript path must be a non-empty relative path")
            return safe_path(workspace.root, manuscript, exists=True)
        main_arts = [a for a in workspace.artifacts(project_id) if a["role"] == "main_manuscript"]
        if not main_arts:
            raise WorkspaceError("No registered main_manuscript artifact", "missing_file")
        return safe_path(workspace.root, main_arts[0]["path"], exists=True)

    def _run_verified_script(self, verified: WritingAdapter, workspace, script_name: str, script_args: list[str], *, label: str) -> tuple[int, dict | list]:
        rel_script = PREFIX + "scripts/" + script_name
        if rel_script not in verified.manifest.get("files", {}):
            raise WorkspaceError(f"Writing bundle lacks required script {script_name}", "adapter_invalid")
        script = safe_path(verified.root, rel_script, exists=True)
        bootstrap = "import runpy,sys; sys.path.insert(0,sys.argv[1]); sys.argv=sys.argv[2:]; runpy.run_path(sys.argv[0],run_name='__main__')"
        args = [sys.executable, "-I", "-c", bootstrap, str(script.parent), str(script), *script_args]
        try:
            result = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", timeout=90, cwd=workspace.root, shell=False)
        except subprocess.TimeoutExpired as exc:
            raise WorkspaceError(f"{label} timed out; no PASS recorded", "timeout") from exc
        raw_out = result.stdout.strip()
        if not raw_out and result.stderr.strip():
            try:
                err_obj = json.loads(result.stderr)
                if isinstance(err_obj, dict) and (err_obj.get("error") or err_obj.get("status")):
                    detail = err_obj.get("error") or str(err_obj.get("status"))
                    raise WorkspaceError(f"{label} failed: {detail}", "invalid_request")
            except json.JSONDecodeError:
                pass
        try:
            report = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise WorkspaceError(f"{label} returned invalid JSON; no PASS recorded", "invalid_output") from exc
        if not isinstance(report, (dict, list)):
            raise WorkspaceError(f"{label} returned an invalid report", "invalid_output")
        return result.returncode, report

    def build_envelope(
        self,
        workspace,
        project_id: str,
        *,
        manuscript: str | None = None,
        target: str | None = None,
        mode: str = "revise",
        task: str | None = None,
        companion: list[str] | None = None,
        max_tokens: int = 4500,
    ) -> dict:
        if mode not in {"plan", "draft", "revise", "proofread", "review"}:
            raise WorkspaceError("Unsupported envelope mode; choose plan, draft, revise, proofread, or review")
        if type(max_tokens) is not int or max_tokens <= 0:
            raise WorkspaceError("max_tokens must be a positive integer")
        verified = WritingAdapter(self.root)
        project = workspace.project(project_id)
        authority = resolve_project_paper_authority(
            workspace.root,
            project_id,
            project_meta=project,
            multi_project=len(workspace.list_projects()) > 1,
        )
        if authority["status"] == "ambiguous":
            raise WorkspaceError(authority["warning"], "ambiguous_paper_authority")
        state = self.bind(workspace, project_id)
        manuscript_path = self._resolve_manuscript(workspace, project_id, manuscript)

        checked_files: dict[str, str] = {
            manuscript_path.relative_to(workspace.root).as_posix(): file_hash(manuscript_path),
        }
        state_hash = file_hash(state)

        script_args = [
            str(manuscript_path),
            "--state", str(state),
            "--mode", mode,
            "--max-tokens", str(max_tokens),
            "--json",
        ]
        has_active_paper_dir = bool(authority["status"] == "active" and authority.get("relative_path"))
        if has_active_paper_dir:
            paper_dir = safe_path(workspace.root, authority["relative_path"])
            script_args += ["--paper-dir", str(paper_dir)]
        if target is not None:
            if not isinstance(target, str) or not target.strip():
                raise WorkspaceError("target must be a non-empty string")
            script_args += ["--target", target]
        if task is not None:
            if not isinstance(task, str) or not task.strip():
                raise WorkspaceError("task must be a non-empty string")
            script_args += ["--task", task]
        if companion is not None:
            if not isinstance(companion, list) or any(not isinstance(c, str) or not c.strip() for c in companion):
                raise WorkspaceError("companion must be a list of relative file paths")
            if companion:
                script_args.append("--companion")
                for rel_c in companion:
                    resolved_c = safe_path(workspace.root, rel_c, exists=True)
                    checked_files[resolved_c.relative_to(workspace.root).as_posix()] = file_hash(resolved_c)
                    script_args.append(str(resolved_c))

        paper_ctx = (
            contextlib.nullcontext(None)
            if has_active_paper_dir
            else tempfile.TemporaryDirectory(prefix="rh-no-paper-")
        )
        with paper_ctx as empty_paper_dir:
            if empty_paper_dir is not None:
                script_args += ["--paper-dir", empty_paper_dir]
            returncode, report = self._run_verified_script(
                verified, workspace, "build_context_envelope.py", script_args, label="Envelope builder"
            )
        if file_hash(state) != state_hash or any(
            file_hash(safe_path(workspace.root, rel, exists=True)) != expected
            for rel, expected in checked_files.items()
        ):
            raise WorkspaceError("Input changed during envelope build; output is stale", "stale_input")
        return {
            "ok": returncode == 0,
            "exit_code": returncode,
            "report": report,
            "adapter_sha256": verified.sha256,
            "paper_authority": authority,
            "manuscript_state_sha256": state_hash,
            "checked_files": checked_files,
            "semantic_acceptance": "not_performed",
        }

    def verify_numbers(
        self,
        workspace,
        project_id: str,
        *,
        mode: str = "curated_salience",
        before: str | None = None,
        after: str | None = None,
        reply_json: str | None = None,
        source: list[str] | None = None,
        spine: str | None = None,
    ) -> dict:
        if mode not in {"strict_preservation", "curated_salience"}:
            raise WorkspaceError("Unsupported verify-numbers mode; choose strict_preservation or curated_salience")
        workspace.project(project_id)
        if mode == "strict_preservation" and (not isinstance(before, str) or not before.strip()):
            raise WorkspaceError("strict_preservation requires a before file")
        if after is None and reply_json is None:
            raise WorkspaceError("Provide either after or reply_json")
        verified = WritingAdapter(self.root)
        checked_files: dict[str, str] = {}
        script_args = ["--mode", mode, "--json"]
        if before is not None:
            if not isinstance(before, str) or not before.strip():
                raise WorkspaceError("before must be a non-empty relative path")
            p_before = safe_path(workspace.root, before, exists=True)
            checked_files[p_before.relative_to(workspace.root).as_posix()] = file_hash(p_before)
            script_args += ["--before", str(p_before)]
        if after is not None:
            if not isinstance(after, str) or not after.strip():
                raise WorkspaceError("after must be a non-empty relative path")
            p_after = safe_path(workspace.root, after, exists=True)
            checked_files[p_after.relative_to(workspace.root).as_posix()] = file_hash(p_after)
            script_args += ["--after", str(p_after)]
        if reply_json is not None:
            if not isinstance(reply_json, str) or not reply_json.strip():
                raise WorkspaceError("reply_json must be a non-empty relative path")
            p_reply = safe_path(workspace.root, reply_json, exists=True)
            checked_files[p_reply.relative_to(workspace.root).as_posix()] = file_hash(p_reply)
            script_args += ["--reply-json", str(p_reply)]
        if source is not None:
            if not isinstance(source, list) or any(not isinstance(s, str) or not s.strip() for s in source):
                raise WorkspaceError("source must be a list of relative file paths")
            if source:
                script_args.append("--source")
                for rel_s in source:
                    p_src = safe_path(workspace.root, rel_s, exists=True)
                    checked_files[p_src.relative_to(workspace.root).as_posix()] = file_hash(p_src)
                    script_args.append(str(p_src))
        if spine is not None:
            if not isinstance(spine, str) or not spine.strip():
                raise WorkspaceError("spine must be a non-empty relative path")
            p_spine = safe_path(workspace.root, spine, exists=True)
            checked_files[p_spine.relative_to(workspace.root).as_posix()] = file_hash(p_spine)
            script_args += ["--spine", str(p_spine)]

        returncode, report = self._run_verified_script(
            verified, workspace, "verify_delegate_numbers.py", script_args, label="Delegate number verifier"
        )
        if any(
            file_hash(safe_path(workspace.root, rel, exists=True)) != expected
            for rel, expected in checked_files.items()
        ):
            raise WorkspaceError("Input changed during number verification; report is stale", "stale_input")
        return {
            "ok": returncode == 0,
            "exit_code": returncode,
            "mode": mode,
            "report": report,
            "adapter_sha256": verified.sha256,
            "checked_files": checked_files,
            "semantic_acceptance": "not_performed",
        }

    def init_ledger(
        self,
        workspace,
        project_id: str,
        *,
        manuscript: str | None = None,
        action: str = "init",
        record_rule: str | None = None,
        rule_id: str | None = None,
        rule_kind: str | None = None,
        rule_severity: str | None = None,
        scope_roles: list[str] | str | None = None,
        supersedes: str | None = None,
        extended_outline: bool = False,
        force: bool = False,
    ) -> dict:
        if action not in LEDGER_ACTIONS:
            raise WorkspaceError("Unsupported ledger action; choose init, sync, or record-rule")
        if not isinstance(extended_outline, bool) or not isinstance(force, bool):
            raise WorkspaceError("extended_outline and force must be booleans")
        if action == "record-rule":
            if not isinstance(record_rule, str) or not record_rule.strip():
                raise WorkspaceError("record-rule requires non-empty rule text")
        elif record_rule is not None:
            raise WorkspaceError("record_rule is only valid when action is 'record-rule'")
        for label_name, val in (
            ("rule_id", rule_id),
            ("rule_kind", rule_kind),
            ("rule_severity", rule_severity),
            ("supersedes", supersedes),
        ):
            if val is not None and (not isinstance(val, str) or not val.strip()):
                raise WorkspaceError(f"{label_name} must be a non-empty string")

        roles_arg: str | None = None
        if scope_roles is not None:
            if isinstance(scope_roles, list):
                if any(not isinstance(r, str) or not r.strip() for r in scope_roles):
                    raise WorkspaceError("scope_roles must contain non-empty strings")
                cleaned = [r.strip() for r in scope_roles]
                roles_arg = ",".join(cleaned) if cleaned else None
            elif isinstance(scope_roles, str):
                if not scope_roles.strip():
                    raise WorkspaceError("scope_roles must be non-empty")
                roles_arg = scope_roles.strip()
            else:
                raise WorkspaceError("scope_roles must be a list of strings or comma-separated string")

        verified = WritingAdapter(self.root)
        project_dir = workspace.project_dir(project_id)
        state = self.bind(workspace, project_id)
        manuscript_path = self._resolve_manuscript(workspace, project_id, manuscript)
        manuscript_rel = manuscript_path.relative_to(workspace.root).as_posix()
        checked_files = {manuscript_rel: file_hash(manuscript_path)}
        state_hash = file_hash(state)

        script_args = [
            str(manuscript_path),
            "--workdir", str(project_dir),
            "--state", str(state),
            "--json",
        ]
        if action == "init":
            script_args.append("--init-ledger")
        elif action == "sync":
            script_args.append("--sync")
        else:
            script_args += ["--record-rule", record_rule.strip()]
        if rule_id is not None:
            script_args += ["--rule-id", rule_id.strip()]
        if rule_kind is not None:
            script_args += ["--rule-kind", rule_kind.strip()]
        if rule_severity is not None:
            script_args += ["--rule-severity", rule_severity.strip()]
        if roles_arg is not None:
            script_args += ["--scope-roles", roles_arg]
        if supersedes is not None:
            script_args += ["--supersedes", supersedes.strip()]
        if extended_outline:
            script_args.append("--extended-outline")
        if force:
            script_args.append("--force")

        returncode, report = self._run_verified_script(
            verified, workspace, "init_writing_ledger.py", script_args, label="Writing ledger"
        )
        if (
            file_hash(state) != state_hash
            or file_hash(safe_path(workspace.root, manuscript_rel, exists=True)) != checked_files[manuscript_rel]
        ):
            raise WorkspaceError("Input changed during ledger operation; output is stale", "stale_input")
        return {
            "ok": returncode == 0,
            "exit_code": returncode,
            "action": action,
            "report": report,
            "adapter_sha256": verified.sha256,
            "manuscript_state_sha256": state_hash,
            "checked_files": checked_files,
            "semantic_acceptance": "not_performed",
        }

    def audit_revision_triad(
        self,
        workspace,
        project_id: str,
        *,
        clean_revision: str | None = None,
        track_change_final: str | None = None,
        response: str | None = None,
        stage: str = "working-draft",
    ) -> dict:
        if stage not in TRIAD_STAGES:
            raise WorkspaceError("Unsupported triad stage; choose working-draft or final")
        verified = WritingAdapter(self.root)
        workspace.project(project_id)
        active_artifacts = workspace.artifacts(project_id)

        def _resolve_opt(path_val: str | None, name: str) -> Path | None:
            if path_val is None:
                return None
            if not isinstance(path_val, str) or not path_val.strip():
                raise WorkspaceError(f"{name} must be a non-empty relative path")
            return safe_path(workspace.root, path_val, exists=True)

        clean_path = _resolve_opt(clean_revision, "clean_revision")
        if clean_path is None:
            main_docx = [
                a for a in active_artifacts
                if a["role"] == "main_manuscript" and a.get("path", "").lower().endswith(".docx")
            ]
            if main_docx:
                clean_path = safe_path(workspace.root, main_docx[0]["path"], exists=True)

        tracked_path = _resolve_opt(track_change_final, "track_change_final")
        response_path = _resolve_opt(response, "response")
        if response_path is None:
            resp_arts = [a for a in active_artifacts if a["role"] == "reviewer_response"]
            if resp_arts:
                response_path = safe_path(workspace.root, resp_arts[0]["path"], exists=True)

        if clean_path is None and tracked_path is None and response_path is None:
            raise WorkspaceError(
                "Revision triad requires at least one registered DOCX main_manuscript/reviewer_response artifact or explicit triad file path",
                "missing_file",
            )

        checked_files: dict[str, str] = {}
        script_args = ["--stage", stage, "--json"]
        for flag, path_obj in (
            ("--clean-revision", clean_path),
            ("--track-change-final", tracked_path),
            ("--response", response_path),
        ):
            if path_obj is not None:
                checked_files[path_obj.relative_to(workspace.root).as_posix()] = file_hash(path_obj)
                script_args += [flag, str(path_obj)]

        returncode, report = self._run_verified_script(
            verified, workspace, "audit_revision_triad.py", script_args, label="Revision triad audit"
        )
        if any(
            file_hash(safe_path(workspace.root, rel, exists=True)) != expected
            for rel, expected in checked_files.items()
        ):
            raise WorkspaceError("Input changed during revision triad audit; report is stale", "stale_input")
        return {
            "ok": returncode == 0,
            "exit_code": returncode,
            "stage": stage,
            "report": report,
            "adapter_sha256": verified.sha256,
            "checked_files": checked_files,
            "semantic_acceptance": "not_performed",
        }

    def scoped_pass(
        self,
        workspace,
        project_id: str,
        *,
        manuscript: str | None = None,
        target: str | None = None,
        target_blocks: list[str] | str | None = None,
        frozen_blocks: list[str] | str | None = None,
        mode: str = "revise",
        verification_mode: str = "auto",
        task: str | None = None,
        companion: list[str] | None = None,
        ledger: str | None = None,
        max_tokens: int = 4500,
        outbound_guard: bool = False,
        verify_reply: str | None = None,
        pass_dir: str | None = None,
    ) -> dict:
        if mode not in PASS_MODES:
            raise WorkspaceError("Unsupported scoped-pass mode; choose plan, draft, revise, proofread, or review")
        if verification_mode not in VERIFICATION_MODES:
            raise WorkspaceError("Unsupported verification_mode; choose auto, strict_preservation, or curated_salience")
        if type(max_tokens) is not int or max_tokens <= 0:
            raise WorkspaceError("max_tokens must be a positive integer")
        if not isinstance(outbound_guard, bool):
            raise WorkspaceError("outbound_guard must be a boolean")

        def _normalize_blocks(raw_val: list[str] | str | None, name: str) -> str | None:
            if raw_val is None:
                return None
            if isinstance(raw_val, list):
                if any(not isinstance(item, str) or not item.strip() for item in raw_val):
                    raise WorkspaceError(f"{name} must contain non-empty strings")
                joined = ",".join(item.strip() for item in raw_val)
                return joined or None
            if isinstance(raw_val, str):
                cleaned = ",".join(part.strip() for part in raw_val.split(",") if part.strip())
                if not cleaned:
                    raise WorkspaceError(f"{name} must be a non-empty block selector")
                return cleaned
            raise WorkspaceError(f"{name} must be a string or list of strings")

        if target is not None and (not isinstance(target, str) or not target.strip()):
            raise WorkspaceError("target must be a non-empty string")
        target_blocks_arg = _normalize_blocks(target_blocks, "target_blocks")
        frozen_blocks_arg = _normalize_blocks(frozen_blocks, "frozen_blocks")
        if target is None and target_blocks_arg is None:
            raise WorkspaceError("Either target or target_blocks is required")
        if task is not None and (not isinstance(task, str) or not task.strip()):
            raise WorkspaceError("task must be a non-empty string")

        verified = WritingAdapter(self.root)
        project = workspace.project(project_id)
        project_dir = workspace.project_dir(project_id)
        authority = resolve_project_paper_authority(
            workspace.root,
            project_id,
            project_meta=project,
            multi_project=len(workspace.list_projects()) > 1,
        )
        if authority["status"] == "ambiguous":
            raise WorkspaceError(authority["warning"], "ambiguous_paper_authority")
        state = self.bind(workspace, project_id)
        manuscript_path = self._resolve_manuscript(workspace, project_id, manuscript)

        if pass_dir is not None:
            if not isinstance(pass_dir, str) or not pass_dir.strip():
                raise WorkspaceError("pass_dir must be a non-empty relative path inside the project directory")
            workdir = safe_path(workspace.root, pass_dir)
            if not workdir.is_relative_to(project_dir) or workdir == project_dir:
                raise WorkspaceError("pass_dir must stay inside the project directory", "unsafe_path")
            if workdir.exists() and not workdir.is_dir():
                raise WorkspaceError("pass_dir must be a directory, not a file", "unsafe_path")
        else:
            raw_slug = re.sub(r"[^a-z0-9-]+", "-", (target or target_blocks_arg or "pass").lower()).strip("-")[:24]
            slug = f"{raw_slug or 'pass'}-{uuid.uuid4().hex[:8]}"
            workdir = safe_path(workspace.root, project_dir / "writing_passes" / slug)

        checked_files: dict[str, str] = {
            manuscript_path.relative_to(workspace.root).as_posix(): file_hash(manuscript_path),
        }
        state_hash = file_hash(state)

        # Strictly offline envelope-only mode; never invoke external CLIs or --cmd-template.
        script_args = [
            "--manuscript", str(manuscript_path),
            "--backend", "envelope-only",
            "--mode", mode,
            "--verification-mode", verification_mode,
            "--workdir", str(workdir),
            "--state", str(state),
            "--max-tokens", str(max_tokens),
            "--json",
        ]
        has_active_paper_dir = bool(authority["status"] == "active" and authority.get("relative_path"))
        if has_active_paper_dir:
            paper_dir = safe_path(workspace.root, authority["relative_path"])
            script_args += ["--paper-dir", str(paper_dir)]
        if target is not None:
            script_args += ["--target", target]
        if target_blocks_arg is not None:
            script_args += ["--target-blocks", target_blocks_arg]
        if frozen_blocks_arg is not None:
            script_args += ["--frozen-blocks", frozen_blocks_arg]
        if task is not None:
            script_args += ["--task", task]
        if companion is not None:
            if not isinstance(companion, list) or any(not isinstance(c, str) or not c.strip() for c in companion):
                raise WorkspaceError("companion must be a list of relative file paths")
            if companion:
                script_args.append("--companion")
                for rel_c in companion:
                    resolved_c = safe_path(workspace.root, rel_c, exists=True)
                    checked_files[resolved_c.relative_to(workspace.root).as_posix()] = file_hash(resolved_c)
                    script_args.append(str(resolved_c))
        if ledger is not None:
            if not isinstance(ledger, str) or not ledger.strip():
                raise WorkspaceError("ledger must be a non-empty relative path")
            ledger_path = safe_path(workspace.root, ledger, exists=True)
            checked_files[ledger_path.relative_to(workspace.root).as_posix()] = file_hash(ledger_path)
            script_args += ["--ledger", str(ledger_path)]
        if outbound_guard:
            script_args.append("--outbound-guard")
        if verify_reply is not None:
            if not isinstance(verify_reply, str) or not verify_reply.strip():
                raise WorkspaceError("verify_reply must be a non-empty relative path")
            reply_path = safe_path(workspace.root, verify_reply, exists=True)
            checked_files[reply_path.relative_to(workspace.root).as_posix()] = file_hash(reply_path)
            script_args += ["--verify-reply", str(reply_path)]

        paper_ctx = (
            contextlib.nullcontext(None)
            if has_active_paper_dir
            else tempfile.TemporaryDirectory(prefix="rh-no-paper-")
        )
        with paper_ctx as empty_paper_dir:
            if empty_paper_dir is not None:
                script_args += ["--paper-dir", empty_paper_dir]
            returncode, report = self._run_verified_script(
                verified, workspace, "run_scoped_manuscript_pass.py", script_args, label="Scoped manuscript pass"
            )
        if file_hash(state) != state_hash or any(
            file_hash(safe_path(workspace.root, rel, exists=True)) != expected
            for rel, expected in checked_files.items()
        ):
            raise WorkspaceError("Input changed during scoped manuscript pass; output is stale", "stale_input")
        return {
            "ok": returncode == 0,
            "exit_code": returncode,
            "phase": "verify" if verify_reply is not None else "prepare",
            "pass_dir": workdir.relative_to(workspace.root).as_posix(),
            "report": report,
            "adapter_sha256": verified.sha256,
            "paper_authority": authority,
            "manuscript_state_sha256": state_hash,
            "checked_files": checked_files,
            "semantic_acceptance": "not_performed",
        }

    def manuscript_check(
        self,
        workspace,
        project_id: str,
        *,
        manuscript: str | None = None,
        stage: str = "draft",
        companion: list[str] | None = None,
        response: str | None = None,
        tracked: str | None = None,
        bib: str | None = None,
        highlights: str | None = None,
        abstract: str | None = None,
    ) -> dict:
        if stage not in CHECK_STAGES:
            raise WorkspaceError("Unsupported check stage; choose draft, revision, or submission")
        verified = WritingAdapter(self.root)
        state = self.bind(workspace, project_id)
        manuscript_path = self._resolve_manuscript(workspace, project_id, manuscript)
        checked_files: dict[str, str] = {
            manuscript_path.relative_to(workspace.root).as_posix(): file_hash(manuscript_path),
        }
        state_hash = file_hash(state)

        script_args = [str(manuscript_path), "--stage", stage, "--state", str(state), "--project-root", str(workspace.root), "--json"]
        if companion is not None:
            if not isinstance(companion, list) or any(not isinstance(c, str) or not c.strip() for c in companion):
                raise WorkspaceError("companion must be a list of relative file paths")
            if companion:
                script_args.append("--companion")
                for rel_c in companion:
                    resolved_c = safe_path(workspace.root, rel_c, exists=True)
                    checked_files[resolved_c.relative_to(workspace.root).as_posix()] = file_hash(resolved_c)
                    script_args.append(str(resolved_c))
        for flag, rel_val in (
            ("--response", response),
            ("--tracked", tracked),
            ("--bib", bib),
            ("--highlights", highlights),
            ("--abstract", abstract),
        ):
            if rel_val is not None:
                if not isinstance(rel_val, str) or not rel_val.strip():
                    raise WorkspaceError(f"{flag.lstrip('-')} must be a non-empty relative path")
                resolved = safe_path(workspace.root, rel_val, exists=True)
                checked_files[resolved.relative_to(workspace.root).as_posix()] = file_hash(resolved)
                script_args += [flag, str(resolved)]

        returncode, report = self._run_verified_script(
            verified, workspace, "manuscript_check.py", script_args, label="Unified manuscript check"
        )
        if file_hash(state) != state_hash or any(
            file_hash(safe_path(workspace.root, rel, exists=True)) != expected
            for rel, expected in checked_files.items()
        ):
            raise WorkspaceError("Input changed during manuscript check; report is stale", "stale_input")
        return {
            "ok": returncode == 0,
            "exit_code": returncode,
            "stage": stage,
            "status": report.get("status") if isinstance(report, dict) else None,
            "report": report,
            "adapter_sha256": verified.sha256,
            "manuscript_state_sha256": state_hash,
            "checked_files": checked_files,
            "semantic_acceptance": "not_performed",
        }

    def apply_verified_pass(
        self,
        workspace,
        project_id: str,
        *,
        pass_dir: str,
        manuscript: str | None = None,
        output: str | None = None,
        in_place: bool = False,
        force: bool = False,
        docx_mode: str = "track-changes",
        author: str | None = None,
        allow_flatten: bool = False,
        dry_run: bool = False,
    ) -> dict:
        if any(not isinstance(flag, bool) for flag in (in_place, force, allow_flatten, dry_run)):
            raise WorkspaceError("in_place, force, allow_flatten, and dry_run must be booleans")
        if docx_mode not in APPLY_DOCX_MODES:
            raise WorkspaceError("Unsupported docx_mode; choose track-changes or clean-replace")
        if in_place and output is not None:
            raise WorkspaceError("Cannot specify both output and in_place")
        if author is not None and (not isinstance(author, str) or not author.strip()):
            raise WorkspaceError("author must be a non-empty string")
        project_dir = workspace.project_dir(project_id)
        if not isinstance(pass_dir, str) or not pass_dir.strip():
            raise WorkspaceError("pass_dir must be a non-empty relative path inside the project directory")
        workdir = safe_path(workspace.root, pass_dir)
        if not workdir.is_dir() or not workdir.is_relative_to(project_dir) or workdir == project_dir:
            raise WorkspaceError("pass_dir must be an existing directory inside the project directory", "unsafe_path")

        verified = WritingAdapter(self.root)
        state = self.bind(workspace, project_id)
        manuscript_path = self._resolve_manuscript(workspace, project_id, manuscript)
        ms_rel = manuscript_path.relative_to(workspace.root).as_posix()
        if (ms_rel == ".research" or ms_rel.startswith(".research/")) and (in_place or output is None):
            raise WorkspaceError("Verified pass write-back cannot target files inside .research/", "unsafe_path")
        output_path: Path | None = None
        if output is not None:
            if not isinstance(output, str) or not output.strip():
                raise WorkspaceError("output must be a non-empty relative path")
            output_path = safe_path(workspace.root, output)
            out_rel = output_path.relative_to(workspace.root).as_posix()
            if out_rel == ".research" or out_rel.startswith(".research/"):
                raise WorkspaceError("Output path cannot target .research/", "unsafe_path")
            if output_path.exists() and output_path.is_dir():
                raise WorkspaceError("Output path must not be a directory", "unsafe_path")
            if output_path == manuscript_path:
                raise WorkspaceError("Output path cannot equal source manuscript unless in_place=True")

        state_hash = file_hash(state)
        before_sha256 = file_hash(manuscript_path)

        script_args = [
            "--manuscript", str(manuscript_path),
            "--workdir", str(workdir),
            "--docx-mode", docx_mode,
            "--json",
        ]
        if output_path is not None:
            script_args += ["--output", str(output_path)]
        if in_place:
            script_args.append("--in-place")
        if force:
            script_args.append("--force")
        if author is not None:
            script_args.append(f"--author={author.strip()}")
        if allow_flatten:
            script_args.append("--allow-flatten")
        if dry_run:
            script_args.append("--dry-run")

        returncode, report = self._run_verified_script(
            verified, workspace, "apply_verified_pass.py", script_args, label="Verified pass apply"
        )
        if file_hash(state) != state_hash:
            raise WorkspaceError("Manuscript state changed during pass application; output is stale", "stale_input")
        after_sha256 = file_hash(manuscript_path)
        if (dry_run or not in_place or returncode != 0) and after_sha256 != before_sha256:
            raise WorkspaceError("Source manuscript modified unexpectedly during pass application", "stale_input")

        output_rel: str | None = None
        raw_out = report.get("output") if isinstance(report, dict) else None
        if isinstance(raw_out, str) and raw_out.strip():
            try:
                resolved_root = workspace.root.resolve()
                resolved_out = (workspace.root / raw_out).resolve()
                if resolved_out.is_relative_to(resolved_root):
                    output_rel = resolved_out.relative_to(resolved_root).as_posix()
            except OSError:
                output_rel = None
        return {
            "ok": returncode == 0,
            "exit_code": returncode,
            "dry_run": dry_run,
            "in_place": in_place,
            "pass_dir": workdir.relative_to(workspace.root).as_posix(),
            "output": output_rel,
            "before_sha256": before_sha256,
            "after_sha256": after_sha256,
            "report": report,
            "adapter_sha256": verified.sha256,
            "manuscript_state_sha256": state_hash,
            "checked_files": {ms_rel: before_sha256},
            "semantic_acceptance": "not_performed",
        }

    def audit_figure_style(
        self,
        workspace,
        project_id: str,
        *,
        paths: list[str] | str | None = None,
        min_width: int = 900,
    ) -> dict:
        if type(min_width) is not int or min_width <= 0:
            raise WorkspaceError("min_width must be a positive integer")
        verified = WritingAdapter(self.root)
        workspace.project(project_id)

        raw_paths: list[str]
        if paths is None:
            active = workspace.artifacts(project_id)
            raw_paths = []
            for art in active:
                p = art.get("path", "")
                suffix = Path(p).suffix.lower()
                if suffix == ".png" or (suffix == ".py" and art.get("role") in {"figure", "analysis", "code", "script"}):
                    raw_paths.append(p)
            if not raw_paths:
                raise WorkspaceError("No registered .png/.py figure artifacts or explicit paths provided", "missing_file")
        elif isinstance(paths, list):
            if not paths or any(not isinstance(p, str) or not p.strip() for p in paths):
                raise WorkspaceError("paths must be a non-empty list of relative file paths")
            raw_paths = [p.strip() for p in paths]
        elif isinstance(paths, str):
            raw_paths = [part.strip() for part in paths.split(",") if part.strip()]
            if not raw_paths:
                raise WorkspaceError("paths must contain at least one relative file path")
        else:
            raise WorkspaceError("paths must be a string or list of strings")

        resolved_paths: list[Path] = []
        checked_files: dict[str, str] = {}
        for rel in raw_paths:
            resolved = safe_path(workspace.root, rel, exists=True)
            if resolved.suffix.lower() not in {".py", ".png"}:
                raise WorkspaceError("Figure style audit only accepts .py scripts or .png images")
            resolved_paths.append(resolved)
            checked_files[resolved.relative_to(workspace.root).as_posix()] = file_hash(resolved)

        script_args = [*[str(p) for p in resolved_paths], "--min-width", str(min_width), "--json"]
        returncode, report = self._run_verified_script(
            verified, workspace, "audit_figure_style.py", script_args, label="Figure style audit"
        )
        if any(
            file_hash(safe_path(workspace.root, rel, exists=True)) != expected
            for rel, expected in checked_files.items()
        ):
            raise WorkspaceError("Input changed during figure style audit; report is stale", "stale_input")
        return {
            "ok": returncode == 0,
            "exit_code": returncode,
            "min_width": min_width,
            "report": report,
            "adapter_sha256": verified.sha256,
            "checked_files": checked_files,
            "semantic_acceptance": "not_performed",
        }


def _is_reparse_or_symlink(path: Path) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return True
    return bool(
        stat.S_ISLNK(getattr(info, "st_mode", 0))
        or (getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
    )


_SEMVER_RE = re.compile(r"^v?(\d+(?:\.\d+)*)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$", re.IGNORECASE)


def _version_sort_key(raw: str | Path) -> tuple[tuple[int, ...], int, str, str]:
    text = raw.name if isinstance(raw, Path) else str(raw).strip()
    match = _SEMVER_RE.match(text)
    if match:
        nums = tuple(int(part) for part in match.group(1).split("."))
        pre = match.group(2) or ""
        is_stable = 1 if not pre else 0
        return (nums, is_stable, pre, text)
    nums = tuple(int(part) for part in re.findall(r"\d+", text))
    return (nums, 0 if "-" in text else 1, text, text)


def default_writing_adapter_search_roots() -> list[Path]:
    """Standard user-local installation directories scanned for verified writing adapters."""
    home = Path.home()
    return [
        home / ".claude" / "plugins" / "cache" / "ai-research-skills" / "academic-writing-skills",
        home / ".gemini" / "config" / "plugins" / "academic-writing-skills",
        home / ".agents" / "skills" / "academic-writing-skills",
    ]


def discover_local_writing_adapter(
    search_roots: list[Path] | None = None,
) -> tuple[Path, "WritingAdapter"] | None:
    """Return the newest locally installed writing adapter passing full SHA-256 verification."""
    roots = list(search_roots) if search_roots is not None else default_writing_adapter_search_roots()
    candidates: list[tuple[int, Path]] = []
    for root_idx, root in enumerate(roots):
        try:
            if not root.exists() or not root.is_dir() or _is_reparse_or_symlink(root):
                continue
            if (root / "adapter.json").is_file():
                candidates.append((root_idx, root))
            children = sorted(root.iterdir(), key=_version_sort_key, reverse=True)
        except OSError:
            continue
        for child in children:
            try:
                if (
                    child.is_dir()
                    and not _is_reparse_or_symlink(child)
                    and (child / "adapter.json").is_file()
                ):
                    candidates.append((root_idx, child))
            except OSError:
                continue

    ordered: list[tuple[tuple[tuple[int, ...], int, str, str], int, int, Path]] = []
    for order_idx, (root_idx, candidate) in enumerate(candidates):
        if re.match(r"^v?\d+", candidate.name, re.IGNORECASE):
            version_key = _version_sort_key(candidate.name)
        else:
            try:
                manifest_file = candidate / "adapter.json"
                if _is_reparse_or_symlink(manifest_file):
                    continue
                manifest_data = json.loads(manifest_file.read_text(encoding="utf-8"))
                skill_ver = str(manifest_data.get("skill_version") or "") if isinstance(manifest_data, dict) else ""
                version_key = _version_sort_key(skill_ver)
            except (OSError, ValueError, TypeError):
                continue
        ordered.append((version_key, -root_idx, -order_idx, candidate))

    ordered.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    for _, _, _, candidate in ordered:
        try:
            adapter = WritingAdapter(candidate)
            resolved = candidate.resolve()
        except (WorkspaceError, OSError, ValueError, TypeError):
            continue
        return resolved, adapter
    return None


def ensure_writing_adapter_env(search_roots: list[Path] | None = None) -> dict[str, str] | None:
    """Auto-populate RESEARCH_HUB_WRITING_ADAPTER when unset and a verified bundle is present."""
    configured = os.environ.get("RESEARCH_HUB_WRITING_ADAPTER", "").strip()
    if configured.lower() in {"off", "none", "disabled"} or configured:
        return None
    found = discover_local_writing_adapter(search_roots)
    if found is None:
        return None
    path, adapter = found
    os.environ["RESEARCH_HUB_WRITING_ADAPTER"] = str(path)
    return {
        "path": str(path),
        "adapter_version": str(adapter.manifest.get("adapter_version") or ""),
        "skill_version": str(adapter.manifest.get("skill_version") or ""),
        "sha256": adapter.sha256,
    }


def writing_capability() -> dict:
    try:
        adapter = WritingAdapter()
        info = {"status": "available", "message": f"Verified writing adapter {adapter.manifest['adapter_version']}", "sha256": adapter.sha256}
        skill_version = adapter.manifest.get("skill_version")
        if isinstance(skill_version, str) and skill_version:
            info["skill_version"] = skill_version
        return info
    except (WorkspaceError, OSError, ValueError, TypeError) as exc:
        return {"status": "unavailable", "message": str(exc)}
