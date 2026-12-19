"""Read a bounded view of the selected project's paper memory for Evidence only."""
from __future__ import annotations

import hashlib
from copy import deepcopy

import yaml
from jsonschema import Draft202012Validator

from research_hub.paper_memory import _load_json_schema, _PaperMemoryLoader

from .core import resolve_project_paper_authority, safe_path


def paper_memory_view(workspace, project_id: str, *, cache: dict[str, tuple] | None = None) -> dict:
    """Read file declarations only. Full evidence checks remain in submission readiness."""
    project = workspace.project(project_id)
    invalid = {"ok": True, "state": "invalid"}
    try:
        authority = resolve_project_paper_authority(
            workspace.root, project_id, project_meta=project,
            multi_project=len(workspace.list_projects()) > 1,
        )
        if authority["status"] != "active":
            return {"ok": True, "state": authority["status"]}
        expected = authority["files"].get("claims.yml")
        if not expected:
            return {"ok": True, "state": "absent"}
        path = safe_path(workspace.root, f"{authority['relative_path']}/claims.yml", exists=True)
        limit = 1024 * 1024
        with path.open("rb") as stream:
            raw = stream.read(limit + 1)
        if len(raw) > limit:
            return {"ok": True, "state": "too_large"}
        if hashlib.sha256(raw).hexdigest() != expected:
            return {"ok": True, "state": "changed"}
        # Reuse only a verified projection, after rechecking authority and the actual bytes.
        # Read the key and value together so another request can safely replace the slot.
        identity = (workspace.root, project_id, authority["relative_path"], expected)
        cached = cache.get("last") if cache is not None else None
        if cached is not None and cached[0] == identity:
            return deepcopy(cached[1])
        doc = yaml.load(raw.decode("utf-8"), Loader=_PaperMemoryLoader)
        if not Draft202012Validator(_load_json_schema("claims.schema.json")).is_valid(doc):
            return invalid
        claims = doc["claims"]
        if len({c["id"] for c in claims}) != len(claims):
            return invalid
        counts = {key: 0 for key in ("gap", "draft", "supported", "rejected")}
        for claim in claims:
            counts[claim["status"]] += 1
        # Preserve file order within each group. Never forward free-form metadata,
        # private file paths, or source text through project snapshots and MCP.
        order = {name: i for i, name in enumerate(counts)}
        rows = []
        for claim in sorted(claims, key=lambda c: order[c["status"]])[:20]:
            row = {key: claim[key] for key in ("id", "status", "text")}
            if claim["status"] == "gap":
                row["gap_reason"] = claim["gap_reason"]
            for key in row:
                if len(row[key]) > 600:
                    row[key] = row[key][:600] + "…"
                row[key].encode("utf-8")
            rows.append(row)
        view = {"ok": True, "state": "available", "sha256": expected,
                "relative_path": authority["relative_path"], "total": len(claims),
                "counts": counts, "rows": rows}
        if cache is not None:
            # Keep one bounded response, never raw YAML, parsed documents, or caller edits.
            cache["last"] = (identity, deepcopy(view))
        return view
    except (OSError, ValueError, TypeError, KeyError, RecursionError, yaml.YAMLError):
        return invalid
