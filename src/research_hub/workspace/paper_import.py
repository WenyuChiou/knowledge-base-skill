"""Preview and publish a self-contained selection to a new project .paper/."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from pathlib import Path, PureWindowsPath
import re
import tempfile

import yaml
from jsonschema import Draft202012Validator

from research_hub.paper_memory import (
    _load_json_schema, _PaperMemoryLoader, validate_claims_file, validate_figures_file,
)

from .core import WorkspaceError, _project_json_paper_scope, digest, encoded, resolve_project_paper_authority, safe_path
from .library_snapshot import _safe_open_read_bounded, unique_mapping

_LIMIT = 1024 * 1024
_RECEIPT = "import-receipt.json"
_YAML = re.compile(r"(?:.+-)?(claims|figures)\.ya?ml", re.I)
_ATTACHMENTS = {".bib", ".txt", ".md", ".csv", ".tsv", ".png", ".jpg", ".jpeg", ".pdf"}


class _ImportLoader(_PaperMemoryLoader):
    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise ValueError("Use literal values")
        return super().compose_node(parent, index)


def _selection_error():
    return WorkspaceError("Select claims.yml, optional figures.yml and only their attachments.", "paper_selection")


def _links_error():
    return WorkspaceError("Check selected evidence files, digests and reciprocal figure references.", "paper_links")


def _selected_names(filenames):
    """Use the same basename and extension rules at import and on receipt readback."""
    names, used = {}, set()
    for name in filenames:
        if (not isinstance(name, str) or not re.fullmatch(r"[\w][\w .()-]{0,149}", name)
                or PureWindowsPath(name).is_reserved() or name.casefold() in used):
            raise _selection_error()
        used.add(name.casefold())
        if match := _YAML.fullmatch(name):
            kind = match.group(1).lower()
            if kind in names:
                raise _selection_error()
            names[kind] = name
        elif Path(name).suffix.lower() not in _ATTACHMENTS:
            raise _selection_error()
    if "claims" not in names:
        raise _selection_error()
    return names


def _decode(files):
    if (not isinstance(files, list) or not 1 <= len(files) <= 24 or
            any(not isinstance(item, dict) or set(item) != {"name", "content"} for item in files)):
        raise _selection_error()
    names = _selected_names(item["name"] for item in files)
    data = {}
    size = 0
    for item in files:
        name, content = item["name"], item["content"]
        if not isinstance(content, str) or len(content) > 1_400_000:
            raise _selection_error()
        raw = base64.b64decode(content, validate=True)
        size += len(raw)
        if not raw or size > _LIMIT:
            raise _selection_error()
        data[name] = raw
    return data, names


def _target(ws, pid, namespace):
    if not namespace or namespace != ws.preparation_namespace():
        raise WorkspaceError("Refresh the selected workspace.", "revision_conflict")
    project = ws.project(pid)
    dest = safe_path(ws.root, ws.project_dir(pid) / ".paper")
    authority = resolve_project_paper_authority(
        ws.root, pid, project_meta=project, multi_project=len(ws.list_projects()) > 1,
    )
    if (dest.exists() or not dest.parent.is_dir() or authority["status"] != "absent"
            or authority["configured_scope"] not in (None, "project")
            or (authority["warning"] and authority["configured_scope"] != "project")):
        raise WorkspaceError("Choose a project with no existing paper files or conflicting scope.", "paper_conflict")
    return project, dest


def _stage(root, rel, data, names):
    """Strictly check a private mirror. Never resolve supplied paths in the real workspace."""
    folder = root / rel
    folder.mkdir(parents=True)
    originals = folder / "originals"
    originals.mkdir()
    docs = {}
    for kind, name in names.items():
        (originals / name).write_bytes(data[name])
        doc = yaml.load(data[name].decode("utf-8"), Loader=_ImportLoader)
        if not Draft202012Validator(_load_json_schema(f"{kind}.schema.json")).is_valid(doc):
            raise ValueError("Schema mismatch")
        docs[kind] = doc
    claims = docs["claims"]["claims"]
    if not claims or len({c["id"] for c in claims}) != len(claims):
        raise ValueError("Expected unique claims")

    attachments = set(data).difference(names.values())
    used = set()

    def bind(name, declared=None):
        # Only exact selected filenames. No fallback to similarly named files.
        if name not in attachments:
            raise _links_error()
        sha = hashlib.sha256(data[name]).hexdigest()
        if declared is not None and declared != sha:
            raise _links_error()
        used.add(name)
        return f"{rel}/evidence/{name}", sha

    for claim in claims:
        if claim.get("run_ids"):
            raise _links_error()
        refs = claim.get("evidence_artifacts", [])
        pins = claim.get("artifact_digests", {})
        if set(pins).difference(refs) or len(set(refs)) != len(refs):
            raise _links_error()
        if refs:
            mapped = dict(bind(name, pins.get(name)) for name in refs)
            claim["evidence_artifacts"] = list(mapped)
            claim["artifact_digests"] = mapped

    figures = docs.get("figures", {})
    for entry in figures.get("figures", []) + figures.get("tables", []):
        # Embedded displays and executable analysis inputs need the full project workflow.
        if "document_path" in entry or "generating_script" in entry or entry.get("run_ids"):
            raise _links_error()
        entry["file"], entry["figure_sha256"] = bind(entry["file"], entry.get("figure_sha256"))
        for i, item in enumerate(entry.get("source_data", [])):
            ref = {"path": item} if isinstance(item, str) else item
            ref["path"], ref["sha256"] = bind(ref["path"], ref.get("sha256"))
            entry["source_data"][i] = ref
    if used != attachments:
        raise _selection_error()
    if attachments:
        (folder / "evidence").mkdir()
        for name in attachments:
            (folder / "evidence" / name).write_bytes(data[name])
    working = {}
    for kind, doc in docs.items():
        rendered = yaml.safe_dump(doc, sort_keys=False, allow_unicode=True).encode("utf-8")
        if len(rendered) > _LIMIT:
            raise _selection_error()
        (folder / f"{kind}.yml").write_bytes(rendered)
        working[f"{kind}.yml"] = hashlib.sha256(rendered).hexdigest()
    path = folder / "claims.yml"
    companion = folder / "figures.yml" if "figures" in names else None
    checks = dict(strict=True, evidence_root=root, discover_companion=False)
    if validate_claims_file(path, figures_file=companion, **checks) or (
        companion and validate_figures_file(companion, claims_file=path, **checks)
    ):
        raise _links_error()
    gaps = [c for c in claims if c["status"] == "gap"]
    return {"total": len(claims), "gaps": len(gaps), "drafts": sum(c["status"] == "draft" for c in claims),
            "first_gap": gaps[0]["text"][:300] if gaps else None}, working


def import_paper(workspace, project_id, values, *, apply, key):
    """Two explicit requests. Keep no uploaded bytes or pending jobs in server state."""
    fields = {"files", "workspace_instance_id"} | ({"preview_id"} if apply else set())
    if set(values) != fields:
        raise _selection_error()
    namespace = values["workspace_instance_id"]
    try:
        project, dest = _target(workspace, project_id, namespace)
        rel = dest.relative_to(workspace.root).as_posix()
        data, names = _decode(values["files"])
        files = {name: hashlib.sha256(raw).hexdigest() for name, raw in data.items()}
        binding = digest([namespace, project, rel, files]).encode()
        token = hmac.digest(key, binding, "sha256").hex()
        provided = values.get("preview_id")
        if apply and (not isinstance(provided, str) or not provided.isascii()
                      or not hmac.compare_digest(token, provided)):
            raise WorkspaceError("Preview this exact selection again.", "revision_conflict")
        # On confirmation use the same filesystem for one directory rename.
        with tempfile.TemporaryDirectory(prefix=".paper-import-", dir=dest.parent if apply else None) as tmp:
            result, working = _stage(Path(tmp), rel, data, names)
            if not apply:
                return {"ok": True, "preview_id": token, "destination": rel, "files": files, **result}
            receipt = {"version": 1, "project_id": project_id, "inputs": files, "working": working}
            # Detect accidental edits or a misplaced receipt. This is not a signature.
            receipt["checksum"] = digest([namespace, receipt])
            (Path(tmp) / rel / _RECEIPT).write_text(encoded(receipt), encoding="utf-8")
            if _target(workspace, project_id, namespace) != (project, dest):
                raise WorkspaceError("Project changed. Refresh before importing.", "revision_conflict")
            os.rename(Path(tmp) / rel, dest)
        return {"ok": True, "destination": rel, **result}
    except WorkspaceError:
        raise
    except OSError as exc:
        raise WorkspaceError("Check the project directory and refresh before retrying.", "paper_conflict") from exc
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError, yaml.YAMLError) as exc:
        raise WorkspaceError("Check the selected YAML and unique claim IDs.", "paper_invalid") from exc


def _read_copy(root, path, limit):
    """Require one regular unlinked file with stable identity during the bounded read."""
    path = safe_path(root, path)
    raw, opened = _safe_open_read_bounded(path, max_bytes=limit)
    after = safe_path(root, path).lstat()
    if len(raw) != opened.st_size or any(
        getattr(opened, field) != getattr(after, field)
        for field in ("st_dev", "st_ino", "st_nlink", "st_size", "st_mtime_ns")
    ):
        raise ValueError("Import file unavailable")
    return raw


def _receipt_entries(raw, project_id, namespace):
    receipt = json.loads(raw, object_pairs_hook=unique_mapping)
    if (not isinstance(receipt, dict) or not namespace or
            set(receipt) != {"version", "project_id", "inputs", "working", "checksum"}):
        raise ValueError("Invalid import receipt")
    checksum = receipt.pop("checksum")
    inputs, working = receipt["inputs"], receipt["working"]
    if (type(receipt["version"]) is not int or receipt["version"] != 1 or
            receipt["project_id"] != project_id or checksum != digest([namespace, receipt]) or
            not isinstance(inputs, dict) or not 1 <= len(inputs) <= 24 or not isinstance(working, dict)):
        raise ValueError("Invalid import receipt")
    names = _selected_names(inputs)
    if set(working) != {f"{kind}.yml" for kind in names} or any(
        not isinstance(sha, str) or not re.fullmatch(r"[a-f0-9]{64}", sha)
        for sha in (*inputs.values(), *working.values())
    ):
        raise ValueError("Incomplete import receipt")
    # Only derived subdirectories and validated input basenames, never paths from JSON.
    return ([("original", name, inputs[name]) for name in names.values()]
            + [("attachment", name, sha) for name, sha in inputs.items() if name not in names.values()]
            + [("working", name, sha) for name, sha in working.items()])


def check_paper_import(workspace, project_id):
    """Compare only the imported copies to their local receipt. No workspace discovery or writes."""
    project = workspace.project(project_id)
    unavailable = {"ok": True, "state": "unavailable", "files": []}
    try:
        scope = project.get("paper_dir_scope") or _project_json_paper_scope(workspace.root, project_id)
        # Avoid resolving authority by hashing unrelated root files or scanning projects.
        if scope not in (None, "project") or (scope is None and any(
            safe_path(workspace.root, f".paper/{name}").is_file() for name in ("claims.yml", "figures.yml")
        )):
            return unavailable
        folder = safe_path(workspace.root, workspace.project_dir(project_id) / ".paper")
        raw = _read_copy(workspace.root, folder / _RECEIPT, 32 * 1024)
        entries = _receipt_entries(raw, project_id, workspace.preparation_namespace())
    except FileNotFoundError:
        return {"ok": True, "state": "no_baseline", "files": []}
    except (OSError, ValueError, TypeError, RecursionError):
        return unavailable

    directories = {"original": "originals", "attachment": "evidence", "working": ""}
    rows = []
    for kind, name, expected in entries:
        observed = None
        try:
            data = _read_copy(workspace.root, folder / directories[kind] / name, _LIMIT)
            observed = hashlib.sha256(data).hexdigest()
            status = "match" if observed == expected else "changed"
        except FileNotFoundError:
            status = "missing"
        except (OSError, ValueError):
            status = "unavailable"
        rows.append({"kind": kind, "name": name, "status": status,
                     "expected_sha256": expected, "observed_sha256": observed})
    state = "match" if all(row["status"] == "match" for row in rows) else "changed"
    return {"ok": True, "state": state, "files": rows}
