"""Shared `.paper/claims.yml` & `.paper/figures.yml` validation and reciprocity checks."""

from __future__ import annotations

import hashlib
import json
import posixpath
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator


EMBEDDED_SENTINELS = frozenset(
    {
        "embedded-in-manuscript",
        "embedded-in-supporting-information",
        "embedded-in-presentation",
    }
)
_SCHEMA_ROOT = (
    Path(__file__).resolve().parent / "skills_data" / "paper-memory-builder" / "references"
)


def _schema_file(name: str) -> Path:
    packaged = _SCHEMA_ROOT / name
    if packaged.is_file():
        return packaged
    return Path(__file__).resolve().parents[2] / "skills" / "paper-memory-builder" / "references" / name


def _load_json_schema(name: str) -> dict[str, Any]:
    return json.loads(_schema_file(name).read_text(encoding="utf-8"))


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def format_schema_path(absolute_path) -> str:
    parts: list[str] = []
    for p in absolute_path:
        if isinstance(p, int):
            if not parts:
                parts.append(f"[{p}]")
            else:
                parts[-1] = parts[-1] + f"[{p}]"
        else:
            parts.append(str(p))
    return ".".join(parts) if parts else "<root>"


def _resolve_safe_file(
    *,
    root_resolved: Path,
    rel_str: str,
    prefix: str,
    expected_sha256: str | None = None,
    require_exists: bool = True,
    expected_pid: str | None = None,
    allow_external_runs_json: bool = False,
    redact_path: bool = False,
) -> tuple[Path | None, list[str]]:
    errors: list[str] = []
    disp_path = "<redacted>" if redact_path else repr(rel_str)
    if not rel_str or any(ch in rel_str for ch in ("\r", "\n", "\x00")) or rel_str != rel_str.strip():
        return None, [f"{prefix}: artifact path {disp_path} must be a trimmed non-empty path without whitespace padding or newlines"]
    if rel_str.endswith(("/", "\\")):
        return None, [f"{prefix}: artifact path {disp_path} must name a file, not a directory path ending with a slash"]
    if "\\" in rel_str:
        return None, [f"{prefix}: artifact path {disp_path} must use canonical forward-slash POSIX separators"]
    art_path = Path(rel_str)
    if art_path.is_absolute() or art_path.anchor:
        return None, [f"{prefix}: artifact path {disp_path} must be relative to --evidence-root ({root_resolved})"]
    norm_posix = posixpath.normpath(rel_str)
    if not norm_posix or norm_posix in (".", "..") or norm_posix != rel_str:
        return None, [f"{prefix}: artifact path {disp_path} must be a canonical relative POSIX path without '.', '..', or redundant slashes"]
    if expected_pid is not None and len(art_path.parts) >= 1 and art_path.parts[0].lower() == ".research":
        in_own_proj = (
            len(art_path.parts) >= 3
            and art_path.parts[1].lower() == "projects"
            and art_path.parts[2] == expected_pid
        )
        is_runs_json = (
            allow_external_runs_json
            and len(art_path.parts) >= 3
            and art_path.suffix.lower() == ".json"
            and art_path.parent.name.lower() == "runs"
        )
        if not in_own_proj and not is_runs_json:
            return None, [
                f"{prefix}: nested project {expected_pid!r} artifact inside .research/ must belong to .research/projects/{expected_pid}/"
            ]
    cur = root_resolved
    try:
        if cur.is_symlink() or (getattr(cur.lstat(), "st_file_attributes", 0) & 0x400):
            return None, [f"{prefix}: artifact path {disp_path} must not traverse a symlink or junction"]
    except FileNotFoundError:
        pass
    except OSError as exc:
        return None, [f"{prefix}: artifact path {disp_path} cannot be inspected under --evidence-root: {type(exc).__name__}"]
    for part in art_path.parts:
        cur = cur / part
        try:
            if cur.is_symlink() or (getattr(cur.lstat(), "st_file_attributes", 0) & 0x400):
                return None, [f"{prefix}: artifact path {disp_path} must not traverse a symlink or junction"]
        except FileNotFoundError:
            pass
        except OSError as exc:
            return None, [f"{prefix}: artifact path {disp_path} cannot be inspected under --evidence-root: {type(exc).__name__}"]
    try:
        resolved = (root_resolved / art_path).resolve()
    except OSError as exc:
        return None, [f"{prefix}: artifact path {disp_path} cannot be resolved under --evidence-root: {type(exc).__name__}"]
    if not resolved.is_relative_to(root_resolved):
        return None, [f"{prefix}: artifact path {disp_path} escapes --evidence-root ({root_resolved})"]
    if resolved == root_resolved:
        return None, [f"{prefix}: artifact path {disp_path} must name a file inside --evidence-root, not the root directory itself"]
    if resolved != (root_resolved / art_path):
        return None, [f"{prefix}: artifact path {disp_path} must not traverse a symlink or junction"]
    if resolved.is_dir() or (not resolved.is_file() and (require_exists or expected_sha256)):
        return None, [f"{prefix}: artifact {disp_path} does not exist as a file under --evidence-root ({root_resolved})"]
    if resolved.is_file() and expected_sha256:
        try:
            actual = _file_sha256(resolved).lower()
        except OSError as exc:
            return None, [f"{prefix}: artifact {disp_path} is unreadable ({type(exc).__name__})"]
        if actual != str(expected_sha256).lower():
            errors.append(
                f"{prefix}: sha256 mismatch for {disp_path} (expected {expected_sha256}, found {actual})"
            )
    if resolved.is_file() or (not require_exists and expected_sha256 is None and not resolved.is_dir()):
        return resolved, errors
    return None, errors


def _is_exact_canonical_run_receipt(
    root_resolved: Path,
    canonical_runs_dir: Path | None,
    resolved_receipt: Path,
    raw_rel: str,
    expected_pid: str | None,
) -> bool:
    if canonical_runs_dir is None or resolved_receipt.parent != canonical_runs_dir:
        return False
    try:
        res_parts = resolved_receipt.relative_to(root_resolved).parts
    except ValueError:
        return False
    raw_parts = Path(raw_rel).parts
    if expected_pid is None:
        return (
            len(res_parts) == 3
            and res_parts[0].lower() == ".research"
            and res_parts[1].lower() == "runs"
            and len(raw_parts) == 3
            and raw_parts[0].lower() == ".research"
            and raw_parts[1].lower() == "runs"
        )
    return (
        len(res_parts) == 5
        and res_parts[0].lower() == ".research"
        and res_parts[1].lower() == "projects"
        and res_parts[2] == expected_pid
        and res_parts[3].lower() == "runs"
        and len(raw_parts) == 5
        and raw_parts[0].lower() == ".research"
        and raw_parts[1].lower() == "projects"
        and raw_parts[2] == expected_pid
        and raw_parts[3].lower() == "runs"
    )


def _infer_evidence_root(doc_path: Path) -> Path:
    resolved = doc_path.resolve()
    if resolved.parent.name.lower() == ".paper":
        base = resolved.parent.parent
        if base.parent.name.lower() == "projects" and base.parent.parent.name.lower() == ".research":
            return base.parent.parent.parent
        return base
    return resolved.parent


def _infer_expected_pid(evidence_root: Path, doc_path: Path | None = None) -> str | None:
    if doc_path is None:
        return None
    root_resolved = evidence_root.resolve()
    try:
        rel_parts = doc_path.resolve().relative_to(root_resolved).parts
        if len(rel_parts) >= 4 and rel_parts[0].lower() == ".research" and rel_parts[1].lower() == "projects":
            return rel_parts[2]
    except ValueError:
        pass
    return None


def _string_list_items(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    return [item.strip() for item in raw if isinstance(item, str) and item.strip()]


def _index_known_runs(receipts: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    indexed: dict[str, dict[str, Any]] = {}
    seen_cf: dict[str, str] = {}
    for idx, r in enumerate(receipts):
        if not isinstance(r, dict):
            continue
        rid = str(r.get("run_id") or f"unknown-{idx}")
        cf = rid.casefold()
        if rid in indexed or cf in seen_cf:
            prev_rid = seen_cf.get(cf, rid)
            dup_stub = {"run_id": rid, "_corrupt": "duplicate run receipt entries in ledger"}
            indexed[prev_rid] = {"run_id": prev_rid, "_corrupt": "duplicate run receipt entries in ledger"}
            indexed[rid] = dup_stub
        else:
            seen_cf[cf] = rid
            indexed[rid] = r
    return indexed


def _load_known_runs(evidence_root: Path, doc_path: Path | None = None) -> dict[str, dict[str, Any]]:
    from research_hub.run_provenance import _load_run_receipts_with_digests

    root_resolved = evidence_root.resolve()
    expected_pid = _infer_expected_pid(root_resolved, doc_path)
    receipts, _digests = _load_run_receipts_with_digests(root_resolved, expected_pid)
    return _index_known_runs(receipts)


def check_evidence_artifacts(
    path: Path,
    data: object,
    evidence_root: Path,
    *,
    strict: bool = False,
    run_receipts: list[dict[str, Any]] | None = None,
    receipt_digests: dict[str, str] | None = None,
) -> list[str]:
    if not isinstance(data, dict):
        return []
    claims = data.get("claims")
    if not isinstance(claims, list):
        return []
    root_resolved = evidence_root.resolve()
    expected_pid = _infer_expected_pid(root_resolved, path)
    canonical_runs_dir = (
        (
            (root_resolved / ".research" / "projects" / expected_pid / "runs").resolve()
            if expected_pid is not None
            else (root_resolved / ".research" / "runs").resolve()
        )
        if strict
        else None
    )
    if strict:
        if run_receipts is not None:
            known_runs = _index_known_runs(run_receipts)
        else:
            from research_hub.run_provenance import _load_run_receipts_with_digests

            try:
                loaded_receipts, loaded_digests = _load_run_receipts_with_digests(
                    root_resolved, expected_pid
                )
            except ValueError as exc:
                return [f"{path}: {exc}"]
            run_receipts = loaded_receipts
            if receipt_digests is None:
                receipt_digests = loaded_digests
            known_runs = _index_known_runs(loaded_receipts)
    else:
        known_runs = {}
    receipt_validator = None
    design_brief_checker = None
    brief_path_resolver = None
    if strict:
        from research_hub.design_brief import check_design_brief_readiness
        from research_hub.run_provenance import _design_brief_for_project, _load_receipt_validator

        receipt_validator = _load_receipt_validator()
        design_brief_checker = check_design_brief_readiness
        brief_path_resolver = _design_brief_for_project
    errors: list[str] = []
    seen_claim_ids: set[str] = set()
    for idx, claim in enumerate(claims):
        if not isinstance(claim, dict):
            continue
        raw_claim_id = claim.get("id")
        if strict and isinstance(raw_claim_id, str) and raw_claim_id.strip():
            norm_cid = raw_claim_id.strip()
            if norm_cid in seen_claim_ids:
                errors.append(f"{path}: claims[{idx}]: duplicate claim id {norm_cid!r}")
            else:
                seen_claim_ids.add(norm_cid)
        is_rejected = claim.get("status") == "rejected"
        digests = claim.get("artifact_digests")
        digests_map = digests if isinstance(digests, dict) else {}
        declared_artifacts: set[str] = set()
        ev_type = str(claim.get("evidence_type") or "").strip() if strict else ""
        exec_status = str(claim.get("execution_status") or "").strip() if strict else ""
        artifact_receipts: list[tuple[str, str, Path, Path]] = []
        artifacts = claim.get("evidence_artifacts")
        if isinstance(artifacts, list):
            for art_idx, artifact in enumerate(artifacts):
                if not isinstance(artifact, str):
                    continue
                declared_artifacts.add(artifact)
                loc = f"{path}: claims[{idx}].evidence_artifacts[{art_idx}]"
                exp_digest = digests_map.get(artifact)
                if artifact in digests_map and (
                    not isinstance(exp_digest, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", exp_digest)
                ):
                    errors.append(f"{loc}: artifact_digests[{artifact!r}] must be a valid sha256 string")
                    exp_digest = None
                if strict:
                    res, errs = _resolve_safe_file(
                        root_resolved=root_resolved,
                        rel_str=artifact,
                        prefix=loc,
                        expected_sha256=None,
                        require_exists=False,
                        expected_pid=expected_pid,
                        allow_external_runs_json=True,
                    )
                    rel_parts = res.relative_to(root_resolved).parts if res is not None else ()
                    is_runs_receipt = (
                        res is not None
                        and res.suffix.lower() == ".json"
                        and len(rel_parts) >= 3
                        and rel_parts[0].lower() == ".research"
                        and res.parent.name.lower() == "runs"
                    )
                    if is_runs_receipt:
                        assert res is not None
                        errors.extend(errs)
                        is_canon_receipt = _is_exact_canonical_run_receipt(
                            root_resolved, canonical_runs_dir, res, artifact, expected_pid
                        )
                        if is_canon_receipt and not (root_resolved / artifact).is_symlink():
                            if not is_rejected and res.stem not in known_runs:
                                errors.append(f"{loc}: artifact does not exist: {artifact}")
                            elif exp_digest is not None:
                                if receipt_digests is not None:
                                    snap_sha = receipt_digests.get(res.stem)
                                    if snap_sha is None:
                                        errors.append(
                                            f"{loc}: sha256 digest unavailable in verified receipt snapshot for {artifact!r}"
                                        )
                                    elif snap_sha.lower() != str(exp_digest).lower():
                                        errors.append(
                                            f"{loc}: sha256 mismatch for {artifact!r} (expected {exp_digest}, found {snap_sha})"
                                        )
                                elif res.stem in known_runs and not known_runs[res.stem].get("_corrupt"):
                                    if res.is_file():
                                        actual_dig = _file_sha256(res).lower()
                                        if actual_dig != str(exp_digest).lower():
                                            errors.append(
                                                f"{loc}: sha256 mismatch for {artifact!r} (expected {exp_digest}, found {actual_dig})"
                                            )
                                    else:
                                        errors.append(
                                            f"{loc}: artifact {artifact!r} does not exist as a file under --evidence-root ({root_resolved})"
                                        )
                        artifact_receipts.append((loc, res.stem, res, root_resolved / artifact))
                    else:
                        res, errs = _resolve_safe_file(
                            root_resolved=root_resolved,
                            rel_str=artifact,
                            prefix=loc,
                            expected_sha256=exp_digest,
                            require_exists=not is_rejected,
                            expected_pid=expected_pid,
                        )
                        errors.extend(errs)
                else:
                    res, errs = _resolve_safe_file(
                        root_resolved=root_resolved,
                        rel_str=artifact,
                        prefix=loc,
                        expected_sha256=exp_digest,
                        require_exists=not is_rejected,
                        expected_pid=expected_pid,
                    )
                    errors.extend(errs)
        for d_key, d_val in digests_map.items():
            d_loc = f"{path}: claims[{idx}].artifact_digests[{d_key!r}]"
            if (
                not isinstance(d_key, str)
                or not d_key
                or any(ch in d_key for ch in ("\r", "\n", "\x00"))
                or d_key != d_key.strip()
            ):
                errors.append(
                    f"{d_loc}: artifact_digests key must be a trimmed non-empty path without whitespace padding or newlines"
                )
                continue
            if d_key not in declared_artifacts:
                errors.append(f"{d_loc}: artifact_digests key {d_key!r} is not listed in evidence_artifacts")
            if not isinstance(d_val, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", d_val):
                errors.append(f"{d_loc}: digest value must be a valid 64-char hex sha256 string")
        if strict:
            assert receipt_validator is not None
            assert design_brief_checker is not None
            assert brief_path_resolver is not None

            def _validate_receipt_ref(ref_loc: str, rid: str, receipt: dict[str, Any]) -> None:
                if receipt.get("_corrupt"):
                    errors.append(
                        f"{ref_loc}: run receipt {rid!r} is corrupt JSON ({receipt['_corrupt']})"
                    )
                    return
                raw_pid = receipt.get("project_id")
                if raw_pid != expected_pid:
                    errors.append(
                        f"{ref_loc}: run receipt {rid!r} belongs to a different project (expected {expected_pid!r})"
                    )
                schema_errs = sorted(receipt_validator.iter_errors(receipt), key=lambda err: list(err.path))
                if schema_errs:
                    errors.append(
                        f"{ref_loc}: run receipt {rid!r} failed schema: {_safe_schema_error_message(schema_errs[0])}"
                    )
                rec_exec = receipt.get("execution") if isinstance(receipt.get("execution"), dict) else {}
                rec_status = str(rec_exec.get("status") or "").strip()
                rec_rev = receipt.get("design_revision") if isinstance(receipt.get("design_revision"), dict) else {}
                if (claim.get("status") == "supported" or exec_status == "completed") and rec_status != "completed":
                    safe_status = (
                        rec_status
                        if rec_status in {"started", "completed", "failed", "abandoned", "unknown"}
                        else "<invalid>"
                    )
                    errors.append(
                        f"{ref_loc}: run receipt {rid!r} has status {safe_status!r} (expected 'completed')"
                    )

                rec_inputs = receipt.get("inputs")
                if rec_inputs is not None and not isinstance(rec_inputs, list):
                    errors.append(
                        f"{ref_loc}: run receipt {rid!r} inputs must be a list"
                    )
                elif isinstance(rec_inputs, list):
                    for i_idx, in_item in enumerate(rec_inputs):
                        in_path = in_item.get("path") if isinstance(in_item, dict) else None
                        if not isinstance(in_path, str) or not in_path.strip():
                            errors.append(
                                f"{ref_loc}.inputs[{i_idx}]: run receipt input is missing a valid path"
                            )
                            continue
                        in_sha = in_item.get("sha256")
                        if not isinstance(in_sha, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", in_sha):
                            errors.append(
                                f"{ref_loc}.inputs[{i_idx}]: run receipt input lacks a valid sha256 digest"
                            )
                            continue
                        _ri, ierrs = _resolve_safe_file(
                            root_resolved=root_resolved,
                            rel_str=in_path,
                            prefix=f"{ref_loc}.inputs[{i_idx}]",
                            expected_sha256=in_sha,
                            expected_pid=expected_pid,
                            redact_path=True,
                        )
                        errors.extend(ierrs)

                rec_script_path = rec_exec.get("script_path")
                if rec_script_path is not None:
                    if not isinstance(rec_script_path, str) or not rec_script_path.strip():
                        errors.append(
                            f"{ref_loc}.execution.script_path: must be a non-empty path string"
                        )
                    else:
                        rec_script_sha = rec_exec.get("script_sha256")
                        if not isinstance(rec_script_sha, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", rec_script_sha):
                            errors.append(
                                f"{ref_loc}.execution: script_path lacks a valid script_sha256 digest"
                            )
                        else:
                            _rs, serrs = _resolve_safe_file(
                                root_resolved=root_resolved,
                                rel_str=rec_script_path,
                                prefix=f"{ref_loc}.execution.script_path",
                                expected_sha256=rec_script_sha,
                                expected_pid=expected_pid,
                                redact_path=True,
                            )
                            errors.extend(serrs)

                canonical_brief: Path | None = None
                expected_brief_rel: str | None = None
                brief_path_ok = True
                try:
                    canonical_brief = brief_path_resolver(root_resolved, expected_pid)
                    canonical_brief_resolved = canonical_brief.resolve()
                    expected_brief_rel = (
                        canonical_brief_resolved.relative_to(root_resolved).as_posix()
                        if canonical_brief_resolved.is_relative_to(root_resolved)
                        else None
                    )
                except (ValueError, OSError) as exc:
                    brief_path_ok = False
                    errors.append(
                        f"{ref_loc}: run receipt {rid!r} design_brief path is unreadable or invalid ({type(exc).__name__})"
                    )
                rec_brief_path = rec_rev.get("brief_path")
                if (
                    rec_brief_path is not None
                    and expected_brief_rel is not None
                    and rec_brief_path != expected_brief_rel
                ):
                    errors.append(
                        f"{ref_loc}: run receipt {rid!r} references unexpected brief_path (expected {expected_brief_rel!r})"
                    )

                if rec_rev.get("classification") == "confirmatory":
                    if expected_brief_rel is not None and not rec_brief_path:
                        errors.append(
                            f"{ref_loc}: confirmatory run receipt {rid!r} lacks brief_path"
                        )
                    b_sha = rec_rev.get("brief_sha256")
                    if not isinstance(b_sha, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", b_sha):
                        errors.append(
                            f"{ref_loc}: confirmatory run receipt {rid!r} lacks a valid brief_sha256"
                        )
                    if rec_status == "completed" and not (receipt.get("inputs") or receipt.get("outputs")):
                        errors.append(
                            f"{ref_loc}: confirmatory run receipt {rid!r} must bind inputs or outputs"
                        )
                    if brief_path_ok and canonical_brief is not None:
                        try:
                            brief_info = design_brief_checker(
                                canonical_brief,
                                target_stage="confirmatory",
                            )
                            if not brief_info.get("ready_for_confirmatory"):
                                errors.append(
                                    f"{ref_loc}: confirmatory run receipt {rid!r} lacks a confirmatory-ready design_brief"
                                )
                        except (ValueError, OSError) as exc:
                            errors.append(
                                f"{ref_loc}: confirmatory run receipt {rid!r} failed brief validation ({type(exc).__name__})"
                            )

                rec_outputs = receipt.get("outputs")
                needs_outputs = (
                    rec_status == "completed"
                    or claim.get("status") == "supported"
                    or exec_status == "completed"
                )
                if rec_outputs is None or not isinstance(rec_outputs, list):
                    errors.append(
                        f"{ref_loc}: run receipt {rid!r} outputs must be a list"
                    )
                elif needs_outputs and not rec_outputs:
                    errors.append(
                        f"{ref_loc}: completed run receipt {rid!r} has no outputs"
                    )
                if isinstance(rec_outputs, list) and rec_outputs:
                    for o_idx, out_item in enumerate(rec_outputs):
                        out_path = out_item.get("path") if isinstance(out_item, dict) else None
                        if not isinstance(out_path, str) or not out_path.strip():
                            errors.append(
                                f"{ref_loc}.outputs[{o_idx}]: run receipt output is missing a valid path"
                            )
                            continue
                        out_sha = out_item.get("sha256")
                        if not isinstance(out_sha, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", out_sha):
                            errors.append(
                                f"{ref_loc}.outputs[{o_idx}]: run receipt output lacks a valid sha256 digest"
                            )
                            continue
                        _ro, oerrs = _resolve_safe_file(
                            root_resolved=root_resolved,
                            rel_str=out_path,
                            prefix=f"{ref_loc}.outputs[{o_idx}]",
                            expected_sha256=out_sha,
                            expected_pid=expected_pid,
                            redact_path=True,
                        )
                        errors.extend(oerrs)

            validated_rids: set[str] = set()
            run_ids = claim.get("run_ids")
            if isinstance(run_ids, list):
                for r_idx, rid in enumerate(run_ids):
                    if not isinstance(rid, str) or not rid.strip():
                        continue
                    if rid != rid.strip() or any(ch in rid for ch in ("\r", "\n", "\x00")):
                        errors.append(
                            f"{path}: claims[{idx}].run_ids[{r_idx}]: run_id {rid!r} must not contain leading/trailing whitespace or newlines"
                        )
                        continue
                    receipt = known_runs.get(rid)
                    if receipt is None:
                        errors.append(
                            f"{path}: claims[{idx}].run_ids[{r_idx}]: declared run receipt {rid!r} does not exist"
                        )
                        continue
                    validated_rids.add(rid)
                    _validate_receipt_ref(f"{path}: claims[{idx}].run_ids[{r_idx}]", rid, receipt)
            for art_loc, art_rid, art_path, art_raw_path in artifact_receipts:
                if art_raw_path.is_symlink():
                    _validate_receipt_ref(art_loc, art_rid, {"_corrupt": "run receipt cannot be a symlink"})
                    validated_rids.add(art_rid)
                    continue
                if not _is_exact_canonical_run_receipt(
                    root_resolved,
                    canonical_runs_dir,
                    art_path,
                    art_raw_path.relative_to(root_resolved).as_posix(),
                    expected_pid,
                ):
                    errors.append(
                        f"{art_loc}: run receipt {art_rid!r} path is outside canonical runs directory for project {expected_pid!r}"
                    )
                    continue
                if not art_raw_path.name.endswith(".json"):
                    _validate_receipt_ref(
                        art_loc,
                        art_rid,
                        {"_corrupt": "receipt filename must use lowercase '.json' extension"},
                    )
                    validated_rids.add(art_rid)
                    continue
                if art_rid in validated_rids and art_rid in known_runs:
                    continue
                if art_rid in known_runs:
                    validated_rids.add(art_rid)
                    _validate_receipt_ref(art_loc, art_rid, known_runs[art_rid])
                    continue
                if run_receipts is not None:
                    if not is_rejected:
                        _validate_receipt_ref(
                            art_loc,
                            art_rid,
                            {"_corrupt": f"run receipt {art_rid!r} absent from verified ledger snapshot"},
                        )
                    continue
                from research_hub.run_provenance import _is_valid_run_id

                if not _is_valid_run_id(art_rid):
                    _validate_receipt_ref(art_loc, "<invalid-run-id>", {"_corrupt": "receipt filename is not a valid run_id"})
                    continue
                try:
                    raw_rec = json.loads(art_path.read_text(encoding="utf-8"))
                except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                    raw_rec = {"_corrupt": f"unreadable or invalid receipt JSON ({type(exc).__name__})"}
                if not isinstance(raw_rec, dict):
                    raw_rec = {"_corrupt": "run receipt JSON must be an object"}
                elif any(str(k).startswith("_") for k in raw_rec.keys()):
                    raw_rec = {"_corrupt": "receipt JSON contains reserved internal field"}
                elif raw_rec.get("run_id") != art_rid:
                    raw_rec = {
                        "_corrupt": f"receipt filename {art_path.name!r} does not match receipt run_id"
                    }
                validated_rids.add(art_rid)
                _validate_receipt_ref(art_loc, art_rid, raw_rec)
            if not is_rejected and claim.get("status") == "supported":
                if not ev_type:
                    errors.append(
                        f"{path}: claims[{idx}]: supported claim must declare explicit `evidence_type`"
                    )
                if ev_type == "run_receipt" and not validated_rids:
                    errors.append(
                        f"{path}: claims[{idx}]: supported claim with `evidence_type: run_receipt` must link a valid run receipt"
                    )
                has_files = isinstance(artifacts, list) and len(artifacts) > 0
                anchors = claim.get("manuscript_anchors")
                has_typed_anchors = (
                    isinstance(anchors, list)
                    and len(anchors) > 0
                    and ev_type in {"source_passage", "formal_proof", "qualitative_coding", "conceptual_mapping"}
                )
                if not (has_files or has_typed_anchors):
                    errors.append(
                        f"{path}: claims[{idx}]: supported claim must carry verifiable evidence_artifacts or typed manuscript_anchors"
                    )
    return errors


class _PaperMemoryLoader(yaml.SafeLoader):
    """Do not silently replace an earlier claim list or decision with a duplicate key."""

    def construct_mapping(self, node, deep=False):
        seen = set()
        for key, _ in node.value:
            if isinstance(key, yaml.ScalarNode):
                token = (key.tag, key.value)
                if token in seen:
                    raise yaml.constructor.ConstructorError(
                        None, None, "duplicate paper memory key", key.start_mark
                    )
                seen.add(token)
        return super().construct_mapping(node, deep=deep)


def _load_yaml_doc(path: Path) -> tuple[Any, list[str]]:
    if not path.exists():
        return None, [f"{path}: file not found"]
    try:
        data = yaml.load(path.read_text(encoding="utf-8"), Loader=_PaperMemoryLoader)
    except (OSError, ValueError, RecursionError) as exc:
        return None, [f"{path}: file is unreadable ({type(exc).__name__})"]
    except yaml.YAMLError as exc:
        from research_hub.design_brief import format_yaml_error

        return None, [f"{path}: {format_yaml_error(exc)}"]
    if data is None:
        return None, [f"{path}: file is empty"]
    return data, []


def _extract_display_items(doc: dict[str, Any]) -> list[tuple[str, int, dict[str, Any]]]:
    items: list[tuple[str, int, dict[str, Any]]] = []
    for key in ("figures", "tables"):
        raw = doc.get(key)
        if isinstance(raw, list):
            for idx, entry in enumerate(raw):
                if isinstance(entry, dict):
                    items.append((key, idx, entry))
    return items


def check_reciprocity(
    *,
    claims_path: Path,
    claims_data: dict[str, Any],
    figures_path: Path,
    figures_data: dict[str, Any],
) -> list[str]:
    """Check two-way links between claims[].figure_or_table and figures[]/tables[].supports_claims."""
    errors: list[str] = []
    claims = claims_data.get("claims")
    if not isinstance(claims, list):
        return []
    claims_by_id: dict[str, dict[str, Any]] = {}
    for idx, c in enumerate(claims):
        if not isinstance(c, dict) or not isinstance(c.get("id"), str) or not c["id"].strip():
            continue
        cid_key = c["id"].strip()
        if cid_key in claims_by_id:
            errors.append(f"{claims_path}: claims[{idx}]: duplicate claim id {cid_key!r}")
        else:
            claims_by_id[cid_key] = c
    displays = _extract_display_items(figures_data)
    displays_by_id: dict[str, dict[str, Any]] = {}
    for section, idx, entry in displays:
        did = entry.get("id")
        if isinstance(did, str) and did.strip():
            did_key = did.strip()
            if did_key in displays_by_id:
                errors.append(f"{figures_path}: {section}[{idx}]: duplicate display id {did_key!r}")
            else:
                displays_by_id[did_key] = entry

    for idx, claim in enumerate(claims):
        if not isinstance(claim, dict) or claim.get("status") == "rejected":
            continue
        raw_cid = claim.get("id")
        cid = raw_cid.strip() if isinstance(raw_cid, str) else ""
        fig_refs = claim.get("figure_or_table")
        if fig_refs is None:
            continue
        if not isinstance(fig_refs, list):
            errors.append(f"{claims_path}: claims[{idx}].figure_or_table must be a list")
            continue
        for ref_idx, ref in enumerate(fig_refs):
            if not isinstance(ref, str) or not ref.strip():
                errors.append(f"{claims_path}: claims[{idx}].figure_or_table[{ref_idx}] must be a non-empty string")
                continue
            if ref != ref.strip() or any(ch in ref for ch in ("\r", "\n", "\x00")):
                errors.append(f"{claims_path}: claims[{idx}].figure_or_table[{ref_idx}] must not contain leading/trailing whitespace or newlines")
                continue
            ref_clean = ref
            target = displays_by_id.get(ref_clean)
            if target is None:
                errors.append(
                    f"{claims_path}: claims[{idx}].figure_or_table references unknown display {ref_clean!r} not in {figures_path}"
                )
                continue
            supported = _string_list_items(target.get("supports_claims"))
            if cid and cid not in supported:
                errors.append(
                    f"{claims_path}: reciprocity mismatch — {cid} references {ref_clean!r}, but {ref_clean!r}.supports_claims in {figures_path} omits {cid!r}"
                )

    for section, idx, entry in displays:
        raw_did = entry.get("id")
        did = raw_did.strip() if isinstance(raw_did, str) else ""
        raw_sup = entry.get("supports_claims")
        if raw_sup is None:
            continue
        if not isinstance(raw_sup, list):
            errors.append(f"{figures_path}: {section}[{idx}].supports_claims must be a list")
            continue
        for s_idx, cid in enumerate(raw_sup):
            if not isinstance(cid, str) or not cid.strip():
                errors.append(f"{figures_path}: {section}[{idx}].supports_claims[{s_idx}] must be a non-empty string")
                continue
            if cid != cid.strip() or any(ch in cid for ch in ("\r", "\n", "\x00")):
                errors.append(f"{figures_path}: {section}[{idx}].supports_claims[{s_idx}] must not contain leading/trailing whitespace or newlines")
                continue
            cid_clean = cid
            claim = claims_by_id.get(cid_clean)
            if claim is None:
                errors.append(
                    f"{figures_path}: {section}[{idx}].supports_claims references unknown claim {cid_clean!r} not in {claims_path}"
                )
                continue
            if claim.get("status") == "rejected":
                errors.append(
                    f"{figures_path}: {section}[{idx}].supports_claims references rejected claim {cid_clean!r} in {claims_path}; remove stale link or update claim status"
                )
                continue
            fig_refs = _string_list_items(claim.get("figure_or_table"))
            if did and did not in fig_refs:
                errors.append(
                    f"{figures_path}: reciprocity mismatch — {did}.supports_claims lists {cid_clean!r}, but {cid_clean!r}.figure_or_table in {claims_path} omits {did!r}"
                )
    return errors


_DOC_MAX_TEXT_BYTES = 10 * 1024 * 1024
_DOCX_MAX_ZIP_BYTES = 50 * 1024 * 1024
_DOCX_MAX_XML_BYTES = 20 * 1024 * 1024

_DISPLAY_LOCATOR_RE = re.compile(
    r"\b(?:Supplementary\s+)?(Figure|Fig\.?|Table|Tab\.?|Slide|Equation|Eq\.?|Algorithm|Listing|Box|Scheme)\s+"
    r"([A-Za-z]?\d+(?:[.\-]\d+)*[a-zA-Z]?)\b",
    re.IGNORECASE,
)
_LABEL_LOCATOR_RE = re.compile(r"\\label\{([^}\r\n]+)\}")
_SECTION_LOCATOR_RE = re.compile(
    r"(?:§\s*|(?:\b(?:Section|Sec\.?)\s+))([A-Za-z]?\d+(?:\.\d+)*|[IVXLCDM]+)(?![A-Za-z0-9.])",
    re.IGNORECASE,
)
_MD_HEADING_ANCHOR_RE = re.compile(r"^\s*#{1,6}\s+(.+?)\s*$")
_EXTERNAL_ANCHOR_RE = re.compile(
    r"(?:\b(?:of|in|from)\s+(?:[A-Z][A-Za-z'\-]+(?:\s+(?:and|&)\s+[A-Z][A-Za-z'\-]+|\s+et\s+al\.?)?\s*(?:\(\d{4}[a-z]?\)|\d{4}[a-z]?\b)|(?i:cited|external)\b)"
    r"|\([A-Z][A-Za-z'\-]+(?:\s+(?:and|&)\s+[A-Z][A-Za-z'\-]+|\s+et\s+al\.?)?,?\s*\d{4}[a-z]?\)"
    r"|\b(?i:doi:\s*\S+|arXiv:\s*\S+))"
)


def extract_document_text(path: Path) -> str | None:
    """Safely extract bounded UTF-8 text from .md, .tex, .txt, or .docx files.

    Returns ``None`` if the file is a symlink/junction, has an unsupported
    extension, is unreadable, or (for ``.docx``) is not a valid ZIP/XML
    WordprocessingML container.
    """
    try:
        if path.is_symlink() or (getattr(path.lstat(), "st_file_attributes", 0) & 0x400):
            return None
        if not path.is_file():
            return None
    except OSError:
        return None
    ext = path.suffix.lower()
    if ext in {".md", ".tex", ".txt"}:
        try:
            with path.open("rb") as handle:
                raw = handle.read(_DOC_MAX_TEXT_BYTES)
        except OSError:
            return None
        return raw.decode("utf-8", errors="replace")
    if ext == ".docx":
        try:
            if path.stat().st_size > _DOCX_MAX_ZIP_BYTES:
                return None
            with zipfile.ZipFile(path, "r") as zf:
                try:
                    info = zf.getinfo("word/document.xml")
                except KeyError:
                    return None
                if info.file_size > _DOCX_MAX_XML_BYTES:
                    return None
                with zf.open(info, "r") as member:
                    xml_bytes = member.read(_DOCX_MAX_XML_BYTES + 1)
        except (OSError, zipfile.BadZipFile, RuntimeError):
            return None
        if len(xml_bytes) > _DOCX_MAX_XML_BYTES:
            return None
        if b"<!ENTITY" in xml_bytes.upper():
            return None
        try:
            root = ET.fromstring(xml_bytes)
        except ET.ParseError:
            return None
        paragraphs: list[str] = []
        for elem in root.iter():
            tag_local = elem.tag.rsplit("}", 1)[-1]
            if tag_local == "p":
                para = "".join(elem.itertext()).strip()
                if para:
                    paragraphs.append(para)
        if paragraphs:
            return "\n".join(paragraphs)
        return "".join(root.itertext())
    return None


def _is_valid_embedded_locator(raw_loc: Any) -> bool:
    if not isinstance(raw_loc, str):
        return False
    from research_hub.design_brief import _is_unresolved_marker, _strip_emphasis_for_tokens

    loc_str = raw_loc.strip()
    norm_loc = re.sub(r"^[>*_`~\s]+|[*_`~\s]+$", "", _strip_emphasis_for_tokens(loc_str)).strip()
    loc_no_labels = re.sub(r"\\label\{[^}\r\n]+\}", "label", loc_str)
    return (
        bool(loc_str)
        and bool(norm_loc)
        and bool(re.search(r"[^\W_]", norm_loc, re.UNICODE))
        and not _is_unresolved_marker(loc_str)
        and not re.search(r"<[^<>]{1,80}>|\[[^\[\]]{1,80}\]|\{[^\{\}]{1,80}\}|\.{3,}", loc_no_labels)
        and not re.search(
            r"(?:^|[^A-Za-z0-9])(?:TODO|TBD|FIXME|XXX|PENDING|UNKNOWN|PLACEHOLDER|NA|NONE|NULL|NIL|NOT[-_\s]?APPLICABLE)(?:$|[^A-Za-z0-9])",
            norm_loc,
            re.I,
        )
        and not re.search(r"(?:^|[^A-Za-z0-9])N\s*/\s*A(?:$|[^A-Za-z0-9])", norm_loc, re.I)
        and not re.match(r"^not[-_\s]?applicable\b", norm_loc, re.I)
    )


def _section_number_in_document(sec_num: str, doc_text: str) -> bool:
    esc = re.escape(sec_num)
    heading_pat = re.compile(
        rf"(?im)^\s*(?:"
        rf"(?:#{{1,6}}\s+|\\(?:sub)*section\*?\{{|\\chapter\*?\{{|\\paragraph\*?\{{|(?:Section|Sec\.?|§)\s*)"
        rf"(?:(?:Section|Sec\.?|§)\s*)?{esc}(?![A-Za-z0-9]|\.\d)(?:[\s.:}}\)\-—–]|$)"
        rf"|{esc}(?![A-Za-z0-9.])(?:[\s:}}\)\-—–]|$)"
        rf")"
    )
    if heading_pat.search(doc_text):
        return True
    in_heading_pat = re.compile(
        rf"(?im)^(?:#{{1,6}}\s+|\\(?:sub)*section\*?\{{).*?(?:§\s*|\b(?:Section|Sec\.?)\s+){esc}(?![A-Za-z0-9]|\.\d)"
    )
    if in_heading_pat.search(doc_text):
        return True
    if re.search(rf"\\label\{{(?:sec:|section:)?{esc}\}}", doc_text, re.IGNORECASE):
        return True
    # Also resolve auto-numbered LaTeX \section / \subsection / \subsubsection headings.
    sec_idx = sub_idx = subsub_idx = 0
    for raw_line in doc_text.splitlines():
        line = re.sub(r"(?<!\\)%.*$", "", raw_line).strip()
        if not line:
            continue
        for cmd in re.finditer(r"\\((?:sub){0,2})section(?!\*)\s*\{", line):
            depth = len(cmd.group(1)) // 3
            if depth == 0:
                sec_idx += 1
                sub_idx = 0
                subsub_idx = 0
                num_str = str(sec_idx)
            elif depth == 1:
                if sec_idx == 0:
                    sec_idx = 1
                sub_idx += 1
                subsub_idx = 0
                num_str = f"{sec_idx}.{sub_idx}"
            else:
                if sec_idx == 0:
                    sec_idx = 1
                if sub_idx == 0:
                    sub_idx = 1
                subsub_idx += 1
                num_str = f"{sec_idx}.{sub_idx}.{subsub_idx}"
            if num_str == sec_num:
                return True
    return False


def _heading_text_in_document(heading_text: str, doc_text: str) -> bool:
    cleaned = re.sub(r"\s+", " ", heading_text.strip().strip("#").strip())
    if not cleaned:
        return False
    target = cleaned.casefold()
    for raw_line in doc_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        md_m = re.match(r"^#{1,6}\s+(.+?)\s*#*$", line)
        if md_m:
            cand = re.sub(r"\s+", " ", md_m.group(1)).casefold()
            if target == cand or target in cand:
                return True
            continue
        tex_m = re.search(r"\\(?:sub)*section\*?\{([^}]*)\}", line, re.IGNORECASE)
        if tex_m:
            cand = re.sub(r"\s+", " ", tex_m.group(1)).casefold()
            if target == cand or target in cand:
                return True
            continue
        plain = re.sub(r"\s+", " ", line).casefold()
        if plain == target:
            return True
    return False


def _locator_present_in_document(locator: str, doc_text: str) -> bool:
    doc_norm = re.sub(r"\s+", " ", doc_text)
    labels = _LABEL_LOCATOR_RE.findall(locator)
    if labels:
        for lbl in labels:
            if re.search(rf"\\label\{{\s*{re.escape(lbl)}\s*\}}", doc_text):
                return True
        return False
    displays = _DISPLAY_LOCATOR_RE.findall(locator)
    if displays:
        for kind, num in displays:
            kind_l = kind.lower().rstrip(".")
            if kind_l in {"figure", "fig"}:
                pat = re.compile(rf"\b(?:Figure|Fig\.?)\s+{re.escape(num)}(?![0-9]|\.\d)", re.IGNORECASE)
            elif kind_l in {"table", "tab"}:
                pat = re.compile(rf"\b(?:Table|Tab\.?)\s+{re.escape(num)}(?![0-9]|\.\d)", re.IGNORECASE)
            elif kind_l in {"equation", "eq"}:
                pat = re.compile(rf"\b(?:Equation|Eq\.?)\s+{re.escape(num)}(?![0-9]|\.\d)", re.IGNORECASE)
            else:
                pat = re.compile(rf"\b{re.escape(kind_l)}\s+{re.escape(num)}(?![0-9]|\.\d)", re.IGNORECASE)
            if pat.search(doc_norm):
                return True
        return False
    sections = _SECTION_LOCATOR_RE.findall(locator)
    if sections:
        return any(_section_number_in_document(sec_num, doc_text) for sec_num in sections)
    cleaned = re.sub(r"\(\s*pp?\.\s*[^)]+\)", "", locator, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" \t\r\n.,;:-")
    if not cleaned:
        return False
    doc_cf = doc_norm.casefold()
    if cleaned.casefold() in doc_cf:
        return True
    if ":" in cleaned:
        tail = cleaned.split(":", 1)[1].strip()
        if len(tail) >= 4 and tail.casefold() in doc_cf:
            return True
    return False


def _discover_single_in_scope_manuscript(
    root_resolved: Path, expected_pid: str | None
) -> list[tuple[str, str]]:
    search_root = (
        root_resolved / ".research" / "projects" / expected_pid
        if expected_pid is not None
        else root_resolved
    )
    if not search_root.is_dir():
        return []
    candidate_dirs = [
        search_root,
        search_root / "paper",
        search_root / "manuscript",
        search_root / "drafts",
    ]
    if expected_pid is None:
        candidate_dirs.append(search_root / "docs")
    seen: set[Path] = set()
    candidates: list[Path] = []
    excluded_names = {
        "readme.md",
        "design_brief.md",
        "run_log.md",
        "decisions.md",
        "open_questions.md",
        "changelog.md",
        "agents.md",
        "contributing.md",
    }
    for cdir in candidate_dirs:
        try:
            if (
                not cdir.is_dir()
                or cdir.is_symlink()
                or (getattr(cdir.lstat(), "st_file_attributes", 0) & 0x400)
            ):
                continue
            for child in sorted(cdir.iterdir()):
                if not child.is_file():
                    continue
                if child.suffix.lower() not in {".md", ".tex", ".txt", ".docx"}:
                    continue
                if child.name.lower() in excluded_names:
                    continue
                is_named_ms = child.stem.lower() in {"manuscript", "paper", "draft"}
                in_ms_subdir = cdir.name.lower() in {"paper", "manuscript", "drafts"}
                if not (is_named_ms or in_ms_subdir):
                    continue
                rel_str = child.relative_to(root_resolved).as_posix()
                res, errs = _resolve_safe_file(
                    root_resolved=root_resolved,
                    rel_str=rel_str,
                    prefix="manuscript",
                    require_exists=True,
                    expected_pid=expected_pid,
                )
                if res is not None and not errs and res not in seen:
                    seen.add(res)
                    candidates.append(res)
        except OSError:
            continue
    if len(candidates) != 1:
        return []
    only_path = candidates[0]
    text = extract_document_text(only_path)
    if text is None:
        return []
    return [(only_path.relative_to(root_resolved).as_posix(), text)]


def _check_claim_manuscript_anchors(
    *,
    claims_path: Path,
    claims_list: list[Any],
    root_resolved: Path,
    expected_pid: str | None,
    fig_data: dict[str, Any] | None,
) -> list[str]:
    structural_refs: list[tuple[int, int, str, list[str], str | None]] = []
    for idx, claim in enumerate(claims_list):
        if not isinstance(claim, dict) or claim.get("status") == "rejected":
            continue
        anchors = claim.get("manuscript_anchors")
        if not isinstance(anchors, list):
            continue
        for a_idx, raw_anchor in enumerate(anchors):
            if not isinstance(raw_anchor, str) or not raw_anchor.strip():
                continue
            anchor = raw_anchor.strip()
            if _EXTERNAL_ANCHOR_RE.search(anchor):
                continue
            md_m = _MD_HEADING_ANCHOR_RE.match(anchor)
            md_heading = md_m.group(1).strip() if md_m else None
            sec_nums = _SECTION_LOCATOR_RE.findall(anchor)
            if sec_nums or md_heading:
                structural_refs.append((idx, a_idx, anchor, sec_nums, md_heading))
    if not structural_refs:
        return []

    manuscripts: list[tuple[str, str]] = []
    seen_doc_paths: set[Path] = set()
    if isinstance(fig_data, dict):
        for _sec, _fidx, entry in _extract_display_items(fig_data):
            doc_path = entry.get("document_path")
            if not isinstance(doc_path, str) or not doc_path.strip():
                continue
            res, errs = _resolve_safe_file(
                root_resolved=root_resolved,
                rel_str=doc_path,
                prefix="manuscript",
                require_exists=True,
                expected_pid=expected_pid,
            )
            if res is not None and not errs and res not in seen_doc_paths:
                seen_doc_paths.add(res)
                text = extract_document_text(res)
                if text is not None:
                    manuscripts.append((doc_path, text))
    if not manuscripts:
        manuscripts = _discover_single_in_scope_manuscript(root_resolved, expected_pid)
    if not manuscripts:
        return []

    errors: list[str] = []
    for idx, a_idx, anchor, sec_nums, md_heading in structural_refs:
        found = False
        for _doc_rel, doc_text in manuscripts:
            if md_heading and _heading_text_in_document(md_heading, doc_text):
                found = True
                break
            if sec_nums and any(_section_number_in_document(sec_num, doc_text) for sec_num in sec_nums):
                found = True
                break
        if not found:
            doc_names = ", ".join(rel for rel, _ in manuscripts)
            errors.append(
                f"{claims_path}: claims[{idx}].manuscript_anchors[{a_idx}]: referenced manuscript section {anchor!r} not found in {doc_names}"
            )
    return errors


def _safe_schema_error_message(err: Any) -> str:
    from research_hub.run_provenance import safe_schema_error_message

    return safe_schema_error_message(err, path_str=format_schema_path(getattr(err, "absolute_path", ())))


def validate_claims_file(
    path: Path,
    validator: Draft202012Validator | None = None,
    *,
    evidence_root: Path | None = None,
    figures_file: Path | None = None,
    strict: bool = False,
    run_receipts: list[dict[str, Any]] | None = None,
    receipt_digests: dict[str, str] | None = None,
    discover_companion: bool = True,
) -> list[str]:
    if validator is None:
        validator = Draft202012Validator(_load_json_schema("claims.schema.json"))
    data, load_errors = _load_yaml_doc(path)
    if load_errors:
        return load_errors
    errors = sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path))
    out = [
        f"{path}: {format_schema_path(err.absolute_path)}: {_safe_schema_error_message(err)}"
        for err in errors
    ]
    if strict and evidence_root is None:
        evidence_root = _infer_evidence_root(path)
    if strict and discover_companion and figures_file is None and path.name == "claims.yml":
        sibling_figures = path.with_name("figures.yml")
        if (
            not sibling_figures.is_symlink()
            and not (sibling_figures.exists() and (getattr(sibling_figures.lstat(), "st_file_attributes", 0) & 0x400))
            and sibling_figures.is_file()
        ):
            figures_file = sibling_figures
    if evidence_root is not None:
        out.extend(
            check_evidence_artifacts(
                path,
                data,
                evidence_root,
                strict=strict,
                run_receipts=run_receipts,
                receipt_digests=receipt_digests,
            )
        )
    if isinstance(data, dict):
        raw_claims = data.get("claims")
        claims_list = raw_claims if isinstance(raw_claims, list) else []
        linked_claims = [
            c
            for c in claims_list
            if isinstance(c, dict) and c.get("status") != "rejected" and c.get("figure_or_table")
        ]
        fig_data_loaded: dict[str, Any] | None = None
        if figures_file is not None:
            fig_data, fig_load_errors = _load_yaml_doc(figures_file)
            if fig_load_errors:
                out.extend(fig_load_errors)
            elif not isinstance(fig_data, dict):
                out.append(
                    f"{figures_file}: <root>: companion figures file must be a YAML mapping/object"
                )
            else:
                fig_data_loaded = fig_data
                if strict:
                    fig_validator = Draft202012Validator(_load_json_schema("figures.schema.json"))
                    fig_schema_errs = sorted(
                        fig_validator.iter_errors(fig_data), key=lambda e: list(e.absolute_path)
                    )
                    out.extend(
                        f"{figures_file}: {format_schema_path(err.absolute_path)}: {_safe_schema_error_message(err)}"
                        for err in fig_schema_errs
                    )
                out.extend(
                    check_reciprocity(
                        claims_path=path,
                        claims_data=data,
                        figures_path=figures_file,
                        figures_data=fig_data,
                    )
                )
        elif strict and linked_claims:
            out.append(
                f"{path}: claims reference figure_or_table entries, but companion figures.yml is missing"
            )
        if strict and evidence_root is not None:
            root_resolved = evidence_root.resolve()
            expected_pid = _infer_expected_pid(root_resolved, path)
            out.extend(
                _check_claim_manuscript_anchors(
                    claims_path=path,
                    claims_list=claims_list,
                    root_resolved=root_resolved,
                    expected_pid=expected_pid,
                    fig_data=fig_data_loaded,
                )
            )
    return out


def validate_figures_file(
    path: Path,
    validator: Draft202012Validator | None = None,
    *,
    evidence_root: Path | None = None,
    claims_file: Path | None = None,
    strict: bool = False,
    discover_companion: bool = True,
) -> list[str]:
    if validator is None:
        validator = Draft202012Validator(_load_json_schema("figures.schema.json"))
    data, load_errors = _load_yaml_doc(path)
    if load_errors:
        return load_errors
    errors = sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path))
    out = [
        f"{path}: {format_schema_path(err.absolute_path)}: {_safe_schema_error_message(err)}"
        for err in errors
    ]
    if not isinstance(data, dict):
        return out

    if strict and evidence_root is None:
        evidence_root = _infer_evidence_root(path)
    if strict and discover_companion and claims_file is None and path.name == "figures.yml":
        sibling_claims = path.with_name("claims.yml")
        if (
            not sibling_claims.is_symlink()
            and not (sibling_claims.exists() and (getattr(sibling_claims.lstat(), "st_file_attributes", 0) & 0x400))
            and sibling_claims.is_file()
        ):
            claims_file = sibling_claims
    displays = _extract_display_items(data)
    seen_ids: set[str] = set()
    claims_data: dict[str, Any] | None = None
    if claims_file is not None:
        loaded_claims, claim_errs = _load_yaml_doc(claims_file)
        if claim_errs:
            out.extend(claim_errs)
        elif not isinstance(loaded_claims, dict):
            out.append(
                f"{claims_file}: <root>: companion claims file must be a YAML mapping/object"
            )
        else:
            claims_data = loaded_claims
            if strict:
                claim_validator = Draft202012Validator(_load_json_schema("claims.schema.json"))
                claim_schema_errs = sorted(
                    claim_validator.iter_errors(claims_data), key=lambda e: list(e.absolute_path)
                )
                out.extend(
                    f"{claims_file}: {format_schema_path(err.absolute_path)}: {_safe_schema_error_message(err)}"
                    for err in claim_schema_errs
                )
    elif strict and any(_string_list_items(e.get("supports_claims")) for _s, _i, e in displays):
        out.append(
            f"{path}: display entries declare supports_claims, but companion claims.yml is missing"
        )

    supported_claim_ids: set[str] = set()
    if claims_data and isinstance(claims_data.get("claims"), list):
        supported_claim_ids = {
            c["id"].strip()
            for c in claims_data["claims"]
            if isinstance(c, dict)
            and c.get("status") == "supported"
            and isinstance(c.get("id"), str)
            and c["id"].strip()
        }

    root_resolved = evidence_root.resolve() if evidence_root is not None else None
    expected_pid = _infer_expected_pid(root_resolved, path) if root_resolved is not None else None
    doc_text_cache: dict[Path, str | None] = {}
    for section, idx, entry in displays:
        raw_did = entry.get("id")
        loc = f"{path}: {section}[{idx}]"
        did = ""
        if isinstance(raw_did, str):
            if raw_did != raw_did.strip() or any(ch in raw_did for ch in ("\r", "\n", "\x00")):
                out.append(f"{loc}.id: display id {raw_did!r} must not contain leading/trailing whitespace or newlines")
            else:
                did = raw_did
        if did and did in seen_ids:
            out.append(f"{loc}: duplicate display id {did!r}")
        elif did:
            seen_ids.add(did)

        raw_file = entry.get("file")
        is_embedded = isinstance(raw_file, str) and raw_file in EMBEDDED_SENTINELS
        if isinstance(raw_file, str) and not is_embedded:
            if not raw_file or raw_file != raw_file.strip() or any(ch in raw_file for ch in ("\r", "\n", "\x00")):
                out.append(f"{loc}.file: path {raw_file!r} must be a trimmed non-empty relative path without whitespace padding or newlines")
            elif root_resolved is not None:
                fig_sha = entry.get("figure_sha256")
                _res, errs = _resolve_safe_file(
                    root_resolved=root_resolved,
                    rel_str=raw_file,
                    prefix=f"{loc}.file",
                    expected_sha256=fig_sha if isinstance(fig_sha, str) else None,
                    expected_pid=expected_pid,
                )
                out.extend(errs)

        doc_path = entry.get("document_path")
        doc_res: Path | None = None
        if root_resolved is not None:
            if isinstance(doc_path, str):
                doc_sha = entry.get("document_sha256")
                doc_res, errs = _resolve_safe_file(
                    root_resolved=root_resolved,
                    rel_str=doc_path,
                    prefix=f"{loc}.document_path",
                    expected_sha256=doc_sha if isinstance(doc_sha, str) else None,
                    expected_pid=expected_pid,
                )
                out.extend(errs)
            src_data = entry.get("source_data")
            if isinstance(src_data, list):
                for s_idx, item in enumerate(src_data):
                    s_path = item if isinstance(item, str) else (item.get("path") if isinstance(item, dict) else None)
                    s_sha = None if isinstance(item, str) else (item.get("sha256") if isinstance(item, dict) else None)
                    if isinstance(s_path, str):
                        _r, errs = _resolve_safe_file(
                            root_resolved=root_resolved,
                            rel_str=s_path,
                            prefix=f"{loc}.source_data[{s_idx}]",
                            expected_sha256=s_sha if isinstance(s_sha, str) else None,
                            expected_pid=expected_pid,
                        )
                        out.extend(errs)
            gen_script = entry.get("generating_script")
            if gen_script is not None:
                g_path = gen_script if isinstance(gen_script, str) else (gen_script.get("path") if isinstance(gen_script, dict) else None)
                g_sha = None if isinstance(gen_script, str) else (gen_script.get("sha256") if isinstance(gen_script, dict) else None)
                if isinstance(g_path, str):
                    _r, errs = _resolve_safe_file(
                        root_resolved=root_resolved,
                        rel_str=g_path,
                        prefix=f"{loc}.generating_script",
                        expected_sha256=g_sha if isinstance(g_sha, str) else None,
                        expected_pid=expected_pid,
                    )
                    out.extend(errs)

        if strict:
            from research_hub.design_brief import _is_not_applicable

            supports_supported = any(
                cid in supported_claim_ids for cid in _string_list_items(entry.get("supports_claims"))
            )
            raw_na = entry.get("provenance_na_reason")
            na_reason = raw_na.strip() if isinstance(raw_na, str) else ""
            has_na = _is_not_applicable(na_reason)
            if na_reason and not has_na:
                out.append(
                    f"{loc}.provenance_na_reason: must follow 'not-applicable: <substantive reason>' without placeholder tokens"
                )
            raw_loc = entry.get("embedded_locator")
            valid_locator = _is_valid_embedded_locator(raw_loc)
            if supports_supported and not has_na:
                if is_embedded:
                    if not (entry.get("document_path") and entry.get("document_sha256") and valid_locator):
                        out.append(
                            f"{loc}: embedded display backing a supported claim requires document_path, document_sha256, and non-placeholder embedded_locator (or valid provenance_na_reason)"
                        )
                if not entry.get("source_data") and not entry.get("generating_script"):
                    out.append(
                        f"{loc}: display backing a supported claim requires source_data or generating_script (or valid provenance_na_reason)"
                    )
            if (
                root_resolved is not None
                and is_embedded
                and isinstance(doc_path, str)
                and doc_res is not None
                and valid_locator
            ):
                if doc_res not in doc_text_cache:
                    doc_text_cache[doc_res] = extract_document_text(doc_res)
                doc_text = doc_text_cache[doc_res]
                if doc_text is not None and not _locator_present_in_document(str(raw_loc), doc_text):
                    out.append(
                        f"{loc}.embedded_locator: locator {raw_loc!r} not found in resolved document_path {doc_path!r}"
                    )

    if claims_data is not None:
        assert claims_file is not None
        out.extend(
            check_reciprocity(
                claims_path=claims_file,
                claims_data=claims_data,
                figures_path=path,
                figures_data=data,
            )
        )
    return out


def cli_check_claims(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="research-hub-check-claims")
    parser.add_argument("--evidence-root", type=Path, default=None)
    parser.add_argument("--figures-file", type=Path, default=None)
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("paths", nargs="+")
    parsed = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    errs: list[str] = []
    for p in parsed.paths:
        errs.extend(
            validate_claims_file(
                Path(p),
                evidence_root=parsed.evidence_root,
                figures_file=parsed.figures_file,
                strict=bool(parsed.strict),
            )
        )
    if errs:
        for e in errs:
            print(f"  - {e}", file=sys.stderr)
        return 1
    print(f"claims schema check OK ({len(parsed.paths)} file{'s' if len(parsed.paths) != 1 else ''})")
    return 0


def cli_check_figures(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="research-hub-check-figures")
    parser.add_argument("--evidence-root", type=Path, default=None)
    parser.add_argument("--claims-file", type=Path, default=None)
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("paths", nargs="+")
    parsed = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    errs: list[str] = []
    for p in parsed.paths:
        errs.extend(
            validate_figures_file(
                Path(p),
                evidence_root=parsed.evidence_root,
                claims_file=parsed.claims_file,
                strict=bool(parsed.strict),
            )
        )
    if errs:
        for e in errs:
            print(f"  - {e}", file=sys.stderr)
        return 1
    print(f"figures schema check OK ({len(parsed.paths)} file{'s' if len(parsed.paths) != 1 else ''})")
    return 0
