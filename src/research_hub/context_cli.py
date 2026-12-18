"""v0.67 Track B: `research-hub context` CLI subcommand group.

Phase 2 of the Codex skills brief. Lets users / scripts invoke the
workspace-skill's logic from shell instead of through an AI session.

Three subcommands:
- `context init`     - bootstrap an empty .research/ skeleton (idempotent)
- `context audit`    - check .research/ files for required fields, freshness, and dataset paths
- `context compress` - print a pointer to the research-context-compressor skill
                       (or --print-prompt to emit the canonical prompt)

CLI is intentionally thin. Real semantic compression is an AI task
performed by the `research-context-compressor` skill, not by this module.
"""

from __future__ import annotations

import glob as _glob
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

# These are the v1 schema files declared in docs/research-workspace-manifest.md
SKELETON_FILES: tuple[tuple[str, str], ...] = (
    (
        "project_manifest.yml",
        (
            "# research-workspace manifest v1 — see docs/research-workspace-manifest.md\n"
            'project_name: ""\n'
            'research_area: ""\n'
            'research_question: ""\n'
            'current_stage: ""           # discovery | exploration | experiments | writing | rebuttal | submission\n'
            "primary_tools: []\n"
            "key_repositories: []\n"
            "data_sources: []\n"
            "model_components: []\n"
            "main_entrypoints: []\n"
            "important_outputs: []\n"
            'paper_or_deliverable: ""\n'
            f'last_updated: "{datetime.now(timezone.utc).date().isoformat()}"\n'
        ),
    ),
    (
        "experiment_matrix.yml",
        (
            "# experiment_matrix.yml v1\n"
            "experiments: []\n"
            "# Example entry:\n"
            '#   - id: "E1"\n'
            '#     hypothesis: "..."\n'
            '#     status: planned   # planned | running | complete | abandoned\n'
        ),
    ),
    (
        "data_dictionary.yml",
        (
            "# data_dictionary.yml v1\n"
            "datasets: []\n"
            "# Example entry:\n"
            '#   - id: "harvey-2017"\n'
            '#     description: "Hurricane Harvey flood depth grids"\n'
            '#     source: "FEMA"\n'
            '#     format: "GeoTIFF"\n'
            '#     location: "data/harvey/"\n'
        ),
    ),
    ("decisions.md", "# Decisions log (ADR-style)\n\n"),
    ("open_questions.md", "# Open questions\n\n"),
    ("run_log.md", "# Run log (append-only)\n\n"),
)


CANONICAL_COMPRESSION_PROMPT = """\
Compress this project context for future agents.

Read .research/project_manifest.yml first if it exists, then inspect:
- README.md
- .research/design_brief.md (if it exists: read frontmatter `status`, `source`,
  `placeholder_segments`, §1 Sharpened RQ and explicit nonclaims; record
  `provenance.from_gap`, `provenance.brief_status`, and `provenance.brief_sha256`
  in project_manifest.yml when design_brief.md exists)
- pyproject.toml / package.json / requirements.txt
- docs/, scripts/, notebooks/, notes/, drafts/, sources/
- data/ and outputs/ directory listings (don't read every file)
- git log --oneline -20

Then write or refresh the .research/ files:
- project_manifest.yml  (REQUIRED: project_name, research_area,
  research_question, current_stage, last_updated)
- experiment_matrix.yml (if scripts/ or notebooks/ exist)
- data_dictionary.yml   (if data/ exists)

Append a single-paragraph entry to .research/run_log.md describing what
you did. Update existing files in place; do NOT overwrite human-edited
fields. If design_brief.md has non-empty placeholder_segments, note that
it is not yet advisor-ready. If a required field is unknown, leave it empty
and add an entry to .research/open_questions.md.

Print a 5-line summary at the end: which files were written, how many
experiments and datasets you found, brief provenance/readiness status, and
any questions surfaced.
"""


def _project_root_from_args(args, cfg) -> Path:
    """Resolve the .research/ parent directory.

    Default: cfg.research_hub_dir.parent (i.e. the vault root). Override with
    --vault arg if provided. Raises ValueError if neither resolves.
    """
    explicit = getattr(args, "vault", None)
    if explicit:
        return Path(explicit).resolve()
    if cfg is not None and getattr(cfg, "research_hub_dir", None):
        return Path(cfg.research_hub_dir).parent.resolve()
    raise ValueError("--vault is required when no research-hub config is loaded")


def _raw_project_root_from_args(args, cfg) -> Path:
    """Return the un-resolved project root path so symlinked ancestors remain observable."""
    explicit = getattr(args, "vault", None) or getattr(args, "project_root", None)
    if explicit:
        return Path(explicit).expanduser()
    if cfg is not None and getattr(cfg, "research_hub_dir", None):
        return Path(cfg.research_hub_dir).parent
    raise ValueError("--vault is required when no research-hub config is loaded")


def context_init(args, cfg) -> int:
    """Create a `.research/` skeleton at the resolved project root.

    Idempotent: never overwrites an existing file. Skips files that
    already exist and reports them as 'kept'.
    """
    root = _project_root_from_args(args, cfg)
    research_dir = root / ".research"
    research_dir.mkdir(parents=True, exist_ok=True)

    written: list[str] = []
    kept: list[str] = []
    for name, body in SKELETON_FILES:
        path = research_dir / name
        if path.exists():
            kept.append(name)
            continue
        path.write_text(body, encoding="utf-8")
        written.append(name)

    print(f"[context init] root: {root}")
    print(f"  Wrote {len(written)} new file(s):")
    for name in written:
        print(f"    + .research/{name}")
    if kept:
        print(f"  Kept {len(kept)} existing file(s) untouched:")
        for name in kept:
            print(f"    = .research/{name}")
    print()
    print("  Next: edit .research/project_manifest.yml to fill in real values,")
    print("  or load the `research-context-compressor` skill in an AI session")
    print("  and ask it to populate them automatically.")
    return 0


_REMOTE_URL_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")


def _load_yaml_checked(path: Path) -> tuple[dict | None, str | None]:
    if not path.exists():
        return None, None
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        return None, f"unreadable ({type(exc).__name__})"
    try:
        import yaml  # type: ignore[import-not-found]
        loaded = yaml.safe_load(text)
    except Exception as exc:
        from research_hub.design_brief import format_yaml_error

        return None, format_yaml_error(exc)
    if loaded is None:
        return {}, None
    if not isinstance(loaded, dict):
        return None, "top-level YAML value must be a mapping"
    return loaded, None


def _load_yaml_safe(path: Path) -> dict:
    loaded, _err = _load_yaml_checked(path)
    return loaded if loaded is not None else {}


def _is_linked_or_escaped(target: Path, workspace_root: Path) -> bool:
    """Return True if target or any intermediate component under workspace_root is a symlink/reparse point or escapes root."""
    abs_root = Path(os.path.abspath(workspace_root))
    abs_target = Path(os.path.abspath(target))
    try:
        rel = abs_target.relative_to(abs_root)
    except ValueError:
        return True
    cur = abs_root
    try:
        if cur.is_symlink() or (cur.exists() and (getattr(cur.lstat(), "st_file_attributes", 0) & 0x400)):
            return True
    except OSError:
        return True
    for part in rel.parts:
        cur = cur / part
        try:
            if cur.is_symlink() or (cur.exists() and (getattr(cur.lstat(), "st_file_attributes", 0) & 0x400)):
                return True
        except OSError:
            return True
    try:
        return abs_target.resolve() != (abs_root.resolve() / rel)
    except OSError:
        return True


def context_audit(args, cfg) -> int:
    """Audit `.research/` and optional `.paper/` memory for schema, runs, and provenance.

    By default prints `[OK]` / `[WARN]` lines and returns 0 (advisory orientation,
    Decision #7). Pass `--strict` to return exit code 1 when any warning/error
    is present at a stage transition or release boundary.
    """
    from research_hub.design_brief import check_design_brief_readiness
    from research_hub.paper_memory import validate_claims_file, validate_figures_file
    from research_hub.run_provenance import _has_any_linked_ancestor, _validate_project_id, verify_run_receipts

    raw_root = _raw_project_root_from_args(args, cfg)
    root = _project_root_from_args(args, cfg)
    raw_project_id = getattr(args, "project_id", None)
    strict = bool(getattr(args, "strict", False))
    target_stage = getattr(args, "target_stage", None) or ("confirmatory" if strict else "scaffold")
    if _has_any_linked_ancestor(raw_root) or _is_linked_or_escaped(raw_root, root):
        print(f"[context audit] root: {raw_root}")
        print("  [WARN] vault/project root must not be or traverse a symlink or junction")
        return 1 if strict else 0
    project_id: str | None = None
    if raw_project_id is not None:
        try:
            project_id = _validate_project_id(raw_project_id)
        except ValueError as exc:
            print(f"[context audit] root: {root}")
            print(f"  [WARN] {exc}")
            return 1 if strict else 0
        research_dir = root / ".research" / "projects" / project_id
        if _is_linked_or_escaped(research_dir, root):
            print(f"[context audit] root: {root}")
            print(f"  [WARN] selected project directory .research/projects/{project_id} must not be a symlink or escape workspace")
            return 1 if strict else 0
        if not research_dir.is_dir():
            print(f"[context audit] root: {root}")
            print(f"  [WARN] selected project directory .research/projects/{project_id} does not exist")
            return 1 if strict else 0
    else:
        research_dir = root / ".research"
        if _is_linked_or_escaped(research_dir, root):
            print(f"[context audit] root: {root}")
            print("  [WARN] .research/ must not be a symlink or escape workspace")
            return 1 if strict else 0

    if not research_dir.exists():
        print(f"[context audit] root: {root}")
        print("  [WARN] .research/ does not exist — run `research-hub context init` first")
        return 1 if strict else 0

    print(f"[context audit] root: {root}")
    issues = 0
    manifest: dict | None = None
    manifest_path = research_dir / "project_manifest.yml"
    if _is_linked_or_escaped(manifest_path, root):
        print("  [WARN] project_manifest.yml must not be a symlink or escape workspace")
        issues += 1
    elif not manifest_path.exists():
        print("  [WARN] project_manifest.yml is missing")
        issues += 1
    else:
        manifest, manifest_err = _load_yaml_checked(manifest_path)
        if manifest_err or manifest is None:
            print(f"  [WARN] project_manifest.yml invalid: {manifest_err}")
            issues += 1
        else:
            required = ("project_name", "research_area", "research_question",
                        "current_stage", "last_updated")
            missing = [f for f in required if not str(manifest.get(f, "") or "").strip()]
            if missing:
                print(f"  [WARN] project_manifest.yml missing required fields: {missing}")
                issues += 1
            else:
                print("  [OK]   project_manifest.yml has all required fields")
            last_updated = str(manifest.get("last_updated", "") or "").strip()
            if last_updated:
                try:
                    dt = datetime.fromisoformat(last_updated.replace("Z", "+00:00"))
                    now_dt = (
                        datetime.now(timezone.utc)
                        if dt.tzinfo is not None
                        else datetime.now()
                    )
                    base_dt = dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt
                    age_days = (now_dt - base_dt).days
                    if age_days > 90:
                        print(f"  [WARN] project_manifest.yml last_updated is {age_days} days old (>90)")
                        issues += 1
                    else:
                        print(f"  [OK]   last_updated {age_days} days ago")
                except ValueError:
                    print(f"  [WARN] last_updated {last_updated!r} is not ISO date format")
                    issues += 1

    brief_path = research_dir / "design_brief.md"
    provenance = manifest.get("provenance") if isinstance(manifest, dict) else None
    recorded_brief_sha = (
        str(provenance.get("brief_sha256") or "").strip()
        if isinstance(provenance, dict)
        else ""
    )
    recorded_brief_status = (
        str(provenance.get("brief_status") or "").strip()
        if isinstance(provenance, dict)
        else ""
    )
    recorded_from_gap = (
        str(provenance.get("from_gap") or "").strip()
        if isinstance(provenance, dict)
        else ""
    )
    gaps_path = research_dir / "topic_dossier.gaps.yml"
    has_safe_gaps = not _is_linked_or_escaped(gaps_path, root)
    gaps_warnings_emitted: set[str] = set()
    if _is_linked_or_escaped(brief_path, root):
        print("  [WARN] design_brief.md must not be a symlink or escape workspace")
        issues += 1
    elif brief_path.exists():
        try:
            brief = check_design_brief_readiness(
                brief_path,
                dossier_gaps_path=gaps_path if has_safe_gaps else None,
                target_stage=target_stage,
            )
        except (ValueError, OSError) as exc:
            print(f"  [WARN] design_brief.md is unreadable or invalid ({type(exc).__name__})")
            issues += 1
            brief = None
        if brief is not None:
            if brief["placeholder_segments"]:
                print(
                    "  [WARN] design_brief.md contains placeholder_segments: "
                    f"{brief['placeholder_segments']}"
                )
                issues += 1
            for reason in brief["blocking_reasons"]:
                if brief["placeholder_segments"] and reason.startswith(
                    "brief still contains placeholder_segments:"
                ):
                    continue
                print(f"  [WARN] design_brief.md not ready: {reason}")
                issues += 1
            if recorded_from_gap and recorded_from_gap != brief["source"]:
                print(
                    "  [WARN] project_manifest.yml provenance.from_gap "
                    f"({recorded_from_gap!r}) disagrees with design_brief.md "
                    f"source ({brief['source']!r})"
                )
                issues += 1
            if (
                recorded_brief_status
                and recorded_brief_status.lower() != str(brief["status"]).lower()
            ):
                print(
                    "  [WARN] project_manifest.yml provenance.brief_status "
                    f"({recorded_brief_status!r}) disagrees with design_brief.md "
                    f"status ({brief['status']!r})"
                )
                issues += 1
            manifest_rq = str(manifest.get("research_question") or "").strip() if isinstance(manifest, dict) else ""
            if (
                brief.get("approved")
                and brief.get("sharpened_rq")
                and manifest_rq
                and manifest_rq != brief["sharpened_rq"]
            ):
                print(
                    "  [WARN] project_manifest.yml research_question diverges from approved design_brief.md §1 RQ"
                )
                issues += 1
            for warning in brief["advisory_warnings"]:
                if warning.startswith(("upstream gaps file", "could not inspect upstream gaps file")):
                    print(f"  [WARN] {warning}")
                    gaps_warnings_emitted.add(warning)
                    issues += 1
            if recorded_brief_sha and brief["sha256"] and recorded_brief_sha != brief["sha256"]:
                print(
                    "  [WARN] project_manifest.yml provenance.brief_sha256 is stale "
                    "relative to design_brief.md"
                )
                issues += 1
            elif (
                not recorded_brief_sha
                and manifest_path.exists()
            ):
                try:
                    brief_newer = brief_path.stat().st_mtime > manifest_path.stat().st_mtime
                except OSError:
                    brief_newer = False
                if brief_newer:
                    print(
                        "  [WARN] design_brief.md is newer than project_manifest.yml "
                        "(refresh manifest provenance)"
                    )
                    issues += 1
    elif recorded_brief_sha or recorded_brief_status or recorded_from_gap:
        print(
            "  [WARN] project_manifest.yml records design_brief provenance, "
            "but design_brief.md is missing"
        )
        issues += 1

    if _is_linked_or_escaped(gaps_path, root):
        print("  [WARN] topic_dossier.gaps.yml must not be a symlink or escape workspace")
        issues += 1
    elif gaps_path.exists():
        gaps_doc, gaps_err = _load_yaml_checked(gaps_path)
        gaps_msg: str | None = None
        if gaps_err or gaps_doc is None:
            gaps_msg = f"topic_dossier.gaps.yml invalid: {gaps_err}"
        elif "gaps" in gaps_doc and gaps_doc.get("gaps") is not None and not isinstance(gaps_doc.get("gaps"), list):
            gaps_msg = "upstream gaps file topic_dossier.gaps.yml `gaps` field must be a YAML list"
        if gaps_msg and gaps_msg not in gaps_warnings_emitted and (
            not gaps_warnings_emitted
        ):
            print(f"  [WARN] {gaps_msg}")
            issues += 1

    sqlite_path = research_dir / "workspace.sqlite3"
    if _is_linked_or_escaped(sqlite_path, root):
        print("  [WARN] workspace.sqlite3 must not be a symlink or escape workspace")
        issues += 1
    elif sqlite_path.exists():
        try:
            sqlite_mtime = sqlite_path.stat().st_mtime
            manifest_mtime = manifest_path.stat().st_mtime if manifest_path.exists() else None
        except OSError:
            sqlite_mtime = None
            manifest_mtime = None
        if sqlite_mtime is not None and manifest_mtime is not None and sqlite_mtime > manifest_mtime + 1.0:
            print(
                "  [WARN] workspace.sqlite3 is newer than project_manifest.yml "
                "(curation/screening may have changed)"
            )
            issues += 1

    em_path = research_dir / "experiment_matrix.yml"
    matrix_ids: set[str] = set()
    completed_experiment_ids: list[str] = []
    if _is_linked_or_escaped(em_path, root):
        print("  [WARN] experiment_matrix.yml must not be a symlink or escape workspace")
        issues += 1
    elif em_path.exists():
        em, em_err = _load_yaml_checked(em_path)
        if em_err or em is None:
            print(f"  [WARN] experiment_matrix.yml invalid: {em_err}")
            issues += 1
        elif "experiments" not in em:
            print("  [WARN] experiment_matrix.yml missing `experiments` key")
            issues += 1
        else:
            raw_experiments = em.get("experiments")
            if raw_experiments is None:
                experiments: list = []
                print("  [WARN] experiment_matrix.yml `experiments` must be a list")
                issues += 1
            elif not isinstance(raw_experiments, list):
                print("  [WARN] experiment_matrix.yml `experiments` must be a list")
                experiments = []
                issues += 1
            else:
                experiments = raw_experiments
                bad_rows = 0
                ids: list[str] = []
                for idx, entry in enumerate(experiments):
                    if not isinstance(entry, dict):
                        print(f"  [WARN] experiment_matrix.yml experiments[{idx}] must be a mapping")
                        bad_rows += 1
                        continue
                    eid = str(entry.get("id") or "").strip()
                    estatus = str(entry.get("status") or "").strip()
                    if not eid:
                        print(f"  [WARN] experiment_matrix.yml experiments[{idx}] is missing `id`")
                        bad_rows += 1
                    else:
                        ids.append(eid)
                        matrix_ids.add(eid)
                        if estatus.lower() == "complete":
                            completed_experiment_ids.append(eid)
                    if not estatus:
                        print(f"  [WARN] experiment_matrix.yml experiments[{idx}] is missing `status`")
                        bad_rows += 1
                dup_ids = [i for i in ids if ids.count(i) > 1]
                if dup_ids:
                    print(f"  [WARN] experiment_matrix.yml has duplicate IDs: {sorted(set(dup_ids))}")
                    issues += 1
                elif bad_rows:
                    issues += bad_rows
                else:
                    print(f"  [OK]   experiment_matrix.yml: {len(experiments)} experiment(s), unique IDs")

    dd_path = research_dir / "data_dictionary.yml"
    if _is_linked_or_escaped(dd_path, root):
        print("  [WARN] data_dictionary.yml must not be a symlink or escape workspace")
        issues += 1
    elif dd_path.exists():
        dd, dd_err = _load_yaml_checked(dd_path)
        if dd_err or dd is None:
            print(f"  [WARN] data_dictionary.yml invalid: {dd_err}")
            issues += 1
        else:
            datasets = dd.get("datasets") or []
            if not isinstance(datasets, list):
                print("  [WARN] data_dictionary.yml `datasets` must be a list")
                issues += 1
                datasets = []
            missing_paths: list[str] = []
            local_checked = 0
            remote_skipped = 0
            for ds in datasets:
                if not isinstance(ds, dict):
                    continue
                ds_id = str(ds.get("name") or ds.get("id") or "?").strip()
                loc = str(ds.get("path") or ds.get("location") or "").strip()
                if not loc:
                    continue
                if _REMOTE_URL_RE.match(loc):
                    remote_skipped += 1
                    continue
                local_checked += 1
                if any(ch in loc for ch in "*?["):
                    glob_pattern = loc if Path(loc).is_absolute() else str(root / loc)
                    if not _glob.glob(glob_pattern, recursive=True):
                        missing_paths.append(f"{ds_id} -> {loc} (0 glob matches)")
                elif not Path(loc).is_absolute() and not (root / loc).exists():
                    missing_paths.append(f"{ds_id} -> {loc}")
                elif Path(loc).is_absolute() and not Path(loc).exists():
                    missing_paths.append(f"{ds_id} -> {loc}")
            if missing_paths:
                print(f"  [WARN] data_dictionary.yml: {len(missing_paths)} dataset path(s) not found:")
                for entry in missing_paths[:5]:
                    print(f"           {entry}")
                issues += 1
            elif local_checked == 0 and datasets:
                print(
                    f"  [OK]   data_dictionary.yml: {len(datasets)} dataset(s) "
                    f"({remote_skipped} remote URL(s), no local paths to verify)"
                )
            else:
                print(f"  [OK]   data_dictionary.yml: {len(datasets)} dataset(s); all paths exist")

    try:
        raw_root = _raw_project_root_from_args(args, cfg)
        run_report = verify_run_receipts(raw_root, project_id=project_id, strict=strict)
    except (ValueError, OSError) as exc:
        print(f"  [WARN] {exc}")
        issues += 1
        run_report = {
            "receipts": [],
            "failed_run_ids": [],
            "errors": [],
            "warnings": [],
            "trial_ledger": {},
        }
    runs_list = run_report["receipts"]
    failed_rids = set(run_report.get("failed_run_ids") or [])
    from research_hub.run_provenance import _is_valid_run_id

    completed_run_ids = {
        str(r.get("run_id"))
        for r in runs_list
        if not r.get("_corrupt")
        and _is_valid_run_id(r.get("run_id"))
        and str(r.get("run_id")) not in failed_rids
        and isinstance(r.get("execution"), dict)
        and r["execution"].get("status") == "completed"
    }
    if runs_list:
        ledger = run_report["trial_ledger"]
        print(
            "  [INFO] runs ledger: "
            f"{ledger['total_attempts']} total "
            f"({ledger['confirmatory_attempts']} confirmatory, "
            f"{ledger['exploratory_attempts']} exploratory, "
            f"{ledger['failed_attempts']} failed/abandoned, "
            f"{ledger['null_or_falsified_attempts']} null/falsified)"
        )
        for err in run_report["errors"]:
            print(f"  [WARN] {err}")
            issues += 1
        for warn in run_report["warnings"]:
            print(f"  [WARN] {warn}")
            issues += 1
        if em_path.exists() and not _is_linked_or_escaped(em_path, root):
            missing_in_matrix = [
                str(r.get("run_id"))
                for r in runs_list
                if r.get("run_id") and str(r.get("run_id")) not in matrix_ids
            ]
            if missing_in_matrix:
                print(
                    "  [WARN] run receipt(s) missing from experiment_matrix.yml: "
                    f"{missing_in_matrix}"
                )
                issues += 1
        elif strict and not em_path.exists():
            print("  [WARN] experiment_matrix.yml is missing alongside recorded Stage 5 runs")
            issues += 1
        run_log = research_dir / "run_log.md"
        if _is_linked_or_escaped(run_log, root):
            print("  [WARN] run_log.md must not be a symlink or escape workspace")
            issues += 1
        elif not run_log.exists():
            print("  [WARN] run_log.md is missing alongside recorded Stage 5 runs")
            issues += 1

    if completed_experiment_ids:
        untracked_completed = [eid for eid in completed_experiment_ids if eid not in completed_run_ids]
        if untracked_completed:
            print(
                "  [WARN] completed experiment_matrix row(s) lack portable run receipts: "
                f"{untracked_completed}"
            )
            issues += 1
        if strict and (not brief_path.exists() or _is_linked_or_escaped(brief_path, root)):
            print(
                "  [WARN] completed experiment(s) require .research/design_brief.md in strict mode"
            )
            issues += 1

    paper_dir: Path | None = None
    if project_id is not None:
        proj_json_scope: str | None = None
        sqlite_scope: str | None = None
        project_json_path = research_dir / "project.json"
        if _is_linked_or_escaped(project_json_path, root):
            print("  [WARN] project.json must not be a symlink or escape workspace")
            issues += 1
        elif project_json_path.is_file():
            try:
                proj_meta = json.loads(project_json_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                print(f"  [WARN] project.json is unreadable or invalid ({type(exc).__name__})")
                issues += 1
                proj_meta = None
            if isinstance(proj_meta, dict) and proj_meta.get("paper_dir_scope") is not None:
                raw_scope = proj_meta.get("paper_dir_scope")
                if isinstance(raw_scope, str) and raw_scope.strip().lower() in {"project", "root", "none"}:
                    proj_json_scope = raw_scope.strip().lower()
                else:
                    print(f"  [WARN] project.json has invalid paper_dir_scope: {raw_scope!r}")
                    issues += 1

        sqlite_db_path = root / ".research" / "workspace.sqlite3"
        sqlite_project_count = 0
        if sqlite_db_path.is_file() and not _is_linked_or_escaped(sqlite_db_path, root):
            try:
                import sqlite3

                with sqlite3.connect(f"{sqlite_db_path.as_uri()}?mode=ro", timeout=2, uri=True) as conn:
                    has_table = conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='projects'"
                    ).fetchone()
                    if has_table:
                        sqlite_project_count = conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
                        row = conn.execute("SELECT body FROM projects WHERE id=?", (project_id,)).fetchone()
                        if row and isinstance(row[0], str):
                            sqlite_meta = json.loads(row[0])
                            raw_scope = sqlite_meta.get("paper_dir_scope") if isinstance(sqlite_meta, dict) else None
                            if isinstance(raw_scope, str) and raw_scope.strip().lower() in {"project", "root", "none"}:
                                sqlite_scope = raw_scope.strip().lower()
            except (OSError, sqlite3.Error, ValueError, TypeError):
                pass

        # Explicit SQLite paper_dir_scope takes precedence over project.json fallback.
        effective_scope = sqlite_scope if sqlite_scope is not None else proj_json_scope
        proj_paper = research_dir / ".paper"
        root_paper = root / ".paper"
        proj_linked = _is_linked_or_escaped(proj_paper, root) or _is_linked_or_escaped(
            proj_paper / "claims.yml", root
        ) or _is_linked_or_escaped(proj_paper / "figures.yml", root)
        root_linked = _is_linked_or_escaped(root_paper, root) or _is_linked_or_escaped(
            root_paper / "claims.yml", root
        ) or _is_linked_or_escaped(root_paper / "figures.yml", root)
        if effective_scope == "none":
            paper_dir = None
            print("  [INFO] .paper/ authority: none present (SQLite/workspace-only coverage)")
        elif (effective_scope == "project" and proj_linked) or (effective_scope is None and proj_linked):
            paper_dir = proj_paper
        elif (effective_scope == "root" and root_linked) or (
            effective_scope is None and root_linked and sqlite_project_count <= 1
        ):
            paper_dir = root_paper
        else:
            from research_hub.workspace.core import WorkspaceError, resolve_project_paper_authority

            meta_arg = {"paper_dir_scope": effective_scope} if effective_scope is not None else None
            try:
                authority = resolve_project_paper_authority(
                    root,
                    project_id,
                    project_meta=meta_arg,
                    multi_project=sqlite_project_count > 1,
                )
            except WorkspaceError:
                paper_dir = proj_paper if proj_linked or effective_scope == "project" else root_paper
            else:
                status = authority.get("status")
                scope = authority.get("scope")
                if status == "ambiguous":
                    print(
                        f"  [WARN] ambiguous .paper/ authority: both .paper/ and .research/projects/{project_id}/.paper/ exist; designate one authority"
                    )
                    issues += 1
                    paper_dir = proj_paper
                elif scope == "root":
                    paper_dir = root_paper
                    print("  [INFO] .paper/ authority resolved to workspace root (.paper/)")
                elif scope == "project":
                    paper_dir = proj_paper
                else:
                    paper_dir = None
                    print("  [INFO] .paper/ authority: none present (SQLite/workspace-only coverage)")
    else:
        paper_dir = root / ".paper"

    if paper_dir is not None:
        claims_path = paper_dir / "claims.yml"
        figures_path = paper_dir / "figures.yml"
        if _is_linked_or_escaped(paper_dir, root):
            print("  [WARN] .paper/ must not be a symlink or escape workspace")
            issues += 1
        else:
            figures_linked_or_escaped = _is_linked_or_escaped(figures_path, root)
            claims_linked_or_escaped = _is_linked_or_escaped(claims_path, root)
            if (
                not claims_linked_or_escaped
                and not figures_linked_or_escaped
                and not claims_path.exists()
                and not figures_path.exists()
            ):
                print("  [INFO] .paper/ authority: none present (SQLite/workspace-only coverage)")
            else:
                has_safe_figures = (not figures_linked_or_escaped) and figures_path.exists()
                if claims_linked_or_escaped:
                    print("  [WARN] .paper/claims.yml must not be a symlink or escape workspace")
                    issues += 1
                elif claims_path.exists():
                    claim_errs = validate_claims_file(
                        claims_path,
                        evidence_root=root,
                        figures_file=figures_path if has_safe_figures else None,
                        strict=strict,
                        run_receipts=run_report["receipts"],
                        receipt_digests=run_report.get("receipt_digests"),
                        discover_companion=not figures_linked_or_escaped,
                    )
                    if claim_errs:
                        for err in claim_errs:
                            print(f"  [WARN] {err}")
                        issues += len(claim_errs)
                    else:
                        print("  [OK]   .paper/claims.yml validated")
                has_safe_claims = (not claims_linked_or_escaped) and claims_path.exists()
                if figures_linked_or_escaped:
                    print("  [WARN] .paper/figures.yml must not be a symlink or escape workspace")
                    issues += 1
                elif figures_path.exists():
                    fig_errs = validate_figures_file(
                        figures_path,
                        evidence_root=root,
                        claims_file=claims_path if has_safe_claims else None,
                        strict=strict,
                        discover_companion=not claims_linked_or_escaped,
                    )
                    if fig_errs:
                        for err in fig_errs:
                            print(f"  [WARN] {err}")
                        issues += len(fig_errs)
                    else:
                        print("  [OK]   .paper/figures.yml validated")

    if issues == 0:
        print("\n[context audit] all checks passed")
    else:
        print(f"\n[context audit] {issues} warning(s); review above")
    return 1 if (strict and issues > 0) else 0


def context_compress(args, cfg) -> int:
    """Point the user at the research-context-compressor AI skill.

    With --print-prompt, emit the canonical compression prompt for piping
    into Claude / Codex / Gemini sessions.
    """
    if getattr(args, "print_prompt", False):
        print(CANONICAL_COMPRESSION_PROMPT)
        return 0

    root = _project_root_from_args(args, cfg)
    print(f"[context compress] root: {root}")
    print()
    print("  Compression is performed by the `research-context-compressor` AI skill.")
    print("  This CLI does not run the LLM directly. Two options:")
    print()
    print("  1. Open an AI session (Claude / Cursor / Codex / Gemini), make sure")
    print("     the `research-context-compressor` skill is loaded, then say:")
    print("       \"Compress this project context for future agents.\"")
    print()
    print("  2. Pipe the canonical prompt into a CLI assistant directly:")
    print("       research-hub context compress --print-prompt | codex exec --sandbox workspace-write -")
    print()
    print("  After compression runs, verify the result with:")
    print("       research-hub context audit")
    return 0


def context_record_run(args, cfg) -> int:
    """Record a portable Stage 5 run receipt under `.research/runs/<run_id>.json`."""
    from research_hub.run_provenance import record_run_receipt

    raw_root = _raw_project_root_from_args(args, cfg)
    try:
        inputs = json.loads(args.inputs_json) if getattr(args, "inputs_json", None) else []
        outputs = json.loads(args.outputs_json) if getattr(args, "outputs_json", None) else []
        controls = json.loads(args.controls_json) if getattr(args, "controls_json", None) else {}
        res = record_run_receipt(
            raw_root,
            run_id=args.run_id,
            command_or_procedure=args.command_text,
            archetype=getattr(args, "archetype", None),
            project_id=getattr(args, "project_id", None),
            contribution_type=getattr(args, "contribution_type", None),
            status=getattr(args, "status", "completed") or "completed",
            classification=getattr(args, "classification", None),
            primary_endpoint=getattr(args, "primary_endpoint", None),
            deviation_reason=getattr(args, "deviation_reason", None),
            seed=getattr(args, "seed", None),
            n_repeats=getattr(args, "n_repeats", None),
            delegate_model=getattr(args, "delegate_model", None),
            experimental_model=getattr(args, "experimental_model", None),
            prompt_sha256=getattr(args, "prompt_sha256", None),
            environment_lock_sha256=getattr(args, "environment_lock_sha256", None),
            script_path=getattr(args, "script_path", None),
            inputs=inputs,
            controls=controls,
            outputs=outputs,
            notes=getattr(args, "notes", None),
        )
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, indent=2, ensure_ascii=False))
        return 1
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


def context_check_scope(args, cfg) -> int:
    """Verify delegate edits stayed inside declared paths and compiled cleanly."""
    import tempfile

    from research_hub.run_provenance import _has_any_linked_ancestor, _is_linked_node, capture_tree_snapshot, verify_delegate_scope

    raw_root_arg = getattr(args, "vault", None) or getattr(args, "project_root", None)
    if raw_root_arg:
        raw_root = Path(raw_root_arg).expanduser()
    elif cfg is not None and getattr(cfg, "research_hub_dir", None):
        raw_root = Path(cfg.research_hub_dir).parent
    else:
        raw_root = _project_root_from_args(args, cfg)
    root = _project_root_from_args(args, cfg)
    write_snapshot_path = getattr(args, "write_snapshot", None)
    if _is_linked_or_escaped(raw_root, root) or not root.exists() or not root.is_dir():
        err_msg = f"Workspace root does not exist or is unsafe: {raw_root}"
        if write_snapshot_path:
            print(json.dumps({"ok": False, "error": err_msg}, indent=2, ensure_ascii=False))
        else:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "inventory_error": err_msg,
                        "changed_files": [],
                        "protected_violations": [],
                        "out_of_scope": [],
                        "missing_expected": [],
                        "empty_expected": [],
                        "compiled_python_files": [],
                        "compile_errors": [],
                    },
                    indent=2,
                    ensure_ascii=False,
                )
            )
        return 1
    if write_snapshot_path:
        snap = capture_tree_snapshot(raw_root)
        bad_snap = [
            f"{k} ({v})"
            for k, v in snap.items()
            if isinstance(v, str) and v.startswith(("__symlink__", "__symlink_error__", "__unreadable__"))
        ]
        if bad_snap:
            print(
                json.dumps(
                    {"ok": False, "error": f"Workspace snapshot incomplete or unsafe: {bad_snap[:5]}"},
                    indent=2,
                    ensure_ascii=False,
                )
            )
            return 1
        snap_dest = Path(write_snapshot_path).expanduser()
        if (
            _has_any_linked_ancestor(snap_dest)
            or _is_linked_node(snap_dest)
            or not snap_dest.parent.exists()
            or not snap_dest.parent.is_dir()
            or (snap_dest.exists() and not snap_dest.is_file())
        ):
            print(
                json.dumps(
                    {"ok": False, "error": "Unsafe or invalid snapshot destination path"},
                    indent=2,
                    ensure_ascii=False,
                )
            )
            return 1
        fd, tmp_snap = tempfile.mkstemp(prefix=".snap.", suffix=".tmp", dir=str(snap_dest.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(snap, indent=2, ensure_ascii=False) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            if _has_any_linked_ancestor(snap_dest) or _is_linked_node(snap_dest):
                raise OSError("Linked snapshot destination")
            os.replace(tmp_snap, snap_dest)
        except OSError as exc:
            Path(tmp_snap).unlink(missing_ok=True)
            print(
                json.dumps(
                    {"ok": False, "error": f"Unable to write snapshot atomically: {type(exc).__name__}"},
                    indent=2,
                    ensure_ascii=False,
                )
            )
            return 1
        print(
            json.dumps(
                {
                    "ok": True,
                    "snapshot_path": str(write_snapshot_path),
                    "files": sum(1 for k in snap if not k.startswith("/")),
                },
                indent=2,
            )
        )
        return 0
    before_snapshot = None
    before_path = getattr(args, "before_snapshot", None)
    if before_path:
        before_snapshot = json.loads(Path(before_path).read_text(encoding="utf-8"))
    allowed = [p for p in getattr(args, "allowed", []) or []]
    protected = list(getattr(args, "protected", []) or (".research", ".paper", ".git"))
    expected = [p for p in getattr(args, "expected", []) or []]
    report = verify_delegate_scope(
        raw_root,
        allowed_paths=allowed,
        protected_paths=protected,
        expected_files=expected,
        before_snapshot=before_snapshot,
        baseline_commit=getattr(args, "baseline_commit", None),
        compile_python=not getattr(args, "no_compile", False),
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report.get("ok") else 1


def dispatch(args, cfg) -> int:
    """Single entry point used by cli.py main()."""
    sub = getattr(args, "context_command", None)
    if sub == "init":
        return context_init(args, cfg)
    if sub == "audit":
        return context_audit(args, cfg)
    if sub == "compress":
        return context_compress(args, cfg)
    if sub == "record-run":
        return context_record_run(args, cfg)
    if sub == "check-scope":
        return context_check_scope(args, cfg)
    if sub == "check-analysis":
        from research_hub.analysis_verifier import context_check_analysis

        return context_check_analysis(args, cfg)
    if sub == "verify-citations":
        from research_hub.citation_verifier import context_verify_citations

        return context_verify_citations(args, cfg)
    if sub == "sync-citations":
        from research_hub.citation_verifier import context_sync_citations

        return context_sync_citations(args, cfg)
    print(f"unknown context subcommand: {sub!r}", flush=True)
    return 2
